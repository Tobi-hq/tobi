"""Redacted Session Flight Recorder (JSON & Markdown timeline exporter).

Exports a thread's complete diagnostic timeline from ``SessionStore`` and
``ArchiveStore`` — thread metadata, turns, chronological events, correlated
tool-call durations/statuses, folded context segments, telemetry & KV-cache hit
rates, and archived step summaries — while strictly redacting secrets (API keys,
Bearer/Authorization headers, ``TOBI_PAIRING_TOKEN``, and configured provider
credentials). Zero third-party dependencies.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..providers.store import load_config, load_credentials

REDACTED = "[REDACTED]"
TRACE_SCHEMA_VERSION = 1

_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x_api_key",
        "api_key",
        "apikey",
        "tobi_pairing_token",
        "tobi_auth_token",
        "client_secret",
        "access_token",
        "refresh_token",
        "password",
        "passwd",
        "private_key",
    }
)

_SENSITIVE_ENV_VARS = (
    "TOBI_PAIRING_TOKEN",
    "TOBI_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GITLAB_TOKEN",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
)

# Ordered pattern redactors: (regex, replacement)
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization / Proxy-Authorization headers (with or without auth scheme)
    (
        re.compile(
            r"(?i)(\b(?:proxy-)?authorization\s*[:=]\s*['\"]?(?:bearer|basic|token)\s+)"
            r"(?!\[REDACTED\])([^\s\"',;}\]]+)"
        ),
        rf"\1{REDACTED}",
    ),
    (
        re.compile(
            r"(?i)(\b(?:proxy-)?authorization\s*[:=]\s*['\"]?)"
            r"(?!(?:bearer|basic|token)\s)(?!\[REDACTED\])([^\s\"',;}\]]+)"
        ),
        rf"\1{REDACTED}",
    ),
    (
        re.compile(r"(?i)(\bx-api-key\s*[:=]\s*['\"]?)(?!\[REDACTED\])([^\s\"',;}\]]+)"),
        rf"\1{REDACTED}",
    ),
    # Explicit sensitive env/config assignments (e.g. TOBI_PAIRING_TOKEN=..., api_key=...)
    (
        re.compile(
            r"(?i)(\b(?:TOBI_PAIRING_TOKEN|TOBI_AUTH_TOKEN|OPENAI_API_KEY|ANTHROPIC_API_KEY|"
            r"GEMINI_API_KEY|GOOGLE_API_KEY|DEEPSEEK_API_KEY|OPENROUTER_API_KEY|"
            r"AZURE_OPENAI_API_KEY|GITHUB_TOKEN|GH_TOKEN|GITLAB_TOKEN|"
            r"AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|api[-_]?key|pairing[-_]?token)"
            r"\s*[:=]\s*['\"]?)(?!\[REDACTED\])([^\s\"',;}\]]+)"
        ),
        rf"\1{REDACTED}",
    ),
    # Bearer tokens appearing anywhere in text
    (
        re.compile(r"(?i)(\bBearer\s+)(?!\[REDACTED\])([A-Za-z0-9._~+/=-]{8,})"),
        rf"\1{REDACTED}",
    ),
    # OpenAI / Anthropic / DeepSeek / OpenRouter `sk-...` keys
    (
        re.compile(r"\bsk-(?:ant-|proj-|or-|live-|test-)?[A-Za-z0-9_-]{8,}\b"),
        REDACTED,
    ),
    # Google / Gemini API keys
    (
        re.compile(r"\bAIza[0-9A-Za-z_-]{16,}\b"),
        REDACTED,
    ),
    # GitHub personal / OAuth / fine-grained tokens
    (
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"),
        REDACTED,
    ),
    (
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
        REDACTED,
    ),
    # Slack bot/user/app tokens
    (
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
        REDACTED,
    ),
    # AWS access key IDs
    (
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        REDACTED,
    ),
)


def _load_trace_config(workspace_root: str | None = None) -> tuple[list[str], list[str]]:
    """Load optional ``[trace]`` ``extra_redact_patterns`` and ``extra_sensitive_env_vars``."""
    try:
        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        return [], []
    trace_tbl = cfg.get("trace")
    if not isinstance(trace_tbl, dict):
        return [], []
    raw_patterns = trace_tbl.get("extra_redact_patterns")
    patterns = (
        [str(p) for p in raw_patterns if isinstance(p, str) and p.strip()]
        if isinstance(raw_patterns, (list, tuple))
        else []
    )
    raw_envs = trace_tbl.get("extra_sensitive_env_vars")
    env_vars = (
        [str(e).strip() for e in raw_envs if isinstance(e, str) and e.strip()]
        if isinstance(raw_envs, (list, tuple))
        else []
    )
    return patterns, env_vars


def _compile_extra_patterns(
    extra_patterns: Iterable[str] = (),
    extra_env_vars: Iterable[str] = (),
) -> tuple[tuple[re.Pattern[str], str], ...]:
    compiled: list[tuple[re.Pattern[str], str]] = []
    env_names = [e.strip() for e in extra_env_vars if isinstance(e, str) and e.strip()]
    if env_names:
        alt = "|".join(re.escape(name) for name in sorted(set(env_names), key=len, reverse=True))
        try:
            compiled.append(
                (
                    re.compile(
                        rf"(?i)(\b(?:{alt})\s*[:=]\s*['\"]?)(?!\[REDACTED\])([^\s\"',;}}\]]+)"
                    ),
                    rf"\1{REDACTED}",
                )
            )
        except re.error:
            pass
    for pat in extra_patterns:
        if not isinstance(pat, str) or not pat.strip():
            continue
        try:
            compiled.append((re.compile(pat), REDACTED))
        except re.error:
            continue
    return tuple(compiled)


class SecretRedactor:
    """Deterministic pattern + exact-literal secret redactor with replacement counter."""

    def __init__(
        self,
        exact_secrets: Iterable[str] = (),
        *,
        extra_patterns: Iterable[str] = (),
        extra_env_vars: Iterable[str] = (),
    ) -> None:
        unique = sorted(
            {s for s in exact_secrets if isinstance(s, str) and len(s) >= 6},
            key=len,
            reverse=True,
        )
        self._literal_rx: re.Pattern[str] | None = (
            re.compile("|".join(re.escape(s) for s in unique)) if unique else None
        )
        self._extra_patterns = _compile_extra_patterns(extra_patterns, extra_env_vars)
        self._extra_field_names = frozenset(
            e.strip().lower() for e in extra_env_vars if isinstance(e, str) and e.strip()
        )
        self.redactions_applied: int = 0

    def redact_text(self, text: str) -> str:
        if not text:
            return text
        out = text
        if self._literal_rx is not None:
            out, count = self._literal_rx.subn(REDACTED, out)
            self.redactions_applied += count
        for rx, repl in _SECRET_PATTERNS:
            out, count = rx.subn(repl, out)
            self.redactions_applied += count
        for rx, repl in self._extra_patterns:
            out, count = rx.subn(repl, out)
            self.redactions_applied += count
        return out

    def redact_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                key_str = str(k)
                low = key_str.lower()
                if (
                    (low in _SENSITIVE_FIELD_NAMES or low in self._extra_field_names)
                    and isinstance(v, str)
                    and v
                ):
                    cleaned[key_str] = REDACTED
                    self.redactions_applied += 1
                else:
                    cleaned[key_str] = self.redact_value(v)
            return cleaned
        if isinstance(value, list):
            return [self.redact_value(item) for item in value]
        if isinstance(value, tuple):
            return [self.redact_value(item) for item in value]
        return value


def _collect_known_secrets(
    *,
    extra_secrets: Iterable[str] | None = None,
    extra_env_vars: Iterable[str] | None = None,
    include_provider_credentials: bool = True,
) -> list[str]:
    secrets: list[str] = []
    if include_provider_credentials:
        try:
            creds = load_credentials()
            secrets.extend(v for v in creds.values() if isinstance(v, str) and v)
        except Exception:  # noqa: BLE001
            pass
    env_names = list(_SENSITIVE_ENV_VARS)
    if extra_env_vars:
        env_names.extend(e for e in extra_env_vars if isinstance(e, str) and e.strip())
    for env_name in dict.fromkeys(env_names):
        val = os.environ.get(env_name)
        if val:
            secrets.append(val)
    if extra_secrets:
        secrets.extend(s for s in extra_secrets if isinstance(s, str) and s)
    return secrets


def redact_secrets(
    value: Any,
    *,
    extra_secrets: Iterable[str] | None = None,
    extra_patterns: Iterable[str] | None = None,
    extra_env_vars: Iterable[str] | None = None,
    workspace_root: str | None = None,
    include_provider_credentials: bool = True,
) -> Any:
    """Recursively redact secrets from a string or JSON-compatible structure."""
    cfg_patterns, cfg_envs = _load_trace_config(workspace_root)
    merged_patterns = [*cfg_patterns, *(extra_patterns or ())]
    merged_envs = [*cfg_envs, *(extra_env_vars or ())]
    redactor = SecretRedactor(
        _collect_known_secrets(
            extra_secrets=extra_secrets,
            extra_env_vars=merged_envs,
            include_provider_credentials=include_provider_credentials,
        ),
        extra_patterns=merged_patterns,
        extra_env_vars=merged_envs,
    )
    return redactor.redact_value(value)


def _iso_utc(ts: float | int | None) -> str | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=UTC).isoformat()
    except (OSError, OverflowError, ValueError, TypeError):
        return None


def _ms_between(start: Any, end: Any) -> int | None:
    if start is None or end is None:
        return None
    try:
        delta = float(end) - float(start)
    except (TypeError, ValueError):
        return None
    return max(0, round(delta * 1000))


def _extract_tool_calls(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Correlate ``item.started`` and ``item.completed`` tool-call events."""
    started_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    completed_by_id: dict[str, dict[str, Any]] = {}

    for ev in events:
        ev_name = ev.get("event")
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if payload.get("kind") != "tool_call":
            continue
        item_id = str(payload.get("item_id") or f"seq_{ev.get('seq_id')}")
        if ev_name == "item.started":
            if item_id not in started_by_id and item_id not in completed_by_id:
                ordered_ids.append(item_id)
            started_by_id[item_id] = ev
        elif ev_name == "item.completed":
            if item_id not in started_by_id and item_id not in completed_by_id:
                ordered_ids.append(item_id)
            completed_by_id[item_id] = ev

    calls: list[dict[str, Any]] = []
    for item_id in ordered_ids:
        start_ev = started_by_id.get(item_id)
        end_ev = completed_by_id.get(item_id)
        start_payload = (
            start_ev.get("payload")
            if start_ev and isinstance(start_ev.get("payload"), dict)
            else {}
        )
        end_payload = (
            end_ev.get("payload") if end_ev and isinstance(end_ev.get("payload"), dict) else {}
        )
        res = end_payload.get("result") if isinstance(end_payload.get("result"), dict) else {}

        tool_name = str(
            end_payload.get("tool_name")
            or start_payload.get("tool_name")
            or res.get("tool_name")
            or ""
        )
        turn_id = end_payload.get("turn_id") or start_payload.get("turn_id")
        started_ts = start_ev.get("timestamp") if start_ev else None
        completed_ts = end_ev.get("timestamp") if end_ev else None
        duration_ms = _ms_between(started_ts, completed_ts)

        if end_ev is None:
            status = str(start_payload.get("status") or "running")
            ok: bool | None = None
            exit_code: int | None = None
        else:
            raw_ok = res.get("ok")
            exit_code = int(res["exit_code"]) if res.get("exit_code") is not None else None
            if raw_ok is None and exit_code is not None:
                raw_ok = exit_code == 0
            ok = bool(raw_ok) if raw_ok is not None else True
            status = "completed" if ok else "failed"

        calls.append(
            {
                "item_id": item_id,
                "turn_id": turn_id,
                "tool_name": tool_name,
                "status": status,
                "ok": ok,
                "exit_code": exit_code,
                "started_at": _iso_utc(started_ts),
                "completed_at": _iso_utc(completed_ts),
                "duration_ms": duration_ms,
                "args": end_payload.get("args", start_payload.get("args")),
                "file_paths": list(res.get("file_paths") or []),
                "archived_step_id": end_payload.get("archived_step_id"),
                "spilled": bool(end_payload.get("spilled", False)),
                "error": res.get("error"),
            }
        )
    return calls


def _extract_folded_segments(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for ev in events:
        if ev.get("event") != "item.completed":
            continue
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if payload.get("kind") != "folded_segment":
            continue
        seg = payload.get("segment") if isinstance(payload.get("segment"), dict) else {}
        segments.append(
            {
                "seq_id": ev.get("seq_id"),
                "turn_id": payload.get("turn_id"),
                "item_id": payload.get("item_id"),
                "timestamp": _iso_utc(ev.get("timestamp")),
                "segment_id": seg.get("segment_id"),
                "goal": seg.get("goal"),
                "status": seg.get("status"),
                "folded": bool(seg.get("folded", True)),
                "summary": seg.get("summary"),
                "start_step": seg.get("start_step"),
                "end_step": seg.get("end_step"),
                "archived_steps": list(seg.get("archived_steps") or []),
                "pinned": bool(seg.get("pinned", False)),
                "raw_tokens": seg.get("raw_tokens"),
                "summary_tokens": seg.get("summary_tokens"),
            }
        )
    return segments


def _extract_telemetry(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    total_prompt = 0
    total_cached = 0
    total_uncached = 0
    total_cache_write = 0
    total_output = 0
    kv_rates: list[float] = []
    pricing_source: str | None = None
    session_cost_usd: float | None = None
    cache_saved_usd: float | None = None

    for ev in events:
        if ev.get("event") != "item.completed":
            continue
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if payload.get("kind") != "telemetry":
            continue
        tel = payload.get("telemetry") if isinstance(payload.get("telemetry"), dict) else {}
        prompt_tokens = int(tel.get("prompt_tokens") or 0)
        cached_tokens = int(tel.get("cached_tokens") or 0)
        uncached_tokens = int(tel.get("uncached_tokens") or 0)
        cache_write_tokens = int(tel.get("cache_write_tokens") or 0)
        output_tokens = int(tel.get("output_tokens") or 0)

        kv_hit = tel.get("kv_hit_rate")
        if kv_hit is None:
            kv_hit = round(cached_tokens / prompt_tokens, 4) if prompt_tokens > 0 else 0.0
        else:
            kv_hit = round(float(kv_hit), 4)

        total_prompt += prompt_tokens
        total_cached += cached_tokens
        total_uncached += uncached_tokens
        total_cache_write += cache_write_tokens
        total_output += output_tokens
        kv_rates.append(kv_hit)

        cost = tel.get("cost") if isinstance(tel.get("cost"), dict) else {}
        if cost.get("pricing_source"):
            pricing_source = str(cost["pricing_source"])
        if pricing_source == "estimated_ratio":
            session_cost_usd = None
            cache_saved_usd = None
        else:
            if cost.get("session_cost_usd") is not None:
                session_cost_usd = float(cost["session_cost_usd"])
            if cost.get("cache_saved_usd") is not None:
                cache_saved_usd = float(cost["cache_saved_usd"])

        samples.append(
            {
                "seq_id": ev.get("seq_id"),
                "turn_id": payload.get("turn_id"),
                "timestamp": _iso_utc(ev.get("timestamp")),
                "model": tel.get("model"),
                "prompt_tokens": prompt_tokens,
                "cached_tokens": cached_tokens,
                "uncached_tokens": uncached_tokens,
                "cache_write_tokens": cache_write_tokens,
                "output_tokens": output_tokens,
                "kv_hit_rate": kv_hit,
                "output_tps": tel.get("output_tps"),
                "generation_ms": tel.get("generation_ms"),
                "ttft_ms": tel.get("ttft_ms"),
                "horizon_step": tel.get("horizon_step"),
                "est_active_tokens": tel.get("est_active_tokens"),
                "context_budget": tel.get("context_budget"),
                "cost": cost,
                "cache_ttl": tel.get("cache_ttl"),
                "compaction_totals": tel.get("compaction_totals"),
            }
        )

    overall_kv = round(total_cached / total_prompt, 4) if total_prompt > 0 else 0.0
    avg_kv = round(sum(kv_rates) / len(kv_rates), 4) if kv_rates else 0.0
    totals = {
        "samples": len(samples),
        "total_prompt_tokens": total_prompt,
        "total_cached_tokens": total_cached,
        "total_uncached_tokens": total_uncached,
        "total_cache_write_tokens": total_cache_write,
        "total_output_tokens": total_output,
        "overall_kv_hit_rate": overall_kv,
        "avg_kv_hit_rate": avg_kv,
        "pricing_source": pricing_source,
        "session_cost_usd": session_cost_usd,
        "cache_saved_usd": cache_saved_usd,
    }
    return samples, totals


def _extract_archived_steps(
    archive_store: Any | None,
    thread_id: str,
    *,
    max_step_preview_chars: int,
) -> list[dict[str, Any]]:
    if archive_store is None:
        return []
    list_fn = getattr(archive_store, "list_steps", None)
    get_fn = getattr(archive_store, "get_steps", None)
    if not callable(list_fn) or not callable(get_fn):
        return []
    step_ids = list_fn(thread_id)
    if not step_ids:
        return []
    raw_steps = get_fn(thread_id, step_ids, limit_bytes=max_step_preview_chars)
    summaries: list[dict[str, Any]] = []
    for item in raw_steps:
        content = item.get("content")
        summaries.append(
            {
                "step_id": item.get("step_id"),
                "commands": list(item.get("commands") or []),
                "exit_code": item.get("exit_code"),
                "preview": content if isinstance(content, str) else "",
                "truncated": bool(item.get("truncated", False)),
                "missing": bool(item.get("missing", False)),
            }
        )
    return summaries


def build_session_trace(
    store: Any,
    archive_store: Any | None,
    thread_id: str,
    *,
    extra_secrets: Iterable[str] | None = None,
    include_provider_credentials: bool = True,
    max_step_preview_chars: int = 500,
) -> dict[str, Any]:
    """Build a structured, fully redacted flight-recorder trace dict for ``thread_id``."""
    thread_raw = store.get_thread(thread_id)
    if thread_raw is None:
        raise KeyError(f"unknown thread_id: {thread_id}")

    ws_root = thread_raw.get("workspace_root")
    ws_str = str(ws_root) if isinstance(ws_root, str) and ws_root.strip() else None
    cfg_patterns, cfg_envs = _load_trace_config(ws_str)

    redactor = SecretRedactor(
        _collect_known_secrets(
            extra_secrets=extra_secrets,
            extra_env_vars=cfg_envs,
            include_provider_credentials=include_provider_credentials,
        ),
        extra_patterns=cfg_patterns,
        extra_env_vars=cfg_envs,
    )

    raw_turns = list(store.list_turns(thread_id) or [])
    raw_events = list(store.events_since(thread_id, 0) or [])

    # Redact events first so all derived structures inherit redacted payloads.
    redacted_events: list[dict[str, Any]] = []
    turn_start_ts: dict[str, float] = {}
    turn_end_ts: dict[str, float] = {}
    for ev in raw_events:
        ev_copy = {
            "seq_id": ev.get("seq_id"),
            "event": ev.get("event"),
            "timestamp": ev.get("timestamp"),
            "timestamp_iso": _iso_utc(ev.get("timestamp")),
            "payload": redactor.redact_value(ev.get("payload", {})),
        }
        redacted_events.append(ev_copy)
        p = ev_copy["payload"]
        if isinstance(p, dict) and p.get("turn_id"):
            tid = str(p["turn_id"])
            ts = ev.get("timestamp")
            if ev.get("event") == "turn.started" and ts is not None:
                turn_start_ts[tid] = float(ts)
            elif (
                ev.get("event") in ("turn.completed", "turn.failed", "turn.cancelled")
                and ts is not None
            ):
                turn_end_ts[tid] = float(ts)

    tool_calls = _extract_tool_calls(redacted_events)
    folded_segments = _extract_folded_segments(redacted_events)
    telemetry_samples, telemetry_totals = _extract_telemetry(redacted_events)
    archived_steps = redactor.redact_value(
        _extract_archived_steps(
            archive_store,
            thread_id,
            max_step_preview_chars=max(64, int(max_step_preview_chars)),
        )
    )

    # Enrich turns with duration & tool counts
    tool_counts_by_turn: dict[str, int] = {}
    for tc in tool_calls:
        tid = str(tc.get("turn_id") or "")
        if tid:
            tool_counts_by_turn[tid] = tool_counts_by_turn.get(tid, 0) + 1

    redacted_turns: list[dict[str, Any]] = []
    for t in raw_turns:
        tid = str(t.get("turn_id") or "")
        dur_ms = _ms_between(
            turn_start_ts.get(tid, t.get("created_at")),
            turn_end_ts.get(tid, t.get("updated_at")),
        )
        t_clean = redactor.redact_value(dict(t))
        t_clean["created_at_iso"] = _iso_utc(t.get("created_at"))
        t_clean["updated_at_iso"] = _iso_utc(t.get("updated_at"))
        t_clean["duration_ms"] = dur_ms
        t_clean["tool_call_count"] = tool_counts_by_turn.get(tid, 0)
        redacted_turns.append(t_clean)

    # Clean thread metadata (avoid dumping massive static_prefix raw while keeping size & redacted preview)
    thread_meta = dict(thread_raw)
    static_prefix = thread_meta.pop("static_prefix", None)
    thread_meta = redactor.redact_value(thread_meta)
    thread_meta["static_prefix_chars"] = len(static_prefix) if isinstance(static_prefix, str) else 0
    thread_meta["created_at_iso"] = _iso_utc(thread_raw.get("created_at"))
    thread_meta["updated_at_iso"] = _iso_utc(thread_raw.get("updated_at"))

    tool_ok = sum(1 for tc in tool_calls if tc.get("ok") is True)
    tool_failed = sum(1 for tc in tool_calls if tc.get("ok") is False)
    total_tool_ms = sum(
        int(tc["duration_ms"]) for tc in tool_calls if isinstance(tc.get("duration_ms"), int)
    )

    summary = {
        "turn_count": len(redacted_turns),
        "event_count": len(redacted_events),
        "tool_call_count": len(tool_calls),
        "tool_calls_ok": tool_ok,
        "tool_calls_failed": tool_failed,
        "total_tool_duration_ms": total_tool_ms,
        "folded_segment_count": len(folded_segments),
        "archived_step_count": len(archived_steps),
        "telemetry_samples": telemetry_totals["samples"],
        "total_prompt_tokens": telemetry_totals["total_prompt_tokens"],
        "total_cached_tokens": telemetry_totals["total_cached_tokens"],
        "total_uncached_tokens": telemetry_totals["total_uncached_tokens"],
        "total_cache_write_tokens": telemetry_totals["total_cache_write_tokens"],
        "total_output_tokens": telemetry_totals["total_output_tokens"],
        "overall_kv_hit_rate": telemetry_totals["overall_kv_hit_rate"],
        "avg_kv_hit_rate": telemetry_totals["avg_kv_hit_rate"],
        "pricing_source": telemetry_totals["pricing_source"],
        "session_cost_usd": telemetry_totals["session_cost_usd"],
        "cache_saved_usd": telemetry_totals["cache_saved_usd"],
        "redactions_applied": redactor.redactions_applied,
    }

    return {
        "schema_version": TRACE_SCHEMA_VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "thread": thread_meta,
        "summary": summary,
        "turns": redacted_turns,
        "tool_calls": tool_calls,
        "folded_segments": folded_segments,
        "telemetry": {
            "totals": telemetry_totals,
            "samples": telemetry_samples,
        },
        "archived_steps": archived_steps,
        "events": redacted_events,
    }


def _md_escape(text: Any) -> str:
    s = "" if text is None else str(text)
    return s.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _render_markdown(trace: dict[str, Any]) -> str:
    thread = trace["thread"]
    summary = trace["summary"]
    turns = trace["turns"]
    tool_calls = trace["tool_calls"]
    folded = trace["folded_segments"]
    telemetry = trace["telemetry"]
    archived = trace["archived_steps"]
    events = trace["events"]

    lines: list[str] = []
    lines.append(f"# Tobi Session Trace: `{thread.get('thread_id')}`")
    lines.append("")
    lines.append(f"- **Exported At**: {trace.get('exported_at')}")
    if thread.get("title"):
        lines.append(f"- **Title**: {thread.get('title')}")
    lines.append(f"- **Workspace**: `{thread.get('workspace_root')}`")
    lines.append(
        f"- **Provider / Model**: `{thread.get('provider') or '-'}` / `{thread.get('model') or '-'}` "
        f"(`{thread.get('provider_protocol') or '-'}`)"
    )
    lines.append(
        f"- **Security**: sandbox=`{thread.get('sandbox_policy') or '-'}` "
        f"approval=`{thread.get('approval_policy') or '-'}`"
    )
    lines.append(
        f"- **Ledger State**: horizon_step=`{thread.get('horizon_step', 0)}`, "
        f"head_seq=`{thread.get('head_seq', 0)}`, "
        f"redactions_applied=`{summary.get('redactions_applied', 0)}`"
    )
    lines.append("")

    # Summary & Telemetry rollup
    lines.append("## Telemetry & KV-Cache Summary")
    lines.append("")
    cost_str = (
        f"${summary['session_cost_usd']:.6f}"
        if isinstance(summary.get("session_cost_usd"), (int, float))
        else "N/A"
    )
    saved_str = (
        f"${summary['cache_saved_usd']:.6f}"
        if isinstance(summary.get("cache_saved_usd"), (int, float))
        else "N/A"
    )
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Turns | {summary['turn_count']} |")
    lines.append(f"| Events | {summary['event_count']} |")
    lines.append(
        f"| Tool Calls | {summary['tool_call_count']} "
        f"(ok={summary['tool_calls_ok']}, failed={summary['tool_calls_failed']}, "
        f"total={summary['total_tool_duration_ms']}ms) |"
    )
    lines.append(f"| Folded Segments | {summary['folded_segment_count']} |")
    lines.append(f"| Archived Steps | {summary['archived_step_count']} |")
    lines.append(f"| Prompt Tokens | {summary['total_prompt_tokens']} |")
    lines.append(f"| Cached Tokens | {summary['total_cached_tokens']} |")
    lines.append(f"| Output Tokens | {summary['total_output_tokens']} |")
    lines.append(f"| Overall KV-Cache Hit Rate | {summary['overall_kv_hit_rate'] * 100:.2f}% |")
    lines.append(f"| Pricing Source | `{summary.get('pricing_source') or 'unknown'}` |")
    lines.append(f"| Session Cost (USD) | {cost_str} |")
    lines.append(f"| Cache Saved (USD) | {saved_str} |")
    lines.append("")

    # Turns
    lines.append("## Turns")
    lines.append("")
    if not turns:
        lines.append("_No turns recorded._")
    else:
        lines.append("| Turn ID | Status | Duration (ms) | Tools | Seq Range | Prompt |")
        lines.append("|---|---|---|---|---|---|")
        for t in turns:
            prompt_preview = _md_escape((t.get("prompt") or "")[:120])
            seq_range = f"{t.get('seq_start', 0)}..{t.get('seq_end', 0)}"
            dur = t.get("duration_ms")
            dur_s = str(dur) if dur is not None else "-"
            lines.append(
                f"| `{_md_escape(t.get('turn_id'))}` | {_md_escape(t.get('status'))} | "
                f"{dur_s} | {t.get('tool_call_count', 0)} | {seq_range} | {prompt_preview} |"
            )
    lines.append("")

    # Tool Calls
    lines.append("## Tool Calls")
    lines.append("")
    if not tool_calls:
        lines.append("_No tool calls recorded._")
    else:
        lines.append("| Tool | Turn | Status | Exit | Duration (ms) | Step | Details |")
        lines.append("|---|---|---|---|---|---|---|")
        for tc in tool_calls:
            dur_s = str(tc["duration_ms"]) if tc.get("duration_ms") is not None else "-"
            exit_s = str(tc["exit_code"]) if tc.get("exit_code") is not None else "-"
            step_s = str(tc["archived_step_id"]) if tc.get("archived_step_id") is not None else "-"
            details = tc.get("error") or ", ".join(tc.get("file_paths") or []) or "-"
            lines.append(
                f"| `{_md_escape(tc.get('tool_name'))}` | `{_md_escape(tc.get('turn_id') or '-')}` | "
                f"{_md_escape(tc.get('status'))} | {exit_s} | {dur_s} | {step_s} | "
                f"{_md_escape(str(details)[:120])} |"
            )
    lines.append("")

    # Folded Segments
    lines.append("## Folded Segments")
    lines.append("")
    if not folded:
        lines.append("_No folded segments recorded._")
    else:
        for seg in folded:
            lines.append(
                f"- **`{seg.get('segment_id')}`** (steps {seg.get('start_step')}..{seg.get('end_step')}, "
                f"tokens {seg.get('raw_tokens')} -> {seg.get('summary_tokens')}, "
                f"pinned={seg.get('pinned')}): {seg.get('goal') or ''}"
            )
            if seg.get("summary"):
                lines.append(f"  - Summary: {seg['summary']}")
    lines.append("")

    # Telemetry Samples
    samples = telemetry.get("samples") or []
    lines.append("## Telemetry Samples")
    lines.append("")
    if not samples:
        lines.append("_No telemetry samples recorded._")
    else:
        lines.append(
            "| Seq | Model | Prompt | Cached | Output | KV Hit % | TTFT (ms) | Gen (ms) | TPS |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for s in samples:
            lines.append(
                f"| {s.get('seq_id')} | `{_md_escape(s.get('model') or '-')}` | "
                f"{s.get('prompt_tokens', 0)} | {s.get('cached_tokens', 0)} | "
                f"{s.get('output_tokens', 0)} | {float(s.get('kv_hit_rate', 0.0)) * 100:.1f}% | "
                f"{s.get('ttft_ms') if s.get('ttft_ms') is not None else '-'} | "
                f"{s.get('generation_ms') if s.get('generation_ms') is not None else '-'} | "
                f"{s.get('output_tps') if s.get('output_tps') is not None else '-'} |"
            )
    lines.append("")

    # Archived Steps
    lines.append("## Archived Steps")
    lines.append("")
    if not archived:
        lines.append("_No archived steps._")
    else:
        for st in archived:
            cmds = ", ".join(str(c) for c in (st.get("commands") or []))
            lines.append(
                f"### Step {st.get('step_id')} (exit_code={st.get('exit_code')}, "
                f"truncated={st.get('truncated')})"
            )
            if cmds:
                lines.append(f"- Commands: `{cmds}`")
            preview = (st.get("preview") or "").strip()
            if preview:
                lines.append("```text")
                lines.append(preview)
                lines.append("```")
            lines.append("")

    # Events Timeline
    lines.append("## Event Timeline")
    lines.append("")
    if not events:
        lines.append("_No events recorded._")
    else:
        lines.append("| Seq | Timestamp | Event | Kind / Detail |")
        lines.append("|---|---|---|---|")
        for ev in events:
            p = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            detail = p.get("kind") or p.get("status") or p.get("title") or ""
            if p.get("tool_name"):
                detail = f"{detail}:{p['tool_name']}"
            lines.append(
                f"| {ev.get('seq_id')} | `{_md_escape(ev.get('timestamp_iso') or '-')}` | "
                f"`{_md_escape(ev.get('event'))}` | {_md_escape(detail)} |"
            )
    lines.append("")
    return "\n".join(lines)


def export_session_trace(
    store: Any,
    archive_store: Any | None,
    thread_id: str,
    *,
    format: str = "json",
    extra_secrets: Iterable[str] | None = None,
    include_provider_credentials: bool = True,
    max_step_preview_chars: int = 500,
    output_path: str | Path | None = None,
) -> str:
    """Export a redacted session flight-recorder trace in ``json`` or ``markdown`` format.

    Parameters
    ----------
    store:
        ``SessionStore`` instance containing thread, turn, and event records.
    archive_store:
        Optional ``ArchiveStore`` instance containing archived raw step files.
    thread_id:
        Identifier of the thread to export.
    format:
        ``"json"`` or ``"markdown"`` (``"md"`` alias accepted).
    extra_secrets:
        Optional additional secret literals to scrub from the output.
    include_provider_credentials:
        When True (default), also scrubs values from configured provider credentials.
    max_step_preview_chars:
        Maximum preview length included per archived step.
    output_path:
        Optional path to write the rendered trace file (UTF-8).
    """
    fmt = (format or "json").strip().lower()
    if fmt == "md":
        fmt = "markdown"
    if fmt not in ("json", "markdown"):
        raise ValueError(f"unsupported trace format: {format!r} (expected 'json' or 'markdown')")

    trace = build_session_trace(
        store,
        archive_store,
        thread_id,
        extra_secrets=extra_secrets,
        include_provider_credentials=include_provider_credentials,
        max_step_preview_chars=max_step_preview_chars,
    )

    if fmt == "json":
        rendered = json.dumps(trace, indent=2, ensure_ascii=False) + "\n"
    else:
        rendered = _render_markdown(trace)

    # Final defense-in-depth pass over the serialized output.
    ws_root = trace["thread"].get("workspace_root")
    ws_str = str(ws_root) if isinstance(ws_root, str) and ws_root.strip() else None
    cfg_patterns, cfg_envs = _load_trace_config(ws_str)
    final_redactor = SecretRedactor(
        _collect_known_secrets(
            extra_secrets=extra_secrets,
            extra_env_vars=cfg_envs,
            include_provider_credentials=include_provider_credentials,
        ),
        extra_patterns=cfg_patterns,
        extra_env_vars=cfg_envs,
    )
    rendered = final_redactor.redact_text(rendered)

    if output_path is not None:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rendered, encoding="utf-8")

    return rendered


__all__ = [
    "REDACTED",
    "TRACE_SCHEMA_VERSION",
    "SecretRedactor",
    "build_session_trace",
    "export_session_trace",
    "redact_secrets",
]
