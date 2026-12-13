"""tools/drawing.py: A3 third-angle engineering drawings from solids.

Builds the example parts (examples/*.py), draws them once per module and checks the SVG:
sheet size, view groups, projection orientation, hidden lines, dimensions, hole table,
layout (no overlaps, views aligned), title block. No network, no API key.
"""

import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from itertools import combinations
from pathlib import Path

import pytest

cq = pytest.importorskip("cadquery")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import drawing  # noqa: E402

SVG = "{http://www.w3.org/2000/svg}"
STANDARD_SCALES = {"5:1", "2:1", "1:1", "1:2", "1:2.5", "1:5", "1:10"}
VIEW_IDS = ("view-front", "view-top", "view-right", "view-iso")


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------
def _draw(tmp_path_factory, name, **kw):
    out = tmp_path_factory.mktemp(name) / f"{name}.svg"
    kw.setdefault("title", name)
    res = drawing.make_drawing(ROOT / "examples" / f"{name}.py", out, **kw)
    return res, ET.parse(out).getroot()


def group(root, gid):
    for g in root.iter(SVG + "g"):
        if g.get("id") == gid:
            return g
    raise AssertionError(f"no <g id='{gid}'> in the SVG")


def texts(elem):
    return ["".join(t.itertext()).strip() for t in elem.iter(SVG + "text")]


def polylines(elem, cls):
    """Point lists of every <path>/<line> of class `cls` under `elem` (sheet mm)."""
    out = []
    for p in elem.iter(SVG + "path"):
        if p.get("class") == cls:
            nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", p.get("d"))]
            out.append(list(zip(nums[0::2], nums[1::2])))
    for ln in elem.iter(SVG + "line"):
        if ln.get("class") == cls:
            out.append([(float(ln.get("x1")), float(ln.get("y1"))),
                        (float(ln.get("x2")), float(ln.get("y2")))])
    return out


def segments(polys):
    for pl in polys:
        yield from zip(pl, pl[1:])


def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def has_point(polys, x, y, tol=0.01):
    return any(abs(px - x) <= tol and abs(py - y) <= tol for pl in polys for px, py in pl)


# --------------------------------------------------------------------------------------
# fixtures: the three example parts, drawn once
# --------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def l_bracket(tmp_path_factory):
    return _draw(tmp_path_factory, "l_bracket", title="L-bracket", drawing_no="GCA-001",
                 material="AL6061-T6", date="2026-01-02", notes=["모서리 C1"])


@pytest.fixture(scope="module")
def flange(tmp_path_factory):
    return _draw(tmp_path_factory, "flange")


@pytest.fixture(scope="module")
def collar(tmp_path_factory):
    return _draw(tmp_path_factory, "shaft_collar")


@pytest.fixture(scope="module")
def all_parts(l_bracket, flange, collar):
    return {"l_bracket": l_bracket, "flange": flange, "shaft_collar": collar}


# --------------------------------------------------------------------------------------
# L-bracket
# --------------------------------------------------------------------------------------
def test_sheet_units_and_groups(l_bracket):
    res, root = l_bracket
    assert root.tag == SVG + "svg"
    assert (root.get("width"), root.get("height"), root.get("viewBox")) == ("420mm", "297mm", "0 0 420 297")
    assert "Pretendard" in root.get("font-family")
    for gid in VIEW_IDS + ("dims", "hole-table", "title-block"):
        assert len(group(root, gid)) > 0, gid
    for gid in VIEW_IDS:
        assert polylines(group(root, gid), "vis"), f"{gid} has no visible lines"
    assert Path(res["svg"]).exists()


def test_front_view_shows_base_holes_hidden(l_bracket):
    res, root = l_bracket
    front = group(root, "view-front")
    hidden = polylines(front, "hid")
    assert hidden
    x0, _, _, y1 = res["views"]["front"]            # scale 1:1: sheet x = x0 + X, sheet y = y1 - Z
    vertical = [(a, b) for a, b in segments(hidden) if abs(a[0] - b[0]) < 1e-3]
    for X in (12 - 2.25, 12 + 2.25, 68 - 2.25, 68 + 2.25):  # bore walls, Z 0..6 (base thickness)
        assert any(abs(a[0] - (x0 + X)) < 0.02 and abs(abs(a[1] - b[1]) - 6.0) < 0.05
                   for a, b in vertical), X
    # no hidden line is drawn on top of a visible one (ISO 128 priority)
    vis_vert = [a[0] for a, b in segments(polylines(front, "vis")) if abs(a[0] - b[0]) < 1e-3]
    assert any(abs(x - x0) < 0.005 for x in vis_vert)
    assert not any(abs(a[0] - x0) < 0.005 for a, b in vertical)


def test_front_view_leg_on_the_left(l_bracket):
    res, root = l_bracket
    x0, y0, x1, y1 = res["views"]["front"]
    vert = [(abs(b[1] - a[1]), a[0]) for a, b in segments(polylines(group(root, "view-front"), "vis"))
            if abs(a[0] - b[0]) < 1e-3]
    length, x = max(vert)
    assert x <= x0 + 0.15 * (x1 - x0), "tallest vertical edge (the leg) must be on the left"
    assert length >= 0.9 * (y1 - y0)


def test_views_in_third_angle_positions(all_parts):
    for name, (res, _) in all_parts.items():
        f, t, r = res["views"]["front"], res["views"]["top"], res["views"]["right"]
        assert t[3] < f[1], f"{name}: top view must sit above the front view"
        assert abs(t[0] - f[0]) < 1e-3 and abs(t[2] - f[2]) < 1e-3, f"{name}: top/front not aligned in X"
        assert r[0] > f[2], f"{name}: right view must sit right of the front view"
        assert abs(r[1] - f[1]) < 1e-3 and abs(r[3] - f[3]) < 1e-3, f"{name}: right/front not aligned in Z"


def test_overall_dimensions(l_bracket):
    res, root = l_bracket
    dims = texts(group(root, "dims"))
    for v in ("80", "50", "54"):
        assert v in dims
    assert {(d["view"], d["axis"], d["text"]) for d in res["dims"]} == {
        ("front", "X", "80"), ("front", "Z", "54"), ("top", "Y", "50")}
    assert group(root, "dims").findall(f".//{SVG}path[@class='arr']"), "filled arrowheads"


def test_arrowheads_point_at_the_extension_lines(l_bracket):
    res, root = l_bracket
    x0, _, x1, _ = res["views"]["front"]
    tips = []
    for p in group(root, "dims").iter(SVG + "path"):
        if p.get("class") == "arr":
            nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", p.get("d"))]
            tip, b1, b2 = (nums[0], nums[1]), (nums[2], nums[3]), (nums[4], nums[5])
            tips.append((tip, ((b1[0] + b2[0]) / 2, (b1[1] + b2[1]) / 2)))
    # the 80 mm dimension: arrows inside, tips on x0 / x1, each pointing outward
    left = [base for tip, base in tips if abs(tip[0] - x0) < 0.005 and abs(tip[1] - base[1]) < 1e-3]
    right = [base for tip, base in tips if abs(tip[0] - x1) < 0.005 and abs(tip[1] - base[1]) < 1e-3]
    assert left and right
    assert all(base[0] > x0 for base in left) and all(base[0] < x1 for base in right)


def test_hole_table_l_bracket(l_bracket):
    res, root = l_bracket
    found = {(h["count"], h["diameter"], h["axis"], h["through"]) for h in res["holes"]}
    assert (4, 4.5, "Z", True) in found
    assert (2, 4.5, "X", True) in found
    assert {h["label"] for h in res["holes"]} == {"4×Ø4.5 THRU", "2×Ø4.5 THRU"}
    table = " | ".join(texts(group(root, "hole-table")))
    assert "4×Ø4.5 THRU (Z)" in table and "2×Ø4.5 THRU (X)" in table


def test_title_block(l_bracket):
    res, root = l_bracket
    tb = " | ".join(texts(group(root, "title-block")))
    for s in ("품명 PART NAME", "L-bracket", "도번 DWG NO.", "GCA-001", "재질 MATERIAL", "AL6061-T6",
              "척도 SCALE", res["scale"], "단위 UNIT", "mm", "투상법 PROJECTION", "3각법",
              "일자 DATE", "2026-01-02", "작성 DRAWN", "—",
              "일반공차 GENERAL TOL.: KS B ISO 2768-m"):
        assert s in tb, s
    g = group(root, "title-block")
    assert len(g.findall(f".//{SVG}circle")) == 2, "third-angle symbol: two circles"
    assert "모서리 C1" in " ".join(texts(group(root, "notes")))


def test_layout_no_overlaps_and_standard_scale(all_parts):
    for name, (res, root) in all_parts.items():
        assert res["scale"] in STANDARD_SCALES, name
        boxes = dict(res["views"])
        assert set(boxes) == {"front", "top", "right", "iso"}, name
        boxes["title_block"] = res["regions"]["title_block"]
        if res["regions"]["hole_table"]:
            boxes["hole_table"] = res["regions"]["hole_table"]
        fx0, fy0, fx1, fy1 = res["regions"]["frame"]
        for k, b in boxes.items():
            assert fx0 <= b[0] and fy0 <= b[1] and b[2] <= fx1 and b[3] <= fy1, f"{name}: {k} off the frame"
        for (ka, a), (kb, b) in combinations(boxes.items(), 2):
            assert not overlaps(a, b), f"{name}: {ka} overlaps {kb}"
        # dimension text stays clear of every view
        for t in group(root, "dims").iter(SVG + "text"):
            x, y = float(t.get("x")), float(t.get("y"))
            for k in ("front", "top", "right", "iso"):
                v = boxes[k]
                assert not (v[0] - 0.5 < x < v[2] + 0.5 and v[1] - 0.5 < y < v[3] + 0.5), (name, k, t.text)


# --------------------------------------------------------------------------------------
# flange and shaft collar
# --------------------------------------------------------------------------------------
def test_flange_holes_and_centre_lines(flange):
    res, root = flange
    found = {(h["count"], h["diameter"], h["axis"], h["through"]) for h in res["holes"]}
    assert (4, 14.0, "Z", True) in found
    assert (1, 40.0, "Z", True) in found
    assert next(h for h in res["holes"] if h["diameter"] == 14.0).get("pcd") == 90.0
    table = " | ".join(texts(group(root, "hole-table")))
    assert "4×Ø14" in table and "1×Ø40" in table

    top = group(root, "view-top")
    ctr = polylines(top, "ctr")
    assert len(ctr) >= 4
    s = 1.0 if res["scale"] == "1:1" else eval(res["scale"].replace(":", "/"))  # noqa: S307
    x0, y0, x1, y1 = res["views"]["top"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    starts = [pl[0] for pl in ctr if abs(pl[0][0] - cx) < 0.01 and abs(pl[0][1] - cy) < 0.01]
    assert len(starts) == 4, "centre cross through the bore"
    pcd = [c for c in top.iter(SVG + "circle") if c.get("class") == "ctr"]
    assert len(pcd) == 1 and abs(float(pcd[0].get("r")) - 45.0 * s) < 0.01, "bolt circle"
    # circles really are drawn in the top view: a closed visible polyline of the bore
    assert any(len(pl) > 20 and abs(pl[0][0] - pl[-1][0]) < 1e-3 and abs(pl[0][1] - pl[-1][1]) < 1e-3
               for pl in polylines(top, "vis"))
    # round part: diameter symbol, no duplicate depth dimension
    assert {d["text"] for d in res["dims"]} == {"Ø120", "20"}


def test_flange_cylinders_have_silhouettes(flange):
    res, root = flange
    x0, y0, x1, y1 = res["views"]["front"]
    vert = [a[0] for a, b in segments(polylines(group(root, "view-front"), "vis")) if abs(a[0] - b[0]) < 1e-3]
    assert any(abs(x - x0) < 0.01 for x in vert) and any(abs(x - x1) < 0.01 for x in vert)


def test_shaft_collar(collar):
    res, root = collar
    assert any(h["diameter"] == 12.0 and h["through"] and h["count"] == 1 for h in res["holes"])
    numbers = {re.sub(r"[^0-9.]", "", t) for t in texts(group(root, "dims"))}
    assert {"30", "20"} <= numbers
    assert "Ø30" in texts(group(root, "dims"))
    assert res["scale"] == "2:1"


# --------------------------------------------------------------------------------------
# orientation, classification, inputs, CLI, PNG
# --------------------------------------------------------------------------------------
def test_view_orientation_signs(tmp_path):
    """One hole per axis at an asymmetric spot; each must show up as a cross at the right place."""
    blk = cq.Workplane("XY").box(40, 30, 20, centered=False)
    blk = blk.cut(cq.Workplane("XY").center(30, 22).circle(2).extrude(50, both=True))   # Z hole
    blk = blk.cut(cq.Workplane("XZ").center(10, 5).circle(1.5).extrude(50, both=True))  # Y hole
    blk = blk.cut(cq.Workplane("YZ").center(8, 15).circle(1).extrude(50, both=True))    # X hole
    out = tmp_path / "orient.svg"
    res = drawing.make_drawing(blk, out, title="orientation", scale="1:1")
    root = ET.parse(out).getroot()
    f, t, r = res["views"]["front"], res["views"]["top"], res["views"]["right"]
    # FRONT: paper right = +X, up = +Z
    assert has_point(polylines(group(root, "view-front"), "ctr"), f[0] + 10, f[3] - 5)
    # TOP: paper right = +X, up = +Y
    assert has_point(polylines(group(root, "view-top"), "ctr"), t[0] + 30, t[3] - 22)
    # RIGHT: paper right = +Y, up = +Z
    assert has_point(polylines(group(root, "view-right"), "ctr"), r[0] + 8, r[3] - 15)
    assert {h["axis"] for h in res["holes"]} == {"X", "Y", "Z"}


def test_blind_counterbore_countersink_classification():
    blk = cq.Workplane("XY").box(60, 40, 20, centered=(True, True, False))
    blk = blk.faces(">Z").workplane().pushPoints([(-20, -10), (-20, 10)]).hole(5, 8)
    blk = blk.faces(">Z").workplane().pushPoints([(20, -10), (20, 10)]).cboreHole(6.6, 11, 6.5)
    blk = blk.faces(">Z").workplane().cskHole(5.5, 10, 90)
    holes = {h["label"]: h for h in drawing.find_holes(blk)}
    assert holes["2×Ø5 ↧8"]["through"] is False and holes["2×Ø5 ↧8"]["depth"] == 8.0
    cb = holes["2×Ø6.6 THRU ⌴Ø11 ↧6.5"]
    assert cb["through"] is True and cb["cbore_diameter"] == 11.0
    assert holes["1×Ø5.5 THRU ⌵Ø10×90°"]["csk_angle"] == 90.0
    assert all(h["axis"] == "Z" for h in holes.values())


def test_keyed_bore_chamfered_seat_and_rectangular_pattern():
    # a keyway interrupts the bore, but it is still a Ø12 hole
    disc = (cq.Workplane("XY").circle(20).circle(6).extrude(10)
            .cut(cq.Workplane("XY").box(4, 7.8, 10, centered=(True, False, False))))
    assert [h["label"] for h in drawing.find_holes(disc)] == ["1×Ø12 THRU"]

    # a counterbore depth is measured from the surface, through its lead-in chamfer
    blk = cq.Workplane("XY").box(60, 30, 20, centered=(True, True, False))
    blk = blk.faces(">Z").workplane().cboreHole(16, 22, 7)
    blk = blk.faces(">Z").edges("%CIRCLE").chamfer(1.0)
    seat = drawing.find_holes(blk)[0]
    assert seat["label"] == "1×Ø16 THRU ⌴Ø22 ↧7" and seat["cbore_depth"] == 7.0

    # four holes on a rectangle are equidistant from the pilot hole's axis but are not a bolt
    # circle; four on a square around it are (the NEMA 17 mount)
    plate = cq.Workplane("XY").box(100, 70, 8).faces(">Z").workplane().hole(22)
    plate = plate.faces(">Z").workplane().rect(84, 54, forConstruction=True).vertices().hole(4.5)
    plate = plate.faces(">Z").workplane().rect(31, 31, forConstruction=True).vertices().hole(3.4)
    holes = {h["diameter"]: h for h in drawing.find_holes(plate)}
    assert "pcd" not in holes[4.5]
    assert holes[3.4]["pcd"] == pytest.approx(43.84, abs=0.01)   # 31 x 31 square: equal pitch


def test_step_input_and_scale_override(tmp_path):
    step = tmp_path / "bracket.step"
    cq.exporters.export(drawing.run_cadquery_script(ROOT / "examples" / "l_bracket.py"), str(step))
    res = drawing.make_drawing(step, tmp_path / "b.svg", title="from STEP", scale="1:2")
    assert res["scale"] == "1:2"
    assert {(h["count"], h["axis"]) for h in res["holes"]} == {(4, "Z"), (2, "X")}
    f = res["views"]["front"]
    assert abs((f[2] - f[0]) - 40.0) < 0.005 and abs((f[3] - f[1]) - 27.0) < 0.005   # 80 x 54 at 1:2


def test_number_and_scale_formatting():
    assert [drawing._fmt(v) for v in (80.0, 54, 120.1, 4.50, 0.6, 1e-9)] == ["80", "54", "120.1", "4.5", "0.6", "0"]
    assert drawing.parse_scale("1:2.5") == (1.0, 2.5)
    assert drawing.parse_scale("2:1") == (2.0, 1.0)
    assert drawing.parse_scale(0.5) == (1.0, 2.0)
    assert drawing.parse_scale(None) is None


def test_cli_runs_a_cadquery_script(tmp_path):
    out = tmp_path / "collar.svg"
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "drawing.py"), str(ROOT / "examples" / "shaft_collar.py"),
                           "-o", str(out), "--title", "Shaft collar", "--material", "S45C", "--dwg-no", "SC-01"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    tb = " ".join(texts(group(ET.parse(out).getroot(), "title-block")))
    assert "Shaft collar" in tb and "S45C" in tb and "SC-01" in tb


def _chromium_ok() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    probe = "require('playwright').chromium.launch().then(b => b.close()).catch(() => process.exit(1))"
    try:
        return subprocess.run([node, "-e", probe], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def test_png_export(l_bracket, tmp_path):
    if not _chromium_ok():
        pytest.skip("node + Playwright Chromium not available")
    from PIL import Image

    png = drawing.svg_to_png(l_bracket[0]["svg"], tmp_path / "lb.png", width_px=840)
    with Image.open(png) as im:
        assert im.size == (840, 594)
        assert im.convert("L").getpixel((2, 2)) == 255          # white background
