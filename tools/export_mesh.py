#!/usr/bin/env python3
"""tools/export_mesh.py — tessellate a part for the three.js viewer (tools/render3d).

Writes one JSON per part:
  positions / index : triangles, one vertex set per BRep face, so the viewer can smooth a
                      cylinder while every face boundary stays a sharp CAD crease
  edges             : the BRep edges as polylines (seam lines of cylinders left out), drawn
                      on top of the shading like a CAD "shaded with edges" view
  bbox              : [xmin, ymin, zmin, xmax, ymax, zmax] in mm

    python tools/export_mesh.py examples/flange.py -o media/build/flange.json
    python tools/export_mesh.py part.step -o part.json
    python tools/export_mesh.py --all media/build        # the ten reference parts
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# render settings for the reference parts: surface finish from the material, camera azimuth /
# elevation in degrees, and a flip about X (the lid is shown open side up)
FINISH = (("STS", "stainless"), ("A6061", "aluminium"), ("ABS", "abs"), ("POM", "pom"))
VIEWS = {
    "l_bracket": {"az": -38, "el": 24},
    "shaft_collar": {"az": -40, "el": 30},
    "flange": {"az": -40, "el": 34},
    "motor_mount": {"az": -36, "el": 40},
    "bearing_block": {"az": -38, "el": 34},
    "vbelt_pulley": {"az": -40, "el": 26},
    "pipe_clamp": {"az": -34, "el": 22},
    "gear_blank": {"az": -40, "el": 34},
    "hinge_leaf": {"az": -32, "el": 36},
    "enclosure_lid": {"az": -38, "el": 40, "flip": 180},
}


def finish_for(material: str) -> str:
    return next((f for k, f in FINISH if k in material), "steel")


def load(source):
    import cadquery as cq

    path = Path(source)
    if path.suffix.lower() in (".step", ".stp"):
        return cq.importers.importStep(str(path)).val()
    namespace: dict = {}
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)  # repo file
    result = namespace["result"]
    return result.val() if isinstance(result, cq.Workplane) else result


def _seam_edges(shape):
    """Edges that are seams of a periodic face (the line along every cylinder), as an OCCT
    shape map (membership uses IsSame, so orientation does not matter)."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import (TopTools_IndexedDataMapOfShapeListOfShape,
                              TopTools_IndexedMapOfShape)

    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    seams = TopTools_IndexedMapOfShape()
    for i in range(1, edge_faces.Extent() + 1):
        edge = TopoDS.Edge_s(edge_faces.FindKey(i))
        if any(BRep_Tool.IsClosed_s(edge, TopoDS.Face_s(f)) for f in edge_faces.FindFromIndex(i)):
            seams.Add(edge)
    return seams


def export(shape, out_json, tolerance: float = 0.01, angular: float = 0.05) -> dict:
    vertices, triangles = shape.tessellate(tolerance, angular)
    seams = _seam_edges(shape)
    edges = []
    for edge in shape.Edges():
        if seams.Contains(edge.wrapped):
            continue
        if edge.geomType() == "LINE":
            pts = [edge.startPoint(), edge.endPoint()]
        else:
            n = max(12, min(256, int(edge.Length() / 0.4)))
            pts = [edge.positionAt(i / n) for i in range(n + 1)]
        edges.append([round(c, 4) for p in pts for c in (p.x, p.y, p.z)])
    bb = shape.BoundingBox()
    data = {
        "bbox": [round(v, 4) for v in (bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax)],
        "positions": [round(c, 4) for v in vertices for c in (v.x, v.y, v.z)],
        "index": [i for t in triangles for i in t],
        "edges": edges,
    }
    Path(out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(out_json).write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return {"triangles": len(triangles), "edges": len(edges), "json": str(out_json)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("source", nargs="?", help="CadQuery script defining `result`, or a STEP file")
    ap.add_argument("-o", "--out", help="output JSON")
    ap.add_argument("--all", metavar="DIR", help="export the ten reference parts into DIR")
    ap.add_argument("--tolerance", type=float, default=0.01)
    args = ap.parse_args()
    if args.all:
        sys.path.insert(0, str(ROOT))
        from parts import PARTS

        manifest = []
        for part in PARTS:
            info = export(load(part.script), Path(args.all) / f"{part.key}.json", args.tolerance)
            print(f"{part.key:14s} {info['triangles']:6d} triangles  {info['edges']:4d} edges")
            manifest.append({"key": part.key, "name": part.name, "finish": finish_for(part.material),
                             "az": -40, "el": 28, "flip": 0, **VIEWS.get(part.key, {})})
        (Path(args.all) / "manifest.json").write_text(json.dumps(manifest, indent=1),
                                                     encoding="utf-8")
        return 0
    if not (args.source and args.out):
        ap.error("give SOURCE and -o OUT, or --all DIR")
    print(export(load(args.source), args.out, args.tolerance))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
