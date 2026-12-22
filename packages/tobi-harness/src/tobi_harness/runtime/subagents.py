"""First-class child-thread subagent manager with live streaming and Swarm integration.

Every subagent spawns as a real ``ThreadState`` registered in ``ServerKernel.threads``
and persisted in ``SessionStore`` with ``parent_thread_id`` linkage. It executes
through the real hardened ``AgentLoop`` (with live ``item.delta``, reasoning,
tool calls, compaction, and approval bubbling) while preserving strict isolation
and recursion invariants:
  * Child registries never expose the ``subagent`` tool (no unbounded recursion).
  * If parent ``sandbox_policy == "read-only"``, child profiles strip mutating
    tools (``apply_patch``, ``shell``) cleanly.
  * Parent ``static_prefix``, ``frozen_toolset_digest``, and ledger remain untouched.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tobi_core.types import TokenUsage, TurnMeta

from ..kernel.approval_rules import normalize_approval_policy
from ..paths import tobi_home
from ..sandbox.subproc import run_sync
from ..tools.core import ToolResult
from ..tools.registry import ToolSpec, _obj_schema

_SANDBOX_POLICY_RANK: dict[str, int] = {
    "read-only": 0,
    "workspace-write": 1,
    "danger-full-access": 2,
}
_APPROVAL_POLICY_RANK: dict[str, int] = {
    "always-ask": 0,
    "on-request": 1,
    "never": 2,
}

SUBAGENT_RESULT_INLINE_CHARS = 6_000

_DEFAULT_PROFILE_TOOLS: dict[str, tuple[str, list[str] | None]] = {
    "explore": (
        "Read-only exploration / research subagent (inherits read-only, web, and MCP/plugin tools).",
        [
            "read_file",
            "read_image",
            "grep",
            "glob",
            "archive",
            "read_conversation",
            "tool_search",
            "call_deferred_tool",
        ],
    ),
    "edit": (
        "Scoped editing subagent with read/patch/search/shell, PTC, and inherited MCP/plugin tools.",
        [
            "read_file",
            "read_image",
            "apply_patch",
            "grep",
            "glob",
            "archive",
            "read_conversation",
            "shell",
            "ptc_exec",
            "project_tool",
            "tool_search",
            "call_deferred_tool",
        ],
    ),
    "default": (
        "General-purpose isolated subagent run with full inherited tools.",
        [
            "read_file",
            "read_image",
            "apply_patch",
            "grep",
            "glob",
            "archive",
            "read_conversation",
            "shell",
            "ptc_exec",
            "project_tool",
            "tool_search",
            "call_deferred_tool",
        ],
    ),
}

# Parent-only orchestration/UI tools never exposed to child subagents (prevents recursion & UI hijacking).
_SUBAGENT_DENIED_TOOLS: frozenset[str] = frozenset(
    {
        "subagent",
        "ask_user_question",
        "plan_mode",
        "exit_plan_mode",
        "render_widget",
        "plugin",
        "automation",
        "sandbox_manage",
        "context",
        "update_plan",
    }
)

_SUBAGENT_MUTATING_CORE_TOOLS: frozenset[str] = frozenset(
    {"apply_patch", "shell", "ptc_exec", "project_tool"}
)

DEFAULT_SUBAGENT_MAX_STEPS = 12
DEFAULT_SUBAGENT_TIMEOUT_S = 600.0
DEFAULT_SUBAGENT_MAX_TOKENS = 16384
DEFAULT_SUBAGENT_TEMPERATURE = 0.2

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _resolve_subagent_config(workspace_root: str | None = None) -> dict[str, Any]:
    """Load ``[agent.subagents]`` overrides from ``config.toml`` with safe defaults."""
    try:
        from ..providers import load_config

        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        cfg = {}
    agent_cfg = cfg.get("agent") if isinstance(cfg.get("agent"), dict) else {}
    sub_cfg = agent_cfg.get("subagents") if isinstance(agent_cfg.get("subagents"), dict) else {}

    raw_steps = sub_cfg.get("max_steps")
    max_steps = (
        max(1, int(raw_steps))
        if isinstance(raw_steps, (int, float))
        and not isinstance(raw_steps, bool)
        and int(raw_steps) >= 1
        else DEFAULT_SUBAGENT_MAX_STEPS
    )

    raw_timeout = sub_cfg.get("timeout_s")
    timeout_s = (
        max(1.0, float(raw_timeout))
        if isinstance(raw_timeout, (int, float))
        and not isinstance(raw_timeout, bool)
        and float(raw_timeout) > 0
        else DEFAULT_SUBAGENT_TIMEOUT_S
    )

    raw_max_tokens = sub_cfg.get("max_tokens")
    max_tokens = (
        max(1, int(raw_max_tokens))
        if isinstance(raw_max_tokens, (int, float))
        and not isinstance(raw_max_tokens, bool)
        and int(raw_max_tokens) >= 1
        else None
    )

    raw_temp = sub_cfg.get("temperature")
    if raw_temp is None:
        raw_temp = agent_cfg.get("temperature")
    temperature = (
        float(raw_temp)
        if isinstance(raw_temp, (int, float)) and not isinstance(raw_temp, bool)
        else DEFAULT_SUBAGENT_TEMPERATURE
    )

    return {
        "max_steps": max_steps,
        "timeout_s": timeout_s,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }


def _subagent_uid() -> str:
    return f"sub_{uuid.uuid4().hex[:12]}"


def _slugify_handle(raw: str) -> str:
    """Normalize an arbitrary role/name into a clean lowercase ``@handle``."""
    cleaned = _SLUG_RE.sub("-", (raw or "").strip().lower()).strip("-_")
    if not cleaned:
        cleaned = "subagent"
    return cleaned[:28]


def _find_tobifs_binary() -> str | None:
    """Locate an installed ``tobifs`` CoW workspace CLI binary, if available."""
    override = str(os.environ.get("TOBIFS_BIN") or "").strip()
    if override and Path(override).is_file():
        return override
    return shutil.which("tobifs")


def _create_child_tobifs_clone(
    parent_workspace: str, run_id: str
) -> tuple[str, str, str | None] | None:
    """Create an isolated CoW workspace via ``tobifs clone --json`` when installed."""
    tobifs_bin = _find_tobifs_binary()
    if not tobifs_bin:
        return None
    wt_root = tobi_home() / "worktrees" / f"subagent_{run_id}"
    wt_root.parent.mkdir(parents=True, exist_ok=True)
    res = run_sync(
        [tobifs_bin, "clone", "--json", parent_workspace, str(wt_root)],
        cwd=parent_workspace,
        timeout=30.0,
    )
    if res.returncode != 0 or not wt_root.exists():
        return None
    return str(wt_root.resolve()), "tobifs", str(wt_root.resolve())


def merge_child_tobifs(worktree_path: str, parent_workspace: str) -> dict[str, Any]:
    """Merge a ``tobifs`` child workspace back into ``parent_workspace`` via line-level 3-way merge."""
    tobifs_bin = _find_tobifs_binary()
    if not tobifs_bin:
        return {"ok": False, "error": "tobifs binary not found"}
    res = run_sync(
        [tobifs_bin, "merge", "--json", worktree_path, parent_workspace],
        cwd=parent_workspace,
        timeout=30.0,
    )
    payload: dict[str, Any] = {}
    try:
        parsed = json.loads(res.stdout or "{}")
        if isinstance(parsed, dict):
            payload = parsed
    except Exception:  # noqa: BLE001
        payload = {}
    if res.returncode == 0:
        return {"ok": True, "conflict": False, **payload}
    if res.returncode == 2:
        return {
            "ok": False,
            "conflict": True,
            "error": payload.get("error") or "tobifs merge conflict",
            **payload,
        }
    return {
        "ok": False,
        "conflict": False,
        "error": (res.stderr or res.stdout or f"tobifs merge exited with {res.returncode}").strip(),
        **payload,
    }


def _create_child_worktree(parent_workspace: str, run_id: str) -> tuple[str, str, str | None]:
    """Create an isolated child workspace via ``tobifs`` (preferred if installed) or Git worktree."""
    tobifs_res = _create_child_tobifs_clone(parent_workspace, run_id)
    if tobifs_res is not None:
        return tobifs_res
    probe = run_sync(
        ["git", "-C", parent_workspace, "rev-parse", "--is-inside-work-tree"],
        cwd=parent_workspace,
        timeout=5.0,
    )
    if probe.returncode != 0 or probe.stdout.strip().lower() != "true":
        return parent_workspace, "inherit", None
    wt_root = tobi_home() / "worktrees" / f"subagent_{run_id}"
    wt_root.parent.mkdir(parents=True, exist_ok=True)
    stash_probe = run_sync(
        ["git", "-C", parent_workspace, "stash", "create"],
        cwd=parent_workspace,
        timeout=5.0,
    )
    stash_sha = stash_probe.stdout.strip() if stash_probe.returncode == 0 else ""
    base_ref = stash_sha or "HEAD"
    res = run_sync(
        ["git", "-C", parent_workspace, "worktree", "add", "--detach", str(wt_root), base_ref],
        cwd=parent_workspace,
        timeout=15.0,
    )
    if base_ref != "HEAD" and (res.returncode != 0 or not wt_root.exists()):
        res = run_sync(
            ["git", "-C", parent_workspace, "worktree", "add", "--detach", str(wt_root), "HEAD"],
            cwd=parent_workspace,
            timeout=15.0,
        )
    if res.returncode != 0 or not wt_root.exists():
        return parent_workspace, "inherit", None
    return str(wt_root.resolve()), "worktree", str(wt_root.resolve())


def _remove_child_worktree(parent_workspace: str, worktree_path: str | None) -> bool:
    """Safely remove a Tobi-managed child worktree directory and prune Git metadata."""
    if not worktree_path:
        return False
    try:
        wt_base = (tobi_home() / "worktrees").resolve()
        cand = Path(worktree_path).resolve()
        if cand == wt_base:
            return False
        cand.relative_to(wt_base)
    except (OSError, ValueError):
        return False

    run_sync(
        ["git", "-C", parent_workspace, "worktree", "remove", "--force", str(cand)],
        cwd=parent_workspace,
        timeout=15.0,
    )
    run_sync(
        ["git", "-C", parent_workspace, "worktree", "prune"],
        cwd=parent_workspace,
        timeout=10.0,
    )
    if cand.exists():
        shutil.rmtree(cand, ignore_errors=True)
    return not cand.exists()


@dataclass
class SubagentRunState:
    """Live runtime and persisted state for a subagent child-thread run."""

    run_id: str
    thread_id: str
    profile: str
    role: str
    goal: str
    name: str = ""
    child_thread_id: str = ""
    status: str = "running"  # running | completed | failed | cancelled
    workspace_mode: str = "inherit"  # inherit | worktree
    worktree_path: str | None = None
    result_text: str = ""
    error: str | None = None
    timed_out: bool = False
    tool_calls_count: int = 0
    turns_count: int = 1
    current_tool: str | None = None
    pending_approvals_count: int = 0
    accepts_messages: bool = True
    model: str = ""
    provider: str | None = None
    reasoning_effort: str | None = None
    started_at: float = field(default_factory=time.time)
    started_mono: float = field(default_factory=time.monotonic)
    ended_at: float | None = None
    ended_mono: float | None = None
    allowed_tools: list[str] = field(default_factory=list)
    pending_messages: list[str] = field(default_factory=list)
    _task: asyncio.Task[Any] | None = None
    _unsub: Callable[[], None] | None = None
    _explicit_turn_finish: bool = False
    _auto_wake_parent: bool = False
    _result_consumed_by_parent: bool = False
    done_event: asyncio.Event = field(default_factory=asyncio.Event)

    def duration_s(self) -> float:
        """Return elapsed wall-clock seconds for this run."""
        end = self.ended_mono if self.ended_mono is not None else time.monotonic()
        return round(max(0.0, end - self.started_mono), 3)

    def to_dict(self) -> dict[str, Any]:
        """Serialize run state into a JSON-RPC-safe dictionary."""
        return {
            "run_id": self.run_id,
            "thread_id": self.thread_id,
            "parent_thread_id": self.thread_id,
            "child_thread_id": self.child_thread_id,
            "name": self.name or _slugify_handle(self.role or self.profile),
            "profile": self.profile,
            "role": self.role,
            "goal": self.goal,
            "status": self.status,
            "workspace_mode": self.workspace_mode,
            "worktree_path": self.worktree_path,
            "worktree_exists": bool(self.worktree_path and Path(self.worktree_path).exists()),
            "result_text": self.result_text,
            "error": self.error,
            "timed_out": self.timed_out,
            "tool_calls_count": self.tool_calls_count,
            "turns_count": self.turns_count,
            "current_tool": self.current_tool,
            "pending_approvals_count": self.pending_approvals_count,
            "accepts_messages": self.accepts_messages,
            "provider": self.provider,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "allowed_tools": list(self.allowed_tools),
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_s": self.duration_s(),
        }

    def to_meta(self) -> dict[str, Any]:
        """Return compact metadata attached to ``_thread_snapshot``."""
        return {
            "run_id": self.run_id,
            "name": self.name or _slugify_handle(self.role or self.profile),
            "role": self.role,
            "profile": self.profile,
            "provider": self.provider,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "status": self.status,
            "workspace_mode": self.workspace_mode,
            "worktree_path": self.worktree_path,
        }


class SubagentManager:
    """Spawns, tracks, and resumes first-class child-thread subagent runs."""

    def __init__(
        self,
        *,
        kernel: Any,
        on_update: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> None:
        self.kernel = kernel
        self._runs: dict[str, SubagentRunState] = {}
        self._on_update = on_update

    def _notify(self, run: SubagentRunState) -> None:
        if self._on_update is None:
            return
        try:
            res = self._on_update(run.thread_id, run.to_dict())
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        except Exception:  # noqa: BLE001
            pass

    def _allocate_name(self, parent_thread_id: str, raw_name: str) -> str:
        """Allocate a unique lowercase ``@handle`` within ``parent_thread_id``."""
        base = _slugify_handle(raw_name)
        if base in {"all", "coordinator", "user"}:
            base = f"worker-{base}"
        used: set[str] = set()
        for r in self._runs.values():
            if r.thread_id == parent_thread_id and r.name:
                used.add(r.name.lower())
        store = getattr(self.kernel, "store", None)
        if store is not None and hasattr(store, "list_subagent_runs"):
            try:
                for row in store.list_subagent_runs(parent_thread_id, include_finished=True):
                    n = str(row.get("name") or "").strip().lower()
                    if n:
                        used.add(n)
            except Exception:  # noqa: BLE001
                pass
        if base not in used:
            return base
        idx = 2
        while f"{base}-{idx}" in used:
            idx += 1
        return f"{base}-{idx}"

    def _resolve_profile(self, parent: Any, profile: str) -> tuple[str, list[str]]:
        prof_name = (profile or "explore").strip().lower()
        allowed: list[str] | None = None

        # Check loaded SubagentPlugin registry first if available.
        for scope in getattr(self.kernel, "plugin_scopes", []) or []:
            reg = getattr(scope, "registry", None) or getattr(scope, "subagent_registry", None)
            if reg is not None and hasattr(reg, "get"):
                try:
                    p = reg.get(prof_name)
                    tools = list(getattr(p, "allowed_tools", []) or [])
                    if tools:
                        allowed = tools
                        break
                except KeyError:
                    pass

        if allowed is None:
            _, default_tools = _DEFAULT_PROFILE_TOOLS.get(
                prof_name, _DEFAULT_PROFILE_TOOLS["explore"]
            )
            allowed = list(default_tools or [])

        # Inherit parent's non-core tools (MCP servers, plugin tools such as
        # web_search/web_fetch, deferred tool search, read_image, etc.) so
        # subagents can actually use installed tools instead of being limited
        # to a hardcoded 6-tool list.
        parent_registry = getattr(parent, "registry", None)
        if parent_registry is not None and hasattr(parent_registry, "names"):
            for tool_name in parent_registry.names():
                if tool_name in _SUBAGENT_DENIED_TOOLS or tool_name in allowed:
                    continue
                if prof_name == "explore" and tool_name in _SUBAGENT_MUTATING_CORE_TOOLS:
                    continue
                allowed.append(tool_name)

        # Enforce read-only sandbox ceiling & prevent subagent recursion.
        if getattr(parent, "sandbox_policy", "workspace-write") == "read-only":
            allowed = [t for t in allowed if t not in _SUBAGENT_MUTATING_CORE_TOOLS]
        allowed = [t for t in allowed if t not in _SUBAGENT_DENIED_TOOLS]
        for board_tool in ("board_post", "board_read"):
            if board_tool not in allowed:
                allowed.append(board_tool)
        return prof_name, allowed

    def build_board_tools(
        self,
        *,
        parent_thread_id: str,
        sender_name: str,
        child_thread_id: str,
    ) -> list[ToolSpec]:
        """Build ``board_post`` and ``board_read`` tools bound to a child subagent."""

        def _h_board_post(text: str) -> ToolResult:
            board = getattr(self.kernel, "swarm_board", None)
            if board is None:
                return ToolResult(
                    ok=False,
                    error="swarm board unavailable",
                    exit_code=1,
                    tool_name="board_post",
                )
            clean = str(text or "").strip()
            if not clean:
                return ToolResult(
                    ok=False,
                    error="text is required for board_post",
                    exit_code=2,
                    tool_name="board_post",
                )
            msg = board.post(
                parent_thread_id,
                sender=sender_name,
                text=clean,
                sender_thread_id=child_thread_id,
            )
            return ToolResult(
                ok=True,
                output=json.dumps({"ok": True, "message": msg}, ensure_ascii=False),
                tool_name="board_post",
            )

        def _h_board_read(since_seq: int = 0, limit: int = 50) -> ToolResult:
            board = getattr(self.kernel, "swarm_board", None)
            if board is None:
                return ToolResult(
                    ok=False,
                    error="swarm board unavailable",
                    exit_code=1,
                    tool_name="board_read",
                )
            data = board.read(
                parent_thread_id,
                since_seq=int(since_seq or 0),
                limit=int(limit or 50),
            )
            return ToolResult(
                ok=True,
                output=json.dumps(data, ensure_ascii=False),
                tool_name="board_read",
            )

        return [
            ToolSpec(
                name="board_post",
                description=(
                    "Post a message to the shared Swarm Message Board to report findings, "
                    "coordinate with peers via @name, or notify @coordinator."
                ),
                input_schema=_obj_schema({"text": {"type": "string"}}, ["text"]),
                handler=_h_board_post,
            ),
            ToolSpec(
                name="board_read",
                description="Read recent messages from the shared Swarm Message Board.",
                input_schema=_obj_schema(
                    {
                        "since_seq": {"type": "integer"},
                        "limit": {"type": "integer"},
                    },
                    [],
                ),
                handler=_h_board_read,
                concurrency_safe=True,
            ),
        ]

    def _attach_child_listener(self, child_thread_id: str, run: SubagentRunState) -> None:
        """Subscribe to child thread events so run state mirrors live progress."""
        if run._unsub is not None:
            return

        def _on_child_event(envelope: dict[str, Any]) -> None:
            ev = envelope.get("event")
            payload = envelope.get("payload") or {}
            if ev == "item.delta":
                return
            changed = False
            if ev == "item.started" and payload.get("kind") == "tool_call":
                tname = str(payload.get("tool_name") or "").strip() or None
                if run.current_tool != tname:
                    run.current_tool = tname
                    changed = True
            elif ev == "item.completed":
                kind = payload.get("kind")
                if kind == "tool_call":
                    run.current_tool = None
                    run.tool_calls_count += 1
                    changed = True
                elif kind == "assistant_message":
                    txt = str(payload.get("text") or "").strip()
                    if txt and getattr(self.kernel, "agent_runner", None) is None:
                        run.result_text = txt
                        changed = True
            elif ev in ("approval.requested", "approval.resolved"):
                self._refresh_pending_approvals_locked(child_thread_id, run)
                changed = True

            if changed:
                self._notify(run)

        try:
            run._unsub = self.kernel.subscribe(child_thread_id, _on_child_event)
        except Exception:  # noqa: BLE001
            run._unsub = None

    def _refresh_pending_approvals_locked(self, child_thread_id: str, run: SubagentRunState) -> int:
        store = getattr(self.kernel, "store", None)
        cnt = 0
        if store is not None and hasattr(store, "list_pending_approvals"):
            try:
                cnt = len(store.list_pending_approvals(child_thread_id))
            except Exception:  # noqa: BLE001
                cnt = 0
        run.pending_approvals_count = cnt
        return cnt

    def sync_pending_approvals(self, child_thread_id: str) -> None:
        """Synchronize ``pending_approvals_count`` for a child thread and notify parent."""
        run = self._find_live_run_by_child_thread(child_thread_id)
        if run is None:
            return
        self._refresh_pending_approvals_locked(child_thread_id, run)
        self._notify(run)

    def _find_live_run_by_child_thread(self, child_thread_id: str) -> SubagentRunState | None:
        for r in self._runs.values():
            if r.child_thread_id == child_thread_id:
                return r
        return None

    async def _provider_catalog(self, workspace_root: str | None = None) -> list[dict[str, Any]]:
        """Return configured and plugin providers from the kernel catalog."""
        if hasattr(self.kernel, "_rpc_provider_list"):
            try:
                status = await self.kernel._rpc_provider_list({"workspace_root": workspace_root})
                provs = status.get("providers")
                if isinstance(provs, list):
                    return [dict(p) for p in provs if isinstance(p, dict) and p.get("name")]
            except Exception:  # noqa: BLE001
                pass
        try:
            from ..providers import list_configured_providers

            status = list_configured_providers(workspace_root=workspace_root)
            provs = status.get("providers")
            if isinstance(provs, list):
                return [dict(p) for p in provs if isinstance(p, dict) and p.get("name")]
        except Exception:  # noqa: BLE001
            pass
        return []

    @staticmethod
    def _read_subagent_model_setting(workspace_root: str | None) -> str | None:
        try:
            from ..providers import load_config

            cfg = load_config(workspace_root=workspace_root, scope="effective")
        except Exception:  # noqa: BLE001
            return None
        raw = cfg.get("models.subagent")
        if raw is None and isinstance(cfg.get("models"), dict):
            raw = cfg["models"].get("subagent")
        return str(raw).strip() if isinstance(raw, str) and raw.strip() else None

    async def list_available_models(self, parent: Any) -> dict[str, Any]:
        """List currently enabled providers and models available for ``subagent(action='spawn')``."""
        ws = getattr(parent, "workspace_root", None)
        catalog = await self._provider_catalog(ws)
        enabled = [p for p in catalog if not p.get("disabled")]
        providers_out: list[dict[str, Any]] = []
        for p in enabled:
            hidden = {str(m) for m in (p.get("hidden_models") or []) if m}
            models = [str(m) for m in (p.get("models") or []) if m and str(m) not in hidden]
            providers_out.append(
                {
                    "provider": p["name"],
                    "display_name": p.get("display_name") or p["name"],
                    "default_model": p.get("default_model") or "",
                    "models": models,
                    "configured": bool(p.get("configured")),
                    "authenticated": bool(
                        (p.get("auth_state") or {}).get("authenticated", p.get("has_key"))
                    ),
                }
            )
        return {
            "ok": True,
            "current": {
                "provider": getattr(parent, "provider", None),
                "model": getattr(parent, "model", ""),
                "reasoning_effort": getattr(parent, "reasoning_effort", None),
            },
            "configured_subagent_default": self._read_subagent_model_setting(ws),
            "valid_efforts": ["low", "medium", "high", "max", "default"],
            "providers": providers_out,
        }

    async def _resolve_child_model_target(
        self,
        parent: Any,
        *,
        model: str | None = None,
        provider: str | None = None,
        effort: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Resolve child provider, model, protocol, profile, billing_mode, and reasoning_effort."""
        from ..kernel.llm_approver import parse_approver_model_setting
        from ..providers import PROVIDER_PRESETS, resolve_thread_defaults

        # 1. Effort override vs parent effort
        target_effort: str | None
        if effort is not None and str(effort).strip():
            eff = str(effort).strip().lower()
            if eff not in ("low", "medium", "high", "max", "default"):
                return (
                    None,
                    f"invalid effort {effort!r}; expected one of: low, medium, high, max, default",
                )
            target_effort = None if eff == "default" else eff
        else:
            target_effort = getattr(parent, "reasoning_effort", None)

        ws = getattr(parent, "workspace_root", None)
        catalog = await self._provider_catalog(ws)
        by_name = {str(p["name"]): p for p in catalog if p.get("name")}
        plugin_host = getattr(self.kernel, "plugin_host", None)

        req_provider = str(provider).strip() or None if provider is not None else None
        req_model = str(model).strip() or None if model is not None else None
        explicit = bool(req_provider or req_model)

        if req_model and not req_provider:
            if " / " in req_model:
                parsed_prov, parsed_model = parse_approver_model_setting(req_model)
                req_provider = parsed_prov
                req_model = parsed_model
            elif "/" in req_model:
                cand_prov, cand_model = req_model.split("/", 1)
                has_plugin = (
                    plugin_host is not None
                    and getattr(plugin_host, "get_provider_meta", None) is not None
                    and plugin_host.get_provider_meta(cand_prov) is not None
                )
                if cand_prov in by_name or cand_prov in PROVIDER_PRESETS or has_plugin:
                    req_provider = cand_prov
                    req_model = cand_model

        if not explicit:
            raw_sub = self._read_subagent_model_setting(ws)
            if raw_sub:
                cfg_prov, cfg_model = parse_approver_model_setting(raw_sub)
                req_provider = cfg_prov
                req_model = cfg_model

        # Nothing overridden -> inherit verbatim from parent thread
        if not req_provider and not req_model:
            return (
                {
                    "provider": getattr(parent, "provider", None),
                    "model": str(getattr(parent, "model", "") or ""),
                    "provider_protocol": parent.provider_protocol,
                    "profile_name": parent.profile_name,
                    "billing_mode": parent.billing_mode,
                    "reasoning_effort": target_effort,
                },
                None,
            )

        if req_provider:
            entry = by_name.get(req_provider)
            if entry is not None and entry.get("disabled"):
                return None, f"provider {req_provider!r} is disabled"
            has_plugin = (
                plugin_host is not None
                and getattr(plugin_host, "get_provider_meta", None) is not None
                and plugin_host.get_provider_meta(req_provider) is not None
            )
            if (
                getattr(self.kernel, "agent_runner", None) is None
                and catalog
                and entry is None
                and not has_plugin
                and req_provider not in PROVIDER_PRESETS
                and req_provider != getattr(parent, "provider", None)
            ):
                return (
                    None,
                    f"unknown provider {req_provider!r}; call subagent(action='models') to list available providers and models",
                )

        if req_model and not req_provider:
            for p in catalog:
                if p.get("disabled"):
                    continue
                hidden = {str(m) for m in (p.get("hidden_models") or []) if m}
                p_models = [str(m) for m in (p.get("models") or []) if m and str(m) not in hidden]
                if req_model in p_models or (p.get("default_model") == req_model):
                    req_provider = str(p["name"])
                    break
            if not req_provider:
                req_provider = getattr(parent, "provider", None)

        defaults = resolve_thread_defaults(
            provider=req_provider,
            model=req_model,
            workspace_root=ws,
        )
        target_provider = (
            defaults.get("provider") or req_provider or getattr(parent, "provider", None)
        )
        target_model = str(req_model or defaults.get("model") or getattr(parent, "model", "") or "")
        target_protocol = defaults.get("provider_protocol") or parent.provider_protocol
        target_profile = defaults.get("profile") or parent.profile_name
        target_billing = defaults.get("billing_mode") or parent.billing_mode

        if target_provider:
            cat_entry = by_name.get(target_provider)
            if cat_entry is not None:
                if not req_model and cat_entry.get("default_model"):
                    target_model = str(cat_entry["default_model"])
                if cat_entry.get("protocol"):
                    target_protocol = cat_entry["protocol"]
                if cat_entry.get("billing_mode"):
                    target_billing = cat_entry["billing_mode"]
            if plugin_host is not None and hasattr(plugin_host, "get_provider_meta"):
                pmeta = plugin_host.get_provider_meta(target_provider)
                if pmeta is not None:
                    if not req_model and pmeta.get("default_model"):
                        target_model = str(pmeta["default_model"])
                    p_proto = (
                        pmeta.get("protocol_id")
                        if pmeta.get("mode") == "custom_transport" and pmeta.get("protocol_id")
                        else pmeta.get("protocol")
                    )
                    if p_proto:
                        target_protocol = p_proto
                    if pmeta.get("profile"):
                        target_profile = str(pmeta["profile"])
                    if pmeta.get("billing_mode"):
                        target_billing = str(pmeta["billing_mode"])

        return (
            {
                "provider": target_provider,
                "model": target_model,
                "provider_protocol": target_protocol,
                "profile_name": target_profile,
                "billing_mode": target_billing,
                "reasoning_effort": target_effort,
            },
            None,
        )

    def _sync_parent_policy_to_child_sync(self, parent: Any, child: Any) -> None:
        """Propagate tightened parent sandbox/approval policies down to an existing child."""
        if parent is None or child is None:
            return
        store = getattr(self.kernel, "store", None)
        parent_sbx = str(getattr(parent, "sandbox_policy", "") or "")
        child_sbx = str(getattr(child, "sandbox_policy", "") or "")
        if (
            parent_sbx in _SANDBOX_POLICY_RANK
            and child_sbx in _SANDBOX_POLICY_RANK
            and _SANDBOX_POLICY_RANK[parent_sbx] < _SANDBOX_POLICY_RANK[child_sbx]
        ):
            child.sandbox_policy = parent_sbx
            if getattr(child, "sandbox", None) is not None:
                child.sandbox.policy = parent_sbx
            child_sess = getattr(child, "sandbox_session", None)
            parent_sess = getattr(parent, "sandbox_session", None)
            if child_sess is not None and child_sess is not parent_sess:
                set_policy_fn = getattr(child_sess, "set_policy", None)
                if callable(set_policy_fn):
                    res = set_policy_fn(parent_sbx)
                    if inspect.isawaitable(res):
                        try:
                            asyncio.get_running_loop().create_task(res)
                        except RuntimeError:
                            pass
                else:
                    child_sess.policy = parent_sbx
                    if hasattr(child_sess, "_launcher"):
                        child_sess._launcher.policy = parent_sbx
                    if hasattr(child_sess, "_fs_helper"):
                        child_sess._fs_helper.policy = parent_sbx
            if hasattr(child, "allow_thread_tools"):
                child.allow_thread_tools.clear()
            if store is not None and hasattr(store, "update_thread"):
                try:
                    store.update_thread(child.thread_id, sandbox_policy=parent_sbx)
                except Exception:  # noqa: BLE001
                    pass

        parent_ap_raw = getattr(parent, "approval_policy", None)
        child_ap_raw = getattr(child, "approval_policy", None)
        if parent_ap_raw and child_ap_raw:
            parent_ap = normalize_approval_policy(parent_ap_raw)
            child_ap = normalize_approval_policy(child_ap_raw)
            if _APPROVAL_POLICY_RANK.get(parent_ap, 1) < _APPROVAL_POLICY_RANK.get(child_ap, 1):
                child.approval_policy = parent_ap
                if hasattr(child, "allow_thread_tools"):
                    child.allow_thread_tools.clear()
                if store is not None and hasattr(store, "update_thread"):
                    try:
                        store.update_thread(child.thread_id, approval_policy=parent_ap)
                    except Exception:  # noqa: BLE001
                        pass

    def _ensure_child_thread(
        self,
        parent: Any,
        run: SubagentRunState,
        *,
        model_cfg: dict[str, Any] | None = None,
    ) -> Any:
        """Create (or retrieve) the first-class ``ThreadState`` for ``run``."""
        child_tid = run.child_thread_id
        existing = self.kernel.threads.get(child_tid)
        if existing is not None:
            self._sync_parent_policy_to_child_sync(parent, existing)
            self._attach_child_listener(child_tid, run)
            return existing

        cfg = model_cfg or {}
        eff_provider = cfg.get(
            "provider",
            run.provider if run.provider is not None else getattr(parent, "provider", None),
        )
        eff_model = str(cfg.get("model") or run.model or getattr(parent, "model", "") or "")
        eff_protocol = cfg.get("provider_protocol") or parent.provider_protocol
        eff_profile = cfg.get("profile_name") or parent.profile_name
        eff_billing = cfg.get("billing_mode") or parent.billing_mode
        eff_effort = (
            cfg["reasoning_effort"]
            if "reasoning_effort" in cfg
            else (
                run.reasoning_effort
                if run.reasoning_effort is not None
                else getattr(parent, "reasoning_effort", None)
            )
        )

        eff_ws = run.worktree_path or parent.workspace_root
        handle = run.name or _slugify_handle(run.role or run.profile)
        worktree_note = (
            f"\nWorkspace isolation: detached Git worktree at {run.worktree_path}"
            if run.workspace_mode == "worktree" and run.worktree_path
            else ""
        )
        child_ident = (
            f"{eff_provider} / {eff_model}"
            if (eff_provider and eff_model)
            else (eff_model or eff_provider or "unknown")
        )
        child_prefix = (
            f"{parent.static_prefix}\n\n"
            f"# Isolated Subagent Context\n"
            f"Roster handle: @{handle}\n"
            f"Role: {run.role}\n"
            f"Profile: {run.profile}\n"
            f"Assigned model: {child_ident} (reasoning effort: {eff_effort or 'default'})\n"
            f"Allowed tools: {', '.join(run.allowed_tools) or '(none)'}"
            f"{worktree_note}\n"
            "Use `board_post` to coordinate with `@coordinator` or peer `@handle`s "
            "on the shared Swarm Message Board when relevant."
        )
        board_tools = self.build_board_tools(
            parent_thread_id=parent.thread_id,
            sender_name=handle,
            child_thread_id=child_tid,
        )
        parent_backend = str(getattr(parent, "sandbox_backend", "local-os") or "local-os")
        parent_session = getattr(parent, "sandbox_session", None)
        inherited_session = (
            parent_session
            if (
                parent_session is not None
                and (
                    parent_backend != "local-os"
                    or getattr(parent_session, "fs_mode", "host_shared") == "proxied"
                )
            )
            else None
        )
        title = f"{run.role} ({run.profile})"
        child_st = self.kernel._new_thread_state(
            thread_id=child_tid,
            workspace_root=eff_ws,
            title=title,
            model=eff_model,
            provider=eff_provider,
            provider_protocol=eff_protocol,
            profile_name=eff_profile,
            billing_mode=eff_billing,
            sandbox_policy=parent.sandbox_policy,
            approval_policy=parent.approval_policy,
            frozen_toolset_digest="",
            static_prefix=child_prefix,
            project_id=getattr(parent, "project_id", None),
            additional_roots=list(getattr(parent, "additional_roots", []) or ()),
            readonly_roots=list(getattr(parent, "readonly_roots", []) or ()),
            parent_thread_id=parent.thread_id,
            subagent_run_id=run.run_id,
            sandbox_backend=parent_backend,
            sandbox_session=inherited_session,
            extra_core_tools=board_tools,
            allow_subagent_tool=False,
            allowed_tools=list(run.allowed_tools),
            write_schemas=False,
            reasoning_effort=eff_effort,
        )
        self.kernel.threads[child_tid] = child_st

        store = getattr(self.kernel, "store", None)
        if store is not None and hasattr(store, "create_thread"):
            if store.get_thread(child_tid) is None:
                try:
                    store.create_thread(
                        {
                            "thread_id": child_tid,
                            "workspace_root": eff_ws,
                            "title": title,
                            "provider": eff_provider,
                            "model": eff_model,
                            "provider_protocol": eff_protocol,
                            "profile": eff_profile,
                            "billing_mode": eff_billing,
                            "sandbox_policy": parent.sandbox_policy,
                            "approval_policy": parent.approval_policy,
                            "frozen_toolset_digest": child_st.frozen_toolset_digest,
                            "static_prefix": child_prefix,
                            "parent_thread_id": parent.thread_id,
                            "project_id": getattr(parent, "project_id", None),
                            "additional_roots": list(getattr(parent, "additional_roots", []) or ()),
                            "reasoning_effort": eff_effort,
                        }
                    )
                except Exception:  # noqa: BLE001
                    pass
        self._attach_child_listener(child_tid, run)
        return child_st

    async def spawn(
        self,
        parent: Any,
        *,
        goal: str,
        profile: str = "explore",
        role: str | None = None,
        name: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        effort: str | None = None,
        workspace: str = "inherit",
        background: bool = True,
        board_announce: bool = True,
        max_steps: int | None = None,
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        auto_wake_parent: bool | None = None,
    ) -> dict[str, Any]:
        """Spawn a first-class child-thread subagent run."""
        clean_goal = str(goal or "").strip()
        if not clean_goal:
            return {"ok": False, "error": "subagent goal is required"}

        model_cfg, model_err = await self._resolve_child_model_target(
            parent, model=model, provider=provider, effort=effort
        )
        if model_err or model_cfg is None:
            return {"ok": False, "error": model_err or "failed to resolve subagent model"}

        cfg_defaults = _resolve_subagent_config(getattr(parent, "workspace_root", None))
        eff_max_steps = (
            max(1, int(max_steps)) if max_steps is not None else cfg_defaults["max_steps"]
        )
        wait_timeout_s = (
            max(0.1, float(timeout_s)) if timeout_s is not None else cfg_defaults["timeout_s"]
        )
        exec_timeout_s = max(float(cfg_defaults["timeout_s"]), wait_timeout_s)
        eff_max_tokens = (
            max(1, int(max_tokens)) if max_tokens is not None else cfg_defaults["max_tokens"]
        )
        eff_temperature = (
            float(temperature) if temperature is not None else cfg_defaults["temperature"]
        )

        prof_name, allowed = self._resolve_profile(parent, profile)
        run_id = _subagent_uid()
        child_tid = f"{parent.thread_id}:{run_id}"
        clean_role = (role or name or prof_name).strip()
        handle = self._allocate_name(parent.thread_id, name or clean_role or prof_name)

        ws_mode = "inherit"
        wt_path: str | None = None
        if str(workspace or "inherit").strip().lower() == "worktree":
            if getattr(parent, "sandbox_policy", "workspace-write") != "read-only":
                _, ws_mode, wt_path = await asyncio.to_thread(
                    _create_child_worktree, parent.workspace_root, run_id
                )

        run = SubagentRunState(
            run_id=run_id,
            thread_id=parent.thread_id,
            profile=prof_name,
            role=clean_role,
            name=handle,
            goal=clean_goal,
            child_thread_id=child_tid,
            workspace_mode=ws_mode,
            worktree_path=wt_path,
            model=str(model_cfg.get("model") or ""),
            provider=model_cfg.get("provider"),
            reasoning_effort=model_cfg.get("reasoning_effort"),
            allowed_tools=allowed,
            _auto_wake_parent=bool(getattr(parent, "active_turn_id", None)),
        )
        self._runs[run_id] = run
        child_st = self._ensure_child_thread(parent, run, model_cfg=model_cfg)
        self._notify(run)

        if board_announce:
            board = getattr(self.kernel, "swarm_board", None)
            if board is not None:
                try:
                    board.post(
                        parent.thread_id,
                        sender="coordinator",
                        text=f"[spawned @{handle} ({prof_name})] {clean_goal}",
                        sender_thread_id=parent.thread_id,
                        auto_wake=False,
                    )
                except Exception:  # noqa: BLE001
                    pass

        task = asyncio.create_task(
            self._execute_turn_on_child(
                child_st,
                run,
                clean_goal,
                max_steps=eff_max_steps,
                timeout_s=exec_timeout_s,
                max_tokens=eff_max_tokens,
                temperature=eff_temperature,
            )
        )
        run._task = task
        child_st.active_task = task
        await asyncio.sleep(0)

        if not background:
            return await self.wait_run(run_id, timeout_s=wait_timeout_s)

        return {
            "ok": True,
            "backgrounded": True,
            "child_thread_id": child_tid,
            "run": run.to_dict(),
            "message": (
                f"Subagent @{handle} started in the background. Do NOT poll in a loop; "
                "you will be woken automatically when it completes."
            ),
        }

    async def send_message(
        self,
        run_id: str,
        message: str,
        *,
        background: bool = True,
        max_steps: int | None = None,
        timeout_s: float | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        auto_wake_parent: bool | None = None,
    ) -> dict[str, Any]:
        """Continue an existing subagent's child thread with a follow-up turn."""
        clean_msg = str(message or "").strip()
        if not clean_msg:
            return {"ok": False, "error": "follow-up message is required"}

        run = self.get_run(run_id)
        if run is None:
            raise KeyError(f"unknown run_id: {run_id}")
        child_st = self.kernel._require_thread(run.child_thread_id)
        if run.status == "running" or child_st.active_turn_id is not None:
            run.pending_messages.append(clean_msg)
            self._notify(run)
            if not background:
                wait_timeout_s = (
                    max(0.1, float(timeout_s))
                    if timeout_s is not None
                    else _resolve_subagent_config(getattr(child_st, "workspace_root", None))[
                        "timeout_s"
                    ]
                )
                return await self.wait_run(run.run_id, timeout_s=wait_timeout_s)
            return {
                "ok": True,
                "queued": True,
                "queue_depth": len(run.pending_messages),
                "backgrounded": True,
                "child_thread_id": run.child_thread_id,
                "run": run.to_dict(),
            }

        self._runs[run.run_id] = run
        self._attach_child_listener(run.child_thread_id, run)

        cfg_defaults = _resolve_subagent_config(getattr(child_st, "workspace_root", None))
        eff_max_steps = (
            max(1, int(max_steps)) if max_steps is not None else cfg_defaults["max_steps"]
        )
        wait_timeout_s = (
            max(0.1, float(timeout_s)) if timeout_s is not None else cfg_defaults["timeout_s"]
        )
        exec_timeout_s = max(float(cfg_defaults["timeout_s"]), wait_timeout_s)
        eff_max_tokens = (
            max(1, int(max_tokens)) if max_tokens is not None else cfg_defaults["max_tokens"]
        )
        eff_temperature = (
            float(temperature) if temperature is not None else cfg_defaults["temperature"]
        )

        parent_st = getattr(self.kernel, "threads", {}).get(run.thread_id)
        self._sync_parent_policy_to_child_sync(parent_st, child_st)
        run.done_event.clear()
        run.status = "running"
        run.result_text = ""
        run.error = None
        run.timed_out = False
        run.current_tool = None
        run.ended_at = None
        run.ended_mono = None
        run.started_mono = time.monotonic()
        run.turns_count += 1
        run._auto_wake_parent = (
            bool(auto_wake_parent)
            if auto_wake_parent is not None
            else (
                run._auto_wake_parent
                or bool(getattr(parent_st, "active_turn_id", None))
                or getattr(parent_st, "turn_index", 0) > 0
            )
        )
        run._result_consumed_by_parent = False
        self._notify(run)

        task = asyncio.create_task(
            self._execute_turn_on_child(
                child_st,
                run,
                clean_msg,
                max_steps=eff_max_steps,
                timeout_s=exec_timeout_s,
                max_tokens=eff_max_tokens,
                temperature=eff_temperature,
            )
        )
        run._task = task
        child_st.active_task = task
        await asyncio.sleep(0)

        if not background:
            return await self.wait_run(run.run_id, timeout_s=wait_timeout_s)

        return {
            "ok": True,
            "backgrounded": True,
            "child_thread_id": run.child_thread_id,
            "run": run.to_dict(),
        }

    async def deliver_board_wakeup(
        self,
        parent_thread_id: str,
        msg: dict[str, Any],
        mentions: list[str],
        *,
        allow_all_wake: bool = True,
    ) -> list[str]:
        """Wake idle subagents named in ``mentions`` (or ``@all`` when permitted)."""
        sender = str(msg.get("sender") or "").strip().lower()
        wake_all = allow_all_wake and ("all" in mentions)
        targets: list[SubagentRunState] = []
        for run in self.list_run_states(parent_thread_id):
            handle = (run.name or _slugify_handle(run.role or run.profile)).lower()
            if handle == sender:
                continue
            if run.status in ("running", "cancelled"):
                continue
            if run.workspace_mode == "worktree" and (
                not run.worktree_path or not Path(run.worktree_path).exists()
            ):
                continue
            if wake_all or handle in mentions:
                targets.append(run)

        woken: list[str] = []
        prompt = f"[Swarm Board #{msg.get('seq')} from @{msg.get('sender')}]\n{msg.get('text', '')}"
        for run in targets:
            try:
                res = await self.send_message(run.run_id, prompt, background=True)
                if res.get("ok"):
                    woken.append(run.run_id)
            except Exception:  # noqa: BLE001
                continue
        return woken

    async def _execute_turn_on_child(
        self,
        child_st: Any,
        run: SubagentRunState,
        prompt: str,
        *,
        max_steps: int,
        timeout_s: float,
        max_tokens: int | None,
        temperature: float,
    ) -> None:
        """Execute one full streaming turn on ``child_st`` via ``AgentLoop`` or ``agent_runner``."""
        child_tid = child_st.thread_id
        store = getattr(self.kernel, "store", None)
        archive = getattr(self.kernel, "archive", None)
        turn_id = f"turn_{uuid.uuid4().hex[:20]}"
        child_st.turn_index += 1
        step = child_st.turn_index

        if store is not None and hasattr(store, "create_turn"):
            try:
                store.create_turn(
                    {
                        "turn_id": turn_id,
                        "thread_id": child_tid,
                        "status": "running",
                        "checkpoint_ref": "",
                        "prompt": prompt,
                        "seq_start": store.head_seq(child_tid) + 1,
                    }
                )
            except Exception:  # noqa: BLE001
                pass
        child_st.active_turn_id = turn_id
        self.kernel._emit(
            child_tid,
            "turn.started",
            {"turn_id": turn_id, "step": step, "prompt": prompt},
        )

        async def _run_body() -> None:
            agent_runner = getattr(self.kernel, "agent_runner", None)
            if agent_runner is not None:
                t0 = time.perf_counter()
                res = await agent_runner(
                    thread=child_st,
                    turn_id=turn_id,
                    prompt=prompt,
                    rendered=child_st.engine.render(),
                    tools=child_st.registry.schema(),
                    registry=child_st.registry,
                    kernel=self.kernel,
                )
                if asyncio.iscoroutine(res):
                    res = await res
                res_dict = res or {}
                asst_txt = str(res_dict.get("assistant_text") or "").strip()
                asst_id = f"itm_{uuid.uuid4().hex[:16]}"
                self.kernel._emit(
                    child_tid,
                    "item.started",
                    {"turn_id": turn_id, "item_id": asst_id, "kind": "assistant_message"},
                )
                if asst_txt:
                    self.kernel._emit(
                        child_tid,
                        "item.delta",
                        {
                            "turn_id": turn_id,
                            "item_id": asst_id,
                            "kind": "assistant_message",
                            "delta": {"text": asst_txt},
                        },
                    )
                self.kernel._emit(
                    child_tid,
                    "item.completed",
                    {
                        "turn_id": turn_id,
                        "item_id": asst_id,
                        "kind": "assistant_message",
                        "status": "completed",
                        "text": asst_txt,
                    },
                )

                tcalls = list(res_dict.get("tool_calls") or [])
                outputs: list[str] = []
                tool_step = step
                for idx, tc in enumerate(tcalls):
                    t_name = str(tc.get("name") or "")
                    t_args = tc.get("args") or {}
                    tc_id = f"itm_{uuid.uuid4().hex[:16]}"
                    self.kernel._emit(
                        child_tid,
                        "item.started",
                        {
                            "turn_id": turn_id,
                            "item_id": tc_id,
                            "kind": "tool_call",
                            "status": "running",
                            "tool_name": t_name,
                            "args": t_args,
                        },
                    )
                    t_res = tc.get("result")
                    if t_res is None:
                        dispatched = await child_st.registry.dispatch(
                            t_name, t_args, thread=child_st, turn=turn_id, run_hooks=False
                        )
                        t_res = dispatched.to_dict()
                    out_s = str(t_res.get("output") or t_res.get("error") or "")
                    ok_flag = bool(t_res.get("ok", t_res.get("exit_code", 0) == 0))
                    tool_step += 1 if idx > 0 else 0
                    meta = TurnMeta(
                        step=tool_step,
                        raw_chars=len(out_s),
                        tool_name=t_name,
                        ok=ok_flag,
                        has_error=not ok_flag,
                        is_edit=bool(t_res.get("is_edit")),
                        file_paths=list(t_res.get("file_paths") or []),
                    )
                    if archive is not None:
                        try:
                            archive.archive_step(child_tid, meta, out_s)
                        except Exception:  # noqa: BLE001
                            pass
                    self.kernel._emit(
                        child_tid,
                        "item.completed",
                        {
                            "turn_id": turn_id,
                            "item_id": tc_id,
                            "kind": "tool_call",
                            "status": "completed",
                            "tool_name": t_name,
                            "args": t_args,
                            "result": t_res,
                        },
                    )
                    if t_res.get("output"):
                        outputs.append(f"[{t_name}] {str(t_res['output'])[:600]}")

                turn_msgs: list[dict[str, Any]] = [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": asst_txt},
                ]
                child_st.engine.append_turn(
                    {"messages": turn_msgs},
                    TurnMeta(
                        step=step,
                        raw_chars=len(prompt) + len(asst_txt),
                        tool_name=tcalls[-1].get("name") if tcalls else None,
                        ok=True,
                    ),
                )
                usage_raw = res_dict.get("usage") or {}
                usage = TokenUsage(
                    prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
                    cached_tokens=int(usage_raw.get("cached_tokens") or 0),
                    uncached_tokens=int(usage_raw.get("uncached_tokens") or 0),
                    cache_write_tokens=int(usage_raw.get("cache_write_tokens") or 0),
                    completion_tokens=int(usage_raw.get("completion_tokens") or 0),
                )
                elapsed_s = max(time.perf_counter() - t0, 0.001)
                tel = self.kernel._build_telemetry(
                    child_st,
                    usage,
                    record_llm_call=True,
                    generation_ms=max(1, round(elapsed_s * 1000)),
                )
                self.kernel._emit(
                    child_tid,
                    "item.completed",
                    {
                        "turn_id": turn_id,
                        "item_id": f"itm_tel_{uuid.uuid4().hex[:12]}",
                        "kind": "telemetry",
                        "status": "completed",
                        "telemetry": tel,
                    },
                )
                if outputs and asst_txt:
                    run.result_text = f"{asst_txt}\n\n" + "\n".join(outputs)
                else:
                    run.result_text = asst_txt or "\n".join(outputs) or "(completed)"
                return

            resolved = await self.kernel.resolve_provider_and_transport(
                model=child_st.model,
                protocol=child_st.provider_protocol,
                provider=child_st.provider,
                workspace_root=child_st.workspace_root,
                thread_id=child_st.thread_id,
                cache_key=child_st.thread_id,
            )
            if resolved is not None:
                from .agent_loop import AgentLoop

                cfg, transport = resolved
                loop = AgentLoop(
                    kernel=self.kernel,
                    transport=transport,
                    model=cfg.model,
                    max_steps=max_steps,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                await loop.run_turn(child_st, turn_id, prompt, step)
                if not run.result_text:
                    for msg in reversed(child_st.engine.ledger):
                        if msg.get("role") == "assistant" and msg.get("content"):
                            run.result_text = str(msg["content"]).strip()
                            break
                if not run.result_text:
                    run.result_text = "(completed)"
                return

            # Deterministic offline fallback when no LLM provider is configured.
            fallback_txt = (
                f"[subagent:{run.profile}] {prompt} (tools={','.join(run.allowed_tools)})"
            )
            fb_id = f"itm_{uuid.uuid4().hex[:16]}"
            self.kernel._emit(
                child_tid,
                "item.started",
                {"turn_id": turn_id, "item_id": fb_id, "kind": "assistant_message"},
            )
            self.kernel._emit(
                child_tid,
                "item.delta",
                {
                    "turn_id": turn_id,
                    "item_id": fb_id,
                    "kind": "assistant_message",
                    "delta": {"text": fallback_txt},
                },
            )
            self.kernel._emit(
                child_tid,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": fb_id,
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": fallback_txt,
                },
            )
            child_st.engine.append_turn(
                {
                    "messages": [
                        {"role": "user", "content": prompt},
                        {"role": "assistant", "content": fallback_txt},
                    ]
                },
                TurnMeta(step=step, raw_chars=len(fallback_txt), ok=True),
            )
            run.result_text = fallback_txt

        final_status = "completed"
        try:
            await asyncio.wait_for(_run_body(), timeout=max(0.5, float(timeout_s)))
            run.status = "completed"
        except asyncio.CancelledError:
            final_status = "cancelled"
            run.status = "cancelled"
        except TimeoutError:
            final_status = "failed"
            run.status = "failed"
            run.timed_out = True
            run.error = f"subagent timed out after {timeout_s}s"
        except Exception as exc:  # noqa: BLE001
            final_status = "failed"
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
        finally:
            if child_st.active_turn_id == turn_id:
                child_st.active_turn_id = None
            cur_task = asyncio.current_task()
            if getattr(child_st, "active_task", None) is cur_task:
                child_st.active_task = None
            if run._task is cur_task:
                run._task = None
            run.current_tool = None
            if final_status != "completed":
                if store is not None and hasattr(store, "cancel_pending_approvals_for_turn"):
                    try:
                        store.cancel_pending_approvals_for_turn(
                            child_tid,
                            turn_id,
                            client_id=(
                                "subagent_timeout" if run.timed_out else f"subagent_{final_status}"
                            ),
                        )
                    except Exception:  # noqa: BLE001
                        pass
                pending_decisions = getattr(child_st, "pending_decisions", None)
                if isinstance(pending_decisions, dict):
                    for fut in list(pending_decisions.values()):
                        if not fut.done():
                            fut.cancel()
                    pending_decisions.clear()
                for fut_attr in (
                    "pending_plan_futures",
                    "pending_question_futures",
                    "pending_secret_prompt_futures",
                ):
                    futs = getattr(child_st, fut_attr, None)
                    if isinstance(futs, dict):
                        for fut in list(futs.values()):
                            if not fut.done():
                                fut.cancel()
                        futs.clear()
                if hasattr(child_st, "pending_plan_approval"):
                    child_st.pending_plan_approval = None
                if hasattr(child_st, "pending_question"):
                    child_st.pending_question = None
                if hasattr(child_st, "pending_secret_prompt"):
                    child_st.pending_secret_prompt = None
            head = store.head_seq(child_tid) if store is not None else 0
            if store is not None and hasattr(store, "finish_turn"):
                try:
                    store.finish_turn(turn_id, final_status, head)
                except Exception:  # noqa: BLE001
                    pass
            if final_status == "completed":
                self.kernel._emit(
                    child_tid,
                    "turn.completed",
                    {"turn_id": turn_id, "step": step, "prompt": prompt},
                )
            elif final_status == "cancelled":
                self.kernel._emit(
                    child_tid,
                    "turn.cancelled",
                    {"turn_id": turn_id, "thread_id": child_tid},
                )
            else:
                self.kernel._emit(
                    child_tid,
                    "error",
                    {
                        "turn_id": turn_id,
                        "kind": "error",
                        "status": "completed",
                        "error": {"type": "SubagentError", "message": run.error or "failed"},
                    },
                )
            if hasattr(self.kernel, "_emit_global"):
                self.kernel._emit_global("thread.updated", {"thread_id": child_tid})
            sandbox = getattr(child_st, "sandbox", None)
            if sandbox is not None:
                await sandbox.cleanup()
            if final_status == "failed":
                existing_turns = getattr(child_st.engine, "_turns", ())
                if prompt and not any(getattr(t, "step", None) == step for t in existing_turns):
                    try:
                        child_st.engine.append_turn(
                            {
                                "messages": [
                                    {"role": "user", "content": prompt},
                                    {
                                        "role": "assistant",
                                        "content": (
                                            f"[Previous turn failed before completion: {run.error or 'failed'}]"
                                        ),
                                    },
                                ]
                            },
                            TurnMeta(step=step, raw_chars=len(prompt), ok=False),
                        )
                    except Exception:  # noqa: BLE001
                        pass
            if final_status != "completed":
                sandbox_session = getattr(child_st, "sandbox_session", None)
                if sandbox_session is not None and sandbox_session is not sandbox:
                    await sandbox_session.cleanup()
                task_mgr = getattr(self.kernel, "task_manager", None)
                if task_mgr is not None and hasattr(task_mgr, "cleanup_thread"):
                    await task_mgr.cleanup_thread(child_tid, include_daemons=False)
                await self.cleanup_thread(child_tid)
            self._refresh_pending_approvals_locked(child_tid, run)
            if final_status != "cancelled" and run.pending_messages:
                queued_batch = list(run.pending_messages)
                run.pending_messages.clear()
                next_prompt = "\n\n".join(queued_batch)
                run.status = "running"
                run.error = None
                run.timed_out = False
                run.turns_count += 1
                self._notify(run)
                next_task = asyncio.create_task(
                    self._execute_turn_on_child(
                        child_st,
                        run,
                        next_prompt,
                        max_steps=max_steps,
                        timeout_s=timeout_s,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    )
                )
                run._task = next_task
                child_st.active_task = next_task
            else:
                run.ended_at = time.time()
                run.ended_mono = time.monotonic()
                run.done_event.set()
                self._notify(run)
                if (
                    run._auto_wake_parent
                    and not run._result_consumed_by_parent
                    and run.status in ("completed", "failed")
                    and hasattr(self.kernel, "_enqueue_subagent_notice")
                ):
                    handle = run.name or _slugify_handle(run.role or run.profile)
                    out_raw = run.result_text or ""
                    if len(out_raw) > SUBAGENT_RESULT_INLINE_CHARS:
                        out_raw = (
                            out_raw[:SUBAGENT_RESULT_INLINE_CHARS].rstrip() + "\n... [truncated]"
                        )
                    self.kernel._enqueue_subagent_notice(
                        run.thread_id,
                        {
                            "run_id": run.run_id,
                            "name": handle,
                            "role": run.role,
                            "profile": run.profile,
                            "model": run.model,
                            "provider": run.provider,
                            "child_thread_id": run.child_thread_id,
                            "status": run.status,
                            "elapsed_s": run.duration_s(),
                            "output": out_raw,
                            "error": run.error,
                        },
                    )

    def on_child_turn_started(self, child_st: Any, turn_id: str) -> None:
        """Sync ``SubagentRunState`` when a user starts a turn directly on a child thread."""
        run = self.get_run(child_st.subagent_run_id) if child_st.subagent_run_id else None
        if run is None:
            return
        self._runs[run.run_id] = run
        self._attach_child_listener(child_st.thread_id, run)
        run.done_event.clear()
        run.status = "running"
        run.result_text = ""
        run.error = None
        run.timed_out = False
        run.current_tool = None
        run.ended_at = None
        run.ended_mono = None
        run.started_mono = time.monotonic()
        run.turns_count += 1
        self._notify(run)

    def on_child_turn_finished(
        self,
        child_st: Any,
        turn_id: str,
        *,
        status: str,
        error: str | None = None,
    ) -> None:
        """Sync ``SubagentRunState`` when a direct child-thread turn finishes or cancels."""
        run = self.get_run(child_st.subagent_run_id) if child_st.subagent_run_id else None
        if run is None:
            return
        run.status = status
        run.error = error
        run.current_tool = None
        self._refresh_pending_approvals_locked(child_st.thread_id, run)
        run.ended_at = time.time()
        run.ended_mono = time.monotonic()
        run.done_event.set()
        self._notify(run)

    def _hydrate_run_from_dict(self, row: dict[str, Any]) -> SubagentRunState:
        """Reconstruct a ``SubagentRunState`` from a persisted SQLite row."""
        run = SubagentRunState(
            run_id=str(row["run_id"]),
            thread_id=str(row.get("parent_thread_id") or row.get("thread_id") or ""),
            profile=str(row.get("profile") or "explore"),
            role=str(row.get("role") or row.get("name") or "subagent"),
            name=str(row.get("name") or ""),
            goal=str(row.get("goal") or ""),
            child_thread_id=str(row.get("child_thread_id") or ""),
            status=str(row.get("status") or "completed"),
            workspace_mode=str(row.get("workspace_mode") or "inherit"),
            worktree_path=row.get("worktree_path"),
            result_text=str(row.get("result_text") or ""),
            error=row.get("error"),
            tool_calls_count=int(row.get("tool_calls_count") or 0),
            turns_count=int(row.get("turns_count") or 1),
            model=str(row.get("model") or ""),
            started_at=float(row.get("started_at") or time.time()),
            ended_at=row.get("ended_at"),
            allowed_tools=list(row.get("allowed_tools") or []),
        )
        if run.status != "running":
            run.done_event.set()
        return run

    def get_run(self, run_id: str) -> SubagentRunState | None:
        """Return an in-memory or persisted ``SubagentRunState`` by ``run_id``."""
        run = self._runs.get(run_id)
        if run is not None:
            return run
        store = getattr(self.kernel, "store", None)
        if store is not None and hasattr(store, "get_subagent_run"):
            row = store.get_subagent_run(run_id)
            if row is not None:
                hydrated = self._hydrate_run_from_dict(row)
                self._runs[run_id] = hydrated
                return hydrated
        return None

    def get_run_by_child_thread(self, child_thread_id: str) -> SubagentRunState | None:
        """Return the ``SubagentRunState`` owning ``child_thread_id``, if any."""
        live = self._find_live_run_by_child_thread(child_thread_id)
        if live is not None:
            return live
        store = getattr(self.kernel, "store", None)
        if store is not None and hasattr(store, "get_subagent_run_by_child_thread"):
            row = store.get_subagent_run_by_child_thread(child_thread_id)
            if row is not None:
                hydrated = self._hydrate_run_from_dict(row)
                self._runs[hydrated.run_id] = hydrated
                return hydrated
        return None

    def get_meta_for_child_thread(self, child_thread_id: str) -> dict[str, Any] | None:
        """Return compact subagent metadata for ``_thread_snapshot``."""
        run = self.get_run_by_child_thread(child_thread_id)
        return run.to_meta() if run is not None else None

    def find_run_by_name(self, parent_thread_id: str, name: str) -> SubagentRunState | None:
        """Find a subagent run under ``parent_thread_id`` by its ``@name`` handle."""
        target = str(name or "").strip().lstrip("@").lower()
        if not target:
            return None
        for run in self.list_run_states(parent_thread_id):
            if (run.name or "").lower() == target or run.run_id == name:
                return run
        return None

    def list_run_states(
        self, thread_id: str | None = None, *, include_finished: bool = True
    ) -> list[SubagentRunState]:
        """Merge live in-memory runs with persisted SQLite runs."""
        by_id: dict[str, SubagentRunState] = {}
        store = getattr(self.kernel, "store", None)
        if store is not None and hasattr(store, "list_subagent_runs"):
            try:
                for row in store.list_subagent_runs(thread_id, include_finished=include_finished):
                    rid = str(row["run_id"])
                    if rid not in self._runs:
                        by_id[rid] = self._hydrate_run_from_dict(row)
            except Exception:  # noqa: BLE001
                pass
        for rid, run in self._runs.items():
            if thread_id and run.thread_id != thread_id:
                continue
            if not include_finished and run.status != "running":
                continue
            by_id[rid] = run
        items = list(by_id.values())
        items.sort(key=lambda r: r.started_at, reverse=True)
        return items

    def list_runs(
        self, thread_id: str | None = None, *, include_finished: bool = True
    ) -> list[dict[str, Any]]:
        """List subagent runs as serialized dicts, sorted newest-first."""
        return [
            r.to_dict() for r in self.list_run_states(thread_id, include_finished=include_finished)
        ]

    async def wait_run(self, run_id: str, *, timeout_s: float = 30.0) -> dict[str, Any]:
        """Wait up to ``timeout_s`` for a subagent run to complete."""
        run = self.get_run(run_id)
        if run is None:
            raise KeyError(f"unknown run_id: {run_id}")
        wait_timed_out = False
        if not run.done_event.is_set():
            try:
                await asyncio.wait_for(run.done_event.wait(), timeout=max(0.1, float(timeout_s)))
            except TimeoutError:
                wait_timed_out = True
        if not wait_timed_out and run.status in ("completed", "failed", "cancelled"):
            self._consume_parent_notice(run)
        output_view = run.result_text
        if len(output_view) > SUBAGENT_RESULT_INLINE_CHARS and run.child_thread_id:
            head = output_view[:2_500].rstrip()
            tail = output_view[-1_500:].lstrip()
            omitted = len(output_view) - len(head) - len(tail)
            output_view = (
                f"{head}\n\n"
                f"... [subagent output spilled ({omitted} chars omitted / total {len(output_view)} chars). "
                f'Call read_conversation(thread_id="{run.child_thread_id}", action="outline"|"search"|"read") '
                f"to inspect full child transcript & tool logs] ...\n\n"
                f"{tail}"
            )
        out: dict[str, Any] = {
            "ok": run.status == "completed" or (wait_timed_out and run.status == "running"),
            "backgrounded": wait_timed_out and run.status == "running",
            "timed_out": bool(wait_timed_out or run.timed_out),
            "wait_timed_out": wait_timed_out,
            "execution_timed_out": run.timed_out,
            "child_thread_id": run.child_thread_id,
            "run": run.to_dict(),
            "output": output_view,
            "error": run.error,
        }
        if wait_timed_out and run.status == "running":
            out["message"] = (
                "Subagent is still running in the background (not cancelled). "
                "End your turn or continue other work—the system will automatically "
                "wake you with its result upon completion."
            )
        return out

    def _consume_parent_notice(self, run: SubagentRunState) -> None:
        run._result_consumed_by_parent = True
        threads = getattr(self.kernel, "threads", None)
        parent = threads.get(run.thread_id) if isinstance(threads, dict) else None
        notices = getattr(parent, "pending_subagent_notices", None) if parent is not None else None
        if isinstance(notices, list) and notices:
            parent.pending_subagent_notices = [n for n in notices if n.get("run_id") != run.run_id]

    async def cleanup_worktree(self, run_id: str) -> dict[str, Any]:
        """Remove a subagent run's detached Git worktree if it still exists."""
        run = self.get_run(run_id)
        if run is None:
            raise KeyError(f"unknown run_id: {run_id}")
        if not run.worktree_path:
            return {"ok": True, "cleaned": False, "run": run.to_dict()}
        parent_st = self.kernel.threads.get(run.thread_id)
        parent_ws = getattr(parent_st, "workspace_root", None)
        if not parent_ws:
            store = getattr(self.kernel, "store", None)
            if store is not None and hasattr(store, "get_thread"):
                row = store.get_thread(run.thread_id)
                if isinstance(row, dict):
                    parent_ws = row.get("workspace_root")
        cleaned = False
        if parent_ws:
            cleaned = await asyncio.to_thread(
                _remove_child_worktree, str(parent_ws), run.worktree_path
            )
        run.worktree_path = None
        run.workspace_mode = "inherit"
        self._notify(run)
        return {"ok": True, "cleaned": cleaned, "run": run.to_dict()}

    async def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Cancel a running subagent run and clean up any isolated worktree."""
        run = self.get_run(run_id)
        if run is None:
            raise KeyError(f"unknown run_id: {run_id}")
        self._consume_parent_notice(run)
        if run.status == "running":
            run.status = "cancelled"
            if run._task is not None and not run._task.done():
                run._task.cancel()
                try:
                    await run._task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            child_st = self.kernel.threads.get(run.child_thread_id)
            if child_st is not None and child_st.active_task and not child_st.active_task.done():
                await self.kernel._rpc_turn_cancel({"thread_id": run.child_thread_id})
            run.done_event.set()
            if run.worktree_path:
                await self.cleanup_worktree(run_id)
            else:
                self._notify(run)
        return {"ok": True, "cancelled": True, "run": run.to_dict()}

    async def cleanup_thread(self, thread_id: str) -> int:
        """Cancel all running subagents owned by ``thread_id``."""
        targets = [
            r for r in self._runs.values() if r.thread_id == thread_id and r.status == "running"
        ]
        for r in targets:
            await self.cancel_run(r.run_id)
        return len(targets)

    async def shutdown(self) -> int:
        """Cancel all active subagent runs during kernel shutdown."""
        running = [r for r in self._runs.values() if r.status == "running"]
        for r in running:
            await self.cancel_run(r.run_id)
        return len(running)


__all__ = ["SubagentManager", "SubagentRunState"]
