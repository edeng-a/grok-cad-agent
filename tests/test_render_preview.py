import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import render_preview  # noqa: E402

FLANGE = str(ROOT / "examples" / "out" / "flange.stl")


def test_png_render(tmp_path):
    out = render_preview.render_png(FLANGE, str(tmp_path / "f.png"), size=(160, 120))
    assert Path(out).stat().st_size > 0


def test_mesh_above_the_face_budget_does_not_crash(tmp_path):
    # with fast_simplification installed it decimates, without it it renders every face
    v, f = render_preview.load_mesh(FLANGE, max_faces=1000)
    assert 0 < len(f) <= 3544 and len(v) > 0
