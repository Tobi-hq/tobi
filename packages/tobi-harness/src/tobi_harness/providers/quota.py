"""Passive HTTP response-header capture and normalized quota snapshot parser."""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from typing import Any

_LOCK = threading.Lock()
_LAST_HEADERS: dict[str, tuple[float, dict[str, str]]] = {}

_QUOTA_HEADER_PREFIXES = ("x-codex-", "x-ratelimit-", "anthropic-ratelimit-")
_QUOTA_HEADER_EXACT = frozenset({"retry-after"})
_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(d|h|m|s|ms)", re.IGNORECASE)


def extract_quota_headers(raw_headers: Any) -> dict[str, str]:
    """Extract normalized quota / rate-limit headers (lowercased keys) from HTTP headers."""
    if raw_headers is None:
        return {}
    items: list[tuple[Any, Any]] = []
    if hasattr(raw_headers, "items"):
        items = list(raw_headers.items())
    elif isinstance(raw_headers, (list, tuple)):
        items = [(k, v) for k, v in raw_headers if isinstance(k, str)]

    out: dict[str, str] = {}
    for raw_k, raw_v in items:
        key = str(raw_k or "").strip().lower()
        if not key:
            continue
        if key.startswith(_QUOTA_HEADER_PREFIXES) or key in _QUOTA_HEADER_EXACT:
            out[key] = str(raw_v or "").strip()
    return out


def record_provider_response_headers(provider_id: str | None, raw_headers: Any) -> None:
    """Record the latest quota/rate-limit headers observed for ``provider_id``."""
    pid = (provider_id or "").strip().lower()
    if not pid:
        return
    extracted = extract_quota_headers(raw_headers)
    if not extracted:
        return
    with _LOCK:
        _LAST_HEADERS[pid] = (time.time(), extracted)


def get_provider_response_headers(provider_id: str) -> dict[str, str]:
    """Return a copy of the latest captured quota/rate-limit headers for ``provider_id``."""
    pid = (provider_id or "").strip().lower()
    if not pid:
        return {}
    with _LOCK:
        entry = _LAST_HEADERS.get(pid)
        return dict(entry[1]) if entry is not None else {}


def _get_provider_header_entry(provider_id: str) -> tuple[float, dict[str, str]] | None:
    pid = (provider_id or "").strip().lower()
    if not pid:
        return None
    with _LOCK:
        entry = _LAST_HEADERS.get(pid)
        return (entry[0], dict(entry[1])) if entry is not None else None


def clear_provider_response_headers(provider_id: str | None = None) -> None:
    """Clear captured headers for one provider (or all providers when ``None``)."""
    with _LOCK:
        if provider_id is None:
            _LAST_HEADERS.clear()
            return
        _LAST_HEADERS.pop(provider_id.strip().lower(), None)


def _opt_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        out = float(str(val).strip())
    except ValueError:
        return None
    return out


def _parse_reset_ts(val: Any, *, now: float) -> float | None:
    if val is None:
        return None
    raw = str(val).strip()
    if not raw:
        return None
    num = _opt_float(raw)
    if num is not None:
        # Values below 1e8 are relative seconds; larger values are Unix epochs.
        return num if num >= 1e8 else (now + max(0.0, num))
    # ISO 8601 timestamp (e.g. 2026-12-17T08:00:00Z)
    if "T" in raw or ("-" in raw and ":" in raw):
        try:
            iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            return datetime.fromisoformat(iso).timestamp()
        except ValueError:
            pass
    # Compact duration strings like "1m30s", "45s", "2h5m"
    matches = _DURATION_PART_RE.findall(raw)
    if matches:
        mult = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, "d": 86400.0}
        delta = sum(float(n) * mult[u.lower()] for n, u in matches)
        return now + max(0.0, delta)
    return None


def _format_codex_window_label(slot: str, window_minutes: float | None) -> str:
    if window_minutes is not None and window_minutes > 0:
        mins = int(round(window_minutes))
        if mins == 300:
            return "5h"
        if mins == 10080:
            return "7d"
        if mins >= 1440 and mins % 1440 == 0:
            return f"{mins // 1440}d"
        if mins >= 60 and mins % 60 == 0:
            return f"{mins // 60}h"
        return f"{mins}m"
    return "5h" if slot == "primary" else "Weekly"


def parse_quota_from_headers(
    headers: dict[str, str],
    *,
    provider: str = "",
    fetched_at: float | None = None,
) -> dict[str, Any] | None:
    """Parse captured Codex or standard rate-limit headers into a normalized quota snapshot."""
    if not headers:
        return None
    low = {str(k).strip().lower(): str(v).strip() for k, v in headers.items() if str(k).strip()}
    ts = float(fetched_at if fetched_at is not None else time.time())
    windows: list[dict[str, Any]] = []

    # 1. ChatGPT Codex headers (x-codex-primary-* / x-codex-secondary-*)
    for slot in ("primary", "secondary"):
        used_pct = _opt_float(low.get(f"x-codex-{slot}-used-percent"))
        if used_pct is None:
            continue
        win_mins = _opt_float(low.get(f"x-codex-{slot}-window-minutes"))
        reset_at = _parse_reset_ts(low.get(f"x-codex-{slot}-reset-at"), now=ts)
        if reset_at is None:
            reset_after = _opt_float(low.get(f"x-codex-{slot}-reset-after-seconds"))
            if reset_after is not None:
                reset_at = ts + max(0.0, reset_after)
        clamped_used = round(max(0.0, min(100.0, used_pct)), 1)
        rem_pct = round(max(0.0, min(100.0, 100.0 - clamped_used)), 1)
        windows.append(
            {
                "label": _format_codex_window_label(slot, win_mins),
                "used_percent": clamped_used,
                "remaining_percent": rem_pct,
                "used": None,
                "limit": None,
                "unit": "%",
                "reset_at": reset_at,
                "detail": None,
            }
        )

    plan_label = (low.get("x-codex-plan-type") or "").strip() or None
    credits = (low.get("x-codex-credits-balance") or "").strip()
    note = f"Credits: {credits}" if credits else None

    # 2. Anthropic / OpenAI standard rate-limit headers (when Codex windows are absent)
    if not windows:
        candidates = (
            (
                "Tokens",
                "anthropic-ratelimit-tokens-limit",
                "anthropic-ratelimit-tokens-remaining",
                "anthropic-ratelimit-tokens-reset",
                "tokens",
            ),
            (
                "Requests",
                "anthropic-ratelimit-requests-limit",
                "anthropic-ratelimit-requests-remaining",
                "anthropic-ratelimit-requests-reset",
                "req",
            ),
            (
                "Requests",
                "x-ratelimit-limit-requests",
                "x-ratelimit-remaining-requests",
                "x-ratelimit-reset-requests",
                "req",
            ),
            (
                "Tokens",
                "x-ratelimit-limit-tokens",
                "x-ratelimit-remaining-tokens",
                "x-ratelimit-reset-tokens",
                "tokens",
            ),
        )
        seen_labels: set[str] = set()
        for label, lim_key, rem_key, reset_key, unit in candidates:
            if label in seen_labels:
                continue
            lim = _opt_float(low.get(lim_key))
            rem = _opt_float(low.get(rem_key))
            if lim is None or rem is None or lim <= 0:
                continue
            seen_labels.add(label)
            used = max(0.0, lim - rem)
            used_pct = round(max(0.0, min(100.0, (used / lim) * 100.0)), 1)
            rem_pct = round(max(0.0, min(100.0, (rem / lim) * 100.0)), 1)
            windows.append(
                {
                    "label": label,
                    "used_percent": used_pct,
                    "remaining_percent": rem_pct,
                    "used": used,
                    "limit": lim,
                    "unit": unit,
                    "reset_at": _parse_reset_ts(low.get(reset_key), now=ts),
                    "detail": None,
                }
            )

    if not windows and note is None:
        return None

    return {
        "provider_id": provider.strip(),
        "supported": True,
        "source": "response_headers",
        "plan_label": plan_label,
        "windows": windows,
        "note": note,
        "fetched_at": ts,
    }


def get_header_quota_snapshot(provider_id: str) -> dict[str, Any] | None:
    """Return a parsed header-based quota snapshot for ``provider_id``, if captured."""
    entry = _get_provider_header_entry(provider_id)
    if entry is None:
        return None
    captured_at, headers = entry
    return parse_quota_from_headers(headers, provider=provider_id.strip(), fetched_at=captured_at)


__all__ = [
    "clear_provider_response_headers",
    "extract_quota_headers",
    "get_header_quota_snapshot",
    "get_provider_response_headers",
    "parse_quota_from_headers",
    "record_provider_response_headers",
]
