"""Slash command execution and drawer/tab routing for TobiTuiApp."""

from __future__ import annotations

import asyncio
from typing import Any

from textual.containers import VerticalScroll
from textual.widgets import Static

from . import __version__
from . import commands as command_mod
from .client import RpcError
from .tui_format import (
    format_command_result,
)
from .tui_ops_panels import (
    AutomationsPanel,
    PluginsPanel,
    TasksAgentsPanel,
)
from .tui_pickers import (
    InspectorDrawerPanel,
    ModelPickerPanel,
    PermissionsPickerPanel,
    ResumePickerPanel,
    SessionStatusPanel,
    ThemePickerPanel,
    UndoTurnPanel,
)
from .tui_styles import (
    _to_selectable_renderable,
    reset_windows_input_mode,
)


class TuiCommandsMixin:
    """Mixin handling slash-command execution and picker/drawer routing for ``TobiTuiApp``."""

    # ------------------------------------------------------------------
    # Slash Commands
    # ------------------------------------------------------------------
    _STATUS_TAB_COMMANDS: dict[str, str] = {
        "/status": "overview",
        "/context": "context",
        "/cost": "cost",
        "/usage": "cost",
        "/stats": "cost",
    }
    _DRAWER_COMMANDS: frozenset[str] = frozenset(
        {
            "/help",
            "/doctor",
            "/mcp",
            "/plugins",
            "/plugin",
            "/hooks",
            "/diff",
            "/worktree",
            "/remote-control",
            "/rc",
            "/archive",
        }
    )

    def _merge_snapshot(self, data: dict[str, Any]) -> None:
        for k in (
            "provider",
            "model",
            "profile",
            "sandbox_policy",
            "approval_policy",
            "plan_mode",
            "reasoning_effort",
            "plan_goal",
            "plan_steps",
        ):
            if k in data and data[k] is not None:
                self._snapshot[k] = data[k]
        if "plan_goal" in data or "plan_steps" in data:
            self._plan_goal = str(self._snapshot.get("plan_goal") or "")
            self._plan_steps = list(self._snapshot.get("plan_steps") or [])
            self._sync_plan_bar()

    async def _show_shortcuts(self) -> None:
        txt = (
            "  /            Open slash-command & argument autocomplete\n"
            "  Tab / ↑ / ↓  Navigate and apply command completion\n"
            "  Enter        Send message or execute command\n"
            "  Esc          Close menu / drawer, or cancel running turn\n"
            "  Ctrl+C       Copy selected text, interrupt running turn, or quit when idle\n"
            "  Ctrl+D       Quit and print reconnect command\n"
            "  Mouse        Drag anywhere in transcript to select text, or drag scrollbar"
        )
        await self._open_picker(InspectorDrawerPanel("Keyboard Shortcuts", txt, copy_text=txt))

    async def _handle_slash_command(self, raw: str) -> None:
        parsed = command_mod.parse_command(raw)
        name = parsed.name
        if name in ("/exit", "/quit"):
            self.exit(0)
            return

        if name == "/theme" and not parsed.args:
            await self._open_picker(
                ThemePickerPanel(sorted(self.available_themes.keys()), self.theme)
            )
            return
        if name == "/theme" and parsed.args:
            target = parsed.args.strip()
            if target in self.available_themes:
                await self._commit_theme(target)
            else:
                self._restore_preview_theme()
                await self._append_widget(
                    Static(
                        f"Unknown theme {target!r}. Run /theme to browse all {len(self.available_themes)} themes.",
                        classes="cmd-output",
                    )
                )
            return

        if name == "/model" and not parsed.args:
            models: list[dict[str, Any]] = []
            try:
                resp = await asyncio.wait_for(
                    self.client.call(
                        "provider.models",
                        {
                            "provider": self._snapshot.get("provider"),
                            "workspace_root": self.workspace_root,
                        },
                    ),
                    timeout=5.0,
                )
                if isinstance(resp, dict) and isinstance(resp.get("models"), list):
                    models = resp["models"]
            except Exception:  # noqa: BLE001
                models = []
            cur_model = str(self._snapshot.get("model") or "").strip()
            if cur_model and not any(str(m.get("id") or "") == cur_model for m in models):
                models.insert(0, {"id": cur_model})
            await self._open_picker(ModelPickerPanel(models, cur_model))
            return

        if name == "/permissions" and not parsed.args:
            await self._open_picker(
                PermissionsPickerPanel(
                    str(self._snapshot.get("sandbox_policy") or "workspace-write"),
                    str(self._snapshot.get("approval_policy") or "on-request"),
                )
            )
            return

        if name in self._STATUS_TAB_COMMANDS:
            inspect_data: dict[str, Any] = {}
            if self.thread_id:
                try:
                    resp = await self.client.call("context.inspect", {"thread_id": self.thread_id})
                    if isinstance(resp, dict):
                        inspect_data = resp
                except RpcError:
                    inspect_data = {}
            await self._open_picker(
                SessionStatusPanel(
                    inspect_data,
                    self._snapshot,
                    version=__version__,
                    initial_tab=self._STATUS_TAB_COMMANDS[name],
                )
            )
            return

        if name == "/tasks" and not parsed.args:
            await self._open_picker(
                TasksAgentsPanel(self.client, self.thread_id, initial_tab="tasks")
            )
            return

        if name == "/agents" and not parsed.args:
            await self._open_picker(
                TasksAgentsPanel(self.client, self.thread_id, initial_tab="agents")
            )
            return

        if name in ("/plugins", "/plugin") and not parsed.args:
            await self._open_picker(PluginsPanel(self.client, self.thread_id))
            return

        if name == "/automations" and not parsed.args:
            await self._open_picker(AutomationsPanel(self.client, self.workspace_root))
            return

        if name in ("/undo", "/rewind") and not parsed.args and self.thread_id:
            if not self._turn_history:
                await self._append_widget(
                    Static(
                        "[dim]No turns available to undo in this thread.[/dim]",
                        classes="cmd-output",
                    )
                )
            else:
                await self._open_picker(
                    UndoTurnPanel(self.client, self.thread_id, list(self._turn_history))
                )
            return

        if name == "/resume" and not parsed.args:
            threads: list[dict[str, Any]] = []
            try:
                resp = await asyncio.wait_for(
                    self.client.call(
                        "thread.list",
                        {"workspace_root": self.workspace_root, "limit": 50}
                        if self.workspace_root
                        else {"limit": 50},
                    ),
                    timeout=5.0,
                )
                if isinstance(resp, dict) and isinstance(resp.get("threads"), list):
                    threads = resp["threads"]
            except RpcError as exc:
                await self._append_widget(Static(f"[red]error: {exc}[/red]", classes="cmd-output"))
                return
            if not threads:
                await self._append_widget(
                    Static("No saved threads found in this workspace.", classes="cmd-output")
                )
                return
            await self._open_picker(ResumePickerPanel(threads, self.thread_id))
            return

        ctx = command_mod.CommandContext(
            client=self.client, thread_id=self.thread_id, workspace_root=self.workspace_root
        )
        try:
            result = await command_mod.dispatch(parsed, ctx)
        except RpcError as exc:
            await self._append_widget(Static(f"[red]error: {exc}[/red]", classes="cmd-output"))
            return

        if not result.handled:
            await self._append_widget(
                Static(f"unknown command: {parsed.name} (try /help)", classes="cmd-output")
            )
            return

        if result.kind == "provider_wizard":
            from .wizard import run_provider_wizard

            saved: dict[str, Any] | None = None
            with self.suspend():
                saved = run_provider_wizard(workspace_root=self.workspace_root)
            if not self.is_headless:
                reset_windows_input_mode(getattr(self, "_driver", None))
            if saved and self.thread_id:
                res = await self.client.call(
                    "thread.configure",
                    {
                        "thread_id": self.thread_id,
                        "provider": saved["provider"],
                        "model": saved["default_model"],
                        "provider_protocol": saved["protocol"],
                        "billing_mode": saved["billing_mode"],
                    },
                )
                if isinstance(res, dict):
                    self._merge_snapshot(res)
            await self._refresh_catalog_and_provider()
            self._refresh_chrome()
            if saved:
                await self._append_widget(
                    Static(
                        f"Configured provider={saved['provider']} model={saved['default_model']}",
                        classes="cmd-output",
                    )
                )
            return

        if result.kind == "man" and isinstance(result.output, dict):
            md_txt = str(result.output.get("markdown") or "")
            cmd_title = str(result.output.get("command") or "/help")
            await self._open_picker(
                InspectorDrawerPanel(
                    f"Help · {cmd_title}",
                    md_txt,
                    copy_text=md_txt,
                    is_markdown=True,
                )
            )
            return

        out = result.output
        if (
            result.kind == "prompt"
            or (isinstance(out, dict) and out.get("kind") == "prompt" and out.get("prompt"))
        ) and isinstance(out, dict):
            disp = str(out.get("display_prompt") or "") or None
            pm = out.get("plan_mode") if "plan_mode" in out else None
            if pm is not None:
                self._snapshot["plan_mode"] = bool(pm)
                self._refresh_chrome()
            await self._start_user_prompt(
                str(out["prompt"]),
                display_prompt=disp,
                plan_mode=bool(pm) if pm is not None else None,
            )
            return
        if isinstance(out, dict) and out.get("action") == "switch_thread" and out.get("thread_id"):
            new_tid = str(out["thread_id"])
            if self.thread_id and self.thread_id != new_tid:
                await self._detach_current_thread()
            await self._reset_transcript_state()
            self.thread_id = new_tid
            try:
                snap = await self.client.attach(self.thread_id)
                if isinstance(snap, dict):
                    self._snapshot = snap
            except Exception:  # noqa: BLE001
                self._merge_snapshot(out)
            self._refresh_chrome()
            self.notify(f"Switched to reloaded thread {self.thread_id[:16]}", timeout=2.5)
            return

        if name in ("/clear", "/new", "/reset") and isinstance(out, dict) and out.get("thread_id"):
            new_tid = str(out["thread_id"])
            if self.thread_id and self.thread_id != new_tid:
                await self._detach_current_thread()
            await self._reset_transcript_state()
            self.thread_id = new_tid
            try:
                snap = await self.client.attach(self.thread_id)
                if isinstance(snap, dict):
                    self._snapshot = snap
            except Exception:  # noqa: BLE001
                self._snapshot = dict(out)
            tr = self.query_one("#transcript", VerticalScroll)
            for child in list(tr.children):
                await child.remove()
            self._refresh_chrome()
            self.notify(f"Started new thread {self.thread_id[:16]}", timeout=2.0)
            return

        if name == "/resume" and parsed.args and isinstance(out, dict) and out.get("thread_id"):
            await self._resume_thread(str(out["thread_id"]))
            return
        if isinstance(out, dict):
            self._merge_snapshot(out)
            self._refresh_chrome()

        if name in self._DRAWER_COMMANDS or (name == "/config" and "=" not in parsed.args):
            rendered = _to_selectable_renderable(
                format_command_result(name, out, use_rich=True),
                self._drawer_width(),
                unwrap_panel=True,
            )
            plain_copy = str(format_command_result(name, out, use_rich=False))
            title = f"{name}"
            await self._open_picker(InspectorDrawerPanel(title, rendered, copy_text=plain_copy))
            return

        rendered = _to_selectable_renderable(
            format_command_result(name, out, use_rich=True),
            self._content_width(),
        )
        await self._append_widget(Static(rendered, classes="cmd-output"))
