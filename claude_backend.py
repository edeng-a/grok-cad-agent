"""claude_backend.py — run the CAD agent loop on Claude through the Anthropic Messages API.

agent.py keeps one conversation as a list of chat messages and asks its client for the next
turn with ``client.chat.completions.create(...)``. ``ClaudeChatAdapter`` offers that one
method and answers it with the official ``anthropic`` SDK, so the self-correction loop (its
budget, nudges, duplicate detection and repair bookkeeping) is the same code for Grok and
Claude. Everything that is specific to Claude lives in this file:

* Request shape. System prompt and tool schema are the cached prefix; tool results go back
  as ``tool_result`` blocks in one user turn; a sketch photo becomes a base64 ``image`` block.
* Append-only history. Every assistant turn is replayed exactly as Claude returned it,
  thinking blocks and their signatures included. Current Claude models bind a thinking block
  to the conversation before it, so rebuilding a turn from its text would drop the model's
  reasoning and restart the prompt cache. ``drop_block`` is set as the explicit policy, and
  any block the API still drops is reported as a notice (it would mean a bug here).
* Prompt caching. One breakpoint on the system prompt (tools + system) plus automatic
  caching of the growing tail, so each repair round re-reads the history at the cache price.
* Thinking and effort. Adaptive thinking with summarised display (the summaries go to the
  run log); ``reasoning_effort`` maps to ``output_config.effort``.
* Tool choice. "required" is sent as ``auto``: current Claude models reject forced tool use,
  and the loop's nudge message already names the tool. The tool itself is ``strict``.
* Refusals. ``stop_reason == "refusal"`` ends the turn without running any tool. Where the
  model supports it, server-side fallbacks retry on the model Anthropic recommends.
* Usage. Anthropic's split (uncached input, cache writes, cache reads, output with thinking)
  is mapped onto the loop's counters; cache writes are priced separately.

Pricing is list price in USD per million tokens, used only for the cost estimate.
"""

from __future__ import annotations

import json
import os
import re
from types import SimpleNamespace as NS
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_MAX_TOKENS = 32000  # thinking counts toward it; streaming keeps long turns safe
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")

# USD per million tokens: (input, 5-minute cache write, cache read, output).
PRICES: Dict[str, Tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),   # prompts up to 100K tokens
    "claude-fable-5-2": (8.00, 10.00, 0.20, 40.00),
}

FALLBACK_BETA = "server-side-fallback-2026-07-01"
BINDING_BETA = "thinking-binding-controls-2026-08-01"
# Models that accept server-side refusal fallbacks (`fallbacks: "default"`).
SERVER_FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
                                    "claude-fable-5-1", "claude-fable-5-2"})
# Models that bind thinking blocks to the conversation (the history-editing check).
CONVERSATION_BOUND_MODELS = frozenset({"claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5",
                                       "claude-fable-5-1", "claude-fable-5-2",
                                       "claude-mythos-5-1", "claude-mythos-5-2"})
_ADAPTIVE = re.compile(r"^claude-(opus|sonnet|haiku|fable|mythos)-(5|4-[6-9])")
TRUNCATED_ARGUMENTS = "<truncated: the reply hit max_tokens before the tool input was complete>"


def prices_for(model: str) -> Optional[Tuple[float, float, float, float]]:
    """List prices for ``model``; CAD_CLAUDE_PRICE_* environment variables override them."""
    base = PRICES.get(model)
    names = ("CAD_CLAUDE_PRICE_INPUT", "CAD_CLAUDE_PRICE_CACHE_WRITE", "CAD_CLAUDE_PRICE_CACHE_READ",
             "CAD_CLAUDE_PRICE_OUTPUT")
    override = [os.getenv(n, "").strip() for n in names]
    if not any(override):
        return base
    try:
        values = [float(v) if v else (base[i] if base else 0.0) for i, v in enumerate(override)]
    except ValueError:
        return base
    return (values[0], values[1], values[2], values[3])


# --------------------------------------------------------------------------------------
# chat messages → Messages API
# --------------------------------------------------------------------------------------
def _replay_key(tool_call_id: Optional[str], text: Optional[str]) -> str:
    return f"tool:{tool_call_id}" if tool_call_id else f"text:{(text or '').strip()}"


def _image_block(url: str) -> Dict[str, Any]:
    match = re.match(r"data:(image/[A-Za-z0-9.+-]+);base64,(.+)$", url or "", re.S)
    if not match:
        raise ValueError("Claude backend: sketch images must be base64 data URIs")
    return {"type": "image", "source": {"type": "base64", "media_type": match.group(1),
                                        "data": match.group(2)}}


def _user_content(content: Any) -> Any:
    if not isinstance(content, list):
        return str(content or "")
    images, texts = [], []
    for part in content:
        kind = part.get("type")
        if kind == "image_url":
            images.append(_image_block((part.get("image_url") or {}).get("url", "")))
        elif kind == "text":
            texts.append({"type": "text", "text": part.get("text") or ""})
    return images + texts  # images first, then the instruction that refers to them


def _assistant_content(message: Dict[str, Any], replay: Dict[str, List[Dict[str, Any]]]):
    calls = message.get("tool_calls") or []
    key = _replay_key(calls[0].get("id") if calls else None, message.get("content"))
    if key in replay:  # the normal case: exactly what Claude sent, thinking blocks included
        return replay[key]
    blocks: List[Dict[str, Any]] = []
    if message.get("content"):
        blocks.append({"type": "text", "text": message["content"]})
    for call in calls:
        fn = call.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        blocks.append({"type": "tool_use", "id": call.get("id"), "name": fn.get("name"),
                       "input": args if isinstance(args, dict) else {}})
    return blocks or [{"type": "text", "text": "(empty reply)"}]


def _tool_result(message: Dict[str, Any]) -> Dict[str, Any]:
    content = str(message.get("content") or "")
    block: Dict[str, Any] = {"type": "tool_result", "tool_use_id": message.get("tool_call_id"),
                             "content": content}
    try:
        if json.loads(content).get("ok") is False:
            block["is_error"] = True
    except (ValueError, AttributeError):
        pass
    return block


def to_claude_messages(messages: Sequence[Dict[str, Any]],
                       replay: Optional[Dict[str, List[Dict[str, Any]]]] = None):
    """Return (system blocks, messages) for the Messages API. Deterministic: the same chat
    history always renders to the same bytes, which keeps the cache and thinking blocks valid."""
    replay = replay or {}
    system_parts: List[str] = []
    out: List[Dict[str, Any]] = []
    tool_turn = False  # consecutive tool results share one user turn
    for message in messages:
        role = message.get("role")
        if role == "system":
            system_parts.append(str(message.get("content") or ""))
            continue
        if role == "tool":
            block = _tool_result(message)
            if tool_turn:
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
                tool_turn = True
            continue
        tool_turn = False
        if role == "assistant":
            out.append({"role": "assistant", "content": _assistant_content(message, replay)})
        else:
            out.append({"role": "user", "content": _user_content(message.get("content"))})
    system = ([{"type": "text", "text": "\n\n".join(system_parts),
                "cache_control": {"type": "ephemeral"}}] if system_parts else [])
    return system, out


def to_claude_tools(tools: Optional[Sequence[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """OpenAI-style function tools → strict Claude tools (every property required)."""
    out = []
    for tool in tools or []:
        fn = tool.get("function", tool)
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        out.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
            "input_schema": {"type": "object", "properties": props, "required": list(props),
                             "additionalProperties": False},
            "strict": True,
        })
    return out


def to_claude_tool_choice(choice: Any, parallel_tool_calls: Optional[bool]) -> Dict[str, Any]:
    if choice == "none":
        return {"type": "none"}
    tc: Dict[str, Any] = {"type": "auto"}  # "required" too: forced tool use is rejected
    if parallel_tool_calls is False:
        tc["disable_parallel_tool_use"] = True
    return tc


def build_params(*, model: str, messages: Sequence[Dict[str, Any]], tools=None,
                 tool_choice: Any = "auto", parallel_tool_calls: Optional[bool] = None,
                 reasoning_effort: Optional[str] = None, max_tokens: int = DEFAULT_MAX_TOKENS,
                 replay: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                 thinking_display: str = "summarized") -> Dict[str, Any]:
    """The keyword arguments for ``client.beta.messages.stream``."""
    system, claude_messages = to_claude_messages(messages, replay)
    params: Dict[str, Any] = {
        "model": model,
        "max_tokens": int(max_tokens),
        "messages": claude_messages,
        "cache_control": {"type": "ephemeral"},  # automatic breakpoint on the growing tail
    }
    if system:
        params["system"] = system  # explicit breakpoint: tools + system prompt
    claude_tools = to_claude_tools(tools)
    if claude_tools:
        params["tools"] = claude_tools
        params["tool_choice"] = to_claude_tool_choice(tool_choice, parallel_tool_calls)
    betas: List[str] = []
    if _ADAPTIVE.match(model):
        thinking: Dict[str, Any] = {"type": "adaptive", "display": thinking_display}
        if model in CONVERSATION_BOUND_MODELS:
            thinking["block_binding"] = {"prefix_mismatch_behavior": "drop_block"}
            betas.append(BINDING_BETA)
        params["thinking"] = thinking
    if reasoning_effort:
        if reasoning_effort not in EFFORT_LEVELS:
            raise ValueError(f"effort must be one of {', '.join(EFFORT_LEVELS)}")
        params["output_config"] = {"effort": reasoning_effort}
    if model in SERVER_FALLBACK_MODELS:
        params["fallbacks"] = "default"
        betas.append(FALLBACK_BETA)
    if betas:
        params["betas"] = betas
    return params


# --------------------------------------------------------------------------------------
# Messages API response → the chat-completion shape the loop reads
# --------------------------------------------------------------------------------------
def _usage(usage: Any) -> NS:
    def num(obj: Any, name: str) -> int:
        value = getattr(obj, name, None) if obj is not None else None
        return int(value or 0)

    cache_write = num(usage, "cache_creation_input_tokens")
    cache_read = num(usage, "cache_read_input_tokens")
    prompt = num(usage, "input_tokens") + cache_write + cache_read
    output = num(usage, "output_tokens")
    thinking = num(getattr(usage, "output_tokens_details", None), "thinking_tokens")
    return NS(prompt_tokens=prompt, completion_tokens=output, total_tokens=prompt + output,
              prompt_tokens_details=NS(cached_tokens=cache_read),
              completion_tokens_details=NS(reasoning_tokens=thinking),
              cache_write_tokens=cache_write)


def _notices(message: Any, requested_model: str) -> List[str]:
    notes: List[str] = []
    served_by = getattr(message, "model", None)
    if served_by and served_by != requested_model:
        notes.append(f"Served by {served_by} after a server-side fallback; the cost estimate "
                     f"uses {requested_model} prices.")
    for item in getattr(message, "input_transformations", None) or []:
        if getattr(item, "type", None) == "thinking_dropped":
            notes.append(f"Claude dropped a replayed thinking block at {getattr(item, 'path', '?')} "
                         f"({getattr(item, 'reason', 'unknown reason')}).")
    return notes


def to_chat_response(message: Any, requested_model: str,
                     replay: Dict[str, List[Dict[str, Any]]]) -> NS:
    """Convert a Messages API reply and remember its exact blocks for replay."""
    blocks = [block.to_dict() if hasattr(block, "to_dict") else dict(block)
              for block in (message.content or [])]
    stop = getattr(message, "stop_reason", None)
    text = "\n\n".join(b.get("text") or "" for b in blocks if b.get("type") == "text").strip()
    reasoning = "\n\n".join(b.get("thinking") or "" for b in blocks
                            if b.get("type") == "thinking").strip()
    tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
    notes = _notices(message, requested_model)

    if stop == "refusal":  # never run a tool from a declined turn
        details = getattr(message, "stop_details", None)
        category = getattr(details, "category", None)
        text = ("Claude declined this request (stop_reason=refusal"
                + (f", category={category}" if category else "") + ").")
        tool_uses = []
        blocks = [b for b in blocks if b.get("type") in ("thinking", "redacted_thinking", "text")]
        blocks = blocks or [{"type": "text", "text": text}]
        notes.append(text)

    tool_calls = None
    if tool_uses:
        truncated = stop == "max_tokens"  # a cut-off input can still parse; never run it
        tool_calls = [NS(id=b.get("id"), type="function",
                         function=NS(name=b.get("name"),
                                     arguments=TRUNCATED_ARGUMENTS if truncated else
                                     json.dumps(b.get("input") or {}, ensure_ascii=False)))
                      for b in tool_uses]
        replay[_replay_key(tool_uses[0].get("id"), None)] = blocks
    else:
        replay[_replay_key(None, text)] = blocks

    return NS(
        id=getattr(message, "id", None),
        model=getattr(message, "model", requested_model),
        stop_reason=stop,
        choices=[NS(index=0, finish_reason="tool_calls" if tool_calls else stop,
                    message=NS(role="assistant", content=text or None, tool_calls=tool_calls,
                               reasoning=reasoning or None))],
        usage=_usage(getattr(message, "usage", None)),
        notices=notes,
    )


# --------------------------------------------------------------------------------------
# the adapter
# --------------------------------------------------------------------------------------
class ClaudeChatAdapter:
    """``client.chat.completions.create`` and ``client.models.list`` backed by Claude.

    One adapter per agent run: it remembers Claude's exact assistant turns so the next
    request replays them unchanged.
    """

    def __init__(self, client: Any, *, max_tokens: int = DEFAULT_MAX_TOKENS,
                 thinking_display: str = "summarized") -> None:
        self._client = client
        self._max_tokens = max_tokens
        self._thinking_display = thinking_display
        self._replay: Dict[str, List[Dict[str, Any]]] = {}
        self.last_params: Optional[Dict[str, Any]] = None
        self.chat = NS(completions=NS(create=self._create))
        self.models = client.models

    def _create(self, *, model: str, messages: Sequence[Dict[str, Any]], tools=None,
                tool_choice: Any = "auto", parallel_tool_calls: Optional[bool] = None,
                reasoning_effort: Optional[str] = None, temperature: Optional[float] = None,
                extra_headers: Optional[Dict[str, str]] = None, **_ignored: Any) -> NS:
        params = build_params(model=model, messages=messages, tools=tools,
                              tool_choice=tool_choice, parallel_tool_calls=parallel_tool_calls,
                              reasoning_effort=reasoning_effort, max_tokens=self._max_tokens,
                              replay=self._replay, thinking_display=self._thinking_display)
        self.last_params = params
        with self._client.beta.messages.stream(**params) as stream:
            message = stream.get_final_message()
        response = to_chat_response(message, model, self._replay)
        if temperature is not None:
            response.notices.insert(0, "temperature is not sent to Claude: current models "
                                       "reject sampling parameters.")
        return response


def make_client(api_key: Optional[str] = None, *, timeout: float = 600.0,
                max_tokens: int = DEFAULT_MAX_TOKENS, http_client: Any = None,
                base_url: Optional[str] = None) -> ClaudeChatAdapter:
    """Adapter around ``anthropic.Anthropic``. Without ``api_key`` the SDK resolves its own
    credentials (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an ``ant auth login`` profile)."""
    import anthropic  # imported lazily: Grok users do not need the package

    kwargs: Dict[str, Any] = {"timeout": timeout, "max_retries": 2}
    if api_key:
        kwargs["api_key"] = api_key
    if base_url:
        kwargs["base_url"] = base_url
    if http_client is not None:
        kwargs["http_client"] = http_client
    return ClaudeChatAdapter(anthropic.Anthropic(**kwargs), max_tokens=max_tokens)
