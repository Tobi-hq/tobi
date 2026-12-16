"""Pure-RPC interactive Textual panels for Tasks, Subagents, Plugins, and Automations."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from .tui_pickers import PickerCancelled
from .tui_styles import _ImeSafeInput


def _fmt_honest_usd(cost_usd: Any, pricing_source: Any) -> str:
    if pricing_source == "estimated_ratio" or not isinstance(cost_usd, (int, float)):
        return "n/a"
    return f"${float(cost_usd):.4f}"


class TasksAgentsPanel(Vertical):
    """Interactive ``/tasks`` and ``/agents`` Pure-RPC drawer."""

    def __init__(
        self,
        client: Any,
        thread_id: str | None,
        *,
        initial_tab: str = "tasks",
    ) -> None:
        super().__init__(id="ops-panel", classes="picker-panel")
        self._client = client
        self._thread_id = thread_id
        self._active_tab = "agents" if initial_tab == "agents" else "tasks"
        self._tasks: list[dict[str, Any]] = []
        self._runs: list[dict[str, Any]] = []
        self._selected_task_id: str | None = None
        self._selected_run_id: str | None = None
        self._selected_logs: str = ""
        self._poll_timer: Any = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="drawer-header"):
            yield Static("[bold]Background Tasks & Subagents[/bold]", id="drawer-title")
            yield Static("[dim]1 Tasks · 2 Subagents[/dim]", id="drawer-version")
        with Horizontal(id="ops-tabs"):
            yield Button("1 Tasks", id="ops-tab-tasks", classes="status-tab")
            yield Button("2 Subagents", id="ops-tab-agents", classes="status-tab")
        yield OptionList(id="ops-list")
        with VerticalScroll(id="ops-detail"):
            yield Static("Loading...", id="ops-detail-body")
        with Horizontal(id="ops-stdin-row"):
            yield _ImeSafeInput(idle_placeholder="Send stdin + Enter", id="ops-stdin-input")
            yield Button("Send", id="ops-stdin-send", variant="primary")
        with Horizontal(id="ops-actions"):
            yield Button("Refresh (r)", id="ops-refresh")
            yield Button("Kill / Cancel (k)", id="ops-kill", variant="error")
            yield Button("Send stdin (i)", id="ops-stdin-btn")
            yield Button("Close (Esc)", id="ops-close")
        yield Static(
            "[dim]↑/↓ select · 1/2 switch tab · r refresh · k kill/cancel · i stdin · esc close[/dim]",
            classes="picker-hint",
        )

    async def on_mount(self) -> None:
        self._sync_tab_chrome()
        await self.refresh_data()
        self._poll_timer = self.set_interval(2.0, self._poll_running_logs)
        self.query_one("#ops-list", OptionList).focus()

    def on_unmount(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
            self._poll_timer = None

    def _sync_tab_chrome(self) -> None:
        t_btn = self.query_one("#ops-tab-tasks", Button)
        a_btn = self.query_one("#ops-tab-agents", Button)
        t_btn.set_class(self._active_tab == "tasks", "ops-tab-active", "-active")
        a_btn.set_class(self._active_tab == "agents", "ops-tab-active", "-active")
        stdin_btn = self.query_one("#ops-stdin-btn", Button)
        stdin_btn.styles.display = "block" if self._active_tab == "tasks" else "none"
        if self._active_tab != "tasks":
            self.query_one("#ops-stdin-row", Horizontal).styles.display = "none"

    async def _poll_running_logs(self) -> None:
        if self._active_tab != "tasks" or not self._selected_task_id:
            return
        cur = next((t for t in self._tasks if t.get("task_id") == self._selected_task_id), None)
        if cur and cur.get("status") == "running":
            await self._fetch_selected_task_logs()
            self._render_detail()

    async def refresh_data(self) -> None:
        params: dict[str, Any] = {"include_finished": True}
        if self._thread_id:
            params["thread_id"] = self._thread_id
        try:
            t_res = await self._client.call("task.list", params)
            self._tasks = list((t_res or {}).get("tasks") or [])
        except Exception:  # noqa: BLE001
            self._tasks = []
        try:
            s_res = await self._client.call("subagent.list", params)
            self._runs = list((s_res or {}).get("runs") or [])
        except Exception:  # noqa: BLE001
            self._runs = []

        self._render_list()
        if self._active_tab == "tasks" and self._selected_task_id:
            await self._fetch_selected_task_logs()
        self._render_detail()

    async def _fetch_selected_task_logs(self) -> None:
        if not self._selected_task_id:
            self._selected_logs = ""
            return
        try:
            res = await self._client.call(
                "task.logs", {"task_id": self._selected_task_id, "tail_lines": 80}
            )
            self._selected_logs = str((res or {}).get("output") or "")
        except Exception as exc:  # noqa: BLE001
            self._selected_logs = f"[error] {exc}"

    def _render_list(self) -> None:
        ol = self.query_one("#ops-list", OptionList)
        ol.clear_options()
        if self._active_tab == "tasks":
            if not self._tasks:
                self._selected_task_id = None
                ol.add_option(Option("(no background tasks in this thread)", id="__empty__"))
                return
            if not any(t.get("task_id") == self._selected_task_id for t in self._tasks):
                self._selected_task_id = str(self._tasks[0].get("task_id") or "")
            hl_idx = 0
            for idx, tk in enumerate(self._tasks):
                tid = str(tk.get("task_id") or "")
                if tid == self._selected_task_id:
                    hl_idx = idx
                status = str(tk.get("status") or "?")
                label = str(tk.get("label") or tk.get("command") or tid)[:44]
                daemon_tag = " [daemon]" if tk.get("is_daemon") else ""
                rc = tk.get("exit_code")
                rc_tag = f" rc={rc}" if rc is not None else ""
                dur = float(tk.get("duration_s") or 0.0)
                ol.add_option(
                    Option(f"[{status}]{daemon_tag} {label}{rc_tag} ({dur:.1f}s)", id=tid)
                )
            ol.highlighted = hl_idx
        else:
            if not self._runs:
                self._selected_run_id = None
                ol.add_option(Option("(no subagent runs in this thread)", id="__empty__"))
                return
            if not any(r.get("run_id") == self._selected_run_id for r in self._runs):
                self._selected_run_id = str(self._runs[0].get("run_id") or "")
            hl_idx = 0
            for idx, run in enumerate(self._runs):
                rid = str(run.get("run_id") or "")
                if rid == self._selected_run_id:
                    hl_idx = idx
                status = str(run.get("status") or "?")
                prof = str(run.get("profile") or run.get("role") or "default")
                goal = str(run.get("goal") or "").replace("\n", " ")[:44]
                calls = int(run.get("tool_calls_count") or 0)
                dur = float(run.get("duration_s") or 0.0)
                ol.add_option(
                    Option(f"[{status}] {prof}: {goal} ({calls} tools, {dur:.1f}s)", id=rid)
                )
            ol.highlighted = hl_idx

    def _render_detail(self) -> None:
        body = self.query_one("#ops-detail-body", Static)
        if self._active_tab == "tasks":
            tk = next((t for t in self._tasks if t.get("task_id") == self._selected_task_id), None)
            if tk is None:
                body.update("Select a task to inspect logs, send stdin, or kill.")
                return
            logs = (
                self._selected_logs.strip()
                or str(tk.get("tail_preview") or "").strip()
                or "(no output yet)"
            )
            lines = [
                f"[bold]{tk.get('label') or tk.get('task_id')}[/bold]  status={tk.get('status')}  pid={tk.get('pid') or '-'}  daemon={bool(tk.get('is_daemon'))}",
                f"[dim]$ {tk.get('command') or ''}[/dim]",
            ]
            if tk.get("error"):
                lines.append(f"[red]error: {tk.get('error')}[/red]")
            lines.append("")
            lines.append(logs)
            body.update("\n".join(lines))
        else:
            run = next((r for r in self._runs if r.get("run_id") == self._selected_run_id), None)
            if run is None:
                body.update("Select a subagent run to inspect result or cancel.")
                return
            lines = [
                f"[bold]{run.get('profile') or 'default'}[/bold] ({run.get('role') or '-'})  status={run.get('status')}  tools={run.get('tool_calls_count') or 0}",
                f"Goal: {run.get('goal') or ''}",
            ]
            if run.get("error"):
                lines.append(f"[red]Error: {run.get('error')}[/red]")
            if run.get("result_text"):
                lines.append("")
                lines.append(str(run.get("result_text"))[:1200])
            body.update("\n".join(lines))

    async def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "ops-list":
            return
        oid = str(event.option.id or "")
        if not oid or oid == "__empty__":
            return
        if self._active_tab == "tasks" and oid != self._selected_task_id:
            self._selected_task_id = oid
            await self._fetch_selected_task_logs()
            self._render_detail()
        elif self._active_tab == "agents" and oid != self._selected_run_id:
            self._selected_run_id = oid
            self._render_detail()

    async def _kill_selected(self) -> None:
        if self._active_tab == "tasks" and self._selected_task_id:
            try:
                await self._client.call("task.kill", {"task_id": self._selected_task_id})
                self.app.notify(f"Killed task {self._selected_task_id}", timeout=2.0)
            except Exception as exc:  # noqa: BLE001
                self.app.notify(f"Kill failed: {exc}", timeout=3.0)
            await self.refresh_data()
        elif self._active_tab == "agents" and self._selected_run_id:
            try:
                await self._client.call("subagent.cancel", {"run_id": self._selected_run_id})
                self.app.notify(f"Cancelled subagent {self._selected_run_id}", timeout=2.0)
            except Exception as exc:  # noqa: BLE001
                self.app.notify(f"Cancel failed: {exc}", timeout=3.0)
            await self.refresh_data()

    async def _send_stdin(self) -> None:
        inp = self.query_one("#ops-stdin-input", Input)
        text = inp.value
        if not self._selected_task_id or not text:
            return
        try:
            await self._client.call(
                "task.send_input",
                {"task_id": self._selected_task_id, "input": text + "\n"},
            )
            inp.value = ""
            self.query_one("#ops-stdin-row", Horizontal).styles.display = "none"
            self.query_one("#ops-list", OptionList).focus()
            await self._fetch_selected_task_logs()
            self._render_detail()
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"send_input failed: {exc}", timeout=3.0)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "ops-close":
            self.post_message(PickerCancelled())
        elif bid == "ops-tab-tasks":
            self._active_tab = "tasks"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif bid == "ops-tab-agents":
            self._active_tab = "agents"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif bid == "ops-refresh":
            await self.refresh_data()
        elif bid == "ops-kill":
            await self._kill_selected()
        elif bid == "ops-stdin-btn":
            if self._active_tab == "tasks" and self._selected_task_id:
                row = self.query_one("#ops-stdin-row", Horizontal)
                row.styles.display = "block"
                self.query_one("#ops-stdin-input", Input).focus()
        elif bid == "ops-stdin-send":
            await self._send_stdin()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "ops-stdin-input":
            event.stop()
            await self._send_stdin()

    async def on_key(self, event: Any) -> None:
        stdin_inp = self.query_one("#ops-stdin-input", Input)
        if event.key == "escape":
            event.stop()
            if stdin_inp.has_focus:
                self.query_one("#ops-stdin-row", Horizontal).styles.display = "none"
                self.query_one("#ops-list", OptionList).focus()
            else:
                self.post_message(PickerCancelled())
            return
        if stdin_inp.has_focus:
            return
        if event.key in ("1", "left") and self._active_tab != "tasks":
            event.stop()
            self._active_tab = "tasks"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif event.key in ("2", "right") and self._active_tab != "agents":
            event.stop()
            self._active_tab = "agents"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif event.key == "r":
            event.stop()
            await self.refresh_data()
        elif event.key == "k":
            event.stop()
            await self._kill_selected()
        elif event.key == "i" and self._active_tab == "tasks" and self._selected_task_id:
            event.stop()
            self.query_one("#ops-stdin-row", Horizontal).styles.display = "block"
            stdin_inp.focus()


class PluginsPanel(Vertical):
    """Interactive ``/plugins`` Pure-RPC management panel."""

    def __init__(self, client: Any, thread_id: str | None) -> None:
        super().__init__(id="ops-panel", classes="picker-panel")
        self._client = client
        self._thread_id = thread_id
        self._plugins: list[dict[str, Any]] = []
        self._selected_id: str | None = None
        self._requires_new_thread = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="drawer-header"):
            yield Static("[bold]Plugins & Extensions[/bold]", id="drawer-title")
            yield Static("", id="drawer-version")
        yield OptionList(id="ops-list")
        with VerticalScroll(id="ops-detail"):
            yield Static("Loading plugins...", id="ops-detail-body")
        with Horizontal(id="ops-actions"):
            yield Button("Toggle Enable (Space)", id="ops-plugin-toggle", variant="primary")
            yield Button("Reload All (R)", id="ops-plugin-reload")
            yield Button("Refresh (r)", id="ops-refresh")
            yield Button("Close (Esc)", id="ops-close")
        yield Static(
            "[dim]↑/↓ select · space/e toggle · R reload · r refresh · install via /plugins install <url>[/dim]",
            classes="picker-hint",
        )

    async def on_mount(self) -> None:
        await self.refresh_data()
        self.query_one("#ops-list", OptionList).focus()

    async def refresh_data(self) -> None:
        params: dict[str, Any] = {}
        if self._thread_id:
            params["thread_id"] = self._thread_id
        try:
            res = await self._client.call("plugin.list", params)
            self._plugins = list((res or {}).get("plugins") or [])
            self._requires_new_thread = bool((res or {}).get("requires_new_thread", False))
        except Exception as exc:  # noqa: BLE001
            self._plugins = []
            self.query_one("#ops-detail-body", Static).update(
                f"[red]plugin.list failed: {exc}[/red]"
            )
            return

        ver = self.query_one("#drawer-version", Static)
        ver.update(
            "[yellow]new thread needed for tool changes[/yellow]"
            if self._requires_new_thread
            else f"[dim]{len(self._plugins)} plugins[/dim]"
        )
        self._render_list()
        self._render_detail()

    def _render_list(self) -> None:
        ol = self.query_one("#ops-list", OptionList)
        ol.clear_options()
        if not self._plugins:
            self._selected_id = None
            ol.add_option(Option("(no plugins installed)", id="__empty__"))
            return
        if not any(p.get("plugin_id") == self._selected_id for p in self._plugins):
            self._selected_id = str(self._plugins[0].get("plugin_id") or "")
        hl_idx = 0
        for idx, pl in enumerate(self._plugins):
            pid = str(pl.get("plugin_id") or "")
            if pid == self._selected_id:
                hl_idx = idx
            enabled = bool(pl.get("enabled", True))
            badge = "on " if enabled else "off"
            tier = str(pl.get("tier") or "stable")
            ver = str(pl.get("version") or "0.0.0")
            loaded = "loaded" if pl.get("loaded") else "idle"
            ol.add_option(Option(f"[{badge}] {pid}  v{ver} ({tier}, {loaded})", id=pid))
        ol.highlighted = hl_idx

    def _render_detail(self) -> None:
        body = self.query_one("#ops-detail-body", Static)
        pl = next((p for p in self._plugins if p.get("plugin_id") == self._selected_id), None)
        if pl is None:
            body.update("No plugins found. Use `/plugins install <git-url>` to install one.")
            return
        caps = ", ".join(str(c) for c in (pl.get("capabilities") or [])) or "-"
        secrets = ", ".join(str(k) for k in (pl.get("secrets_schema") or {}).keys()) or "none"
        lines = [
            f"[bold]{pl.get('name') or pl.get('plugin_id')}[/bold]  tier={pl.get('tier') or 'stable'}  api={pl.get('plugin_api') or '1'}  trust={pl.get('trust_tier') or 'community'}",
            str(pl.get("description") or "(no description)"),
            f"Capabilities: {caps}  |  Secrets: {secrets}",
        ]
        if pl.get("source"):
            lines.append(f"Source: {pl.get('source')}")
        if self._requires_new_thread or pl.get("requires_new_thread"):
            lines.append(
                "[yellow]Active thread toolset is frozen; start a new thread or run /reload --apply.[/yellow]"
            )
        body.update("\n".join(lines))

    async def _toggle_selected(self) -> None:
        pl = next((p for p in self._plugins if p.get("plugin_id") == self._selected_id), None)
        if pl is None:
            return
        if pl.get("tier") == "kernel":
            self.app.notify("Kernel-tier plugins cannot be toggled here; use /reload.", timeout=2.5)
            return
        pid = str(pl.get("plugin_id") or "")
        method = "plugin.disable" if pl.get("enabled", True) else "plugin.enable"
        try:
            await self._client.call(method, {"plugin_id": pid})
            self.app.notify(
                f"{pid}: {'disabled' if method == 'plugin.disable' else 'enabled'} (applies to new threads / /reload --apply)",
                timeout=2.5,
            )
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"{method} failed: {exc}", timeout=3.0)
        await self.refresh_data()

    async def _reload_all(self) -> None:
        try:
            await self._client.call("plugin.reload", {})
            self.app.notify(
                "Reloaded plugins (applies to new threads / /reload --apply)", timeout=2.5
            )
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"plugin.reload failed: {exc}", timeout=3.0)
        await self.refresh_data()

    async def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "ops-list":
            return
        oid = str(event.option.id or "")
        if oid and oid != "__empty__" and oid != self._selected_id:
            self._selected_id = oid
            self._render_detail()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "ops-close":
            self.post_message(PickerCancelled())
        elif bid == "ops-plugin-toggle":
            await self._toggle_selected()
        elif bid == "ops-plugin-reload":
            await self._reload_all()
        elif bid == "ops-refresh":
            await self.refresh_data()

    async def on_key(self, event: Any) -> None:
        if event.key == "escape":
            event.stop()
            self.post_message(PickerCancelled())
        elif event.key in ("space", "e"):
            event.stop()
            await self._toggle_selected()
        elif event.key == "R":
            event.stop()
            await self._reload_all()
        elif event.key == "r":
            event.stop()
            await self.refresh_data()


class AutomationsPanel(Vertical):
    """Interactive ``/automations`` + Review Inbox Pure-RPC drawer."""

    def __init__(
        self,
        client: Any,
        workspace_root: str | None,
        *,
        initial_tab: str = "automations",
    ) -> None:
        super().__init__(id="ops-panel", classes="picker-panel")
        self._client = client
        self._workspace_root = workspace_root
        self._active_tab = "inbox" if initial_tab == "inbox" else "automations"
        self._automations: list[dict[str, Any]] = []
        self._runs: list[dict[str, Any]] = []
        self._selected_auto_id: str | None = None
        self._selected_run_id: str | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="drawer-header"):
            yield Static("[bold]Automations & Review Inbox[/bold]", id="drawer-title")
            yield Static("[dim]1 Automations · 2 Review Inbox[/dim]", id="drawer-version")
        with Horizontal(id="ops-tabs"):
            yield Button("1 Automations", id="ops-tab-auto", classes="status-tab")
            yield Button("2 Review Inbox", id="ops-tab-inbox", classes="status-tab")
        yield OptionList(id="ops-list")
        with VerticalScroll(id="ops-detail"):
            yield Static("Loading automations...", id="ops-detail-body")
        with Horizontal(id="ops-actions"):
            yield Button("Toggle (Space)", id="ops-auto-toggle")
            yield Button("Trust (t)", id="ops-auto-trust")
            yield Button("Run Now (x)", id="ops-auto-trigger", variant="primary")
            yield Button("Apply (a)", id="ops-run-apply", variant="success")
            yield Button("Discard (d)", id="ops-run-discard", variant="error")
            yield Button("Cancel (c)", id="ops-run-cancel")
            yield Button("Refresh (r)", id="ops-refresh")
            yield Button("Close (Esc)", id="ops-close")
        yield Static(
            "[dim]1/2 switch tab · space toggle · t trust · x run · a apply · d discard · c cancel · esc close[/dim]",
            classes="picker-hint",
        )

    async def on_mount(self) -> None:
        self._sync_tab_chrome()
        await self.refresh_data()
        self.query_one("#ops-list", OptionList).focus()

    def _sync_tab_chrome(self) -> None:
        is_auto = self._active_tab == "automations"
        self.query_one("#ops-tab-auto", Button).set_class(is_auto, "ops-tab-active", "-active")
        self.query_one("#ops-tab-inbox", Button).set_class(not is_auto, "ops-tab-active", "-active")
        for bid in ("ops-auto-toggle", "ops-auto-trust", "ops-auto-trigger"):
            self.query_one(f"#{bid}", Button).styles.display = "block" if is_auto else "none"
        for bid in ("ops-run-apply", "ops-run-discard", "ops-run-cancel"):
            self.query_one(f"#{bid}", Button).styles.display = "none" if is_auto else "block"

    async def refresh_data(self) -> None:
        ws_params = {"workspace_root": self._workspace_root} if self._workspace_root else {}
        try:
            a_res = await self._client.call("automation.list", ws_params)
            self._automations = list((a_res or {}).get("automations") or [])
        except Exception:  # noqa: BLE001
            self._automations = []
        try:
            r_params: dict[str, Any] = {"limit": 50}
            if self._workspace_root:
                r_params["workspace_root"] = self._workspace_root
            r_res = await self._client.call("automation.run.list", r_params)
            runs = list((r_res or {}).get("runs") or [])
            runs.sort(key=lambda r: 0 if r.get("status") == "needs_review" else 1)
            self._runs = runs
        except Exception:  # noqa: BLE001
            self._runs = []

        self._render_list()
        self._render_detail()

    def _render_list(self) -> None:
        ol = self.query_one("#ops-list", OptionList)
        ol.clear_options()
        if self._active_tab == "automations":
            if not self._automations:
                self._selected_auto_id = None
                ol.add_option(Option("(no automations configured)", id="__empty__"))
                return
            if not any(
                (a.get("id") or a.get("automation_id")) == self._selected_auto_id
                for a in self._automations
            ):
                self._selected_auto_id = str(
                    self._automations[0].get("id")
                    or self._automations[0].get("automation_id")
                    or ""
                )
            hl_idx = 0
            for idx, au in enumerate(self._automations):
                aid = str(au.get("id") or au.get("automation_id") or "")
                if aid == self._selected_auto_id:
                    hl_idx = idx
                on_s = "on " if au.get("enabled") else "off"
                src = str(au.get("source") or "user")
                trust = str(au.get("trust_state") or "trusted")
                trig = au.get("trigger") or {}
                t_kind = str(trig.get("cron") or trig.get("kind") or "manual")
                name = str(au.get("name") or aid)[:34]
                ol.add_option(Option(f"[{on_s}] {name}  ({src}, {trust}, {t_kind})", id=aid))
            ol.highlighted = hl_idx
        else:
            if not self._runs:
                self._selected_run_id = None
                ol.add_option(Option("(no automation runs yet)", id="__empty__"))
                return
            if not any(r.get("run_id") == self._selected_run_id for r in self._runs):
                self._selected_run_id = str(self._runs[0].get("run_id") or "")
            hl_idx = 0
            for idx, run in enumerate(self._runs):
                rid = str(run.get("run_id") or "")
                if rid == self._selected_run_id:
                    hl_idx = idx
                st = str(run.get("status") or "?")
                aname = str(run.get("automation_name") or run.get("automation_id") or rid)[:28]
                add_n = int(run.get("diff_add") or 0)
                del_n = int(run.get("diff_del") or 0)
                cost_s = _fmt_honest_usd(run.get("cost_usd"), run.get("pricing_source"))
                ol.add_option(Option(f"[{st}] {aname}  +{add_n}/-{del_n}  {cost_s}", id=rid))
            ol.highlighted = hl_idx

    def _render_detail(self) -> None:
        body = self.query_one("#ops-detail-body", Static)
        if self._active_tab == "automations":
            au = next(
                (
                    a
                    for a in self._automations
                    if (a.get("id") or a.get("automation_id")) == self._selected_auto_id
                ),
                None,
            )
            if au is None:
                body.update("No automations configured.")
                return
            trig = au.get("trigger") or {}
            lines = [
                f"[bold]{au.get('name') or au.get('id')}[/bold]  source={au.get('source')}  trust={au.get('trust_state') or 'trusted'}",
                f"Trigger: {trig.get('kind') or 'manual'} {trig.get('cron') or ''}  next={au.get('next_run_at') or '-'}  last={au.get('last_run_at') or '-'}",
            ]
            if au.get("sha256"):
                lines.append(f"SHA-256: {str(au.get('sha256'))[:16]}...")
            if au.get("prompt"):
                lines.append(f"Prompt: {str(au.get('prompt'))[:240]}")
            body.update("\n".join(lines))
        else:
            run = next((r for r in self._runs if r.get("run_id") == self._selected_run_id), None)
            if run is None:
                body.update("No automation runs recorded.")
                return
            cost_s = _fmt_honest_usd(run.get("cost_usd"), run.get("pricing_source"))
            files = ", ".join(str(f) for f in (run.get("diff_files") or [])[:8]) or "none"
            lines = [
                f"[bold]{run.get('automation_name') or run.get('automation_id')}[/bold]  run={run.get('run_id')}  status={run.get('status')}",
                f"Trigger: {run.get('trigger_kind') or '-'}  Branch: {run.get('worktree_branch') or run.get('branch') or '-'}  Cost: {cost_s}",
                f"Files (+{run.get('diff_add') or 0}/-{run.get('diff_del') or 0}): {files}",
            ]
            if run.get("error_message"):
                lines.append(f"[red]Error: {run.get('error_message')}[/red]")
            if run.get("summary"):
                lines.append("")
                lines.append(str(run.get("summary"))[:800])
            body.update("\n".join(lines))

    async def _toggle_auto(self) -> None:
        au = next(
            (
                a
                for a in self._automations
                if (a.get("id") or a.get("automation_id")) == self._selected_auto_id
            ),
            None,
        )
        if au is None:
            return
        aid = str(au.get("id") or au.get("automation_id") or "")
        method = "automation.disable" if au.get("enabled") else "automation.enable"
        params: dict[str, Any] = {"automation_id": aid}
        if self._workspace_root:
            params["workspace_root"] = self._workspace_root
        try:
            await self._client.call(method, params)
            self.app.notify(
                f"{aid}: {'disabled' if method == 'automation.disable' else 'enabled'}", timeout=2.0
            )
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"{method} failed: {exc}", timeout=3.0)
        await self.refresh_data()

    async def _trust_auto(self) -> None:
        au = next(
            (
                a
                for a in self._automations
                if (a.get("id") or a.get("automation_id")) == self._selected_auto_id
            ),
            None,
        )
        if au is None:
            return
        aid = str(au.get("id") or au.get("automation_id") or "")
        sha = str(au.get("sha256") or "")
        params: dict[str, Any] = {"automation_id": aid, "sha256": sha, "enable": True}
        if self._workspace_root:
            params["workspace_root"] = self._workspace_root
        try:
            await self._client.call("automation.trust", params)
            self.app.notify(f"Trusted {aid}", timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"Trust failed: {exc}", timeout=3.0)
        await self.refresh_data()

    async def _trigger_auto(self) -> None:
        if not self._selected_auto_id:
            return
        params: dict[str, Any] = {"automation_id": self._selected_auto_id, "trigger_kind": "manual"}
        if self._workspace_root:
            params["workspace_root"] = self._workspace_root
        try:
            await self._client.call("automation.run.trigger", params)
            self.app.notify(f"Triggered {self._selected_auto_id}", timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"Trigger failed: {exc}", timeout=3.0)
        await self.refresh_data()

    async def _run_action(self, method: str, label: str) -> None:
        if not self._selected_run_id:
            return
        try:
            await self._client.call(method, {"run_id": self._selected_run_id})
            self.app.notify(f"{label}: {self._selected_run_id}", timeout=2.0)
        except Exception as exc:  # noqa: BLE001
            self.app.notify(f"{method} failed: {exc}", timeout=3.0)
        await self.refresh_data()

    async def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "ops-list":
            return
        oid = str(event.option.id or "")
        if not oid or oid == "__empty__":
            return
        if self._active_tab == "automations" and oid != self._selected_auto_id:
            self._selected_auto_id = oid
            self._render_detail()
        elif self._active_tab == "inbox" and oid != self._selected_run_id:
            self._selected_run_id = oid
            self._render_detail()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "ops-close":
            self.post_message(PickerCancelled())
        elif bid == "ops-tab-auto":
            self._active_tab = "automations"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif bid == "ops-tab-inbox":
            self._active_tab = "inbox"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif bid == "ops-refresh":
            await self.refresh_data()
        elif bid == "ops-auto-toggle":
            await self._toggle_auto()
        elif bid == "ops-auto-trust":
            await self._trust_auto()
        elif bid == "ops-auto-trigger":
            await self._trigger_auto()
        elif bid == "ops-run-apply":
            await self._run_action("automation.run.apply", "Applied run")
        elif bid == "ops-run-discard":
            await self._run_action("automation.run.discard", "Discarded run")
        elif bid == "ops-run-cancel":
            await self._run_action("automation.run.cancel", "Cancelled run")

    async def on_key(self, event: Any) -> None:
        if event.key == "escape":
            event.stop()
            self.post_message(PickerCancelled())
        elif event.key in ("1", "left") and self._active_tab != "automations":
            event.stop()
            self._active_tab = "automations"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif event.key in ("2", "right") and self._active_tab != "inbox":
            event.stop()
            self._active_tab = "inbox"
            self._sync_tab_chrome()
            await self.refresh_data()
        elif event.key == "r":
            event.stop()
            await self.refresh_data()
        elif event.key in ("space", "e") and self._active_tab == "automations":
            event.stop()
            await self._toggle_auto()
        elif event.key == "t" and self._active_tab == "automations":
            event.stop()
            await self._trust_auto()
        elif event.key == "x" and self._active_tab == "automations":
            event.stop()
            await self._trigger_auto()
        elif event.key == "a" and self._active_tab == "inbox":
            event.stop()
            await self._run_action("automation.run.apply", "Applied run")
        elif event.key == "d" and self._active_tab == "inbox":
            event.stop()
            await self._run_action("automation.run.discard", "Discarded run")
        elif event.key == "c" and self._active_tab == "inbox":
            event.stop()
            await self._run_action("automation.run.cancel", "Cancelled run")


__all__ = [
    "AutomationsPanel",
    "PluginsPanel",
    "TasksAgentsPanel",
]
