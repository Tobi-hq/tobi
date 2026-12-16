"""Tests for Python Textual TUI & Inline REPL parity (Plan Mode, Undo, Effort, Reasoning)."""

from __future__ import annotations

import asyncio
import io

from textual.containers import VerticalScroll
from textual.widgets import Checkbox, Input, Markdown, Static
from tobi_cli import commands as C
from tobi_cli.cli import _thread_create_params, build_parser
from tobi_cli.client import RpcClient, make_transport
from tobi_cli.tui import TuiSession
from tobi_cli.tui_app import TobiTuiApp
from tobi_cli.tui_pickers import PlanApprovalPanel, UndoTurnPanel
from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def test_cli_thread_create_params_forwards_effort_and_plan() -> None:
    parser = build_parser()
    args = parser.parse_args(["--effort", "high", "--plan"])
    params = _thread_create_params(args, ".")
    assert params["reasoning_effort"] == "high"
    assert params["plan_mode"] is True


async def test_commands_dispatch_effort_and_bare_undo(fake_kernel) -> None:
    async def _cfg(params):
        return {
            "thread_id": params["thread_id"],
            "reasoning_effort": params.get("reasoning_effort"),
        }

    fake_kernel._rpc_thread_configure = _cfg
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        ctx = C.CommandContext(client=client, thread_id="thr_001")
        res_eff = await C.dispatch(C.parse_command("/effort max"), ctx)
        assert res_eff.method == "thread.configure"
        assert res_eff.params["reasoning_effort"] == "max"

        res_undo = await C.dispatch(C.parse_command("/undo"), ctx)
        assert res_undo.method == "command.execute"
        assert res_undo.params["command"] == "rewind"
    finally:
        await client.close()


async def test_textual_tui_plan_approval_reasoning_and_undo_flow(fake_kernel) -> None:
    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": "."})
        tid = created["thread_id"]
        snap = await client.attach(tid)

        plan_resolved_calls: list[dict] = []
        rollback_calls: list[dict] = []

        async def _cmd_exec(params):
            if params.get("command") == "plan":
                arg = str(params.get("args") or "").strip()
                if arg:
                    return {
                        "kind": "prompt",
                        "prompt": f"Create a step-by-step plan for: {arg}",
                        "display_prompt": arg,
                        "plan_mode": True,
                        "output": arg,
                    }
            return {"kind": "message", "output": f"executed:{params.get('command')}"}

        async def _plan_resolve(params):
            plan_resolved_calls.append(dict(params))
            fake_kernel._emit(
                tid,
                "plan.approval_resolved",
                {
                    "thread_id": tid,
                    "approval_id": params["approval_id"],
                    "decision": params["decision"],
                },
            )
            fake_kernel._emit(
                tid,
                "thread.configured",
                {"thread_id": tid, "settings": {"plan_mode": False}},
            )
            return {"accepted": True, **params}

        async def _rollback_preview(params):
            return {
                "target_turn_id": params["target_turn_id"],
                "has_checkpoint": True,
                "has_file_changes": True,
                "changed_files": [{"status": "M", "path": "src/app.py"}],
                "prompt": "Fix bug",
            }

        async def _rollback(params):
            rollback_calls.append(dict(params))
            fake_kernel._emit(
                tid,
                "thread.rolled_back",
                {
                    "thread_id": tid,
                    "target_turn_id": params["target_turn_id"],
                    "restore_workspace": bool(params.get("restore_workspace")),
                    "restored_prompt": "Fix bug",
                },
            )
            return {"rolled_back": True, **params}

        turn_counter = {"n": 0}

        async def _turn_start(params):
            turn_counter["n"] += 1
            turn_id = f"turn_{turn_counter['n']}"
            fake_kernel._emit(
                tid,
                "turn.started",
                {
                    "turn_id": turn_id,
                    "prompt": params["prompt"],
                    "display_prompt": params.get("display_prompt") or params["prompt"],
                },
            )
            if turn_counter["n"] == 1:
                fake_kernel._emit(
                    tid,
                    "plan.mode_changed",
                    {"thread_id": tid, "turn_id": turn_id, "plan_mode": True},
                )
                fake_kernel._emit(
                    tid,
                    "plan.updated",
                    {
                        "thread_id": tid,
                        "turn_id": turn_id,
                        "goal": "Fix the bug",
                        "steps": [
                            {"index": 1, "title": "Inspect code", "status": "done"},
                            {"index": 2, "title": "Draft fix", "status": "in_progress"},
                        ],
                    },
                )
                fake_kernel._emit(
                    tid,
                    "item.delta",
                    {
                        "turn_id": turn_id,
                        "item_id": "a1",
                        "kind": "assistant_message",
                        "delta": {"reasoning": "Checking root cause..."},
                    },
                )
                fake_kernel._emit(
                    tid,
                    "item.completed",
                    {
                        "turn_id": turn_id,
                        "item_id": "a1",
                        "kind": "assistant_message",
                        "status": "completed",
                        "reasoning": "Checking root cause in detail.",
                        "text": "Drafted plan for fixing bug.",
                    },
                )
                fake_kernel._emit(
                    tid,
                    "plan.approval_requested",
                    {
                        "thread_id": tid,
                        "plan_approval": {
                            "approval_id": "plan_001",
                            "thread_id": tid,
                            "turn_id": turn_id,
                            "title": "Fix Bug Plan",
                            "summary": "Safe targeted patch",
                            "plan": "## Steps\n1. Patch `app.py`",
                        },
                    },
                )
            else:
                fake_kernel._emit(
                    tid,
                    "item.completed",
                    {
                        "turn_id": turn_id,
                        "item_id": "a2",
                        "kind": "assistant_message",
                        "status": "completed",
                        "text": "Second turn answer.",
                    },
                )
            fake_kernel._emit(tid, "turn.completed", {"turn_id": turn_id})
            return {"turn_id": turn_id, "thread_id": tid}

        fake_kernel._rpc_command_execute = _cmd_exec
        fake_kernel._rpc_plan_resolve = _plan_resolve
        fake_kernel._rpc_turn_rollback_preview = _rollback_preview
        fake_kernel._rpc_turn_rollback = _rollback
        fake_kernel._rpc_turn_start = _turn_start

        app = TobiTuiApp(client, thread_id=tid, workspace_root=".", snapshot=snap)
        async with app.run_test(size=(110, 36)) as pilot:
            await pilot.pause()
            comp = app.query_one("#composer", Input)
            comp.value = "/plan Fix bug"
            await pilot.press("enter")
            await pilot.pause(0.1)

            # User bubble should show clean display_prompt ("Fix bug"), NOT raw LLM template
            tr = app.query_one("#transcript", VerticalScroll)
            user_msgs = [str(w.render()) for w in tr.query(".user-msg")]
            assert any("Fix bug" in u for u in user_msgs)
            assert not any("Create a step-by-step plan" in u for u in user_msgs)

            # Reasoning chip & plan progress bar rendered
            chips = list(tr.query("Collapsible.reasoning-chip"))
            assert len(chips) == 1
            assert "Thought" in chips[0].title
            plan_bar = app.query_one("#plan-bar", Static)
            assert str(plan_bar.styles.display) == "block"

            # PlanApprovalPanel should be open; approve via button / 'y'
            assert len(app.query(PlanApprovalPanel)) == 1
            await pilot.press("y")
            await pilot.pause(0.1)
            assert len(plan_resolved_calls) == 1
            assert plan_resolved_calls[0]["decision"] == "approve"
            assert app._snapshot.get("plan_mode") is False

            # Submit second turn, then run bare /undo
            comp.value = "Follow up question"
            await pilot.press("enter")
            await pilot.pause(0.1)
            assert len(list(tr.query(Markdown))) == 2

            comp.value = "/undo"
            await pilot.press("enter")
            await pilot.pause(0.1)
            undo_panels = list(app.query(UndoTurnPanel))
            assert len(undo_panels) == 1
            cb = undo_panels[0].query_one("#undo-restore-cb", Checkbox)
            assert cb.value is True

            await pilot.click("#undo-confirm")
            await pilot.pause(0.1)
            assert len(rollback_calls) == 1
            assert rollback_calls[0]["target_turn_id"] == "turn_2"
            assert rollback_calls[0]["restore_workspace"] is True
            # Second turn truncated, restored prompt filled into composer
            assert len(list(tr.query(Markdown))) == 1
            assert comp.value == "Fix bug"
    finally:
        await client.close()


async def test_inline_repl_handles_plan_prompt_and_approval(tmp_path) -> None:
    store = SessionStore(tmp_path / "sessions.db")
    archive = ArchiveStore(tmp_path / "sessions")
    kernel = ServerKernel(store=store, archive=archive, workspace_root=str(tmp_path))
    client = RpcClient(make_transport("inprocess", kernel=kernel))
    await client.start()
    try:
        created = await client.call("thread.create", {"workspace_root": str(tmp_path)})
        tid = created["thread_id"]
        snap = await client.attach(tid)

        resolved: list[dict] = []

        async def _plan_resolve(params):
            resolved.append(dict(params))
            kernel._emit(
                tid,
                "plan.approval_resolved",
                {
                    "thread_id": tid,
                    "approval_id": params["approval_id"],
                    "decision": params["decision"],
                },
            )
            return {"accepted": True}

        async def _turn_start(params):
            kernel._emit(
                tid,
                "plan.approval_requested",
                {
                    "thread_id": tid,
                    "plan_approval": {
                        "approval_id": "pa_inline_1",
                        "thread_id": tid,
                        "turn_id": "t1",
                        "title": "Inline Plan",
                        "plan": "1. Do step one",
                    },
                },
            )
            kernel._emit(
                tid,
                "item.completed",
                {"turn_id": "t1", "item_id": "m1", "kind": "assistant_message", "text": "Done."},
            )
            kernel._emit(tid, "turn.completed", {"turn_id": "t1"})
            return {"turn_id": "t1", "thread_id": tid}

        kernel._rpc_plan_resolve = _plan_resolve  # type: ignore[method-assign]
        kernel._rpc_turn_start = _turn_start  # type: ignore[method-assign]

        stdin = io.StringIO("/plan Build feature\n/exit\n")
        stdout = io.StringIO()
        session = TuiSession(
            client,
            thread_id=tid,
            workspace_root=str(tmp_path),
            snapshot=snap,
            stdin=stdin,
            stdout=stdout,
        )
        rc = await session.run()
        assert rc == 0
        assert len(resolved) == 1
        assert resolved[0]["approval_id"] == "pa_inline_1"
        assert "Plan Ready for Review" in stdout.getvalue() or "[plan ready]" in stdout.getvalue()
        assert "Done." in stdout.getvalue()
    finally:
        await asyncio.sleep(0)
        await client.close()
        store.close()
