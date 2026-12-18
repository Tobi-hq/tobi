"""SQLite SessionStore schema DDL and row normalization helpers."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    thread_id TEXT PRIMARY KEY,
    workspace_root TEXT NOT NULL,
    title TEXT,
    provider TEXT,
    model TEXT,
    provider_protocol TEXT,
    profile TEXT,
    billing_mode TEXT,
    sandbox_backend TEXT DEFAULT 'local-os',
    sandbox_config TEXT,
    sandbox_policy TEXT,
    approval_policy TEXT,
    frozen_toolset_digest TEXT,
    static_prefix TEXT,
    horizon_step INTEGER DEFAULT 0,
    head_seq INTEGER DEFAULT 0,
    parent_thread_id TEXT,
    active_turn_id TEXT,
    automation_id TEXT,
    run_id TEXT,
    project_id TEXT,
    additional_roots TEXT,
    reasoning_effort TEXT,
    plan_mode INTEGER DEFAULT 0,
    goal_mode INTEGER DEFAULT 0,
    llm_auto_approve INTEGER DEFAULT 0,
    created_at REAL,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    folders_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    turn_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    status TEXT NOT NULL,
    checkpoint_ref TEXT,
    prompt TEXT,
    seq_start INTEGER DEFAULT 0,
    seq_end INTEGER DEFAULT 0,
    owner_pid INTEGER,
    created_at REAL,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS events (
    thread_id TEXT NOT NULL,
    seq_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts REAL NOT NULL,
    PRIMARY KEY (thread_id, seq_id)
);

CREATE TABLE IF NOT EXISTS pending_approvals (
    approval_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    turn_id TEXT,
    step INTEGER,
    tool_name TEXT,
    reason TEXT,
    command_preview TEXT,
    suggested_prefix TEXT,
    affected_paths TEXT,
    llm_verdict TEXT,
    llm_summary TEXT,
    llm_risk_reason TEXT,
    llm_model TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    decision TEXT,
    created_at TEXT,
    resolved_at TEXT,
    resolved_by_client_id TEXT
);

CREATE TABLE IF NOT EXISTS automations (
    id TEXT PRIMARY KEY,
    workspace_root TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'user',
    name TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at TEXT,
    last_run_at TEXT,
    daily_cost_usd REAL DEFAULT 0.0,
    daily_cost_date TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automation_trust (
    workspace_root TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    automation_id TEXT NOT NULL,
    trusted_sha256 TEXT NOT NULL,
    previous_definition_json TEXT,
    granted_policy TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    trusted_at TEXT NOT NULL,
    PRIMARY KEY (workspace_root, rel_path)
);

CREATE TABLE IF NOT EXISTS automation_runs (
    run_id TEXT PRIMARY KEY,
    automation_id TEXT NOT NULL,
    thread_id TEXT,
    workspace_root TEXT NOT NULL DEFAULT '',
    trigger_kind TEXT NOT NULL,
    dedup_key TEXT,
    status TEXT NOT NULL,
    worktree_id TEXT,
    worktree_path TEXT,
    worktree_branch TEXT,
    diff_files_json TEXT NOT NULL DEFAULT '[]',
    diff_add INTEGER NOT NULL DEFAULT 0,
    diff_del INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL,
    pricing_source TEXT,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_thread_seq ON events(thread_id, seq_id);
CREATE INDEX IF NOT EXISTS idx_turns_thread ON turns(thread_id);
CREATE INDEX IF NOT EXISTS idx_approvals_thread ON pending_approvals(thread_id, status);
CREATE INDEX IF NOT EXISTS idx_automations_ws ON automations(workspace_root, enabled);
CREATE INDEX IF NOT EXISTS idx_automation_trust_id ON automation_trust(workspace_root, automation_id);
CREATE INDEX IF NOT EXISTS idx_automation_runs_auto ON automation_runs(automation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_automation_runs_status ON automation_runs(status);
CREATE INDEX IF NOT EXISTS idx_automation_runs_dedup ON automation_runs(automation_id, dedup_key);

CREATE TABLE IF NOT EXISTS subagent_runs (
    run_id TEXT PRIMARY KEY,
    parent_thread_id TEXT NOT NULL,
    child_thread_id TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    profile TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    workspace_mode TEXT NOT NULL DEFAULT 'inherit',
    worktree_path TEXT,
    result_text TEXT DEFAULT '',
    error TEXT,
    tool_calls_count INTEGER NOT NULL DEFAULT 0,
    turns_count INTEGER NOT NULL DEFAULT 1,
    allowed_tools_json TEXT NOT NULL DEFAULT '[]',
    model TEXT,
    owner_pid INTEGER,
    started_at REAL NOT NULL,
    ended_at REAL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS swarm_messages (
    thread_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    sender TEXT NOT NULL,
    sender_thread_id TEXT,
    text TEXT NOT NULL,
    mentions_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    PRIMARY KEY (thread_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_subagent_runs_parent ON subagent_runs(parent_thread_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_subagent_runs_child ON subagent_runs(child_thread_id);
CREATE INDEX IF NOT EXISTS idx_swarm_messages_thread_seq ON swarm_messages(thread_id, seq);
"""


def _normalize_folder_key(path: str) -> str:
    raw = (path or "").strip()
    if not raw:
        return ""
    try:
        resolved = str(Path(raw).resolve())
    except OSError:
        resolved = raw
    return os.path.normcase(resolved.rstrip("\\/"))


def _normalize_project_folders(folders: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in folders or []:
        if isinstance(item, str):
            raw_path = item
            is_primary = False
            readonly = False
        elif isinstance(item, dict):
            raw_path = str(item.get("path") or "")
            is_primary = bool(item.get("is_primary", False))
            readonly = bool(item.get("readonly", False))
        else:
            continue
        clean_path = raw_path.strip()
        if not clean_path:
            continue
        try:
            clean_path = str(Path(clean_path).resolve())
        except OSError:
            pass
        key = _normalize_folder_key(clean_path)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({"path": clean_path, "is_primary": is_primary, "readonly": readonly})
    if out:
        primary_seen = False
        for f in out:
            if f["is_primary"] and not primary_seen:
                primary_seen = True
            else:
                f["is_primary"] = False
        if not primary_seen:
            out[0]["is_primary"] = True
    return out


def _normalize_extra_roots(raw: Any) -> list[str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        p = str(item or "").strip()
        if not p:
            continue
        try:
            p = str(Path(p).resolve())
        except OSError:
            pass
        k = _normalize_folder_key(p)
        if k and k not in seen:
            seen.add(k)
            out.append(p)
    return out


def _row_to_project(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        raw_folders = json.loads(d.pop("folders_json", "[]") or "[]")
    except ValueError:
        raw_folders = []
    folders = _normalize_project_folders(raw_folders)
    primary = next((f["path"] for f in folders if f.get("is_primary")), None)
    if primary is None and folders:
        primary = folders[0]["path"]
    d["folders"] = folders
    d["primary_root"] = primary
    return d


def _row_to_thread(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["additional_roots"] = _normalize_extra_roots(d.get("additional_roots"))
    d["plan_mode"] = bool(d.get("plan_mode", 0))
    d["goal_mode"] = bool(d.get("goal_mode", 0))
    d["llm_auto_approve"] = bool(d.get("llm_auto_approve", 0))
    raw_sb_backend = d.get("sandbox_backend")
    d["sandbox_backend"] = (
        str(raw_sb_backend).strip()
        if isinstance(raw_sb_backend, str) and raw_sb_backend.strip()
        else "local-os"
    )
    raw_sb_cfg = d.get("sandbox_config")
    if isinstance(raw_sb_cfg, str) and raw_sb_cfg.strip():
        try:
            parsed_cfg = json.loads(raw_sb_cfg)
            d["sandbox_config"] = parsed_cfg if isinstance(parsed_cfg, dict) else None
        except ValueError:
            d["sandbox_config"] = None
    elif isinstance(raw_sb_cfg, dict):
        d["sandbox_config"] = raw_sb_cfg
    else:
        d["sandbox_config"] = None
    return d


def _row_to_automation(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled", 1))
    try:
        d["definition"] = json.loads(d.get("definition_json") or "{}")
    except ValueError:
        d["definition"] = {}
    return d


def _row_to_trust(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled", 1))
    raw_prev = d.get("previous_definition_json")
    if isinstance(raw_prev, str) and raw_prev:
        try:
            d["previous_definition"] = json.loads(raw_prev)
        except ValueError:
            d["previous_definition"] = None
    else:
        d["previous_definition"] = None
    return d


def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["diff_files"] = json.loads(d.get("diff_files_json") or "[]")
    except ValueError:
        d["diff_files"] = []
    return d


def _row_to_approval(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["affected_paths"] = json.loads(d.get("affected_paths") or "[]")
    except ValueError:
        d["affected_paths"] = []
    return d


def _row_to_subagent_run(row: sqlite3.Row) -> dict[str, Any]:
    """Normalize a persisted ``subagent_runs`` row into the public run dict."""
    d = dict(row)
    raw_tools = d.pop("allowed_tools_json", "[]")
    try:
        parsed_tools = json.loads(raw_tools or "[]")
    except ValueError:
        parsed_tools = []
    d["allowed_tools"] = [str(t) for t in parsed_tools] if isinstance(parsed_tools, list) else []
    d["thread_id"] = d.get("parent_thread_id") or ""
    started = float(d.get("started_at") or 0.0)
    ended = d.get("ended_at")
    if ended is not None:
        d["duration_s"] = round(max(0.0, float(ended) - started), 3)
    d["accepts_messages"] = True
    return d


def _row_to_swarm_message(row: sqlite3.Row) -> dict[str, Any]:
    """Normalize a persisted ``swarm_messages`` row into the public message dict."""
    d = dict(row)
    raw_mentions = d.pop("mentions_json", "[]")
    try:
        parsed = json.loads(raw_mentions or "[]")
    except ValueError:
        parsed = []
    d["mentions"] = [str(m) for m in parsed] if isinstance(parsed, list) else []
    d["seq"] = int(d["seq"])
    return d


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")[:-6] + "Z"
