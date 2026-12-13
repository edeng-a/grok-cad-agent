"""cad_exec.py — execute a CadQuery script out-of-process and collect geometry metadata.

The agent never runs model-written code inside its own interpreter. Each script goes to a
fresh Python subprocess with a timeout, so a syntax error, an OCP/BRep kernel exception, or
even a hard crash (segfault inside OpenCASCADE) comes back as data the model can repair,
not as a dead Streamlit session.

Defence in depth. Still NOT a sandbox: for a public deployment run it in a container
(see README "Limitations").
  1. AST guard before anything runs: imports limited to cadquery/math/numpy, no dunder
     access, no open/eval/exec/getattr, no exporters/importers/numpy file helpers.
  2. Runtime guard in the child: restricted builtins and an import hook with the same
     allow-list, so a trick that slips past the AST check still cannot import os.
  3. The child gets a scrubbed environment (no API keys or tokens), its own process group,
     and on POSIX an address-space / file-size / CPU-time cap.

Contract for a model script
---------------------------
* imports limited to ``cadquery as cq``, ``math``, ``numpy as np``
* the finished single solid is assigned to a variable named ``result`` (Workplane or Shape)
* no file I/O, no display/serve calls: exporting is done by this module

Returns a plain dict (JSON-serialisable) with:
    ok, built, error_type, error, failing_line, hint, problems, warnings, traceback,
    stdout, stderr, code, files, geometry, duration_s
``ok`` means built AND passed the geometry checks; ``built`` means STL/STEP were written.
"""

from __future__ import annotations

import ast
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MAX_TRACEBACK_CHARS = 3500
DEFAULT_TIMEOUT_S = 90.0
ALLOWED_MODULES = frozenset({"cadquery", "math", "numpy"})


def _env_number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def default_timeout_s() -> float:
    """CAD_TIMEOUT_S from the environment (agent.py loads .env first), else 90 s."""
    return _env_number("CAD_TIMEOUT_S", DEFAULT_TIMEOUT_S)


# --------------------------------------------------------------------------------------
# 1. Static guard (AST). Rejects a script before a process is spent on it, and reports
#    syntax errors with the failing line in milliseconds instead of after a kernel import.
# --------------------------------------------------------------------------------------
_BLOCKED_NAMES = frozenset({
    "open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "help", "exit",
    "quit", "globals", "locals", "vars", "getattr", "setattr", "delattr", "memoryview",
    "__builtins__", "__loader__", "__spec__", "os", "sys", "subprocess", "exporters",
    "importers", "occ_impl", "cqgi", "format_map",
})
_BLOCKED_ATTRS = frozenset({
    # modules that cadquery/numpy keep as attributes, and the calls that reach the OS
    "os", "sys", "subprocess", "system", "popen", "environ", "tempfile", "io", "shutil",
    "pathlib", "Path", "importlib", "builtins", "ctypes", "socket", "urllib", "http",
    "pickle", "marshal", "glob", "signal", "threading", "multiprocessing", "platform",
    "inspect", "gc", "runpy", "zipfile", "tarfile", "webbrowser",
    # CAD / numpy file I/O
    "exporters", "importers", "occ_impl", "vis", "cqgi", "ctypeslib", "f2py", "lib", "testing",
    "format_map", "load", "loads",
    "loadtxt", "genfromtxt", "fromfile", "fromregex", "tofile", "save", "savez",
    "savez_compressed", "savetxt", "memmap", "DataSource", "dump", "dumps",
    "read_text", "read_bytes", "write_text", "write_bytes",
})
_BLOCKED_PREFIXES = ("__", "export", "import")  # dunders, exportStl/exportStep/..., importStep/...


def _bad_module_path(dotted: str) -> bool:
    # Exact names only: a submodule such as cadquery.cqgi (which runs code with real builtins)
    # or cadquery.occ_impl.exporters is never needed; cq.selectors etc. stay reachable as
    # attributes of the imported module.
    return dotted not in ALLOWED_MODULES


def static_guard(code: str) -> Optional[Dict[str, Any]]:
    """Return {error_type, error, failing_line} when the script must not run, else None."""
    try:
        tree = ast.parse(code, filename="<model>")
    except SyntaxError as exc:
        return {
            "error_type": type(exc).__name__,
            "error": f"{exc.msg} (line {exc.lineno})",
            "failing_line": {"line": exc.lineno, "code": (exc.text or "").strip()},
        }

    lines = code.splitlines()

    def blocked(node: ast.AST, why: str) -> Dict[str, Any]:
        lineno = getattr(node, "lineno", 0)
        text = lines[lineno - 1].strip() if 0 < lineno <= len(lines) else ""
        return {"error_type": "BlockedScript", "error": f"{why} (line {lineno})",
                "failing_line": {"line": lineno, "code": text}}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _bad_module_path(alias.name):
                    return blocked(node, f"`import {alias.name}` is not allowed; only cadquery, "
                                         "math and numpy can be imported")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or _bad_module_path(node.module or ""):
                return blocked(node, f"`from {node.module or '.'} import ...` is not allowed; only "
                                     "cadquery, math and numpy can be imported")
            for alias in node.names:
                if alias.name == "*" and root != "math":
                    return blocked(node, f"`from {node.module} import *` is not allowed; import "
                                         "the names you use")
                if (alias.name in _BLOCKED_NAMES or alias.name in _BLOCKED_ATTRS
                        or alias.name.startswith(_BLOCKED_PREFIXES)):
                    return blocked(node, f"importing `{alias.name}` is not allowed in a model script")
        elif isinstance(node, (ast.Match, ast.MatchClass, ast.MatchMapping)):
            # class patterns read attributes by plain-string name: an unchecked getattr
            return blocked(node, "`match` statements are not allowed in a model script; use if/elif")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "__" in node.value:
            # dunder names reach interpreter internals through subscripts and str.format
            return blocked(node, "strings containing `__` are not allowed in a model script")
        elif isinstance(node, ast.Name) and node.id in _BLOCKED_NAMES:
            return blocked(node, f"`{node.id}` is not available in a model script")
        elif isinstance(node, ast.Attribute) and (
                node.attr in _BLOCKED_ATTRS or node.attr.startswith(_BLOCKED_PREFIXES)):
            return blocked(node, f"`.{node.attr}` is not allowed: build geometry only, the runner "
                                 "exports STL/STEP itself")
    return None


# --------------------------------------------------------------------------------------
# 2. Child process. Kept as a literal so a run needs only one temporary file.
# --------------------------------------------------------------------------------------
_CHILD_SOURCE = r'''
import builtins, json, linecache, sys, traceback
from types import ModuleType

code_path, stl_path, step_path, meta_path = sys.argv[1:5]
mem_mb, fsize_mb, cpu_s = (int(v) for v in sys.argv[5:8])
ALLOWED = {"cadquery", "math", "numpy"}
DENIED_BUILTINS = {"open", "exec", "eval", "compile", "input", "breakpoint", "help", "exit",
                   "quit", "globals", "locals", "vars", "getattr", "setattr", "delattr",
                   "memoryview", "__import__"}


def apply_limits():
    try:
        import resource
    except ImportError:  # Windows: the parent's timeout is the only limit
        return
    for kind, value in ((getattr(resource, "RLIMIT_AS", None), mem_mb << 20),
                        (resource.RLIMIT_FSIZE, fsize_mb << 20),
                        (resource.RLIMIT_CPU, cpu_s)):
        if kind is None or value <= 0:
            continue
        try:
            _soft, hard = resource.getrlimit(kind)
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(kind, (value, value))
        except (ValueError, OSError):  # e.g. macOS refuses RLIMIT_AS
            pass


def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name not in ALLOWED:
        raise ImportError(f"import of '{name}' is blocked: only cadquery, math and numpy")
    module = builtins.__import__(name, globals, locals, fromlist, level)
    for item in fromlist or ():
        if item == "*" and name != "math" or isinstance(getattr(module, item, None), ModuleType):
            raise ImportError(f"importing '{item}' from '{name}' is blocked: use {name}.<name>")
    return module


def _make_noop():
    # Defined in an empty namespace, so the function's globals lead nowhere.
    ns = {}
    exec("def noop(*args, **kwargs):\n    return None", {"__builtins__": {}}, ns)
    return ns["noop"]


def to_shape(result, cq):
    if isinstance(result, cq.Assembly):
        return result.toCompound()
    if isinstance(result, cq.Sketch):
        raise TypeError("`result` is a 2D cq.Sketch. Place it on a workplane and extrude it: "
                        "cq.Workplane('XY').placeSketch(s).extrude(h)")
    if isinstance(result, cq.Workplane):
        shapes = [v for v in result.vals() if isinstance(v, cq.Shape)]
        if not any(isinstance(v, (cq.Solid, cq.Compound)) for v in shapes):
            kinds = ", ".join(sorted({type(v).__name__ for v in result.vals()})) or "nothing"
            raise RuntimeError(f"`result` holds {kinds}, not a solid. The chain ends on a selector "
                               "or an unfinished 2D sketch; finish it with extrude/cutThruAll/"
                               "cutBlind/hole, or assign the solid before selecting faces or edges.")
        return shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)
    if isinstance(result, cq.Shape):
        return result
    raise TypeError(f"`result` must be a cq.Workplane or cq.Shape, not {type(result).__name__}")


meta = {"ok": False, "error_type": None, "error": None, "traceback": None,
        "failing_line": None, "geometry": None}
try:
    apply_limits()
    with open(code_path, "r", encoding="utf-8") as fh:
        src = fh.read()
    # Register the source so tracebacks show the failing model line with carets.
    linecache.cache["<model>"] = (len(src), None, src.splitlines(True), "<model>")
    import cadquery as cq

    safe_builtins = {k: v for k, v in vars(builtins).items() if k not in DENIED_BUILTINS}
    safe_builtins["__import__"] = guarded_import
    noop = _make_noop()  # CQ-editor habits (show_object, debug) must not cost a repair round
    namespace = {"__name__": "cadquery_model", "__builtins__": safe_builtins, "cq": cq,
                 "show_object": noop, "show": noop, "debug": noop, "log": noop}
    exec(compile(src, "<model>", "exec"), namespace)

    result = namespace.get("result")
    if result is None and callable(namespace.get("build")):
        result = namespace["build"]()
    if result is None:
        raise RuntimeError("The script finished but defined no `result`. Assign the finished "
                           "solid to a top-level variable named `result`.")

    shape = to_shape(result, cq)
    cq.exporters.export(shape, stl_path, tolerance=0.05, angularTolerance=0.2)
    cq.exporters.export(shape, step_path)

    bb = shape.BoundingBox()
    meta["geometry"] = {
        "bounding_box_mm": {
            "x": round(bb.xlen, 3), "y": round(bb.ylen, 3), "z": round(bb.zlen, 3),
            "min": [round(bb.xmin, 3), round(bb.ymin, 3), round(bb.zmin, 3)],
            "max": [round(bb.xmax, 3), round(bb.ymax, 3), round(bb.zmax, 3)],
        },
        "volume_mm3": round(float(shape.Volume()), 2),
        "surface_area_mm2": round(float(shape.Area()), 2),
        "solid_count": len(shape.Solids()),
        "face_count": len(shape.Faces()),
        "edge_count": len(shape.Edges()),
        "is_valid": bool(shape.isValid()),
    }
    meta["ok"] = True
except BaseException as exc:  # every failure is data for the repair loop
    te = traceback.TracebackException.from_exception(exc)
    model_frames = [f for f in te.stack if f.filename == "<model>"]
    te.stack = traceback.StackSummary.from_list([f for f in te.stack if f.filename != __file__])
    meta.update(ok=False, error_type=type(exc).__name__,
                error=(str(exc).strip() or type(exc).__name__)[:1500],
                traceback="".join(te.format())[-6000:])
    if isinstance(exc, SyntaxError) and exc.lineno:
        meta["failing_line"] = {"line": exc.lineno, "code": (exc.text or "").strip()}
    elif model_frames:
        meta["failing_line"] = {"line": model_frames[-1].lineno,
                                "code": (model_frames[-1].line or "").strip()}
finally:
    try:
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
    except Exception:
        pass
'''

# --------------------------------------------------------------------------------------
# 3. Repair hints: real CadQuery 2.8 / OCP 7.9 error signatures → what usually fixes them.
# --------------------------------------------------------------------------------------
_REPAIR_HINTS: List[Tuple["re.Pattern[str]", str]] = [(re.compile(p, re.I), h) for p, h in [
    (r"BlockedScript",
     "Only `import cadquery as cq`, `import math` and `import numpy as np` are allowed, with no "
     "file, OS or exporter access. Delete that line; the runner exports STL/STEP itself."),
    (r"SyntaxError|IndentationError",
     "Python syntax error at the reported line: balance the brackets of multi-line chains and "
     "send the complete script, not a fragment."),
    (r"StdFail_NotDone|command not done|BRepFillet|ChFi3d|BRepOffset",
     "The kernel could not build a fillet, chamfer, shell or boolean. The radius/length is "
     "usually >= the smallest face or wall next to the edge: halve it, select fewer edges "
     "('|Z', '>Z', '%CIRCLE' instead of .edges()), and apply fillets/chamfers last."),
    (r"requires that edges be selected|No edges|empty selection|no suitable edges",
     "The selector matched nothing. '|Z' = edges parallel to Z, '>Z' = top-most, '<Z' = bottom-"
     "most, '%CIRCLE' = circular edges. Select from a known face first: .faces('>Z').edges()."),
    (r"No pending wires|No pending edges",
     "extrude/cutBlind/cutThruAll need a closed 2D shape drawn on the current workplane first "
     "(rect, circle, polyline(...).close(), slot2D). Draw it right before the 3D operation."),
    (r"co-planar|multiple objects selected",
     "The face selector returned several non-coplanar faces. Pick exactly one ('>Z', '<X', "
     "'>Y[-2]'), or build the feature on cq.Workplane('XY').workplane(offset=z) and cut/union it."),
    (r"has no attribute",
     "That method does not exist in CadQuery 2.x. Use the real API: rect, circle, polygon, "
     "polyline, slot2D, extrude, revolve, loft, sweep, shell, hole, cboreHole, cskHole, "
     "pushPoints, rarray, polarArray, fillet, chamfer, union, cut, intersect. Rounded plate: "
     ".rect(w, h).extrude(t).edges('|Z').fillet(r)."),
    (r"required positional argument|positional argument|unexpected keyword",
     "Wrong call signature. box(length, width, height), cylinder(height, radius), hole(d, "
     "depth=None), cboreHole(d, cboreDiameter, cboreDepth), cskHole(d, cskDiameter, cskAngle), "
     "polarArray(radius, startAngle, angle, count), rarray(xSpacing, ySpacing, xCount, yCount), "
     "slot2D(length, diameter), revolve(angleDegrees, axisStart, axisEnd)."),
    (r"NameError",
     "A name is used before it is defined or is misspelled. Define every parameter at the top; "
     "cq, math and np are the only modules available."),
    (r"defined no `result`|`result` (holds|is|must)",
     "Assign the finished 3D solid to a top-level `result`. Do not end on a selector (.faces(), "
     ".edges()) or on a 2D sketch that was never extruded or cut."),
    (r"Bnd_Box is void|Null TopoDS|null shape|is empty",
     "An operation produced an empty shape: a cut removed everything, or bodies do not overlap. "
     "Check workplane offsets and signs; tool bodies must intersect the part."),
    (r"VectorWithNullMagnitude|zero norm|gp_Dir",
     "A direction is zero or two points coincide (revolve axis, zero-size loft profile, 0-length "
     "line). Use distinct axis points, e.g. revolve(360, (0, 0, 0), (0, 1, 0))."),
    (r"Standard_ConstructionError|Standard_Failure|Standard_DomainError|BRepBuilderAPI",
     "OCC rejected the input geometry (degenerate or self-intersecting profile, repeated "
     "point, zero-length edge). Close polylines with .close() and keep profiles simple."),
    (r"Timeout",
     "Too slow: union a list of bodies once instead of in a loop, avoid fillets on many edges, "
     "avoid large patterns of tiny features."),
    (r"ProcessDied",
     "The kernel process crashed or hit the memory cap, usually on a degenerate boolean or "
     "fillet. Simplify the last feature and let cutting tools overshoot by 1 mm."),
    (r"no solid",
     "End the chain on a 3D operation; a selector or a pending 2D sketch leaves no solid."),
    (r"separate solids",
     "Bodies meant to be one part do not overlap: extend each added feature 0.1-1 mm into the "
     "base before union, and check workplane offsets and signs."),
    (r"invalid BRep",
     "A fillet/chamfer/shell probably ran through a face. Reduce the radius or wall thickness, "
     "or apply it to fewer edges."),
    (r"DuplicateScript",
     "Resubmitting the same script gives the same result. Change the line that failed."),
]]


def repair_hint(result: Dict[str, Any]) -> Optional[str]:
    """Short, specific advice for the failure in ``result`` (or None)."""
    text = f"{result.get('error_type') or ''}: {result.get('error') or ''}"
    hints = [hint for pattern, hint in _REPAIR_HINTS if pattern.search(text)]
    return " ".join(dict.fromkeys(hints))[:900] or None


def check_geometry(geometry: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Problems send the script back for repair; notes are reported only.

    A valid sphere exports a non-watertight STL (poles), so watertightness is a note, not a
    problem. Multiple solids and an invalid BRep are problems: both look 'built' but are not
    the single part that was asked for.
    """
    problems: List[str] = []
    notes: List[str] = []
    solids = int(geometry.get("solid_count") or 0)
    if solids == 0:
        problems.append("no solid: result is a face, wire or empty compound")
    elif solids > 1:
        problems.append(f"{solids} separate solids: features meant to be one part do not overlap")
    if (geometry.get("volume_mm3") or 0) <= 0:
        problems.append("zero volume")
    if geometry.get("is_valid") is False:
        problems.append("invalid BRep (self-intersection or a failed fillet/chamfer/shell)")
    if (geometry.get("mesh") or {}).get("watertight") is False:
        notes.append("STL mesh is not watertight (normal at sphere poles; otherwise check thin "
                     "walls and shells)")
    return problems, notes


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------
_SITE_PACKAGES = re.compile(r'File "[^"]*?[\\/](?:site|dist)-packages[\\/]')
_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|COOKIE|SESSION", re.I)
_SECRET_PREFIXES = ("XAI_", "OPENAI_", "ANTHROPIC_", "AWS_", "AZURE_", "GOOGLE_", "GCP_",
                    "GITHUB_", "GH_", "HF_", "STREAMLIT_")
_DEATH_REASONS = {"SIGSEGV": "segfault inside OpenCASCADE", "SIGKILL": "killed: memory cap or OOM",
                  "SIGXCPU": "CPU time limit", "SIGXFSZ": "output file size limit",
                  "SIGABRT": "kernel abort", "ACCESS_VIOLATION": "access violation in the kernel"}


def _clean_traceback(text: Optional[str]) -> Optional[str]:
    """Drop local site-packages paths (shorter, and no user names in the prompt), keep the tail."""
    if not text:
        return text
    text = _SITE_PACKAGES.sub('File "', text.strip())
    if len(text) <= MAX_TRACEBACK_CHARS:
        return text
    return "...(trimmed)...\n" + text[-MAX_TRACEBACK_CHARS:]


def _child_env() -> Dict[str, str]:
    """Everything the interpreter and OCC need, never an API key or token."""
    env = {k: v for k, v in os.environ.items()
           if not _SECRET_NAME.search(k) and not k.upper().startswith(_SECRET_PREFIXES)}
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               MALLOC_ARENA_MAX="2")  # keeps virtual memory far below the RLIMIT_AS cap
    return env


_SANDBOX_PROBE: Dict[str, Any] = {}


def sandbox_mode() -> str:
    """CAD_SANDBOX: "unshare" runs every script in a new user and network namespace (Linux): no
    network at all, and other processes of this user (the app holding visitors' keys) cannot
    be read through /proc. "" or "off" runs it as a plain child process."""
    mode = os.getenv("CAD_SANDBOX", "").strip().lower()
    return "" if mode in ("", "0", "off", "none") else mode


def sandbox_status() -> Tuple[bool, str]:
    """(usable, message) for the configured sandbox; probed once per process."""
    mode = sandbox_mode()
    if not mode:
        return True, "no sandbox (plain child process)"
    if mode != "unshare":
        return False, f"unknown CAD_SANDBOX={mode!r}; use 'unshare' or 'off'"
    if mode not in _SANDBOX_PROBE:
        import shutil
        exe = shutil.which("unshare")
        ok = False
        if exe and os.name == "posix":
            try:
                ok = subprocess.run([exe, "--user", "--map-root-user", "--net", "true"],
                                    capture_output=True, timeout=10).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        _SANDBOX_PROBE[mode] = (ok, "unshare: no network, separate user namespace" if ok else
                                "unshare is missing or user namespaces are disabled here "
                                "(Docker's default seccomp profile blocks them)")
    return _SANDBOX_PROBE[mode]


def _sandbox_prefix() -> List[str]:
    if sandbox_mode() == "unshare":
        return ["unshare", "--user", "--map-root-user", "--net"]
    return []


def _new_process_group() -> Dict[str, Any]:
    if os.name == "posix":
        return {"start_new_session": True}
    return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}


def _windows_job(proc: subprocess.Popen, mem_mb: int) -> Optional[int]:
    """Windows has no rlimits: put the child in a Job Object that caps its memory, forbids it
    from starting other processes, and kills everything in it when the handle closes.
    Returns the job handle, or None where this is not Windows or the call fails."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x0400 | 0x0008  # kill on close,
        info.BasicLimitInformation.ActiveProcessLimit = 1  # die on unhandled exception, 1 process
        if mem_mb > 0:
            info.BasicLimitInformation.LimitFlags |= 0x0100  # per-process memory
            info.ProcessMemoryLimit = mem_mb << 20
        if not (k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
                and k32.AssignProcessToJobObject(job, int(proc._handle))):  # type: ignore[attr-defined]
            k32.CloseHandle(job)
            return None
        return int(job)
    except Exception:  # noqa: BLE001 - fall back to the timeout alone
        return None


def _close_job(job: Optional[int]) -> None:
    """Closing the last handle kills whatever is still in the job (KILL_ON_JOB_CLOSE)."""
    if job:
        try:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(job))
        except Exception:  # noqa: BLE001
            pass


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _tail(path: Path, limit: int = 4000) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - limit))
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _death_reason(returncode: Optional[int]) -> str:
    if returncode is None or returncode == 0:
        return ""
    if returncode in (3221225477, -1073741819):  # Windows 0xC0000005
        name = "ACCESS_VIOLATION"
    elif returncode < 0:
        try:
            name = signal.Signals(-returncode).name
        except ValueError:
            name = f"signal {-returncode}"
    else:
        return f"exit code {returncode}"
    return f"{name}: {_DEATH_REASONS.get(name, 'killed')}"


def _mesh_check(stl_path: Path, brep_volume: Optional[float]) -> Optional[Dict[str, Any]]:
    """Cross-check the exported STL with trimesh (independent of the CAD kernel)."""
    try:
        import trimesh  # local import: optional at runtime
    except Exception:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # trimesh warns on degenerate input; we report it
            mesh = trimesh.load(str(stl_path), force="mesh")
            vol = float(mesh.volume)
        delta = round((vol - brep_volume) / brep_volume * 100.0, 3) if brep_volume else None
        return {
            "triangles": int(len(mesh.faces)),
            "vertices": int(len(mesh.vertices)),
            "watertight": bool(mesh.is_watertight),
            "mesh_volume_mm3": round(vol, 2),
            "volume_delta_pct": delta,
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------------------
# public entry point
# --------------------------------------------------------------------------------------
def execute_cadquery_code(
    code: str,
    *,
    out_dir: os.PathLike | str = "outputs",
    stem: str = "model",
    timeout_s: Optional[float] = None,
) -> Dict[str, Any]:
    """Run one CadQuery script in a subprocess and return {ok, traceback, files, geometry, ...}."""
    timeout_s = float(timeout_s or default_timeout_s())
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem) or "model"
    stl_path, step_path, script_path = (out / f"{stem}{ext}" for ext in (".stl", ".step", ".py"))

    started = time.time()
    result: Dict[str, Any] = {
        "ok": False, "built": False, "error_type": None, "error": None, "failing_line": None,
        "hint": None, "problems": [], "warnings": [], "traceback": None, "stdout": "",
        "stderr": "", "code": code, "files": {"stl": None, "step": None, "script": None},
        "geometry": None, "duration_s": 0.0,
    }

    def finish(**updates: Any) -> Dict[str, Any]:
        result.update(updates)
        if not result["ok"]:
            result["hint"] = repair_hint(result)
        result["duration_s"] = round(time.time() - started, 2)
        return result

    guard = static_guard(code)
    if guard:
        return finish(traceback=f"{guard['error_type']}: {guard['error']}", **guard)

    script_path.write_text(code, encoding="utf-8")
    result["files"]["script"] = str(script_path)
    for stale in (stl_path, step_path):  # never report the previous run's file as this run's
        stale.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix=".run_", dir=str(out),
                                     ignore_cleanup_errors=True) as tmp:
        tmpdir = Path(tmp)
        child = tmpdir / "run_model.py"
        meta_path = tmpdir / "meta.json"
        out_log, err_log = tmpdir / "stdout.txt", tmpdir / "stderr.txt"
        child.write_text(_CHILD_SOURCE, encoding="utf-8")
        argv = [sys.executable, str(child), str(script_path), str(stl_path), str(step_path),
                str(meta_path), str(int(_env_number("CAD_MEMORY_MB", 4096))),
                str(int(_env_number("CAD_MAX_FILE_MB", 512))), str(int(timeout_s) + 5)]

        timed_out, returncode = False, None
        usable, why = sandbox_status()
        if not usable:  # fail closed: never fall back to an unsandboxed run silently
            return finish(error_type="SandboxUnavailable", error=why,
                          traceback=f"SandboxUnavailable: {why}")
        argv = _sandbox_prefix() + argv
        try:
            # Output goes to files, not pipes: a script that prints gigabytes cannot fill the
            # parent's memory, and RLIMIT_FSIZE stops it.
            with open(out_log, "wb") as fo, open(err_log, "wb") as fe:
                proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe,
                                        cwd=str(tmpdir), env=_child_env(), **_new_process_group())
                job = _windows_job(proc, int(_env_number("CAD_MEMORY_MB", 4096)))
                try:
                    returncode = proc.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _kill_tree(proc)
                finally:
                    _close_job(job)
        except OSError as exc:
            return finish(error_type=type(exc).__name__, error=str(exc),
                          traceback=f"{type(exc).__name__}: {exc}")

        result["stdout"], result["stderr"] = _tail(out_log), _tail(err_log)
        if timed_out:
            return finish(
                error_type="Timeout",
                error=f"The script did not finish within {timeout_s:.0f}s.",
                traceback=(f"Timeout after {timeout_s:.0f}s. Simplify the model (fewer boolean "
                           "operations and fillets) or raise CAD_TIMEOUT_S."),
            )
        try:
            meta: Dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}

    if not meta:
        # The child died before it could write meta.json (kernel crash, memory cap, kill).
        reason = _death_reason(returncode)
        tail = (result["stderr"] or result["stdout"] or "").strip()
        return finish(
            error_type="ProcessDied",
            error="The CAD kernel process exited without a result"
                  + (f" ({reason})." if reason else "."),
            traceback=_clean_traceback(f"ProcessDied: {reason or 'no metadata written'}. "
                                       f"Child output tail:\n{tail}"),
        )

    geometry = meta.get("geometry")
    result.update(ok=bool(meta.get("ok")), error_type=meta.get("error_type"),
                  error=meta.get("error"), failing_line=meta.get("failing_line"),
                  traceback=_clean_traceback(meta.get("traceback")), geometry=geometry)
    if not result["ok"] or not geometry:
        return finish(ok=False)

    result["built"] = True
    result["files"]["stl"] = str(stl_path) if stl_path.exists() else None
    result["files"]["step"] = str(step_path) if step_path.exists() else None
    mesh = _mesh_check(stl_path, geometry.get("volume_mm3"))
    if mesh:
        geometry["mesh"] = mesh
    problems, notes = check_geometry(geometry)
    result["warnings"] = notes
    if problems:
        return finish(ok=False, problems=problems, error_type="GeometryCheck",
                      error="; ".join(problems), traceback="GeometryCheck: " + "; ".join(problems))
    return finish()


if __name__ == "__main__":  # tiny smoke test:  python cad_exec.py
    demo = (
        "import cadquery as cq\n"
        "result = cq.Workplane('XY').box(20, 20, 5).faces('>Z').workplane()"
        ".pushPoints([(-6, -6), (6, 6)]).hole(3.4)\n"
    )
    report = execute_cadquery_code(demo, out_dir="outputs", stem="smoketest")
    print(json.dumps({k: report[k] for k in ("ok", "error_type", "geometry", "files")},
                     indent=2, ensure_ascii=False))
