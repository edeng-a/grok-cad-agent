#!/usr/bin/env python3
"""bench.py — run the ten public mechanical parts in parts.py through the agent and record
what happened: not "it works", but whether each part matches its specification, how many
attempts it needed, how long the repair loop took and what it cost.

    python bench.py --provider anthropic            # Claude (ANTHROPIC_API_KEY or `ant auth login`)
    python bench.py --provider xai                  # Grok (XAI_API_KEY)
    python bench.py --references                    # no API: grade the hand-written references
                                                    # through the same pipeline (must be 10/10)

Results go to bench/<provider>-<model>-<effort>/results.{md,json}; built parts go to its
parts/ folder (not committed). Every attempt keeps its script, error, failing line, hint,
traceback and Claude's reasoning summary in the JSON, so a failure can be read later instead
of argued about.

"Built" means the script ran and the solid passed the geometry checks (one valid, watertight
solid). "Spec" is stricter: the part is compared with the hand-checked reference in
examples/ by rotation-independent fingerprints (verify.py): match / near / differs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import time
from pathlib import Path

from agent import (DEFAULT_EFFORT, DEFAULT_MAX_REPAIRS, EFFORT_ENV, PROVIDER_KEY_ENV,  # loads .env
                   PROVIDER_LABELS, AgentConfig, api_error_text, default_model, list_models,
                   resolve_provider, run_agent)
from parts import PARTS

SPEC_MARK = {"match": "✅ match", "near": "🟡 near", "differs": "❌ differs", None: "—"}


def first_ok_attempt(history: list) -> int | None:
    return next((h["attempt"] for h in history if h.get("ok")), None)


def relative_paths(files: dict | None) -> dict | None:
    """Repo-relative paths, so a committed results.json carries no local user name."""
    if not files:
        return files
    out = {}
    for key, path in files.items():
        try:
            out[key] = Path(os.path.relpath(path)).as_posix() if path else None
        except ValueError:  # different drive on Windows
            out[key] = Path(path).name
    return out


def grade(step_path: str | None, reference: dict) -> dict | None:
    if not step_path or not Path(step_path).exists():
        return None
    import verify

    try:
        return verify.compare(verify.fingerprint(step_path), reference)
    except Exception as exc:  # noqa: BLE001 - an unreadable STEP is a failed grade, not a crash
        return {"verdict": "differs", "reasons": [f"could not fingerprint: {exc}"]}


def render_markdown(rows: list, meta: dict) -> str:
    lines = ["| # | part | built | spec | first ok at | attempts | wall time | tokens (out) | cost |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        built = "✅" if r["ok"] else ("⚠️ check" if r["partial"] else "❌")
        spec = r.get("spec") or {}
        why = f" · {spec['reasons'][0]}" if spec.get("verdict") in ("near", "differs") and \
            spec.get("reasons") else ""
        lines.append(
            f"| {r['n']} | {r['name']} | {built} | {SPEC_MARK[spec.get('verdict')]}{why} | "
            f"{r['first_ok_attempt'] or '—'} | {r['attempts']}/{r['max_attempts']} | "
            f"{r['wall_s']} s | {r['tokens']:,} ({r['output_tokens']:,}) | ${r['cost_usd']:.3f} |")
    n = len(rows)
    built = sum(r["ok"] for r in rows)
    verdicts = [(r.get("spec") or {}).get("verdict") for r in rows]
    max_attempts = max([r["max_attempts"] for r in rows] or [1])
    solved_by = [sum(1 for r in rows if r["first_ok_attempt"] and r["first_ok_attempt"] <= k)
                 for k in range(1, max_attempts + 1)]
    walls = [r["wall_s"] for r in rows if r["ok"]]
    who = meta["label"] if meta["provider"] == "references" else \
        f"{meta['label']} `{meta['model']}`" + (f", effort `{meta['effort']}`" if meta["effort"] else "")
    lines += [
        "",
        f"**{built}/{n} built and verified, {verdicts.count('match')}/{n} match the "
        f"specification** ({verdicts.count('near')} near, {verdicts.count('differs')} differ) — "
        f"{who}, up to {meta['max_repairs']} repair rounds, run {meta['date']}.",
        "",
        "solved by attempt k (one run per part, not pass@k sampling): "
        + " · ".join(f"k={k}: {v}/{n}" for k, v in enumerate(solved_by, start=1)),
        f"median wall time of built parts: {statistics.median(walls):.1f} s" if walls else "",
        f"total: {sum(r['tokens'] for r in rows):,} tokens, "
        f"${sum(r['cost_usd'] for r in rows):.3f} (estimate from list prices)",
    ]
    return "\n".join(lines) + "\n"


def run_part(idx: int, part, args, out_dir: Path, provider: str) -> dict:
    started = time.time()
    part_dir = out_dir / "parts" / f"{idx:02d}-{part.key}"
    if provider == "references":
        from cad_exec import execute_cadquery_code

        code = part.script.read_text(encoding="utf-8")
        res = execute_cadquery_code(code, out_dir=part_dir, stem="part")
        attempt = {"attempt": 1, "ok": res["ok"], "built": res.get("built"), "code": code,
                   "error_type": res.get("error_type"), "error": res.get("error")}
        final = {"ok": res["ok"], "partial": bool(res.get("built")) and not res["ok"],
                 "attempts": 1, "max_attempts": 1, "history": [attempt], "usage": {},
                 "cost_usd": 0.0, "geometry": res.get("geometry"), "files": res.get("files"),
                 "text": "hand-written reference script", "api_calls": 0}
        tracebacks = {1: res.get("traceback")}
    else:
        cfg = AgentConfig(provider=provider, model=args.model, max_repairs=args.max_repairs,
                          reasoning_effort=args.reasoning_effort, out_dir=part_dir, stem="part")
        final, tracebacks = {}, {}
        for event in run_agent(part.prompt, config=cfg):
            if event["type"] == "tool_result" and not event["result"]["ok"]:
                tracebacks[event["attempt"]] = event["result"].get("traceback")
            elif event["type"] == "notice":
                print(f"\n    note: {event['text']}", end="", flush=True)
            elif event["type"] == "final":
                final = event
    usage = final.get("usage") or {}
    history = [h | {"traceback": tracebacks.get(h["attempt"])} for h in final.get("history") or []]
    return {
        "n": idx,
        "key": part.key,
        "name": part.name,
        "prompt": part.prompt,
        "ok": bool(final.get("ok")),
        "partial": bool(final.get("partial")),
        "first_ok_attempt": first_ok_attempt(history),
        "attempts": final.get("attempts", 0),
        "max_attempts": final.get("max_attempts", args.max_repairs + 1),
        "wall_s": round(time.time() - started, 1),
        "api_calls": final.get("api_calls", 0),
        "tokens": usage.get("total_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "usage": usage,
        "cost_usd": final.get("cost_usd", 0.0),
        "geometry": final.get("geometry"),
        "artifacts": relative_paths(final.get("files")),
        "attempts_log": history,  # script, error, failing line, hint, traceback, reasoning
        "final_text": final.get("text"),
        "final_code": final.get("code") or (history[-1]["code"] if history else None),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark the CAD agent on 10 public parts")
    ap.add_argument("--provider", choices=["anthropic", "claude", "xai", "grok"], default=None,
                    help="default: CAD_PROVIDER, else whichever API key is set")
    ap.add_argument("--references", action="store_true",
                    help="no API: grade the hand-written reference scripts (pipeline check)")
    ap.add_argument("--model", default=None, help="default: the provider's default model")
    ap.add_argument("--reasoning-effort", default=None,
                    choices=["low", "medium", "high", "xhigh", "max"],
                    help="Claude: output_config.effort (default high); Grok: reasoning_effort")
    ap.add_argument("--max-repairs", type=int, default=DEFAULT_MAX_REPAIRS)
    ap.add_argument("--only", default=None, help="substring filter on the part name or key")
    ap.add_argument("--out", default="bench", help="parent folder of the run folder")
    args = ap.parse_args()

    if args.references:
        provider, label, model, effort = "references", "hand-written references", "-", None
        args.max_repairs = 0
    else:
        provider = resolve_provider(args.provider, args.model)
        label = PROVIDER_LABELS[provider]
        model = args.model = args.model or default_model(provider)
        effort = args.reasoning_effort = (args.reasoning_effort
                                          or os.getenv(EFFORT_ENV[provider], "").strip()
                                          or DEFAULT_EFFORT[provider])
        key = os.getenv(PROVIDER_KEY_ENV[provider], "").strip() or None
        try:  # a free call first: a bad key should not cost ten failed parts
            available = list_models(key, provider=provider)
        except Exception as exc:  # noqa: BLE001
            print(f"Cannot reach {label}: {api_error_text(exc)}\nNothing was run.")
            if provider == "anthropic":
                print("Sign in with `ant auth login`, or set ANTHROPIC_API_KEY (.env or env).")
            else:
                print("Set XAI_API_KEY (.env or env).")
            return 2
        if available and model not in available:
            print(f"note: {model} is not in this key's model list; trying it anyway.")

    run_name = "references" if args.references else re.sub(
        r"[^A-Za-z0-9.]+", "-", f"{provider}-{model}" + (f"-{effort}" if effort else "")).strip("-")
    out_dir = Path(args.out) / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"provider": provider, "label": label, "model": model, "effort": effort,
            "max_repairs": args.max_repairs, "date": time.strftime("%Y-%m-%d")}

    import verify  # cadquery import is slow, so only after the key check

    refs = verify.reference_fingerprints(Path(args.out) / ".reference")
    rows = []
    for idx, part in enumerate(PARTS, start=1):
        if args.only and args.only.lower() not in (part.name + part.key).lower():
            continue
        print(f"[{idx:02d}/{len(PARTS)}] {part.name} … ", end="", flush=True)
        row = run_part(idx, part, args, out_dir, provider)
        row["spec"] = grade((row["artifacts"] or {}).get("step"), refs[part.key])
        rows.append(row)
        spec = (row["spec"] or {}).get("verdict")
        print(("ok" if row["ok"] else "built, check failed" if row["partial"]
               else f"FAILED ({row['attempts']} attempts)") + (f" · spec {spec}" if spec else ""))

        # rewrite after every part so an interrupted run still leaves a table
        (out_dir / "results.md").write_text(render_markdown(rows, meta), encoding="utf-8")
        (out_dir / "results.json").write_text(
            json.dumps({"meta": meta, "rows": rows}, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8")

    print(f"\nwrote {out_dir / 'results.md'} and {out_dir / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
