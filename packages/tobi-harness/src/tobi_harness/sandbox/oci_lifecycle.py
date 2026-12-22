"""Session-lifecycle helpers for ``sandbox-oci``.

Keeps ``oci_backend.py`` focused on session orchestration while centralizing:

* pinned per-thread sandbox configuration (prevents silent reconnect drift);
* remote-SSH host-bind detection;
* confirmed-ownership cleanup for temporary fork workspaces, per-instance
  tier-2 scope volumes, and relay volumes.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import oci_build, oci_scale


def normalize_optional(value: Any) -> str | None:
    """Normalize an optional string-ish metadata value for comparison."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def runtime_is_ssh(runtime: Any) -> bool:
    """Return ``True`` when the runtime targets a remote daemon over SSH."""
    if runtime is None:
        return False
    fn = getattr(oci_scale, "is_remote_ssh_runtime", None)
    if callable(fn):
        try:
            return bool(fn(runtime))
        except Exception:  # noqa: BLE001
            pass
    if isinstance(runtime, Mapping):
        if str(runtime.get("mode") or "").strip().lower() == "ssh":
            return True
        return runtime.get("ssh_target") is not None
    if str(getattr(runtime, "mode", "") or "").strip().lower() == "ssh":
        return True
    if getattr(runtime, "ssh_target", None) is not None:
        return True
    host = str(getattr(runtime, "docker_host", "") or "").strip().lower()
    return host.startswith("ssh://")


def runtime_error_data(runtime: Any) -> dict[str, Any]:
    """Build a JSON-safe runtime descriptor for RPC error payloads."""
    if runtime is None:
        return {}
    if isinstance(runtime, Mapping):
        return {str(k): _json_scalar(v) for k, v in runtime.items()}
    fn = getattr(runtime, "to_dict", None)
    if callable(fn):
        try:
            data = fn()
            if isinstance(data, Mapping):
                return dict(data)
        except Exception:  # noqa: BLE001
            pass
    out: dict[str, Any] = {}
    for key in (
        "available",
        "engine",
        "version",
        "mode",
        "ssh_target",
        "docker_host",
        "reason",
    ):
        if hasattr(runtime, key):
            out[key] = _json_scalar(getattr(runtime, key))
    return out


def _json_scalar(value: Any) -> Any:
    if isinstance(value, (bool, int, float, str, type(None))):
        return value
    url = getattr(value, "url", None)
    return str(url if url is not None else value)


def is_host_mount_source(src: Any) -> bool:
    """Heuristic matching an OCI helper mount source that is a local host path."""
    text = str(src or "")
    if not text:
        return True
    if text.startswith(("/", "\\", "~", ".")):
        return True
    if len(text) >= 2 and text[0].isalpha() and text[1] == ":":
        return True
    return "/" in text or "\\" in text


def mounts_include_host_path(
    mounts: Sequence[tuple[str, str, bool]] | None,
) -> bool:
    for mount in mounts or ():
        if not mount:
            continue
        if is_host_mount_source(mount[0]):
            return True
    return False


def contract_digest(contract: Any) -> str | None:
    """Stable digest of the env contract (delegates to ``oci_scale`` when present)."""
    fn = getattr(oci_scale, "contract_digest", None)
    if callable(fn):
        try:
            return fn(contract)
        except Exception:  # noqa: BLE001
            pass
    if contract is None:
        return None
    try:
        payload = contract.model_dump(mode="json")
    except Exception:  # noqa: BLE001
        payload = {}
    blob = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def artifact_roots(contract: Any) -> list[str]:
    """Declared artifact roots for a contract (``[]`` when absent)."""
    if contract is None:
        return []
    fn = getattr(oci_scale, "artifact_roots", None)
    if callable(fn):
        try:
            return list(fn(contract))
        except Exception:  # noqa: BLE001
            pass
    return []


def resolve_git_head(workspace_root: str | os.PathLike[str]) -> str | None:
    """Resolve the workspace Git HEAD (delegates to ``oci_scale``)."""
    fn = getattr(oci_scale, "resolve_git_head", None)
    if callable(fn):
        try:
            return fn(workspace_root)
        except Exception:  # noqa: BLE001
            return None
    return None


class SessionPinStore:
    """Thread-safe JSON store of pinned per-thread session configuration."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)
        self.path = self.root / "session_pins.json"
        self._lock = threading.RLock()

    def _read_unlocked(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if isinstance(data, Mapping) and "sessions" in data:
            data = data.get("sessions")
        if not isinstance(data, Mapping):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for key, value in data.items():
            if isinstance(value, Mapping):
                out[str(key)] = dict(value)
        return out

    def _write_unlocked(self, entries: Mapping[str, Mapping[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(
                {
                    "version": 1,
                    "sessions": {str(k): dict(v) for k, v in entries.items()},
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def get(self, thread_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._read_unlocked().get(str(thread_id))
            return dict(entry) if entry is not None else None

    def put(self, thread_id: str, record: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(record)
        with self._lock:
            entries = self._read_unlocked()
            entries[str(thread_id)] = data
            self._write_unlocked(entries)
        return data

    def remove(self, thread_id: str) -> dict[str, Any] | None:
        with self._lock:
            entries = self._read_unlocked()
            removed = entries.pop(str(thread_id), None)
            if removed is not None:
                self._write_unlocked(entries)
            return removed


def path_is_within(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def safe_cleanup_fork_path(
    mode: str,
    source_root: str,
    created_path: str | None,
    fork_root: str | os.PathLike[str],
) -> bool:
    """Remove a fork workspace only when it is confirmed temporary and ours."""
    if not created_path or mode not in {"worktree", "git_clone"}:
        return False
    raw_candidate = Path(str(created_path)).expanduser()
    if raw_candidate.is_symlink():
        return False
    try:
        root = Path(fork_root).expanduser().resolve()
        candidate = raw_candidate.resolve(strict=False)
        src = Path(source_root).expanduser().resolve()
    except OSError:
        return False
    if candidate == root or not path_is_within(root, candidate):
        return False
    if candidate == src or path_is_within(candidate, src):
        return False
    if not candidate.name.startswith(f"{mode}-"):
        return False
    try:
        oci_scale.cleanup_fork_workspace(mode, str(src), str(candidate))
    except Exception:  # noqa: BLE001
        return False
    return True


def volume_labels(executor: Any, volume: str) -> dict[str, str] | None:
    try:
        info = oci_build.inspect_volume(executor, volume)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(info, Mapping):
        return None
    labels = info.get("labels")
    if isinstance(labels, Mapping):
        return {str(k): str(v) for k, v in labels.items()}
    return None


def remove_volume_confirmed(
    executor: Any,
    volume: str,
    *,
    role: str,
    workspace_slug: str,
    required_labels: Mapping[str, str] | None = None,
) -> bool:
    """Remove a managed volume only when its labels confirm expected ownership."""
    labels = volume_labels(executor, volume)
    if labels is None:
        return False
    if labels.get(oci_build.MANAGED_LABEL) != "true":
        return False
    if labels.get(oci_build.ROLE_LABEL) != role:
        return False
    if labels.get(oci_build.WORKSPACE_LABEL) != workspace_slug:
        return False
    for key, value in (required_labels or {}).items():
        if labels.get(str(key)) != str(value):
            return False
    fn = getattr(oci_scale, "remove_volume", None)
    if callable(fn):
        try:
            return bool(fn(executor, volume))
        except Exception:  # noqa: BLE001
            return False
    try:
        proc = executor.run(["volume", "rm", volume], timeout=oci_build.DEFAULT_GC_TIMEOUT_S)
    except Exception:  # noqa: BLE001
        return False
    return int(getattr(proc, "returncode", 1)) == 0


__all__ = [
    "SessionPinStore",
    "artifact_roots",
    "contract_digest",
    "is_host_mount_source",
    "mounts_include_host_path",
    "normalize_optional",
    "path_is_within",
    "remove_volume_confirmed",
    "resolve_git_head",
    "runtime_error_data",
    "runtime_is_ssh",
    "safe_cleanup_fork_path",
    "volume_labels",
]
