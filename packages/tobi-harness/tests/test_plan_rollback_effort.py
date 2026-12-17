"""Tests for Plan Mode, Turn Rollback & Preview, Reasoning Effort + live streaming, and P0 fixes."""

from __future__ import annotations

import asyncio
import json
import subprocess

from tobi_harness.kernel import ServerKernel
from tobi_harness.providers import ProviderRequest, ProviderResponse
from tobi_harness.providers.anthropic import build_anthropic_payload, consume_anthropic_sse
from tobi_harness.providers.gemini import build_gemini_payload, consume_gemini_sse
from tobi_harness.providers.openai_chat import build_openai_chat_payload, consume_openai_chat_sse
from tobi_harness.providers.openai_responses import (
    build_openai_responses_payload,
    consume_openai_responses_sse,
)
from tobi_harness.runtime.agent_loop import AgentLoop
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class _EffortReasoningTransport:
    def __init__(self) -> None:
        self.seen_efforts: list[str | None] = []

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        raise NotImplementedError

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        raise NotImplementedError

    async def complete_stream(
        self, req: ProviderRequest, on_delta=None, on_reasoning_delta=None
    ) -> ProviderResponse:
        self.seen_efforts.append(req.effort)
        if on_reasoning_delta is not None:
            on_reasoning_delta("thinking part 1; ")
            on_reasoning_delta("thinking part 2")
        if on_delta is not None:
            on_delta("final answer")
        return ProviderResponse(
            text="final answer",
            reasoning_content="thinking part 1; thinking part 2",
            prompt_tokens=20,
            completion_tokens=10,
        )


def test_all_four_transports_serialize_effort_and_stream_reasoning() -> None:
    req = ProviderRequest(
        model="test-model",
        messages=[{"role": "user", "content": "hi"}],
        effort="high",
    )
    assert build_openai_responses_payload(req)["reasoning"] == {"effort": "high"}
    assert build_openai_chat_payload(req)["reasoning_effort"] == "high"
    ant = build_anthropic_payload(req)
    assert ant["thinking"]["type"] == "enabled"
    assert ant["thinking"]["budget_tokens"] == 16384
    assert "temperature" not in ant
    gem = build_gemini_payload(req)
    assert gem["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 16384
    assert gem["generationConfig"]["thinkingConfig"]["includeThoughts"] is True

    # SSE on_reasoning_delta callbacks across all 4 protocols
    r_chunks: list[str] = []
    consume_openai_chat_sse(
        [(None, json.dumps({"choices": [{"delta": {"reasoning_content": "chat-think"}}]}))],
        on_reasoning_delta=r_chunks.append,
    )
    consume_openai_responses_sse(
        [("response.reasoning_summary_text.delta", json.dumps({"delta": "resp-think"}))],
        on_reasoning_delta=r_chunks.append,
    )
    consume_anthropic_sse(
        [
            (
                "content_block_start",
                json.dumps({"index": 0, "content_block": {"type": "thinking"}}),
            ),
            (
                "content_block_delta",
                json.dumps(
                    {"index": 0, "delta": {"type": "thinking_delta", "thinking": "ant-think"}}
                ),
            ),
        ],
        on_reasoning_delta=r_chunks.append,
    )
    consume_gemini_sse(
        [
            (
                None,
                json.dumps(
                    {
                        "candidates": [
                            {"content": {"parts": [{"text": "gem-think", "thought": True}]}}
                        ]
                    }
                ),
            )
        ],
        on_reasoning_delta=r_chunks.append,
    )
    assert r_chunks == ["chat-think", "resp-think", "ant-think", "gem-think"]


async def test_effort_persistence_and_live_reasoning_deltas(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    db = tmp_path / "state.sqlite"
    ws = tmp_path / "ws"
    ws.mkdir()

    k1 = ServerKernel(
        store=SessionStore(db), archive=ArchiveStore(tmp_path / "home"), workspace_root=str(ws)
    )
    created = await k1.handle_rpc("thread.create", {"workspace_root": str(ws)})
    tid = created["thread_id"]

    cfg = await k1.handle_rpc(
        "thread.configure",
        {"thread_id": tid, "reasoning_effort": "high", "plan_mode": True},
    )
    assert cfg["reasoning_effort"] == "high"
    assert cfg["plan_mode"] is True

    st = k1._require_thread(tid)
    transport = _EffortReasoningTransport()
    seen_events: list[dict] = []
    unsub = k1.subscribe(tid, seen_events.append)
    await AgentLoop(kernel=k1, transport=transport, model="test-model").run_turn(
        st, "turn_eff_1", "reason carefully", 1
    )
    unsub()

    assert transport.seen_efforts == ["high"]
    r_deltas = [
        e["payload"]["delta"]["reasoning"]
        for e in seen_events
        if e["event"] == "item.delta" and "reasoning" in (e["payload"].get("delta") or {})
    ]
    assert "".join(r_deltas) == "thinking part 1; thinking part 2"
    completed = [
        e["payload"]
        for e in seen_events
        if e["event"] == "item.completed" and e["payload"].get("kind") == "assistant_message"
    ]
    assert completed[-1]["reasoning"] == "thinking part 1; thinking part 2"
    k1.store.close()

    # Rehydrate on fresh kernel -> reasoning_effort & plan_mode survive restart
    k2 = ServerKernel(
        store=SessionStore(db), archive=ArchiveStore(tmp_path / "home"), workspace_root=str(ws)
    )
    snap = await k2.handle_rpc("thread.attach", {"thread_id": tid})
    assert snap["reasoning_effort"] == "high"
    assert snap["plan_mode"] is True
    k2.store.close()


async def test_plan_mode_tools_guard_and_approval_lifecycle(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "home"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\n", encoding="utf-8")

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "home"),
        workspace_root=str(ws),
    )
    created = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    tid = created["thread_id"]
    st = k._require_thread(tid)

    # 1. Model can proactively enter plan mode without user enabling it
    enter_res = await k._execute_tool(
        st, "turn_p1", "enter_plan_mode", {"reason": "complex refactor"}
    )
    assert enter_res.ok is True
    assert st.plan_mode is True

    # 2. Read-only guard blocks apply_patch & mutating shell, allows read-only git/inspection
    blocked_patch = await k._execute_tool(
        st, "turn_p1", "apply_patch", {"path": "a.txt", "patch": "world\n"}
    )
    assert blocked_patch.ok is False
    assert "Plan Mode is active" in (blocked_patch.error or "")

    blocked_rm = await k._execute_tool(st, "turn_p1", "shell", {"command": "rm a.txt"})
    assert blocked_rm.ok is False
    assert "Plan Mode is active" in (blocked_rm.error or "")

    allowed_read = await k._execute_tool(st, "turn_p1", "read_file", {"path": "a.txt"})
    assert allowed_read.ok is True

    # 3. update_plan tracks structured checklist
    upd_res = await k._execute_tool(
        st,
        "turn_p1",
        "update_plan",
        {
            "goal": "Update a.txt",
            "steps": [
                {"title": "Inspect", "status": "done"},
                {"title": "Edit", "status": "in_progress"},
            ],
        },
    )
    assert upd_res.ok is True
    assert len(st.plan_steps) == 2

    # 4. exit_plan_mode writes plan.md and suspends waiting for plan.resolve
    events: list[dict] = []
    unsub = k.subscribe(tid, events.append)
    exit_task = asyncio.create_task(
        k._execute_tool(
            st,
            "turn_p1",
            "exit_plan_mode",
            {"title": "My Plan", "plan": "- Step 1\n- Step 2", "summary": "Two steps"},
        )
    )
    # Wait for plan.approval_requested event
    for _ in range(50):
        await asyncio.sleep(0.01)
        if st.pending_plan_approval is not None:
            break
    assert st.pending_plan_approval is not None
    aid = st.pending_plan_approval["approval_id"]

    # Revise keeps plan_mode=True and feeds back comment
    rev = await k.handle_rpc(
        "plan.resolve",
        {"thread_id": tid, "approval_id": aid, "decision": "revise", "feedback": "Add tests"},
    )
    assert rev["accepted"] is True
    first_exit_out = await exit_task
    assert first_exit_out.ok is False
    assert "Add tests" in (first_exit_out.output or "")
    assert st.plan_mode is True

    # Approve turns off plan_mode and unlocks apply_patch
    exit_task2 = asyncio.create_task(
        k._execute_tool(
            st,
            "turn_p1",
            "exit_plan_mode",
            {"title": "My Plan v2", "plan": "- Step 1\n- Add tests"},
        )
    )
    for _ in range(50):
        await asyncio.sleep(0.01)
        if st.pending_plan_approval is not None:
            break
    aid2 = st.pending_plan_approval["approval_id"]
    await k.handle_rpc(
        "plan.resolve", {"thread_id": tid, "approval_id": aid2, "decision": "approve"}
    )
    second_exit_out = await exit_task2
    unsub()

    assert second_exit_out.ok is True
    assert st.plan_mode is False
    assert (tmp_path / "home" / "sessions" / tid / "plan.md").is_file()

    # /plan <task> command sets plan_mode=True and preserves clean user prompt
    cmd_res = await k.handle_rpc(
        "command.execute", {"thread_id": tid, "command": "plan", "args": "设计新功能"}
    )
    assert cmd_res["prompt"] == "设计新功能"
    assert cmd_res["display_prompt"] == "设计新功能"
    assert cmd_res["plan_mode"] is True
    assert k._require_thread(tid).plan_mode is True
    k.store.close()


async def test_turn_rollback_preview_and_real_rewind(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "home"))
    ws = tmp_path / "repo"
    ws.mkdir()
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=ws, check=True)
    (ws / "main.py").write_text("v = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=ws, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, capture_output=True)

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "home"),
        workspace_root=str(ws),
    )
    tid = (await k.handle_rpc("thread.create", {"workspace_root": str(ws)}))["thread_id"]
    st = k._require_thread(tid)

    # Simulate turn 1 (clean file v=1) and turn 2 (edits main.py + adds new_file.py)
    await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn one"})
    await asyncio.sleep(0.05)
    t2 = await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "turn two edit"})
    await asyncio.sleep(0.05)

    (ws / "main.py").write_text("v = 2\n", encoding="utf-8")
    (ws / "new_file.py").write_text("extra = True\n", encoding="utf-8")

    prev = await k.handle_rpc(
        "turn.rollback_preview", {"thread_id": tid, "target_turn_id": t2["turn_id"]}
    )
    assert prev["has_checkpoint"] is True
    assert prev["has_file_changes"] is True
    changed_paths = {c["path"] for c in prev["changed_files"]}
    assert {"main.py", "new_file.py"} <= changed_paths

    rb = await k.handle_rpc(
        "turn.rollback",
        {"thread_id": tid, "target_turn_id": t2["turn_id"], "restore_workspace": True},
    )
    assert rb["rolled_back"] is True
    assert rb["restored_prompt"] == "turn two edit"
    assert (ws / "main.py").read_text(encoding="utf-8") == "v = 1\n"
    assert not (ws / "new_file.py").exists()

    # Engine context only contains turn 1 prompt, not turn 2
    rendered = st.engine.render()
    joined = json.dumps(rendered, ensure_ascii=False)
    assert "turn one" in joined
    assert "turn two edit" not in joined
    k.store.close()


async def test_memory_add_worktree_apply_and_plugin_schema_compat(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "home"))
    ws = tmp_path / "repo"
    ws.mkdir()
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=ws, check=True)
    (ws / "f.txt").write_text("line1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=ws, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=ws, check=True, capture_output=True)

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "home"),
        workspace_root=str(ws),
    )
    # 1. /memory add note is injected into new thread's static_prefix
    await k.handle_rpc("command.execute", {"command": "memory", "args": "add Always run pytest"})
    tid = (await k.handle_rpc("thread.create", {"workspace_root": str(ws)}))["thread_id"]
    assert "Always run pytest" in k._require_thread(tid).static_prefix

    # 2. worktree.apply actually applies changes to root repo
    wt = await k.handle_rpc("worktree.create", {"workspace_root": str(ws), "name": "wt1"})
    wt_path = ws / ".tobi" / "worktrees" / "wt1"
    (wt_path / "f.txt").write_text("line1\nline2\n", encoding="utf-8")
    app_res = await k.handle_rpc(
        "worktree.apply", {"workspace_root": str(ws), "worktree_id": wt["worktree_id"]}
    )
    assert app_res["applied"] is True
    assert (ws / "f.txt").read_text(encoding="utf-8") == "line1\nline2\n"

    # 3. Plugin ToolProvider exposing .schema()/.dispatch() is collected
    class _SchemaToolProv:
        def schema(self):
            return [
                {
                    "name": "demo.echo",
                    "description": "echo",
                    "input_schema": {"type": "object", "properties": {"msg": {"type": "string"}}},
                }
            ]

        def dispatch(self, name, args):
            return {"ok": True, "echo": args.get("msg")}

    class _FakeScope:
        tool_providers = [_SchemaToolProv()]

    k.plugin_scopes.append(_FakeScope())
    collected = k._collect_plugin_tool_specs()
    assert [s.name for s in collected] == ["demo.echo"]
    out = await collected[0].handler(msg="hi")
    assert out.ok is True and '"echo": "hi"' in out.output
    k.store.close()


async def test_update_plan_normalizes_synonyms_and_warns_unknown(tmp_path) -> None:
    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "home"),
        workspace_root=str(tmp_path),
    )
    tid = (await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path)}))["thread_id"]
    st = k._require_thread(tid)

    # 1. Synonyms normalize cleanly without warnings
    syn_res = await k._execute_tool(
        st,
        "turn_syn",
        "update_plan",
        {
            "goal": "Synonym check",
            "steps": [
                {"title": "A", "status": "completed"},
                {"title": "B", "status": "finished"},
                {"title": "C", "status": "running"},
                {"title": "D", "status": "in-progress"},
                {"title": "E", "status": "skipped"},
                {"title": "F", "status": "cancelled"},
            ],
        },
    )
    assert syn_res.ok is True
    syn_payload = json.loads(syn_res.output)
    assert "warnings" not in syn_payload
    assert [s["status"] for s in st.plan_steps] == [
        "done",
        "done",
        "in_progress",
        "in_progress",
        "abandoned",
        "abandoned",
    ]

    # 2. Unrecognized status defaults to 'pending' and emits a clear warning
    unk_res = await k._execute_tool(
        st,
        "turn_unk",
        "update_plan",
        {
            "steps": [
                {"title": "Done step", "status": "done"},
                {"title": "Unknown step", "status": "blocked"},
            ],
        },
    )
    assert unk_res.ok is True
    unk_payload = json.loads(unk_res.output)
    assert [s["status"] for s in st.plan_steps] == ["done", "pending"]
    assert unk_payload["warnings"]
    assert "'blocked'" in unk_payload["warnings"][0]
    k.store.close()


async def test_resolve_turn_uploaded_file_attachments(tmp_path) -> None:
    import base64
    from pathlib import Path

    import pytest

    from tobi_harness.errors import RpcError

    k = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "home"),
        workspace_root=str(tmp_path),
    )
    tid = (await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path)}))["thread_id"]
    st = k._require_thread(tid)

    # 1. Small UTF-8 text file is staged to attachments/ and inlined cleanly
    txt_bytes = b"print('hello uploaded')\n"
    txt_b64 = base64.b64encode(txt_bytes).decode("ascii")
    # 2. Binary .zip file is staged to attachments/ with pointer card and zero base64 in summary
    zip_bytes = b"PK\x03\x04\x14\x00\x00\x00\x08\x00\x00\x00dummy-zip-payload"
    zip_b64 = base64.b64encode(zip_bytes).decode("ascii")

    summaries, att_block, image_blocks = await k._resolve_turn_attachments(
        st,
        [
            {
                "kind": "file",
                "ref": "snippet.py",
                "label": "snippet.py",
                "content": f"data:text/x-python;base64,{txt_b64}",
                "metadata": {"upload_b64": True, "size_bytes": len(txt_bytes)},
            },
            {
                "kind": "file",
                "ref": "bundle.zip",
                "label": "bundle.zip",
                "content": f"data:application/zip;base64,{zip_b64}",
                "metadata": {"upload_b64": True, "size_bytes": len(zip_bytes)},
            },
        ],
    )

    assert image_blocks == []
    assert len(summaries) == 2

    txt_sum, zip_sum = summaries
    assert txt_sum["metadata"]["uploaded"] is True
    assert txt_sum["metadata"]["resolution_mode"] == "inline"
    assert Path(txt_sum["metadata"]["path"]).read_bytes() == txt_bytes
    assert "print('hello uploaded')" in att_block
    assert "Staged path:" in att_block

    assert zip_sum["metadata"]["uploaded"] is True
    assert zip_sum["metadata"]["resolution_mode"] == "pointer"
    staged_zip = Path(zip_sum["metadata"]["path"])
    assert staged_zip.read_bytes() == zip_bytes
    assert zip_b64 not in json.dumps(summaries)
    assert "Inspect this staged file on demand" in att_block

    # 3. Oversized payload (>20 MiB) raises invalid_params RpcError
    oversized_b64 = "A" * ((20 * 1024 * 1024 * 4 // 3) + 128)
    with pytest.raises(RpcError):
        await k._resolve_turn_attachments(
            st,
            [
                {
                    "kind": "file",
                    "ref": "huge.bin",
                    "content": f"data:application/octet-stream;base64,{oversized_b64}",
                    "metadata": {"upload_b64": True},
                }
            ],
        )
    k.store.close()
