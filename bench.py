#!/usr/bin/env python3
"""bench.py — run ten public mechanical parts through the agent and record what happened.

This is the honest half of the README: not "it works", but how many attempts each part needed,
how long the repair loop took, and what it cost.

    export XAI_API_KEY=...      # or .env
    python bench.py             # → bench/results.md + bench/results.json

Every failed attempt keeps its traceback in the JSON, so a failure can be read later instead
of argued about. Parts are deliberately generic: no employer data, no thesis data.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from agent import DEFAULT_MODEL, AgentConfig, run_agent

PROMPTS = [
    ("L-bracket",
     "L-bracket: base plate 80 x 50 x 6 mm, upright leg 54 mm tall at one end, 4x M4 clearance "
     "holes in the base 12 mm from the edges, 2x M4 clearance holes 30 mm up the leg, 1 mm "
     "chamfer on the leg top."),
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
     "40 mm wide, two 20 mm long ears at the split line with Ø6.6 bolt holes 12 mm from the "
     "pipe axis."),
    ("gear blank",
     "Gear blank: Ø60 disc, 12 mm thick, Ø20 bore, 6 x 3 mm keyway in the bore, 1 mm chamfer "
     "on both faces, 2 mm fillet where the hub meets the web — keep it as one solid."),
    ("hinge leaf",
     "Hinge leaf: 60 x 30 x 3 mm plate, three Ø6 knuckles 8 mm long along one 60 mm edge, "
     "alternating, with a Ø3 pin hole through them, and 4x Ø3.2 countersunk holes in the "
     "plate."),
    ("enclosure lid",
     "Enclosure lid: 120 x 80 x 4 mm top, 15 mm skirt with 3 mm walls, 2 mm fillet on the four "
     "outer vertical corners, 4x M3 bosses 6 mm OD inside the corners with 3 mm pilot holes, "
     "and a 2 mm step around the inside edge for a gasket."),
]


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark the Grok CAD agent on 10 public parts")
    ap.add_argument("--out", default="bench")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-repairs", type=int, default=3)
    ap.add_argument("--only", default=None, help="substring filter on the part name")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows, records = [], []
    for idx, (name, prompt) in enumerate(PROMPTS, start=1):
        if args.only and args.only.lower() not in name.lower():
            continue
        print(f"[{idx:02d}/{len(PROMPTS)}] {name} … ", end="", flush=True)
        started = time.time()
        final = None
        attempts_log = []

        cfg = AgentConfig(model=args.model, max_repairs=args.max_repairs,
                          out_dir=out_dir / f"{idx:02d}-{name.replace(' ', '_')}")
        for event in run_agent(prompt, config=cfg):
            if event["type"] == "tool_result":
                res = event["result"]
                attempts_log.append({
                    "attempt": event["attempt"],
                    "ok": res["ok"],
                    "error_type": res.get("error_type"),
                    "error": res.get("error"),
                    "traceback": res.get("traceback"),
                    "duration_s": res.get("duration_s"),
                })
            if event["type"] == "final":
                final = event

        row = {
            "n": idx,
            "name": name,
            "prompt": prompt,
            "ok": bool(final and final["ok"]),
            "attempts": (final or {}).get("attempts", 0),
            "max_attempts": (final or {}).get("max_attempts", 0),
            "wall_s": round(time.time() - started, 1),
            "tokens": ((final or {}).get("usage") or {}).get("total_tokens", 0),
            "cost_usd": (final or {}).get("cost_usd", 0.0),
            "geometry": (final or {}).get("geometry"),
            "artifacts": (final or {}).get("files"),
            "attempts_log": attempts_log,
            "final_text": (final or {}).get("text"),
        }
        rows.append(row)
        records.append(row)
        print("ok" if row["ok"] else f"FAILED ({row['attempts']} attempts)")

        lines = ["| # | part | built | attempts | wall time | tokens | cost |",
                 "|---|---|---|---|---|---|---|"]
        for r in rows:
            lines.append(
                f"| {r['n']} | {r['name']} | {'✅' if r['ok'] else '❌'} | "
                f"{r['attempts']}/{r['max_attempts']} | {r['wall_s']} s | "
                f"{r['tokens']:,} | ${r['cost_usd']:.3f} |"
            )
        built = sum(1 for r in rows if r["ok"])
        lines += ["", f"**{built}/{len(rows)} built**, model `{args.model}`, "
                      f"max {args.max_repairs} repair rounds, "
                      f"total ${sum(r['cost_usd'] for r in rows):.3f}."]
        (out_dir / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (out_dir / "results.json").write_text(
            json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nwrote {out_dir/'results.md'} and {out_dir/'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
