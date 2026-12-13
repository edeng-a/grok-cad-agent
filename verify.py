"""verify.py — does a model-written part match the specification, not just build?

A script can build a valid, watertight solid that is still the wrong part: a hole in the wrong
place, a chamfer forgotten, a fillet radius doubled. bench.py grades every part against the
hand-checked reference in examples/ with fingerprints that do not depend on where the model put
the part or which way it faces:

* volume and surface area (exact BRep values),
* bounding-box extents, sorted (the model may build along X what the reference builds along Z),
* principal moments of inertia about the centroid, sorted,
* holes: internal cylinders (≥ 270° of arc, so a keyway may interrupt a bore) grouped by axis,
  as {diameter: count}, and their layout: each hole's distance from the centroid,
* feature sizes: every cylinder radius, fillet (torus) radius and cone angle,
* the face count by surface type, after merging faces that lie on one surface.

Verdicts:
  match   — everything agrees: volume, area, inertia within 0.01 %, extents within 0.02 mm,
            same holes in the same places, same feature sizes, same faces;
  near    — envelope (±0.5 mm), holes and hole layout agree and the volume is within 2 %:
            a detail differs (a chamfer, a fillet radius, a face split);
  differs — anything else (a hole missing, moved or resized, wrong envelope, several solids).
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

import numpy as np

ShapeLike = Union[str, Path, Any]

MATCH_REL = 1e-4      # volume, area, inertia
MATCH_MM = 0.02       # sorted extents
LAYOUT_MM = 0.1       # hole distance from the centroid
NEAR_VOL = 0.02
NEAR_MM = 0.5
FULL_ARC = 1.5 * math.pi


def load_shape(source: ShapeLike):
    """OCP TopoDS_Shape from a STEP path, a CadQuery Workplane/Shape or a TopoDS_Shape."""
    import cadquery as cq

    if isinstance(source, (str, Path)):
        return cq.importers.importStep(str(source)).val().wrapped
    if isinstance(source, cq.Workplane):
        return cq.Compound.makeCompound([o for o in source.vals()
                                         if isinstance(o, cq.Shape)]).wrapped
    if isinstance(source, cq.Shape):
        return source.wrapped
    return source


def _faces(shape) -> Iterable:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        yield TopoDS.Face_s(explorer.Current())
        explorer.Next()


def _kind(surf) -> str:
    from OCP.GeomAbs import (GeomAbs_BezierSurface, GeomAbs_BSplineSurface, GeomAbs_Cone,
                             GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus)

    return {GeomAbs_Plane: "plane", GeomAbs_Cylinder: "cylinder", GeomAbs_Cone: "cone",
            GeomAbs_Sphere: "sphere", GeomAbs_Torus: "torus",
            GeomAbs_BSplineSurface: "bspline",
            GeomAbs_BezierSurface: "bspline"}.get(surf.GetType(), "other")


def _unify(shape):
    """Merge faces that lie on one surface, so a face split does not count as a feature."""
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    try:
        unify = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
        unify.Build()
        return unify.Shape()
    except Exception:  # noqa: BLE001 - fingerprint the shape as it is
        return shape


def _hole_axes(shape) -> List[Dict[str, Any]]:
    """Internal cylinders (normal pointing at the axis) grouped by axis line."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.gp import gp_Pnt, gp_Vec

    groups: Dict[tuple, Dict[str, Any]] = defaultdict(lambda: {"arc": 0.0})
    for face in _faces(shape):
        surf = BRepAdaptor_Surface(face)
        if _kind(surf) != "cylinder":
            continue
        cyl = surf.Cylinder()
        u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
        v = 0.5 * (surf.FirstVParameter() + surf.LastVParameter())
        point, normal = gp_Pnt(), gp_Vec()
        BRepGProp_Face(face).Normal(0.5 * (u0 + u1), v, point, normal)  # orientation applied
        axis = cyl.Axis()
        loc, d = axis.Location(), axis.Direction()
        direction = np.array([d.X(), d.Y(), d.Z()])
        to_point = np.array([point.X() - loc.X(), point.Y() - loc.Y(), point.Z() - loc.Z()])
        radial = to_point - direction * to_point.dot(direction)
        if np.dot([normal.X(), normal.Y(), normal.Z()], radial) >= 0:
            continue  # normal points away from the axis: a boss or an outer round, not a hole
        direction = direction if direction[np.argmax(np.abs(direction))] > 0 else -direction
        origin = np.array([loc.X(), loc.Y(), loc.Z()])
        origin = origin - direction * origin.dot(direction)   # axis point nearest the origin
        key = (round(2 * cyl.Radius(), 2), *np.round(direction, 3), *np.round(origin, 2))
        group = groups[key]
        group.update(diameter=key[0], direction=direction, origin=origin)
        group["arc"] += abs(u1 - u0)
    return [g for g in groups.values() if g["arc"] >= FULL_ARC]


def _feature_sizes(shape) -> Dict[str, List[float]]:
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    cyl, tor, cone = set(), set(), set()
    for face in _faces(shape):
        surf = BRepAdaptor_Surface(face)
        kind = _kind(surf)
        if kind == "cylinder":
            cyl.add(round(surf.Cylinder().Radius(), 2))
        elif kind == "torus":
            tor.add(round(surf.Torus().MinorRadius(), 2))
        elif kind == "cone":
            cone.add(round(math.degrees(abs(surf.Cone().SemiAngle())), 1))
    return {"cylinder_r": sorted(cyl), "fillet_r": sorted(tor), "cone_half_angle": sorted(cone)}


def fingerprint(source: ShapeLike) -> Dict[str, Any]:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    shape = load_shape(source)
    vol = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, vol)
    area = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, area)
    m = vol.MatrixOfInertia()
    inertia = np.array([[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    moments = sorted(np.linalg.eigvalsh(inertia).tolist(), reverse=True)
    c = vol.CentreOfMass()
    centroid = np.array([c.X(), c.Y(), c.Z()])

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    extents = sorted([xmax - xmin, ymax - ymin, zmax - zmin], reverse=True)

    solids = 0
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        solids += 1
        explorer.Next()

    unified = _unify(shape)
    faces = Counter(_kind(BRepAdaptor_Surface(f)) for f in _faces(unified))
    holes = _hole_axes(unified)
    layout = []
    for h in holes:
        rel = centroid - h["origin"]
        dist = float(np.linalg.norm(rel - h["direction"] * rel.dot(h["direction"])))
        layout.append([h["diameter"], round(dist, 2)])

    return {
        "volume_mm3": round(vol.Mass(), 3),
        "area_mm2": round(area.Mass(), 3),
        "extents_mm": [round(e, 3) for e in extents],
        "inertia": [round(x, 1) for x in moments],
        "holes": {f"Ø{d:g}": n for d, n in sorted(Counter(h["diameter"] for h in holes).items())},
        "hole_layout": sorted(layout),
        "features": _feature_sizes(unified),
        "faces": dict(sorted(faces.items())),
        "solids": solids,
    }


def _rel(a: float, b: float) -> float:
    return abs(a - b) / max(abs(b), 1e-9)


def _layout_ok(a: List[List[float]], b: List[List[float]]) -> bool:
    return len(a) == len(b) and all(
        abs(x[0] - y[0]) <= 0.01 and abs(x[1] - y[1]) <= LAYOUT_MM for x, y in zip(a, b))


def compare(candidate: Dict[str, Any], reference: Dict[str, Any]) -> Dict[str, Any]:
    """Grade a fingerprint against the reference fingerprint (see the module docstring)."""
    d_vol = (candidate["volume_mm3"] - reference["volume_mm3"]) / reference["volume_mm3"]
    d_area = (candidate["area_mm2"] - reference["area_mm2"]) / reference["area_mm2"]
    d_ext = max(abs(a - b) for a, b in zip(candidate["extents_mm"], reference["extents_mm"]))
    d_inertia = max(_rel(a, b) for a, b in zip(candidate["inertia"], reference["inertia"]))
    holes_ok = candidate["holes"] == reference["holes"]
    layout_ok = holes_ok and _layout_ok(candidate["hole_layout"], reference["hole_layout"])
    features_ok = candidate["features"] == reference["features"]
    faces_ok = candidate["faces"] == reference["faces"]
    solid_ok = candidate.get("solids", 1) == 1

    if (solid_ok and layout_ok and features_ok and faces_ok and abs(d_vol) <= MATCH_REL
            and abs(d_area) <= MATCH_REL and d_ext <= MATCH_MM and d_inertia <= MATCH_REL):
        verdict = "match"
    elif solid_ok and layout_ok and abs(d_vol) <= NEAR_VOL and d_ext <= NEAR_MM:
        verdict = "near"
    else:
        verdict = "differs"

    reasons = []
    if not solid_ok:
        reasons.append(f"{candidate.get('solids')} solids instead of 1")
    if not holes_ok:
        reasons.append(f"holes {candidate['holes']} vs {reference['holes']}")
    elif not layout_ok:
        reasons.append("a hole is in the wrong place (distance from the centroid differs)")
    if d_ext > MATCH_MM:
        reasons.append(f"extents {candidate['extents_mm']} vs {reference['extents_mm']}")
    if abs(d_vol) > MATCH_REL:
        reasons.append(f"volume {d_vol * 100:+.3f} %")
    if abs(d_area) > MATCH_REL:
        reasons.append(f"area {d_area * 100:+.3f} %")
    if d_inertia > MATCH_REL and layout_ok and d_ext <= MATCH_MM:
        reasons.append(f"inertia {d_inertia * 100:.3f} % off")
    if not features_ok:
        diff = {k: [candidate["features"][k], reference["features"][k]]
                for k in reference["features"] if candidate["features"][k] != reference["features"][k]}
        reasons.append(f"feature sizes differ {diff}")
    if not faces_ok:
        reasons.append(f"faces {candidate['faces']} vs {reference['faces']}")

    return {
        "verdict": verdict,
        "volume_delta_pct": round(d_vol * 100, 4),
        "area_delta_pct": round(d_area * 100, 4),
        "extent_delta_mm": round(d_ext, 3),
        "inertia_delta_pct": round(d_inertia * 100, 4),
        "holes_match": holes_ok,
        "layout_match": layout_ok,
        "features_match": features_ok,
        "faces_match": faces_ok,
        "reasons": reasons,
    }


def compare_files(candidate: ShapeLike, reference: ShapeLike) -> Dict[str, Any]:
    ref = fingerprint(reference)
    cand = fingerprint(candidate)
    return {**compare(cand, ref), "candidate": cand, "reference": ref}


def reference_fingerprints(cache_dir: Path, keys: Optional[Iterable[str]] = None
                           ) -> Dict[str, Dict[str, Any]]:
    """Build the reference parts (through the same runner the agent uses) and fingerprint
    their STEP files. Built STEP files are kept in cache_dir."""
    from cad_exec import execute_cadquery_code
    from parts import BY_KEY, PARTS

    out = {}
    for part in [BY_KEY[k] for k in keys] if keys else PARTS:
        step = Path(cache_dir) / f"{part.key}.step"
        if not step.exists():
            run = execute_cadquery_code(part.script.read_text(encoding="utf-8"),
                                        out_dir=Path(cache_dir), stem=part.key)
            if not run["ok"]:
                raise RuntimeError(f"reference {part.key} failed to build: {run['error']}")
        out[part.key] = fingerprint(step)
    return out


if __name__ == "__main__":
    import argparse
    import json
    import tempfile

    ap = argparse.ArgumentParser(description="Grade a STEP file against a reference part")
    ap.add_argument("candidate", help="STEP file written by the agent")
    ap.add_argument("reference", help="reference STEP file, or a part key from parts.py")
    args = ap.parse_args()
    if Path(args.reference).exists():
        report = compare_files(args.candidate, args.reference)
    else:
        ref = reference_fingerprints(Path(tempfile.mkdtemp()), [args.reference])[args.reference]
        report = {**compare(fingerprint(args.candidate), ref), "reference": ref}
    print(json.dumps(report, indent=2, ensure_ascii=False))
