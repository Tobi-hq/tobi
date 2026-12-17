"""Tests for the Tobi Lazy Context Suite (Antigravity Parity):

1. Tool output spill-to-ArchiveStore + paginated archive restore.
2. Rules engine (frontmatter triggers, line truncation, over-budget pointer demotion,
   and read-only security boundary preventing access to credentials/DB).
3. Skills L1 Index auto-exposure + on-demand read_file loading.
4. Eager / Lazy external tool routing + disk schema JSON + call_deferred_tool + hooks.
5. Subagent transcript persistence + read_conversation pull + hidden from thread.list.
6. On-demand search_marketplace tool.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.hooks import HookBlock
from tobi_harness.kernel import ServerKernel
from tobi_harness.providers import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.runtime.agent_loop import AgentLoop
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore
from tobi_harness.tools.core import ToolResult
from tobi_harness.tools.registry import ToolSpec


def _make_kernel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    extra_tools: list[ToolSpec] | None = None,
) -> tuple[ServerKernel, Path, Path]:
    home = tmp_path / "tobi_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(home))
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(home / "sessions"),
        workspace_root=str(ws),
        extra_tools=extra_tools,
    )
    return kernel, ws, home


# ---------------------------------------------------------------------------
# 1. Tool Output Spill-to-ArchiveStore
# ---------------------------------------------------------------------------


async def test_agent_loop_spills_oversized_tool_output_and_archive_recovers_full_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _big_tool(mode: str = "normal") -> ToolResult:
        if mode == "normal":
            lines = [f"line_{i:04d}: " + ("x" * 70) for i in range(300)]
            lines[150] = "MIDDLE_NEEDLE_MARKER line 150 secret diagnostic"
            return ToolResult(ok=True, output="\n".join(lines), tool_name="big_tool")
        return ToolResult(ok=True, output="ok", tool_name="big_tool")

    big_spec = ToolSpec(
        name="big_tool",
        description="Returns large output",
        input_schema={
            "type": "object",
            "properties": {"mode": {"type": "string"}},
            "required": [],
            "additionalProperties": False,
        },
        handler=_big_tool,
        source="core",
    )
    kernel, ws, _ = _make_kernel(tmp_path, monkeypatch, extra_tools=[big_spec])
    try:
        thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
        tid = thr["thread_id"]
        st = kernel._require_thread(tid)

        captured_reqs: list[ProviderRequest] = []

        class _FakeTransport:
            def __init__(self) -> None:
                self.calls = 0

            async def complete(self, req: ProviderRequest) -> ProviderResponse:
                self.calls += 1
                captured_reqs.append(req)
                if self.calls == 1:
                    return ProviderResponse(
                        text="Calling big_tool",
                        tool_calls=[
                            ToolCallRequest(id="c1", name="big_tool", arguments={"mode": "normal"})
                        ],
                    )
                if self.calls == 2:
                    # Assert the LLM saw compact head+tail spill pointer, NOT the middle marker.
                    tool_msgs = [m for m in req.messages if m.get("role") == "tool"]
                    assert len(tool_msgs) == 1
                    body = tool_msgs[0]["content"]
                    assert len(body) < 12_000
                    assert "output spilled to ArchiveStore" in body
                    assert "MIDDLE_NEEDLE_MARKER" not in body
                    # Extract archive offset from prompt guidance and verify archive recovers it
                    import re

                    m = re.search(r"step_ids=\[(\d+)\],\s*offset=(\d+)", body)
                    assert m is not None
                    step_id, off = int(m.group(1)), int(m.group(2))
                    return ProviderResponse(
                        text="Reading archive",
                        tool_calls=[
                            ToolCallRequest(
                                id="c2",
                                name="archive",
                                arguments={
                                    "step_ids": [step_id],
                                    "offset": off,
                                    "limit_bytes": 24_000,
                                },
                            )
                        ],
                    )
                # Third call verifies archive returned full middle content and wasn't re-spilled!
                tool_msgs = [m for m in req.messages if m.get("role") == "tool"]
                assert any("MIDDLE_NEEDLE_MARKER" in m["content"] for m in tool_msgs)
                assert "output spilled to ArchiveStore" not in tool_msgs[-1]["content"]
                return ProviderResponse(text="Recovered MIDDLE_NEEDLE_MARKER cleanly.")

        loop = AgentLoop(kernel=kernel, transport=_FakeTransport(), model="fake", max_steps=6)
        await loop.run_turn(st, "turn_spill", "Inspect big output", base_step=1)

        # Full output was archived cleanly on disk too
        steps = kernel.archive.get_steps(tid, [1])
        assert len(steps) == 1
        assert "MIDDLE_NEEDLE_MARKER" in steps[0]["content"]
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# 2. Rules Engine (frontmatter triggers, line truncation, pointer demotion, ACL)
# ---------------------------------------------------------------------------


async def test_rules_engine_triggers_demotion_and_read_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, ws, home = _make_kernel(tmp_path, monkeypatch)
    try:
        rules_dir = ws / ".tobi" / "rules"
        rules_dir.mkdir(parents=True, exist_ok=True)
        # Global secret & global rule to test curated read-only boundary
        (home / "credentials.json").write_text('{"api_key": "SUPER_SECRET_KEY"}', encoding="utf-8")
        global_rules = home / "rules"
        global_rules.mkdir(parents=True, exist_ok=True)
        (global_rules / "90_global.md").write_text("ALWAYS_GLOBAL_RULE_BODY\n", encoding="utf-8")

        (rules_dir / "01_core.md").write_text(
            "---\ntrigger: always_on\ndescription: Core coding rules\n---\nCORE_RULE_BODY\n",
            encoding="utf-8",
        )
        (rules_dir / "02_model.md").write_text(
            "---\ntrigger: model_decision\ndescription: Use for database migrations only\n---\nSECRET_DB_MIGRATION_BODY\n",
            encoding="utf-8",
        )
        (rules_dir / "03_glob.md").write_text(
            '---\ntrigger: glob\nglobs: ["**/*.sql", "migrations/**"]\ndescription: SQL formatting rules\n---\nSECRET_SQL_BODY\n',
            encoding="utf-8",
        )
        # Oversized always_on rules (>32 KB total) so later always_on rule gets budget-demoted!
        big_lines = [f"Rule line {i:04d}: keep things tidy." for i in range(1200)]
        (rules_dir / "04_huge.md").write_text("\n".join(big_lines) + "\n", encoding="utf-8")
        med_lines = [f"Second rule line {i:04d}: preserve KV prefix." for i in range(400)]
        (rules_dir / "05_medium.md").write_text("\n".join(med_lines) + "\n", encoding="utf-8")
        (rules_dir / "99_overflow.md").write_text(
            "---\ntrigger: always_on\ndescription: Overflow demoted summary\n---\n"
            "OVERFLOW_RULE_SECRET_BODY\nline 2\n",
            encoding="utf-8",
        )

        thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st = kernel._require_thread(thr["thread_id"])
        prefix = st.static_prefix

        assert "CORE_RULE_BODY" in prefix
        assert "SECRET_DB_MIGRATION_BODY" not in prefix
        assert "SECRET_SQL_BODY" not in prefix
        assert "Use for database migrations only" in prefix
        assert "Overflow demoted summary" in prefix
        assert "03_glob.md [trigger=glob (**/*.sql, migrations/**)]" in prefix
        assert "[truncated at line" in prefix
        assert "OVERFLOW_RULE_SECRET_BODY" not in prefix
        assert "budget_demoted" in prefix

        # Security: read_file CAN page-in on-demand global rules under TOBI_HOME/rules
        ok_res = await st.registry.dispatch(
            "read_file", {"path": str(global_rules / "90_global.md")}, thread=st
        )
        assert ok_res.ok and "ALWAYS_GLOBAL_RULE_BODY" in ok_res.output

        # Security: read_file MUST block TOBI_HOME/credentials.json with clear feedback (never expose secret)
        blocked = await st.registry.dispatch(
            "read_file", {"path": str(home / "credentials.json")}, thread=st
        )
        assert not blocked.ok
        assert "SUPER_SECRET_KEY" not in blocked.output
        assert "-32004" in blocked.output
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# 3. Skills L1 Index Auto-Exposure
# ---------------------------------------------------------------------------


async def test_skills_l1_index_in_prefix_and_ondemand_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, ws, _ = _make_kernel(tmp_path, monkeypatch)
    try:
        skill_dir = ws / ".agents" / "skills" / "deploy-checker"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text(
            "---\nname: deploy-checker\ndescription: Verify release readiness before tagging.\n---\n"
            "\n# Detailed Steps\nFULL_SKILL_BODY_NEVER_INLINED_IN_PREFIX\n",
            encoding="utf-8",
        )

        thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st = kernel._require_thread(thr["thread_id"])
        assert "Available Skills (On-Demand L1 Index)" in st.static_prefix
        assert "deploy-checker" in st.static_prefix
        assert "Verify release readiness before tagging." in st.static_prefix
        assert "FULL_SKILL_BODY_NEVER_INLINED_IN_PREFIX" not in st.static_prefix

        res = await st.registry.dispatch("read_file", {"path": str(skill_md)}, thread=st)
        assert res.ok
        assert "FULL_SKILL_BODY_NEVER_INLINED_IN_PREFIX" in res.output
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# 4. Eager / Lazy External Tool Routing + Disk Schema + Hooks
# ---------------------------------------------------------------------------


async def test_lazy_external_tool_routing_schemas_and_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hook_calls: list[str] = []

    def _make_ext(idx: int, *, eager: bool = False) -> ToolSpec:
        def _fn(value: str = "") -> ToolResult:
            if idx == 1:
                return ToolResult(ok=True, output=f"ext_{idx}:{value}")
            return ToolResult(ok=True, output=f"ext_{idx}:{value}")

        return ToolSpec(
            name=f"ext_tool_{idx}",
            description=f"External tool number {idx}",
            input_schema={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
                "additionalProperties": False,
            },
            handler=_fn,
            source="plugin:big-pack",
            eager=eager,
        )

    # 8 external tools (> threshold 6): ext_tool_0 is forced eager, 1..7 spill to lazy!
    specs = [_make_ext(0, eager=True), *[_make_ext(i) for i in range(1, 8)]]
    kernel, ws, home = _make_kernel(tmp_path, monkeypatch, extra_tools=specs)
    try:

        async def _pre_hook(
            args: dict[str, Any], _thread: Any, _turn: Any, tool_name: str
        ) -> dict[str, Any]:
            hook_calls.append(str(tool_name))
            if tool_name == "ext_tool_7":
                raise HookBlock("blocked by policy")
            return args

        kernel.hook_registry.add("tools/pre-execute", _pre_hook)

        thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st = kernel._require_thread(thr["thread_id"])
        digest_before = st.frozen_toolset_digest
        reg_names = st.registry.names()

        assert "ext_tool_0" in reg_names
        assert "call_deferred_tool" in reg_names
        for i in range(1, 8):
            assert f"ext_tool_{i}" not in reg_names

        assert "Deferred External Tools (Lazy Schema Index)" in st.static_prefix
        schema_file = home / "tool_schemas" / "plugin_big-pack" / "ext_tool_1.json"
        assert schema_file.is_file()
        assert str(schema_file.resolve()) in st.static_prefix

        # On-demand read_file can inspect the deferred schema JSON
        schema_res = await st.registry.dispatch("read_file", {"path": str(schema_file)}, thread=st)
        assert schema_res.ok
        parsed_schema = json.loads(schema_res.output)
        assert parsed_schema["name"] == "ext_tool_1"
        assert parsed_schema["input_schema"]["required"] == ["value"]

        # Invoking via call_deferred_tool succeeds and runs pre-execute hook for ext_tool_1
        call_res = await st.registry.dispatch(
            "call_deferred_tool",
            {"tool_name": "ext_tool_1", "arguments": {"value": "hello"}},
            thread=st,
        )
        assert call_res.ok
        assert call_res.output == "ext_1:hello"
        assert "ext_tool_1" in hook_calls

        # Pre-execute hook can also block deferred tools
        blocked_res = await st.registry.dispatch(
            "call_deferred_tool",
            {"tool_name": "ext_tool_7", "arguments": {"value": "x"}},
            thread=st,
        )
        assert not blocked_res.ok
        assert blocked_res.exit_code == 126
        assert st.frozen_toolset_digest == digest_before
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# 5. Subagent Transcript Persistence + read_conversation Pull
# ---------------------------------------------------------------------------


async def test_subagent_persists_transcript_hidden_from_list_and_readable_via_read_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, ws, _ = _make_kernel(tmp_path, monkeypatch)
    try:
        (ws / "secret.txt").write_text("SUBAGENT_TRANSCRIPT_NEEDLE_42\n", encoding="utf-8")

        async def _fake_runner(**kwargs: Any) -> dict[str, Any]:
            reg = kwargs["registry"]
            child_st = kwargs["thread"]
            res = await reg.dispatch(
                "read_file", {"path": "secret.txt"}, thread=child_st, run_hooks=False
            )
            return {
                "assistant_text": (
                    "Summary prefix " + ("Z" * 7000) + f"\nFound: {res.output.strip()}"
                ),
                "tool_calls": [
                    {
                        "name": "read_file",
                        "args": {"path": "secret.txt"},
                        "result": res.to_dict(),
                    }
                ],
            }

        kernel.agent_runner = _fake_runner
        thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        tid = thr["thread_id"]
        st = kernel._require_thread(tid)

        spawn_raw = await st.registry.dispatch(
            "subagent",
            {
                "action": "spawn",
                "goal": "Read secret.txt and summarize",
                "profile": "explore",
                "background": False,
            },
            thread=st,
        )
        assert spawn_raw.ok
        payload = json.loads(spawn_raw.output)
        child_tid = payload["child_thread_id"]
        assert child_tid.startswith(f"{tid}:sub_")
        assert "read_conversation" in payload["output"]

        # Child thread MUST NOT pollute user-visible thread.list
        listed = await kernel.handle_rpc("thread.list", {"workspace_root": str(ws)})
        listed_ids = [item["thread_id"] for item in listed["threads"]]
        assert tid in listed_ids
        assert child_tid not in listed_ids

        # Parent agent can pull child transcript on demand via read_conversation
        outline = await st.registry.dispatch(
            "read_conversation", {"thread_id": child_tid, "action": "outline"}, thread=st
        )
        assert outline.ok
        assert "Read secret.txt" in outline.output
        assert "read_file" in outline.output

        search = await st.registry.dispatch(
            "read_conversation",
            {"thread_id": child_tid, "action": "search", "query": "SUBAGENT_TRANSCRIPT_NEEDLE_42"},
            thread=st,
        )
        assert search.ok
        assert "SUBAGENT_TRANSCRIPT_NEEDLE_42" in search.output
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# 6. On-Demand search_marketplace Tool
# ---------------------------------------------------------------------------


async def test_search_marketplace_tool_queries_cached_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, ws, home = _make_kernel(tmp_path, monkeypatch)
    try:
        # Seed a cached marketplace source index without hitting network
        src_dir = home / "marketplaces" / "official"
        src_dir.mkdir(parents=True, exist_ok=True)
        index_data = {
            "schema_version": "1",
            "source_name": "Official",
            "plugins": [
                {
                    "id": "tobi-official/postgres-mcp",
                    "name": "Postgres MCP",
                    "summary": "Query Postgres databases safely",
                    "capabilities": ["backend"],
                    "tags": ["sql", "postgres"],
                    "latest": "1.0.0",
                    "versions": {
                        "1.0.0": {
                            "source": {
                                "kind": "tarball",
                                "url": "https://example.com/pg.tar.gz",
                                "sha256": "0" * 64,
                            }
                        }
                    },
                }
            ],
        }
        (src_dir / "index.json").write_text(json.dumps(index_data), encoding="utf-8")
        kernel.marketplace._save_sources(
            [{"alias": "official", "url": "https://example.com/official.git", "enabled": True}]
        )

        thr = await kernel.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st = kernel._require_thread(thr["thread_id"])
        assert "search_marketplace" in st.registry.names()

        res = await st.registry.dispatch(
            "search_marketplace",
            {"queries": ["postgres", "sql"], "limit": 5},
            thread=st,
        )
        assert res.ok
        data = json.loads(res.output)
        assert data["count"] == 1
        assert data["results"][0]["id"] == "tobi-official/postgres-mcp"
        # Python stdlib usage check only
        assert sys.version_info >= (3, 11)
    finally:
        await kernel.aclose()
