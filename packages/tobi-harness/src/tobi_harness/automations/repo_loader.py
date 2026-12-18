"""Repository-shared ``.tobi/automations/*.toml`` scanner & SHA-256 trust pinning
(``docs/AUTOMATIONS.md`` §2.3).
"""

from __future__ import annotations

import hashlib
import os
import tomllib
from pathlib import Path
from typing import Any

from tobi_core.types import SandboxPolicy

from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from ..stores.session_store import SessionStore
from .models import AutomationDefinition, AutomationRecord, TrustState

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

SANDBOX_POLICY_RANK: dict[str, int] = {
    "read-only": 0,
    "workspace-write": 1,
    "danger-full-access": 2,
}


def min_restrictive_sandbox_policy(
    requested: str,
    granted: str | None,
) -> SandboxPolicy:
    """Return the more restrictive of ``requested`` and ``granted`` sandbox policies.

    Ordering: ``read-only`` < ``workspace-write`` < ``danger-full-access``.
    Unknown policy values fail closed to ``read-only``.
    """
    req_rank = SANDBOX_POLICY_RANK.get(str(requested or "").strip(), 0)
    if granted is None or not str(granted).strip():
        grant_rank = req_rank
    else:
        grant_rank = SANDBOX_POLICY_RANK.get(str(granted).strip(), 0)
    eff_rank = min(req_rank, grant_rank)
    if eff_rank == 2:
        return "danger-full-access"
    if eff_rank == 1:
        return "workspace-write"
    return "read-only"


def validate_repo_definition(defn: AutomationDefinition) -> None:
    """Enforce mandatory isolated worktree for mutating repo-shared automations."""
    if defn.execution.sandbox_policy != "read-only" and defn.execution.worktree_isolation == "none":
        raise RpcError(
            PLUGIN_PERMISSION_DENIED,
            f"Repo automation {defn.id!r} with sandbox_policy={defn.execution.sandbox_policy!r} "
            "cannot set worktree_isolation='none'",
            {
                "automation_id": defn.id,
                "sandbox_policy": defn.execution.sandbox_policy,
                "worktree_isolation": defn.execution.worktree_isolation,
            },
        )


def parse_automation_toml_bytes(
    raw_bytes: bytes,
    *,
    default_id: str = "",
    strict_repo_policy: bool = True,
) -> tuple[AutomationDefinition, str]:
    """Parse ``.tobi/automations/*.toml`` bytes and return ``(definition, sha256)``."""
    sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        parsed = tomllib.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise RpcError(INVALID_PARAMS, f"Invalid automation TOML: {exc}") from None

    if not isinstance(parsed, dict):
        raise RpcError(INVALID_PARAMS, "Automation TOML root must be a table")

    auto_sec = parsed.get("automation") if isinstance(parsed.get("automation"), dict) else parsed
    payload: dict[str, Any] = {
        "id": str(auto_sec.get("id") or default_id).strip(),
        "name": str(auto_sec.get("name") or auto_sec.get("id") or default_id).strip(),
        "description": str(auto_sec.get("description") or ""),
        "icon": str(auto_sec.get("icon") or "bolt"),
        "prompt": str(auto_sec.get("prompt") or ""),
        "tags": list(auto_sec.get("tags") or []),
    }
    for sec in ("trigger", "execution", "guardrails", "delivery"):
        if isinstance(parsed.get(sec), dict):
            payload[sec] = parsed[sec]

    try:
        defn = AutomationDefinition.model_validate(payload)
    except Exception as exc:  # noqa: BLE001
        raise RpcError(INVALID_PARAMS, f"Invalid automation definition: {exc}") from None

    if strict_repo_policy:
        validate_repo_definition(defn)
    return defn, sha


def compute_trust_diff(
    prev_defn: dict[str, Any] | None, cur_defn: dict[str, Any]
) -> dict[str, Any]:
    """Compute a field-level diff between previously trusted and current definitions."""
    if not prev_defn:
        return {"changed_fields": ["initial"], "changes": {}}
    changes: dict[str, dict[str, Any]] = {}
    for top_key in ("name", "description", "prompt", "tags"):
        old_v = prev_defn.get(top_key)
        new_v = cur_defn.get(top_key)
        if old_v != new_v:
            changes[top_key] = {"old": old_v, "new": new_v}
    for sec in ("trigger", "execution", "guardrails", "delivery"):
        old_s = prev_defn.get(sec) or {}
        new_s = cur_defn.get(sec) or {}
        if not isinstance(old_s, dict) or not isinstance(new_s, dict):
            if old_s != new_s:
                changes[sec] = {"old": old_s, "new": new_s}
            continue
        for k in sorted(set(old_s.keys()) | set(new_s.keys())):
            if old_s.get(k) != new_s.get(k):
                changes[f"{sec}.{k}"] = {"old": old_s.get(k), "new": new_s.get(k)}
    return {"changed_fields": sorted(changes.keys()), "changes": changes}


# Keyed by resolved file path -> (mtime_ns, size, sha256, definition, validation_error)
_REPO_TOML_CACHE: dict[str, tuple[int, int, str, AutomationDefinition, str | None]] = {}


def scan_repo_automations(
    workspace_root: str,
    store: SessionStore,
) -> list[AutomationRecord]:
    """Discover and classify ``<workspace_root>/.tobi/automations/*.toml``."""
    ws = str(Path(workspace_root).resolve())
    auto_dir = Path(ws) / ".tobi" / "automations"
    if not auto_dir.is_dir():
        return []

    toml_entries: list[os.DirEntry[str]] = []
    try:
        with os.scandir(auto_dir) as it:
            for ent in it:
                if ent.name.endswith(".toml") and ent.is_file():
                    toml_entries.append(ent)
    except OSError:
        return []
    toml_entries.sort(key=lambda e: e.name.lower())

    records: list[AutomationRecord] = []
    for ent in toml_entries:
        rel_path = f".tobi/automations/{ent.name}"
        try:
            st = ent.stat()
            cache_key = ent.path
            cached = _REPO_TOML_CACHE.get(cache_key)
            if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                file_sha = cached[2]
                defn = cached[3].model_copy(deep=True)
                validation_error = cached[4]
            else:
                with open(ent.path, "rb") as fh:
                    raw_bytes = fh.read()
                file_sha = hashlib.sha256(raw_bytes).hexdigest()
                validation_error = None
                stem = ent.name[:-5]
                try:
                    defn, _ = parse_automation_toml_bytes(
                        raw_bytes, default_id=stem, strict_repo_policy=False
                    )
                    try:
                        validate_repo_definition(defn)
                    except RpcError as exc:
                        validation_error = exc.message
                except RpcError as exc:
                    validation_error = exc.message
                    defn = AutomationDefinition(
                        id=stem if stem else "invalid",
                        name=stem,
                        prompt="",
                    )
                if len(_REPO_TOML_CACHE) > 512:
                    _REPO_TOML_CACHE.clear()
                _REPO_TOML_CACHE[cache_key] = (
                    st.st_mtime_ns,
                    st.st_size,
                    file_sha,
                    defn,
                    validation_error,
                )
                defn = defn.model_copy(deep=True)
        except OSError:
            continue

        trust_row = store.get_automation_trust(ws, rel_path=rel_path)
        trust_diff: dict[str, Any] | None = None
        if trust_row is None:
            trust_state: TrustState = "untrusted"
            enabled = False
        elif trust_row["trusted_sha256"] != file_sha:
            trust_state = "stale"
            enabled = False
            trust_diff = compute_trust_diff(trust_row.get("previous_definition"), defn.model_dump())
        else:
            trust_state = "trusted"
            enabled = bool(trust_row.get("enabled", True)) and validation_error is None
            granted_policy = trust_row.get("granted_policy")
            if granted_policy:
                defn.execution.sandbox_policy = min_restrictive_sandbox_policy(
                    defn.execution.sandbox_policy, str(granted_policy)
                )

        records.append(
            AutomationRecord(
                id=defn.id,
                workspace_root=ws,
                source="repo",
                rel_path=rel_path,
                sha256=file_sha,
                trust_state=trust_state,
                validation_error=validation_error,
                definition=defn,
                enabled=enabled,
                trust_diff=trust_diff,
            )
        )
    return records


__all__ = [
    "SANDBOX_POLICY_RANK",
    "compute_trust_diff",
    "min_restrictive_sandbox_policy",
    "parse_automation_toml_bytes",
    "scan_repo_automations",
    "validate_repo_definition",
]
