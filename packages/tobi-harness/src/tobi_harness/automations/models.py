"""Pydantic v2 contracts for Tobi Automations, Triggers, Guardrails, and Delivery
(``docs/AUTOMATIONS.md`` §2 & §3).

All models use ``ConfigDict(extra="ignore")`` for forward compatibility.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from tobi_core.types import ApprovalPolicy, BillingMode, ProfileName, SandboxPolicy

AUTOMATION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

TriggerKind = Literal[
    "schedule",
    "manual",
    "file_watch",
    "git_event",
    "webhook",
    "plugin_event",
]
MissedRunPolicy = Literal["skip", "run_once_on_wake"]
WorktreeIsolation = Literal["required", "auto", "none"]
OnApprovalRequired = Literal["pause_and_notify", "deny_and_continue"]
ConcurrencyPolicy = Literal["skip_if_running", "queue", "cancel_previous"]
DesktopNotificationMode = Literal["on_review_or_error", "always", "never"]
TrustState = Literal["untrusted", "stale", "trusted"]
AutomationRunStatus = Literal[
    "queued",
    "running",
    "awaiting_approval",
    "needs_review",
    "clean",
    "applied",
    "discarded",
    "budget_exceeded",
    "timed_out",
    "failed",
    "cancelled",
]

ACTIVE_RUN_STATUSES: frozenset[str] = frozenset({"queued", "running", "awaiting_approval"})
TERMINAL_RUN_STATUSES: frozenset[str] = frozenset(
    {
        "needs_review",
        "clean",
        "applied",
        "discarded",
        "budget_exceeded",
        "timed_out",
        "failed",
        "cancelled",
    }
)


class _AutomationModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class TriggerSpec(_AutomationModel):
    """Trigger configuration for an automation (schedule, manual, watch, git, webhook, plugin)."""

    kind: TriggerKind = "manual"
    # schedule
    cron: str | None = None
    timezone: str = "UTC"
    jitter_s: int = Field(default=0, ge=0, le=300)
    missed_run_policy: MissedRunPolicy = "run_once_on_wake"
    # file_watch / git_event
    globs: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    debounce_s: float = Field(default=2.0, ge=0.0)
    # webhook
    secret_ref: str | None = None
    hmac_header: str = "X-Tobi-Signature-256"
    # plugin_event
    plugin_id: str | None = None
    event_type: str | None = None
    filter: dict[str, Any] = Field(default_factory=dict)


class ExecutionSpec(_AutomationModel):
    """Runtime execution, sandbox, approval, and worktree isolation settings."""

    model: str | None = None
    provider: str | None = None
    profile: ProfileName | None = None
    billing_mode: BillingMode | None = None
    sandbox_backend: str = "local-os"
    sandbox_config: dict[str, Any] = Field(default_factory=dict)
    sandbox_policy: SandboxPolicy = "workspace-write"
    approval_policy: ApprovalPolicy = "on-request"
    worktree_isolation: WorktreeIsolation = "required"
    on_approval_required: OnApprovalRequired = "pause_and_notify"
    approval_timeout_s: float = Field(default=3600.0, ge=1.0)
    bare: bool = False


class GuardrailsSpec(_AutomationModel):
    """Cost, token, turn, timeout, concurrency, and deduplication safety caps."""

    max_cost_usd_per_run: float | None = 1.50
    max_cost_usd_per_day: float | None = 5.00
    max_tokens_per_run: int | None = 250_000
    max_turns: int | None = 25
    timeout_s: float | None = 600.0
    concurrency_policy: ConcurrencyPolicy = "skip_if_running"
    cooldown_s: float = Field(default=0.0, ge=0.0)
    dedup_key_template: str | None = None


class SinkTargetSpec(_AutomationModel):
    """Target plugin delivery sink specification for completed automation runs."""

    plugin_id: str | None = None
    sink_id: str
    config: dict[str, Any] = Field(default_factory=dict)


class DeliverySpec(_AutomationModel):
    """Notification and external sink delivery configuration for an automation."""

    desktop_notification: DesktopNotificationMode = "on_review_or_error"
    sinks: list[SinkTargetSpec | str] = Field(default_factory=list)


class AutomationDefinition(_AutomationModel):
    """Canonical declarative specification for an automation."""

    id: str
    name: str
    description: str = ""
    icon: str = "bolt"
    prompt: str
    tags: list[str] = Field(default_factory=list)
    trigger: TriggerSpec = Field(default_factory=TriggerSpec)
    execution: ExecutionSpec = Field(default_factory=ExecutionSpec)
    guardrails: GuardrailsSpec = Field(default_factory=GuardrailsSpec)
    delivery: DeliverySpec = Field(default_factory=DeliverySpec)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        clean = value.strip()
        if not AUTOMATION_ID_RE.match(clean):
            raise ValueError(f"Invalid automation id {value!r}: expected lowercase [a-z0-9-] slug")
        return clean


class AutomationRecord(_AutomationModel):
    """Persisted automation entry combining its definition, trust state, and schedule state."""

    id: str
    workspace_root: str = ""
    source: Literal["user", "repo"] = "user"
    rel_path: str | None = None
    sha256: str | None = None
    trust_state: TrustState | None = None
    validation_error: str | None = None
    definition: AutomationDefinition
    enabled: bool = True
    next_run_at: str | None = None
    last_run_at: str | None = None
    daily_cost_usd: float = 0.0
    daily_cost_date: str | None = None
    created_at: str = ""
    updated_at: str = ""
    last_run: dict[str, Any] | None = None
    trust_diff: dict[str, Any] | None = None


class AutomationRunRecord(_AutomationModel):
    """Persisted record of a single automation execution, worktree diff, and telemetry."""

    run_id: str
    automation_id: str
    thread_id: str | None = None
    workspace_root: str = ""
    trigger_kind: TriggerKind | str = "manual"
    dedup_key: str | None = None
    status: AutomationRunStatus = "queued"
    worktree_id: str | None = None
    worktree_path: str | None = None
    worktree_branch: str | None = None
    diff_files: list[str] = Field(default_factory=list)
    diff_add: int = 0
    diff_del: int = 0
    cost_usd: float | None = None
    pricing_source: str | None = None
    total_tokens: int = 0
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str = ""
    updated_at: str = ""
    error_message: str | None = None


class StarterTemplate(_AutomationModel):
    """Built-in starter automation template exposed by ``automation.template.list``."""

    template_id: str
    i18n_key: str
    name: str
    description: str = ""
    icon: str = "bolt"
    tags: list[str] = Field(default_factory=list)
    prompt: str
    trigger: TriggerSpec = Field(default_factory=TriggerSpec)
    execution: ExecutionSpec = Field(default_factory=ExecutionSpec)
    guardrails: GuardrailsSpec = Field(default_factory=GuardrailsSpec)
    delivery: DeliverySpec = Field(default_factory=DeliverySpec)


__all__ = [
    "ACTIVE_RUN_STATUSES",
    "AUTOMATION_ID_RE",
    "AutomationDefinition",
    "AutomationRecord",
    "AutomationRunRecord",
    "AutomationRunStatus",
    "ConcurrencyPolicy",
    "DeliverySpec",
    "DesktopNotificationMode",
    "ExecutionSpec",
    "GuardrailsSpec",
    "MissedRunPolicy",
    "OnApprovalRequired",
    "SinkTargetSpec",
    "StarterTemplate",
    "TERMINAL_RUN_STATUSES",
    "TriggerKind",
    "TriggerSpec",
    "TrustState",
    "WorktreeIsolation",
]
