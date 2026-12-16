"""Headless Textual pilot tests for Codex/Pi-style ``TobiTuiApp`` and inline pickers."""

from __future__ import annotations

import asyncio

from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Collapsible, Input, OptionList, Static
from tobi_cli.client import RpcClient, make_transport
from tobi_cli.tui_app import TobiTuiApp, format_disconnect_summary, reset_windows_input_mode
from tobi_cli.tui_pickers import (
    ModelPickerPanel,
    PermissionsPickerPanel,
    ThemePickerPanel,
)


async def test_tui_app_layout_completions_pickers_and_collapsibles(fake_kernel) -> None:
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)

        # Override turn handler to emit 2 tool_calls + assistant Markdown + telemetry
        async def _multi_cmd_turn(params):
            fake_kernel._emit(
                tid,
                "item.started",
                {
                    "turn_id": "t1",
                    "item_id": "tc1",
                    "kind": "tool_call",
                    "status": "running",
                    "tool_name": "shell",
                    "args": {"command": "git status"},
                },
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "tc1",
                    "kind": "tool_call",
                    "status": "completed",
                    "tool_name": "shell",
                    "args": {"command": "git status"},
                    "result": {"ok": True, "exit_code": 0, "output": "clean"},
                },
            )
            fake_kernel._emit(
                tid,
                "item.started",
                {
                    "turn_id": "t1",
                    "item_id": "tc2",
                    "kind": "tool_call",
                    "status": "running",
                    "tool_name": "read_file",
                    "args": {"path": "README.md"},
                },
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "tc2",
                    "kind": "tool_call",
                    "status": "completed",
                    "tool_name": "read_file",
                    "args": {"path": "README.md"},
                    "result": {"ok": True, "exit_code": 0, "output": "# Tobi"},
                },
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "a1",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": "Checked **repo** status and `README.md`.",
                },
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "tel1",
                    "kind": "telemetry",
                    "telemetry": {
                        "model": "claude-sonnet-4-5",
                        "prompt_tokens": 200,
                        "cached_tokens": 150,
                        "output_tokens": 40,
                        "kv_hit_rate": 0.75,
                        "cost": {"turn_cost_usd": 0.001, "session_cost_usd": 0.001},
                    },
                },
            )
            fake_kernel._emit(tid, "turn.completed", {"turn_id": "t1"})
            return {"turn_id": "t1", "thread_id": tid}

        fake_kernel._rpc_turn_start = _multi_cmd_turn

        app = TobiTuiApp(client, thread_id=tid, workspace_root=".", snapshot=snap)
        async with app.run_test(size=(110, 34)) as pilot:
            await pilot.pause()
            # Core chrome mounted + IME cursor aligned cleanly with focused empty placeholder
            comp = app.query_one("#composer", Input)
            assert app.query_one("#header-bar", Static) is not None
            assert comp.has_focus
            assert comp.placeholder == ""
            assert comp.cursor_screen_offset.x == comp.content_region.x
            comp.value = "你好"
            comp.cursor_position = 2
            await pilot.pause()
            assert comp.cursor_screen_offset.x == comp.content_region.x + 4
            comp.value = ""
            await pilot.pause()
            assert app.query_one("#status-footer", Static) is not None

            # 1. Typing / shows all commands (not capped at 12), and deleting /hel back to /h keeps completions alive
            menu = app.query_one("#cmd-completions", OptionList)
            await pilot.press("/")
            await pilot.pause()
            assert str(menu.styles.display) == "block"
            assert menu.highlighted == 0
            assert menu.option_count == len(app._commands_catalog)
            shown_ids = {menu.get_option_at_index(i).id for i in range(menu.option_count)}
            assert {"/help", "/theme", "/plan", "/export"} <= shown_ids
            await pilot.press("h", "e", "l")
            await pilot.pause()
            assert str(menu.styles.display) == "block"
            assert menu.highlighted == 0
            await pilot.press("backspace", "backspace")
            await pilot.pause()
            assert comp.value == "/h"
            assert str(menu.styles.display) == "block"
            assert menu.highlighted == 0
            assert any(menu.get_option_at_index(i).id == "/help" for i in range(menu.option_count))

            # 2. Trailing space after /theme shows all Textual themes + live split-pane diff preview
            import tobi_cli.tui_app as app_mod
            from tobi_cli.tui_pickers import render_theme_diff_preview

            assert "OptionList > .option-list--option-highlighted" in app_mod._TCSS
            assert "color: auto;" in app_mod._TCSS

            orig_theme = app.theme
            await pilot.press("backspace", "backspace")
            for ch in "/theme ":
                await pilot.press(ch)
            await pilot.pause()
            assert str(menu.styles.display) == "block"
            assert menu.option_count == len(app.available_themes)
            preview_pane = app.query_one("#cmd-theme-preview", Static)
            assert str(preview_pane.styles.display) == "block"
            await pilot.press("down")
            await pilot.pause()
            assert app.theme != orig_theme
            for th in ("ansi-dark", "ansi-light", "catppuccin-mocha", "catppuccin-latte"):
                rendered_prev = render_theme_diff_preview(app.available_themes[th])
                assert f"Theme: {th}" in rendered_prev.plain
            await pilot.press("escape")
            await pilot.pause()
            assert str(preview_pane.styles.display) == "none"
            assert app.theme == orig_theme

            # 3. Clear input & run /theme (no args) -> opens split-pane ThemePickerPanel
            comp.value = "/theme"
            await pilot.press("enter")
            await pilot.pause()
            slot = app.query_one("#picker-slot", Vertical)
            assert str(slot.styles.display) == "block"
            assert isinstance(slot.children[0], ThemePickerPanel)
            assert comp.placeholder == "Ask Tobi to do anything"
            initial_theme = app.theme
            await pilot.press("down")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            assert str(slot.styles.display) == "none"
            assert app.theme == initial_theme

            # 4. Run /permissions -> opens PermissionsPickerPanel & Esc closes
            comp.value = "/permissions"
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(slot.children[0], PermissionsPickerPanel)
            await pilot.press("escape")
            await pilot.pause()
            assert str(slot.styles.display) == "none"

            # 5. Run /model -> opens ModelPickerPanel & Esc closes
            comp.value = "/model"
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(slot.children[0], ModelPickerPanel)
            await pilot.press("escape")
            await pilot.pause()
            assert str(slot.styles.display) == "none"

            # 6. Run /help compact -> opens InspectorDrawerPanel with Markdown (without cluttering #transcript), Esc closes
            tr = app.query_one("#transcript", VerticalScroll)
            assert len(tr.children) == 0
            comp.value = "/help compact"
            await pilot.press("enter")
            await pilot.pause()
            from tobi_cli.tui_pickers import InspectorDrawerPanel

            assert str(slot.styles.display) == "block"
            assert isinstance(slot.children[0], InspectorDrawerPanel)
            assert len(app.query("#picker-slot Markdown")) >= 1
            assert len(tr.children) == 0
            await pilot.press("escape")
            await pilot.pause()
            assert str(slot.styles.display) == "none"

            # 7. Run a multi-command turn -> CommandGroupCollapsible mounts collapsed, clicks open
            comp.value = "inspect repo"
            await pilot.press("enter")
            for _ in range(20):
                await pilot.pause()
                await asyncio.sleep(0.01)
                if app._active_turn_task is None or app._active_turn_task.done():
                    break

            groups = list(app.query("Collapsible.cmd-group"))
            assert len(groups) == 1
            grp = groups[0]
            assert isinstance(grp, Collapsible)
            assert grp.title == "Ran 1 command, read 1 file"
            assert grp.collapsed is True
            # Contents exist inside Collapsible.Contents and expand when toggled
            contents = grp.query_one(Collapsible.Contents)
            assert len(contents.children) == 2
            grp.collapsed = False
            await pilot.pause()
            assert contents.display is True

            assert app._session_totals["prompt_tokens"] == 200
            assert app._session_totals["cached_tokens"] == 150
    finally:
        await client.close()


def test_format_disconnect_summary() -> None:
    msg = format_disconnect_summary(
        "thr_abc123", {"prompt_tokens": 1000, "cached_tokens": 800, "output_tokens": 250}
    )
    assert "tobi -r thr_abc123" in msg
    assert "total=1,250" in msg
    assert "1,000 (+ 800 cached)" in msg


def test_reset_windows_input_mode(monkeypatch) -> None:
    import tobi_cli.tui_app as app_mod

    written: list[str] = []

    class _FakeDriver:
        def write(self, data: str) -> None:
            written.append(data)

        def flush(self) -> None:
            written.append("<flush>")

    monkeypatch.setattr(app_mod.sys, "platform", "win32")
    reset_windows_input_mode(_FakeDriver())
    assert written == ["\x1b[?9001l\x1b[>4;0m", "<flush>"]

    written.clear()
    monkeypatch.setattr(app_mod.sys, "platform", "linux")
    reset_windows_input_mode(_FakeDriver())
    assert written == []


async def test_double_attach_real_kernel_renders_assistant_once(
    _isolate_cli_tobi_home, monkeypatch
) -> None:
    from tobi_harness.kernel import ServerKernel
    from tobi_harness.stores.archive_store import ArchiveStore
    from tobi_harness.stores.session_store import SessionStore

    for var in ("TOBI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    base = _isolate_cli_tobi_home / "double_attach"
    ws = base / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    kernel = ServerKernel(
        store=SessionStore(base / "state.sqlite"),
        archive=ArchiveStore(base / "sessions"),
        workspace_root=str(ws),
    )
    client = RpcClient(make_transport("inprocess", kernel=kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": str(ws), "bare": True})
        tid = created["thread_id"]
        # Simulate two attaches (e.g. -r resume path)
        await client.attach(tid)
        snap = await client.attach(tid)
        assert len(kernel._require_thread(tid).subscribers) == 1

        app = TobiTuiApp(client, thread_id=tid, workspace_root=str(ws), snapshot=snap)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            # Real ServerKernel exposes all 25+ slash commands on bare '/' without 12-row truncation
            comp = app.query_one("#composer", Input)
            menu = app.query_one("#cmd-completions", OptionList)
            await pilot.press("/")
            await pilot.pause()
            assert menu.option_count > 20
            all_ids = {menu.get_option_at_index(i).id for i in range(menu.option_count)}
            assert {"/help", "/resume", "/model", "/status"} <= all_ids
            await pilot.press("escape")
            await pilot.pause()

            comp.value = "ping"
            await pilot.press("enter")
            for _ in range(25):
                await pilot.pause()
                await asyncio.sleep(0.02)
                if app._active_turn_task is None or app._active_turn_task.done():
                    break
            assert len(app.query("Markdown.assistant-md")) == 1

            # Also verify multi-delta live streaming mounts ONE Markdown widget and updates it
            async def _stream_turn(params):
                kernel._emit(
                    tid,
                    "item.started",
                    {"turn_id": "t2", "item_id": "asst_s", "kind": "assistant_message"},
                )
                kernel._emit(
                    tid,
                    "item.delta",
                    {
                        "turn_id": "t2",
                        "item_id": "asst_s",
                        "kind": "assistant_message",
                        "delta": {"text": "First "},
                    },
                )
                kernel._emit(
                    tid,
                    "item.delta",
                    {
                        "turn_id": "t2",
                        "item_id": "asst_s",
                        "kind": "assistant_message",
                        "delta": {"text": "Second"},
                    },
                )
                kernel._emit(
                    tid,
                    "item.completed",
                    {
                        "turn_id": "t2",
                        "item_id": "asst_s",
                        "kind": "assistant_message",
                        "status": "completed",
                        "text": "First Second",
                    },
                )
                kernel._emit(tid, "turn.completed", {"turn_id": "t2"})
                return {"turn_id": "t2", "thread_id": tid}

            kernel._rpc_turn_start = _stream_turn  # type: ignore[method-assign]
            comp.value = "stream test"
            await pilot.press("enter")
            for _ in range(25):
                await pilot.pause()
                await asyncio.sleep(0.02)
                if app._active_turn_task is None or app._active_turn_task.done():
                    break
            mds = list(app.query("Markdown.assistant-md"))
            assert len(mds) == 2
            assert "First Second" in str(mds[-1].source)
    finally:
        await client.close()
    assert kernel._require_thread(tid).subscribers == []


async def test_tui_scrollbar_flush_right_and_collapsible_focus_css(fake_kernel) -> None:
    import tobi_cli.tui_app as app_mod

    # Ensure CollapsibleTitle hover/focus override avoids $primary text on $primary background
    assert "Collapsible.cmd-group > CollapsibleTitle:focus" in app_mod._TCSS
    assert "color: $text;" in app_mod._TCSS

    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)
        app = TobiTuiApp(client, thread_id=tid, workspace_root=".", snapshot=snap)
        async with app.run_test(size=(100, 24)) as pilot:
            transcript = app.query_one("#transcript")
            for i in range(40):
                await transcript.mount(Static(f"line {i}", classes="user-msg"))
            await pilot.pause()
            assert transcript.region.width == 100
            assert transcript.vertical_scrollbar.region.x == 99
    finally:
        await client.close()


async def test_tui_back_to_bottom_button_visibility_and_click(fake_kernel) -> None:
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)
        app = TobiTuiApp(client, thread_id=tid, workspace_root=".", snapshot=snap)
        async with app.run_test(size=(100, 24)) as pilot:
            await pilot.pause()
            tr = app.query_one("#transcript", VerticalScroll)
            strip = app.query_one("#bottom-strip", Horizontal)
            btn = app.query_one("#back-to-bottom", Button)
            assert str(btn.styles.display) == "none"

            for i in range(40):
                await tr.mount(Static(f"line {i}", classes="user-msg"))
            tr.scroll_end(animate=False)
            await pilot.pause()
            assert str(btn.styles.display) == "none"

            # Scroll up -> strip and centered 1-line button appear
            tr.scroll_to(y=0, animate=False)
            await pilot.pause()
            for _ in range(5):
                if btn.region.height == 1:
                    break
                await pilot.pause(0.05)
            assert tr.max_scroll_y > 0
            assert str(strip.styles.display) == "block"
            assert str(btn.styles.display) == "block"
            assert btn.region.height == 1
            # Centered horizontally within the 100-col screen
            center_x = btn.region.x + btn.region.width / 2
            assert 40 <= center_x <= 60

            # Click button -> jumps to bottom, hides button, refocuses composer
            await pilot.click("#back-to-bottom")
            await pilot.pause()
            assert tr.scroll_y >= max(0.0, tr.max_scroll_y - 1.5)
            assert str(btn.styles.display) == "none"
            assert app.query_one("#composer", Input).has_focus
    finally:
        await client.close()


async def test_tui_selectable_rich_tables_ctrl_c_and_resume_picker(fake_kernel) -> None:
    from rich.table import Table
    from textual.geometry import Offset
    from textual.selection import Selection
    from tobi_cli.tui_app import _to_selectable_renderable
    from tobi_cli.tui_pickers import ResumePickerPanel

    tbl = Table()
    tbl.add_column("Thread ID")
    tbl.add_row("thr_db13d4017e8749e29ca83035")
    sel_txt = _to_selectable_renderable(tbl, width=60)

    from rich.panel import Panel as RichPanel

    unwrapped = _to_selectable_renderable(
        RichPanel(tbl, title="Inner Box"), width=60, unwrap_panel=True
    )
    assert "╭" not in unwrapped.plain and "╰" not in unwrapped.plain and "╯" not in unwrapped.plain
    assert "thr_db13d4017e8749e29ca83035" in unwrapped.plain

    # /resume opens ResumePickerPanel & Ctrl+C copies selection without exiting
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        c1 = await client.call("thread.create", {"workspace_root": ".", "title": "First chat"})
        c2 = await client.call("thread.create", {"workspace_root": ".", "title": "Second chat"})
        tid1, tid2 = c1["thread_id"], c2["thread_id"]
        snap = await client.attach(tid1)

        app = TobiTuiApp(client, thread_id=tid1, workspace_root=".", snapshot=snap)
        copied: list[str] = []
        app.copy_to_clipboard = lambda text: copied.append(text)  # type: ignore[method-assign]

        async with app.run_test(size=(100, 28)) as pilot:
            await pilot.pause()
            # 1. Complex Rich Table becomes selectable rich.text.Text inside mounted Static
            w = Static(sel_txt, classes="cmd-output")
            await app._append_widget(w)
            await pilot.pause()
            extracted = w.get_selection(Selection(Offset(0, 0), Offset(40, 5)))
            assert extracted is not None
            assert "thr_db13d4017e8749e29ca83035" in extracted[0]

            # 2. Ctrl+C copies active screen selection instead of exiting
            app.screen.get_selected_text = lambda: "thr_db13d4017e87"  # type: ignore[method-assign]
            await app.action_interrupt_or_quit()
            assert copied == ["thr_db13d4017e87"]
            assert app.return_code is None
            app.screen.get_selected_text = lambda: None  # type: ignore[method-assign]

            # Running /resume opens ResumePickerPanel; arrow + Enter resumes tid2
            comp = app.query_one("#composer", Input)
            comp.value = "/resume"
            await pilot.press("enter")
            await pilot.pause()

            slot = app.query_one("#picker-slot", Vertical)
            assert str(slot.styles.display) == "block"
            assert isinstance(slot.children[0], ResumePickerPanel)

            # Filter by "Second" and press Enter -> switches active thread to tid2
            rf = app.query_one("#resume-filter", Input)
            rf.value = "Second"
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert str(slot.styles.display) == "none"
            assert app.thread_id == tid2
    finally:
        await client.close()


async def test_startup_resume_picker_cancel_and_replay(fake_kernel) -> None:
    from tobi_cli.tui_pickers import ResumePickerPanel

    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        c1 = await client.call("thread.create", {"workspace_root": ".", "title": "First chat"})
        tid1 = c1["thread_id"]
        threads = (await client.call("thread.list", {"workspace_root": "."}))["threads"]

        # 1. Startup with open_resume_picker=True and Esc before picking exits with code 0
        app_cancel = TobiTuiApp(
            client,
            thread_id=None,
            workspace_root=".",
            open_resume_picker=True,
            initial_threads=threads,
        )
        async with app_cancel.run_test(size=(100, 24)) as pilot:
            await pilot.pause()
            slot = app_cancel.query_one("#picker-slot", Vertical)
            assert str(slot.styles.display) == "block"
            assert isinstance(slot.children[0], ResumePickerPanel)
            await pilot.press("escape")
            await pilot.pause()
            assert app_cancel.return_code == 0
            assert app_cancel.thread_id is None

        # 2. Startup with open_resume_picker=True -> pressing Enter resumes tid1
        app_pick = TobiTuiApp(
            client,
            thread_id=None,
            workspace_root=".",
            open_resume_picker=True,
            initial_threads=threads,
        )
        async with app_pick.run_test(size=(100, 24)) as pilot:
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert app_pick.thread_id == tid1

        # 3. Direct -r <id> startup snapshot replays persisted history messages
        snap_replay = {
            "thread_id": tid1,
            "model": "claude-sonnet-4-5",
            "replay_events": [
                {"event": "turn.started", "payload": {"prompt": "Remember this prompt"}},
                {
                    "event": "item.completed",
                    "payload": {"kind": "assistant_message", "text": "Here is the previous reply."},
                },
            ],
        }
        app_replay = TobiTuiApp(client, thread_id=tid1, workspace_root=".", snapshot=snap_replay)
        async with app_replay.run_test(size=(100, 24)) as pilot:
            await pilot.pause()
            user_msgs = [str(w.render()) for w in app_replay.query(".user-msg")]
            assert any("Remember this prompt" in m for m in user_msgs)
            mds = list(app_replay.query("Markdown.assistant-md"))
            assert any("Here is the previous reply." in str(md.source) for md in mds)
    finally:
        await client.close()


async def test_status_context_cost_drawer_does_not_clutter_transcript(fake_kernel) -> None:
    from tobi_cli.tui_pickers import SessionStatusPanel

    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call(
            "thread.create", {"workspace_root": ".", "model": "auto/deepseek-v4.1-flash"}
        )
        tid = created["thread_id"]
        snap = await client.attach(tid)
        app = TobiTuiApp(client, thread_id=tid, workspace_root=".", snapshot=snap)
        copied: list[str] = []
        app.copy_to_clipboard = lambda text: copied.append(text)  # type: ignore[method-assign]

        async with app.run_test(size=(110, 30)) as pilot:
            await pilot.pause()
            tr = app.query_one("#transcript", VerticalScroll)
            slot = app.query_one("#picker-slot", Vertical)
            comp = app.query_one("#composer", Input)

            for cmd, expected_tab in (
                ("/status", "overview"),
                ("/context", "context"),
                ("/cost", "cost"),
            ):
                comp.value = cmd
                await pilot.press("enter")
                await pilot.pause()
                assert str(slot.styles.display) == "block"
                panel = slot.children[0]
                assert isinstance(panel, SessionStatusPanel)
                assert panel._tab == expected_tab
                assert len(tr.children) == 0

                if cmd == "/status":
                    await pilot.press("right")
                    await pilot.pause()
                    assert panel._tab == "context"
                    await pilot.press("left")
                    await pilot.pause()
                    assert panel._tab == "overview"
                    await pilot.press("c")
                    await pilot.pause()
                    assert len(copied) == 1
                    assert "thr_" in copied[0]

                await pilot.press("escape")
                await pilot.pause()
                assert str(slot.styles.display) == "none"
                assert comp.has_focus

            # Opening /status drawer then typing '/' in composer auto-closes drawer (never stacks both)
            comp.value = "/status"
            await pilot.press("enter")
            await pilot.pause()
            assert str(slot.styles.display) == "block"
            comp.focus()
            await pilot.press("/")
            await pilot.pause()
            box_row = app.query_one("#completions-box", Horizontal)
            assert str(slot.styles.display) == "none"
            assert str(box_row.styles.display) == "block"
            await pilot.press("escape")
            await pilot.pause()
            assert str(box_row.styles.display) == "none"
    finally:
        await client.close()
