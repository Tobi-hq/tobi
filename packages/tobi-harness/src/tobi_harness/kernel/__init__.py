"""The Tobi microkernel: thread/turn lifecycle, event sequencing, and RPC dispatch."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import weakref
from collections.abc import Awaitable, Callable
from typing import Any

from tobi_core.cost import PricingResolver
from tobi_core.types import CompactConfig

from ..app_server.methods import RpcMethodsMixin
from ..automations import AutomationEngine, DaemonManager
from ..errors import RpcError, method_not_found
from ..hooks import HookRegistry
from ..plugins import (
    MarketplaceManager,
    PluginEnvManager,
    PluginHostSupervisor,
    PluginSecretStore,
    SlotRegistry,
    ThemeRegistry,
)
from ..sandbox.session import SandboxBackendRegistry
from ..stores.archive_store import ArchiveStore
from ..stores.session_store import SessionStore
from ..tools.registry import ToolSpec
from ..transport.http_ws import PluginUiTokenManager
from .approval_rules import ApprovalRuleStore
from .automations_bridge import KernelAutomationsMixin
from .interactive_tools import KernelInteractiveToolsMixin
from .model_tools import KernelModelToolsMixin
from .plan_mode import KernelPlanModeMixin
from .prefix_plugins import KernelPrefixPluginsMixin
from .state import (
    _MUTATING_SANDBOX_SWITCH,
    EventCallback,
    ThreadState,
    _iso_now,
    _run_git,
    _uid,
)
from .thread_continuation import KernelThreadContinuationMixin
from .threads import KernelThreadsMixin
from .turn_approvals import KernelApprovalsMixin
from .turn_attachments import KernelAttachmentsMixin
from .turn_builders import KernelBuildersMixin
from .turns import KernelTurnsMixin

_SECRET_REDACT_RE = re.compile(
    r"(?i)(?:sk-[a-z0-9_-]{8,}|bearer\s+[a-z0-9._-]{8,}|(?:api[_-]?key|secret|token|password)\s*[:=]\s*\S+)"
)


def _sanitize_event_text(raw: Any, *, max_len: int = 240) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    redacted = _SECRET_REDACT_RE.sub("[REDACTED]", text)
    if len(redacted) > max_len:
        return redacted[:max_len] + "…"
    return redacted


class ServerKernel(
    RpcMethodsMixin,
    KernelPrefixPluginsMixin,
    KernelAutomationsMixin,
    KernelThreadsMixin,
    KernelThreadContinuationMixin,
    KernelAttachmentsMixin,
    KernelApprovalsMixin,
    KernelPlanModeMixin,
    KernelInteractiveToolsMixin,
    KernelModelToolsMixin,
    KernelBuildersMixin,
    KernelTurnsMixin,
):
    """Microkernel coordinating threads, turns, tools, plugins, sandboxes, and RPC dispatch."""

    _live_kernels: weakref.WeakSet[ServerKernel] = weakref.WeakSet()

    def __init__(
        self,
        *,
        store: SessionStore | None = None,
        archive: ArchiveStore | None = None,
        pricing_resolver: PricingResolver | None = None,
        extra_tools: list[ToolSpec] | None = None,
        compact_config: CompactConfig | None = None,
        agent_runner: Callable[..., Awaitable[Any]] | None = None,
        workspace_root: str | None = None,
    ) -> None:
        self.store = store or SessionStore()
        live_turns = {
            st.active_turn_id
            for k in list(self._live_kernels)
            for st in k.threads.values()
            if st.active_turn_id and st.active_task is not None and not st.active_task.done()
        }
        live_subs = {
            rid
            for k in list(self._live_kernels)
            if hasattr(k, "subagent_manager")
            for rid, rec in getattr(k.subagent_manager, "_runs", {}).items()
            if getattr(rec, "status", None) == "running"
            and getattr(rec, "task", None) is not None
            and not rec.task.done()
        }
        if hasattr(self.store, "reconcile_orphaned_runs"):
            self.store.reconcile_orphaned_runs(
                active_turn_ids=live_turns,
                active_subagent_ids=live_subs,
            )
        self._live_kernels.add(self)
        self.archive = archive or ArchiveStore()
        self.approval_rules = ApprovalRuleStore()
        self.default_workspace = workspace_root or os.getcwd()
        if pricing_resolver is not None:
            self.pricing_resolver = pricing_resolver
        else:
            from ..paths import pricing_cache_path
            from ..providers.pricing import load_pricing_overrides

            self.pricing_resolver = PricingResolver(
                user_overrides=load_pricing_overrides(self.default_workspace),
                remote_cache_path=pricing_cache_path(),
            )
        self.extra_tools = extra_tools or []
        self.compact_config = compact_config or CompactConfig()
        self.agent_runner = agent_runner
        self.threads: dict[str, ThreadState] = {}
        self.hook_registry = HookRegistry()
        self.plugin_scopes: list[Any] = []
        from ..plugins import PluginManager

        self.plugin_manager = PluginManager(hook_registry=self.hook_registry)
        self.secret_store = PluginSecretStore()
        self.env_manager = PluginEnvManager()
        self.marketplace = MarketplaceManager(
            env_manager=self.env_manager,
            secret_store=self.secret_store,
        )
        self.plugin_host = PluginHostSupervisor(
            on_stream_chunk=self._on_plugin_stream_chunk,
            on_ui_updated=self._on_plugin_ui_updated,
            on_log=self._on_plugin_log,
            on_thread_read=self._on_plugin_thread_read,
            on_crash=self._on_plugin_host_crash,
            on_trigger_event=self._on_plugin_trigger_event,
            on_sandbox_sync_updated=self._on_sandbox_sync_updated,
            on_sandbox_pty_output=self._on_sandbox_pty_output,
            on_sandbox_pty_exit=self._on_sandbox_pty_exit,
        )
        self.sandbox_registry = SandboxBackendRegistry(register_builtin=True)
        self.theme_registry = ThemeRegistry()
        self.slot_registry = SlotRegistry()
        self.plugin_ui_tokens = PluginUiTokenManager()
        self._stable_generation: int = 0
        self._stable_load_errors: list[dict[str, str]] = []
        self._global_subscribers: list[Callable[[str, dict[str, Any]], Any]] = []
        self.automations = AutomationEngine(
            self.store,
            workspace_root=self.default_workspace,
            run_executor=self._automation_run_executor,
            worktree_create=self._automation_worktree_create,
            worktree_apply=self._automation_worktree_apply,
            worktree_remove=self._automation_worktree_remove,
            cancel_turn_fn=self._automation_cancel_turn,
            sink_invoker=self._automation_invoke_sink,
            available_sinks_fn=self.plugin_host.list_sinks,
            secret_lookup=self._lookup_automation_secret,
            emit_event=self._emit_global,
        )
        self.daemon = DaemonManager()
        from ..sandbox.pty_terminal import TerminalManager

        self.terminals = TerminalManager(
            on_output=lambda tid, data: self._emit_global(
                "terminal.output", {"terminal_id": tid, "data": data}
            ),
            on_exit=lambda tid, code: self._emit_global(
                "terminal.exit", {"terminal_id": tid, "exit_code": code}
            ),
        )
        self._proxied_terminals: dict[str, dict[str, Any]] = {}
        self.mcp_servers: list[dict[str, Any]] = []
        self.commands: dict[str, dict[str, Any]] = {}
        self._btw_tasks: dict[str, asyncio.Task[Any]] = {}
        self._title_tasks: dict[str, asyncio.Task[Any]] = {}
        self.title_generator_override: Any = None
        from ..plugins import AgentPluginHookRunner, PluginMcpManager
        from ..providers.plugin_bridge import PluginProviderManager
        from ..runtime import BackgroundTaskManager, SubagentManager, SwarmBoard

        self.agent_hook_runner = AgentPluginHookRunner()
        self.plugin_mcp = PluginMcpManager()
        self._agent_plugins_synced: bool = False
        self.provider_plugins = PluginProviderManager(self)
        self.task_manager = BackgroundTaskManager(on_update=self._on_task_updated)
        self.subagent_manager = SubagentManager(kernel=self, on_update=self._on_subagent_updated)
        self.swarm_board = SwarmBoard(kernel=self)
        self._register_core_commands()

    def _on_task_updated(self, thread_id: str, task: dict[str, Any]) -> None:
        if thread_id in self.threads:
            self._emit(thread_id, "task.updated", {"thread_id": thread_id, "task": task})

    def _on_subagent_updated(self, thread_id: str, run: dict[str, Any]) -> None:
        try:
            self.store.upsert_subagent_run(run)
        except Exception:  # noqa: BLE001
            pass
        if thread_id in self.threads:
            self._emit(thread_id, "subagent.updated", {"thread_id": thread_id, "run": run})
        self._emit_global("subagent.updated", {"thread_id": thread_id, "run": run})

    # =====================================================================
    # Subscription & event fan-out
    # =====================================================================
    def subscribe(self, thread_id: str, callback: EventCallback) -> Callable[[], None]:
        """Subscribe to persisted events for ``thread_id`` and return an unsubscribe handle."""
        st = self._require_thread(thread_id)
        if callback not in st.subscribers:
            st.subscribers.append(callback)

        def _unsub() -> None:
            if callback in st.subscribers:
                st.subscribers.remove(callback)

        return _unsub

    def _emit(self, thread_id: str, event: str, payload: dict[str, Any]) -> int:
        """Persist event with a fresh seq_id BEFORE broadcasting (gapless)."""
        seq = self.store.append_event(thread_id, event, payload)
        envelope = {
            "thread_id": thread_id,
            "seq_id": seq,
            "replay": False,
            "timestamp": _iso_now(),
            "event": event,
            "payload": payload,
        }
        st = self.threads.get(thread_id)
        if st:
            if (
                st.run_id
                and event == "item.completed"
                and payload.get("kind") == "assistant_message"
            ):
                st.automation_assistant_text = str(payload.get("text") or "")
            for cb in list(st.subscribers):
                try:
                    res = cb(envelope)
                    if asyncio.iscoroutine(res):
                        asyncio.create_task(res)
                except Exception:  # noqa: BLE001
                    pass
        self._maybe_dispatch_plugin_lifecycle_event(
            thread_id, event, payload, envelope["timestamp"], st
        )
        return seq

    def _build_plugin_lifecycle_event(
        self,
        thread_id: str,
        event: str,
        payload: dict[str, Any],
        timestamp: str,
        st: ThreadState | None,
    ) -> tuple[str, dict[str, Any]] | None:
        """Map internal thread events to sanitized, read-only plugin lifecycle events."""
        title = st.title if st else None
        workspace = st.workspace_root if st else None
        base: dict[str, Any] = {
            "thread_id": thread_id,
            "thread_title": title,
            "workspace": workspace,
            "timestamp": timestamp,
        }
        if event == "turn.started":
            return (
                "turn.started",
                {**base, "turn_id": payload.get("turn_id")},
            )
        if event == "turn.completed":
            return (
                "turn.completed",
                {**base, "turn_id": payload.get("turn_id"), "status": "completed"},
            )
        if event in ("error", "turn.error"):
            err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            return (
                "turn.error",
                {
                    **base,
                    "turn_id": payload.get("turn_id"),
                    "error_type": str(err_obj.get("type") or payload.get("error_type") or "Error"),
                    "error_message": _sanitize_event_text(
                        err_obj.get("message") or payload.get("message") or ""
                    ),
                },
            )
        if event == "approval.requested":
            appr = payload.get("approval") if isinstance(payload.get("approval"), dict) else payload
            return (
                "approval.requested",
                {
                    **base,
                    "turn_id": appr.get("turn_id") or payload.get("turn_id"),
                    "approval_id": appr.get("approval_id"),
                    "tool_name": appr.get("tool_name") or appr.get("tool"),
                    "reason": _sanitize_event_text(appr.get("reason") or ""),
                },
            )
        if event == "question.requested":
            q = payload.get("question") if isinstance(payload.get("question"), dict) else payload
            questions = q.get("questions") if isinstance(q.get("questions"), list) else []
            return (
                "question.requested",
                {
                    **base,
                    "turn_id": q.get("turn_id") or payload.get("turn_id"),
                    "question_id": q.get("question_id"),
                    "title": _sanitize_event_text(q.get("title") or "", max_len=120),
                    "question_count": len(questions),
                },
            )
        if event == "item.completed" and payload.get("kind") == "tool_call":
            res_obj = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            exit_code = res_obj.get("exit_code")
            ok = bool(res_obj.get("ok", exit_code == 0 if isinstance(exit_code, int) else True))
            return (
                "tool.after",
                {
                    **base,
                    "turn_id": payload.get("turn_id"),
                    "item_id": payload.get("item_id"),
                    "tool_name": payload.get("tool_name") or payload.get("tool") or "",
                    "ok": ok,
                    "exit_code": exit_code if isinstance(exit_code, int) else None,
                },
            )
        return None

    def _maybe_dispatch_plugin_lifecycle_event(
        self,
        thread_id: str,
        event: str,
        payload: dict[str, Any],
        timestamp: str,
        st: ThreadState | None,
    ) -> None:
        host = getattr(self, "plugin_host", None)
        if host is None or not host.is_running:
            return
        mapped = self._build_plugin_lifecycle_event(thread_id, event, payload, timestamp, st)
        if mapped is None:
            return
        plugin_event, safe_payload = mapped
        if not host.has_event_subscribers(plugin_event):
            return
        with contextlib.suppress(RuntimeError):
            asyncio.create_task(host.dispatch_event(plugin_event, safe_payload))

    def subscribe_global(
        self, callback: Callable[[str, dict[str, Any]], Any]
    ) -> Callable[[], None]:
        """Subscribe to server-wide notifications (e.g. ``automation.*``)."""
        if callback not in self._global_subscribers:
            self._global_subscribers.append(callback)

        def _unsub() -> None:
            if callback in self._global_subscribers:
                self._global_subscribers.remove(callback)

        return _unsub

    def _emit_global(self, event: str, payload: dict[str, Any]) -> None:
        for cb in list(self._global_subscribers):
            try:
                res = cb(event, payload)
                if asyncio.iscoroutine(res):
                    asyncio.create_task(res)
            except Exception:  # noqa: BLE001
                pass

    async def resolve_provider_and_transport(
        self,
        *,
        model: str = "",
        protocol: str | None = None,
        api_key: str | None = None,
        api_base: str | None = None,
        provider: str | None = None,
        workspace_root: str | None = None,
        thread_id: str = "",
        cache_key: str | None = None,
    ) -> tuple[Any, Any] | None:
        """Resolve ``(ProviderConfig, ProviderTransport)`` across built-in and plugin providers."""
        return await self.provider_plugins.resolve_transport(
            model=model,
            protocol=protocol,
            api_key=api_key,
            api_base=api_base,
            provider=provider,
            workspace_root=workspace_root,
            thread_id=thread_id,
            cache_key=cache_key,
        )

    # =====================================================================
    # RPC dispatch
    # =====================================================================
    async def handle_rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Dispatch a JSON-RPC method name to the matching ``_rpc_*`` or ``ext.*`` handler."""
        params = params or {}
        handler = getattr(self, f"_rpc_{method.replace('.', '_')}", None)
        if handler is None:
            if method.startswith("ext."):
                return await self._dispatch_ext_rpc(method, params)
            raise method_not_found(method)
        result = handler(params)
        if asyncio.iscoroutine(result):
            result = await result
        return result

    async def handle_envelope(self, env: dict[str, Any]) -> dict[str, Any] | None:
        """Handle a full JSON-RPC envelope dict; returns a response envelope."""
        from ..transport import jsonrpc

        if env.get("method") == "session.authenticate":
            return jsonrpc.success(env.get("id"), {"authenticated": True})
        req_id = env.get("id")
        method = env.get("method", "")
        params = env.get("params") or {}
        try:
            result = await self.handle_rpc(method, params)
        except RpcError as exc:
            if req_id is None:
                return None
            return jsonrpc.error(req_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # noqa: BLE001
            if req_id is None:
                return None
            from ..errors import INTERNAL_ERROR

            return jsonrpc.error(req_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        if req_id is None:
            return None
        return jsonrpc.success(req_id, result)

    async def aclose(self) -> None:
        """Gracefully shut down tasks, subagents, schedulers, terminals, sandboxes, and plugins."""
        for st in list(self.threads.values()):
            turn_id = st.active_turn_id
            if st.active_task and not st.active_task.done():
                st.active_task.cancel()
                try:
                    await st.active_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            if turn_id:
                tr = self.store.get_turn(turn_id)
                if tr and tr.get("status") in ("running", "in_progress"):
                    seq = self._emit(
                        st.thread_id,
                        "turn.cancelled",
                        {
                            "turn_id": turn_id,
                            "thread_id": st.thread_id,
                            "reason": "server_restarted",
                        },
                    )
                    self.store.finish_turn(turn_id, "cancelled", seq)
                    if hasattr(self.store, "cancel_pending_approvals_for_turn"):
                        self.store.cancel_pending_approvals_for_turn(
                            st.thread_id, turn_id, client_id="server_shutdown"
                        )
            st.active_turn_id = None
            st.active_task = None
        for t in list(getattr(self, "_btw_tasks", {}).values()):
            t.cancel()
        for t in list(getattr(self, "_title_tasks", {}).values()):
            t.cancel()
        if hasattr(self, "task_manager"):
            await self.task_manager.shutdown()
        if hasattr(self, "subagent_manager"):
            await self.subagent_manager.shutdown()
        await self.automations.stop_scheduler()
        if hasattr(self, "provider_plugins"):
            await self.provider_plugins.aclose()
        if hasattr(self, "plugin_mcp"):
            await self.plugin_mcp.aclose()
        self.terminals.close_all()
        for st in list(self.threads.values()):
            if st.sandbox_session is not None and hasattr(st.sandbox_session, "destroy"):
                try:
                    await st.sandbox_session.destroy()
                except Exception:  # noqa: BLE001
                    pass
        await self.plugin_host.stop()
        await self.plugin_manager.aclose_all()

    async def shutdown(self) -> None:
        """Alias for ``aclose()`` used by server lifecycle hooks."""
        await self.aclose()

    def _register_core_commands(self) -> None:
        from ..app_server.commands import core_commands

        for cmd in core_commands():
            self.commands[cmd["name"]] = cmd


__all__ = [
    "ServerKernel",
    "ThreadState",
    "_run_git",
    "_uid",
    "_iso_now",
    "EventCallback",
    "_MUTATING_SANDBOX_SWITCH",
]
