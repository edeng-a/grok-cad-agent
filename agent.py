#!/usr/bin/env python3
"""agent.py — Grok-powered text/sketch → CadQuery agent with a self-correction loop.

One loop, three steps:

    prompt (+ optional hand-sketch photo)
        └─► Grok writes a CadQuery script and calls the client tool `execute_cadquery`
                └─► cad_exec.py runs it locally in a subprocess
                        ├─ success → STL + STEP, bounding box, volume, watertight check
                        └─ failure → the real traceback goes back to Grok, up to 3 repairs

Why a client-side tool: Grok stops when it wants code executed and hands the call to us,
so the geometry kernel stays on the user's machine and every artifact is verifiable.

Library use:
    from agent import run_agent
    for event in run_agent("L-bracket, 80x50x6, 4x M4 holes"):
        ...
CLI:
    python agent.py "4-hole flange, OD 120, bore 40" --out outputs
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from cad_exec import DEFAULT_TIMEOUT_S, MAX_TRACEBACK_CHARS, execute_cadquery_code

# --------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------
DEFAULT_BASE_URL = os.getenv("XAI_BASE_URL", "https://api.x.ai/v1")
DEFAULT_MODEL = os.getenv("XAI_MODEL", "grok-4.7")
DEFAULT_MAX_REPAIRS = int(os.getenv("CAD_MAX_REPAIRS", "3"))
DEFAULT_TEMPERATURE = float(os.getenv("CAD_TEMPERATURE", "0.2"))

# grok-4.7 list price, USD per million tokens (docs.grok.com/developers/models).
PRICE_INPUT_PER_MTOK = float(os.getenv("XAI_PRICE_INPUT", "2.0"))
PRICE_OUTPUT_PER_MTOK = float(os.getenv("XAI_PRICE_OUTPUT", "6.0"))

EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"

SYSTEM_PROMPT = """\
You are Grok CAD, a mechanical-design assistant. You turn a part description or a hand
sketch into a parametric CadQuery (Python) program, and you repair that program from real
execution feedback until the geometry builds.

Modelling rules
- Units are millimetres. Put the base of the part on the XY plane and grow it in +Z.
- Write ONE self-contained Python 3 script. The only imports allowed are
  `cadquery as cq`, `math` and `numpy as np`.
- Assign the finished solid to a variable named `result` (a Workplane or a Shape).
- Never call display(), show(), exporters, or touch files: the runner exports STL/STEP.
- Put named parameters at the top (lengths, diameters, fillets) so the part stays
  parametric, and comment each feature.
- Keep the script under ~120 lines and keep the feature tree shallow: a short script that
  builds is worth more than an elegant one that trips the kernel.
- When a dimension is missing, choose a standard value and say which one you chose.
  Reference values: M3 clearance 3.4, M4 clearance 4.5, M5 clearance 5.5, M6 clearance 6.6 mm.
- Mechanical sanity: no zero-thickness walls, no self-intersecting cuts, holes must not
  break through an edge, fillets/chamfers must be smaller than the material around them.

Working with the tool
- Call `execute_cadquery` with your script. Read the result before you answer.
- If it returns ok=false, read the traceback and repair the exact failing line. Keep the
  overall approach unless the approach itself is what failed (wrong plane, wrong selector).
- Do not call the tool twice with an unchanged script.
- When the build is ok, reply in 2-4 sentences: what was modelled, the key dimensions,
  and what the validation said (volume, bounding box, watertightness).
"""

TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "execute_cadquery",
            "description": (
                "Execute a CadQuery Python script locally and export STL/STEP. "
                "Returns ok, the error type and traceback when it fails, and the geometry "
                "metadata (bounding box, volume, surface area, solid count) when it works. "
                "The script must assign the finished solid to `result`."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": (
                            "Complete CadQuery script. Imports: cadquery as cq, math, numpy as np. "
                            "Must assign the finished solid to `result`."
                        ),
                    },
                    "rationale": {
                        "type": "string",
                        "description": "One sentence: the modelling approach, or what you changed.",
                    },
                },
                "required": ["code"],
            },
        },
    }
]

DEMO_PRESETS: Dict[str, Dict[str, str]] = {
    "l_bracket": {
        "label": "L-bracket · 80×50×6 base, 4× M4 holes",
        "prompt": (
            "An L-bracket for a NEMA 17 stepper mount: base plate 80 x 50 x 6 mm, upright "
            "leg 54 mm tall at one end, 4x M4 clearance holes in the base (12 mm from the "
            "edges, 30 mm apart) and 2x M4 clearance holes 30 mm up the leg. 1 mm chamfer "
            "on the top edge of the leg."
        ),
        "plan": (
            "Two boxes unioned on the XZ corner, then cut with two hole patterns: a vertical "
            "pattern through the base and a horizontal one through the leg on the YZ plane. "
            "The leg top gets a 1 mm chamfer."
        ),
        "summary": (
            "L-bracket built from a base plate and an upright leg, with 4x M4 (4.5 mm) "
            "through-holes in the base and 2x in the leg. Volume and bounding box are "
            "checked against the nominal 80 x 50 x 54 mm envelope."
        ),
    },
    "shaft_collar": {
        "label": "Stepped shaft collar · Ø30/Ø22, Ø12 bore",
        "prompt": (
            "A stepped shaft collar, 20 mm long: Ø30 for the first 12 mm, stepping down to "
            "Ø22 for the last 8 mm, with a Ø12 bore all the way through and a 0.6 mm chamfer "
            "on every circular edge."
        ),
        "plan": (
            "Two coaxial cylinders unioned, one Ø12 through-bore subtracted, then a 0.6 mm "
            "chamfer applied to the circular edges."
        ),
        "summary": (
            "Stepped collar as nominal: Ø30 x 12 mm plus Ø22 x 8 mm, Ø12 bore through, "
            "0.6 mm chamfers. The shell volume is verified against pi*(R_out^2 - R_in^2)*L."
        ),
    },
    "flange": {
        "label": "4-hole flange · OD 120, PCD 90, Ø40 bore",
        "prompt": (
            "A round flange: Ø120 outside, 12 mm thick plate, Ø40 centre bore, a raised hub "
            "Ø70 x 8 mm on top, and 4x Ø14 bolt holes on a 90 mm bolt circle at 45 degrees."
        ),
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
def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:  # python-dotenv is optional
        pass


def _encode_image(path: str | os.PathLike[str], max_side: int = 1568) -> str:
    """Return a data-URI for the sketch, downscaled to keep the request small."""
    data = Path(path).read_bytes()
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img = img.convert("RGB")
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        data, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        suffix = Path(path).suffix.lower().lstrip(".") or "png"
        mime = "image/jpeg" if suffix in {"jpg", "jpeg"} else f"image/{suffix}"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def build_user_message(prompt: str, image_path: Optional[str] = None) -> Dict[str, Any]:
    """Text-only prompts stay a plain string; sketches become a multimodal content list."""
    if not image_path:
        return {"role": "user", "content": prompt}
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": _encode_image(image_path)}},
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


def _tool_result_for_model(result: Dict[str, Any]) -> str:
    """Trim the runner's report to what the model needs to repair or to summarise."""
    payload: Dict[str, Any] = {"ok": result["ok"]}
    if result["ok"]:
        payload["geometry"] = result.get("geometry")
        payload["files"] = {k: Path(v).name for k, v in (result.get("files") or {}).items() if v}
    else:
        payload["error_type"] = result.get("error_type")
        payload["error"] = result.get("error")
        payload["traceback"] = (result.get("traceback") or "")[:MAX_TRACEBACK_CHARS]
    return json.dumps(payload, ensure_ascii=False)


@dataclass
class AgentConfig:
    api_key: Optional[str] = None
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    max_repairs: int = DEFAULT_MAX_REPAIRS
    temperature: float = DEFAULT_TEMPERATURE
    timeout_s: float = DEFAULT_TIMEOUT_S
    out_dir: Path = Path("outputs")
    stem: str = "part"


def _client(config: AgentConfig):
    from openai import OpenAI  # imported lazily so --demo works without the SDK

    if not config.api_key:
        raise RuntimeError(
            "No XAI_API_KEY. Put it in .env (see .env.example) or pass --api-key / the "
            "sidebar field. Run with --demo to try the pipeline without a key."
        )
    return OpenAI(api_key=config.api_key, base_url=config.base_url)


# --------------------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------------------
def run_agent(
    prompt: str,
    image_path: Optional[str] = None,
    *,
    config: Optional[AgentConfig] = None,
    **kwargs: Any,
) -> Iterator[Dict[str, Any]]:
    """Run the agent and yield events as they happen.

    Event types: "assistant_text", "tool_call", "tool_result", "repair", "usage", "final".
    The final event carries the whole result: ok, code, artifacts, geometry, attempts, cost.
    """
    cfg = config or AgentConfig(**kwargs)
    if not cfg.api_key:
        cfg.api_key = os.getenv("XAI_API_KEY")
    started = time.time()

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        build_user_message(prompt, image_path),
    ]

    attempts = 0
    max_attempts = 1 + max(0, int(cfg.max_repairs))
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    best: Optional[Dict[str, Any]] = None
    last_error: Optional[Dict[str, Any]] = None
    final_text = ""
    api_calls = 0

    try:
        client = _client(cfg)
    except Exception as exc:  # noqa: BLE001
        yield {"type": "final", "ok": False, "error": str(exc), "text": str(exc),
               "attempts": 0, "demo": False, "elapsed_s": round(time.time() - started, 2)}
        return

    # Hard safety stop: the model could keep asking for tools forever.
    for _ in range(max_attempts + 3):
        if attempts >= max_attempts and best is None:
            break

        try:
            response = client.chat.completions.create(
                model=cfg.model,
                messages=messages,
                tools=TOOLS,
                tool_choice="auto" if best is None else "none",
                temperature=cfg.temperature,
            )
        except Exception as exc:  # noqa: BLE001 - surface auth/rate-limit errors as events
            msg = f"{type(exc).__name__}: {exc}"
            yield {"type": "final", "ok": False, "error": msg, "text": msg,
                   "attempts": attempts, "demo": False,
                   "elapsed_s": round(time.time() - started, 2)}
            return

        api_calls += 1
        if getattr(response, "usage", None):
            usage["prompt_tokens"] += getattr(response.usage, "prompt_tokens", 0) or 0
            usage["completion_tokens"] += getattr(response.usage, "completion_tokens", 0) or 0
            usage["total_tokens"] += getattr(response.usage, "total_tokens", 0) or 0

        message = response.choices[0].message
        text = (message.content or "").strip()
        if text:
            final_text = text
            yield {"type": "assistant_text", "text": text}

        tool_calls = list(getattr(message, "tool_calls", None) or [])

        if tool_calls:
            # Build the assistant turn by hand instead of model_dump(): OpenAI-compatible
            # endpoints reject fields they do not know, and the SDK keeps adding them.
            assistant_turn: Dict[str, Any] = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.function.name,
                                     "arguments": call.function.arguments or "{}"},
                    }
                    for call in tool_calls
                ],
            }
            if text:
                assistant_turn["content"] = text
            messages.append(assistant_turn)
            for call in tool_calls:
                name = getattr(call.function, "name", "")
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}

                if name != "execute_cadquery":
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"ok": False,
                                               "error": f"Unknown tool `{name}`. Use execute_cadquery."}),
                    })
                    continue

                code = (args.get("code") or "").strip()
                rationale = (args.get("rationale") or "").strip()
                if not code:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"ok": False, "error": "No `code` argument received."}),
                    })
                    continue

                attempts += 1
                if attempts > 1:
                    yield {"type": "repair", "attempt": attempts, "rationale": rationale}
                yield {"type": "tool_call", "name": name, "code": code,
                       "rationale": rationale, "attempt": attempts}

                stem = cfg.stem if attempts == 1 else f"{cfg.stem}_try{attempts}"
                result = execute_cadquery_code(
                    code, out_dir=cfg.out_dir, stem=stem, timeout_s=cfg.timeout_s
                )
                yield {"type": "tool_result", "result": result, "attempt": attempts}

                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": _tool_result_for_model(result),
                })

                if result["ok"]:
                    best = result
                else:
                    last_error = result

                if attempts >= max_attempts and not result["ok"]:
                    break
            if best is not None:
                # One last call so the model can close the loop in words (no tools).
                continue
            if attempts >= max_attempts:
                break
            continue

        # No tool call. Accept a fenced script as an implicit tool call.
        code = extract_code_block(text)
        if code and attempts < max_attempts and best is None:
            attempts += 1
            yield {"type": "tool_call", "name": "execute_cadquery", "code": code,
                   "rationale": "code block from the reply", "attempt": attempts}
            result = execute_cadquery_code(
                code, out_dir=cfg.out_dir,
                stem=cfg.stem if attempts == 1 else f"{cfg.stem}_try{attempts}",
                timeout_s=cfg.timeout_s,
            )
            yield {"type": "tool_result", "result": result, "attempt": attempts}
            messages.append({"role": "assistant", "content": text})
            messages.append({
                "role": "user",
                "content": "Execution report:\n" + _tool_result_for_model(result)
                + "\nFix the script and call execute_cadquery again if ok=false.",
            })
            if result["ok"]:
                best = result
            else:
                last_error = result
            continue

        break

    cost = (usage["prompt_tokens"] / 1e6) * PRICE_INPUT_PER_MTOK + (
        usage["completion_tokens"] / 1e6) * PRICE_OUTPUT_PER_MTOK
    yield {"type": "usage", "usage": usage, "api_calls": api_calls,
           "cost_usd": round(cost, 4)}

    if best is not None:
        yield {
            "type": "final",
            "ok": True,
            "demo": False,
            "text": final_text,
            "code": best["code"],
            "result": best,
            "geometry": best.get("geometry"),
            "files": best.get("files"),
            "attempts": attempts,
            "max_attempts": max_attempts,
            "usage": usage,
            "api_calls": api_calls,
            "cost_usd": round(cost, 4),
            "elapsed_s": round(time.time() - started, 2),
        }
        return

    err = last_error or {}
    yield {
        "type": "final",
        "ok": False,
        "demo": False,
        "text": final_text or err.get("error") or "The agent stopped without a buildable model.",
        "code": err.get("code"),
        "result": err or None,
        "geometry": None,
        "files": None,
        "attempts": attempts,
        "max_attempts": max_attempts,
        "usage": usage,
        "api_calls": api_calls,
        "cost_usd": round(cost, 4),
        "elapsed_s": round(time.time() - started, 2),
    }


# --------------------------------------------------------------------------------------
# Demo mode — same event stream, pre-baked scripts, no API key
# --------------------------------------------------------------------------------------
def run_demo(preset: str = "l_bracket", *, out_dir: Path | str = "outputs",
             timeout_s: float = DEFAULT_TIMEOUT_S) -> Iterator[Dict[str, Any]]:
    """Replay a shipped example through the real executor so the UI works without a key."""
    if preset not in DEMO_PRESETS:
        preset = "l_bracket"
    meta = DEMO_PRESETS[preset]
    script = EXAMPLES_DIR / f"{preset}.py"
    started = time.time()

    if not script.exists():
        yield {"type": "final", "ok": False, "demo": True,
               "error": f"Example script missing: {script}", "text": "Example script missing.",
               "attempts": 0, "elapsed_s": 0.0}
        return

    code = script.read_text(encoding="utf-8")
    yield {"type": "assistant_text",
           "text": f"[DEMO] Replaying `examples/{preset}.py` — no API call is made.\n\n{meta['plan']}"}
    yield {"type": "tool_call", "name": "execute_cadquery", "code": code,
           "rationale": meta["plan"], "attempt": 1}
    result = execute_cadquery_code(code, out_dir=out_dir, stem=f"{preset}", timeout_s=timeout_s)
    yield {"type": "tool_result", "result": result, "attempt": 1}

    yield {"type": "final",
           "ok": result["ok"],
           "demo": True,
           "text": meta["summary"] if result["ok"] else (result.get("error") or "Build failed."),
           "code": code,
           "result": result,
           "geometry": result.get("geometry"),
           "files": result.get("files"),
           "attempts": 1,
           "max_attempts": 1,
           "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
           "api_calls": 0,
           "cost_usd": 0.0,
           "elapsed_s": round(time.time() - started, 2)}


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def _print_event(event: Dict[str, Any]) -> None:
    kind = event["type"]
    if kind == "assistant_text":
        print(f"\n[grok] {event['text']}\n")
    elif kind == "repair":
        print(f"\n[repair] attempt {event['attempt']} — {event.get('rationale', '')}")
    elif kind == "tool_call":
        print(f"\n[tool] execute_cadquery (attempt {event['attempt']}) "
              f"{len(event['code'].splitlines())} lines")
    elif kind == "tool_result":
        res = event["result"]
        if res["ok"]:
            g = res["geometry"]
            bb = g["bounding_box_mm"]
            print(f"[ok] {res['duration_s']}s  bbox {bb['x']}x{bb['y']}x{bb['z']} mm  "
                  f"volume {g['volume_mm3']} mm^3  solids {g['solid_count']}  "
                  f"watertight {g.get('mesh', {}).get('watertight')}")
        else:
            print(f"[fail] {res.get('error_type')}: {res.get('error')}")
            if res.get("traceback"):
                print("\n".join(res["traceback"].splitlines()[-12:]))
    elif kind == "usage":
        print(f"[usage] {event['api_calls']} calls, {event['usage']['total_tokens']} tokens, "
              f"~${event['cost_usd']}")
    elif kind == "final":
        status = "SUCCESS" if event["ok"] else "FAILED"
        print(f"\n=== {status} in {event['elapsed_s']}s, {event['attempts']} attempt(s) ===")
        files = event.get("files") or {}
        for key, path in files.items():
            if path:
                print(f"  {key}: {path}")
        if not event["ok"] and event.get("text"):
            print(f"  {event['text']}")


def main(argv: Optional[List[str]] = None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Grok CAD agent — text/sketch → CadQuery → STL/STEP")
    parser.add_argument("prompt", nargs="?", help="part description")
    parser.add_argument("--image", help="hand-sketch photo (jpg/png/webp)")
    parser.add_argument("--demo", nargs="?", const="l_bracket",
                        choices=list(DEMO_PRESETS), help="run a shipped example, no API key")
    parser.add_argument("--out", default="outputs", help="output directory (default: outputs)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"default: {DEFAULT_MODEL}")
    parser.add_argument("--max-repairs", type=int, default=DEFAULT_MAX_REPAIRS,
                        help="self-correction rounds after the first build (default: 3)")
    parser.add_argument("--api-key", default=None, help="xAI API key (else XAI_API_KEY env)")
    parser.add_argument("--json", action="store_true", help="print the final event as JSON")
    args = parser.parse_args(argv)

    if args.demo:
        stream = run_demo(args.demo, out_dir=args.out)
    elif args.prompt:
        stream = run_agent(
            args.prompt,
            args.image,
            config=AgentConfig(api_key=args.api_key, model=args.model,
                               max_repairs=args.max_repairs, out_dir=Path(args.out)),
        )
    else:
        parser.print_help()
        print("\nExamples:\n  python agent.py --demo flange\n  python agent.py \"4-hole flange, OD 120\"")
        return 2

    final: Optional[Dict[str, Any]] = None
    for event in stream:
        if args.json:
            if event["type"] == "final":
                final = event
            continue
        _print_event(event)
        if event["type"] == "final":
            final = event

    if args.json and final:
        print(json.dumps(final, indent=2, ensure_ascii=False))
    return 0 if final and final["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
