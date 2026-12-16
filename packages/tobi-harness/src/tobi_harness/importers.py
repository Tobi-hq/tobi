"""Read-only scanner and safe importer for external coding agent configurations.

Discovers user-level MCP servers and ``SKILL.md`` skills from Claude Code
(``~/.claude.json``, ``~/.claude/settings.json``, ``~/.claude/skills/``) and
Codex (``~/.codex/config.toml``, ``~/.codex/skills/``) without modifying source
files, redacts environment secret values during scanning, and imports selected
entries into ``~/.tobi/config.toml`` and ``~/.tobi/skills/``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import paths
from .providers.store import dumps_toml, read_toml_file
from .runtime.lazy_context import _extract_skill_desc

_VALID_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_VALID_TRANSPORTS = frozenset({"stdio", "http", "sse"})
_SKIP_COPY_NAMES = frozenset({".git", "__pycache__", ".DS_Store"})

SOURCE_LABELS: dict[str, str] = {
    "claude_code": "Claude Code",
    "codex": "Codex",
}


def _resolved_tobi_home(tobi_home_dir: Path | None) -> Path:
    return tobi_home_dir if tobi_home_dir is not None else paths.tobi_home()


def _resolved_user_home(home_dir: Path | None) -> Path:
    return home_dir if home_dir is not None else Path.home()


def _read_json_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_toml_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _normalize_transport(raw: dict[str, Any]) -> str | None:
    explicit = str(raw.get("transport") or raw.get("type") or "").strip().lower()
    if explicit in _VALID_TRANSPORTS:
        return explicit
    if isinstance(raw.get("url"), str) and raw["url"].strip():
        return "http"
    if isinstance(raw.get("command"), str) and raw["command"].strip():
        return "stdio"
    return None


def _normalize_mcp_entry(
    source: str,
    name: str,
    raw: dict[str, Any],
    origin_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return ``(public_summary, raw_entry_for_toml)`` or ``None`` if invalid."""
    clean_name = str(name or "").strip()
    if not clean_name or not _VALID_NAME_RE.match(clean_name):
        return None
    transport = _normalize_transport(raw)
    if transport is None:
        return None

    toml_entry: dict[str, Any] = {
        "transport": transport,
        "enabled": bool(raw.get("enabled", True)) if "enabled" in raw else True,
    }
    summary: dict[str, Any] = {
        "id": f"{source}:mcp:{clean_name}",
        "source": source,
        "name": clean_name,
        "transport": transport,
        "origin_path": str(origin_path),
    }

    if transport == "stdio":
        cmd = str(raw.get("command") or "").strip()
        if not cmd:
            return None
        toml_entry["command"] = cmd
        summary["command"] = cmd
        raw_args = raw.get("args")
        if isinstance(raw_args, list):
            args = [str(a) for a in raw_args if a is not None]
            if args:
                toml_entry["args"] = args
                summary["args"] = args
    else:
        url = str(raw.get("url") or "").strip()
        if not url:
            return None
        toml_entry["url"] = url
        summary["url"] = url

    raw_env = raw.get("env")
    env_dict: dict[str, str] = {}
    if isinstance(raw_env, dict):
        env_dict = {str(k): str(v) for k, v in raw_env.items() if str(k).strip()}
    if env_dict:
        toml_entry["env"] = env_dict

    raw_headers = raw.get("headers")
    if isinstance(raw_headers, dict) and raw_headers:
        toml_entry["headers"] = {str(k): str(v) for k, v in raw_headers.items() if str(k).strip()}

    env_keys = sorted(env_dict.keys())
    summary["env_keys"] = env_keys
    summary["has_env_secrets"] = bool(env_keys)
    return summary, toml_entry


def _collect_claude_mcp(home: Path) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    merged: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for candidate in (home / ".claude" / "settings.json", home / ".claude.json"):
        data = _read_json_file(candidate)
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            continue
        for name, raw in servers.items():
            if not isinstance(raw, dict):
                continue
            norm = _normalize_mcp_entry("claude_code", str(name), raw, candidate)
            if norm is not None:
                merged[norm[0]["name"]] = norm
    return list(merged.values())


def _collect_codex_mcp(home: Path) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    cfg_path = home / ".codex" / "config.toml"
    data = _read_toml_safe(cfg_path)
    servers = data.get("mcp_servers")
    if not isinstance(servers, dict):
        return []
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for name, raw in servers.items():
        if not isinstance(raw, dict):
            continue
        norm = _normalize_mcp_entry("codex", str(name), raw, cfg_path)
        if norm is not None:
            out.append(norm)
    return out


def _collect_dir_skills(source: str, skills_root: Path) -> list[tuple[dict[str, Any], Path]]:
    if not skills_root.is_dir():
        return []
    out: list[tuple[dict[str, Any], Path]] = []
    for entry in sorted(skills_root.iterdir()):
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        if not _VALID_NAME_RE.match(entry.name):
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            continue
        summary = {
            "id": f"{source}:skill:{entry.name}",
            "source": source,
            "name": entry.name,
            "description": _extract_skill_desc(skill_md) or f"{SOURCE_LABELS[source]} skill",
            "origin_path": str(entry),
        }
        out.append((summary, entry))
    return out


def _collect_all(
    home: Path,
) -> tuple[
    list[dict[str, Any]],
    list[tuple[dict[str, Any], dict[str, Any]]],
    list[tuple[dict[str, Any], Path]],
]:
    claude_mcp = _collect_claude_mcp(home)
    claude_skills = _collect_dir_skills("claude_code", home / ".claude" / "skills")
    codex_mcp = _collect_codex_mcp(home)
    codex_skills = _collect_dir_skills("codex", home / ".codex" / "skills")

    sources = [
        {
            "id": "claude_code",
            "label": SOURCE_LABELS["claude_code"],
            "detected": bool(claude_mcp or claude_skills),
            "mcp_count": len(claude_mcp),
            "skill_count": len(claude_skills),
        },
        {
            "id": "codex",
            "label": SOURCE_LABELS["codex"],
            "detected": bool(codex_mcp or codex_skills),
            "mcp_count": len(codex_mcp),
            "skill_count": len(codex_skills),
        },
    ]
    return sources, [*claude_mcp, *codex_mcp], [*claude_skills, *codex_skills]


def _existing_tobi_mcp_names(tobi_home: Path) -> set[str]:
    cfg = read_toml_file(tobi_home / "config.toml")
    mcp = cfg.get("mcp")
    if not isinstance(mcp, dict):
        return set()
    return {str(k) for k in mcp.keys()}


def _existing_tobi_skill_names(tobi_home: Path) -> set[str]:
    skills_dir = tobi_home / "skills"
    if not skills_dir.is_dir():
        return set()
    return {
        entry.name
        for entry in skills_dir.iterdir()
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    }


def scan_external_configs(
    *,
    home_dir: Path | None = None,
    tobi_home_dir: Path | None = None,
) -> dict[str, Any]:
    """Scan Claude Code and Codex user configs for importable MCPs and skills."""
    home = _resolved_user_home(home_dir)
    tobi_home = _resolved_tobi_home(tobi_home_dir)

    sources, mcp_entries, skill_entries = _collect_all(home)
    existing_mcp = _existing_tobi_mcp_names(tobi_home)
    existing_skills = _existing_tobi_skill_names(tobi_home)

    mcp_out: list[dict[str, Any]] = []
    for summary, _toml_entry in mcp_entries:
        rec = dict(summary)
        rec["already_exists"] = rec["name"] in existing_mcp
        mcp_out.append(rec)

    skills_out: list[dict[str, Any]] = []
    for summary, _skill_dir in skill_entries:
        rec = dict(summary)
        rec["already_exists"] = rec["name"] in existing_skills
        skills_out.append(rec)

    return {
        "sources": sources,
        "mcp_servers": mcp_out,
        "skills": skills_out,
    }


def _safe_copy_skill_dir(src_dir: Path, dst_dir: Path) -> None:
    """Copy a skill directory cleanly without following symlinks outside ``src_dir``."""
    src_root = src_dir.resolve()
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)

    for root_str, dirnames, filenames in os.walk(src_root, followlinks=False):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in _SKIP_COPY_NAMES and not (Path(root_str) / d).is_symlink()
        ]
        cur_src = Path(root_str)
        rel = cur_src.relative_to(src_root)
        cur_dst = dst_dir / rel
        cur_dst.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            if fname in _SKIP_COPY_NAMES:
                continue
            src_file = cur_src / fname
            if src_file.is_symlink():
                try:
                    resolved = src_file.resolve()
                    resolved.relative_to(src_root)
                except (OSError, ValueError):
                    continue
                shutil.copy2(resolved, cur_dst / fname)
            elif src_file.is_file():
                shutil.copy2(src_file, cur_dst / fname)


def apply_external_import(
    *,
    mcp_ids: Sequence[str] = (),
    skill_ids: Sequence[str] = (),
    overwrite: bool = False,
    home_dir: Path | None = None,
    tobi_home_dir: Path | None = None,
) -> dict[str, Any]:
    """Import selected Claude Code / Codex MCP servers and skills into Tobi."""
    home = _resolved_user_home(home_dir)
    tobi_home = _resolved_tobi_home(tobi_home_dir)
    _, mcp_entries, skill_entries = _collect_all(home)

    mcp_by_id = {summary["id"]: (summary, toml_entry) for summary, toml_entry in mcp_entries}
    skill_by_id = {summary["id"]: (summary, skill_dir) for summary, skill_dir in skill_entries}

    imported_mcp: list[str] = []
    skipped_mcp: list[str] = []
    imported_skills: list[str] = []
    skipped_skills: list[str] = []

    if mcp_ids:
        cfg_file = tobi_home / "config.toml"
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        cfg = read_toml_file(cfg_file)
        mcp_tbl = dict(cfg.get("mcp") or {}) if isinstance(cfg.get("mcp"), dict) else {}
        changed = False
        for mid in mcp_ids:
            pair = mcp_by_id.get(str(mid))
            if pair is None:
                continue
            summary, toml_entry = pair
            name = summary["name"]
            if name in mcp_tbl and not overwrite:
                skipped_mcp.append(name)
                continue
            mcp_tbl[name] = dict(toml_entry)
            imported_mcp.append(name)
            changed = True
        if changed:
            cfg["mcp"] = mcp_tbl
            cfg_file.write_text(dumps_toml(cfg), encoding="utf-8")

    if skill_ids:
        skills_root = tobi_home / "skills"
        skills_root.mkdir(parents=True, exist_ok=True)
        for sid in skill_ids:
            pair = skill_by_id.get(str(sid))
            if pair is None:
                continue
            summary, src_dir = pair
            name = summary["name"]
            dst_dir = skills_root / name
            if (dst_dir / "SKILL.md").is_file() and not overwrite:
                skipped_skills.append(name)
                continue
            _safe_copy_skill_dir(src_dir, dst_dir)
            imported_skills.append(name)

    return {
        "imported_mcp": imported_mcp,
        "skipped_mcp": skipped_mcp,
        "imported_skills": imported_skills,
        "skipped_skills": skipped_skills,
        "requires_new_thread": bool(imported_mcp or imported_skills),
        "apply_hint": "/reload --apply",
    }


__all__ = ["apply_external_import", "scan_external_configs"]
