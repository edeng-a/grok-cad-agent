import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _no_real_key(monkeypatch):
    """Tests never talk to api.x.ai, even when a developer has XAI_API_KEY exported."""
    monkeypatch.delenv("XAI_API_KEY", raising=False)
