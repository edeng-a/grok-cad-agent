"""Public mode: what a stranger on the internet can and cannot do (no key, no browser)."""
import os
import time
from pathlib import Path

import pytest

import cad_exec
import public_mode as pm
from cad_exec import execute_cadquery_code

H = "import cadquery as cq\n"
BOX = H + "result = cq.Workplane('XY').box(10, 10, 10)\n"


def _sandbox_works() -> bool:
    os.environ["CAD_SANDBOX"] = "unshare"
    try:
        cad_exec._SANDBOX_PROBE.clear()
        return cad_exec.sandbox_status()[0]
    finally:
        del os.environ["CAD_SANDBOX"]
        cad_exec._SANDBOX_PROBE.clear()


needs_sandbox = pytest.mark.skipif(not _sandbox_works(),
                                   reason="unprivileged user namespaces are not available here")


def test_rate_limiter_caps_concurrency_session_and_server():
    rl = pm.RateLimiter(max_concurrent=1, per_session=2, per_server=3)
    assert rl.acquire("a", now=0)[0]
    ok, why = rl.acquire("b", now=1)
    assert not ok and "busy" in why
    rl.release()
    assert rl.acquire("a", now=2)[0]
    rl.release()
    ok, why = rl.acquire("a", now=3)
    assert not ok and "session" in why
    assert rl.acquire("b", now=4)[0]
    rl.release()
    ok, why = rl.acquire("c", now=5)
    assert not ok and "hourly" in why
    assert rl.acquire("c", now=3605)[0]  # the window slides


def test_access_code_is_optional_and_compared_exactly(monkeypatch):
    monkeypatch.delenv("CAD_ACCESS_CODE", raising=False)
    assert pm.access_ok("") and not pm.needs_access_code()
    monkeypatch.setenv("CAD_ACCESS_CODE", "gear-42")
    assert pm.needs_access_code()
    assert pm.access_ok("gear-42") and not pm.access_ok("gear-4") and not pm.access_ok("")


def test_server_credentials_are_found(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert pm.server_credentials(["ANTHROPIC_API_KEY", "XAI_API_KEY"]) == []
    monkeypatch.setenv("XAI_API_KEY", "x")
    (tmp_path / ".config" / "anthropic").mkdir(parents=True)
    found = pm.server_credentials(["ANTHROPIC_API_KEY", "XAI_API_KEY"])
    assert "XAI_API_KEY" in found and any("ant auth login" in f for f in found)


def test_old_outputs_are_deleted(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir(), new.mkdir()
    os.utime(old, (time.time() - 7200,) * 2)
    assert pm.clean_outputs(tmp_path, keep_minutes=60) == 1
    assert not old.exists() and new.exists()


def test_unknown_sandbox_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_SANDBOX", "chroot-please")
    cad_exec._SANDBOX_PROBE.clear()
    r = execute_cadquery_code(BOX, out_dir=tmp_path)
    assert not r["ok"] and r["error_type"] == "SandboxUnavailable"
    assert not (tmp_path / "model.stl").exists()


@needs_sandbox
def test_sandboxed_script_builds_but_has_no_network(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_SANDBOX", "unshare")
    cad_exec._SANDBOX_PROBE.clear()
    assert execute_cadquery_code(BOX, out_dir=tmp_path)["ok"]
    # What an escaped script would get: no network, and no view of the app's environment.
    import subprocess, sys
    code = ("import os, socket\n"
            "try:\n    socket.create_connection(('1.1.1.1', 80), timeout=3); print('NET')\n"
            "except OSError: print('no-net')\n"
            "try:\n    open(f'/proc/{os.getppid()}/environ').read(); print('ENV')\n"
            "except OSError: print('no-env')\n")
    out = subprocess.run(cad_exec._sandbox_prefix() + [sys.executable, "-c", code],
                         capture_output=True, text=True, timeout=30).stdout.split()
    assert out == ["no-net", "no-env"]


def test_oversized_sketch_is_rejected_before_decoding():
    from PIL import Image
    import io
    import agent
    buf = io.BytesIO()
    Image.new("1", (8000, 6000)).save(buf, format="PNG")  # 48 MP, a few kB on disk
    with pytest.raises(ValueError, match="megapixels"):
        agent._encode_image(buf.getvalue())


AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
APP = str(Path(__file__).resolve().parents[1] / "app.py")


def test_public_mode_refuses_to_start_with_a_server_key(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CAD_PUBLIC", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert any("will not start" in e.value and "ANTHROPIC_API_KEY" in e.value for e in at.error)
    assert not at.button  # nothing to run


@needs_sandbox
def test_public_mode_demo_run_needs_the_access_code(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CAD_PUBLIC", "1")
    monkeypatch.setenv("CAD_ACCESS_CODE", "gear-42")
    cad_exec._SANDBOX_PROBE.clear()
    at = AppTest.from_file(APP, default_timeout=120).run()
    assert not at.exception and not at.error
    next(b for b in at.button if b.label == "Generate part").click().run()
    assert any("access code" in e.value for e in at.error)
    next(t for t in at.text_input if t.label == "Access code").set_value("gear-42")
    next(b for b in at.button if b.label == "Generate part").click().run()
    assert not at.exception and not at.error
    assert at.session_state["last"]["ok"]
