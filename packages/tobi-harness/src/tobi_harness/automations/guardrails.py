"""Shared automation guardrails, starter templates, webhook HMAC, and helpers."""

from __future__ import annotations

import datetime
import fnmatch
import hashlib
import hmac
import os
import shutil
import stat
import sys
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .. import errors as _errors
from .. import paths as _paths
from .models import (
    DeliverySpec,
    ExecutionSpec,
    GuardrailsSpec,
    StarterTemplate,
    TriggerSpec,
)

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)
AUTOMATION_NOT_FOUND = getattr(_errors, "AUTOMATION_NOT_FOUND", -32015)
AUTOMATION_UNTRUSTED = getattr(_errors, "AUTOMATION_UNTRUSTED", -32016)
AUTOMATION_ALREADY_RUNNING = getattr(_errors, "AUTOMATION_ALREADY_RUNNING", -32017)
AUTOMATION_BUDGET_EXCEEDED = getattr(_errors, "AUTOMATION_BUDGET_EXCEEDED", -32018)
AUTOMATION_RUN_NOT_FOUND = getattr(_errors, "AUTOMATION_RUN_NOT_FOUND", -32019)


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _iso_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_lock_path() -> Path:
    fn = getattr(_paths, "scheduler_lock_path", None)
    if callable(fn):
        return fn()
    return _paths.run_dir() / "scheduler.lock"


def _rmtree_force(path: Path) -> None:
    if not path.exists():
        return

    def _onexc(func: Any, p: str, _exc: BaseException) -> None:
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_onexc)
    else:
        shutil.rmtree(path, onerror=lambda f, p, _ei: _onexc(f, p, OSError()))


# ---------------------------------------------------------------------------
# Built-in Starter Templates (docs/AUTOMATIONS.md §5.3)
# ---------------------------------------------------------------------------

STARTER_TEMPLATES: list[StarterTemplate] = [
    StarterTemplate(
        template_id="nightly-flake-hunter",
        i18n_key="automations.templates.nightlyFlakeHunter",
        name="Nightly Flake Hunter",
        description="Run the test suite overnight in an isolated worktree and propose minimal fixes for flaky tests.",
        icon="bug_report",
        tags=["tests", "nightly"],
        prompt=(
            "Run the repository test suite, identify any flaky or failing tests, "
            "reproduce each failure, and propose a minimal, well-tested patch "
            "without weakening existing assertions."
        ),
        trigger=TriggerSpec(
            kind="schedule",
            cron="0 2 * * 1-5",
            timezone="UTC",
            jitter_s=30,
            missed_run_policy="run_once_on_wake",
        ),
        execution=ExecutionSpec(
            sandbox_policy="workspace-write",
            approval_policy="on-request",
            worktree_isolation="required",
            on_approval_required="pause_and_notify",
        ),
        guardrails=GuardrailsSpec(
            max_cost_usd_per_run=1.50,
            max_cost_usd_per_day=5.00,
            max_tokens_per_run=250_000,
            max_turns=25,
            timeout_s=600.0,
        ),
        delivery=DeliverySpec(desktop_notification="on_review_or_error"),
    ),
    StarterTemplate(
        template_id="daily-security-audit",
        i18n_key="automations.templates.dailySecurityAudit",
        name="Daily Dependency & Security Audit",
        description="Inspect dependencies, secrets hygiene, and changed files in read-only mode.",
        icon="shield",
        tags=["security", "audit"],
        prompt=(
            "Audit repository dependencies and recent changes for security risks, "
            "leaked credentials, or unsafe patterns. Report findings clearly."
        ),
        trigger=TriggerSpec(
            kind="schedule",
            cron="0 9 * * 1-5",
            timezone="UTC",
            missed_run_policy="skip",
        ),
        execution=ExecutionSpec(
            sandbox_policy="read-only",
            approval_policy="never",
            worktree_isolation="none",
        ),
        guardrails=GuardrailsSpec(
            max_cost_usd_per_run=0.75,
            max_cost_usd_per_day=2.00,
            max_tokens_per_run=120_000,
            max_turns=15,
            timeout_s=300.0,
        ),
        delivery=DeliverySpec(desktop_notification="always"),
    ),
    StarterTemplate(
        template_id="pr-first-pass-review",
        i18n_key="automations.templates.prFirstPassReview",
        name="PR / Branch First-Pass Review",
        description="Watch Git commits and produce a concise review summary of diffs and tests.",
        icon="rate_review",
        tags=["git", "review"],
        prompt=(
            "Inspect the latest Git diff against HEAD~1 (or working tree changes), "
            "highlight correctness risks, missing edge cases, and test gaps."
        ),
        trigger=TriggerSpec(
            kind="git_event",
            events=["commit"],
            debounce_s=5.0,
        ),
        execution=ExecutionSpec(
            sandbox_policy="read-only",
            approval_policy="never",
            worktree_isolation="none",
        ),
        guardrails=GuardrailsSpec(
            max_cost_usd_per_run=0.50,
            max_cost_usd_per_day=3.00,
            max_tokens_per_run=100_000,
            max_turns=10,
            timeout_s=240.0,
            cooldown_s=60.0,
        ),
        delivery=DeliverySpec(desktop_notification="on_review_or_error"),
    ),
    StarterTemplate(
        template_id="schema-docs-sync",
        i18n_key="automations.templates.schemaDocsSync",
        name="Schema & Docs Sync",
        description="Watch schema or protocol files and propose documentation updates in an isolated worktree.",
        icon="description",
        tags=["docs", "sync"],
        prompt=(
            "Check recent changes to protocol or schema files and propose matching "
            "updates in docs/ without altering unrelated sections."
        ),
        trigger=TriggerSpec(
            kind="file_watch",
            globs=["docs/**/*.md", "packages/**/types.py", "packages/**/models.py"],
            debounce_s=10.0,
        ),
        execution=ExecutionSpec(
            sandbox_policy="workspace-write",
            approval_policy="on-request",
            worktree_isolation="required",
            on_approval_required="deny_and_continue",
        ),
        guardrails=GuardrailsSpec(
            max_cost_usd_per_run=1.00,
            max_cost_usd_per_day=4.00,
            max_tokens_per_run=180_000,
            max_turns=20,
            timeout_s=450.0,
            cooldown_s=120.0,
        ),
        delivery=DeliverySpec(desktop_notification="on_review_or_error"),
    ),
]


# ---------------------------------------------------------------------------
# Helpers: webhook HMAC, dedup templates, honest budget guardrails
# ---------------------------------------------------------------------------


def verify_webhook_signature(secret: str, raw_body: bytes, signature_header: str) -> bool:
    """Verify an HMAC-SHA256 webhook signature (``sha256=<hex>`` or ``<hex>``)."""
    if not secret or not signature_header:
        return False
    sig = signature_header.strip()
    if sig.lower().startswith("sha256="):
        sig = sig[7:].strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), sig.lower())


def render_dedup_key(
    template: str | None,
    *,
    automation_id: str,
    trigger_kind: str,
    tick: str = "",
    payload: Mapping[str, Any] | None = None,
) -> str | None:
    """Render an optional ``{{...}}`` deduplication key template for a trigger event."""
    if not template:
        return None
    out = template
    out = out.replace("{{automation.id}}", automation_id)
    out = out.replace("{{trigger.kind}}", trigger_kind)
    out = out.replace("{{trigger.tick}}", tick)
    if payload:
        for k, v in payload.items():
            out = out.replace(f"{{{{payload.{k}}}}}", str(v))
    return out


def evaluate_budget_guardrails(
    guardrails: GuardrailsSpec,
    *,
    cost_usd: float | None,
    pricing_source: str | None,
    total_tokens: int,
    turns_used: int,
    elapsed_s: float,
    daily_spent_usd: float = 0.0,
) -> tuple[str | None, str | None, float | None]:
    """Evaluate run guardrails honestly (AGENTS.md #10).

    Returns ``(violation_status, reason, normalized_cost_usd)``.
    When ``pricing_source == "estimated_ratio"`` (or ``cost_usd is None``), USD
    fields stay ``None`` and token/turn limits are enforced instead.
    """
    is_estimated = pricing_source == "estimated_ratio" or cost_usd is None
    eff_cost: float | None = None if is_estimated else float(cost_usd)

    if not is_estimated and eff_cost is not None:
        if (
            guardrails.max_cost_usd_per_run is not None
            and eff_cost > guardrails.max_cost_usd_per_run
        ):
            return (
                "budget_exceeded",
                f"Run cost ${eff_cost:.4f} exceeded max_cost_usd_per_run=${guardrails.max_cost_usd_per_run:.4f}",
                eff_cost,
            )
        if (
            guardrails.max_cost_usd_per_day is not None
            and (daily_spent_usd + eff_cost) > guardrails.max_cost_usd_per_day
        ):
            return (
                "budget_exceeded",
                f"Daily cost ${daily_spent_usd + eff_cost:.4f} exceeded max_cost_usd_per_day=${guardrails.max_cost_usd_per_day:.4f}",
                eff_cost,
            )

    if guardrails.max_tokens_per_run is not None and total_tokens > guardrails.max_tokens_per_run:
        return (
            "budget_exceeded",
            f"Run tokens {total_tokens} exceeded max_tokens_per_run={guardrails.max_tokens_per_run}",
            eff_cost,
        )

    if guardrails.max_turns is not None and turns_used > guardrails.max_turns:
        return (
            "timed_out",
            f"Run turns {turns_used} exceeded max_turns={guardrails.max_turns}",
            eff_cost,
        )

    if guardrails.timeout_s is not None and elapsed_s > guardrails.timeout_s:
        return (
            "timed_out",
            f"Run elapsed {elapsed_s:.1f}s exceeded timeout_s={guardrails.timeout_s:.1f}s",
            eff_cost,
        )

    return None, None, eff_cost


def _match_glob(rel_path: str, pattern: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    pat = pattern.replace("\\", "/").lstrip("./")
    if fnmatch.fnmatch(norm, pat):
        return True
    if "**/" in pat:
        tail = pat.split("**/", 1)[1]
        if fnmatch.fnmatch(norm, tail) or fnmatch.fnmatch(norm.rsplit("/", 1)[-1], tail):
            return True
    return False


def re_slug(text: str) -> str:
    """Normalize arbitrary text into a lowercase ``[a-z0-9-]`` automation slug."""
    import re

    slug = re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")
    return slug[:40] or "automation"
