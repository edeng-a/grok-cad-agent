#!/usr/bin/env python3
"""tools/grader_pairs.py — meshes for the portfolio's "builds ≠ correct" page: two grader test
parts next to their references, rendered with the same camera.

    python tools/grader_pairs.py media/build_pairs
    node tools/render3d/render.js --meshes media/build_pairs --out docs/media/pairs --no-video

l_bracket_moved : the reference rotated and moved (the grader must still say match)
flange_pcd92    : bolt circle 92 instead of 90 (the grader must say differs)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


def main() -> int:
    from export_mesh import VIEWS, export, finish_for

    from parts import BY_KEY

    out = Path(sys.argv[1] if len(sys.argv) > 1 else "media/build_pairs")
    out.mkdir(parents=True, exist_ok=True)

    def build(key: str, change=None):
        code = BY_KEY[key].script.read_text(encoding="utf-8")
        if change:
            assert change[0] in code, change
            code = code.replace(*change)
        ns: dict = {}
        exec(compile(code, f"{key}.py", "exec"), ns)  # trusted reference script from examples/
        return ns["result"]

    bracket = build("l_bracket")
    moved = (bracket.rotate((0, 0, 0), (1, 0, 0), 90).rotate((0, 0, 0), (0, 0, 1), 180)
             .translate((5, -7, 3)))
    shapes = {
        "l_bracket_ref": ("l_bracket", bracket),
        "l_bracket_moved": ("l_bracket", moved),
        "flange_ref": ("flange", build("flange")),
        "flange_pcd92": ("flange", build("flange", ("bolt_pcd = 90.0", "bolt_pcd = 92.0"))),
    }
    manifest = []
    for name, (key, shape) in shapes.items():
        export(shape.val(), out / f"{name}.json")
        v = VIEWS[key]
        manifest.append({"key": name, "name": name, "finish": finish_for(BY_KEY[key].material),
                         "az": v["az"], "el": v["el"], "flip": v.get("flip", 0)})
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print("wrote", len(manifest), "meshes to", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
