"""Tests for interactive TuiSession streaming, unified /command prefixes, and formatters."""

from __future__ import annotations

import io

from tobi_cli import commands as C
from tobi_cli.client import RpcClient, make_transport
from tobi_cli.tui import TuiSession, _SlashCommandCompleter, render_item
from tobi_cli.tui_format import (
    THEMES,
    format_banner,
    format_command_result,
    format_help,
    format_tool_call,
    strip_ansi,
)
from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def test_format_help_normalizes_all_server_commands_with_slash() -> None:
    help_obj = {
        "client": [
            {"name": "/help", "description": "Show help."},
            {"name": "/exit", "aliases": ["/quit"], "description": "Exit."},
        ],
        "server": [
            {
                "name": "clear",
                "aliases": ["new", "reset"],
                "category": "session",
                "description": "Fresh thread.",
            },
            {
                "name": "cost",
                "aliases": ["usage"],
                "category": "inspection",
                "description": "Show cost.",
            },
            {
                "name": "connect",
                "aliases": ["provider"],
                "category": "settings",
                "description": "Switch provider.",
            },
        ],
    }
    text = format_help(help_obj, use_rich=False)
    assert "/help" in text
    assert "/clear (/new, /reset)" in text
    assert "/cost (/usage)" in text
    assert "/connect (/provider)" in text
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.endswith(":"):
            assert stripped.startswith("/"), f"expected leading slash in row: {line!r}"


def test_format_command_result_clean_views() -> None:
    status_out = format_command_result(
        "/status",
        {
            "kind": "message",
            "output": "thread_id=thr_abc provider=deepseek model=deepseek-chat profile=midtier-fast",
        },
        use_rich=False,
    )
    assert "{'kind'" not in status_out
    assert "thr_abc" in status_out
    assert "deepseek" in status_out

    cost_out = format_command_result(
        "/cost",
        {
            "thread_id": "thr_abc",
            "context_budget": 128000,
            "horizon_step": 2,
            "segments": [],
            "archived_step_ids": [1, 2],
            "pinned_segment_ids": [],
            "telemetry": {
                "model": "deepseek-chat",
                "profile": "midtier-fast",
                "prompt_tokens": 1200,
                "cached_tokens": 900,
                "uncached_tokens": 300,
                "output_tokens": 80,
                "kv_hit_rate": 0.75,
                "est_active_tokens": 1200,
                "cost": {
                    "pricing_source": "bundled",
                    "billing_mode": "pay_as_you_go",
                    "turn_cost_usd": 0.0012,
                    "session_cost_usd": 0.0045,
                    "cache_saved_usd": 0.0021,
                },
                "cache_ttl": {"seconds_remaining": 120.0, "ttl_expired": False},
                "compaction_totals": {
                    "compaction_calls": 1,
                    "prompt_tokens": 400,
                    "completion_tokens": 50,
                },
            },
        },
        use_rich=False,
    )
    assert "{'thread_id'" not in cost_out
    assert "75.0%" in cost_out
    assert "$0.0012" in cost_out
    assert "120s left" in cost_out

    long_goal = "work on " + ", ".join(f"packages/mod/file_{i}.py" for i in range(15))
    ctx_out = format_command_result(
        "/context",
        {
            "thread_id": "thr_abc",
            "context_budget": 1_048_576,
            "horizon_step": 0,
            "segments": [
                {
                    "segment_id": f"seg_{i:02d}",
                    "start_step": i,
                    "end_step": i + 1,
                    "route": "KEEP",
                    "goal": long_goal if i == 8 else f"step {i}",
                }
                for i in range(1, 9)
            ],
            "archived_step_ids": [1, 2],
            "pinned_segment_ids": [],
            "telemetry": {
                "model": "auto/deepseek-v4.1-flash",
                "profile": "frontier-cloud",
                "prompt_tokens": 25_000,
                "cached_tokens": 20_000,
                "kv_hit_rate": 0.80,
                "est_active_tokens": 25_000,
            },
        },
        use_rich=False,
    )
    assert "25,000 / 1,048,576" in ctx_out
    assert "earlier segments" in ctx_out
    assert "file_14.py" not in ctx_out
    assert "…" in ctx_out

    resume_out = format_command_result(
        "/resume",
        {
            "threads": [
                {
                    "thread_id": "thr_001",
                    "title": "Fix bug",
                    "workspace_root": "/repo",
                    "updated_at": 1700000000.0,
                }
            ]
        },
        use_rich=False,
    )
    assert "{'threads'" not in resume_out
    assert "thr_001" in resume_out
    assert "Fix bug" in resume_out
    assert "1700000000.0" not in resume_out

    banner = format_banner(
        {"thread_id": "thr_1", "model": "gpt-5", "profile": "frontier-cloud"},
        provider_configured=False,
        use_rich=False,
    )
    assert "Echo fallback" in banner
    assert "/connect" in banner


async def test_tui_session_streams_turns_and_formats_commands(fake_kernel) -> None:
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)

        stdin = io.StringIO("hello world\n/help\n/cost\n/vim\n/clear\n/exit\n")
        stdout = io.StringIO()
        tui = TuiSession(
            client,
            thread_id=tid,
            workspace_root=".",
            snapshot=snap,
            stdin=stdin,
            stdout=stdout,
        )
        rc = await tui.run()
        assert rc == 0
        assert tui.thread_id == "thr_002"
        assert tui._vi_mode is True

        rendered = stdout.getvalue()
        # Real turn output was drained and rendered once (not duplicated by delta+completed).
        assert rendered.count("echo:hello world") == 1
        assert "[telemetry: claude-sonnet-4-5" in rendered
        assert "Vim keybindings: ON" in rendered
        assert "Started fresh thread thr_002" in rendered
        assert "{'thread_id'" not in rendered
        assert "{'horizon_step'" not in rendered
    finally:
        await client.close()


async def test_build_help_against_real_kernel_all_slash_prefixed(_isolate_cli_tobi_home) -> None:
    base = _isolate_cli_tobi_home / "real_kernel"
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
        tc = await client.call("thread.create", {"workspace_root": str(ws), "bare": True})
        ctx = C.CommandContext(client=client, thread_id=tc["thread_id"], workspace_root=str(ws))
        help_res = await C.dispatch(C.parse_command("/help"), ctx)
        assert help_res.handled
        server_cmds = help_res.output["server"]
        names = {c["name"] for c in server_cmds}
        assert {"/clear", "/cost", "/status", "/connect", "/compact"} <= names
        assert all(c["name"].startswith("/") for c in server_cmds)

        # /help <command> loads standalone man/*.md page
        man_res = await C.dispatch(C.parse_command("/help fold"), ctx)
        assert man_res.handled and man_res.kind == "man"
        assert man_res.output["command"] == "/compact"
        assert "compaction" in man_res.output["markdown"].lower()
        formatted_man = format_command_result("/help", man_res.output, use_rich=False)
        assert "## Synopsis" in formatted_man
    finally:
        await client.close()


def test_format_mcp_plugins_hooks_worktree_config_and_themes() -> None:
    mcp_empty = format_command_result("/mcp", {"servers": []}, use_rich=False)
    assert "No MCP servers" in mcp_empty and "{'servers'" not in mcp_empty

    mcp_row = format_command_result(
        "/mcp",
        {"servers": [{"name": "fs", "status": "connected", "command": "npx fs", "tools": ["a"]}]},
        use_rich=False,
    )
    assert "fs" in mcp_row and "connected" in mcp_row

    plugins_out = format_command_result("/plugins", {"plugins": []}, use_rich=False)
    assert "No native Python plugins" in plugins_out

    hooks_out = format_command_result("/hooks", {"kind": "items", "items": []}, use_rich=False)
    assert "No middleware hooks" in hooks_out

    wt_out = format_command_result("/worktree", {"worktrees": []}, use_rich=False)
    assert "No Git worktrees" in wt_out

    rc_out = format_command_result(
        "/remote-control",
        {
            "url": "http://127.0.0.1:8765",
            "pairing_token_masked": "abcd...1234",
            "attach_command": "tobi attach thr_1",
        },
        use_rich=False,
    )
    assert "tobi attach thr_1" in rc_out and "{'url'" not in rc_out
    assert "Active" in rc_out

    rc_inactive = format_command_result(
        "/remote-control",
        {
            "active": False,
            "url": "",
            "pairing_token_masked": None,
            "attach_command": "tobi attach thr_1",
        },
        use_rich=False,
    )
    assert "Inactive" in rc_inactive
    assert "tobi serve --port 8765" in rc_inactive
    assert "<port>" not in rc_inactive

    cfg_out = format_command_result(
        "/config", {"config": {"default_provider": "magpie"}}, use_rich=False
    )
    assert 'default_provider = "magpie"' in cfg_out


def test_slash_completer_handles_prefix_backspace_and_argument_completions() -> None:
    cmds = [
        {"name": "/help", "description": "Show help"},
        {"name": "/theme", "description": "Switch theme"},
        {"name": "/effort", "description": "Set effort"},
    ]
    comp = _SlashCommandCompleter(lambda: cmds)

    # Deleting "/hel" -> "/he" -> "/h" still returns command completions cleanly
    _, m1 = comp.get_completion_candidates("/hel")
    assert [t for t, _ in m1] == ["/help"]
    _, m2 = comp.get_completion_candidates("/h")
    assert [t for t, _ in m2] == ["/help"]

    # Trailing space after /theme lists all theme choices
    pos, theme_opts = comp.get_completion_candidates("/theme ")
    assert pos == 0
    assert {t for t, _ in theme_opts} == set(THEMES.keys())

    pos2, theme_filtered = comp.get_completion_candidates("/theme oc")
    assert pos2 == -2
    assert [t for t, _ in theme_filtered] == ["ocean"]

    # Trailing space after /help lists command man targets
    _, help_opts = comp.get_completion_candidates("/help th")
    assert [t for t, _ in help_opts] == ["theme"]


async def test_theme_no_arg_lists_without_overwriting_active_theme(fake_kernel) -> None:
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        stdin = io.StringIO("/theme ocean\n/theme\n/exit\n")
        stdout = io.StringIO()
        tui = TuiSession(client, thread_id=created["thread_id"], stdin=stdin, stdout=stdout)
        await tui.run()
        assert tui._theme == "ocean"
        out = stdout.getvalue()
        assert "Theme set to: ocean" in out
        assert "* ocean" in out
    finally:
        await client.close()


def test_format_tool_call_strips_ansi_truncates_and_renders_started_status() -> None:
    assert strip_ansi("\x1b[32mapps\\desktop\x1b[0m") == "apps\\desktop"

    # item.started must render [running] with arg summary, never [completed]
    started_buf = io.StringIO()
    render_item(
        {
            "kind": "tool_call",
            "status": "running",
            "tool_name": "shell",
            "args": {"command": "ls -la"},
        },
        started_buf,
    )
    assert "[running]" in started_buf.getvalue()
    assert "[completed]" not in started_buf.getvalue()
    assert "ls -la" in started_buf.getvalue()

    # Completed tool_call with >5 lines & ANSI colors compacts cleanly
    long_out = "\n".join(f"\x1b[32mfile_{i}.py\x1b[0m" for i in range(1, 9))
    rendered = format_tool_call(
        {
            "kind": "tool_call",
            "status": "completed",
            "tool_name": "shell",
            "args": {"command": "Get-ChildItem"},
            "result": {"ok": True, "exit_code": 0, "output": long_out},
        },
        use_rich=False,
    )
    assert "\x1b[" not in rendered
    assert "✓ shell  Get-ChildItem  (8 lines)" in rendered
    assert "… (+3 more lines)" in rendered

    failed = format_tool_call(
        {
            "kind": "tool_call",
            "status": "completed",
            "tool_name": "shell",
            "args": {"command": "pytest"},
            "result": {"ok": False, "exit_code": 1, "error": "1 failed"},
        },
        use_rich=False,
    )
    assert "✗ shell  pytest  (exit=1)" in failed
    assert "1 failed" in failed


async def test_tui_multi_step_tool_turn_no_duplicate_text_or_mid_telemetry(fake_kernel) -> None:
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)
        stdin = io.StringIO("run check\n/exit\n")
        stdout = io.StringIO()
        tui = TuiSession(client, thread_id=tid, snapshot=snap, stdin=stdin, stdout=stdout)

        # Override fake_kernel turn behavior to emit multi-step tool call + empty assistant + final answer
        orig_turn = fake_kernel._rpc_turn_start

        async def _multi_step_turn(params):
            fake_kernel._emit(
                tid, "item.started", {"turn_id": "t1", "item_id": "a1", "kind": "assistant_message"}
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "a1",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": "Checking files.",
                },
            )
            fake_kernel._emit(
                tid,
                "item.started",
                {
                    "turn_id": "t1",
                    "item_id": "tc1",
                    "kind": "tool_call",
                    "status": "running",
                    "tool_name": "shell",
                    "args": {"command": "dir"},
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
                    "args": {"command": "dir"},
                    "result": {"ok": True, "exit_code": 0, "output": "a.py"},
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
                        "model": "m",
                        "kv_hit_rate": 0.5,
                        "cost": {"turn_cost_usd": 0.01},
                    },
                },
            )
            # Empty assistant item (e.g. second tool-call step with text="") must not repeat "Checking files."
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "a2",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": "",
                },
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "a3",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": "All done.",
                },
            )
            fake_kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": "t1",
                    "item_id": "tel2",
                    "kind": "telemetry",
                    "telemetry": {
                        "model": "m",
                        "kv_hit_rate": 0.8,
                        "cost": {"turn_cost_usd": 0.02},
                    },
                },
            )
            fake_kernel._emit(tid, "turn.completed", {"turn_id": "t1"})
            return {"turn_id": "t1", "thread_id": tid}

        fake_kernel._rpc_turn_start = _multi_step_turn
        await tui.run()
        fake_kernel._rpc_turn_start = orig_turn

        rendered = stdout.getvalue()
        assert rendered.count("Checking files.") == 1
        assert "All done." in rendered
        assert ">> tool: shell  dir [running]" in rendered
        assert "✓ shell  dir  (1 lines)" in rendered
        # Telemetry emitted only once at turn.completed (kv_hit=0.800, not intermediate 0.500)
        assert rendered.count("[telemetry:") == 1
        assert "kv_hit=0.800" in rendered
    finally:
        await client.close()


def test_summarize_tool_group() -> None:
    from tobi_cli.tui_format import summarize_tool_group

    assert summarize_tool_group([("shell", {"command": "ls"}), ("shell", {"command": "pwd"})]) == (
        "Ran 2 commands"
    )
    # Deduplicates repeated edits to the same path
    assert (
        summarize_tool_group(
            [
                ("shell", {"command": "pytest"}),
                ("shell", {"command": "ruff check"}),
                ("apply_patch", {"path": "a.py", "patch": "..."}),
                ("edit_file", {"path": "a.py"}),
                ("write_file", {"file_path": "b.py"}),
            ]
        )
        == "Ran 2 commands, edited 2 files"
    )
    assert (
        summarize_tool_group(
            [("shell", {"command": "git status"}), ("read_file", {"path": "README.md"})]
        )
        == "Ran 1 command, read 1 file"
    )
    assert summarize_tool_group([("grep", {"pattern": "foo"})], running=1) == "Searching..."
    assert (
        summarize_tool_group(
            [("shell", {"command": "pytest"}), ("apply_patch", {"path": "a.py"})], running=1
        )
        == "Ran 1 command, edited 1 file (running)..."
    )


async def test_cli_bare_resume_prints_clean_table_and_does_not_create_thread(
    fake_kernel, monkeypatch, capsys
) -> None:
    from tobi_cli import _runtime as rt
    from tobi_cli.cli import build_parser

    created = await fake_kernel.handle_rpc(
        "thread.create", {"workspace_root": ".", "title": "工作区分析"}
    )
    tid = created["thread_id"]
    calls_before = len(fake_kernel.calls)

    async def _fake_open_client(_args):
        client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
        await client.start()
        return client, fake_kernel

    monkeypatch.setattr(rt, "_open_client", _fake_open_client)
    monkeypatch.setattr(rt, "_maybe_first_run_onboarding", lambda _a: None)
    monkeypatch.setattr(rt, "_workspace_root", lambda: ".")

    args = build_parser().parse_args(["-r"])
    rc = await rt.dispatch(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert tid in out
    assert "工作区分析" in out
    assert r"\u" not in out
    assert '"threads"' not in out
    # Must NOT have called thread.create
    new_calls = [m for m, _ in fake_kernel.calls[calls_before:]]
    assert "thread.create" not in new_calls
