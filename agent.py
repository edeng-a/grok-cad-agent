#!/usr/bin/env python3
"""agent.py — text/sketch → CadQuery agent with a self-correction loop (Grok or Claude).

One loop, three steps:

    prompt (+ optional hand-sketch photo)
        └─► the model writes a CadQuery script and calls the client tool `execute_cadquery`
                └─► cad_exec.py runs it locally in a subprocess
                        ├─ success → STL + STEP, bounding box, volume, single-solid/validity check
                        └─ failure → error, failing line, repair hint and traceback go back
                                     to the model, up to 3 repairs

Why a client-side tool: the model stops when it wants code executed and hands the call to us,
so the geometry kernel stays on the user's machine and every artifact is verifiable.

Providers: xAI Grok through its OpenAI-compatible endpoint (the `openai` SDK), and Anthropic
Claude through the Messages API (the `anthropic` SDK, see claude_backend.py). The loop below is
the same for both; only the client, the request headers and the price table differ.

Library use:
    from agent import run_agent
    for event in run_agent("L-bracket, 80x50x6, 4x M4 holes"):
        ...
CLI:
    python agent.py "4-hole flange, OD 120, bore 40" --out outputs
    python agent.py "4-hole flange, OD 120, bore 40" --provider anthropic
    python agent.py --demo flange            # no API key needed
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

ROOT = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    """Load .env before any setting below is read. Real environment variables always win."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # python-dotenv is optional
        return
    load_dotenv(ROOT / ".env")
    load_dotenv(Path.cwd() / ".env")


_load_dotenv()  # must run before the settings below and before cad_exec reads CAD_TIMEOUT_S

from cad_exec import MAX_TRACEBACK_CHARS, execute_cadquery_code  # noqa: E402
from parts import BY_KEY  # noqa: E402


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name) or default)
    except ValueError:
        return default


def _env_optional_float(name: str) -> Optional[float]:
    try:
        return float(_env(name)) if _env(name) else None
    except ValueError:
        return None


# --------------------------------------------------------------------------------------
# Configuration (every value can be overridden in .env, see .env.example)
# --------------------------------------------------------------------------------------
DEFAULT_BASE_URL = _env("XAI_BASE_URL", "https://api.x.ai/v1")
DEFAULT_MODEL = _env("XAI_MODEL", "grok-4.7")
DEFAULT_CLAUDE_MODEL = _env("CAD_CLAUDE_MODEL", "claude-opus-5-5")
DEFAULT_CLAUDE_MAX_TOKENS = int(_env_float("CAD_CLAUDE_MAX_TOKENS", 32000))
CLAUDE_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")  # UI / bench menu
PROVIDER_LABELS = {"xai": "Grok", "anthropic": "Claude"}
PROVIDER_KEY_ENV = {"xai": "XAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
DEFAULT_MAX_REPAIRS = int(min(max(_env_float("CAD_MAX_REPAIRS", 3), 0), 6))
# Optional sampling knobs. Unset = the model's own default. If the server rejects one,
# the request is sent again without it (see _create_completion).
DEFAULT_TEMPERATURE = _env_optional_float("CAD_TEMPERATURE")
# Effort when none is passed: XAI_REASONING_EFFORT (Grok) / CAD_CLAUDE_EFFORT (Claude), read per
# run (see run_agent), else DEFAULT_EFFORT. Claude is pinned to "high": geometry is
# intelligence-sensitive work, and Opus 5.5's own default is only "medium". Grok: model default.
EFFORT_ENV = {"xai": "XAI_REASONING_EFFORT", "anthropic": "CAD_CLAUDE_EFFORT"}
DEFAULT_EFFORT = {"xai": None, "anthropic": "high"}
DEFAULT_REQUEST_TIMEOUT_S = _env_float("XAI_TIMEOUT_S", 600.0)  # reasoning calls can be slow
DEFAULT_SELF_CHECK = _env("CAD_SELF_CHECK", "1").lower() not in {"0", "false", "no", "off"}

# grok-4.7 list prices in USD per million tokens (input / cached input / output). Reasoning
# tokens are billed as output. Used only for the cost estimate; override when prices move.
PRICE_INPUT_PER_MTOK = _env_float("XAI_PRICE_INPUT", 2.0)
PRICE_CACHED_INPUT_PER_MTOK = _env_float("XAI_PRICE_CACHED_INPUT", 0.5)
PRICE_OUTPUT_PER_MTOK = _env_float("XAI_PRICE_OUTPUT", 6.0)

EXAMPLES_DIR = ROOT / "examples"

SYSTEM_PROMPT = """\
You are a senior mechanical design engineer who writes CadQuery 2.x (Python).
You turn a part description, optionally with a photo of a hand sketch, into ONE parametric
CadQuery script, run it with the `execute_cadquery` tool, and repair it from the real
execution report until it builds and passes the geometry checks.

# Contract (the runner enforces it)
- Units are millimetres. The part sits on the XY plane (min z = 0) and grows in +Z; round
  parts are centred on the Z axis. box() and cylinder() are centred by default, so pass
  centered=(True, True, False) when the base must sit on z = 0.
- One complete Python 3 script per call. Allowed imports: `import cadquery as cq`,
  `import math`, `import numpy as np`. No other imports, no file or OS access, no
  exporters, no show_object(): the runner exports STL and STEP itself.
- Assign the finished part, a single solid, to a top-level variable named `result`.
- Named parameters at the top with units in comments, one short comment per feature,
  under ~120 lines. A plain sequence of features beats clever helper functions.

# Modelling playbook (what builds the first time)
1. Base body first: box, cylinder, or a closed 2D profile (rect, circle, slot2D,
   polyline(...).close()) extruded or revolved.
2. Bosses and ribs: union them and let each overlap the body by 0.1-1 mm. Bodies that only
   touch stay separate solids and fail the check.
3. Holes and pockets: draw on `.faces(">Z").workplane()` or on
   `cq.Workplane("XY").workplane(offset=z)`; use hole(d), cboreHole(d, cbore_d, depth) or
   cskHole(d, csk_d, 90) with pushPoints / rarray(dx, dy, nx, ny) / polarArray(r, 0, 360, n).
   Cutting tools overshoot the material by 1 mm on each side (no coincident faces).
4. Fillets and chamfers last, on explicitly selected edges ('|Z', '>Z', '%CIRCLE',
   .faces(">Z").edges()), radius below half of the thinnest wall next to the edge. Never
   .edges().fillet() on everything.
5. `.faces(sel).workplane()` needs exactly one planar face (or coplanar faces).
6. Plane axes: "XY" local x->X, y->Y, extrudes +Z. "XZ" local x->X, y->Z, extrudes -Y.
   "YZ" local x->Y, y->Z, extrudes +X.
7. Real API only. Rounded plate: cq.Workplane("XY").rect(w, h).extrude(t).edges("|Z").fillet(r).

# Missing information
Never ask questions. Choose standard values for anything unspecified (ISO 273 medium
clearance holes: M3 3.4, M4 4.5, M5 5.5, M6 6.6, M8 9.0 mm; 0.5 mm edge breaks) and list
each assumption in the tool call's `rationale`. With a sketch photo, take layout and
proportions from the image; dimensions in the text win, legible numbers on the sketch fill
the gaps.

# Working with the tool
- Always call `execute_cadquery`; never answer with code in a chat message.
- ok=false: read error_type, failing_line and hint, change the failing feature (smaller
  radius, another selector, an overshooting cutter) and send the whole corrected script.
  Keep what worked. Never resend an unchanged script.
- ok=true: compare bounding_box_mm (with min/max) against the overall size and position
  you intended; the kernel adds up to ~0.15 mm. If a size, position or feature is wrong, fix
  it and call the tool once more. Otherwise reply without a tool call, in 2-4 sentences:
  what was modelled, key dimensions, assumptions, and the check results.
"""

TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "execute_cadquery",
            "description": (
                "Run a complete CadQuery script locally, export STL/STEP and check the solid. "
                "On success returns geometry: bounding box with min/max corners, volume, area, "
                "solid count, BRep validity and an independent mesh check. On failure returns "
                "error_type, error, the failing line, a repair hint and the traceback. The "
                "script must assign the finished single solid to `result`."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": (
                            "Complete script. Imports: cadquery as cq, math, numpy as np. "
                            "Assign the finished solid to `result`."
                        ),
                    },
                    "rationale": {
                        "type": "string",
                        "description": "1-2 sentences: the approach or what changed, plus "
                                       "any dimension you assumed.",
                    },
                },
                "required": ["code"],
            },
        },
    }
]

NUDGE = (
    "You have not called execute_cadquery yet. Do not ask questions: choose standard values "
    "for anything unspecified, list them in `rationale`, and call execute_cadquery now with "
    "the complete script."
)

# Demo prompts are the benchmark prompts (parts.py), so demo, bench and catalog agree.
DEMO_PRESETS: Dict[str, Dict[str, str]] = {
    "l_bracket": {
        "label": "L-bracket · 80×50×6 base, 4× M4 holes",
        "prompt": BY_KEY["l_bracket"].prompt,
        "plan": (
            "Two boxes unioned on the XZ corner, then cut with two hole patterns: a vertical "
            "pattern through the base and a horizontal one through the leg on the YZ plane. "
            "The leg top gets a 1 mm chamfer."
        ),
        "summary": (
            "L-bracket built from a base plate and an upright leg, with 4x M4 (4.5 mm) "
            "through-holes in the base and 2x in the leg. The test suite compares its volume "
            "and bounding box with the hand-checked values in the README."
        ),
    },
    "shaft_collar": {
        "label": "Stepped shaft collar · Ø30/Ø22, Ø12 bore",
        "prompt": BY_KEY["shaft_collar"].prompt,
        "plan": (
            "Two coaxial cylinders unioned, one Ø12 through-bore subtracted, then a 0.6 mm "
            "chamfer applied to the circular edges."
        ),
        "summary": (
            "Stepped collar as nominal: Ø30 x 12 mm plus Ø22 x 8 mm, Ø12 bore through, "
            "0.6 mm chamfers. Its volume is checked by hand in the README (cylinders minus the "
            "bore, chamfer rings by Pappus) and compared with the build in the test suite."
        ),
    },
    "flange": {
        "label": "4-hole flange · OD 120, PCD 90, Ø40 bore",
        "prompt": BY_KEY["flange"].prompt,
        "plan": (
            "Plate plus hub unioned on the Z axis, a Ø40 bore cut through both, four Ø14 "
            "holes on a 90 mm bolt circle at 45/135/225/315 degrees."
        ),
        "summary": (
            "Flange with a 12 mm plate, Ø70 x 8 mm hub, Ø40 through-bore and 4x Ø14 holes on "
            "a 90 mm PCD. Cross-checked with trimesh: mesh volume should match the BRep "
            "volume within a fraction of a percent and the mesh should be watertight."
        ),
    },
}


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------
ImageInput = Union[str, "os.PathLike[str]", bytes, None]
MAX_SKETCH_PIXELS = 40_000_000  # a 10 MB upload can still decode to gigabytes


def _encode_image(image: Union[str, "os.PathLike[str]", bytes], max_side: int = 1568) -> str:
    """Return a JPEG data-URI of the sketch: upright (EXIF), flattened on white, <= max_side."""
    from PIL import Image, ImageOps

    data = bytes(image) if isinstance(image, (bytes, bytearray)) else Path(image).read_bytes()
    with Image.open(io.BytesIO(data)) as raw:
        if raw.width * raw.height > MAX_SKETCH_PIXELS:  # header only: decoded nothing yet
            raise ValueError(f"The sketch is {raw.width} x {raw.height} px; keep it under "
                             f"{MAX_SKETCH_PIXELS // 1_000_000} megapixels.")
        img = ImageOps.exif_transpose(raw)  # phone photos are often stored sideways
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")  # transparent PNG would otherwise turn black
            img = Image.new("RGB", rgba.size, "white")
            img.paste(rgba, mask=rgba.getchannel("A"))
        else:
            img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def build_user_message(prompt: str, image: ImageInput = None) -> Dict[str, Any]:
    """Text-only prompts stay a plain string; sketches become a multimodal content list."""
    prompt = (prompt or "").strip()
    if image is None or (not isinstance(image, (bytes, bytearray)) and not str(image)):
        return {"role": "user", "content": prompt}
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": prompt or "Model the part shown in this sketch."},
            {"type": "image_url", "image_url": {"url": _encode_image(image), "detail": "high"}},
        ],
    }


_CODE_FENCE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL)


def extract_code_block(text: Optional[str]) -> Optional[str]:
    """Fallback for models that answer with a fenced script instead of a tool call."""
    if not text:
        return None
    matches = _CODE_FENCE.findall(text)
    if not matches:
        return None
    code = max(matches, key=len).strip()
    return code if "result" in code else None


def _normalise(code: str) -> str:
    return "\n".join(line.rstrip() for line in code.strip().splitlines()
                     if line.strip() and not line.strip().startswith("#"))


def _tool_result_for_model(result: Dict[str, Any], attempt: int, max_attempts: int,
                           may_revise: bool) -> str:
    """Trim the runner's report to what the model needs to repair or to summarise."""
    payload: Dict[str, Any] = {"ok": result["ok"], "attempt": f"{attempt}/{max_attempts}"}
    if result.get("geometry"):
        payload["geometry"] = result["geometry"]
    if result["ok"]:
        if result.get("warnings"):
            payload["notes"] = result["warnings"]
        payload["next"] = (
            "Compare bounding_box_mm with the size and position you intended. If something is "
            "wrong, fix it and call execute_cadquery once more; otherwise reply with the "
            "summary and no tool call." if may_revise else
            "Reply with the summary and no tool call."
        )
    else:
        for key in ("error_type", "error", "failing_line", "problems", "hint"):
            if result.get(key):
                payload[key] = result[key]
        tb = result.get("traceback") or ""
        payload["traceback"] = tb[-MAX_TRACEBACK_CHARS:]  # keep the tail: the exception line
        payload["attempts_left"] = max(0, max_attempts - attempt)
    return json.dumps(payload, ensure_ascii=False)


# --- usage and cost -------------------------------------------------------------------
_USAGE_KEYS = ("prompt_tokens", "cached_tokens", "cache_write_tokens", "completion_tokens",
               "reasoning_tokens", "output_tokens", "total_tokens")


def _get(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _add_usage(acc: Dict[str, int], usage: Any) -> None:
    if usage is None:
        return
    prompt = _int(_get(usage, "prompt_tokens"))
    completion = _int(_get(usage, "completion_tokens"))
    total = _int(_get(usage, "total_tokens"))
    cached = _int(_get(_get(usage, "prompt_tokens_details") or {}, "cached_tokens"))
    cache_write = _int(_get(usage, "cache_write_tokens"))  # Claude only: billed at 1.25x input
    reasoning = _int(_get(_get(usage, "completion_tokens_details") or {}, "reasoning_tokens"))
    # xAI reports reasoning tokens outside completion_tokens (but inside total_tokens);
    # OpenAI reports them inside. total - prompt is the billed output either way.
    output = max(total - prompt, completion) if total else completion + reasoning
    for key, value in (("prompt_tokens", prompt), ("cached_tokens", cached),
                       ("cache_write_tokens", cache_write), ("completion_tokens", completion),
                       ("reasoning_tokens", reasoning), ("output_tokens", output),
                       ("total_tokens", total or prompt + output)):
        acc[key] += value


Prices = Tuple[float, float, float, float]  # USD per Mtok: input, cache write, cache read, output


def price_table(provider: str, model: str) -> Optional[Prices]:
    """List prices for the cost estimate; None when the model has no known price."""
    if provider == "anthropic":
        from claude_backend import prices_for
        return prices_for(model)
    return (PRICE_INPUT_PER_MTOK, PRICE_INPUT_PER_MTOK, PRICE_CACHED_INPUT_PER_MTOK,
            PRICE_OUTPUT_PER_MTOK)


def estimate_cost_usd(usage: Dict[str, int], prices: Optional[Prices] = None) -> float:
    p_in, p_write, p_read, p_out = prices or price_table("xai", DEFAULT_MODEL)
    write = usage.get("cache_write_tokens", 0)
    uncached = max(usage["prompt_tokens"] - usage["cached_tokens"] - write, 0)
    return round((uncached * p_in + write * p_write + usage["cached_tokens"] * p_read
                  + usage["output_tokens"] * p_out) / 1e6, 4)


# --- API ------------------------------------------------------------------------------
def resolve_provider(provider: Optional[str] = None, model: Optional[str] = None) -> str:
    """'xai' or 'anthropic': explicit choice, else CAD_PROVIDER, else the model name, else
    whichever API key is set, else xai."""
    name = (provider or _env("CAD_PROVIDER")).strip().lower()
    if name in ("anthropic", "claude"):
        return "anthropic"
    if name in ("xai", "grok"):
        return "xai"
    model = (model or "").lower()
    if model.startswith("claude"):
        return "anthropic"
    if model.startswith("grok"):
        return "xai"
    if _env("XAI_API_KEY"):
        return "xai"
    if _env("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "xai"


def default_model(provider: str) -> str:
    return DEFAULT_CLAUDE_MODEL if provider == "anthropic" else DEFAULT_MODEL


@dataclass
class AgentConfig:
    api_key: Optional[str] = None
    model: Optional[str] = None             # None = the provider's default model
    provider: Optional[str] = None          # "xai" | "anthropic"; None = resolve_provider()
    base_url: Optional[str] = None          # None = the provider's default endpoint
    max_repairs: int = DEFAULT_MAX_REPAIRS
    temperature: Optional[float] = DEFAULT_TEMPERATURE
    reasoning_effort: Optional[str] = None  # None = EFFORT_ENV for the provider, else default
    request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S
    timeout_s: Optional[float] = None  # per CadQuery run; None = CAD_TIMEOUT_S or 90 s
    self_check: bool = DEFAULT_SELF_CHECK
    out_dir: Path = Path("outputs")
    stem: str = "part"


def _client(config: AgentConfig):
    if resolve_provider(config.provider, config.model) == "anthropic":
        from claude_backend import make_client  # anthropic SDK, imported lazily

        # Without a key the SDK resolves ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an
        # `ant auth login` profile itself.
        return make_client(config.api_key, timeout=config.request_timeout_s,
                           max_tokens=DEFAULT_CLAUDE_MAX_TOKENS,
                           base_url=config.base_url or _env("CAD_CLAUDE_BASE_URL") or None)
    if not config.api_key:
        raise RuntimeError(
            "No XAI_API_KEY. Put it in .env (see .env.example) or pass --api-key / the "
            "sidebar field, or use Claude with --provider anthropic. Run with --demo to try "
            "the pipeline without a key."
        )
    from openai import OpenAI  # imported lazily so --demo works without the SDK

    return OpenAI(api_key=config.api_key, base_url=config.base_url or DEFAULT_BASE_URL,
                  timeout=config.request_timeout_s, max_retries=2)


def list_models(api_key: Optional[str], base_url: Optional[str] = None,
                provider: Optional[str] = None) -> List[str]:
    """Model ids this key can use (GET /v1/models). A cheap connection test: no tokens."""
    provider = resolve_provider(provider)
    client = _client(AgentConfig(api_key=api_key or _env(PROVIDER_KEY_ENV[provider]) or None,
                                 base_url=base_url, provider=provider, request_timeout_s=20))
    return sorted(m.id for m in client.models.list())


def _auth_hint(provider: str, text: str) -> str:
    low = text.lower()
    if "401" in text or "authentication" in low or "api key" in low or "api_key" in low:
        if provider == "anthropic":
            return (" Set ANTHROPIC_API_KEY (in .env or the environment), or sign in once with "
                    "`ant auth login`.")
        return " Check XAI_API_KEY (console.x.ai)."
    return ""


def api_error_text(exc: Exception) -> str:
    """Readable API error. xAI answers {"code": ..., "error": "<reason>"}, which the openai
    SDK keeps in exc.body while str(exc) is only "Error code: 400"."""
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    detail = body.get("error", body) if isinstance(body, dict) else body
    if isinstance(detail, dict):
        detail = detail.get("message") or json.dumps(detail)
    detail = str(detail or "").strip()
    if not detail:
        detail = (getattr(getattr(exc, "response", None), "text", "") or str(exc)).strip()
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "") + f": {detail[:500]}"


_SHEDDABLE = ("temperature", "reasoning_effort", "parallel_tool_calls")


def _rejected_param(exc: Exception, request: Dict[str, Any]) -> Optional[str]:
    """Optional parameter a 400/422 complains about (snake_case or camelCase), if any."""
    if getattr(exc, "status_code", None) not in (400, 422):
        return None
    message = re.sub(r"[^a-z]", "", api_error_text(exc).lower())
    for name in _SHEDDABLE:
        if name in request and name.replace("_", "") in message:
            return name
    if request.get("tool_choice") == "required" and "toolchoice" in message:
        return "tool_choice=required"
    return None


def _create_completion(client: Any, request: Dict[str, Any], dropped: set) -> Any:
    """chat.completions.create that sheds optional parameters the server rejects."""
    while True:
        payload = {k: v for k, v in request.items() if k not in dropped}
        if "tool_choice=required" in dropped and payload.get("tool_choice") == "required":
            payload["tool_choice"] = "auto"
        try:
            return client.chat.completions.create(**payload)
        except Exception as exc:  # noqa: BLE001 - re-raised unless a parameter can be shed
            name = _rejected_param(exc, payload)
            if name is None or name in dropped:
                raise
            dropped.add(name)


def _local_summary(result: Dict[str, Any], attempt: int) -> str:
    g = result.get("geometry") or {}
    bb = g.get("bounding_box_mm") or {}
    return (f"Built on attempt {attempt}: {bb.get('x')} × {bb.get('y')} × {bb.get('z')} mm, "
            f"{g.get('volume_mm3')} mm³, {g.get('solid_count')} solid, BRep valid "
            f"{g.get('is_valid')}.")


# --------------------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------------------
def run_agent(
    prompt: str,
    image_path: ImageInput = None,
    *,
    config: Optional[AgentConfig] = None,
    client: Any = None,
    **kwargs: Any,
) -> Iterator[Dict[str, Any]]:
    """Run the agent and yield events as they happen.

    Event types: "assistant_text", "reasoning", "notice", "repair", "tool_call",
    "tool_result", "usage", "final". The final event carries the whole result: ok, partial,
    code, files, geometry, attempts, history (one entry per executed attempt), usage and cost.
    ``image_path`` may be a path or the raw bytes of a PNG/JPEG/WEBP sketch.
    """
    cfg = config or AgentConfig(**kwargs)
    cfg.provider = resolve_provider(cfg.provider, cfg.model)
    cfg.model = cfg.model or default_model(cfg.provider)
    cfg.api_key = cfg.api_key or _env(PROVIDER_KEY_ENV[cfg.provider]) or None
    cfg.reasoning_effort = (cfg.reasoning_effort or _env(EFFORT_ENV[cfg.provider])
                            or DEFAULT_EFFORT[cfg.provider])
    label = PROVIDER_LABELS[cfg.provider]
    prices = price_table(cfg.provider, cfg.model)
    started = time.time()
    run_id = uuid.uuid4().hex  # x-grok-conv-id: keeps one Grok run on one cache server
    max_attempts = 1 + max(0, int(cfg.max_repairs))
    usage = dict.fromkeys(_USAGE_KEYS, 0)
    history: List[Dict[str, Any]] = []
    seen: Dict[str, Dict[str, Any]] = {}  # normalised code -> result
    state: Dict[str, Any] = {"attempts": 0, "best": None, "best_attempt": 0, "fallback": None,
                             "last_error": None, "revisions": 0, "last_text": "",
                             "reasoning": None}
    summary_text = ""
    api_calls = 0
    dropped: set = set()
    force_tool = nudged = False

    def final_event(error: Optional[str] = None) -> Dict[str, Any]:
        best, fallback = state["best"], state["fallback"]
        chosen = best or fallback or state["last_error"]
        built = bool(chosen and chosen.get("built"))
        if best is not None:
            text = summary_text or _local_summary(best, state["best_attempt"])
        elif error or chosen:
            text = error or chosen.get("error") or "The agent stopped without a buildable model."
        elif state["last_text"]:
            text = f"{label} replied without running a script: {state['last_text'][:600]}"
        else:
            text = "The agent stopped without a buildable model."
        cost = estimate_cost_usd(usage, prices or (0.0, 0.0, 0.0, 0.0))
        return {
            "type": "final", "ok": best is not None, "partial": best is None and built,
            "demo": False, "text": text, "error": None if best is not None else text,
            "provider": cfg.provider, "reasoning_effort": cfg.reasoning_effort,
            "code": (chosen or {}).get("code"), "result": chosen,
            "geometry": chosen.get("geometry") if built else None,
            "files": chosen.get("files") if built else None,
            "warnings": (chosen or {}).get("warnings") or [],
            "attempts": state["attempts"], "max_attempts": max_attempts, "history": history,
            "model": cfg.model, "usage": usage, "api_calls": api_calls, "cost_usd": cost,
            "elapsed_s": round(time.time() - started, 2),
        }

    def attempt(code: str, rationale: str) -> Iterator[Dict[str, Any]]:
        """Execute one script; yields events, returns the runner's result."""
        state["attempts"] += 1
        n = state["attempts"]
        if n > 1:
            yield {"type": "repair", "attempt": n, "rationale": rationale}
        yield {"type": "tool_call", "name": "execute_cadquery", "code": code,
               "rationale": rationale, "attempt": n}
        previous = seen.get(_normalise(code))
        if previous is not None and not previous["ok"]:
            result = {**previous, "error_type": "DuplicateScript", "duration_s": 0.0,
                      "error": f"Identical to an earlier attempt that failed with "
                               f"{previous.get('error_type')}: {previous.get('error')}"}
            result["hint"] = "Resubmitting the same script gives the same result. Change the " \
                             "line that failed."
        elif previous is not None:
            result = previous
        else:
            result = execute_cadquery_code(
                code, out_dir=cfg.out_dir,
                stem=cfg.stem if n == 1 else f"{cfg.stem}_try{n}", timeout_s=cfg.timeout_s)
            seen[_normalise(code)] = result
        yield {"type": "tool_result", "result": result, "attempt": n}
        history.append({k: result.get(k) for k in (
            "ok", "built", "error_type", "error", "failing_line", "hint", "problems",
            "warnings", "duration_s", "code", "geometry")}
            | {"attempt": n, "rationale": rationale, "reasoning": state["reasoning"]})
        state["reasoning"] = None  # it belonged to the reply that asked for this run
        if state["best"] is not None:
            state["revisions"] += 1
        if result["ok"]:
            state["best"], state["best_attempt"] = result, n
        elif result.get("built"):
            state["fallback"] = result
        else:
            state["last_error"] = result
        return result

    try:
        client = client or _client(cfg)
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            build_user_message(prompt, image_path),
        ]
    except Exception as exc:  # noqa: BLE001 - missing key, unreadable image
        yield final_event(f"{type(exc).__name__}: {exc}")
        return
    if prices is None:
        yield {"type": "notice", "text": f"No list price known for `{cfg.model}`; the cost "
                                         "estimate shows $0. Set CAD_CLAUDE_PRICE_* to fix it."}

    while api_calls < max_attempts + 4:
        best = state["best"]
        if best is None and state["attempts"] >= max_attempts:
            break
        may_revise = cfg.self_check and state["revisions"] == 0
        summary_only = best is not None and (not may_revise or state["attempts"] >= max_attempts)
        request: Dict[str, Any] = {
            "model": cfg.model,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "none" if summary_only else ("required" if force_tool else "auto"),
            "parallel_tool_calls": False,
        }
        if cfg.provider == "xai":
            request["extra_headers"] = {"x-grok-conv-id": run_id}
        if cfg.temperature is not None:
            request["temperature"] = cfg.temperature
        if cfg.reasoning_effort:
            request["reasoning_effort"] = cfg.reasoning_effort
        before = set(dropped)
        try:
            response = _create_completion(client, request, dropped)
        except Exception as exc:  # noqa: BLE001 - auth, rate limit, network
            if best is not None:  # the part is built; the closing summary is optional
                yield {"type": "notice", "text": f"Summary call failed ({api_error_text(exc)}); "
                                                 "showing the local report instead."}
                break
            error = api_error_text(exc)
            yield final_event(error + _auth_hint(cfg.provider, error))
            return
        for name in sorted(dropped - before):
            yield {"type": "notice", "text": f"The API rejected `{name}`; sent the request "
                                             "again without it."}
        api_calls += 1
        _add_usage(usage, getattr(response, "usage", None))
        force_tool = False
        for note in getattr(response, "notices", None) or []:  # Claude: fallback, refusal, ...
            yield {"type": "notice", "text": note}

        choices = getattr(response, "choices", None) or []
        message = choices[0].message if choices else None
        text = ((getattr(message, "content", None) or "") if message else "").strip()
        tool_calls = list(getattr(message, "tool_calls", None) or []) if message else []
        reasoning = ((getattr(message, "reasoning", None) or "") if message else "").strip()
        if reasoning:  # Claude's summarised thinking for this turn
            state["reasoning"] = reasoning
            yield {"type": "reasoning", "text": reasoning, "provider": label}
        if text:
            state["last_text"] = text
            yield {"type": "assistant_text", "text": text, "provider": label}

        if tool_calls:
            # Built by hand rather than model_dump(): OpenAI-compatible endpoints reject
            # fields they do not know, and the SDK keeps adding them.
            assistant_turn: Dict[str, Any] = {
                "role": "assistant",
                "tool_calls": [
                    {"id": call.id, "type": "function",
                     "function": {"name": call.function.name,
                                  "arguments": call.function.arguments or "{}"}}
                    for call in tool_calls
                ],
            }
            if text:
                assistant_turn["content"] = text
            messages.append(assistant_turn)

            ran = False
            for call in tool_calls:  # every tool_call id gets exactly one tool message
                reply: Optional[str] = None
                name = getattr(call.function, "name", "") or ""
                if name != "execute_cadquery":
                    reply = json.dumps({"ok": False, "error": f"Unknown tool `{name}`. The only "
                                                              "tool is execute_cadquery."})
                elif ran:
                    reply = json.dumps({"ok": False, "error": "Skipped: one script per turn. "
                                                              "Read the result above first."})
                elif summary_only or state["attempts"] >= max_attempts:
                    reply = json.dumps({"ok": False, "error": "Skipped: no attempts left for "
                                                              "this part. Reply with the summary."})
                else:
                    try:
                        args = json.loads(call.function.arguments or "{}")
                        if not isinstance(args, dict):
                            raise ValueError("arguments are not a JSON object")
                    except ValueError as exc:  # JSONDecodeError is a ValueError
                        args = None
                        reply = json.dumps({"ok": False, "error_type": "InvalidArguments",
                                            "error": f"Tool arguments were not valid JSON ({exc}); "
                                                     "the reply may have been cut off. Send the "
                                                     "complete script again."})
                    if args is not None:
                        code = str(args.get("code") or "").strip()
                        rationale = str(args.get("rationale") or "").strip()
                        if not code:
                            reply = json.dumps({"ok": False, "error_type": "MissingCode",
                                                "error": "No `code` argument received."})
                        else:
                            ran = True
                            had_best = state["best"] is not None
                            result = yield from attempt(code, rationale)
                            if had_best and not result["ok"]:
                                reply = json.dumps({"ok": False, "error": result.get("error"),
                                                    "next": f"This revision failed; attempt "
                                                            f"{state['best_attempt']} stays the "
                                                            "result. Reply with its summary and "
                                                            "no tool call."})
                            else:
                                reply = _tool_result_for_model(
                                    result, state["attempts"], max_attempts,
                                    may_revise=bool(result["ok"] and cfg.self_check
                                                    and not had_best
                                                    and state["attempts"] < max_attempts))
                messages.append({"role": "tool", "tool_call_id": call.id, "content": reply})
            continue

        # No tool call.
        if best is not None:  # this is the closing summary
            summary_text = text
            break
        code = extract_code_block(text)
        if code and state["attempts"] < max_attempts:  # accept a fenced script once
            messages.append({"role": "assistant", "content": text})
            result = yield from attempt(code, "code block from the reply")
            messages.append({
                "role": "user",
                "content": "Execution report for the script in your last message:\n"
                + _tool_result_for_model(result, state["attempts"], max_attempts, False)
                + "\nFrom now on call execute_cadquery instead of pasting code.",
            })
            continue
        if not nudged:  # a question or a plan instead of a tool call: ask once, then force
            nudged = force_tool = True
            if text:
                messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": NUDGE})
            yield {"type": "notice", "text": f"No tool call in the reply; asking {label} to run "
                                             "the script."}
            continue
        break

    final = final_event()
    yield {"type": "usage", "usage": usage, "api_calls": api_calls,
           "cost_usd": final["cost_usd"]}
    yield final


# --------------------------------------------------------------------------------------
# Demo mode — same event stream, pre-baked scripts, no API key
# --------------------------------------------------------------------------------------
def run_demo(preset: str = "l_bracket", *, out_dir: Path | str = "outputs",
             timeout_s: Optional[float] = None) -> Iterator[Dict[str, Any]]:
    """Replay a shipped example through the real executor so the UI works without a key."""
    if preset not in DEMO_PRESETS:
        preset = "l_bracket"
    meta = DEMO_PRESETS[preset]
    script = EXAMPLES_DIR / f"{preset}.py"
    started = time.time()

    if not script.exists():
        yield {"type": "final", "ok": False, "partial": False, "demo": True,
               "error": f"Example script missing: {script}", "text": "Example script missing.",
               "attempts": 0, "history": [], "elapsed_s": 0.0}
        return

    code = script.read_text(encoding="utf-8")
    yield {"type": "assistant_text", "demo": True, "provider": "Demo",
           "text": f"Replaying `examples/{preset}.py`, no API call is made.\n\n{meta['plan']}"}
    yield {"type": "tool_call", "name": "execute_cadquery", "code": code,
           "rationale": meta["plan"], "attempt": 1}
    result = execute_cadquery_code(code, out_dir=out_dir, stem=preset, timeout_s=timeout_s)
    yield {"type": "tool_result", "result": result, "attempt": 1}

    yield {"type": "final",
           "ok": result["ok"],
           "partial": not result["ok"] and result.get("built", False),
           "demo": True,
           "text": meta["summary"] if result["ok"] else (result.get("error") or "Build failed."),
           "error": None if result["ok"] else result.get("error"),
           "code": code,
           "result": result,
           "geometry": result.get("geometry"),
           "files": result.get("files"),
           "warnings": result.get("warnings") or [],
           "attempts": 1,
           "max_attempts": 1,
           "history": [{k: result.get(k) for k in ("ok", "built", "error_type", "error",
                                                   "failing_line", "hint", "duration_s", "code")}
                       | {"attempt": 1, "rationale": meta["plan"]}],
           "model": None,
           "usage": dict.fromkeys(_USAGE_KEYS, 0),
           "api_calls": 0,
           "cost_usd": 0.0,
           "elapsed_s": round(time.time() - started, 2)}


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def _print_event(event: Dict[str, Any]) -> None:
    kind = event["type"]
    if kind == "assistant_text":
        who = "demo" if event.get("demo") else (event.get("provider") or "model").lower()
        print(f"\n[{who}] {event['text']}\n")
    elif kind == "reasoning":
        summary = " ".join(event["text"].split())
        print(f"[thinking] {summary[:400]}{'…' if len(summary) > 400 else ''}")
    elif kind == "notice":
        print(f"[note] {event['text']}")
    elif kind == "repair":
        print(f"\n[repair] attempt {event['attempt']} — {event.get('rationale', '')}")
    elif kind == "tool_call":
        print(f"\n[tool] execute_cadquery (attempt {event['attempt']}) "
              f"{len(event['code'].splitlines())} lines")
    elif kind == "tool_result":
        res = event["result"]
        g = res.get("geometry") or {}
        if res.get("built"):
            bb = g["bounding_box_mm"]
            print(f"[{'ok' if res['ok'] else 'check'}] {res['duration_s']}s  "
                  f"bbox {bb['x']}x{bb['y']}x{bb['z']} mm  volume {g['volume_mm3']} mm^3  "
                  f"solids {g['solid_count']}  valid {g['is_valid']}  "
                  f"watertight {(g.get('mesh') or {}).get('watertight')}")
        if not res["ok"]:
            line = res.get("failing_line") or {}
            print(f"[fail] {res.get('error_type')}: {res.get('error')}"
                  + (f"  (line {line.get('line')}: {line.get('code')})" if line else ""))
            if res.get("hint"):
                print(f"[hint] {res['hint']}")
    elif kind == "usage":
        u = event["usage"]
        print(f"[usage] {event['api_calls']} calls, {u['prompt_tokens']} in "
              f"({u['cached_tokens']} cached) / {u['output_tokens']} out "
              f"({u['reasoning_tokens']} reasoning), ~${event['cost_usd']}")
    elif kind == "final":
        status = "SUCCESS" if event["ok"] else ("BUILT, CHECK FAILED" if event.get("partial")
                                                else "FAILED")
        print(f"\n=== {status} in {event['elapsed_s']}s, {event['attempts']} attempt(s) ===")
        for key, path in (event.get("files") or {}).items():
            if path:
                print(f"  {key}: {path}")
        if event.get("text"):
            print(f"  {event['text']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="CAD agent (Grok or Claude) — text/sketch → CadQuery → STL/STEP")
    parser.add_argument("prompt", nargs="?", help="part description")
    parser.add_argument("--image", help="hand-sketch photo (jpg/png/webp)")
    parser.add_argument("--demo", nargs="?", const="l_bracket",
                        choices=list(DEMO_PRESETS), help="run a shipped example, no API key")
    parser.add_argument("--out", default="outputs", help="output directory (default: outputs)")
    parser.add_argument("--provider", default=None,
                        choices=["xai", "grok", "anthropic", "claude"],
                        help="xai = Grok, anthropic = Claude (default: CAD_PROVIDER, else the "
                             "model name, else whichever API key is set)")
    parser.add_argument("--model", default=None,
                        help=f"default: {DEFAULT_MODEL} (Grok) / {DEFAULT_CLAUDE_MODEL} (Claude)")
    parser.add_argument("--max-repairs", type=int, default=DEFAULT_MAX_REPAIRS,
                        help=f"self-correction rounds after the first build (default: {DEFAULT_MAX_REPAIRS})")
    parser.add_argument("--reasoning-effort", default=None,
                        choices=["low", "medium", "high", "xhigh", "max"],
                        help="omit to use the model default (max: Claude only)")
    parser.add_argument("--no-self-check", action="store_true",
                        help="skip the bounding-box self-check after the first good build")
    parser.add_argument("--api-key", default=None,
                        help="API key for the provider (else XAI_API_KEY / ANTHROPIC_API_KEY)")
    parser.add_argument("--json", action="store_true", help="print the final event as JSON")
    args = parser.parse_args(argv)

    if args.demo:
        stream = run_demo(args.demo, out_dir=args.out)
    elif args.prompt or args.image:
        stream = run_agent(
            args.prompt or "",
            args.image,
            config=AgentConfig(api_key=args.api_key, model=args.model, provider=args.provider,
                               max_repairs=args.max_repairs,
                               reasoning_effort=args.reasoning_effort,
                               self_check=DEFAULT_SELF_CHECK and not args.no_self_check,
                               out_dir=Path(args.out)),
        )
    else:
        parser.print_help()
        print("\nExamples:\n  python agent.py --demo flange\n  python agent.py \"4-hole flange, OD 120\"")
        return 2

    final: Optional[Dict[str, Any]] = None
    for event in stream:
        if event["type"] == "final":
            final = event
        if not args.json:
            _print_event(event)

    if args.json and final:
        print(json.dumps(final, indent=2, ensure_ascii=False, default=str))
    return 0 if final and final["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
