#!/usr/bin/env python3
"""tools/drawing.py — A3 engineering drawing (KS B 0001 / ISO 128, third angle) from a solid.

    python tools/drawing.py examples/out/l_bracket.step -o l_bracket.svg --title "L-bracket"
    python tools/drawing.py examples/l_bracket.py -o l_bracket.svg --png l_bracket.png

What ends up on the sheet (420 x 297 mm, 1 SVG user unit = 1 mm of paper):

* FRONT view lower left, TOP view above it, RIGHT side view to its right (3각법 / third-angle
  projection, ISO 5456-2), all at one standard scale; an ISOMETRIC view in the free space,
  at its own (labelled) scale.
* Exact hidden-line removal with OCCT (HLRBRep_Algo): visible edges and silhouettes as
  continuous 0.5 mm lines, hidden edges as 0.25 mm dashes, long-dash-dot centre lines through
  holes and round features (crosses where the axis points at the viewer, axis lines where it
  lies in the paper plane, the pitch circle of bolt-hole patterns).
* Overall dimensions (X and Z on the front view, Y on the top view; a diameter symbol when the
  extent is a full cylinder, and no duplicate of a diameter already given).
* An automatic hole table (cylindrical bores whose material is outside the cylinder, grouped by
  diameter, axis and through/blind), an ISO 7200-style title block and the sheet frame.

Part coordinates: X right, Y away from the viewer, Z up. FRONT looks from -Y toward +Y,
TOP from +Z down, RIGHT from +X toward -X.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Sphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape

__all__ = ["make_drawing", "load_shape", "run_cadquery_script", "find_holes", "svg_to_png",
           "parse_scale", "VIEWS"]

# --------------------------------------------------------------------------------------
# sheet and drafting constants (mm on paper)
# --------------------------------------------------------------------------------------
SHEET_W, SHEET_H = 420.0, 297.0
FRAME = (20.0, 10.0, 410.0, 287.0)          # ISO 5457: 20 mm filing margin left, 10 mm elsewhere
TB_W, TB_H = 180.0, 40.0                    # title block, bottom right
FONT = "Pretendard, 'Noto Sans KR', sans-serif"
TEXT_H = 3.5                                # dimension / general text height
LW_VIS, LW_HID, LW_THIN, LW_FRAME = 0.5, 0.25, 0.18, 0.7
HID_DASH = (3.0, 1.5)                       # dash, gap
CTR_DASH = (8.0, 1.5, 0.5, 1.5)             # long dash, gap, dot, gap
ARROW_L, ARROW_HW = 3.0, 0.5                # arrowhead length, half width (~19 deg included)
DIM_OFFSET = 10.0                           # outline -> first dimension line
EXT_GAP, EXT_OVER = 1.0, 2.0                # extension line: gap at the part, overshoot
CTR_OVER = 3.0                              # centre lines run past the outline by this much
GAP = 5.0                                   # clearance between blocks on the sheet

ORTHO_SCALES = ((5, 1), (2, 1), (1, 1), (1, 2), (1, 2.5), (1, 5), (1, 10))
FALLBACK_SCALES = ((1, 20), (1, 50), (1, 100))

#        toward the viewer (projector Z)   paper right (projector X)
VIEWS = {
    "front": ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0)),
    "top": ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    "right": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "iso": ((1.0, -1.0, 1.0), (1.0, 1.0, 0.0)),
}
# which model axes run along paper (right, up) in each orthographic view
VIEW_AXES = {"front": (0, 2), "top": (0, 1), "right": (1, 2)}
AXIS_NAMES = "XYZ"


# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------
@dataclass
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    def grow(self, m: float) -> "Rect":
        return Rect(self.x0 - m, self.y0 - m, self.x1 + m, self.y1 + m)

    def moved(self, dx: float, dy: float) -> "Rect":
        return Rect(self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy)

    def hits(self, o: "Rect") -> bool:
        return self.x0 < o.x1 and o.x0 < self.x1 and self.y0 < o.y1 and o.y0 < self.y1

    def inside(self, o: "Rect", eps: float = 1e-6) -> bool:
        return (self.x0 >= o.x0 - eps and self.y0 >= o.y0 - eps and self.x1 <= o.x1 + eps
                and self.y1 <= o.y1 + eps)

    def as_list(self) -> list:
        return [round(float(v), 3) for v in (self.x0, self.y0, self.x1, self.y1)]


TB_RECT = Rect(FRAME[2] - TB_W, FRAME[3] - TB_H, FRAME[2], FRAME[3])
DRAW_AREA = Rect(FRAME[0] + 5.0, FRAME[1] + 5.0, FRAME[2] - 5.0, FRAME[3] - 5.0)


def _fmt(v: float, nd: int = 2) -> str:
    """80.0 -> '80', 120.10 -> '120.1', 4.5 -> '4.5'."""
    s = f"{round(float(v), nd):.{nd}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _n(v: float) -> str:
    """Compact coordinate for SVG output (0.001 mm resolution)."""
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _esc(s: str) -> str:
    return _xml_escape(str(s), {'"': "&quot;"})


def _text_w(s: str, size: float) -> float:
    """Rough advance width of `s` in Pretendard at font-size `size` (mm)."""
    w = 0.0
    for ch in s:
        o = ord(ch)
        if 0xAC00 <= o <= 0xD7A3 or 0x3130 <= o <= 0x318F or 0x4E00 <= o <= 0x9FFF:
            w += 0.93
        elif ch == " ":
            w += 0.27
        elif ch in ".,:;'|!":
            w += 0.28
        elif ch in "()[]-/":
            w += 0.36
        elif ch in "Ø×⌴↧":
            w += 0.75
        elif ch.isupper() or ch.isdigit():
            w += 0.64
        else:
            w += 0.54
    return w * size


def parse_scale(scale) -> tuple | None:
    """'1:2' / '2:1' / 0.5 / (1, 2) -> (a, b) meaning a:b. None stays None."""
    if scale is None or scale == "":
        return None
    if isinstance(scale, (tuple, list)) and len(scale) == 2:
        a, b = float(scale[0]), float(scale[1])
    elif isinstance(scale, (int, float)):
        v = float(scale)
        if v <= 0:
            raise ValueError(f"scale must be positive, got {scale!r}")
        a, b = (v, 1.0) if v >= 1 else (1.0, 1.0 / v)
    else:
        s = str(scale).strip().replace("/", ":")
        if ":" not in s:
            return parse_scale(float(s))
        sa, sb = s.split(":", 1)
        a, b = float(sa), float(sb)
    if a <= 0 or b <= 0:
        raise ValueError(f"scale must be positive, got {scale!r}")
    return (a, b)


def _scale_str(sc: tuple) -> str:
    return f"{_fmt(sc[0], 3)}:{_fmt(sc[1], 3)}"


def _scale_val(sc: tuple) -> float:
    return sc[0] / sc[1]


def _unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def view_basis(name: str):
    """(toward_viewer, paper_right, paper_up) unit vectors of a view, as HLRAlgo_Projector uses them."""
    n, x = VIEWS[name]
    n, x = _unit(n), _unit(x)
    return n, x, np.cross(n, x)


# --------------------------------------------------------------------------------------
# input
# --------------------------------------------------------------------------------------
def run_cadquery_script(path) -> object:
    """Exec a CadQuery script (trusted repo file) in a fresh namespace and return its `result`
    (or the last object passed to show_object)."""
    path = Path(path).resolve()
    shown: list = []
    ns = {
        "__name__": "__cq_drawing__",
        "__file__": str(path),
        "show_object": lambda obj, *a, **k: shown.append(obj),
        "debug": lambda *a, **k: None,
    }
    code = compile(path.read_text(encoding="utf-8"), str(path), "exec")
    sys.path.insert(0, str(path.parent))
    try:
        exec(code, ns)  # noqa: S102 - trusted example scripts, by design
    finally:
        try:
            sys.path.remove(str(path.parent))
        except ValueError:
            pass
    if ns.get("result") is not None:
        return ns["result"]
    if shown:
        return shown[-1]
    raise ValueError(f"{path} does not define `result` (or call show_object)")


def load_shape(shape) -> TopoDS_Shape:
    """Workplane / cq.Shape / cq.Assembly / TopoDS_Shape / path to .step|.stp|.brep|.py -> TopoDS_Shape."""
    import cadquery as cq

    if isinstance(shape, (str, os.PathLike)):
        path = Path(shape)
        if not path.exists():
            raise FileNotFoundError(path)
        suf = path.suffix.lower()
        if suf in (".step", ".stp"):
            return load_shape(cq.importers.importStep(str(path)))
        if suf == ".py":
            return load_shape(run_cadquery_script(path))
        if suf == ".brep":
            return cq.Shape.importBrep(str(path)).wrapped
        raise ValueError(f"unsupported input {path.name}: expected .step/.stp, .brep or a CadQuery .py")
    if isinstance(shape, TopoDS_Shape):
        return shape
    if isinstance(shape, cq.Assembly):
        return shape.toCompound().wrapped
    if isinstance(shape, cq.Workplane):
        vals = [v for v in shape.vals() if isinstance(v, cq.Shape)]
        solids = [s for v in vals for s in v.Solids()] or vals
        if not solids:
            raise ValueError("the Workplane holds no shapes")
        return solids[0].wrapped if len(solids) == 1 else cq.Compound.makeCompound(solids).wrapped
    if isinstance(shape, cq.Shape):
        return shape.wrapped
    wrapped = getattr(shape, "wrapped", None)
    if isinstance(wrapped, TopoDS_Shape):
        return wrapped
    raise TypeError(f"cannot draw a {type(shape).__name__}")


def _bbox3d(shape: TopoDS_Shape) -> tuple:
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid():
        raise ValueError("the shape is empty")
    return box.Get()  # xmin, ymin, zmin, xmax, ymax, zmax


# --------------------------------------------------------------------------------------
# projection (exact HLR)
# --------------------------------------------------------------------------------------
@dataclass
class View:
    name: str
    vis: list                       # polylines (k, 2) in projector coordinates, model mm
    hid: list
    thin: list
    umin: float = 0.0
    vmin: float = 0.0
    umax: float = 0.0
    vmax: float = 0.0
    scale: float = 1.0
    ox: float = 0.0                 # sheet x of umin
    oy: float = 0.0                 # sheet y of vmax (paper y grows downward)

    @property
    def du(self) -> float:
        return self.umax - self.umin

    @property
    def dv(self) -> float:
        return self.vmax - self.vmin

    def rect(self) -> Rect:
        return Rect(self.ox, self.oy, self.ox + self.du * self.scale, self.oy + self.dv * self.scale)

    def to_sheet(self, u: float, v: float) -> tuple:
        return (self.ox + (u - self.umin) * self.scale, self.oy + (self.vmax - v) * self.scale)

    def pts_to_sheet(self, pl: np.ndarray) -> np.ndarray:
        out = np.empty_like(pl)
        out[:, 0] = self.ox + (pl[:, 0] - self.umin) * self.scale
        out[:, 1] = self.oy + (self.vmax - pl[:, 1]) * self.scale
        return out

    def project3d(self, p) -> tuple:
        _, x, y = view_basis(self.name)
        p = np.asarray(p, dtype=float)
        return self.to_sheet(float(p @ x), float(p @ y))


def _rdp(pts: np.ndarray, eps: float) -> np.ndarray:
    """Ramer-Douglas-Peucker polyline simplification."""
    if len(pts) < 3:
        return pts
    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = pts[i], pts[j]
        seg = pts[i + 1:j] - a
        ab = b - a
        L = math.hypot(ab[0], ab[1])
        if L < 1e-12:
            d = np.hypot(seg[:, 0], seg[:, 1])
        else:
            d = np.abs(ab[0] * seg[:, 1] - ab[1] * seg[:, 0]) / L
        k = int(np.argmax(d))
        if d[k] > eps:
            m = i + 1 + k
            keep[m] = True
            stack.append((i, m))
            stack.append((m, j))
    return pts[keep]


def _discretize(edge, defl: float):
    try:
        c = BRepAdaptor_Curve(edge)
        u0, u1 = c.FirstParameter(), c.LastParameter()
        if c.GetType() == GeomAbs_Line:
            ps = [c.Value(u0), c.Value(u1)]
        else:
            d = GCPnts_QuasiUniformDeflection(c, defl, u0, u1)
            if d.IsDone() and d.NbPoints() >= 2:
                ps = [d.Value(i) for i in range(1, d.NbPoints() + 1)]
            else:
                ps = [c.Value(u0 + (u1 - u0) * i / 48.0) for i in range(49)]
    except Exception:  # noqa: BLE001 - a malformed HLR edge must not kill the drawing
        return None
    a = np.array([(p.X(), p.Y()) for p in ps], dtype=float)
    a = _rdp(a, defl * 0.5)
    if len(a) < 2 or float(np.ptp(a, axis=0).max()) < defl * 0.5:
        return None
    return a


def _dedupe(lines: list, nd: int = 4) -> list:
    seen, out = set(), []
    for pl in lines:
        r = np.round(pl, nd) + 0.0
        k, kr = r.tobytes(), r[::-1].tobytes()
        if k in seen or kr in seen:
            continue
        seen.add(k)
        out.append(pl)
    return out


def _straight(pl: np.ndarray, eps: float):
    """If the polyline lies on one straight line: (unit dir, offset, tmin, tmax), else None.
    Catches circles seen edge-on, which HLR returns as out-and-back degenerate curves."""
    p0 = pl[0]
    w = pl - p0
    dist = np.hypot(w[:, 0], w[:, 1])
    k = int(np.argmax(dist))
    if dist[k] < eps:
        return None
    u = w[k] / dist[k]
    if len(pl) > 2 and float(np.abs(w[:, 0] * u[1] - w[:, 1] * u[0]).max()) > eps:
        return None
    if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0):
        u = -u
    c = float(p0[0] * -u[1] + p0[1] * u[0])        # signed distance of the line from the origin
    t = pl @ u
    return u, c, float(t.min()), float(t.max())


def _merge_intervals(iv: list, tol: float) -> list:
    iv = sorted(iv)
    out = [list(iv[0])]
    for a, b in iv[1:]:
        if a <= out[-1][1] + tol:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _subtract_intervals(pieces: list, cuts: list, tol: float) -> list:
    out = []
    for a, b in pieces:
        cur = a
        for ca, cb in cuts:
            if cb <= cur + tol:
                continue
            if ca >= b - tol:
                break
            if ca > cur + tol:
                out.append([cur, ca])
            cur = max(cur, cb)
            if cur >= b - tol:
                break
        if cur < b - tol:
            out.append([cur, b])
    return out


def _clean_lines(vis: list, hid: list, eps: float) -> tuple:
    """Merge overlapping collinear straight lines (so dashes are not drawn twice out of phase)
    and drop hidden lines where a visible line lies on top of them (ISO 128 line priority)."""
    def split(lines):
        straight, curved = {}, []
        for pl in lines:
            s = _straight(pl, eps)
            if s is None:
                curved.append(pl)
                continue
            u, c, t0, t1 = s
            key = (round(math.atan2(u[1], u[0]), 5), round(c, 3))
            straight.setdefault(key, [u, c, []])[2].append((t0, t1))
        return straight, curved

    def seg(u, c, a, b):
        n = np.array([-u[1], u[0]])
        return np.array([n * c + u * a, n * c + u * b])

    sv, new_vis = split(vis)
    sh, new_hid = split(hid)
    merged_vis = {}
    for key, (u, c, iv) in sv.items():
        merged_vis[key] = _merge_intervals(iv, eps)
        new_vis += [seg(u, c, a, b) for a, b in merged_vis[key]]
    for key, (u, c, iv) in sh.items():
        pieces = _merge_intervals(iv, eps)
        if key in merged_vis:
            pieces = _subtract_intervals(pieces, merged_vis[key], eps)
        new_hid += [seg(u, c, a, b) for a, b in pieces if b - a > 4 * eps]
    return new_vis, new_hid


def project(shape: TopoDS_Shape, name: str, deflection: float, hidden: bool = True,
            smooth: bool = False) -> View:
    """Exact hidden-line projection of `shape` for view `name` (see VIEWS)."""
    n, x = VIEWS[name]
    algo = HLRBRep_Algo()
    algo.Add(shape)
    algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*n), gp_Dir(*x))))
    algo.Update()
    algo.Hide()
    hlr = HLRBRep_HLRToShape(algo)

    def collect(*methods) -> list:
        lines = []
        for m in methods:
            comp = getattr(hlr, m)()
            if comp.IsNull():
                continue
            BRepLib.BuildCurves3d_s(comp, 1e-6)
            exp = TopExp_Explorer(comp, TopAbs_EDGE)
            while exp.More():
                pl = _discretize(TopoDS.Edge_s(exp.Current()), deflection)
                if pl is not None:
                    lines.append(pl)
                exp.Next()
        return _dedupe(lines)

    # sharp edges + silhouettes; smooth (Rg1) and seam (RgN) edges are not drawn in the
    # orthographic views (ISO 128: tangent edges are not shown), only as thin lines in the iso.
    vis = collect("VCompound", "OutLineVCompound")
    hid = collect("HCompound", "OutLineHCompound") if hidden else []
    thin = collect("Rg1LineVCompound") if smooth else []
    vis, hid = _clean_lines(vis, hid, max(deflection, 1e-6))
    view = View(name, vis, hid, thin)
    pts = np.vstack(vis + hid + thin) if (vis or hid or thin) else np.zeros((1, 2))
    view.umin, view.vmin = (float(v) for v in pts.min(axis=0))
    view.umax, view.vmax = (float(v) for v in pts.max(axis=0))
    return view


# --------------------------------------------------------------------------------------
# features: cylinders -> holes, bosses, centre-line axes
# --------------------------------------------------------------------------------------
@dataclass
class _Cyl:
    point: np.ndarray       # foot of the perpendicular from the origin onto the axis
    dir: np.ndarray         # canonical unit direction
    radius: float
    concave: bool           # material outside the cylinder -> bore
    t0: float               # axial extent along dir, measured from point
    t1: float
    span: float             # angular extent (rad)


@dataclass
class _Group:
    point: np.ndarray
    dir: np.ndarray
    radius: float
    concave: bool
    items: list = field(default_factory=list)
    coverage: float = 0.0
    t0: float = 0.0
    t1: float = 0.0


@dataclass
class _Axis:
    point: np.ndarray
    dir: np.ndarray
    rmax: float
    t0: float
    t1: float
    full: bool = True           # whole cylinder (hole, boss) rather than a half-round end
    concave: bool = False
    pcd: tuple | None = None    # (centre point, radius) if the axis belongs to a bolt circle
    slot: int | None = None     # index of the axis at the other end of a slot


@dataclass
class _Sphere:
    center: np.ndarray
    radius: float
    convex: bool
    coverage: float             # fraction of the full sphere area


def _xyz(p) -> np.ndarray:
    return np.array([p.X(), p.Y(), p.Z()], dtype=float)


def _canon(d: np.ndarray) -> np.ndarray:
    i = int(np.argmax(np.abs(d)))
    return d if d[i] > 0 else -d


def _same_line(p1, d1, p2, d2, tol: float) -> bool:
    if abs(abs(float(d1 @ d2)) - 1.0) > 1e-6:
        return False
    w = p2 - p1
    return float(np.linalg.norm(w - (w @ d1) * d1)) < tol


def _cylinder_faces(shape: TopoDS_Shape) -> list:
    out = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        exp.Next()
        try:
            surf = BRepAdaptor_Surface(face, True)
            if surf.GetType() != GeomAbs_Cylinder:
                continue
            cyl = surf.Cylinder()
            ax = cyl.Axis()
            loc, d = _xyz(ax.Location()), _xyz(ax.Direction())
            umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
            p, nv = gp_Pnt(), gp_Vec()
            BRepGProp_Face(face).Normal(0.5 * (umin + umax), 0.5 * (vmin + vmax), p, nv)
        except Exception:  # noqa: BLE001
            continue
        P, N = _xyz(p), np.array([nv.X(), nv.Y(), nv.Z()])
        w = P - loc
        radial = w - (w @ d) * d
        concave = bool(N @ radial < 0.0)        # face normal points at the axis -> bore
        dc = _canon(d)
        foot = loc - (loc @ dc) * dc
        ta = float((loc + vmin * d - foot) @ dc)
        tb = float((loc + vmax * d - foot) @ dc)
        out.append(_Cyl(foot, dc, float(cyl.Radius()), concave, min(ta, tb), max(ta, tb),
                        float(umax - umin)))
    return out


def _cone_faces(shape: TopoDS_Shape) -> list:
    """Cones (countersinks, chamfers, drill points) as dicts on canonical axes."""
    out = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        exp.Next()
        try:
            surf = BRepAdaptor_Surface(face, True)
            if surf.GetType() != GeomAbs_Cone:
                continue
            cone = surf.Cone()
            ax = cone.Axis()
            loc, d = _xyz(ax.Location()), _xyz(ax.Direction())
            semi, r0 = float(cone.SemiAngle()), float(cone.RefRadius())
            umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
            p, nv = gp_Pnt(), gp_Vec()
            BRepGProp_Face(face).Normal(0.5 * (umin + umax), 0.5 * (vmin + vmax), p, nv)
        except Exception:  # noqa: BLE001
            continue
        P, N = _xyz(p), np.array([nv.X(), nv.Y(), nv.Z()])
        w = P - loc
        concave = bool(N @ (w - (w @ d) * d) < 0.0)   # material outside: countersink / bore chamfer
        dc = _canon(d)
        foot = loc - (loc @ dc) * dc
        ends = sorted((r0 + v * math.sin(semi), float((loc + v * math.cos(semi) * d - foot) @ dc))
                      for v in (vmin, vmax))
        out.append({"point": foot, "dir": dc, "small": ends[0], "large": ends[1],
                    "angle": 2.0 * abs(math.degrees(semi)), "concave": concave})
    return out


def _sphere_faces(shape: TopoDS_Shape, tol: float) -> list:
    spheres: list = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        exp.Next()
        try:
            surf = BRepAdaptor_Surface(face, True)
            if surf.GetType() != GeomAbs_Sphere:
                continue
            sph = surf.Sphere()
            c, r = _xyz(sph.Location()), float(sph.Radius())
            umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
            p, nv = gp_Pnt(), gp_Vec()
            BRepGProp_Face(face).Normal(0.5 * (umin + umax), 0.5 * (vmin + vmax), p, nv)
        except Exception:  # noqa: BLE001
            continue
        convex = bool(np.array([nv.X(), nv.Y(), nv.Z()]) @ (_xyz(p) - c) > 0.0)
        frac = (umax - umin) * (math.sin(vmax) - math.sin(vmin)) / (4.0 * math.pi)
        for s in spheres:
            if s.convex == convex and abs(s.radius - r) < tol and np.linalg.norm(s.center - c) < tol:
                s.coverage += frac
                break
        else:
            spheres.append(_Sphere(c, r, convex, frac))
    return spheres


def _group_cylinders(cyls: list, tol: float) -> list:
    groups: list = []
    for c in cyls:
        for g in groups:
            if (g.concave == c.concave and abs(g.radius - c.radius) < tol
                    and _same_line(g.point, g.dir, c.point, c.dir, tol)):
                g.items.append(c)
                break
        else:
            groups.append(_Group(c.point, c.dir, c.radius, c.concave, [c]))
    for g in groups:
        items = sorted(g.items, key=lambda c: c.t0)
        clusters: list = []
        for c in items:   # faces overlapping along the axis add up their angular spans
            if clusters and c.t0 < clusters[-1][1] - tol:
                clusters[-1][1] = max(clusters[-1][1], c.t1)
                clusters[-1][2] += c.span
            else:
                clusters.append([c.t0, c.t1, c.span])
        g.coverage = max(cl[2] for cl in clusters)
        g.t0 = min(c.t0 for c in items)
        g.t1 = max(c.t1 for c in items)
    return groups


class _Inside:
    """Point-in-solid test over all solids of a shape."""

    def __init__(self, shape: TopoDS_Shape):
        self.classifiers = []
        exp = TopExp_Explorer(shape, TopAbs_SOLID)
        while exp.More():
            self.classifiers.append(BRepClass3d_SolidClassifier(exp.Current()))
            exp.Next()

    def __bool__(self) -> bool:
        return bool(self.classifiers)

    def __call__(self, p) -> bool:
        pnt = gp_Pnt(float(p[0]), float(p[1]), float(p[2]))
        for c in self.classifiers:
            c.Perform(pnt, 1e-7)
            if c.State() == TopAbs_IN:
                return True
        return False


def _perp(d: np.ndarray):
    a = np.array([1.0, 0.0, 0.0]) if abs(d[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = _unit(np.cross(d, a))
    return e1, np.cross(d, e1)


def _end_closed(inside: _Inside, g: _Group, t_end: float, sign: float) -> bool:
    """Is there material right past this end of the bore (a bottom), on a ring just inside its wall?"""
    e1, e2 = _perp(g.dir)
    r = g.radius
    for cap, frac in ((0.3, 0.1), (1.0, 0.3), (2.0, 0.6)):
        c = g.point + g.dir * (t_end + sign * min(cap, frac * r))
        n_in = 0
        for k in range(8):
            a = (k + 0.5) * math.pi / 4.0
            n_in += inside(c + 0.95 * r * (math.cos(a) * e1 + math.sin(a) * e2))
        if n_in >= 5:
            return True
    return False


def _evenly_spaced(points: list, centre: np.ndarray, d: np.ndarray, tol_deg: float = 0.5) -> bool:
    """Equal angular pitch around the axis: a bolt circle. Four holes on the corners of a
    rectangle are also equidistant from its centre, but they are a rectangular pattern."""
    e1, e2 = _perp(d)
    ang = sorted(math.atan2(float((p - centre) @ e2), float((p - centre) @ e1)) for p in points)
    n = len(ang)
    gaps = [(ang[(k + 1) % n] - ang[k]) % (2.0 * math.pi) for k in range(n)]
    return max(abs(g - 2.0 * math.pi / n) for g in gaps) < math.radians(tol_deg)


def _axis_label(d: np.ndarray) -> str:
    i = int(np.argmax(np.abs(d)))
    return AXIS_NAMES[i] if abs(d[i]) > 1.0 - 1e-6 else "other"


@dataclass
class Features:
    groups: list
    holes: list         # table rows (dicts)
    axes: list          # _Axis for centre lines
    spheres: list       # _Sphere (full balls get centre marks)
    dia_axis: dict      # model axis index -> ("C", group) / ("S", sphere) spanning that extent


def _analyse(shape: TopoDS_Shape, bb: tuple, size: float) -> Features:
    tol = max(1e-4, 1e-6 * size)
    groups = _group_cylinders(_cylinder_faces(shape), tol)
    cones = _cone_faces(shape)
    spheres = _sphere_faces(shape, tol)
    full = 2.0 * math.pi - 0.05
    half = math.pi - 0.05
    inside = _Inside(shape)

    def mouth(g, t_open: float, outward: float) -> float:
        """Axial length of a chamfer or countersink cone at the open end of a bore: a depth is
        measured from the surface the hole starts in, not from where the cylinder starts."""
        near = max(10 * tol, 0.01 * g.radius)
        for cn in cones:
            if not cn["concave"] or not _same_line(g.point, g.dir, cn["point"], cn["dir"], tol):
                continue
            (rs, ts), (rl, tl) = cn["small"], cn["large"]
            if abs(rs - g.radius) <= near and abs(ts - t_open) <= near and (tl - ts) * outward > 0:
                return abs(tl - ts)
        return 0.0

    # ---- individual holes: concave cylinders with at least 270° of arc ----------------
    # (a keyway may interrupt a bore; fillets and half shells stay out)
    bores = [g for g in groups if g.concave and g.coverage >= 1.5 * math.pi]
    info = {}
    for i, g in enumerate(bores):
        through, depth, closed_t = None, None, None
        if inside:
            c0 = _end_closed(inside, g, g.t0, -1.0)
            c1 = _end_closed(inside, g, g.t1, +1.0)
            if not c0 and not c1:
                through = True
            elif c0 != c1:
                closed_t = g.t0 if c0 else g.t1
                open_t, outward = (g.t1, 1.0) if c0 else (g.t0, -1.0)
                through, depth = False, g.t1 - g.t0 + mouth(g, open_t, outward)
        # countersink: a coaxial cone starting at the bore radius at an open end and widening
        # outward; small ones (< 1.4 x bore radius or < 0.75 mm radial) are edge chamfers.
        csk = None
        near = max(10 * tol, 0.01 * g.radius)
        for cn in cones:
            if not cn["concave"] or not _same_line(g.point, g.dir, cn["point"], cn["dir"], tol):
                continue
            (rs, ts), (rl, tl) = cn["small"], cn["large"]
            if abs(rs - g.radius) > near or rl < 1.4 * rs or rl - rs < 0.75:
                continue
            at_end = (abs(ts - g.t1) <= near and tl > ts) or (abs(ts - g.t0) <= near and tl < ts)
            if at_end:
                csk = (2.0 * rl, cn["angle"])
                break
        info[i] = {"group": g, "through": through, "depth": depth, "closed_t": closed_t,
                   "cbore": None, "csk": csk}

    # counterbores: a blind bore whose bottom sits on the end of a smaller coaxial bore
    for i, hi in info.items():
        if hi["through"] is not False:
            continue
        g = hi["group"]
        for j, hj in info.items():
            gj = hj["group"]
            if j == i or gj.radius >= g.radius or not _same_line(g.point, g.dir, gj.point, gj.dir, tol):
                continue
            slack = max(0.05, 0.6 * (g.radius - gj.radius))
            tc = hi["closed_t"]
            if min(abs(gj.t0 - tc), abs(gj.t1 - tc)) <= slack and hj["cbore"] is None:
                hj["cbore"] = (2.0 * g.radius, hi["depth"])
                hi["absorbed"] = True
                break

    # ---- centre-line axes (holes, bosses, half-round ends) ----------------------------
    axes: list = []
    for g in groups:
        if g.coverage < half:
            continue                                   # fillets and other partial rounds
        for a in axes:
            if _same_line(a.point, a.dir, g.point, g.dir, tol):
                a.rmax = max(a.rmax, g.radius)
                a.t0, a.t1 = min(a.t0, g.t0), max(a.t1, g.t1)
                a.full = a.full or g.coverage >= full
                a.concave = a.concave and g.concave
                break
        else:
            axes.append(_Axis(g.point.copy(), g.dir.copy(), g.radius, g.t0, g.t1,
                              full=g.coverage >= full, concave=g.concave))

    for cn in cones:                                   # chamfers/countersinks extend the axis
        for a in axes:
            if _same_line(a.point, a.dir, cn["point"], cn["dir"], tol):
                a.t0 = min(a.t0, cn["small"][1], cn["large"][1])
                a.t1 = max(a.t1, cn["small"][1], cn["large"][1])
                break

    # slots: two half-round concave ends, mutual nearest, with air between them
    ends = [i for i, a in enumerate(axes) if not a.full and a.concave]
    nearest = {}
    for i in ends:
        best = None
        for j in ends:
            A, B = axes[i], axes[j]
            if j == i or abs(abs(float(A.dir @ B.dir)) - 1.0) > 1e-6 or abs(A.rmax - B.rmax) > tol:
                continue
            w = B.point - A.point
            dist = float(np.linalg.norm(w - (w @ A.dir) * A.dir))
            if best is None or dist < best[0]:
                best = (dist, j)
        if best is not None:
            nearest[i] = best[1]
    for i, j in nearest.items():
        if i < j and nearest.get(j) == i and inside:
            A, B = axes[i], axes[j]
            tm = 0.5 * (max(A.t0, B.t0) + min(A.t1, B.t1))
            if not inside(0.5 * (A.point + B.point) + A.dir * tm):
                A.slot, B.slot = j, i

    # bolt circles: >= 3 equal parallel bores equidistant from another (parallel) axis
    pcd_of = {}
    by_kind: dict = {}
    for i, hi in info.items():
        if hi.get("absorbed"):
            continue
        g = hi["group"]
        key = (round(2 * g.radius, 3), tuple(np.round(g.dir, 6)))
        by_kind.setdefault(key, []).append(i)
    for members in by_kind.values():
        if len(members) < 3:
            continue
        d = bores[members[0]].dir
        for a in axes:
            if abs(abs(float(a.dir @ d)) - 1.0) > 1e-6:
                continue
            if any(_same_line(a.point, a.dir, bores[m].point, d, tol) for m in members):
                continue
            rho = []
            for m in members:
                w = bores[m].point - a.point
                rho.append(float(np.linalg.norm(w - (w @ d) * d)))
            if (max(rho) - min(rho) < max(tol, 1e-3) and min(rho) > bores[members[0]].radius
                    and _evenly_spaced([bores[m].point for m in members], a.point, d)):
                for m in members:
                    pcd_of[m] = (a.point.copy(), float(np.mean(rho)))
                break
    for m, pcd in pcd_of.items():
        g = bores[m]
        for a in axes:
            if _same_line(a.point, a.dir, g.point, g.dir, tol):
                a.pcd = pcd

    # ---- hole table rows ----------------------------------------------------------------
    rows: dict = {}
    for i, hi in info.items():
        if hi.get("absorbed"):
            continue
        g = hi["group"]
        dia = round(2.0 * g.radius, 2)
        depth = round(hi["depth"], 2) if hi["depth"] is not None else None
        cb = (round(hi["cbore"][0], 2), round(hi["cbore"][1], 2)) if hi["cbore"] else None
        csk = (round(hi["csk"][0], 2), round(hi["csk"][1], 1)) if hi["csk"] else None
        pcd = round(2.0 * pcd_of[i][1], 2) if i in pcd_of else None
        key = (dia, _axis_label(g.dir), hi["through"], depth, cb, csk, pcd)
        rows[key] = rows.get(key, 0) + 1
    order = {"Z": 0, "X": 1, "Y": 2, "other": 3}
    holes = []
    for (dia, axis, through, depth, cb, csk, pcd), count in sorted(
            rows.items(), key=lambda kv: (kv[0][0], order[kv[0][1]], str(kv[0][2:]))):
        label = f"{count}×Ø{_fmt(dia)}"
        if through is True:
            label += " THRU"
        elif through is False:
            label += f" ↧{_fmt(depth)}"
        if cb:
            label += f" ⌴Ø{_fmt(cb[0])} ↧{_fmt(cb[1])}"
        if csk:
            label += f" ⌵Ø{_fmt(csk[0])}×{_fmt(csk[1], 1)}°"
        row = {"count": count, "diameter": dia, "axis": axis, "through": through, "label": label}
        if depth is not None:
            row["depth"] = depth
        if cb:
            row["cbore_diameter"], row["cbore_depth"] = cb
        if csk:
            row["csk_diameter"], row["csk_angle"] = csk
        if pcd:
            row["pcd"] = pcd
        text = f"{label} ({axis})" if axis != "other" else f"{label} (oblique)"
        if pcd:
            text += f", PCD Ø{_fmt(pcd)}"
        row["text"] = text
        holes.append(row)

    # ---- which overall extents are a diameter (full convex cylinder / ball reaching both sides)
    dia_axis = {}
    lo, hi_ = bb[:3], bb[3:]
    ext_tol = max(1e-3, 1e-6 * size)
    for gi, g in enumerate(groups):
        if g.concave or g.coverage < full:
            continue
        for k in range(3):
            if abs(g.dir[k]) > 1e-6 or k in dia_axis:
                continue
            c = g.point[k]
            if abs(c - g.radius - lo[k]) < ext_tol and abs(c + g.radius - hi_[k]) < ext_tol:
                dia_axis[k] = ("C", gi)
    for si, s in enumerate(spheres):
        if not s.convex or s.coverage < 0.98:
            continue
        for k in range(3):
            if k not in dia_axis and abs(s.center[k] - s.radius - lo[k]) < ext_tol \
                    and abs(s.center[k] + s.radius - hi_[k]) < ext_tol:
                dia_axis[k] = ("S", si)
    balls = [s for s in spheres if s.coverage >= 0.98]
    return Features(groups, holes, axes, balls, dia_axis)


def find_holes(shape) -> list:
    """Hole table rows for a shape (same format as make_drawing()['holes'])."""
    topo = load_shape(shape)
    bb = _bbox3d(topo)
    size = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
    return [{k: v for k, v in h.items() if k != "text"} for h in _analyse(topo, bb, size).holes]


# --------------------------------------------------------------------------------------
# layout
# --------------------------------------------------------------------------------------
class _Grid:
    """1 mm occupancy grid over the drawing area for placing blocks without overlaps."""

    def __init__(self, area: Rect, res: float = 1.0):
        self.area, self.res = area, res
        self.nx, self.ny = int(area.w // res), int(area.h // res)
        self.occ = np.zeros((self.ny, self.nx), dtype=np.int32)
        self._S = None

    def _cells(self, r: Rect):
        a, res = self.area, self.res
        j0 = int(math.floor((r.x0 - a.x0) / res + 1e-9))
        j1 = int(math.ceil((r.x1 - a.x0) / res - 1e-9))
        i0 = int(math.floor((r.y0 - a.y0) / res + 1e-9))
        i1 = int(math.ceil((r.y1 - a.y0) / res - 1e-9))
        return i0, i1, j0, j1

    def mark(self, r: Rect):
        i0, i1, j0, j1 = self._cells(r)
        i0, j0, i1, j1 = max(i0, 0), max(j0, 0), min(i1, self.ny), min(j1, self.nx)
        if i0 < i1 and j0 < j1:
            self.occ[i0:i1, j0:j1] = 1
            self._S = None

    def free(self, r: Rect) -> bool:
        i0, i1, j0, j1 = self._cells(r)
        if i0 < 0 or j0 < 0 or i1 > self.ny or j1 > self.nx:
            return False
        return not self.occ[i0:i1, j0:j1].any()

    def place(self, w: float, h: float, prefer: str = "tr") -> Rect | None:
        wc, hc = int(math.ceil(w / self.res)), int(math.ceil(h / self.res))
        if wc < 1 or hc < 1 or wc > self.nx or hc > self.ny:
            return None
        if self._S is None:
            S = np.zeros((self.ny + 1, self.nx + 1), dtype=np.int64)
            S[1:, 1:] = self.occ.cumsum(0).cumsum(1)
            self._S = S
        S = self._S
        win = S[hc:, wc:] - S[:-hc, wc:] - S[hc:, :-wc] + S[:-hc, :-wc]
        ii, jj = np.nonzero(win == 0)
        if len(ii) == 0:
            return None
        score = jj - ii if prefer == "tr" else jj + ii
        k = int(np.argmax(score))
        x0, y0 = self.area.x0 + jj[k] * self.res, self.area.y0 + ii[k] * self.res
        return Rect(x0, y0, x0 + w, y0 + h)

    def center(self, r: Rect) -> Rect:
        """Slide r (free) toward the middle of the free space around it, alternating between
        horizontal and vertical centring (each 1-D move stays inside the free span it measured)."""
        a, res = self.area, self.res
        cur = r
        for _ in range(4):
            moved = False
            for horizontal in (True, False):
                i0, i1, j0, j1 = self._cells(cur)
                i0, j0, i1, j1 = max(i0, 0), max(j0, 0), min(i1, self.ny), min(j1, self.nx)
                if horizontal:
                    L, Rr = j0, j1
                    while L > 0 and not self.occ[i0:i1, L - 1].any():
                        L -= 1
                    while Rr < self.nx and not self.occ[i0:i1, Rr].any():
                        Rr += 1
                    c = a.x0 + 0.5 * (L + Rr) * res
                    cand = Rect(c - cur.w / 2, cur.y0, c + cur.w / 2, cur.y1)
                else:
                    T, B = i0, i1
                    while T > 0 and not self.occ[T - 1, j0:j1].any():
                        T -= 1
                    while B < self.ny and not self.occ[B, j0:j1].any():
                        B += 1
                    c = a.y0 + 0.5 * (T + B) * res
                    cand = Rect(cur.x0, c - cur.h / 2, cur.x1, c + cur.h / 2)
                if (abs(cand.x0 - cur.x0) > 0.5 or abs(cand.y0 - cur.y0) > 0.5) and self.free(cand):
                    cur, moved = cand, True
            if not moved:
                break
        return cur


@dataclass
class _Layout:
    scale: tuple
    origin: dict                    # view -> (ox, oy) of its geometry rect
    rects: dict                     # view -> Rect (geometry)
    zones: dict                     # view -> Rect (geometry + annotations)
    iso_scale: tuple | None
    iso_rect: Rect | None
    table_rect: Rect | None
    notes_rect: Rect | None
    fits: bool = True


def _ortho_block(views: dict, s: float, margins: dict, gap: float):
    F, T, Rv = views["front"], views["top"], views["right"]
    wF, hF, hT, wR = F.du * s, F.dv * s, T.dv * s, Rv.du * s
    mF, mT, mR = margins["front"], margins["top"], margins["right"]   # (left, top, right, bottom)
    left = max(mF[0], mT[0])
    top = max(mT[1], mR[1] - (hT + gap))
    xF, yT = left, top
    yF = yT + hT + gap
    xR = xF + wF + gap
    rects = {"front": Rect(xF, yF, xF + wF, yF + hF),
             "top": Rect(xF, yT, xF + wF, yT + hT),
             "right": Rect(xR, yF, xR + wR, yF + hF)}
    zones = {k: Rect(r.x0 - margins[k][0], r.y0 - margins[k][1], r.x1 + margins[k][2], r.y1 + margins[k][3])
             for k, r in rects.items()}
    W = max(z.x1 for z in zones.values())
    H = max(z.y1 for z in zones.values())
    return W, H, rects, zones


def _iso_candidates(s: float) -> list:
    allsc = list(ORTHO_SCALES) + list(FALLBACK_SCALES)
    return [sc for sc in allsc if _scale_val(sc) <= s + 1e-9]


def _try_layout(sc: tuple, views: dict, margins: dict, iso_view: View, table_wh, notes_wh,
                label_wh, force: bool = False) -> _Layout | None:
    s = _scale_val(sc)
    best = None
    for gap in (24.0, 18.0):
        W, H, rects, zones = _ortho_block(views, s, margins, gap)
        options = []
        regA = Rect(DRAW_AREA.x0, DRAW_AREA.y0, TB_RECT.x0 - GAP, DRAW_AREA.y1)
        if W <= regA.w and H <= regA.h:      # whole block left of the title block
            options.append(("A", regA.x0 + 0.35 * (regA.w - W), regA.y0 + 0.5 * (regA.h - H)))
        regB = Rect(DRAW_AREA.x0, DRAW_AREA.y0, DRAW_AREA.x1, TB_RECT.y0 - GAP)
        if W <= regB.w and H <= regB.h:      # block above the title block
            options.append(("B", regB.x0 + min(10.0, 0.5 * (regB.w - W)), regB.y0 + 0.5 * (regB.h - H)))
        if not options and force:
            options.append(("F", DRAW_AREA.x0, DRAW_AREA.y0))
        for opt, dx, dy in options:
            r_m = {k: r.moved(dx, dy) for k, r in rects.items()}
            z_m = {k: z.moved(dx, dy) for k, z in zones.items()}
            grid = _Grid(DRAW_AREA)
            grid.mark(TB_RECT.grow(GAP))
            for z in z_m.values():
                grid.mark(z.grow(GAP))
            ok = True
            # hole table sits on top of the title block (right-aligned), notes above it
            table_rect = notes_rect = None
            top_edge = TB_RECT.y0
            if table_wh:
                tw, th = table_wh
                cand = Rect(TB_RECT.x1 - tw, TB_RECT.y0 - th, TB_RECT.x1, TB_RECT.y0)
                if cand.inside(Rect(FRAME[0], FRAME[1], FRAME[2], FRAME[3])) and \
                        not any(cand.hits(z.grow(GAP)) for z in z_m.values()):
                    table_rect = cand
                else:
                    table_rect = grid.place(tw, th, prefer="br")
                if table_rect is None:
                    ok = False
                else:
                    grid.mark(table_rect.grow(GAP))
                    if abs(table_rect.y1 - TB_RECT.y0) < 1e-6:
                        top_edge = table_rect.y0
            if notes_wh:
                nw, nh = notes_wh
                cand = Rect(TB_RECT.x1 - nw - 2.0, top_edge - 4.0 - nh, TB_RECT.x1 - 2.0, top_edge - 4.0)
                if cand.inside(DRAW_AREA.grow(3.0)) and not any(cand.hits(z.grow(GAP)) for z in z_m.values()) \
                        and not (table_rect and cand.hits(table_rect)):
                    notes_rect = cand
                else:
                    notes_rect = grid.place(nw, nh, prefer="br")
                if notes_rect is None:
                    ok = False
                else:
                    grid.mark(notes_rect.grow(GAP))
            # isometric view: largest scale (not above the orthographic one) that fits
            iso_sc = iso_rect = None
            for isc in _iso_candidates(s):
                v = _scale_val(isc)
                w = max(iso_view.du * v, label_wh[0])
                h = iso_view.dv * v + label_wh[1]
                r = grid.place(w, h, prefer="tr")
                if r is not None:
                    iso_sc, iso_rect = isc, grid.center(r)
                    break
            iso_ok = iso_sc is not None and (
                _scale_val(iso_sc) >= s / 2.5 - 1e-9
                or max(iso_view.du, iso_view.dv) * _scale_val(iso_sc) >= 45.0)
            score = (ok, iso_ok, _scale_val(iso_sc) if iso_sc else 0.0, gap, opt == "A")
            lay = _Layout(sc, {k: (r.x0, r.y0) for k, r in r_m.items()}, r_m, z_m, iso_sc, iso_rect,
                          table_rect, notes_rect, fits=ok and iso_ok and opt != "F")
            if best is None or score > best[0]:
                best = (score, lay)
        if best is not None and best[1].fits:
            break
    if best is None:
        return None
    if not best[1].fits and not force:
        return None
    return best[1]


# --------------------------------------------------------------------------------------
# SVG primitives
# --------------------------------------------------------------------------------------
def _path_d(pts) -> str:
    it = iter(pts)
    x, y = next(it)
    parts = [f"M{_n(x)} {_n(y)}"]
    parts.extend(f"L{_n(x)} {_n(y)}" for x, y in it)
    return "".join(parts)


def _poly_len(pts: np.ndarray) -> float:
    d = np.diff(pts, axis=0)
    return float(np.hypot(d[:, 0], d[:, 1]).sum())


def _fit_dash(length: float, pattern: tuple, closed: bool = False) -> str | None:
    """Stretch a dash pattern so an open line starts and ends with a full dash (ISO 128-20)."""
    period = sum(pattern)
    if closed:
        n = max(1, round(length / period))
        f = length / (n * period)
    else:
        first = pattern[0]
        if length <= first * 1.5:
            return None                         # short line: one continuous dash
        n = max(1, round((length - first) / period))
        f = length / (n * period + first)
    return " ".join(_n(p * f) for p in pattern)


def _line(x0, y0, x1, y1, cls: str, extra: str = "") -> str:
    return (f'<line class="{cls}" x1="{_n(x0)}" y1="{_n(y0)}" x2="{_n(x1)}" y2="{_n(y1)}"{extra}/>')


def _text(x, y, s, size=TEXT_H, anchor="start", rotate=None, weight=None, cls="txt") -> str:
    attrs = f'class="{cls}" x="{_n(x)}" y="{_n(y)}" font-size="{_n(size)}"'
    if anchor != "start":
        attrs += f' text-anchor="{anchor}"'
    if weight:
        attrs += f' font-weight="{weight}"'
    if rotate is not None:
        attrs += f' transform="rotate({_n(rotate)} {_n(x)} {_n(y)})"'
    return f"<text {attrs}>{_esc(s)}</text>"


def _arrow(tip, direction) -> str:
    """Filled arrowhead whose point is at `tip`, pointing along `direction`."""
    ux, uy = direction
    L = math.hypot(ux, uy)
    ux, uy = ux / L, uy / L
    bx, by = tip[0] - ARROW_L * ux, tip[1] - ARROW_L * uy
    px, py = -uy * ARROW_HW, ux * ARROW_HW
    return (f'<path class="arr" d="M{_n(tip[0])} {_n(tip[1])}L{_n(bx + px)} {_n(by + py)}'
            f'L{_n(bx - px)} {_n(by - py)}Z"/>')


def _ctr_line(p0, p1) -> str:
    L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
    dash = _fit_dash(L, CTR_DASH)
    style = f' style="stroke-dasharray:{dash}"' if dash else ' style="stroke-dasharray:none"'
    return _line(p0[0], p0[1], p1[0], p1[1], "ctr", style)


# --------------------------------------------------------------------------------------
# rendering pieces
# --------------------------------------------------------------------------------------
def _render_view(view: View, centre: list, label: str | None = None, label_y: float | None = None) -> list:
    out = [f'<g id="view-{view.name}">']
    for pl in view.hid:
        sp = view.pts_to_sheet(pl)
        closed = bool(np.allclose(sp[0], sp[-1], atol=1e-6))
        dash = _fit_dash(_poly_len(sp), HID_DASH, closed)
        style = f' style="stroke-dasharray:{dash}"' if dash else ' style="stroke-dasharray:none"'
        out.append(f'<path class="hid" d="{_path_d(sp)}"{style}/>')
    out.extend(centre)
    for pl in view.thin:
        out.append(f'<path class="thin" d="{_path_d(view.pts_to_sheet(pl))}"/>')
    for pl in view.vis:
        out.append(f'<path class="vis" d="{_path_d(view.pts_to_sheet(pl))}"/>')
    if label:
        r = view.rect()
        out.append(_text(0.5 * (r.x0 + r.x1), label_y, label, size=TEXT_H, anchor="middle"))
    out.append("</g>")
    return out


def _centre_lines(view: View, axes: list, spheres: list = ()) -> list:
    """Centre lines of one orthographic view: crosses where a round feature's axis points at the
    viewer (radial line + pitch circle for bolt circles, one line through both ends of a slot),
    axis lines where the axis lies in the paper plane, crosses at the centres of balls."""
    n, _, _ = view_basis(view.name)
    s = view.scale
    out = []
    side: dict = {}
    pcd_done, cross_done = set(), set()

    def arms(X, Y, arm, dirs):
        for ux, uy in dirs:                       # drawn from the centre out: dashes cross there
            out.append(_ctr_line((X, Y), (X + ux * arm, Y + uy * arm)))

    for idx, ax in enumerate(axes):
        c = abs(float(ax.dir @ n))
        if c > 1.0 - 1e-6:                                   # axis points at the viewer
            X, Y = view.project3d(ax.point)
            arm = ax.rmax * s + CTR_OVER
            if ax.slot is not None:
                if ax.slot < idx:
                    continue                                 # drawn with its partner
                other = axes[ax.slot]
                X2, Y2 = view.project3d(other.point)
                L = math.hypot(X2 - X, Y2 - Y)
                if L < 1e-9:
                    continue
                ux, uy = (X2 - X) / L, (Y2 - Y) / L
                out.append(_ctr_line((X, Y), (X - ux * arm, Y - uy * arm)))
                out.append(_ctr_line((X, Y), (X2, Y2)))
                out.append(_ctr_line((X2, Y2), (X2 + ux * arm, Y2 + uy * arm)))
                for px, py in ((X, Y), (X2, Y2)):
                    arms(px, py, arm, ((-uy, ux), (uy, -ux)))
                    cross_done.add((round(px, 2), round(py, 2)))
            elif ax.pcd is not None:
                PX, PY = view.project3d(ax.pcd[0])
                rho = ax.pcd[1] * s
                key = (round(PX, 3), round(PY, 3), round(rho, 3))
                if key not in pcd_done:
                    pcd_done.add(key)
                    dash = _fit_dash(2 * math.pi * rho, CTR_DASH, closed=True)
                    out.append(f'<circle class="ctr" cx="{_n(PX)}" cy="{_n(PY)}" r="{_n(rho)}" '
                               f'style="stroke-dasharray:{dash}"/>')
                ux, uy = X - PX, Y - PY
                L = math.hypot(ux, uy) or 1.0
                arms(X, Y, arm, ((ux / L, uy / L), (-ux / L, -uy / L)))
                cross_done.add((round(X, 2), round(Y, 2)))
            else:
                arms(X, Y, arm, ((1, 0), (-1, 0), (0, 1), (0, -1)))
                cross_done.add((round(X, 2), round(Y, 2)))
        elif c < 1e-6:                                       # axis lies in the paper plane
            p0 = np.array(view.project3d(ax.point + ax.t0 * ax.dir))
            p1 = np.array(view.project3d(ax.point + ax.t1 * ax.dir))
            d = p1 - p0
            L = float(np.hypot(*d))
            if L < 1e-9:
                continue
            u = d / L
            if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0):
                u, p0, p1 = -u, p1, p0
            off = float(p0[0] * -u[1] + p0[1] * u[0])         # signed distance of the line from origin
            key = (round(math.atan2(u[1], u[0]), 4), round(off, 2))
            t0, t1 = float(p0 @ u), float(p1 @ u)
            side.setdefault(key, (u, off, []))[2].append((t0 - CTR_OVER, t1 + CTR_OVER))
    for ball in spheres:
        X, Y = view.project3d(ball.center)
        if (round(X, 2), round(Y, 2)) not in cross_done:
            cross_done.add((round(X, 2), round(Y, 2)))
            arms(X, Y, ball.radius * s + CTR_OVER, ((1, 0), (-1, 0), (0, 1), (0, -1)))
    for u, off, spans in side.values():
        nrm = np.array([-u[1], u[0]])
        for a, b in _merge_intervals(spans, 0.0):
            out.append(_ctr_line(tuple(nrm * off + u * a), tuple(nrm * off + u * b)))
    return out


def _extreme(view: View, side: str, tol: float = 0.05):
    """Sheet point on the visible outline at the extreme `side` (left/right/top/bottom), the one
    nearest the dimension that will be drawn on the given secondary side."""
    r = view.rect()
    pts = np.vstack([view.pts_to_sheet(pl) for pl in view.vis]) if view.vis else np.zeros((0, 2))
    if side in ("left-low", "right-low"):
        x = r.x0 if side.startswith("left") else r.x1
        sel = pts[np.abs(pts[:, 0] - x) <= tol]
        return (x, float(sel[:, 1].max())) if len(sel) else (x, r.y1)
    if side in ("top-left", "bottom-left"):
        y = r.y0 if side.startswith("top") else r.y1
        sel = pts[np.abs(pts[:, 1] - y) <= tol]
        return (float(sel[:, 0].min()), y) if len(sel) else (r.x0, y)
    raise ValueError(side)


def _dim_horizontal(out: list, a, b, y_line: float, text: str):
    """Dimension measuring along x between feature points a, b; dimension line at y_line."""
    below = y_line > max(a[1], b[1])
    sgn = 1.0 if below else -1.0
    for x, y in (a, b):
        out.append(_line(x, y + sgn * EXT_GAP, x, y_line + sgn * EXT_OVER, "dim"))
    xl, xh = min(a[0], b[0]), max(a[0], b[0])
    L = xh - xl
    tw = _text_w(text, TEXT_H)
    inside = L >= 2 * ARROW_L + 2.0
    text_inside = inside and tw + 2.0 <= L
    if inside:
        out.append(_line(xl, y_line, xh, y_line, "dim"))
        out.append(_arrow((xl, y_line), (-1, 0)))
        out.append(_arrow((xh, y_line), (1, 0)))
    else:
        out.append(_line(xl - ARROW_L - 3.0, y_line, xh + ARROW_L + 3.0, y_line, "dim"))
        out.append(_arrow((xl, y_line), (1, 0)))
        out.append(_arrow((xh, y_line), (-1, 0)))
    if text_inside:
        out.append(_text(0.5 * (xl + xh), y_line - 1.0, text, anchor="middle", cls="dimtext"))
    else:
        tx = xh + ARROW_L + 1.5
        out.append(_line(xh, y_line, tx + tw + 0.5, y_line, "dim"))
        out.append(_text(tx, y_line - 1.0, text, cls="dimtext"))


def _dim_vertical(out: list, a, b, x_line: float, text: str):
    """Dimension measuring along y between feature points a, b; dimension line at x_line."""
    left = x_line < min(a[0], b[0])
    sgn = -1.0 if left else 1.0
    for x, y in (a, b):
        out.append(_line(x + sgn * EXT_GAP, y, x_line + sgn * EXT_OVER, y, "dim"))
    yl, yh = min(a[1], b[1]), max(a[1], b[1])
    L = yh - yl
    tw = _text_w(text, TEXT_H)
    inside = L >= 2 * ARROW_L + 2.0
    text_inside = inside and tw + 2.0 <= L
    if inside:
        out.append(_line(x_line, yl, x_line, yh, "dim"))
        out.append(_arrow((x_line, yl), (0, -1)))
        out.append(_arrow((x_line, yh), (0, 1)))
    else:
        out.append(_line(x_line, yl - ARROW_L - 3.0, x_line, yh + ARROW_L + 3.0, "dim"))
        out.append(_arrow((x_line, yl), (0, 1)))
        out.append(_arrow((x_line, yh), (0, -1)))
    # text reads from the right-hand side of the sheet (rotated 90 deg CCW), left of the line
    if text_inside:
        out.append(_text(x_line - 1.0, 0.5 * (yl + yh), text, anchor="middle", rotate=-90, cls="dimtext"))
    else:
        ty = yl - ARROW_L - 1.5
        out.append(_line(x_line, yl, x_line, ty - tw - 0.5, "dim"))
        out.append(_text(x_line - 1.0, ty, text, rotate=-90, cls="dimtext"))


def _plan_dims(bb: tuple, feats: Features) -> list:
    """[(view, model_axis, value, text)] for the overall dimensions."""
    dia = feats.dia_axis
    ext = [bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]]

    def txt(k):
        prefix = {"C": "Ø", "S": "SØ"}[dia[k][0]] if k in dia else ""
        return prefix + _fmt(ext[k])

    plan = [("front", 0, ext[0], txt(0))]
    if not (2 in dia and dia.get(0) == dia[2]):
        plan.append(("front", 2, ext[2], txt(2)))
    if not (1 in dia and (dia.get(0) == dia[1] or dia.get(2) == dia[1])):
        plan.append(("top", 1, ext[1], txt(1)))
    return [p for p in plan if p[2] > 1e-6]


def _render_dims(views: dict, plan: list) -> tuple:
    out = ['<g id="dims">']
    info = []
    for vname, k, value, text in plan:
        v = views[vname]
        r = v.rect()
        if VIEW_AXES[vname][0] == k:                       # along paper x: below the view
            a = _extreme(v, "left-low")
            b = _extreme(v, "right-low")
            _dim_horizontal(out, a, b, r.y1 + DIM_OFFSET, text)
        else:                                              # along paper y: left of the view
            a = _extreme(v, "top-left")
            b = _extreme(v, "bottom-left")
            _dim_vertical(out, a, b, r.x0 - DIM_OFFSET, text)
        info.append({"view": vname, "axis": AXIS_NAMES[k], "value": round(value, 3), "text": text})
    out.append("</g>")
    return out, info


def _table_size(holes: list):
    if not holes:
        return None
    w = max([_text_w(h["text"], 3.0) for h in holes] + [_text_w("구멍 HOLE", 3.0)]) + 6.0 + 12.0
    return (max(w, 80.0), 7.0 + 6.0 + 6.0 * len(holes))


def _render_table(rect: Rect, holes: list) -> list:
    out = ['<g id="hole-table">']
    x0, y0, x1 = rect.x0, rect.y0, rect.x1
    out.append(f'<rect class="tbo" x="{_n(x0)}" y="{_n(y0)}" width="{_n(rect.w)}" height="{_n(rect.h)}"/>')
    out.append(_text(0.5 * (x0 + x1), y0 + 5.0, "구멍표 HOLE TABLE", size=3.5, anchor="middle", weight="600"))
    y = y0 + 7.0
    out.append(_line(x0, y, x1, y, "tbl"))
    xc = x0 + 12.0
    out.append(_text(x0 + 6.0, y + 4.4, "No.", size=3.0, anchor="middle"))
    out.append(_text(xc + 3.0, y + 4.4, "구멍 HOLE", size=3.0))
    y += 6.0
    out.append(_line(x0, y, x1, y, "tbl"))
    for i, h in enumerate(holes):
        out.append(_text(x0 + 6.0, y + 4.4, str(i + 1), size=3.0, anchor="middle"))
        out.append(_text(xc + 3.0, y + 4.4, h["text"], size=3.0))
        y += 6.0
        if i < len(holes) - 1:
            out.append(_line(x0, y, x1, y, "tbl"))
    out.append(_line(xc, y0 + 7.0, xc, rect.y1, "tbl"))
    out.append("</g>")
    return out


def _notes_size(notes: list):
    if not notes:
        return None
    w = max([_text_w(f"{i + 1}. {t}", TEXT_H) for i, t in enumerate(notes)] + [_text_w("주기 NOTES", TEXT_H)])
    return (w + 2.0, 6.0 + 5.5 * len(notes))


def _render_notes(rect: Rect, notes: list) -> list:
    out = ['<g id="notes">', _text(rect.x0, rect.y0 + 3.8, "주기 NOTES", weight="600")]
    for i, t in enumerate(notes):
        out.append(_text(rect.x0, rect.y0 + 3.8 + 5.5 * (i + 1), f"{i + 1}. {t}"))
    out.append("</g>")
    return out


def _fit_size(text: str, width: float, size: float, min_size: float = 2.0) -> float:
    w = _text_w(text, size)
    return size if w <= width else max(min_size, size * width / w)


def _projection_symbol(x: float, y: float, h: float = 7.0) -> list:
    """Third-angle symbol (ISO 5456-2): truncated cone side view left, end view (circles) right.
    (x, y) = left end of the axis line; h = large diameter."""
    d = h / 2.0
    L = h
    gap = 0.6 * h
    out = [f'<path class="sym" d="M{_n(x)} {_n(y - h / 2)}L{_n(x + L)} {_n(y - d / 2)}'
           f'L{_n(x + L)} {_n(y + d / 2)}L{_n(x)} {_n(y + h / 2)}Z"/>']
    cx = x + L + gap + h / 2
    out.append(f'<circle class="sym" cx="{_n(cx)}" cy="{_n(y)}" r="{_n(h / 2)}"/>')
    out.append(f'<circle class="sym" cx="{_n(cx)}" cy="{_n(y)}" r="{_n(d / 2)}"/>')
    out.append(_line(x - 1.5, y, cx + h / 2 + 1.5, y, "symc"))
    out.append(_line(cx, y - h / 2 - 1.5, cx, y + h / 2 + 1.5, "symc"))
    return out


def _render_title_block(title: str, dwg_no: str, material: str, scale: str, date: str) -> list:
    x0, y0, x1, y1 = TB_RECT.x0, TB_RECT.y0, TB_RECT.x1, TB_RECT.y1
    r1, r2 = y0 + 15.0, y0 + 27.5
    out = ['<g id="title-block">',
           f'<rect class="tbo" x="{_n(x0)}" y="{_n(y0)}" width="{_n(TB_W)}" height="{_n(TB_H)}"/>',
           _line(x0, r1, x1, r1, "tbl"), _line(x0, r2, x1, r2, "tbl")]
    cells = [  # (x0, x1, y0, y1, label, value, size)
        (x0, x0 + 120, y0, r1, "품명 PART NAME", title, 5.0),
        (x0 + 120, x1, y0, r1, "도번 DWG NO.", dwg_no, 3.5),
        (x0, x0 + 60, r1, r2, "재질 MATERIAL", material, 3.5),
        (x0 + 60, x0 + 92, r1, r2, "척도 SCALE", scale, 3.5),
        (x0 + 92, x0 + 120, r1, r2, "단위 UNIT", "mm", 3.5),
        (x0 + 120, x1, r1, r2, "투상법 PROJECTION", "3각법", 3.5),
        (x0, x0 + 45, r2, y1, "일자 DATE", date, 3.5),
        (x0 + 45, x0 + 90, r2, y1, "작성 DRAWN", "—", 3.5),
    ]
    for cx0, cx1, cy0, cy1, label, value, size in cells:
        if cx0 > x0:
            out.append(_line(cx0, cy0, cx0, cy1, "tbl"))
        out.append(_text(cx0 + 1.5, cy0 + 3.0, label, size=2.2, cls="tblabel"))
        size = _fit_size(value, cx1 - cx0 - 5.0, size)
        weight = "600" if label.startswith("품명") else None
        out.append(_text(cx0 + 3.0, cy1 - 2.8, value, size=size, weight=weight, cls="tbvalue"))
    out.append(_line(x0 + 90, r2, x0 + 90, y1, "tbl"))
    note = "일반공차 GENERAL TOL.: KS B ISO 2768-m"
    size = _fit_size(note, x1 - (x0 + 90) - 5.0, 3.0)
    out.append(_text(x0 + 92.5, 0.5 * (r2 + y1) + 1.1, note, size=size, cls="tbvalue"))
    out.extend(_projection_symbol(x0 + 152.0, r1 + 7.3, 6.0))
    out.append("</g>")
    return out


def _render_border() -> list:
    fx0, fy0, fx1, fy1 = FRAME
    out = ['<g id="border">',
           f'<rect class="frame" x="{_n(fx0)}" y="{_n(fy0)}" width="{_n(fx1 - fx0)}" height="{_n(fy1 - fy0)}"/>']
    mx, my = SHEET_W / 2, SHEET_H / 2           # ISO 5457 centring marks
    out += [_line(mx, 0, mx, fy0 + 5, "frame"), _line(mx, SHEET_H, mx, fy1 - 5, "frame"),
            _line(0, my, fx0 + 5, my, "frame"), _line(SHEET_W, my, fx1 - 5, my, "frame")]
    out.append("</g>")
    return out


STYLE = f"""
.vis{{fill:none;stroke:#000;stroke-width:{LW_VIS};stroke-linecap:round;stroke-linejoin:round}}
.hid{{fill:none;stroke:#000;stroke-width:{LW_HID};stroke-dasharray:{HID_DASH[0]} {HID_DASH[1]};stroke-linecap:butt}}
.ctr{{fill:none;stroke:#000;stroke-width:{LW_THIN};stroke-dasharray:{' '.join(map(str, CTR_DASH))}}}
.thin{{fill:none;stroke:#000;stroke-width:{LW_THIN};stroke-linecap:round}}
.dim{{fill:none;stroke:#000;stroke-width:{LW_THIN}}}
.arr{{fill:#000;stroke:none}}
.frame{{fill:none;stroke:#000;stroke-width:{LW_FRAME}}}
.tbo{{fill:none;stroke:#000;stroke-width:0.5}}
.tbl{{fill:none;stroke:#000;stroke-width:0.25}}
.sym{{fill:none;stroke:#000;stroke-width:0.35}}
.symc{{fill:none;stroke:#000;stroke-width:0.18;stroke-dasharray:3 0.8 0.4 0.8}}
text{{fill:#000;stroke:none;font-family:{FONT}}}
.tblabel{{fill:#333}}
"""


# --------------------------------------------------------------------------------------
# public entry point
# --------------------------------------------------------------------------------------
def make_drawing(shape, out_svg, *, title: str, drawing_no: str = "", material: str = "",
                 notes=(), scale=None, date=None) -> dict:
    """Write an A3 third-angle drawing of `shape` to `out_svg` and describe what was drawn.

    Returns {"scale": "1:1", "iso_scale": "1:2", "views": {name: [x0, y0, x1, y1] sheet mm},
             "holes": [...], "dims": [...], "regions": {...}, "warnings": [...], "svg": path}.
    """
    topo = load_shape(shape)
    bb = _bbox3d(topo)
    ext = (bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
    size = max(ext)
    if size <= 0:
        raise ValueError("the shape has no extent")
    defl = max(size * 1e-4, 1e-4)

    views = {name: project(topo, name, defl, hidden=(name != "iso"), smooth=(name == "iso"))
             for name in ("front", "top", "right", "iso")}
    for name, (ku, kv) in VIEW_AXES.items():   # exact extents (the polylines are discretised)
        views[name].umin, views[name].umax = bb[ku], bb[ku + 3]
        views[name].vmin, views[name].vmax = bb[kv], bb[kv + 3]
    feats = _analyse(topo, bb, size)
    plan = _plan_dims(bb, feats)

    dimmed = {(v, k) for v, k, _, _ in plan}
    margins = {v: [4.0, 4.0, 4.0, 4.0] for v in ("front", "top", "right")}
    side_w = DIM_OFFSET + 1.0 + 0.8 * TEXT_H + 1.5
    if ("front", 2) in dimmed:
        margins["front"][0] = side_w
    if ("front", 0) in dimmed:
        margins["front"][3] = DIM_OFFSET + EXT_OVER + 1.0
    if ("top", 1) in dimmed:
        margins["top"][0] = side_w

    notes = [str(n) for n in (notes or ()) if str(n).strip()]
    table_wh = _table_size(feats.holes)
    notes_wh = _notes_size(notes)
    warnings: list = []

    forced = parse_scale(scale)
    iso_label_proto = "등각 투상도 ISOMETRIC (1:2.5)"
    label_wh = (_text_w(iso_label_proto, TEXT_H) + 2.0, 8.0)
    layout = None
    if forced is not None:
        layout = _try_layout(forced, views, margins, views["iso"], table_wh, notes_wh, label_wh)
        if layout is None:
            layout = _try_layout(forced, views, margins, views["iso"], table_wh, notes_wh, label_wh,
                                 force=True)
            warnings.append(f"scale {_scale_str(forced)} does not fit the A3 sheet cleanly")
    else:
        for sc in list(ORTHO_SCALES) + list(FALLBACK_SCALES):
            layout = _try_layout(sc, views, margins, views["iso"], table_wh, notes_wh, label_wh)
            if layout is not None:
                break
        if layout is None:
            sc = FALLBACK_SCALES[-1]
            layout = _try_layout(sc, views, margins, views["iso"], table_wh, notes_wh, label_wh, force=True)
            warnings.append("part too large for A3 at 1:100")
    s = _scale_val(layout.scale)
    for name in ("front", "top", "right"):
        views[name].scale = s
        views[name].ox, views[name].oy = layout.origin[name]

    body: list = []
    body += _render_border()
    for name in ("front", "top", "right"):
        body += _render_view(views[name], _centre_lines(views[name], feats.axes, feats.spheres))
    iso_box = None
    if layout.iso_scale is not None:
        iv = views["iso"]
        iv.scale = _scale_val(layout.iso_scale)
        r = layout.iso_rect
        iv.ox = 0.5 * (r.x0 + r.x1) - 0.5 * iv.du * iv.scale
        iv.oy = r.y0
        label = f"등각 투상도 ISOMETRIC ({_scale_str(layout.iso_scale)})"
        body += _render_view(iv, [], label=label, label_y=iv.rect().y1 + 6.5)
        iso_box = iv.rect()
    else:
        warnings.append("no room for the isometric view")
        body += ['<g id="view-iso"></g>']
    dims_svg, dims_info = _render_dims(views, plan)
    body += dims_svg
    if layout.table_rect is not None and feats.holes:
        body += _render_table(layout.table_rect, feats.holes)
    else:
        body += ['<g id="hole-table"></g>']
    if layout.notes_rect is not None and notes:
        body += _render_notes(layout.notes_rect, notes)

    if date is None:
        date = _dt.date.today().isoformat()
    elif isinstance(date, (_dt.date, _dt.datetime)):
        date = date.strftime("%Y-%m-%d")
    scale_txt = _scale_str(layout.scale)
    body += _render_title_block(title or "—", drawing_no or "—", material or "—", scale_txt, str(date))

    svg = "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297" '
        f'font-family="{FONT}">',
        f"<title>{_esc(title or 'drawing')}</title>",
        f"<style>{STYLE}</style>",
        f'<rect x="0" y="0" width="{_n(SHEET_W)}" height="{_n(SHEET_H)}" fill="#fff"/>',
        *body,
        "</svg>",
        "",
    ])
    out_svg = Path(out_svg)
    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text(svg, encoding="utf-8")

    view_boxes = {name: views[name].rect().as_list() for name in ("front", "top", "right")}
    if iso_box is not None:
        view_boxes["iso"] = iso_box.as_list()
    holes = [{k: v for k, v in h.items() if k != "text"} for h in feats.holes]
    return {
        "scale": scale_txt,
        "iso_scale": _scale_str(layout.iso_scale) if layout.iso_scale else None,
        "views": view_boxes,
        "holes": holes,
        "dims": dims_info,
        "regions": {
            "frame": list(FRAME),
            "title_block": TB_RECT.as_list(),
            "hole_table": layout.table_rect.as_list() if layout.table_rect and feats.holes else None,
            "notes": layout.notes_rect.as_list() if layout.notes_rect and notes else None,
        },
        "warnings": warnings,
        "svg": str(out_svg),
    }


# --------------------------------------------------------------------------------------
# PNG export (headless Chromium via Playwright) and CLI
# --------------------------------------------------------------------------------------
def svg_to_png(svg_path, png_path, width_px: int = 2480) -> str:
    """Render the SVG to PNG with tools/svg_to_png.js (Node + preinstalled Playwright)."""
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("node is not on PATH; cannot render PNG")
    js = Path(__file__).with_name("svg_to_png.js")
    proc = subprocess.run([node, str(js), str(svg_path), str(png_path), str(int(width_px))],
                          capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError(f"svg_to_png.js failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return str(png_path)


# General notes for the ten reference parts: what the views do not call out themselves
# (chamfers, fillets, keyways, fits), taken from the part descriptions in parts.py.
REFERENCE_NOTES = {
    "l_bracket": ["다리 윗면 네 모서리 C1"],
    "shaft_collar": ["모든 원형 모서리 C0.6 (단차 안쪽 포함)"],
    "flange": ["모든 원형 모서리 C0.8 (허브 뿌리, 구멍 양 끝 포함)"],
    "motor_mount": ["네 수직 모서리 R2", "NEMA 17: 파일럿 Ø22, M3 체결 피치 31 × 31"],
    "bearing_block": ["Ø22 × 7 시트: 608 베어링 (8 × 22 × 7)", "시트 입구 C1"],
    "vbelt_pulley": ["림 양쪽 모서리 C1", "키홈 폭 4 (KS B 1311), 바닥은 축에서 7.8"],
    "pipe_clamp": ["상대 클램프와 M6 볼트 2개로 체결"],
    "gear_blank": ["림 양쪽 모서리 C1, 허브 뿌리 R2", "키홈 폭 6 (KS B 1311), 바닥은 축에서 12.8"],
    "hinge_leaf": ["너클 Ø6 × 12 세 곳, 틈 구간은 축에서 R3.5까지 절삭"],
    "enclosure_lid": ["외곽 수직 모서리 R4, 포켓 모서리 R1", "가스켓 단: 포켓 윤곽 + 1.5, 깊이 2"],
}


def draw_all(out_dir: Path, png_width: int = 2480, date=None) -> int:
    """Drawings of the ten reference parts (examples/*.py) for the catalog."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from parts import PARTS

    out_dir.mkdir(parents=True, exist_ok=True)
    for n, part in enumerate(PARTS, 1):
        svg = out_dir / f"{part.key}.svg"
        res = make_drawing(part.script, svg, title=part.name_ko, drawing_no=f"CA-{n:02d}",
                           material=part.material.split(" (")[0],
                           notes=REFERENCE_NOTES.get(part.key, ()), date=date)
        svg_to_png(svg, out_dir / f"{part.key}.png", png_width)
        holes = ", ".join(h["label"] for h in res["holes"]) or "-"
        print(f"{part.key:14s} {res['scale']:>4s}  {holes}")
        for w in res["warnings"]:
            print(f"  warning: {w}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A3 third-angle engineering drawing (SVG/PNG) from a STEP "
                                             "file or a CadQuery script that defines `result`.")
    ap.add_argument("input", nargs="?",
                    help="part.step / part.stp / part.brep, or a CadQuery .py defining `result`")
    ap.add_argument("--all", metavar="DIR",
                    help="draw every reference part in parts.py into DIR as <key>.svg + <key>.png")
    ap.add_argument("-o", "--output", help="output SVG (default: <input stem>.svg)")
    ap.add_argument("--title", help="part name for the title block (default: input stem)")
    ap.add_argument("--dwg-no", default="", help="drawing number")
    ap.add_argument("--material", default="", help="material, e.g. 'AL6061-T6'")
    ap.add_argument("--scale", default=None, help="force the view scale, e.g. 1:2 or 2:1")
    ap.add_argument("--date", default=None, help="date for the title block (default: today)")
    ap.add_argument("--note", action="append", default=[], help="general note (repeatable)")
    ap.add_argument("--png", default=None, help="also render a PNG here")
    ap.add_argument("--png-width", type=int, default=2480, help="PNG width in px (2480 = A3 @ 150 dpi)")
    args = ap.parse_args(argv)
    if args.all:
        return draw_all(Path(args.all), png_width=args.png_width, date=args.date)
    if not args.input:
        ap.error("give a part file, or --all DIR")

    inp = Path(args.input)
    out = Path(args.output) if args.output else inp.with_suffix(".svg")
    res = make_drawing(inp, out, title=args.title or inp.stem, drawing_no=args.dwg_no,
                       material=args.material, notes=args.note, scale=args.scale, date=args.date)
    print(f"wrote {res['svg']}  scale {res['scale']}  iso {res['iso_scale']}")
    for h in res["holes"]:
        print(f"  hole: {h['label']} ({h['axis']})")
    for w in res["warnings"]:
        print(f"  warning: {w}")
    if args.png:
        print(f"wrote {svg_to_png(out, args.png, args.png_width)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
