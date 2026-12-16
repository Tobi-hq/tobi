"""Zero-external-dependency 5-field cron evaluator with ``zoneinfo`` and wake catch-up
(``docs/AUTOMATIONS.md`` §4.1).
"""

from __future__ import annotations

import calendar
import datetime
import hashlib
import re
import zoneinfo
from bisect import bisect_left
from dataclasses import dataclass, field
from functools import lru_cache

from ..errors import INVALID_PARAMS, RpcError

_CRON_MACROS: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_DOW_NAMES: dict[str, int] = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}

# Fallback fixed offsets used ONLY when host lacks OS/tzdata zoneinfo files (e.g.
# minimal Windows Python venvs without `tzdata` installed).
_IANA_FALLBACK_OFFSETS_MIN: dict[str, int] = {
    "utc": 0,
    "etc/utc": 0,
    "gmt": 0,
    "z": 0,
    "europe/london": 0,
    "europe/paris": 60,
    "europe/berlin": 60,
    "europe/zurich": 60,
    "asia/dubai": 240,
    "asia/kolkata": 330,
    "asia/bangkok": 420,
    "asia/singapore": 480,
    "asia/shanghai": 480,
    "asia/hong_kong": 480,
    "asia/taipei": 480,
    "asia/seoul": 540,
    "asia/tokyo": 540,
    "australia/sydney": 600,
    "america/new_york": -300,
    "america/chicago": -360,
    "america/denver": -420,
    "america/los_angeles": -480,
    "america/toronto": -300,
    "america/vancouver": -480,
}

_UTC_OFFSET_RE = re.compile(r"^(?:UTC|GMT)([+-])(\d{1,2})(?::?(\d{2}))?$", re.IGNORECASE)


@lru_cache(maxsize=64)
def _resolve_nonlocal_timezone(raw: str) -> datetime.tzinfo:
    try:
        return zoneinfo.ZoneInfo(raw)
    except (zoneinfo.ZoneInfoNotFoundError, KeyError, ValueError):
        pass

    m = _UTC_OFFSET_RE.match(raw)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hrs = int(m.group(2))
        mins = int(m.group(3) or 0)
        if hrs <= 23 and mins <= 59:
            return datetime.timezone(sign * datetime.timedelta(hours=hrs, minutes=mins))

    low = raw.lower()
    if low in _IANA_FALLBACK_OFFSETS_MIN:
        mins = _IANA_FALLBACK_OFFSETS_MIN[low]
        if mins == 0:
            return datetime.UTC
        return datetime.timezone(datetime.timedelta(minutes=mins), name=raw)

    raise RpcError(INVALID_PARAMS, f"Unknown timezone: {raw!r}", {"timezone": raw})


def resolve_timezone(tz_name: str | None) -> datetime.tzinfo:
    """Resolve an IANA timezone name (via stdlib ``zoneinfo``) or ``UTC``/``Local``."""
    raw = (tz_name or "UTC").strip()
    if not raw:
        return datetime.UTC
    if raw.lower() == "local":
        return datetime.datetime.now().astimezone().tzinfo or datetime.UTC
    return _resolve_nonlocal_timezone(raw)


def _parse_token_val(tok: str, names: dict[str, int] | None, *, is_dow: bool) -> int:
    low = tok.strip().lower()
    if names and low in names:
        return names[low]
    val = int(low)
    if is_dow and val == 7:
        return 0
    return val


def _parse_cron_field(
    expr: str,
    lo: int,
    hi: int,
    *,
    names: dict[str, int] | None = None,
    is_dow: bool = False,
) -> tuple[frozenset[int], bool]:
    """Return ``(allowed_values, is_wildcard)`` for one cron field."""
    cleaned = expr.strip()
    if cleaned == "*":
        return frozenset(range(lo, hi + 1)), True

    out: set[int] = set()
    for part in cleaned.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty cron sub-expression in {expr!r}")
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Cron step must be > 0 in {expr!r}")
        else:
            base = part

        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a_str, b_str = base.split("-", 1)
            start = _parse_token_val(a_str, names, is_dow=False)
            end = _parse_token_val(b_str, names, is_dow=False)
            if is_dow and end == 7 and start <= 7:
                for v in range(start, end + 1, step):
                    out.add(0 if v == 7 else v)
                continue
        else:
            val = _parse_token_val(base, names, is_dow=is_dow)
            if not (lo <= val <= hi):
                raise ValueError(f"Cron value {val} out of range [{lo}, {hi}] in {expr!r}")
            if "/" in part:
                start, end = val, hi
            else:
                out.add(val)
                continue

        if start > end or start < lo or end > hi:
            raise ValueError(f"Cron range {start}-{end} out of bounds [{lo}, {hi}] in {expr!r}")
        for v in range(start, end + 1, step):
            out.add(0 if (is_dow and v == 7) else v)

    return frozenset(out), False


@dataclass(frozen=True)
class CronSchedule:
    """Parsed 5-field cron schedule."""

    raw: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    dom_wildcard: bool
    dow_wildcard: bool
    sorted_minutes: tuple[int, ...] = field(default=(), repr=False, compare=False)
    sorted_hours: tuple[int, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.sorted_minutes and self.minutes:
            object.__setattr__(self, "sorted_minutes", tuple(sorted(self.minutes)))
        if not self.sorted_hours and self.hours:
            object.__setattr__(self, "sorted_hours", tuple(sorted(self.hours)))

    def matches(self, dt: datetime.datetime) -> bool:
        """Return True iff ``dt`` satisfies all 5 fields of this cron schedule."""
        if (
            dt.minute not in self.minutes
            or dt.hour not in self.hours
            or dt.month not in self.months
        ):
            return False
        # Convert Python weekday (Mon=0..Sun=6) to cron weekday (Sun=0..Sat=6).
        cron_dow = (dt.weekday() + 1) % 7
        dom_ok = dt.day in self.days
        dow_ok = cron_dow in self.weekdays
        if self.dom_wildcard and self.dow_wildcard:
            return True
        if self.dom_wildcard:
            return dow_ok
        if self.dow_wildcard:
            return dom_ok
        return dom_ok or dow_ok


@lru_cache(maxsize=256)
def parse_cron(expr: str) -> CronSchedule:
    """Parse and validate a standard 5-field cron expression (or ``@daily`` macro)."""
    raw = (expr or "").strip()
    expanded = _CRON_MACROS.get(raw.lower(), raw)
    parts = expanded.split()
    if len(parts) != 5:
        raise RpcError(
            INVALID_PARAMS,
            f"Invalid cron expression {expr!r}: expected 5 fields (minute hour dom month dow)",
            {"cron": expr},
        )
    try:
        minutes, _ = _parse_cron_field(parts[0], 0, 59)
        hours, _ = _parse_cron_field(parts[1], 0, 23)
        days, dom_wild = _parse_cron_field(parts[2], 1, 31)
        months, _ = _parse_cron_field(parts[3], 1, 12, names=_MONTH_NAMES)
        weekdays, dow_wild = _parse_cron_field(parts[4], 0, 6, names=_DOW_NAMES, is_dow=True)
    except ValueError as exc:
        raise RpcError(INVALID_PARAMS, f"Invalid cron expression {expr!r}: {exc}") from None
    return CronSchedule(
        raw=raw,
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=weekdays,
        dom_wildcard=dom_wild,
        dow_wildcard=dow_wild,
    )


def deterministic_jitter_s(automation_id: str, tick_epoch: int, max_jitter_s: int) -> int:
    """Compute bounded deterministic jitter in ``[0, min(300, max_jitter_s)]``."""
    bound = max(0, min(300, int(max_jitter_s or 0)))
    if bound <= 0:
        return 0
    digest = hashlib.sha256(f"{automation_id}:{tick_epoch}".encode()).digest()
    val = int.from_bytes(digest[:4], "big")
    return val % (bound + 1)


def _ensure_utc(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def next_cron_tick(
    cron_expr: str,
    *,
    timezone: str = "UTC",
    after: datetime.datetime | None = None,
    jitter_s: int = 0,
    automation_id: str = "",
) -> datetime.datetime:
    """Compute the next UTC ``datetime`` strictly after ``after`` matching ``cron_expr``."""
    sched = parse_cron(cron_expr)
    tz = resolve_timezone(timezone)
    base_utc = _ensure_utc(after or datetime.datetime.now(datetime.UTC))
    local = base_utc.astimezone(tz).replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)

    sorted_hours = sched.sorted_hours
    sorted_minutes = sched.sorted_minutes
    first_hour = sorted_hours[0]
    first_minute = sorted_minutes[0]

    # Search forward up to 4 years (covers leap years / Feb 29 schedules).
    limit = local + datetime.timedelta(days=366 * 4)
    cur = local
    while cur <= limit:
        if cur.month not in sched.months:
            # Jump to start of next month.
            if cur.month == 12:
                cur = cur.replace(
                    year=cur.year + 1, month=1, day=1, hour=first_hour, minute=first_minute
                )
            else:
                cur = cur.replace(month=cur.month + 1, day=1, hour=first_hour, minute=first_minute)
            continue

        max_day = calendar.monthrange(cur.year, cur.month)[1]
        if cur.day > max_day:
            cur += datetime.timedelta(days=1)
            cur = cur.replace(hour=first_hour, minute=first_minute)
            continue

        cron_dow = (cur.weekday() + 1) % 7
        dom_ok = cur.day in sched.days
        dow_ok = cron_dow in sched.weekdays
        day_ok = (
            True
            if (sched.dom_wildcard and sched.dow_wildcard)
            else (
                dow_ok
                if sched.dom_wildcard
                else (dom_ok if sched.dow_wildcard else (dom_ok or dow_ok))
            )
        )
        if not day_ok:
            cur = (cur + datetime.timedelta(days=1)).replace(hour=first_hour, minute=first_minute)
            continue

        if cur.hour not in sched.hours:
            idx = bisect_left(sorted_hours, cur.hour)
            if idx < len(sorted_hours):
                cur = cur.replace(hour=sorted_hours[idx], minute=first_minute)
            else:
                cur = (cur + datetime.timedelta(days=1)).replace(
                    hour=first_hour, minute=first_minute
                )
            continue

        if cur.minute not in sched.minutes:
            idx = bisect_left(sorted_minutes, cur.minute)
            if idx < len(sorted_minutes):
                cur = cur.replace(minute=sorted_minutes[idx])
            else:
                cur = (cur + datetime.timedelta(hours=1)).replace(minute=first_minute)
            continue

        tick_utc = cur.astimezone(datetime.UTC)
        j = deterministic_jitter_s(automation_id, int(tick_utc.timestamp()), jitter_s)
        return tick_utc + datetime.timedelta(seconds=j)

    raise RpcError(INVALID_PARAMS, f"Cron expression {cron_expr!r} never matches within 4 years")


def parse_iso_utc(value: str | None) -> datetime.datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware ``datetime``."""
    if not value:
        return None
    clean = value.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    dt = datetime.datetime.fromisoformat(clean)
    return _ensure_utc(dt)


def format_iso_utc(dt: datetime.datetime) -> str:
    """Format a ``datetime`` as a canonical ``YYYY-MM-DDTHH:MM:SSZ`` UTC string."""
    return _ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate_wake_catchup(
    cron_expr: str,
    *,
    timezone: str = "UTC",
    last_next_run_at: str | datetime.datetime | None,
    now: datetime.datetime | None = None,
    missed_run_policy: str = "run_once_on_wake",
    jitter_s: int = 0,
    automation_id: str = "",
    grace_s: float = 90.0,
) -> tuple[bool, datetime.datetime, int]:
    """Evaluate whether a scheduled automation should fire at ``now`` and return
    ``(should_fire, next_run_at_utc, coalesced_count)``.

    Handles OS sleep/wake safely:
      * ``"skip"``: if ``now`` is more than ``grace_s`` past ``last_next_run_at``,
        skip stale missed ticks and advance to the next future tick.
      * ``"run_once_on_wake"``: coalesce all missed ticks into at most 1 run
        and advance ``next_run_at`` to the next future tick.
    """
    now_utc = _ensure_utc(now or datetime.datetime.now(datetime.UTC))
    if isinstance(last_next_run_at, str):
        scheduled = parse_iso_utc(last_next_run_at)
    else:
        scheduled = _ensure_utc(last_next_run_at) if last_next_run_at else None

    if scheduled is None:
        nxt = next_cron_tick(
            cron_expr,
            timezone=timezone,
            after=now_utc,
            jitter_s=jitter_s,
            automation_id=automation_id,
        )
        return False, nxt, 0

    if now_utc < scheduled:
        return False, scheduled, 0

    nxt = next_cron_tick(
        cron_expr,
        timezone=timezone,
        after=now_utc,
        jitter_s=jitter_s,
        automation_id=automation_id,
    )
    lateness_s = (now_utc - scheduled).total_seconds()
    if missed_run_policy == "skip" and lateness_s > grace_s:
        return False, nxt, 0
    return True, nxt, 1


__all__ = [
    "CronSchedule",
    "deterministic_jitter_s",
    "evaluate_wake_catchup",
    "format_iso_utc",
    "next_cron_tick",
    "parse_cron",
    "parse_iso_utc",
    "resolve_timezone",
]
