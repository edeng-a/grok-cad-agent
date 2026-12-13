"""Executor tests: reference parts, guard bypasses, geometry checks, failure reporting."""
from pathlib import Path

import os
import pytest

import cad_exec
from cad_exec import (_child_env, _death_reason, check_geometry, execute_cadquery_code,
                      repair_hint, static_guard)

ROOT = Path(__file__).resolve().parents[1]
H = "import cadquery as cq\n"
BOX = H + "result = cq.Workplane('XY').box(10, 10, 10)\n"

# name -> (volume mm^3, bbox x, y, z) measured from examples/out and checked by hand in README
REFERENCE = {
    "l_bracket": (37772.78, 80.0, 50.0, 54.0),
    "shaft_collar": (9214.37, 30.0, 30.0, 20.0),
    "flange": (133545.13, 120.1, 120.1, 20.1),
}


@pytest.mark.parametrize("name", sorted(REFERENCE))
def test_reference_parts_build_and_match(name, tmp_path):
    code = (ROOT / "examples" / f"{name}.py").read_text(encoding="utf-8")
    r = execute_cadquery_code(code, out_dir=tmp_path, stem=name)
    assert r["ok"], r["error"]
    g = r["geometry"]
    volume, *bbox = REFERENCE[name]
    assert g["volume_mm3"] == pytest.approx(volume, abs=0.05)
    for axis, nominal in zip("xyz", bbox):
        assert g["bounding_box_mm"][axis] == pytest.approx(nominal, abs=0.2)
    assert g["solid_count"] == 1 and g["is_valid"] is True
    assert g["mesh"]["watertight"] is True
    assert Path(r["files"]["stl"]).stat().st_size > 0
    assert Path(r["files"]["step"]).read_text(errors="ignore").startswith("ISO-10303-21")


BYPASSES = {
    "comma import": "import math, os\n" + BOX,
    "semicolon import": "import cadquery as cq; import os\n" + BOX,
    "inline import": "x = 1; import subprocess\n" + BOX,
    "backslash continuation": "import \\\n  os\n" + BOX,
    "hash inside string": "x = '#'; import os\n" + BOX,
    "open alias": BOX + "o = open\n",
    "getattr on builtins": BOX + "imp = getattr(__builtins__, '__imp' + 'ort__')\n",
    "cadquery internals": BOX + "import cadquery.occ_impl.exporters as ex\n",
    "numpy file io": "import numpy as np\n" + BOX + "np.savetxt('x.txt', [1])\n",
    "exporter outside out_dir": BOX + "cq.exporters.export(result, '/tmp/x.step')\n",
    "dunder walk": BOX + "subs = ().__class__.__base__.__subclasses__()\n",
    "module attribute": BOX + "cq.occ_impl.exporters.os.system('id')\n",
    "relative import": "from . import x\n" + BOX,
    "eval": BOX + "eval('1')\n",
    # found in a security review: each of these ran arbitrary code before the fix
    "cqgi submodule": "import cadquery.cqgi\n" + BOX,
    "cqgi from-import": "from cadquery import cqgi as Q\n" + BOX,
    "cqgi attribute": BOX + "cq.cqgi.parse('x = 1')\n",
    "match class pattern": BOX + "match show_object:\n    case object(x=g): pass\n",
    "format string walk": BOX + "s = '{0.__globals__}'.format(show_object)\n",
    "dunder subscript": BOX + "b = {}['__builtins__']\n",
}


@pytest.mark.parametrize("code", BYPASSES.values(), ids=list(BYPASSES))
def test_guard_blocks_bypasses(code, tmp_path):
    assert static_guard(code)["error_type"] == "BlockedScript"
    r = execute_cadquery_code(code, out_dir=tmp_path)  # rejected before a process starts
    assert not r["ok"] and r["error_type"] == "BlockedScript"
    assert r["failing_line"]["line"] >= 1 and "import" in r["hint"]
    assert not (tmp_path / "model.stl").exists()


@pytest.mark.parametrize("code", [
    BOX,
    "import math\nimport numpy as np\n" + H + "r = math.sqrt(2) * np.pi\n"
    "result = cq.Workplane('XY').cylinder(10, r)\n",
    "from math import *\n" + H + "result = cq.Workplane('XY').box(pi, 2, 2)\n",
    H + "pts = [(x, 0) for x in range(3)]\n"
    "result = cq.Workplane('XY').box(30, 10, 5).faces('>Z').workplane().pushPoints(pts).hole(1)\n",
])
def test_guard_allows_normal_scripts(code):
    assert static_guard(code) is None


def test_runtime_layer_blocks_import_if_ast_guard_is_bypassed(tmp_path, monkeypatch):
    monkeypatch.setattr(cad_exec, "static_guard", lambda code: None)
    r = execute_cadquery_code("import os\n" + BOX, out_dir=tmp_path)
    assert not r["ok"] and r["error_type"] == "ImportError"
    assert "blocked" in r["error"] and r["failing_line"]["line"] == 1
    r = execute_cadquery_code(BOX + "open('x.txt', 'w')\n", out_dir=tmp_path)
    assert r["error_type"] == "NameError"
    for code in ("import cadquery.cqgi\n", "from cadquery import cqgi\n", "from numpy import testing\n"):
        r = execute_cadquery_code(code + BOX, out_dir=tmp_path)
        assert r["error_type"] == "ImportError" and "blocked" in r["error"], code
    # the helpers handed to the script must not lead back to real builtins or sys
    r = execute_cadquery_code(BOX + "g = show_object.__globals__\nx = g['sys']\n", out_dir=tmp_path)
    assert r["error_type"] == "KeyError"


def test_child_environment_has_no_secrets(monkeypatch):
    for name in ("XAI_API_KEY", "OPENAI_API_KEY", "GITHUB_TOKEN", "MY_SECRET", "DB_PASSWORD",
                 "STREAMLIT_SERVER_COOKIE_SECRET"):
        monkeypatch.setenv(name, "s3cret")
    env = _child_env()
    assert "s3cret" not in env.values()
    assert env["PYTHONIOENCODING"] == "utf-8" and "PATH" in env


def test_syntax_error_is_reported_without_starting_a_process(tmp_path):
    r = execute_cadquery_code(H + "result = (cq.Workplane('XY')\n  .box(1, 1, 1\n", out_dir=tmp_path)
    assert r["error_type"] == "SyntaxError" and r["failing_line"]["line"] >= 2
    assert r["duration_s"] < 1.0 and "syntax" in r["hint"].lower()


def test_kernel_error_carries_failing_line_and_hint(tmp_path):
    code = H + "plate = cq.Workplane('XY').box(40, 30, 6)\nresult = plate.edges('|Z').fillet(20)\n"
    r = execute_cadquery_code(code, out_dir=tmp_path)
    assert not r["ok"] and not r["built"]
    assert r["failing_line"] == {"line": 3, "code": "result = plate.edges('|Z').fillet(20)"}
    assert "halve" in r["hint"]
    assert "site-packages" not in (r["traceback"] or "")


@pytest.mark.parametrize("code, error_type, needle", [
    (H + "x = cq.Workplane('XY').box(5, 5, 5)\n", "RuntimeError", "defined no `result`"),
    (H + "result = cq.Workplane('XY').box(5, 5, 5).faces('>Z')\n", "RuntimeError", "not a solid"),
    (H + "result = cq.Workplane('XY').box(5, 5, 5).rounded(1)\n", "AttributeError", "has no attribute"),
])
def test_common_mistakes_get_specific_errors(code, error_type, needle, tmp_path):
    r = execute_cadquery_code(code, out_dir=tmp_path)
    assert r["error_type"] == error_type and needle in r["error"]
    assert r["hint"]


@pytest.mark.parametrize("code, problem", [
    (H + "a = cq.Workplane('XY').box(10, 10, 10)\n"
         "b = cq.Workplane('XY').box(10, 10, 10).translate((30, 0, 0))\nresult = a.union(b)\n",
     "2 separate solids"),
    (H + "result = cq.Workplane('XY').box(20, 20, 3).edges().fillet(2)\n", "invalid BRep"),
])
def test_built_but_wrong_geometry_is_not_ok(code, problem, tmp_path):
    r = execute_cadquery_code(code, out_dir=tmp_path)
    assert r["built"] and not r["ok"] and r["error_type"] == "GeometryCheck"
    assert problem in r["error"] and r["hint"]
    assert Path(r["files"]["stl"]).exists()  # kept for inspection


def test_sphere_is_ok_with_a_watertight_note_only():
    problems, notes = check_geometry({"solid_count": 1, "volume_mm3": 523.6, "is_valid": True,
                                      "mesh": {"watertight": False}})
    assert problems == [] and "watertight" in notes[0]


def test_timeout_kills_the_child(tmp_path):
    r = execute_cadquery_code(H + "while True:\n    pass\n", out_dir=tmp_path, timeout_s=3)
    assert r["error_type"] == "Timeout" and r["hint"]


def test_cad_timeout_env_is_used(monkeypatch):
    monkeypatch.setenv("CAD_TIMEOUT_S", "12")
    assert cad_exec.default_timeout_s() == 12.0


def test_stale_files_are_not_reported_as_new(tmp_path):
    assert execute_cadquery_code(BOX, out_dir=tmp_path, stem="p")["ok"]
    r = execute_cadquery_code(H + "result = cq.Workplane('XY').box(1, 1, 1).fillet(5)\n",
                              out_dir=tmp_path, stem="p")
    assert not r["ok"] and r["files"]["stl"] is None
    assert not (tmp_path / "p.stl").exists()


def test_death_reasons():
    assert _death_reason(0) == ""
    assert _death_reason(-11).startswith("SIGSEGV")
    assert _death_reason(3221225477).startswith("ACCESS_VIOLATION")
    assert _death_reason(2) == "exit code 2"


def test_repair_hints_are_specific():
    assert "selector" in repair_hint({"error_type": "ValueError",
                                      "error": "Fillets requires that edges be selected"}).lower()
    # seen in a live run: a NearestToPointSelector picked a cylinder's seam line
    hint = repair_hint({"error_type": "Standard_Failure",
                        "error": "There are no suitable edges for chamfer or fillet"})
    assert hint.startswith("The selector matched nothing")
    assert repair_hint({"error_type": "ValueError", "error": "something new"}) is None


@pytest.mark.skipif(os.name != "nt", reason="Job Object limits are Windows-only")
def test_windows_job_object_caps_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_MEMORY_MB", "1024")
    r = execute_cadquery_code(BOX + "big = bytearray(3 << 30)\n", out_dir=tmp_path)
    assert not r["ok"] and r["error_type"] != "Timeout"
