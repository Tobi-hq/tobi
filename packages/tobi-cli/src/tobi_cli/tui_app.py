"""Codex / Pi-inspired full-screen Textual TUI for ``tobi``.

Provides an alt-screen workspace with:
  * scrollable conversation pane + visible mouse-draggable scrollbar
  * clickable/expandable ``▶ Ran N commands`` and compacted-context ``Collapsible`` cards
  * live slash-command & argument autocomplete anchored above the composer
  * inline interactive ``/theme`` (split-pane diff preview), ``/model``, and
    ``/permissions`` pickers, plus interactive ``approval.requested`` buttons
  * fixed bottom composer + persistent 2-line status footer
"""

from __future__ import annotations

import asyncio
import sys
from collections import deque
from typing import Any

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Collapsible, Input, Markdown, OptionList, Static

from . import __version__
from . import commands as command_mod
from .cli import DEFAULT_TUI_IDLE_TIMEOUT_S, resolve_turn_timeout
from .client import RpcError
from .tui import _SlashCommandCompleter
from .tui_commands import TuiCommandsMixin
from .tui_completions import TuiCompletionsMixin
from .tui_ops_panels import (
    AutomationsPanel,
    TasksAgentsPanel,
)
from .tui_pickers import (
    ApprovalDecided,
    ApprovalPanel,
    ModelSelected,
    PermissionsSelected,
    PickerCancelled,
    PlanApprovalDecided,
    PlanApprovalPanel,
    QuestionPanel,
    QuestionSubmitted,
    ResumePickerPanel,
    ThemeSelected,
    ThreadSelected,
    UndoTurnConfirmed,
)
from .tui_styles import (
    _TCSS,
    _get_selectable_console,
    _ImeSafeInput,
    _short_ws,
    _to_selectable_renderable,
    format_disconnect_summary,
    reset_windows_input_mode,
)
from .tui_turns import TuiTurnsMixin


class TobiTuiApp(TuiCompletionsMixin, TuiCommandsMixin, TuiTurnsMixin, App[int]):
    """Codex / Pi-style interactive Textual TUI driving an :class:`RpcClient`."""

    CSS = _TCSS
    BINDINGS = [
        ("ctrl+c", "interrupt_or_quit", "Interrupt / Quit"),
        ("ctrl+d", "quit_app", "Quit"),
    ]

    def __init__(
        self,
        client: Any,
        *,
        thread_id: str | None = None,
        workspace_root: str | None = None,
        snapshot: dict[str, Any] | None = None,
        initial_prompt: str | None = None,
        open_resume_picker: bool = False,
        initial_threads: list[dict[str, Any]] | None = None,
        turn_timeout_s: float | None = None,
    ) -> None:
        super().__init__()
        self.client = client
        self.thread_id = thread_id
        self.workspace_root = workspace_root
        self._snapshot: dict[str, Any] = dict(snapshot or {})
        self._initial_prompt = initial_prompt
        self._open_resume_picker = open_resume_picker
        self._initial_threads: list[dict[str, Any]] = list(initial_threads or [])
        self._commands_catalog: list[dict[str, Any]] = []
        self._providers_catalog: list[dict[str, Any]] = []
        self._provider_configured = False
        self._completer = _SlashCommandCompleter(
            lambda: self._commands_catalog,
            lambda: self._providers_catalog,
            lambda: [(k, "Syntax & UI theme") for k in sorted(self.available_themes.keys())],
        )
        self._history: list[str] = []
        self._history_idx: int = -1
        self._active_turn_task: asyncio.Task[Any] | None = None
        self._event_consumer_task: asyncio.Task[Any] | None = None
        self._local_turn_done: asyncio.Future[Any] | None = None
        self._optimistic_prompts: deque[str] = deque()
        self._optimistic_widgets: deque[Any] = deque()
        self._seen_seqs: set[int] = set()
        self._live_md: dict[str, Markdown] = {}
        self._live_streams: dict[str, Any] = {}
        self._live_reasoning: dict[str, tuple[Collapsible, Static, list[str], float]] = {}
        self._pending_by_item: dict[str, list[str]] = {}
        self._last_flush: dict[str, float] = {}
        self._last_telemetry: dict[str, Any] | None = None
        self._turn_start_ts: float = 0.0
        self._turn_last_activity_ts: float = 0.0
        self._turn_idle_timeout_s: float | None = resolve_turn_timeout(
            turn_timeout_s,
            workspace_root=workspace_root,
            default=DEFAULT_TUI_IDLE_TIMEOUT_S,
        )
        self._working_timer: Any = None
        self._working_active: bool = False
        self._preview_saved_theme: str | None = None
        self._pending_approval_id: str | None = None
        self._approval_future: asyncio.Future[str] | None = None
        self._pending_plan_approval: dict[str, Any] | None = None
        self._pending_question: dict[str, Any] | None = None
        self._plan_goal: str = ""
        self._plan_steps: list[dict[str, Any]] = []
        self._current_turn_id: str | None = None
        self._turn_history: list[tuple[str, str]] = []

        self._session_totals: dict[str, Any] = {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "output_tokens": 0,
            "kv_hit_rate": 0.0,
            "session_cost_usd": None,
        }
        self._current_cmd_group: Collapsible | None = None
        self._current_cmd_entries: list[tuple[str, dict[str, Any]]] = []
        self._current_cmd_seen_ids: set[str] = set()
        self._current_cmd_running: int = 0
        self._task_statuses: dict[str, str] = {}
        self._subagent_statuses: dict[str, str] = {}
        self._pending_review_runs: int = 0
        self._ops_notif_installed = False
        self._pending_attachments: list[dict[str, Any]] = []
        self._mention_items: dict[str, dict[str, Any]] = {}
        self._mention_mode: bool = False
        self._mention_search_seq: int = 0

    def compose(self) -> ComposeResult:
        yield Static(self._header_text(), id="header-bar")
        yield VerticalScroll(id="transcript")
        yield Static("", id="plan-bar")
        with Horizontal(id="bottom-strip"):
            yield Static("", id="working-bar")
            yield Button("↓ Back to bottom", id="back-to-bottom")
            yield Static("", id="bottom-spacer")
        with Horizontal(id="completions-box"):
            yield OptionList(id="cmd-completions")
            yield Static("", id="cmd-theme-preview")
        yield Vertical(id="picker-slot")
        with Horizontal(id="composer-row"):
            yield Static(">", id="composer-prompt")
            yield _ImeSafeInput(idle_placeholder="Ask Tobi to do anything", id="composer")
        yield Static(self._footer_text(), id="status-footer")

    def _ops_badge_markup(self) -> str:
        t_run = sum(1 for st in self._task_statuses.values() if st == "running")
        a_run = sum(1 for st in self._subagent_statuses.values() if st == "running")
        parts: list[str] = []
        if self._snapshot.get("plan_mode"):
            parts.append("[bold yellow]PLAN[/bold yellow]")
        if t_run > 0:
            parts.append(f"[cyan]tasks:{t_run}[/cyan]")
        if a_run > 0:
            parts.append(f"[magenta]agents:{a_run}[/magenta]")
        if self._pending_review_runs > 0:
            parts.append(f"[green]review:{self._pending_review_runs}[/green]")
        return ("  " + " [dim]·[/dim] ".join(parts)) if parts else ""

    def _header_text(self) -> str:
        ws = _short_ws(self.workspace_root)
        status = (
            "" if self._provider_configured else "  [yellow](no API key — run /connect)[/yellow]"
        )
        badges = self._ops_badge_markup()
        return f"[bold cyan]>_[/bold cyan] [bold]Tobi[/bold] [dim](v{__version__})[/dim]{status}{badges}\n[dim]{ws}[/dim]"

    def _footer_text(self) -> str:
        prov = self._snapshot.get("provider") or (
            "configured" if self._provider_configured else "offline"
        )
        model = str(self._snapshot.get("model") or "").strip() or "<unconfigured>"
        ws = _short_ws(self.workspace_root)
        tid = (self.thread_id or "-")[:16]
        sandbox = self._snapshot.get("sandbox_policy") or "workspace-write"
        kv_pct = float(self._session_totals.get("kv_hit_rate") or 0.0) * 100.0
        usd = self._session_totals.get("session_cost_usd")
        usd_s = f"${usd:.4f}" if isinstance(usd, (int, float)) else "n/a"
        att_tag = ""
        if self._pending_attachments:
            names = ", ".join(
                f"@{a.get('label') or a.get('ref')}" for a in self._pending_attachments[:3]
            )
            if len(self._pending_attachments) > 3:
                names += f" +{len(self._pending_attachments) - 3}"
            att_tag = f"  ·  [cyan]attached: {names}[/cyan]"
        line1 = f"[yellow]{prov}/{model}[/yellow]  ·  [green]{ws}[/green]  ·  {tid}{att_tag}"
        eff = str(self._snapshot.get("reasoning_effort") or "").strip()
        eff_s = f"  ·  effort:{eff}" if eff else ""
        line2 = (
            "/ commands  ·  @ mention  ·  ? shortcuts  ·  esc interrupt"
            f"     kv {kv_pct:.1f}%  ·  {usd_s}  ·  {sandbox}{eff_s}"
        )
        return f"{line1}\n{line2}"

    def _sync_plan_bar(self) -> None:
        try:
            bar = self.query_one("#plan-bar", Static)
        except Exception:  # noqa: BLE001
            return
        if not self._plan_steps:
            bar.update("")
            bar.styles.display = "none"
            return
        total = len(self._plan_steps)
        done = sum(1 for s in self._plan_steps if s.get("status") == "done")
        active = next((s for s in self._plan_steps if s.get("status") == "in_progress"), None)
        goal = self._plan_goal or "Plan"
        if len(goal) > 36:
            goal = goal[:33] + "..."
        msg = f"[bold yellow]Plan:[/bold yellow] {goal} · {done}/{total}"
        if active and active.get("title"):
            title = str(active["title"])
            if len(title) > 40:
                title = title[:37] + "..."
            msg += f" · [cyan]▸ {title}[/cyan]"
        bar.update(msg)
        bar.styles.display = "block"

    def _refresh_chrome(self) -> None:
        if not self.is_mounted:
            return
        try:
            self.query_one("#header-bar", Static).update(self._header_text())
            self.query_one("#status-footer", Static).update(self._footer_text())
        except Exception:  # noqa: BLE001
            return

    async def on_mount(self) -> None:
        if not self.is_headless:
            reset_windows_input_mode(getattr(self, "_driver", None))
        tr = self.query_one("#transcript", VerticalScroll)
        self.watch(tr, "scroll_y", self._sync_back_to_bottom)
        self.watch(tr, "max_scroll_y", self._sync_back_to_bottom)
        await self._refresh_catalog_and_provider()
        self._load_configured_theme()
        self._install_ops_notification_hook()
        await self._refresh_ops_badges()
        self._refresh_chrome()
        if self._open_resume_picker and self._initial_threads:
            await self._open_picker(ResumePickerPanel(self._initial_threads, self.thread_id))
            return
        replay = self._snapshot.get("replay_events")
        if isinstance(replay, list) and replay:
            await self._replay_events(replay)
        self._plan_goal = str(self._snapshot.get("plan_goal") or "")
        self._plan_steps = list(self._snapshot.get("plan_steps") or [])
        self._sync_plan_bar()
        if self._snapshot.get("active_turn_id") and not self._working_active:
            self._current_turn_id = str(self._snapshot["active_turn_id"])
            self._start_working_bar()
        else:
            self._current_turn_id = None
        pending_aps = self._snapshot.get("pending_approvals")
        if isinstance(pending_aps, list) and pending_aps:
            first_ap = pending_aps[0]
            if isinstance(first_ap, dict) and first_ap.get("approval_id"):
                self._pending_approval_id = str(first_ap["approval_id"])
                await self._open_picker(ApprovalPanel(first_ap))
        elif isinstance(self._snapshot.get("pending_plan_approval"), dict):
            pa = self._snapshot["pending_plan_approval"]
            if pa.get("approval_id"):
                self._pending_plan_approval = pa
                await self._open_picker(PlanApprovalPanel(pa))
        elif isinstance(self._snapshot.get("pending_question"), dict):
            pq = self._snapshot["pending_question"]
            if pq.get("question_id"):
                self._pending_question = pq
                await self._open_picker(QuestionPanel(pq))
        if hasattr(self.client, "next_event") and (
            self._event_consumer_task is None or self._event_consumer_task.done()
        ):
            self._event_consumer_task = asyncio.create_task(self._consume_live_events())
        self.query_one("#composer", Input).focus()
        if self._initial_prompt:
            await self._start_user_prompt(self._initial_prompt)

    async def on_unmount(self) -> None:
        if self._event_consumer_task is not None and not self._event_consumer_task.done():
            self._event_consumer_task.cancel()
            try:
                await self._event_consumer_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._flush_and_close_live_streams()

    def _install_ops_notification_hook(self) -> None:
        if self._ops_notif_installed or not hasattr(self.client, "_notification_handler"):
            return
        self._ops_notif_installed = True
        prev_handler = getattr(self.client, "_notification_handler", None)

        def _on_notif(envelope: dict[str, Any]) -> Any:
            self._handle_live_notification(envelope)
            if callable(prev_handler):
                return prev_handler(envelope)
            return None

        self.client._notification_handler = _on_notif

    def _handle_live_notification(self, envelope: dict[str, Any]) -> None:
        if not isinstance(envelope, dict):
            return
        method = str(envelope.get("method") or "")
        params = envelope.get("params") or {}
        if method == "thread.event" and isinstance(params, dict):
            ev_name = str(params.get("event") or "")
            payload = params.get("payload") or {}
        else:
            ev_name = method
            payload = params if isinstance(params, dict) else {}

        changed = False
        refresh_tasks_panel = False
        refresh_auto_panel = False

        if ev_name == "task.updated" and isinstance(payload, dict):
            tk = payload.get("task") if isinstance(payload.get("task"), dict) else payload
            tid = str((tk or {}).get("task_id") or "")
            st = str((tk or {}).get("status") or "")
            if tid:
                self._task_statuses[tid] = st
                changed = True
                refresh_tasks_panel = True
        elif ev_name == "subagent.updated" and isinstance(payload, dict):
            run = payload.get("run") if isinstance(payload.get("run"), dict) else payload
            rid = str((run or {}).get("run_id") or "")
            st = str((run or {}).get("status") or "")
            if rid:
                self._subagent_statuses[rid] = st
                changed = True
                refresh_tasks_panel = True
        elif ev_name.startswith("automation."):
            changed = True
            refresh_auto_panel = True
            self.call_later(self._refresh_ops_badges)

        if changed and self.is_mounted:
            self._refresh_chrome()
            try:
                slot = self.query_one("#picker-slot", Vertical)
                for child in slot.children:
                    if refresh_tasks_panel and isinstance(child, TasksAgentsPanel):
                        self.call_later(child.refresh_data)
                    elif refresh_auto_panel and isinstance(child, AutomationsPanel):
                        self.call_later(child.refresh_data)
            except Exception:  # noqa: BLE001
                pass

    async def _refresh_ops_badges(self) -> None:
        if self.thread_id:
            try:
                t_res = await self.client.call(
                    "task.list", {"thread_id": self.thread_id, "include_finished": False}
                )
                self._task_statuses = {
                    str(t.get("task_id")): str(t.get("status") or "running")
                    for t in ((t_res or {}).get("tasks") or [])
                    if isinstance(t, dict) and t.get("task_id")
                }
            except Exception:  # noqa: BLE001
                pass
            try:
                s_res = await self.client.call(
                    "subagent.list", {"thread_id": self.thread_id, "include_finished": False}
                )
                self._subagent_statuses = {
                    str(r.get("run_id")): str(r.get("status") or "running")
                    for r in ((s_res or {}).get("runs") or [])
                    if isinstance(r, dict) and r.get("run_id")
                }
            except Exception:  # noqa: BLE001
                pass
        try:
            r_params: dict[str, Any] = {"status": "needs_review", "limit": 50}
            if self.workspace_root:
                r_params["workspace_root"] = self.workspace_root
            a_res = await self.client.call("automation.run.list", r_params)
            self._pending_review_runs = len((a_res or {}).get("runs") or [])
        except Exception:  # noqa: BLE001
            pass
        if self.is_mounted:
            self._refresh_chrome()

    def _load_configured_theme(self) -> None:
        try:
            from tobi_harness.providers import load_config

            saved = load_config(workspace_root=self.workspace_root).get("theme")
            if isinstance(saved, str) and saved in self.available_themes:
                self.theme = saved
        except Exception:  # noqa: BLE001
            pass

    async def _refresh_catalog_and_provider(self) -> None:
        ctx = command_mod.CommandContext(
            client=self.client, thread_id=self.thread_id, workspace_root=self.workspace_root
        )
        try:
            merged = await command_mod._build_help(ctx)
            self._commands_catalog = [
                *(merged.get("client") or []),
                *(merged.get("server") or []),
            ]
        except Exception:  # noqa: BLE001
            self._commands_catalog = []

        try:
            plist = await self.client.call(
                "provider.list",
                {"workspace_root": self.workspace_root} if self.workspace_root else {},
            )
            if isinstance(plist, dict) and isinstance(plist.get("providers"), list):
                self._providers_catalog = plist["providers"]
                self._provider_configured = any(
                    bool(p.get("has_key") or p.get("in_config")) for p in plist["providers"]
                )
        except Exception:  # noqa: BLE001
            pass

        if not self._snapshot.get("model"):
            try:
                from tobi_harness.providers import resolve_thread_defaults

                defaults = resolve_thread_defaults(workspace_root=self.workspace_root)
                if defaults.get("provider"):
                    self._snapshot.setdefault("provider", defaults["provider"])
                if defaults.get("model"):
                    self._snapshot.setdefault("model", defaults["model"])
            except Exception:  # noqa: BLE001
                pass

        if self._provider_configured:
            try:
                from tobi_harness.paths import pricing_cache_path

                if not pricing_cache_path().exists():
                    self.run_worker(self._bg_refresh_pricing(), exclusive=False)
            except Exception:  # noqa: BLE001
                pass

    async def _bg_refresh_pricing(self) -> None:
        try:
            await asyncio.wait_for(
                self.client.call("pricing.refresh", {"model": self._snapshot.get("model")}),
                timeout=15.0,
            )
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # Transcript helpers & scroll-to-bottom tracking
    # ------------------------------------------------------------------
    async def _append_widget(self, widget: Any) -> None:
        if getattr(widget, "_tobi_turn_id", None) is None and self._current_turn_id:
            widget._tobi_turn_id = self._current_turn_id
        tr = self.query_one("#transcript", VerticalScroll)
        near_bottom = tr.scroll_y >= max(0.0, tr.max_scroll_y - 2.0)
        await tr.mount(widget)
        if near_bottom:
            tr.scroll_end(animate=False)

    def _is_scrolled_up(self, tr: VerticalScroll | None = None) -> bool:
        if tr is None:
            tr = self.query_one("#transcript", VerticalScroll)
        return tr.max_scroll_y > 0 and tr.scroll_y < max(0.0, tr.max_scroll_y - 1.5)

    def _sync_bottom_strip(self, scrolled_up: bool | None = None) -> None:
        if scrolled_up is None:
            scrolled_up = self._is_scrolled_up()
        strip = self.query_one("#bottom-strip", Horizontal)
        strip.styles.display = "block" if (self._working_active or scrolled_up) else "none"

    def _sync_back_to_bottom(self, *_args: Any) -> None:
        tr = self.query_one("#transcript", VerticalScroll)
        scrolled_up = self._is_scrolled_up(tr)
        btn = self.query_one("#back-to-bottom", Button)
        spacer = self.query_one("#bottom-spacer", Static)
        disp = "block" if scrolled_up else "none"
        btn.styles.display = disp
        spacer.styles.display = disp
        self._sync_bottom_strip(scrolled_up)

    def watch_scroll(self) -> None:
        self._sync_back_to_bottom()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back-to-bottom":
            tr = self.query_one("#transcript", VerticalScroll)
            tr.scroll_end(animate=False)
            self._sync_back_to_bottom()
            self.query_one("#composer", Input).focus()

    def _content_width(self) -> int:
        try:
            w = int(self.size.width or 100)
        except Exception:  # noqa: BLE001
            w = 100
        return max(48, w - 8)

    def _drawer_width(self) -> int:
        try:
            w = int(self.size.width or 100)
        except Exception:  # noqa: BLE001
            w = 100
        return max(40, w - 14)

    async def action_interrupt_or_quit(self) -> None:
        selected = self.screen.get_selected_text()
        if selected:
            self.copy_to_clipboard(selected)
            self.screen.clear_selection()
            self.notify("Copied selection to clipboard", timeout=1.5)
            return
        if self._working_active or (self._active_turn_task and not self._active_turn_task.done()):
            await self._cancel_active_turn()
        else:
            self.exit(0)

    def action_quit_app(self) -> None:
        self.exit(0)

    # ------------------------------------------------------------------
    # Inline Picker Lifecycle
    # ------------------------------------------------------------------
    async def _open_picker(self, panel: Any) -> None:
        self._hide_completions(restore_theme=True)
        slot = self.query_one("#picker-slot", Vertical)
        for child in list(slot.children):
            await child.remove()
        await slot.mount(panel)
        slot.styles.display = "block"

    async def _close_picker(self, *, refocus: bool = True) -> None:
        slot = self.query_one("#picker-slot", Vertical)
        for child in list(slot.children):
            await child.remove()
        slot.styles.display = "none"
        if refocus:
            self.query_one("#composer", Input).focus()
        self.call_later(self._refresh_ops_badges)

    async def _dismiss_non_approval_picker(self) -> None:
        slot = self.query_one("#picker-slot", Vertical)
        if str(slot.styles.display) != "block":
            return
        if any(isinstance(ch, (ApprovalPanel, PlanApprovalPanel)) for ch in slot.children):
            return
        await self._close_picker(refocus=False)

    async def on_picker_cancelled(self, event: PickerCancelled) -> None:
        if self.thread_id is None:
            self.exit(0)
            return
        await self._close_picker()

    async def on_theme_selected(self, event: ThemeSelected) -> None:
        self.theme = event.theme_name
        await self._close_picker()
        try:
            await self.client.call(
                "config.set", {"key": "theme", "value": event.theme_name, "scope": "user"}
            )
        except Exception:  # noqa: BLE001
            pass
        self.notify(f"Theme: {event.theme_name}", timeout=2.0)

    async def on_model_selected(self, event: ModelSelected) -> None:
        await self._close_picker()
        if not self.thread_id:
            return
        res = await self.client.call(
            "thread.configure", {"thread_id": self.thread_id, "model": event.model_id}
        )
        if isinstance(res, dict):
            self._merge_snapshot(res)
        self._refresh_chrome()
        self.notify(f"Model: {event.model_id}", timeout=2.0)

    async def on_permissions_selected(self, event: PermissionsSelected) -> None:
        await self._close_picker()
        if not self.thread_id:
            return
        res = await self.client.call(
            "thread.configure",
            {
                "thread_id": self.thread_id,
                "sandbox_policy": event.sandbox_policy,
                "approval_policy": event.approval_policy,
            },
        )
        if isinstance(res, dict):
            self._merge_snapshot(res)
        self._refresh_chrome()
        self.notify(
            f"Permissions: {event.sandbox_policy} / {event.approval_policy}",
            timeout=2.5,
        )

    async def on_approval_decided(self, event: ApprovalDecided) -> None:
        ap_id = self._pending_approval_id
        self._pending_approval_id = None
        await self._close_picker()
        if self._approval_future and not self._approval_future.done():
            self._approval_future.set_result(event.decision)
            return
        if ap_id and self.thread_id:
            asyncio.create_task(self._resolve_approval(ap_id, event.decision))

    async def on_thread_selected(self, event: ThreadSelected) -> None:
        await self._close_picker()
        await self._resume_thread(event.thread_id)

    async def on_plan_approval_decided(self, event: PlanApprovalDecided) -> None:
        self._pending_plan_approval = None
        await self._close_picker()
        if self.thread_id and event.approval_id:
            asyncio.create_task(
                self._resolve_plan_approval(event.approval_id, event.decision, event.feedback)
            )

    async def _resolve_plan_approval(
        self, approval_id: str, decision: str, feedback: str = ""
    ) -> None:
        if not self.thread_id:
            return
        try:
            params: dict[str, Any] = {
                "thread_id": self.thread_id,
                "approval_id": approval_id,
                "decision": decision,
            }
            if feedback:
                params["feedback"] = feedback
            await self.client.call("plan.resolve", params)
        except Exception as exc:  # noqa: BLE001
            await self._append_widget(
                Static(f"[red]plan approval error: {exc}[/red]", classes="cmd-output")
            )

    async def on_question_submitted(self, event: QuestionSubmitted) -> None:
        self._pending_question = None
        await self._close_picker()
        if self.thread_id and event.question_id:
            asyncio.create_task(
                self._resolve_question(event.question_id, event.answers, cancelled=event.cancelled)
            )

    async def _resolve_question(
        self, question_id: str, answers: list[dict[str, Any]], *, cancelled: bool = False
    ) -> None:
        if not self.thread_id:
            return
        try:
            await self.client.call(
                "question.resolve",
                {
                    "thread_id": self.thread_id,
                    "question_id": question_id,
                    "answers": answers,
                    "cancelled": cancelled,
                },
            )
        except Exception as exc:  # noqa: BLE001
            await self._append_widget(
                Static(f"[red]question prompt error: {exc}[/red]", classes="cmd-output")
            )

    async def on_undo_turn_confirmed(self, event: UndoTurnConfirmed) -> None:
        await self._close_picker()
        if not self.thread_id:
            return
        try:
            await self.client.call(
                "turn.rollback",
                {
                    "thread_id": self.thread_id,
                    "target_turn_id": event.target_turn_id,
                    "restore_workspace": event.restore_workspace,
                },
            )
        except Exception as exc:  # noqa: BLE001
            await self._append_widget(Static(f"[red]undo error: {exc}[/red]", classes="cmd-output"))

    async def _truncate_transcript_from_turn(self, target_turn_id: str) -> None:
        if not target_turn_id:
            return
        tr = self.query_one("#transcript", VerticalScroll)
        children = list(tr.children)
        cut_idx: int | None = None
        for idx, ch in enumerate(children):
            if getattr(ch, "_tobi_turn_id", None) == target_turn_id:
                cut_idx = idx
                break
        if cut_idx is not None:
            for ch in children[cut_idx:]:
                await ch.remove()
        hist_idx = next(
            (i for i, (tid, _) in enumerate(self._turn_history) if tid == target_turn_id),
            None,
        )
        if hist_idx is not None:
            del self._turn_history[hist_idx:]

    async def _resolve_approval(self, approval_id: str, decision: str) -> None:
        if not self.thread_id:
            return
        try:
            await self.client.call(
                "approval.resolve",
                {
                    "thread_id": self.thread_id,
                    "approval_id": approval_id,
                    "decision": decision,
                },
            )
        except Exception as exc:  # noqa: BLE001
            await self._append_widget(
                Static(f"[red]approval error: {exc}[/red]", classes="cmd-output")
            )

    async def _replay_events(self, events: list[dict[str, Any]]) -> None:
        for ev in events:
            seq_id = ev.get("seq_id")
            if isinstance(seq_id, int) and seq_id > 0:
                self._seen_seqs.add(seq_id)
            ev_name = ev.get("event")
            payload = ev.get("payload") or {}
            if ev_name == "turn.started":
                tid = str(payload.get("turn_id") or "")
                self._current_turn_id = tid or None
                pt = str(payload.get("display_prompt") or payload.get("prompt") or "").strip()
                if pt:
                    if tid:
                        self._turn_history.append((tid, pt))
                    await self._append_widget(Static(f"> {pt}", classes="user-msg"))
            elif ev_name == "item.completed" and payload.get("kind") == "assistant_message":
                reasoning = str(payload.get("reasoning") or "").strip()
                if reasoning:
                    await self._append_widget(
                        Collapsible(
                            Static(reasoning),
                            title=f"Thought · {len(reasoning)} chars",
                            collapsed=True,
                            collapsed_symbol="▶",
                            expanded_symbol="▼",
                            classes="reasoning-chip",
                        )
                    )
                txt = str(payload.get("text") or "")
                if txt.strip():
                    await self._append_widget(Markdown(txt, classes="assistant-md"))
            elif ev_name == "thread.rolled_back":
                target_tid = str(payload.get("target_turn_id") or "")
                if target_tid:
                    await self._truncate_transcript_from_turn(target_tid)
        self._current_turn_id = None

    async def _detach_current_thread(self) -> None:
        old_tid = self.thread_id
        if old_tid:
            try:
                await self.client.call("thread.detach", {"thread_id": old_tid})
            except Exception:  # noqa: BLE001
                pass

    async def _reset_transcript_state(self) -> None:
        await self._flush_and_close_live_streams()
        self._stop_working_bar()
        if self._local_turn_done is not None and not self._local_turn_done.done():
            self._local_turn_done.set_result(None)
        self._local_turn_done = None
        self._current_cmd_group = None
        self._current_cmd_entries = []
        self._current_cmd_seen_ids = set()
        self._current_cmd_running = 0
        self._last_telemetry = None
        self._seen_seqs.clear()
        self._optimistic_prompts.clear()
        self._optimistic_widgets.clear()
        self._live_reasoning.clear()
        self._pending_attachments.clear()
        self._mention_items.clear()
        self._mention_mode = False
        self._pending_approval_id = None
        self._pending_plan_approval = None
        self._pending_question = None
        self._plan_goal = ""
        self._plan_steps = []
        self._current_turn_id = None
        self._turn_history.clear()
        self._sync_plan_bar()
        self._task_statuses.clear()
        self._subagent_statuses.clear()
        self._session_totals = {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "output_tokens": 0,
            "kv_hit_rate": 0.0,
            "session_cost_usd": None,
        }

    async def _resume_thread(self, target_tid: str) -> None:
        if self.thread_id and self.thread_id != target_tid:
            await self._detach_current_thread()
        try:
            snap = await self.client.attach(target_tid, since_seq=0)
        except RpcError as exc:
            await self._append_widget(Static(f"[red]error: {exc}[/red]", classes="cmd-output"))
            return
        await self._reset_transcript_state()
        self.thread_id = str((snap or {}).get("thread_id") or target_tid)
        if isinstance(snap, dict):
            self._snapshot = dict(snap)
        tr = self.query_one("#transcript", VerticalScroll)
        for child in list(tr.children):
            await child.remove()
        self._refresh_chrome()

        await self._replay_events((snap or {}).get("replay_events") or [])
        self._plan_goal = str(self._snapshot.get("plan_goal") or "")
        self._plan_steps = list(self._snapshot.get("plan_steps") or [])
        self._sync_plan_bar()
        if self._snapshot.get("active_turn_id") and not self._working_active:
            self._current_turn_id = str(self._snapshot["active_turn_id"])
            self._start_working_bar()
        pending_aps = self._snapshot.get("pending_approvals")
        if isinstance(pending_aps, list) and pending_aps:
            first_ap = pending_aps[0]
            if isinstance(first_ap, dict) and first_ap.get("approval_id"):
                self._pending_approval_id = str(first_ap["approval_id"])
                await self._open_picker(ApprovalPanel(first_ap))
        elif isinstance(self._snapshot.get("pending_plan_approval"), dict):
            pa = self._snapshot["pending_plan_approval"]
            if pa.get("approval_id"):
                self._pending_plan_approval = pa
                await self._open_picker(PlanApprovalPanel(pa))
        elif isinstance(self._snapshot.get("pending_question"), dict):
            pq = self._snapshot["pending_question"]
            if pq.get("question_id"):
                self._pending_question = pq
                await self._open_picker(QuestionPanel(pq))
        await self._refresh_ops_badges()
        self.notify(f"Resumed {self.thread_id[:16]}", timeout=2.0)


async def run_fullscreen_tui(
    client: Any,
    *,
    thread_id: str | None = None,
    workspace_root: str | None = None,
    snapshot: dict[str, Any] | None = None,
    initial_prompt: str | None = None,
    open_resume_picker: bool = False,
    initial_threads: list[dict[str, Any]] | None = None,
) -> int:
    """Run the full-screen Textual TUI and print reconnect info on exit."""
    reset_windows_input_mode()
    app = TobiTuiApp(
        client,
        thread_id=thread_id,
        workspace_root=workspace_root,
        snapshot=snapshot,
        initial_prompt=initial_prompt,
        open_resume_picker=open_resume_picker,
        initial_threads=initial_threads,
    )
    rc = await app.run_async()
    if app.thread_id:
        summary = format_disconnect_summary(app.thread_id, app._session_totals)
        sys.stdout.write("\n" + summary + "\n")
        sys.stdout.flush()
    return int(rc or 0)


__all__ = [
    "_ImeSafeInput",
    "_TCSS",
    "_get_selectable_console",
    "_short_ws",
    "_to_selectable_renderable",
    "TobiTuiApp",
    "format_disconnect_summary",
    "reset_windows_input_mode",
    "run_fullscreen_tui",
]
