"""Thread runtime state and low-level kernel helpers."""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from tobi_core.compact.engine import CompactContextEngine
from tobi_core.cost import CloudApiCostModel
from tobi_core.profiles import get_profile
from tobi_core.types import (
    ApprovalPolicy,
    BillingMode,
    ProfileName,
    ProviderProtocol,
    SandboxPolicy,
    TokenUsage,
)

from ..sandbox.launcher import SandboxLauncher
from ..tools.registry import ToolRegistry

EventCallback = Callable[[dict[str, Any]], Any]

_MUTATING_SANDBOX_SWITCH = (
    "sandbox/approval policy is bound at thread start and cannot switch mid-turn"
)


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")[:-6] + "Z"


def _run_git(
    args: list[str],
    cwd: str,
    *,
    env: dict[str, str] | None = None,
    timeout: float = 10,
    retries: int = 3,
) -> subprocess.CompletedProcess | None:
    """Run ``git -C cwd <args>`` safely via ``sandbox.subproc.run_sync``."""
    from ..sandbox.subproc import run_sync

    return run_sync(
        ["git", "-C", cwd, *args],
        cwd=cwd,
        env=env,
        timeout=timeout,
        retries=retries,
    )


# ---------------------------------------------------------------------------
# Thread runtime state (in-memory working set; durability in SessionStore)
# ---------------------------------------------------------------------------


@dataclass
class ThreadState:
    """In-memory runtime state for an active or rehydrated ``ServerKernel`` thread."""

    thread_id: str
    workspace_root: str
    title: str | None
    model: str
    provider_protocol: ProviderProtocol
    profile_name: ProfileName
    billing_mode: BillingMode
    sandbox_policy: SandboxPolicy
    approval_policy: ApprovalPolicy
    frozen_toolset_digest: str
    static_prefix: str
    registry: ToolRegistry
    engine: CompactContextEngine
    cost_model: CloudApiCostModel
    sandbox: SandboxLauncher
    sandbox_backend: str = "local-os"
    sandbox_config: dict[str, Any] | None = None
    sandbox_session: Any = None
    plugin_generation: tuple[int, int] = (0, 0)
    bare: bool = False
    append_system_prompt: str | None = None
    provider: str | None = None
    project_id: str | None = None
    additional_roots: list[str] = field(default_factory=list)
    readonly_roots: list[str] = field(default_factory=list)
    parent_thread_id: str | None = None
    subagent_run_id: str | None = None
    active_turn_id: str | None = None
    active_task: asyncio.Task | None = None
    subscribers: list[EventCallback] = field(default_factory=list)
    turn_index: int = 0
    allow_thread_tools: set[str] = field(default_factory=set)
    pending_decisions: dict[str, asyncio.Future] = field(default_factory=dict)
    last_usage: TokenUsage = field(default_factory=TokenUsage)
    last_turn_cost_usd: float | None = None
    last_output_tps: float | None = None
    last_generation_ms: int | None = None
    last_ttft_ms: int | None = None
    automation_id: str | None = None
    run_id: str | None = None
    automation_total_tokens: int = 0
    automation_llm_turns: int = 0
    automation_guardrail_status: str | None = None
    automation_guardrail_reason: str | None = None
    automation_assistant_text: str = ""
    plan_mode: bool = False
    goal_mode: bool = False
    llm_auto_approve: bool = False
    non_interactive: bool = False
    reasoning_effort: str | None = None
    pending_runtime_identity_note: str | None = None
    plan_goal: str = ""
    plan_steps: list[dict[str, Any]] = field(default_factory=list)
    plan_file_path: str | None = None
    pending_plan_approval: dict[str, Any] | None = None
    pending_plan_futures: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    pending_question: dict[str, Any] | None = None
    pending_question_futures: dict[str, asyncio.Future[dict[str, Any]]] = field(
        default_factory=dict
    )
    pending_secret_prompt: dict[str, Any] | None = None
    pending_secret_prompt_futures: dict[str, asyncio.Future[dict[str, Any]]] = field(
        default_factory=dict
    )
    pending_thread_reload: dict[str, Any] | None = None
    pending_subagent_notices: list[dict[str, Any]] = field(default_factory=list)
    _subagent_wakeup_scheduled: bool = False

    @property
    def profile(self) -> Any:
        """Return the ``ModelCapabilityProfile`` preset for this thread."""
        return get_profile(self.profile_name)


__all__ = [
    "EventCallback",
    "ThreadState",
    "_MUTATING_SANDBOX_SWITCH",
    "_iso_now",
    "_run_git",
    "_uid",
]
