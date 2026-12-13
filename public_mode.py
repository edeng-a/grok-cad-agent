"""public_mode.py — the extra rules app.py applies when strangers can reach it (CAD_PUBLIC=1).

Threat model: anyone on the internet can type a part description, so they choose (indirectly,
through the model) the Python that runs on this server. The AST guard in cad_exec.py raises the
bar but is not a sandbox. Public mode therefore makes sure an escaped script has little to
steal and nowhere to send it:

* no server key and no `ant auth login` profile: every visitor brings their own key (BYOK),
  so there is no shared key to spend or to read off the disk;
* every script runs in a network-less user namespace (CAD_SANDBOX=unshare), and public mode
  refuses to start without one;
* an optional access code, a cap on concurrent builds, per-session and global hourly limits,
  a prompt length cap, and old outputs deleted after an hour.

Settings (environment or .env):
  CAD_PUBLIC=1                 switch public mode on
  CAD_ACCESS_CODE=...          optional shared code visitors must enter before a run
  CAD_MAX_CONCURRENT=2         builds running at once on this server
  CAD_SESSION_RUNS_PER_HOUR=10 per browser session
  CAD_RUNS_PER_HOUR=60         for the whole server
  CAD_KEEP_OUTPUTS_MIN=60      output folders older than this are deleted
"""

from __future__ import annotations

import hmac
import os
import shutil
import threading
import time
from collections import deque
from pathlib import Path
from typing import Deque, Iterable, List, Optional, Tuple

MAX_PROMPT_CHARS = 4000
MAX_REPAIRS_PUBLIC = 3


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "").strip() or default))
    except ValueError:
        return default


def enabled() -> bool:
    return _flag("CAD_PUBLIC")


def server_credentials(env_names: Iterable[str]) -> List[str]:
    """Names of credentials this server holds; public mode refuses to start while any exist.
    A key in .env or ~/.config/anthropic is a file an escaped script could print."""
    found = [n for n in env_names if os.getenv(n, "").strip()]
    if os.getenv("ANTHROPIC_AUTH_TOKEN", "").strip():
        found.append("ANTHROPIC_AUTH_TOKEN")
    if (Path.home() / ".config" / "anthropic").is_dir():
        found.append("~/.config/anthropic (ant auth login profile)")
    for secrets in (Path(".streamlit/secrets.toml"), Path.home() / ".streamlit" / "secrets.toml"):
        if secrets.exists():
            found.append(str(secrets))
    return found


def access_ok(typed: str) -> bool:
    code = os.getenv("CAD_ACCESS_CODE", "")
    return not code or hmac.compare_digest(typed.encode("utf-8"), code.encode("utf-8"))


def needs_access_code() -> bool:
    return bool(os.getenv("CAD_ACCESS_CODE", ""))


class RateLimiter:
    """Concurrency slot + sliding one-hour windows, per session and for the whole server.
    One instance per server process (app.py keeps it in st.cache_resource)."""

    def __init__(self, max_concurrent: Optional[int] = None, per_session: Optional[int] = None,
                 per_server: Optional[int] = None) -> None:
        self.max_concurrent = max_concurrent if max_concurrent is not None else _int("CAD_MAX_CONCURRENT", 2)
        self.per_session = per_session if per_session is not None else _int("CAD_SESSION_RUNS_PER_HOUR", 10)
        self.per_server = per_server if per_server is not None else _int("CAD_RUNS_PER_HOUR", 60)
        self._lock = threading.Lock()
        self._running = 0
        self._server: Deque[float] = deque()
        self._sessions: dict[str, Deque[float]] = {}

    @staticmethod
    def _trim(q: Deque[float], now: float) -> None:
        while q and now - q[0] > 3600:
            q.popleft()

    def acquire(self, session_id: str, now: Optional[float] = None) -> Tuple[bool, str]:
        now = time.time() if now is None else now
        with self._lock:
            self._trim(self._server, now)
            mine = self._sessions.setdefault(session_id, deque())
            self._trim(mine, now)
            if self._running >= self.max_concurrent:
                return False, "The server is busy with other builds. Try again in a minute."
            if len(mine) >= self.per_session:
                return False, f"This session reached {self.per_session} builds per hour."
            if len(self._server) >= self.per_server:
                return False, "The server reached its hourly build limit. Try again later."
            self._running += 1
            mine.append(now)
            self._server.append(now)
            if len(self._sessions) > 5000:  # forget idle sessions
                for sid in [s for s, q in self._sessions.items() if not q]:
                    del self._sessions[sid]
            return True, ""

    def release(self) -> None:
        with self._lock:
            self._running = max(0, self._running - 1)


def clean_outputs(root: Path, keep_minutes: Optional[int] = None,
                  now: Optional[float] = None) -> int:
    """Delete run folders under root older than keep_minutes. Returns how many went."""
    keep = (keep_minutes if keep_minutes is not None else _int("CAD_KEEP_OUTPUTS_MIN", 60)) * 60
    now = time.time() if now is None else now
    removed = 0
    if not root.is_dir():
        return 0
    for child in root.iterdir():
        try:
            if child.is_dir() and not child.is_symlink() and now - child.stat().st_mtime > keep:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError:
            pass
    return removed
