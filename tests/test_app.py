"""Smoke test of the Streamlit app with Streamlit's own test harness (no browser, no key)."""
from pathlib import Path

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture(autouse=True)
def _no_sign_in(monkeypatch, tmp_path):
    """No `ant auth login` profile from the developer's home directory."""
    monkeypatch.setenv("HOME", str(tmp_path))


def test_demo_mode_is_the_default_without_keys():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert at.toggle[0].value is True            # demo mode on: nothing to spend
    assert not at.radio                          # no provider choice in demo mode


def test_provider_selector_defaults_to_claude_with_high_effort():
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.toggle[0].set_value(False).run()
    assert not at.exception
    assert at.radio[0].value == "anthropic"
    assert at.text_input[0].label == "Anthropic API key"
    assert at.selectbox[0].value == "claude-opus-5-5"
    effort = next(s for s in at.selectbox if s.label == "Effort")
    assert effort.value == "high"
    at.radio[0].set_value("xai").run()
    assert not at.exception
    assert at.text_input[0].label == "xAI API key"
    assert at.selectbox[0].value.startswith("grok")


def test_generate_without_key_explains_how_to_sign_in():
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.toggle[0].set_value(False).run()
    at.text_area[0].set_value("a 40 x 30 x 6 plate")
    next(b for b in at.button if b.label == "Generate part").click().run()
    assert not at.exception
    assert any("ant auth login" in e.value for e in at.error)
