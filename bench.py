#!/usr/bin/env python3
"""bench.py — run ten public mechanical parts through the agent and record what happened.

This is the honest half of the README: not "it works", but how many attempts each part needed,
how long the repair loop took, and what it cost.

    export XAI_API_KEY=...      # or .env
    python bench.py             # → bench/results.md + bench/results.json

Every attempt keeps its script, error, failing line, hint and traceback in the JSON, so a
failure can be read later instead of argued about. Parts are deliberately generic: no
employer data, no thesis data.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import time
from pathlib import Path

from agent import DEFAULT_MAX_REPAIRS, DEFAULT_MODEL, AgentConfig, run_agent  # loads .env

PROMPTS = [
    ("L-bracket",
     "L-bracket: base plate 80 x 50 x 6 mm, upright leg 54 mm tall at one end, 4x M4 clearance "
     "holes in the base 12 mm in from each end and 30 mm apart across the width, 2x M4 "
     "clearance holes 30 mm up the leg, 1 mm chamfer on the leg top."),
    ("stepped collar",
     "Stepped shaft collar, 20 mm long: Ø30 for the first 12 mm, Ø22 for the last 8 mm, Ø12 "
     "bore through, 0.6 mm chamfer on every circular edge."),
    ("4-hole flange",
     "Round flange: Ø120 plate 12 mm thick, Ø40 centre bore, raised hub Ø70 x 8 mm, 4x Ø14 "
     "bolt holes on a 90 mm bolt circle at 45 degrees."),
    ("motor mount plate",
     "NEMA 17 motor mount plate: 100 x 70 x 8 mm, central Ø22 boss clearance hole, 4x Ø3.4 "
     "holes on a 31 x 31 mm square pattern for M3 screws, 4x Ø4.5 mounting holes in the "
     "corners 8 mm from the edges, 2 mm fillets on the outside corners."),
    ("bearing block",
     "Bearing block for a 608 bearing: block 50 x 30 x 25 mm, Ø22 bore 7 mm deep from the top "
     "face as a bearing seat, Ø12 through hole below it, 2x Ø6.6 holes for M6 bolts through "
     "the 50 mm direction, 3 mm chamfer on the seat edge."),
    ("V-belt pulley (simplified)",
     "Simplified V-belt pulley: Ø80 outside, 20 mm face width, Ø12 bore with a 4 mm keyway, "
     "one 8 mm wide 4 mm deep groove in the middle of the face, 1 mm chamfers on the rims."),
    ("pipe clamp half",
     "Half pipe clamp for a Ø54 pipe: half-cylinder shell with 27 mm inner radius, 8 mm wall, "
     "40 mm wide, two flat 8 mm thick ears at the split line sticking out 20 mm from the "
     "shell, each with a Ø6.6 bolt hole 45 mm from the pipe axis."),
    ("gear blank",
     "Gear blank: Ø60 x 8 mm web with a Ø30 hub standing 4 mm proud on one face (12 mm "
     "overall), Ø20 bore with a 6 x 3 mm keyway, 1 mm chamfer on the outer rim edges, 2 mm "
     "fillet where the hub meets the web, one solid."),
    ("hinge leaf",
     "Hinge leaf: 60 x 30 x 3 mm plate, three Ø6 knuckles 8 mm long along one 60 mm edge, "
     "alternating, with a Ø3 pin hole through them, and 4x Ø3.2 countersunk holes in the "
     "plate."),
    ("enclosure lid",
     "Enclosure lid: 120 x 80 x 4 mm top, 15 mm skirt with 3 mm walls, 2 mm fillet on the four "
     "outer vertical corners, 4x M3 bosses 6 mm OD inside the corners with 3 mm pilot holes, "
     "and a 2 mm step around the inside edge for a gasket."),
]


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


def render_markdown(rows: list, model: str, max_repairs: int) -> str:
    lines = ["| # | part | result | first ok at | attempts | wall time | tokens (out) | cost |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        mark = "✅" if r["ok"] else ("⚠️ check" if r["partial"] else "❌")
        lines.append(
            f"| {r['n']} | {r['name']} | {mark} | {r['first_ok_attempt'] or '—'} | "
            f"{r['attempts']}/{r['max_attempts']} | {r['wall_s']} s | "
            f"{r['tokens']:,} ({r['output_tokens']:,}) | ${r['cost_usd']:.3f} |")
    n = len(rows)
    built = sum(r["ok"] for r in rows)
    solved_by = [sum(1 for r in rows if r["first_ok_attempt"] and r["first_ok_attempt"] <= k)
                 for k in range(1, max_repairs + 2)]
    walls = [r["wall_s"] for r in rows if r["ok"]]
    lines += [
        "",
        f"**{built}/{n} built and verified** with `{model}`, up to {max_repairs} repair rounds, "
        f"run {time.strftime('%Y-%m-%d')}.",
        "",
        "solved by attempt k (one run per part, not pass@k sampling): "
        + " · ".join(f"k={k}: {v}/{n}" for k, v in enumerate(solved_by, start=1)),
        f"median wall time of built parts: {statistics.median(walls):.1f} s" if walls else "",
        f"total: {sum(r['tokens'] for r in rows):,} tokens, "
        f"${sum(r['cost_usd'] for r in rows):.3f} (estimate from list prices)",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark the Grok CAD agent on 10 public parts")
    ap.add_argument("--out", default="bench")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-repairs", type=int, default=DEFAULT_MAX_REPAIRS)
    ap.add_argument("--only", default=None, help="substring filter on the part name")
    args = ap.parse_args()

    if not os.getenv("XAI_API_KEY"):
        print("XAI_API_KEY is not set (export it or put it in .env). Nothing was run.")
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    for idx, (name, prompt) in enumerate(PROMPTS, start=1):
        if args.only and args.only.lower() not in name.lower():
            continue
        print(f"[{idx:02d}/{len(PROMPTS)}] {name} … ", end="", flush=True)
        started = time.time()
        final = None

        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        cfg = AgentConfig(model=args.model, max_repairs=args.max_repairs,
                          out_dir=out_dir / f"{idx:02d}-{slug}")
        tracebacks = {}
        for event in run_agent(prompt, config=cfg):
            if event["type"] == "tool_result" and not event["result"]["ok"]:
                tracebacks[event["attempt"]] = event["result"].get("traceback")
            elif event["type"] == "final":
                final = event
        final = final or {}
        usage = final.get("usage") or {}
        history = [h | {"traceback": tracebacks.get(h["attempt"])}
                   for h in final.get("history") or []]

        rows.append({
            "n": idx,
            "name": name,
            "prompt": prompt,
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
            "attempts_log": history,  # script, error, failing line, hint, traceback
            "final_text": final.get("text"),
        })
        r = rows[-1]
        print("ok" if r["ok"] else ("built, check failed" if r["partial"]
                                    else f"FAILED ({r['attempts']} attempts)"))

        # rewrite after every part so an interrupted run still leaves a table
        (out_dir / "results.md").write_text(render_markdown(rows, args.model, args.max_repairs),
                                            encoding="utf-8")
        (out_dir / "results.json").write_text(
            json.dumps(rows, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    print(f"\nwrote {out_dir / 'results.md'} and {out_dir / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
