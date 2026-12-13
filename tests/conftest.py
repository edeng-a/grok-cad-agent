import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _no_real_key(monkeypatch):
    """Tests never talk to api.x.ai or api.anthropic.com, even when a developer has a key
    exported, and never pick a provider from the developer's environment."""
    for name in ("XAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CAD_PROVIDER",
                 "XAI_REASONING_EFFORT", "CAD_CLAUDE_EFFORT", "CAD_CLAUDE_BASE_URL",
                 "CAD_CLAUDE_PRICE_INPUT", "CAD_CLAUDE_PRICE_CACHE_WRITE",
                 "CAD_CLAUDE_PRICE_CACHE_READ", "CAD_CLAUDE_PRICE_OUTPUT"):
        monkeypatch.delenv(name, raising=False)
