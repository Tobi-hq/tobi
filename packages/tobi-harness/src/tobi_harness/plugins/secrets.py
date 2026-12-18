"""Centralized ``0600`` per-plugin secret storage and host environment scrubber.

Secrets are stored in ``~/.tobi/credentials.json`` under
``plugins.<plugin_id>`` while preserving existing top-level keys (such as
``providers``). Values are write-only via RPC status APIs and are injected
strictly per the plugin manifest's ``[secrets]`` allowlist.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from ..paths import credentials_path

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

SENSITIVE_ENV_VARS: frozenset[str] = frozenset(
    {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "AZURE_OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "DEEPSEEK_API_KEY",
        "MISTRAL_API_KEY",
        "COHERE_API_KEY",
        "XAI_API_KEY",
        "GROQ_API_KEY",
        "TOGETHER_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GITLAB_TOKEN",
        "NPM_TOKEN",
        "PYPI_TOKEN",
        "TOBI_PAIRING_TOKEN",
        "TOBI_AUTH_TOKEN",
        "SSH_AUTH_SOCK",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
    }
)

SENSITIVE_ENV_PREFIXES: tuple[str, ...] = (
    "AWS_",
    "OPENAI_",
    "ANTHROPIC_",
    "GEMINI_",
    "AZURE_OPENAI_",
    "GITHUB_",
    "GH_",
    "TOBI_SECRET_",
)


def is_sensitive_env_var(name: str) -> bool:
    """Return ``True`` if ``name`` matches a known provider/cloud credential variable."""
    upper = name.upper()
    if upper in SENSITIVE_ENV_VARS:
        return True
    return any(upper.startswith(prefix) for prefix in SENSITIVE_ENV_PREFIXES)


def scrub_host_env(
    base_env: Mapping[str, str] | None = None,
    *,
    allowlist: Iterable[str] = (),
) -> dict[str, str]:
    """Return a copy of ``base_env`` (or ``os.environ``) with host secrets stripped."""
    src = os.environ if base_env is None else base_env
    allowed = {k.upper() for k in allowlist}
    cleaned: dict[str, str] = {}
    for key, val in src.items():
        if key.upper() in allowed or not is_sensitive_env_var(key):
            cleaned[key] = val
    return cleaned


class PluginSecretStore:
    """Manages per-plugin allowlisted secrets in ``~/.tobi/credentials.json``."""

    def __init__(self, creds_path: Path | None = None) -> None:
        self._explicit_path = creds_path

    @property
    def path(self) -> Path:
        """Return the resolved path to ``credentials.json``."""
        return self._explicit_path if self._explicit_path is not None else credentials_path()

    def _read_raw(self) -> dict[str, Any]:
        p = self.path
        if not p.exists():
            return {}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_raw(self, data: dict[str, Any]) -> Path:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        tmp_path = p.parent / f".{p.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(tmp_path, flags, 0o600)
        fd_closed = False
        try:
            if os.name == "posix" and hasattr(os, "fchmod"):
                with contextlib.suppress(OSError):
                    os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd_closed = True
                fh.write(payload)
            os.replace(tmp_path, p)
        except BaseException:
            if not fd_closed:
                with contextlib.suppress(OSError):
                    os.close(fd)
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
            raise
        if os.name == "posix":
            with contextlib.suppress(OSError):
                os.chmod(p, 0o600)
        return p

    def _read_plugins_bucket(self, raw: dict[str, Any]) -> dict[str, dict[str, str]]:
        plugins = raw.get("plugins")
        if not isinstance(plugins, dict):
            return {}
        out: dict[str, dict[str, str]] = {}
        for pid, kv in plugins.items():
            if isinstance(pid, str) and isinstance(kv, dict):
                out[pid] = {
                    str(k): str(v)
                    for k, v in kv.items()
                    if isinstance(k, str) and isinstance(v, str) and v
                }
        return out

    def set_secrets(
        self,
        plugin_id: str,
        secrets: Mapping[str, str],
        *,
        declared_keys: Iterable[str] | None = None,
    ) -> list[str]:
        """Store secret values for ``plugin_id`` (write-only; returns updated keys only)."""
        if not isinstance(secrets, Mapping):
            raise RpcError(INVALID_PARAMS, "secrets must be a JSON object")

        allowed = set(declared_keys) if declared_keys is not None else None
        updated: list[str] = []
        raw = self._read_raw()
        plugins_map = self._read_plugins_bucket(raw)
        bucket = dict(plugins_map.get(plugin_id, {}))

        for key, val in secrets.items():
            if not isinstance(key, str) or not key:
                raise RpcError(INVALID_PARAMS, f"Invalid secret key: {key!r}")
            if allowed is not None and key not in allowed:
                raise RpcError(
                    PLUGIN_PERMISSION_DENIED,
                    f"Secret {key!r} is not declared in [secrets] for plugin {plugin_id!r}",
                    {"plugin_id": plugin_id, "key": key},
                )
            if not isinstance(val, str):
                raise RpcError(INVALID_PARAMS, f"Secret value for {key!r} must be a string")
            if val:
                bucket[key] = val
            else:
                bucket.pop(key, None)
            updated.append(key)

        if bucket:
            plugins_map[plugin_id] = bucket
        else:
            plugins_map.pop(plugin_id, None)
        raw["plugins"] = plugins_map
        self._write_raw(raw)
        return updated

    def delete_secrets(self, plugin_id: str, keys: Iterable[str]) -> list[str]:
        """Remove specified secret keys for ``plugin_id``."""
        raw = self._read_raw()
        plugins_map = self._read_plugins_bucket(raw)
        bucket = dict(plugins_map.get(plugin_id, {}))
        removed: list[str] = []
        for key in keys:
            if key in bucket:
                bucket.pop(key, None)
                removed.append(key)
        if bucket:
            plugins_map[plugin_id] = bucket
        else:
            plugins_map.pop(plugin_id, None)
        raw["plugins"] = plugins_map
        self._write_raw(raw)
        return removed

    def delete_all(self, plugin_id: str) -> bool:
        """Delete all stored secrets for ``plugin_id`` (used on uninstall)."""
        raw = self._read_raw()
        plugins_map = self._read_plugins_bucket(raw)
        if plugin_id not in plugins_map:
            return False
        plugins_map.pop(plugin_id, None)
        raw["plugins"] = plugins_map
        self._write_raw(raw)
        return True

    def status(
        self,
        plugin_id: str,
        declared_secrets: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return write-only configuration status without ever returning secret values."""
        raw = self._read_raw()
        plugins_map = self._read_plugins_bucket(raw)
        stored = plugins_map.get(plugin_id, {})
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()

        if declared_secrets:
            for key, decl in declared_secrets.items():
                seen.add(key)
                if isinstance(decl, dict):
                    required = bool(decl.get("required", False))
                    title = str(decl.get("title", ""))
                else:
                    required = bool(getattr(decl, "required", False))
                    title = str(getattr(decl, "title", ""))
                entries.append(
                    {
                        "key": key,
                        "configured": bool(stored.get(key)),
                        "required": required,
                        "title": title,
                    }
                )

        for key in sorted(stored.keys()):
            if key not in seen:
                entries.append(
                    {
                        "key": key,
                        "configured": True,
                        "required": False,
                        "title": "",
                    }
                )

        return {"plugin_id": plugin_id, "keys": entries}

    def get_allowlisted_secrets(
        self, plugin_id: str, declared_keys: Iterable[str]
    ) -> dict[str, str]:
        """Internal host-side lookup returning only declared allowlisted secrets."""
        raw = self._read_raw()
        plugins_map = self._read_plugins_bucket(raw)
        stored = plugins_map.get(plugin_id, {})
        allowed = set(declared_keys)
        return {k: v for k, v in stored.items() if k in allowed and v}


__all__ = [
    "SENSITIVE_ENV_VARS",
    "SENSITIVE_ENV_PREFIXES",
    "is_sensitive_env_var",
    "scrub_host_env",
    "PluginSecretStore",
]
