"""cad_exec.py — execute a CadQuery script out-of-process and collect geometry metadata.

The agent never runs model-written code inside its own interpreter. Each script goes to a
fresh Python subprocess with a timeout, so a syntax error, an OCP/BRep kernel exception, or
even a hard crash (segfault inside OpenCASCADE) comes back as data the model can repair,
not as a dead Streamlit session.

Contract for a model script
---------------------------
* imports limited to ``cadquery as cq``, ``math``, ``numpy as np``
* the finished solid is assigned to a variable named ``result`` (Workplane or Shape)
* no file I/O, no display/serve calls — exporting is done by this module

Returns a plain dict (JSON-serialisable) with:
    ok, error_type, error, traceback, stdout, stderr, code, files, geometry, duration_s
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

MAX_TRACEBACK_CHARS = 3500
DEFAULT_TIMEOUT_S = 90.0

# --------------------------------------------------------------------------------------
# Static guard. This is a speed bump against the obvious footguns, NOT a sandbox:
# the only real isolation is the subprocess + timeout, and for a public deployment you
# should run this inside a container. See README "Limitations".
# --------------------------------------------------------------------------------------
_BLOCKED_IMPORTS = (
    "os", "sys", "subprocess", "socket", "shutil", "pathlib", "requests", "urllib",
    "http", "ctypes", "multiprocessing", "threading", "pickle", "importlib", "glob",
)
_IMPORT_RE = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)|import\s+([A-Za-z_][\w.]*))")
_BLOCKED_CALLS = re.compile(r"\b(__import__|eval|exec|compile|open|input)\s*\(")
_ALLOWED_IMPORTS = {"cadquery", "math", "numpy", "cq"}


def _static_guard(code: str) -> Optional[str]:
    """Return a human-readable reason if the script trips the guard, else None."""
    for raw in code.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = _IMPORT_RE.match(line)
        if m:
            module = (m.group(1) or m.group(2) or "").split(".")[0]
            if module not in _ALLOWED_IMPORTS:
                return (
                    f"`import {module}` is not allowed. A model script may only import "
                    "`cadquery as cq`, `math` or `numpy as np`."
                )
        if _BLOCKED_CALLS.search(line):
            return (
                "Dynamic execution or file access (`eval`/`exec`/`open`/`compile`) is not "
                "allowed inside a model script. Build geometry only; exporting is handled "
                "by the runner."
            )
    return None


# --------------------------------------------------------------------------------------
# Child process. Kept as a literal so a run needs only one temporary file.
# --------------------------------------------------------------------------------------
_CHILD_SOURCE = r'''
import json, sys, traceback

code_path, stl_path, step_path, meta_path = sys.argv[1:5]
meta = {"ok": False, "error_type": None, "error": None, "traceback": None, "geometry": None}
try:
    with open(code_path, "r", encoding="utf-8") as fh:
        src = fh.read()
    import cadquery as cq
    namespace = {"__name__": "cadquery_model", "cq": cq}
    exec(compile(src, "<model>", "exec"), namespace)

    result = namespace.get("result")
    if result is None and callable(namespace.get("build")):
        result = namespace["build"]()
    if result is None:
        raise RuntimeError(
            "The script finished but defined no `result`. Assign the finished solid "
            "to a variable named `result`."
        )

    shape = result.val() if hasattr(result, "val") else result
    if shape is None:
        raise RuntimeError("`result` is empty.")

    cq.exporters.export(result, stl_path, tolerance=0.05, angularTolerance=0.2)
    cq.exporters.export(result, step_path)

    bb = shape.BoundingBox()
    meta["geometry"] = {
        "bounding_box_mm": {
            "x": round(float(bb.xlen), 3),
            "y": round(float(bb.ylen), 3),
            "z": round(float(bb.zlen), 3),
        },
        "volume_mm3": round(float(shape.Volume()), 2),
        "surface_area_mm2": round(float(shape.Area()), 2),
        "solid_count": len(shape.Solids()),
        "face_count": len(shape.Faces()),
        "edge_count": len(shape.Edges()),
        "is_valid": bool(shape.isValid()),
    }
    meta["ok"] = True
except Exception as exc:  # noqa: BLE001 - every failure is data for the repair loop
    meta.update(
        {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": (str(exc) or type(exc).__name__)[:1500],
            "traceback": traceback.format_exc()[:6000],
        }
    )
finally:
    try:
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
    except Exception:
        pass
'''


def _trim_traceback(text: Optional[str]) -> Optional[str]:
    if not text:
        return text
    text = text.strip()
    if len(text) <= MAX_TRACEBACK_CHARS:
        return text
    return "...(trimmed)...\n" + text[-MAX_TRACEBACK_CHARS:]


def _mesh_check(stl_path: Path, brep_volume: Optional[float]) -> Optional[Dict[str, Any]]:
    """Cross-check the exported STL with trimesh (independent of the CAD kernel)."""
    try:
        import trimesh  # local import: optional at runtime
    except Exception:
        return None
    try:
        mesh = trimesh.load(str(stl_path), force="mesh")
        vol = float(mesh.volume)
        delta = None
        if brep_volume:
            delta = round((vol - brep_volume) / brep_volume * 100.0, 3)
        return {
            "triangles": int(len(mesh.faces)),
            "vertices": int(len(mesh.vertices)),
            "watertight": bool(mesh.is_watertight),
            "mesh_volume_mm3": round(vol, 2),
            "volume_delta_pct": delta,
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def execute_cadquery_code(
    code: str,
    *,
    out_dir: os.PathLike | str = "outputs",
    stem: str = "model",
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> Dict[str, Any]:
    """Run one CadQuery script in a subprocess and return {ok, traceback, files, geometry, ...}."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem) or "model"

    stl_path = out / f"{stem}.stl"
    step_path = out / f"{stem}.step"
    script_path = out / f"{stem}.py"

    started = time.time()
    result: Dict[str, Any] = {
        "ok": False,
        "error_type": None,
        "error": None,
        "traceback": None,
        "stdout": "",
        "stderr": "",
        "code": code,
        "files": {"stl": None, "step": None, "script": None},
        "geometry": None,
        "duration_s": 0.0,
    }

    blocked = _static_guard(code)
    if blocked:
        result.update(
            {
                "error_type": "BlockedScript",
                "error": blocked,
                "traceback": f"BlockedScript: {blocked}",
                "duration_s": round(time.time() - started, 2),
            }
        )
        return result

    script_path.write_text(code, encoding="utf-8")
    result["files"]["script"] = str(script_path)

    # Everything temporary lives next to the outputs: TMPDIR on some hosts is a tiny tmpfs.
    with tempfile.TemporaryDirectory(prefix=".run_", dir=str(out)) as tmp:
        tmpdir = Path(tmp)
        child = tmpdir / "run_model.py"
        meta_path = tmpdir / "meta.json"  # tmpdir is absolute
        child.write_text(_CHILD_SOURCE, encoding="utf-8")

        env = dict(os.environ)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        try:
            proc = subprocess.run(
                [sys.executable, str(child), str(script_path), str(stl_path),
                 str(step_path), str(meta_path)],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                cwd=str(tmpdir),
                env=env,
            )
            result["stdout"] = (proc.stdout or "")[-4000:]
            result["stderr"] = (proc.stderr or "")[-4000:]
        except subprocess.TimeoutExpired:
            result.update(
                {
                    "error_type": "Timeout",
                    "error": f"The script did not finish within {timeout_s:.0f}s.",
                    "traceback": (
                        f"Timeout after {timeout_s:.0f}s. Simplify the model "
                        "(fewer boolean operations and fillets) or raise CAD_TIMEOUT_S."
                    ),
                    "duration_s": round(time.time() - started, 2),
                }
            )
            return result
        except Exception as exc:  # noqa: BLE001
            result.update(
                {
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "traceback": _trim_traceback(f"{type(exc).__name__}: {exc}"),
                    "duration_s": round(time.time() - started, 2),
                }
            )
            return result

        meta: Dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}

    if not meta:
        # The child died before it could write meta.json (kernel crash, OOM, kill).
        tail = (result["stderr"] or result["stdout"] or "").strip()
        result.update(
            {
                "error_type": "ProcessDied",
                "error": "The CAD kernel process exited without a result.",
                "traceback": _trim_traceback(
                    "ProcessDied: no metadata written. Child output tail:\n" + tail
                ),
                "duration_s": round(time.time() - started, 2),
            }
        )
        return result

    result.update(
        {
            "ok": bool(meta.get("ok")),
            "error_type": meta.get("error_type"),
            "error": meta.get("error"),
            "traceback": _trim_traceback(meta.get("traceback")),
            "geometry": meta.get("geometry"),
        }
    )

    if result["ok"] and stl_path.exists():
        result["files"]["stl"] = str(stl_path)
    if result["ok"] and step_path.exists():
        result["files"]["step"] = str(step_path)

    if result["geometry"]:
        mesh = _mesh_check(stl_path, result["geometry"].get("volume_mm3"))
        if mesh:
            result["geometry"]["mesh"] = mesh

    result["duration_s"] = round(time.time() - started, 2)
    return result


if __name__ == "__main__":  # tiny smoke test:  python cad_exec.py
    demo = (
        "import cadquery as cq\n"
        "result = cq.Workplane('XY').box(20, 20, 5).faces('>Z').workplane()"
        ".pushPoints([(-6, -6), (6, 6)]).hole(3.4)\n"
    )
    report = execute_cadquery_code(demo, out_dir="outputs", stem="smoketest")
    print(json.dumps({k: report[k] for k in ("ok", "error_type", "geometry", "files")},
                     indent=2, ensure_ascii=False))
