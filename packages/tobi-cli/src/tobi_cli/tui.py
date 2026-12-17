"""Interactive TUI REPL for the ``tobi`` CLI.

Uses progressive enhancement: when running on an interactive TTY with
``rich`` and ``prompt_toolkit`` available, renders formatted panels/tables,
Markdown assistant replies, thinking status, argument-aware slash-command
autocomplete, bottom status toolbar, history, and optional Vi keybindings. In
non-TTY environments (pipes, CI, StringIO unit tests), degrades cleanly to
dependency-free plain text.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import time
from typing import Any, TextIO

from . import commands as command_mod
from .client import RpcError
from .tui_format import (
    HAS_RICH,
    THEMES,
    format_banner,
    format_command_result,
    format_tool_call,
    summarize_tool_args,
)

Console: Any = None
Live: Any = None
Markdown: Any = None
_LIVE_RENDER_INTERVAL = 1.0 / 12.0

HAS_PROMPT_TOOLKIT = importlib.util.find_spec("prompt_toolkit") is not None
PromptSession: Any = None
Completer: Any = object
Completion: Any = None
EditingMode: Any = None
emacs_mode: Any = None
vi_insert_mode: Any = None
InMemoryHistory: Any = None
KeyBindings: Any = None
Style: Any = None


def _ensure_rich_live() -> bool:
    global Console, Live, Markdown
    if not HAS_RICH:
        return False
    if Console is None or Live is None or Markdown is None:
        from rich.console import Console as _Console
        from rich.live import Live as _Live
        from rich.markdown import Markdown as _Markdown

        Console = _Console
        Live = _Live
        Markdown = _Markdown
    return True


def _ensure_prompt_toolkit() -> bool:  # pragma: no cover - interactive TTY only
    global PromptSession, Completer, Completion, EditingMode
    global emacs_mode, vi_insert_mode, InMemoryHistory, KeyBindings, Style
    if not HAS_PROMPT_TOOLKIT:
        return False
    if PromptSession is None:
        from prompt_toolkit import PromptSession as _PromptSession
        from prompt_toolkit.completion import Completer as _Completer
        from prompt_toolkit.completion import Completion as _Completion
        from prompt_toolkit.enums import EditingMode as _EditingMode
        from prompt_toolkit.filters import emacs_mode as _emacs_mode
        from prompt_toolkit.filters import vi_insert_mode as _vi_insert_mode
        from prompt_toolkit.history import InMemoryHistory as _InMemoryHistory
        from prompt_toolkit.key_binding import KeyBindings as _KeyBindings
        from prompt_toolkit.styles import Style as _Style

        PromptSession = _PromptSession
        Completer = _Completer
        Completion = _Completion
        EditingMode = _EditingMode
        emacs_mode = _emacs_mode
        vi_insert_mode = _vi_insert_mode
        InMemoryHistory = _InMemoryHistory
        KeyBindings = _KeyBindings
        Style = _Style
    return True


_ARG_COMPLETIONS: dict[str, list[tuple[str, str]]] = {
    "/effort": [
        ("low", "Fastest, minimal reasoning"),
        ("medium", "Balanced reasoning effort"),
        ("high", "Deeper multi-step reasoning"),
        ("max", "Maximum reasoning budget"),
    ],
    "/fast": [
        ("on", "Use midtier-fast profile"),
        ("off", "Use frontier-cloud profile"),
    ],
    "/permissions": [
        ("ask", "Prompt before edits or shell commands"),
        ("auto", "Workspace-write sandbox with on-request approvals"),
        ("full", "Full access without prompts"),
    ],
    "/sandbox": [
        ("read-only", "Read-only filesystem access"),
        ("workspace-write", "Writes confined to workspace"),
        ("danger-full-access", "Unrestricted host access"),
    ],
    "/worktree": [
        ("list", "List active Git worktrees"),
        ("new", "Create a new isolated worktree"),
        ("apply", "Preview/apply diff from a worktree"),
        ("remove", "Remove a worktree"),
    ],
    "/mcp": [
        ("list", "List configured MCP servers"),
        ("status", "Check MCP server health"),
        ("add", "Add an MCP server"),
        ("remove", "Remove an MCP server"),
    ],
    "/plugins": [
        ("list", "List installed native Python plugins"),
        ("install", "Install a plugin package"),
        ("remove", "Remove a plugin"),
        ("init", "Scaffold a new plugin"),
    ],
    "/plugin": [
        ("list", "List installed native Python plugins"),
        ("install", "Install a plugin package"),
        ("remove", "Remove a plugin"),
        ("init", "Scaffold a new plugin"),
    ],
    "/reload": [
        ("--apply", "Re-freeze current thread with updated tools & static prefix"),
        ("thread", "Alias for --apply (switch to continuation thread)"),
    ],
}


def render_item(item: dict[str, Any], out: TextIO, *, already_streamed: bool = False) -> None:
    """Render one ``Item`` event payload to ``out``."""
    kind = item.get("kind", "?")
    status = item.get("status", "completed")
    if kind == "assistant_message":
        if already_streamed and status == "completed":
            out.write("\n")
            out.flush()
            return
        text = item.get("text") or (item.get("delta") or {}).get("text", "")
        if text:
            out.write(text)
            if status == "completed" and not text.endswith("\n"):
                out.write("\n")
            out.flush()
    elif kind == "tool_call":
        tc_status = item.get("status") or ("completed" if "result" in item else "running")
        if tc_status in ("started", "running"):
            name = item.get("tool_name") or item.get("name") or "tool"
            args = item.get("args") if isinstance(item.get("args"), dict) else {}
            summary = summarize_tool_args(name, args)
            suffix = f"  {summary}" if summary else ""
            out.write(f"\n>> tool: {name}{suffix} [running]\n")
            out.flush()
        else:
            out.write("\n" + str(format_tool_call(item, use_rich=False)) + "\n")
            out.flush()
    elif kind == "folded_segment":
        seg = item.get("segment", {})
        out.write(
            f"\n[Folded: {seg.get('goal', '?')} · "
            f"{len(seg.get('archived_steps', []))} steps saved]\n"
        )
        out.flush()
    elif kind == "telemetry":
        tel = item.get("telemetry", {})
        usd = (tel.get("cost") or {}).get("turn_cost_usd")
        usd_s = f"${usd:.4f}" if isinstance(usd, (int, float)) else "n/a"
        out.write(
            f"\n[telemetry: {tel.get('model', '?')} "
            f"kv_hit={tel.get('kv_hit_rate', 0):.3f} cost={usd_s}]\n"
        )
        out.flush()
    elif kind == "error":
        err = item.get("error")
        msg = err.get("message") if isinstance(err, dict) else item.get("message", item)
        out.write(f"\n!! error: {msg}\n")
        out.flush()
    elif kind == "approval_request":
        ap = item.get("approval", item)
        out.write(f"\n[approval needed] {ap.get('tool_name', '?')}: {ap.get('reason', '')}\n")
        cmd_prev = ap.get("command_preview")
        if cmd_prev:
            out.write(f"  preview: {cmd_prev}\n")
        out.flush()
    elif kind == "widget":
        w = item.get("widget") if isinstance(item.get("widget"), dict) else {}
        w_title = str(w.get("title") or "Interactive widget")
        w_summary = str(w.get("summary") or "").strip()
        suffix = f" — {w_summary}" if w_summary else ""
        out.write(f"\n[interactive widget] {w_title}{suffix}\n")
        out.flush()


class _SlashCommandCompleter:
    """Command + argument completer for slash commands (works in tests & TTY)."""

    def __init__(
        self, get_commands: Any, get_providers: Any = None, get_themes: Any = None
    ) -> None:
        self._get_commands = get_commands
        self._get_providers = get_providers or (lambda: [])
        self._get_themes = get_themes or (
            lambda: [(name, desc) for name, (_, desc) in THEMES.items()]
        )

    def get_completion_candidates(
        self, text_before_cursor: str
    ) -> tuple[int, list[tuple[str, str]]]:
        """Return ``(start_position, [(text, display_meta), ...])``."""
        stripped = text_before_cursor.lstrip()
        if not stripped.startswith("/"):
            return 0, []

        # Case 1: completing command name (before first space)
        if " " not in stripped:
            prefix = stripped.lower()
            seen: set[str] = set()
            matches: list[tuple[str, str]] = []
            include_aliases = len(prefix) > 1
            for cmd in self._get_commands():
                name = "/" + str(cmd.get("name", "")).lstrip("/")
                desc = str(cmd.get("description") or "")
                candidates = (
                    [name, *("/" + str(a).lstrip("/") for a in (cmd.get("aliases") or []))]
                    if include_aliases
                    else [name]
                )
                for cand in candidates:
                    low = cand.lower()
                    if low in seen or not low.startswith(prefix):
                        continue
                    seen.add(low)
                    meta = desc if cand == name else f"alias of {name}: {desc}"
                    matches.append((cand, meta))
            return -len(stripped), matches

        # Case 2: completing command arguments (after first space)
        cmd_head, _, after_space = stripped.partition(" ")
        if " " in after_space:
            return 0, []
        cmd_low = cmd_head.lower()
        arg_low = after_space.lower()
        arg_choices: list[tuple[str, str]] = []

        if cmd_low == "/theme":
            arg_choices = list(self._get_themes())
        elif cmd_low == "/help":
            seen_cmds: set[str] = set()
            for cmd in self._get_commands():
                cname = str(cmd.get("name", "")).lstrip("/")
                if cname and cname not in seen_cmds:
                    seen_cmds.add(cname)
                    arg_choices.append((cname, str(cmd.get("description") or "")))
        elif cmd_low in ("/connect", "/provider"):
            arg_choices = [("list", "Show configured providers")]
            for p in self._get_providers():
                pname = str(p.get("name") or "")
                if pname:
                    arg_choices.append(
                        (pname, f"Switch to {pname} ({p.get('default_model') or '-'})")
                    )
        elif cmd_low in _ARG_COMPLETIONS:
            arg_choices = list(_ARG_COMPLETIONS[cmd_low])

        filtered = [(txt, meta) for txt, meta in arg_choices if txt.lower().startswith(arg_low)]
        return -len(after_space), filtered

    def get_completions(self, document: Any, complete_event: Any):  # pragma: no cover - TTY hook
        if not _ensure_prompt_toolkit() or Completion is None:
            return
        start_pos, items = self.get_completion_candidates(document.text_before_cursor)
        for text, meta in items:
            yield Completion(text, start_position=start_pos, display_meta=meta)


class TuiSession:
    """Interactive REPL driving one thread over an :class:`RpcClient`."""

    def __init__(
        self,
        client: Any,
        *,
        thread_id: str | None = None,
        workspace_root: str | None = None,
        snapshot: dict[str, Any] | None = None,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        self.client = client
        self.thread_id = thread_id
        self.workspace_root = workspace_root
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self._snapshot: dict[str, Any] = dict(snapshot or {})
        self._theme: str = "default"
        self._vi_mode: bool = False
        self._last_assistant_text: str = ""
        self._commands_catalog: list[dict[str, Any]] = []
        self._providers_catalog: list[dict[str, Any]] = []
        self._provider_configured: bool = False

        self._tty = self._check_tty()
        self._use_rich = bool(self._tty and HAS_RICH and _ensure_rich_live())
        self._console = (
            (
                Console(highlight=False)
                if self.stdout is sys.stdout
                else Console(file=self.stdout, highlight=False)
            )
            if self._use_rich
            else None
        )
        self._prompt_session = self._build_prompt_session()

    def _check_tty(self) -> bool:
        try:
            return bool(self.stdin.isatty() and self.stdout.isatty())
        except Exception:  # noqa: BLE001
            return False

    def _make_prompt_style(self) -> Any:
        accent = {
            "ocean": "#3b82f6",
            "amber": "#eab308",
            "mono": "#d1d5db",
        }.get(self._theme, "#0ea5e9")
        return Style.from_dict(
            {
                "bottom-toolbar": "bg:#1f2937 #d1d5db",
                "completion-menu.completion": "bg:#111827 #e5e7eb",
                "completion-menu.completion.current": f"bg:{accent} #000000 bold",
                "completion-menu.meta.completion": "bg:#111827 #9ca3af",
                "completion-menu.meta.completion.current": f"bg:{accent} #000000",
            }
        )

    def _build_key_bindings(self) -> Any:
        kb = KeyBindings()
        insert_filter = emacs_mode | vi_insert_mode

        @kb.add("backspace", filter=insert_filter)
        def _on_backspace(event: Any) -> None:  # pragma: no cover - TTY hook
            buf = event.current_buffer
            buf.delete_before_cursor(count=1)
            if buf.document.text_before_cursor.lstrip().startswith("/"):
                buf.start_completion(select_first=False)

        @kb.add("delete", filter=insert_filter)
        def _on_delete(event: Any) -> None:  # pragma: no cover - TTY hook
            buf = event.current_buffer
            buf.delete(count=1)
            if buf.document.text_before_cursor.lstrip().startswith("/"):
                buf.start_completion(select_first=False)

        @kb.add(" ", filter=insert_filter)
        def _on_space(event: Any) -> None:  # pragma: no cover - TTY hook
            buf = event.current_buffer
            buf.insert_text(" ")
            if buf.document.text_before_cursor.lstrip().startswith("/"):
                buf.start_completion(select_first=False)

        return kb

    def _build_prompt_session(self) -> Any:
        if not (self._tty and _ensure_prompt_toolkit()):
            return None
        slash_completer = _SlashCommandCompleter(
            lambda: self._commands_catalog,
            lambda: self._providers_catalog,
        )

        class _PtCompleter(Completer):  # type: ignore[valid-type,misc]
            def get_completions(self, document: Any, complete_event: Any):
                return slash_completer.get_completions(document, complete_event)

        return PromptSession(
            history=InMemoryHistory(),
            completer=_PtCompleter(),
            complete_while_typing=True,
            key_bindings=self._build_key_bindings(),
            bottom_toolbar=self._bottom_toolbar,
            style=self._make_prompt_style(),
        )

    def _bottom_toolbar(self) -> str:
        prov = self._snapshot.get("provider") or (
            "configured" if self._provider_configured else "offline"
        )
        model = self._snapshot.get("model") or "-"
        sandbox = self._snapshot.get("sandbox_policy") or "workspace-write"
        tid = (self.thread_id or "-")[:14]
        mode = "VI" if self._vi_mode else "EMACS"
        return (
            f" {prov}/{model}  |  sandbox={sandbox}  |  {tid}  |  "
            f"theme={self._theme}  |  {mode}  |  /help · /connect · /exit "
        )

    def _emit_renderable(self, obj: Any) -> None:
        if self._console is not None and not isinstance(obj, str):
            self._console.print(obj)
            return
        text = str(obj)
        self.stdout.write(text)
        if not text.endswith("\n"):
            self.stdout.write("\n")
        self.stdout.flush()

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

        # In interactive TTY sessions, populate pricing_cache.json in the background
        # on first start if absent so pre-existing providers pick up real USD rates
        # without blocking the prompt.
        if self._tty and self._provider_configured:
            try:
                from tobi_harness.paths import pricing_cache_path

                if not pricing_cache_path().exists():
                    asyncio.get_running_loop().create_task(self._background_refresh_pricing())
            except Exception:  # noqa: BLE001
                pass

    async def _background_refresh_pricing(self) -> None:
        try:
            await asyncio.wait_for(
                self.client.call("pricing.refresh", {"model": self._snapshot.get("model")}),
                timeout=15.0,
            )
        except Exception:  # noqa: BLE001
            pass

    async def run(self, *, initial_prompt: str | None = None) -> int:
        await self._refresh_catalog_and_provider()
        self._emit_renderable(
            format_banner(
                self._snapshot,
                self._provider_configured,
                theme=self._theme,
                use_rich=self._use_rich,
            )
        )

        if initial_prompt:
            await self._run_turn(initial_prompt)

        while True:
            if self._prompt_session is not None:
                try:
                    line = await self._prompt_session.prompt_async("> ")
                except KeyboardInterrupt:
                    continue
                except EOFError:
                    self.stdout.write("\n")
                    self.stdout.flush()
                    return 0
            else:
                self.stdout.write("\n> ")
                self.stdout.flush()
                line = await self._readline()
                if line is None:
                    self.stdout.write("\n")
                    self.stdout.flush()
                    return 0

            line = line.strip("\r\n")
            if not line.strip():
                continue

            if line.startswith("/"):
                parsed = command_mod.parse_command(line)
                ctx = command_mod.CommandContext(
                    client=self.client, thread_id=self.thread_id, workspace_root=self.workspace_root
                )
                try:
                    result = await command_mod.dispatch(parsed, ctx)
                except RpcError as exc:
                    self._emit_renderable(f"error: {exc}")
                    continue

                if result.exit_requested:
                    self._emit_renderable("bye")
                    return 0
                if not result.handled:
                    self._emit_renderable(f"unknown command: {parsed.name} (try /help)")
                    continue
                if result.kind == "provider_wizard":
                    await self._handle_provider_wizard(result)
                    await self._refresh_catalog_and_provider()
                    continue
                if (
                    isinstance(result.output, dict)
                    and result.output.get("kind") == "prompt"
                    and result.output.get("prompt")
                ):
                    await self._run_turn(
                        str(result.output["prompt"]),
                        display_prompt=str(result.output.get("display_prompt") or "") or None,
                        plan_mode=result.output.get("plan_mode")
                        if "plan_mode" in result.output
                        else None,
                    )
                    continue

                await self._apply_client_side_state(parsed, result)
                self._render_command(parsed.name, result)
                continue

            await self._run_turn(line)

    async def _apply_client_side_state(
        self, parsed: command_mod.ParsedCommand, result: command_mod.CommandResult
    ) -> None:
        name = parsed.name
        if name == "/vim":
            self._vi_mode = not self._vi_mode
            if self._prompt_session is not None and EditingMode is not None:
                self._prompt_session.editing_mode = (
                    EditingMode.VI if self._vi_mode else EditingMode.EMACS
                )
            result.output = f"Vim keybindings: {'ON' if self._vi_mode else 'OFF'}"
            return
        if name == "/theme":
            arg = parsed.args.strip().lower()
            if not arg:
                lines = ["Available themes (usage: `/theme <name>`):"]
                for tname, (_, tdesc) in THEMES.items():
                    mark = "*" if tname == self._theme else " "
                    lines.append(f" {mark} {tname:<10} {tdesc}")
                result.output = "\n".join(lines)
                return
            if arg not in THEMES:
                result.output = f"Unknown theme {arg!r}. Choose from: {', '.join(THEMES)}"
                return
            self._theme = arg
            if self._prompt_session is not None and HAS_PROMPT_TOOLKIT:
                self._prompt_session.style = self._make_prompt_style()
            result.output = f"Theme set to: {self._theme}"
            return
        if name == "/copy" and not parsed.args:
            if self._last_assistant_text:
                result.output = (
                    f"Last response ({len(self._last_assistant_text)} chars):\n"
                    f"{self._last_assistant_text}"
                )
            else:
                result.output = "Nothing to copy yet."
            return

        out = result.output
        if not isinstance(out, dict):
            return

        if (
            name in ("/clear", "/new", "/reset") or out.get("action") == "switch_thread"
        ) and out.get("thread_id"):
            new_tid = str(out["thread_id"])
            self.thread_id = new_tid
            try:
                snap = await self.client.attach(new_tid)
                if isinstance(snap, dict):
                    self._snapshot = snap
            except Exception:  # noqa: BLE001
                self._snapshot = dict(out)
        elif name == "/resume" and parsed.args and out.get("thread_id"):
            self.thread_id = str(out["thread_id"])
            self._snapshot = dict(out)
        elif name in (
            "/model",
            "/effort",
            "/fast",
            "/permissions",
            "/sandbox",
            "/connect",
            "/provider",
            "/plan",
        ):
            for k in (
                "provider",
                "model",
                "profile",
                "sandbox_policy",
                "approval_policy",
                "reasoning_effort",
                "plan_mode",
            ):
                if k in out and out[k] is not None:
                    self._snapshot[k] = out[k]

    async def _handle_provider_wizard(self, result: command_mod.CommandResult) -> None:
        if not self._tty:
            self._emit_renderable(
                format_command_result("/connect", result.output, theme=self._theme)
            )
            return
        from .wizard import run_provider_wizard

        loop = asyncio.get_running_loop()
        saved = await loop.run_in_executor(
            None, lambda: run_provider_wizard(workspace_root=self.workspace_root, out=self.stdout)
        )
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
                for k in ("provider", "model", "profile", "sandbox_policy", "approval_policy"):
                    if k in res and res[k] is not None:
                        self._snapshot[k] = res[k]
                self._provider_configured = True
                self._emit_renderable(
                    f"Active thread switched to provider={res.get('provider')} "
                    f"model={res.get('model')}"
                )

    async def _run_turn(
        self,
        prompt: str,
        *,
        display_prompt: str | None = None,
        plan_mode: bool | None = None,
    ) -> None:
        if self.thread_id is None:
            self._emit_renderable("no active thread; start one with --continue or a prompt")
            return
        try:
            params: dict[str, Any] = {"thread_id": self.thread_id, "prompt": prompt}
            if display_prompt is not None:
                params["display_prompt"] = display_prompt
            if plan_mode is not None:
                params["plan_mode"] = plan_mode
                self._snapshot["plan_mode"] = bool(plan_mode)
            await self.client.call("turn.start", params)
        except RpcError as exc:
            self._emit_renderable(f"error starting turn: {exc}")
            return

        streamed_ids: set[str] = set()
        chunks_by_item: dict[str, list[str]] = {}
        last_live_render: dict[str, float] = {}
        last_ended_nl = True
        last_assistant_text = ""
        last_telemetry: dict[str, Any] | None = None

        prov = self._snapshot.get("provider") or "tobi"
        model = self._snapshot.get("model") or "model"
        status_ctx: Any = None
        live_ctx: Any = None

        def _set_spinner(msg: str) -> None:
            nonlocal status_ctx
            if self._console is None or live_ctx is not None:
                return
            if status_ctx is None:
                status_ctx = self._console.status(msg, spinner="dots")
                status_ctx.start()
            else:
                status_ctx.update(msg)

        def _stop_spinner() -> None:
            nonlocal status_ctx
            if status_ctx is not None:
                status_ctx.stop()
                status_ctx = None

        def _stop_live(final_text: str | None = None) -> None:
            nonlocal live_ctx
            if live_ctx is not None:
                if final_text is not None and Markdown is not None:
                    live_ctx.update(Markdown(final_text))
                live_ctx.stop()
                live_ctx = None

        _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")

        loop = asyncio.get_running_loop()
        last_reschedule = loop.time()
        try:
            async with asyncio.timeout(300) as turn_timeout:
                while True:
                    try:
                        envelope = await self.client.next_event()
                    except asyncio.CancelledError:
                        break
                    except Exception:  # noqa: BLE001
                        break

                    now_loop = loop.time()
                    if now_loop - last_reschedule >= 5.0:
                        turn_timeout.reschedule(now_loop + 300)
                        last_reschedule = now_loop

                    params = envelope.get("params") or {}
                    ev = params.get("event")
                    payload = params.get("payload") or {}
                    item_id = str(payload.get("item_id") or "")
                    kind = payload.get("kind")

                    if ev == "item.delta" and kind == "assistant_message":
                        delta_obj = payload.get("delta") or {}
                        if delta_obj.get("reasoning"):
                            _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                        delta_text = delta_obj.get("text") or ""
                        if delta_text:
                            buf = chunks_by_item.setdefault(item_id, [])
                            buf.append(delta_text)
                            if (
                                self._console is not None
                                and Markdown is not None
                                and Live is not None
                            ):
                                _stop_spinner()
                                if live_ctx is None:
                                    self._console.print()
                                    live_ctx = Live(
                                        Markdown("".join(buf)),
                                        console=self._console,
                                        refresh_per_second=12,
                                        transient=False,
                                    )
                                    live_ctx.start()
                                    last_live_render[item_id] = time.monotonic()
                                else:
                                    now = time.monotonic()
                                    if (
                                        now - last_live_render.get(item_id, 0.0)
                                        >= _LIVE_RENDER_INTERVAL
                                    ):
                                        last_live_render[item_id] = now
                                        live_ctx.update(Markdown("".join(buf)))
                            else:
                                self.stdout.write(delta_text)
                                self.stdout.flush()
                                streamed_ids.add(item_id)
                                last_ended_nl = delta_text.endswith("\n")
                    elif ev == "item.started" and kind == "tool_call":
                        _stop_live()
                        tname = str(payload.get("tool_name") or payload.get("name") or "tool")
                        targs = (
                            payload.get("args") if isinstance(payload.get("args"), dict) else None
                        )
                        tsum = summarize_tool_args(tname, targs)
                        if self._console is not None:
                            _set_spinner(
                                f"[cyan]Running {tname}"
                                + (f": {tsum}" if tsum else "")
                                + "...[/cyan]"
                            )
                        else:
                            render_item(payload, self.stdout)
                    elif ev == "item.completed":
                        if kind == "assistant_message":
                            _stop_spinner()
                            last_live_render.pop(item_id, None)
                            buffered = "".join(chunks_by_item.pop(item_id, []))
                            full_text = str(payload.get("text") or buffered)
                            if full_text:
                                last_assistant_text = full_text
                            if self._console is not None and Markdown is not None:
                                if live_ctx is not None:
                                    _stop_live(full_text)
                                elif full_text.strip():
                                    self._console.print()
                                    self._console.print(Markdown(full_text))
                            else:
                                already = item_id in streamed_ids
                                if already:
                                    if not last_ended_nl:
                                        self.stdout.write("\n")
                                        self.stdout.flush()
                                elif full_text:
                                    render_item(
                                        {
                                            "kind": "assistant_message",
                                            "status": "completed",
                                            "text": full_text,
                                        },
                                        self.stdout,
                                    )
                        elif kind == "tool_call":
                            _stop_spinner()
                            rendered_tc = format_tool_call(
                                payload, theme=self._theme, use_rich=self._use_rich
                            )
                            if self._console is not None:
                                self._console.print(rendered_tc)
                            else:
                                self.stdout.write("\n" + str(rendered_tc) + "\n")
                                self.stdout.flush()
                            _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                        elif kind == "telemetry":
                            last_telemetry = payload
                        else:
                            _stop_spinner()
                            render_item(payload, self.stdout)
                    elif ev == "approval.requested":
                        _stop_spinner()
                        await self._resolve_approval_prompt(payload)
                        _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                    elif ev == "plan.mode_changed":
                        pm = bool(payload.get("plan_mode"))
                        self._snapshot["plan_mode"] = pm
                        _stop_live()
                        _stop_spinner()
                        self._emit_renderable(f"[plan mode: {'ON' if pm else 'OFF'}]")
                        _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                    elif ev == "plan.updated":
                        steps = (
                            payload.get("steps") if isinstance(payload.get("steps"), list) else []
                        )
                        done = sum(
                            1 for s in steps if isinstance(s, dict) and s.get("status") == "done"
                        )
                        if steps:
                            _stop_spinner()
                            self._emit_renderable(f"[plan: {done}/{len(steps)} steps]")
                            _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                    elif ev == "plan.approval_requested":
                        _stop_live()
                        _stop_spinner()
                        await self._resolve_plan_approval_prompt(payload)
                        _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                    elif ev == "question.requested":
                        _stop_live()
                        _stop_spinner()
                        await self._resolve_question_prompt(payload)
                        _set_spinner(f"[cyan]Thinking ({prov}/{model})...[/cyan]")
                    elif ev == "thread.rolled_back":
                        _stop_live()
                        _stop_spinner()
                        self._emit_renderable(
                            f"[rolled back to {payload.get('target_turn_id', '?')}]"
                        )
                    elif ev == "error":
                        _stop_spinner()
                        render_item({"kind": "error", **payload}, self.stdout)
                        if payload.get("turn_id"):
                            break

                    if ev in ("turn.completed", "turn.failed", "turn.cancelled"):
                        _stop_spinner()
                        if last_telemetry is not None:
                            if self._console is not None:
                                tel = last_telemetry.get("telemetry", {})
                                usd = (tel.get("cost") or {}).get("turn_cost_usd")
                                usd_s = f"${usd:.4f}" if isinstance(usd, (int, float)) else "n/a"
                                self._console.print(
                                    f"[dim][telemetry: {tel.get('model', '?')} "
                                    f"kv_hit={tel.get('kv_hit_rate', 0):.3f} cost={usd_s}][/dim]"
                                )
                            else:
                                render_item(last_telemetry, self.stdout)
                        break
        except TimeoutError:
            pass
        except KeyboardInterrupt:
            _stop_spinner()
            try:
                await self.client.call("turn.cancel", {"thread_id": self.thread_id})
            except Exception:  # noqa: BLE001
                pass
            self._emit_renderable("[turn cancelled]")
        finally:
            _stop_live()
            _stop_spinner()

        if last_assistant_text:
            self._last_assistant_text = last_assistant_text

    async def _resolve_approval_prompt(self, payload: dict[str, Any]) -> None:
        ap = payload.get("approval", payload)
        ap_id = ap.get("approval_id")
        if not ap_id or not self.thread_id:
            return
        render_item({"kind": "approval_request", "approval": ap}, self.stdout)
        prefix = str(ap.get("suggested_prefix") or "").strip()
        decision = "deny"
        if self._tty:
            if prefix:
                self.stdout.write(
                    f'  Allow? [y] once / [a] thread / [p] always "{prefix}" / [N] deny: '
                )
            else:
                self.stdout.write("  Allow? [y] once / [a] thread / [N] deny: ")
            self.stdout.flush()
            ans = (await self._readline() or "").strip().lower()
            if ans in ("y", "yes"):
                decision = "allow_once"
            elif ans in ("a", "all", "thread"):
                decision = "allow_thread"
            elif prefix and ans in ("p", "prefix"):
                decision = "allow_prefix"
        try:
            await self.client.call(
                "approval.resolve",
                {"thread_id": self.thread_id, "approval_id": ap_id, "decision": decision},
            )
        except Exception:  # noqa: BLE001
            pass

    async def _resolve_plan_approval_prompt(self, payload: dict[str, Any]) -> None:
        pa = (
            payload.get("plan_approval")
            if isinstance(payload.get("plan_approval"), dict)
            else payload
        )
        ap_id = str((pa or {}).get("approval_id") or "")
        if not ap_id or not self.thread_id:
            return
        title = str((pa or {}).get("title") or "Implementation Plan")
        plan_text = str((pa or {}).get("plan") or "")
        if self._console is not None and Markdown is not None:
            self._console.print(f"\n[bold yellow]Plan Ready for Review:[/bold yellow] {title}")
            if plan_text.strip():
                self._console.print(Markdown(plan_text))
        else:
            self.stdout.write(f"\n[plan ready] {title}\n{plan_text}\n")
            self.stdout.flush()
        decision = "approve"
        feedback = ""
        if self._tty:
            self.stdout.write("  Approve plan? [Y] approve / [r] revise / [n] reject: ")
            self.stdout.flush()
            ans = (await self._readline() or "").strip().lower()
            if ans in ("n", "no", "reject"):
                decision = "reject"
            elif ans in ("r", "revise"):
                decision = "revise"
                self.stdout.write("  Revision feedback: ")
                self.stdout.flush()
                feedback = (await self._readline() or "").strip()
        try:
            params: dict[str, Any] = {
                "thread_id": self.thread_id,
                "approval_id": ap_id,
                "decision": decision,
            }
            if feedback:
                params["feedback"] = feedback
            await self.client.call("plan.resolve", params)
        except Exception:  # noqa: BLE001
            pass

    async def _resolve_question_prompt(self, payload: dict[str, Any]) -> None:
        q_req = payload.get("question") if isinstance(payload.get("question"), dict) else payload
        qid = str((q_req or {}).get("question_id") or "")
        if not qid or not self.thread_id:
            return
        questions = q_req.get("questions") if isinstance(q_req.get("questions"), list) else []
        title = str((q_req or {}).get("title") or "").strip()
        if not self._tty:
            try:
                await self.client.call(
                    "question.resolve",
                    {"thread_id": self.thread_id, "question_id": qid, "cancelled": True},
                )
            except Exception:  # noqa: BLE001
                pass
            return

        if title:
            self.stdout.write(f"\n[question] {title}\n")
        answers: list[dict[str, Any]] = []
        cancelled = False
        for idx, raw_q in enumerate(questions, 1):
            if not isinstance(raw_q, dict):
                continue
            item_id = str(raw_q.get("id") or f"q{idx}")
            q_text = str(raw_q.get("question") or "").strip()
            opts = raw_q.get("options") if isinstance(raw_q.get("options"), list) else []
            multi = bool(raw_q.get("multi_select", False))
            self.stdout.write(f"\n{idx}. {q_text}\n")
            for oidx, opt in enumerate(opts, 1):
                if isinstance(opt, dict):
                    desc = f" — {opt.get('description')}" if opt.get("description") else ""
                    self.stdout.write(f"   [{oidx}] {opt.get('label', '')}{desc}\n")
            hint = "number(s) e.g. 1,2" if multi else "number"
            prompt_str = (
                f"  Select {hint}, type custom answer, or 'skip': "
                if opts
                else "  Answer (or 'skip'): "
            )
            self.stdout.write(prompt_str)
            self.stdout.flush()
            ans = (await self._readline() or "").strip()
            if ans.lower() in ("skip", "cancel", "q"):
                cancelled = True
                break
            selected: list[str] = []
            other_text = ""
            if opts and ans:
                parts = [p.strip() for p in ans.split(",") if p.strip()] if multi else [ans]
                if all(p.isdigit() and 1 <= int(p) <= len(opts) for p in parts):
                    for p in parts:
                        lbl = str((opts[int(p) - 1] or {}).get("label") or "").strip()
                        if lbl and lbl not in selected:
                            selected.append(lbl)
                else:
                    other_text = ans
            elif ans:
                other_text = ans
            entry: dict[str, Any] = {"id": item_id, "question": q_text, "selected": selected}
            if other_text:
                entry["other_text"] = other_text
            answers.append(entry)

        try:
            await self.client.call(
                "question.resolve",
                {
                    "thread_id": self.thread_id,
                    "question_id": qid,
                    "answers": [] if cancelled else answers,
                    "cancelled": cancelled,
                },
            )
        except Exception:  # noqa: BLE001
            pass

    def _render_command(self, cmd_name: str, result: command_mod.CommandResult) -> None:
        rendered = format_command_result(
            cmd_name,
            result.output,
            theme=self._theme,
            use_rich=self._use_rich,
        )
        self._emit_renderable(rendered)

    def _render_help(self, help_obj: dict[str, Any]) -> None:
        self._emit_renderable(
            format_command_result("/help", help_obj, theme=self._theme, use_rich=self._use_rich)
        )

    async def _readline(self) -> str | None:
        loop = asyncio.get_running_loop()
        try:
            raw = await loop.run_in_executor(None, self.stdin.readline)
            return raw if raw != "" else None
        except Exception:  # noqa: BLE001
            return None


__all__ = ["TuiSession", "render_item"]
