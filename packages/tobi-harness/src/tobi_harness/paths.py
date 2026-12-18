"""Filesystem locations for Tobi runtime state.

Every path derives from ``~/.tobi`` (overridable via ``TOBI_HOME`` for tests and
sandboxes), so a single env var isolates all persisted state.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_UNSAFE_PATH_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def safe_session_dirname(thread_id: str) -> str:
    """Return a filesystem-safe directory name for ``thread_id`` across all OSes."""
    cleaned = _UNSAFE_PATH_CHARS_RE.sub("_", str(thread_id or "").strip())
    cleaned = cleaned.rstrip(". ")
    if not cleaned or cleaned in {".", ".."} or all(ch == "." for ch in cleaned):
        return "default"
    stem = cleaned.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        return f"_{cleaned}"
    return cleaned


def tobi_home() -> Path:
    """Return the root Tobi state directory (``TOBI_HOME`` or ``~/.tobi``)."""
    env = os.environ.get("TOBI_HOME")
    base = Path(env) if env else Path.home() / ".tobi"
    return base


def state_db_path() -> Path:
    """Return the path to the SQLite session state database."""
    return tobi_home() / "state.sqlite"


def sessions_dir() -> Path:
    """Return the root directory holding per-thread session archives."""
    return tobi_home() / "sessions"


def session_dir(thread_id: str) -> Path:
    """Return the session directory for ``thread_id``."""
    return sessions_dir() / safe_session_dirname(thread_id)


def steps_dir(thread_id: str) -> Path:
    """Return the archived step directory for ``thread_id``."""
    return session_dir(thread_id) / "steps"


def run_dir() -> Path:
    """Return the runtime lock and daemon descriptor directory."""
    return tobi_home() / "run"


def server_info_path() -> Path:
    """Return the path to the shared ``tobi-app-server`` descriptor JSON."""
    return run_dir() / "server.json"


def scheduler_lock_path() -> Path:
    """Return the path to the automation scheduler lock file."""
    return run_dir() / "scheduler.lock"


def daemon_log_path() -> Path:
    """Return the path to the background daemon log file."""
    return run_dir() / "daemon.log"


def config_path(scope: str = "user", workspace_root: str | None = None) -> Path:
    """Return the user-level or workspace-level ``config.toml`` path."""
    if scope == "workspace" and workspace_root:
        return Path(workspace_root) / ".tobi" / "config.toml"
    return tobi_home() / "config.toml"


def credentials_path() -> Path:
    """Return the path to the user-level credentials manifest/envelope file."""
    return tobi_home() / "credentials.json"


def pricing_cache_path() -> Path:
    """Return the path to the cached remote pricing catalog JSON."""
    return tobi_home() / "pricing_cache.json"


def plugins_dir() -> Path:
    """Return the root directory for plugin data and metadata."""
    return tobi_home() / "plugins"


def plugin_env_dir() -> Path:
    """Return the shared virtual environment directory for Stable Tier plugins."""
    return tobi_home() / "plugin-env"


def marketplaces_dir() -> Path:
    """Return the directory storing cloned Git plugin marketplace catalogs."""
    return tobi_home() / "marketplaces"


def installed_plugins_dir() -> Path:
    """Return the directory containing installed plugin packages."""
    return plugins_dir() / "installed"


def plugin_registry_path() -> Path:
    """Return the path to the installed plugin registry JSON."""
    return plugins_dir() / "registry.json"


def approval_rules_path() -> Path:
    """Return the path to persisted command approval prefix rules."""
    return tobi_home() / "approval_rules.json"


def ensure_dir(p: Path) -> Path:
    """Create directory ``p`` (including parents) if absent and return it."""
    p.mkdir(parents=True, exist_ok=True)
    return p
