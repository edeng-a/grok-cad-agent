"""Claude backend tests: the real anthropic SDK and the real agent loop against a scripted fake
of the Messages API (streaming SSE over httpx2.MockTransport). No network, no key.

What matters most here is the append-only contract: every request must start with the exact
bytes of the previous one, so Claude's thinking blocks (bound to the conversation before them)
and the prompt cache stay valid across repair rounds.
"""
import copy
import json

import anthropic
import httpx2
import pytest

import agent
import claude_backend as cb
from agent import AgentConfig, estimate_cost_usd, run_agent

GOOD = "import cadquery as cq\nresult = cq.Workplane('XY').box(40, 30, 6).edges('|Z').fillet(4)"
BAD = "import cadquery as cq\nresult = cq.Workplane('XY').box(40, 30, 6).edges('|Z').fillet(20)"
USAGE = {"input_tokens": 50, "output_tokens": 700, "cache_creation_input_tokens": 1800,
         "cache_read_input_tokens": 0, "output_tokens_details": {"thinking_tokens": 400}}


def _sse(message: dict) -> str:
    """Serialise a complete message the way the Messages API streams it."""
    usage = message["usage"]
    start = {k: v for k, v in message.items() if k not in ("content", "stop_reason", "stop_details")}
    start.update(content=[], stop_reason=None, stop_sequence=None,
                 usage={**usage, "output_tokens": 1})
    events = [("message_start", {"type": "message_start", "message": start})]
    for i, block in enumerate(message["content"]):
        kind = block["type"]
        if kind == "thinking":
            events += [("content_block_start", {"type": "content_block_start", "index": i,
                        "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": i,
                        "delta": {"type": "thinking_delta", "thinking": block["thinking"]}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": i,
                        "delta": {"type": "signature_delta", "signature": block["signature"]}})]
        elif kind == "text":
            events += [("content_block_start", {"type": "content_block_start", "index": i,
                        "content_block": {"type": "text", "text": ""}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": i,
                        "delta": {"type": "text_delta", "text": block["text"]}})]
        elif kind == "tool_use":
            events += [("content_block_start", {"type": "content_block_start", "index": i,
                        "content_block": {"type": "tool_use", "id": block["id"],
                                          "name": block["name"], "input": {}}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": i,
                        "delta": {"type": "input_json_delta",
                                  "partial_json": json.dumps(block["input"])}})]
        events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    events += [("message_delta", {"type": "message_delta",
                                  "delta": {"stop_reason": message["stop_reason"],
                                            "stop_sequence": None,
                                            "stop_details": message.get("stop_details")},
                                  "usage": usage}),
               ("message_stop", {"type": "message_stop"})]
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)


class FakeClaude:
    """Replays scripted turns, records every request body and header."""

    def __init__(self, turns, model="claude-opus-5-5", status=None):
        self.turns, self.model, self.status, self.requests = list(turns), model, status, []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append({"body": copy.deepcopy(body), "headers": dict(request.headers)})
        if self.status:
            return httpx2.Response(self.status, json={
                "type": "error", "error": {"type": "authentication_error",
                                           "message": "invalid x-api-key"}})
        n = len(self.requests)
        turn = self.turns.pop(0) if self.turns else {"text": "(no more turns)"}
        content = [{"type": "thinking", "thinking": turn.get("thinking", f"plan {n}"),
                    "signature": f"sig-{n}=="}]
        if "text" in turn:
            content.append({"type": "text", "text": turn["text"]})
        if "tool" in turn:
            content.append({"type": "tool_use", "id": f"toolu_{n}", "name": "execute_cadquery",
                            "input": {"code": turn["tool"], "rationale": f"r{n}"}})
        stop = turn.get("stop") or ("tool_use" if "tool" in turn else "end_turn")
        message = {"id": f"msg_{n}", "type": "message", "role": "assistant",
                   "model": turn.get("served_by", body["model"]), "content": content,
                   "stop_reason": stop, "stop_details": turn.get("stop_details"),
                   "usage": dict(USAGE, cache_read_input_tokens=1800 * (n > 1),
                                 cache_creation_input_tokens=1800 if n == 1 else 600)}
        return httpx2.Response(200, text=_sse(message),
                               headers={"content-type": "text/event-stream"})

    def adapter(self) -> cb.ClaudeChatAdapter:
        http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self.handler))
        return cb.make_client("test-key", http_client=http)

    def body(self, i=-1):
        return self.requests[i]["body"]


def fake_runner(calls):
    def run(code, *, out_dir, stem, timeout_s=None):
        calls.append(code)
        ok = "fillet(4)" in code
        geometry = {"bounding_box_mm": {"x": 40.0, "y": 30.0, "z": 6.0}, "volume_mm3": 7186.3,
                    "solid_count": 1, "is_valid": True}
        return {"ok": ok, "built": ok, "error_type": None if ok else "StdFail_NotDone",
                "error": None if ok else "BRep_API: command not done",
                "failing_line": None if ok else {"line": 2, "code": code.splitlines()[1]},
                "hint": None if ok else "halve the radius", "problems": [], "warnings": [],
                "traceback": None if ok else "Traceback ...\nStdFail_NotDone", "code": code,
                "files": {"stl": f"{stem}.stl", "step": f"{stem}.step"} if ok else {},
                "geometry": geometry if ok else None, "duration_s": 0.1}
    return run


@pytest.fixture
def runner(monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "execute_cadquery_code", fake_runner(calls))
    return calls


def run(fake, prompt="40 x 30 x 6 plate, R4 corners", image=None, **cfg):
    cfg.setdefault("max_repairs", 3)
    cfg.setdefault("model", fake.model)
    events = list(run_agent(prompt, image, client=fake.adapter(),
                            config=AgentConfig(provider="anthropic", **cfg)))
    return events, events[-1]


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


# --------------------------------------------------------------------------------------
def test_repair_loop_on_claude(runner):
    fake = FakeClaude([{"tool": BAD}, {"tool": GOOD}, {"text": "40 x 30 x 6 plate, R4."}])
    events, final = run(fake, self_check=False)
    assert final["ok"] and final["attempts"] == 2 and final["provider"] == "anthropic"
    assert final["text"] == "40 x 30 x 6 plate, R4."
    assert runner == [BAD, GOOD]

    first = fake.body(0)
    assert first["model"] == "claude-opus-5-5" and first["stream"] is True
    assert first["thinking"] == {"type": "adaptive", "display": "summarized",
                                 "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    assert first["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert first["tools"][0]["strict"] is True
    assert first["tools"][0]["input_schema"]["additionalProperties"] is False
    assert set(first["tools"][0]["input_schema"]["required"]) == {"code", "rationale"}
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["cache_control"] == {"type": "ephemeral"}
    assert first["fallbacks"] == "default"
    assert "temperature" not in first
    assert first["output_config"] == {"effort": "high"}  # pinned: Opus 5.5 defaults to medium
    betas = fake.requests[0]["headers"]["anthropic-beta"]
    assert cb.FALLBACK_BETA in betas and cb.BINDING_BETA in betas
    headers = fake.requests[0]["headers"]
    assert "test-key" in (headers.get("x-api-key"), headers.get("authorization", "").split()[-1])
    assert "x-grok-conv-id" not in fake.requests[0]["headers"]

    # The failure goes back as an error tool_result in one user turn.
    second = fake.body(1)
    reply = second["messages"][2]
    assert reply["role"] == "user" and reply["content"][0]["type"] == "tool_result"
    assert reply["content"][0]["tool_use_id"] == "toolu_1" and reply["content"][0]["is_error"]
    report = json.loads(reply["content"][0]["content"])
    assert report["error_type"] == "StdFail_NotDone" and report["hint"] == "halve the radius"
    # The summary call may not run tools.
    assert fake.body(-1)["tool_choice"] == {"type": "none"}

    # Reasoning summaries reach the event stream and the attempt history.
    assert [e["text"] for e in events if e["type"] == "reasoning"][:2] == ["plan 1", "plan 2"]
    assert [h["reasoning"] for h in final["history"]] == ["plan 1", "plan 2"]


def test_history_is_append_only_with_thinking_replayed_verbatim(runner):
    fake = FakeClaude([{"tool": BAD}, {"tool": BAD.replace("20", "15")}, {"tool": GOOD},
                       {"text": "done"}])
    _, final = run(fake, self_check=False)
    assert final["ok"] and final["attempts"] == 3
    bodies = [r["body"] for r in fake.requests]
    for before, after in zip(bodies, bodies[1:]):
        assert _canon(before["system"]) == _canon(after["system"])
        assert _canon(before["tools"]) == _canon(after["tools"])
        n = len(before["messages"])
        assert _canon(after["messages"][:n]) == _canon(before["messages"])  # byte-identical prefix
    # The assistant turn goes back exactly as streamed: thinking + signature, then tool_use.
    assistant = bodies[1]["messages"][1]
    assert assistant["role"] == "assistant"
    assert assistant["content"][0] == {"type": "thinking", "thinking": "plan 1",
                                       "signature": "sig-1=="}
    assert assistant["content"][1]["type"] == "tool_use"
    assert assistant["content"][1]["id"] == "toolu_1"


def test_usage_and_cost_count_cache_writes_and_thinking(runner):
    fake = FakeClaude([{"tool": GOOD}, {"text": "done"}])
    _, final = run(fake, self_check=False)
    u = final["usage"]
    # per request: 50 uncached + cache write + cache read; output includes thinking
    assert u["prompt_tokens"] == (50 + 1800) + (50 + 600 + 1800)
    assert u["cache_write_tokens"] == 2400 and u["cached_tokens"] == 1800
    assert u["output_tokens"] == 1400 and u["reasoning_tokens"] == 800
    p_in, p_write, p_read, p_out = cb.PRICES["claude-opus-5-5"]
    expected = (100 * p_in + 2400 * p_write + 1800 * p_read + 1400 * p_out) / 1e6
    assert final["cost_usd"] == pytest.approx(expected, abs=1e-4)
    assert estimate_cost_usd(u, cb.PRICES["claude-opus-5-5"]) == final["cost_usd"]


def test_nudge_uses_auto_not_forced_tool_choice(runner):
    fake = FakeClaude([{"text": "Which material?"}, {"tool": GOOD}, {"text": "done"}])
    events, final = run(fake, self_check=False)
    assert final["ok"]
    second = fake.body(1)
    assert second["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert second["messages"][-1] == {"role": "user", "content": agent.NUDGE}
    # The text-only turn is replayed with its thinking block, not rebuilt from the text.
    assert second["messages"][1]["content"][0]["signature"] == "sig-1=="
    assert any(e["type"] == "notice" and "asking Claude" in e["text"] for e in events)


def test_truncated_tool_input_is_not_executed(runner):
    fake = FakeClaude([{"tool": BAD[:40], "stop": "max_tokens"}, {"tool": GOOD}, {"text": "ok"}])
    _, final = run(fake, self_check=False)
    assert final["ok"] and runner == [GOOD]  # the cut-off script never ran
    reply = json.loads(fake.body(1)["messages"][2]["content"][0]["content"])
    assert reply["error_type"] == "InvalidArguments"


def test_refusal_runs_no_tool_and_is_reported(runner):
    refusal = {"tool": GOOD, "stop": "refusal",
               "stop_details": {"type": "refusal", "category": "cyber", "explanation": "x"}}
    fake = FakeClaude([refusal, dict(refusal)])
    events, final = run(fake)
    assert not final["ok"] and runner == []
    assert "declined" in final["text"] and "cyber" in final["text"]
    assert any(e["type"] == "notice" and "declined" in e["text"] for e in events)
    # the replayed refusal turn carries no tool_use block without a result
    replayed = fake.body(1)["messages"][1]["content"]
    assert all(b["type"] != "tool_use" for b in replayed)


def test_fallback_and_dropped_thinking_are_noticed(runner):
    fake = FakeClaude([{"tool": GOOD, "served_by": "claude-opus-5"}, {"text": "ok"}])
    events, final = run(fake, self_check=False)
    notices = [e["text"] for e in events if e["type"] == "notice"]
    assert final["ok"] and any("Served by claude-opus-5" in n for n in notices)


def test_sketch_becomes_a_base64_image_block_before_the_text(runner, tmp_path):
    from PIL import Image
    path = tmp_path / "sketch.png"
    Image.new("RGB", (64, 32), "white").save(path)
    fake = FakeClaude([{"tool": GOOD}, {"text": "ok"}])
    _, final = run(fake, prompt="flange per sketch", image=path, self_check=False)
    content = fake.body(0)["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["type"] == "base64"
    assert content[0]["source"]["media_type"] == "image/jpeg"
    assert content[1] == {"type": "text", "text": "flange per sketch"}


def test_haiku_has_no_server_fallback_and_effort_maps_to_output_config(runner):
    fake = FakeClaude([{"tool": GOOD}, {"text": "ok"}], model="claude-haiku-5-5")
    events, final = run(fake, self_check=False, reasoning_effort="low", temperature=0.3)
    body = fake.body(0)
    assert "fallbacks" not in body and body["output_config"] == {"effort": "low"}
    assert cb.FALLBACK_BETA not in fake.requests[0]["headers"].get("anthropic-beta", "")
    assert any(e["type"] == "notice" and "temperature" in e["text"] for e in events)
    assert final["reasoning_effort"] == "low"
    p_in, p_write, p_read, p_out = cb.PRICES["claude-haiku-5-5"]
    assert final["cost_usd"] < 0.01


def test_auth_error_tells_how_to_sign_in(runner):
    fake = FakeClaude([], status=401)
    _, final = run(fake)
    assert not final["ok"] and "HTTP 401" in final["text"]
    assert "ANTHROPIC_API_KEY" in final["text"] and "ant auth login" in final["text"]


def test_provider_resolution(monkeypatch):
    assert agent.resolve_provider("claude") == "anthropic"
    assert agent.resolve_provider(None, "claude-sonnet-5-5") == "anthropic"
    assert agent.resolve_provider(None, "grok-4.7") == "xai"
    assert agent.resolve_provider() == "xai"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert agent.resolve_provider() == "anthropic"
    monkeypatch.setenv("CAD_PROVIDER", "xai")
    assert agent.resolve_provider() == "xai"


def test_price_overrides(monkeypatch):
    assert cb.prices_for("claude-unknown") is None
    monkeypatch.setenv("CAD_CLAUDE_PRICE_OUTPUT", "1.5")
    assert cb.prices_for("claude-opus-5-5") == (4.0, 5.0, 0.2, 1.5)


def test_rendering_is_deterministic():
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"},
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": "t1", "type": "function",
                                 "function": {"name": "execute_cadquery",
                                              "arguments": '{"code": "x"}'}}]},
                {"role": "tool", "tool_call_id": "t1", "content": '{"ok": true}'},
                {"role": "tool", "tool_call_id": "t2", "content": '{"ok": false}'}]
    a = cb.to_claude_messages(messages)
    b = cb.to_claude_messages(copy.deepcopy(messages))
    assert _canon(a) == _canon(b)
    system, out = a
    assert system[0]["text"] == "S" and [m["role"] for m in out] == ["user", "assistant", "user"]
    assert [blk.get("is_error", False) for blk in out[2]["content"]] == [False, True]
