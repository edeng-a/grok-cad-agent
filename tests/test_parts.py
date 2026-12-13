"""The ten reference parts: every script builds, agrees with its closed-form volume, and the
spec grader (verify.py) tells a correct part from the usual mistakes."""
import cadquery as cq
import pytest

import verify
from cad_exec import execute_cadquery_code
from parts import BY_KEY, PARTS


def build(key, **replace):
    """Run a reference script in-process, optionally with text replacements."""
    code = BY_KEY[key].script.read_text(encoding="utf-8")
    for old, new in replace.values():
        assert old in code, old
        code = code.replace(old, new)
    namespace = {}
    exec(compile(code, f"{key}.py", "exec"), namespace)  # trusted repo file
    return namespace["result"]


@pytest.fixture(scope="module")
def refs():
    return {key: verify.fingerprint(build(key)) for key in
            ("l_bracket", "flange", "motor_mount", "gear_blank")}


@pytest.mark.parametrize("part", PARTS, ids=lambda p: p.key)
def test_reference_builds_and_matches_hand_calculation(part, tmp_path):
    run = execute_cadquery_code(part.script.read_text(encoding="utf-8"), out_dir=tmp_path,
                                stem=part.key)
    assert run["ok"], run["error"]
    g = run["geometry"]
    assert g["volume_mm3"] == pytest.approx(part.volume, abs=0.02)   # BRep vs closed form
    assert g["solid_count"] == 1 and g["is_valid"] is True and g["mesh"]["watertight"] is True
    fp = verify.fingerprint(run["files"]["step"])
    assert fp["extents_mm"] == pytest.approx(sorted(part.bbox, reverse=True), abs=0.01)
    assert verify.compare(fp, fp)["verdict"] == "match"


def test_moved_and_turned_copy_matches(refs):
    moved = (build("l_bracket").rotate((0, 0, 0), (1, 0, 0), 90)
             .rotate((0, 0, 0), (0, 0, 1), 180).translate((5, -7, 3)))
    report = verify.compare(verify.fingerprint(moved), refs["l_bracket"])
    assert report["verdict"] == "match", report["reasons"]


def test_bolt_circle_clocked_differently_is_the_same_flange(refs):
    alt = build("flange", angles=("bolt_angles = (45.0, 135.0, 225.0, 315.0)",
                                  "bolt_angles = (0.0, 90.0, 180.0, 270.0)"))
    assert verify.compare(verify.fingerprint(alt), refs["flange"])["verdict"] == "match"


def test_missing_chamfer_is_near(refs):
    alt = build("l_bracket", chamfer=('result = result.edges(">Z").chamfer(chamfer)', ""))
    report = verify.compare(verify.fingerprint(alt), refs["l_bracket"])
    assert report["verdict"] == "near"
    assert report["layout_match"] and not report["faces_match"]


def test_wrong_corner_radius_is_near_and_named(refs):
    alt = build("motor_mount", r=("corner_r = 2.0", "corner_r = 3.0"))
    report = verify.compare(verify.fingerprint(alt), refs["motor_mount"])
    assert report["verdict"] == "near"
    assert any("feature sizes" in r and "3.0" in r for r in report["reasons"])


def test_wrong_fillet_radius_is_not_a_match(refs):
    alt = build("gear_blank", f=("hub_fillet = 2.0", "hub_fillet = 3.0"))
    report = verify.compare(verify.fingerprint(alt), refs["gear_blank"])
    assert report["verdict"] == "near" and not report["features_match"]


def test_moved_hole_differs(refs):
    alt = build("l_bracket", inset=("hole_inset = 12.0", "hole_inset = 14.0"))
    report = verify.compare(verify.fingerprint(alt), refs["l_bracket"])
    assert report["verdict"] == "differs"
    assert report["holes_match"] and not report["layout_match"]


def test_wrong_hole_size_differs(refs):
    alt = build("motor_mount", d=(".hole(mount_hole_d)", ".hole(3.4)"))
    report = verify.compare(verify.fingerprint(alt), refs["motor_mount"])
    assert report["verdict"] == "differs" and not report["holes_match"]


def test_two_solids_differ(refs):
    alt = build("l_bracket").union(cq.Workplane("XY").box(5, 5, 5).translate((200, 0, 0)))
    report = verify.compare(verify.fingerprint(alt), refs["l_bracket"])
    assert report["verdict"] == "differs" and "2 solids" in report["reasons"][0]
