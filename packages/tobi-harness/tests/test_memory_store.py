"""Tests for persistent Agent Memory store, prompt templates, and ``memory`` tool."""

from __future__ import annotations

from pathlib import Path

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.prompts import load_prompt, render_memory_prompt
from tobi_harness.runtime.lazy_context import NEVER_SPILL_TOOLS, curated_readonly_context_roots
from tobi_harness.runtime.memory_store import (
    MEMORY_INDEX_MAX_BYTES,
    MEMORY_INDEX_MAX_LINES,
    detect_memory_secret,
    render_memory_prefix_section,
    resolve_project_memory_dir,
)
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore
from tobi_harness.tools.registry import ToolRegistry


def test_memory_prompts_loaded_from_markdown() -> None:
    tool_desc = load_prompt("tool_memory")
    assert "MEMORY.md" in tool_desc
    rendered = render_memory_prompt(
        project_memory_dir="/tmp/proj-mem",
        global_memory_dir="/tmp/glob-mem",
    )
    assert "/tmp/proj-mem" in rendered
    assert "/tmp/glob-mem" in rendered
    assert "200" in rendered


def test_worktree_shares_project_memory_dir(tmp_path: Path, tobi_home: Path) -> None:
    main_repo = tmp_path / "repo"
    (main_repo / ".git" / "worktrees" / "feat-a").mkdir(parents=True)
    (main_repo / ".git" / "worktrees" / "feat-a" / "commondir").write_text(
        "../..\n", encoding="utf-8"
    )

    wt_repo = tmp_path / "wt-feat-a"
    wt_repo.mkdir()
    (wt_repo / ".git").write_text(
        f"gitdir: {main_repo / '.git' / 'worktrees' / 'feat-a'}\n", encoding="utf-8"
    )

    assert resolve_project_memory_dir(wt_repo) == resolve_project_memory_dir(main_repo)


def test_memory_index_bounded_to_200_lines_and_25kb(tmp_path: Path, tobi_home: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    proj_dir = resolve_project_memory_dir(ws)
    proj_dir.mkdir(parents=True)

    many_lines = "\n".join(f"- item_{i}" for i in range(250)) + "\n"
    (proj_dir / "MEMORY.md").write_text(many_lines, encoding="utf-8")
    (proj_dir / "feedback_style.md").write_text("Prefer concise diffs.\n", encoding="utf-8")

    # Legacy .tobi/memory/INDEX.md compatibility
    legacy_dir = ws / ".tobi" / "memory"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "INDEX.md").write_text("- legacy note\n", encoding="utf-8")

    rendered = render_memory_prefix_section(str(ws))
    assert "item_0" in rendered
    assert "item_199" in rendered
    assert "item_205" not in rendered
    assert "Truncated" in rendered
    assert "feedback_style.md" in rendered
    assert "legacy note" in rendered

    # Byte bound check (25 KB)
    big_lines = "\n".join(f"- line_{i}_" + ("x" * 300) for i in range(150)) + "\n"
    (proj_dir / "MEMORY.md").write_text(big_lines, encoding="utf-8")
    rendered_bytes = render_memory_prefix_section(str(ws))
    assert len(rendered_bytes.encode("utf-8")) < MEMORY_INDEX_MAX_BYTES + 4096
    assert f"{MEMORY_INDEX_MAX_LINES} lines / {MEMORY_INDEX_MAX_BYTES // 1024} KB" in rendered_bytes


def test_secret_detection_blocks_credentials() -> None:
    assert detect_memory_secret("use token oc_sk_abcdef1234567890") is not None
    assert detect_memory_secret("key sk-ant-api03-1234567890abcdef") is not None
    assert detect_memory_secret("ghp_1234567890abcdefghij123456") is not None
    assert detect_memory_secret("Prefer pytest over unittest.") is None


@pytest.mark.asyncio
async def test_memory_tool_crud_guards_and_prefix_freeze(tmp_path: Path, tobi_home: Path) -> None:
    ws = tmp_path / "app"
    ws.mkdir()

    assert "memory" in NEVER_SPILL_TOOLS
    allowed_dirs, _ = curated_readonly_context_roots(str(ws))
    assert resolve_project_memory_dir(ws) in allowed_dirs
    assert (tobi_home / "memory") in allowed_dirs

    reg = ToolRegistry(workspace_root=str(ws))
    assert "memory" in reg.names()

    # Write project topic + index
    res_w = await reg.dispatch(
        "memory",
        {
            "action": "write",
            "scope": "project",
            "name": "feedback_shell",
            "content": "Never run powershell.exe; use pwsh >= 7.3.",
        },
    )
    assert res_w.ok is True
    res_idx = await reg.dispatch(
        "memory",
        {
            "action": "write",
            "scope": "project",
            "name": "MEMORY.md",
            "content": "- [Shell policy](feedback_shell.md): Use pwsh >= 7.3\n",
        },
    )
    assert res_idx.ok is True

    # Topic file is readable via both memory(read) and read_file
    res_r = await reg.dispatch(
        "memory", {"action": "read", "scope": "project", "name": "feedback_shell"}
    )
    assert res_r.ok is True
    assert "pwsh >= 7.3" in res_r.output

    topic_path = resolve_project_memory_dir(ws) / "feedback_shell.md"
    rf = await reg.dispatch("read_file", {"path": str(topic_path)})
    assert rf.ok is True
    assert "pwsh >= 7.3" in rf.output

    # Traversal and secret rejection
    bad_path = await reg.dispatch(
        "memory",
        {"action": "write", "scope": "project", "name": "../escape.md", "content": "nope"},
    )
    assert bad_path.ok is False

    bad_secret = await reg.dispatch(
        "memory",
        {
            "action": "write",
            "scope": "global",
            "name": "secrets",
            "content": "token = oc_sk_supersecret1234567890",
        },
    )
    assert bad_secret.ok is False

    # Active thread static prefix stays frozen while new threads pick up written memory
    k = ServerKernel(
        store=SessionStore(tobi_home / "state.sqlite"),
        archive=ArchiveStore(tobi_home / "sessions"),
        workspace_root=str(ws),
    )
    try:
        t1 = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st1 = k._require_thread(t1["thread_id"])
        before_prefix = st1.static_prefix
        assert "Use pwsh >= 7.3" in before_prefix

        w_later = await reg.dispatch(
            "memory",
            {
                "action": "write",
                "scope": "global",
                "name": "MEMORY.md",
                "content": "- Always reply concisely in Chinese.\n",
            },
        )
        assert w_later.ok is True
        # Active thread prefix must NOT mutate mid-thread
        assert st1.static_prefix == before_prefix

        # New thread sees updated global memory
        t2 = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
        st2 = k._require_thread(t2["thread_id"])
        assert "Always reply concisely in Chinese." in st2.static_prefix
    finally:
        await k.aclose()
        k.store.close()

    # Delete cleans up cleanly
    res_d = await reg.dispatch(
        "memory", {"action": "delete", "scope": "project", "name": "feedback_shell"}
    )
    assert res_d.ok is True
    assert not topic_path.exists()


@pytest.mark.asyncio
async def test_init_and_review_commands_work_without_thread_id(
    tmp_path: Path, tobi_home: Path
) -> None:
    ws = tmp_path / "blank_ws"
    ws.mkdir()

    k = ServerKernel(
        store=SessionStore(tobi_home / "state.sqlite"),
        archive=ArchiveStore(tobi_home / "sessions"),
        workspace_root=str(ws),
    )
    try:
        init_res = await k.handle_rpc(
            "command.execute",
            {
                "command": "init",
                "args": "Focus on Python tests",
                "workspace_root": str(ws),
            },
        )
        assert init_res["kind"] == "prompt"
        assert init_res["display_prompt"] == "/init Focus on Python tests"
        assert str(ws) in init_res["prompt"]
        assert "Focus on Python tests" in init_res["prompt"]

        review_res = await k.handle_rpc(
            "command.execute",
            {"command": "review", "workspace_root": str(ws)},
        )
        assert review_res["kind"] == "prompt"
        assert review_res["display_prompt"] == "/review"
        assert str(ws) in review_res["prompt"]

        grill_res = await k.handle_rpc(
            "command.execute",
            {"command": "grill", "args": "Auth design", "workspace_root": str(ws)},
        )
        assert grill_res["kind"] == "prompt"
        assert grill_res["display_prompt"] == "/grill-me Auth design"
        assert str(ws) in grill_res["prompt"]
        assert "Auth design" in grill_res["prompt"]
    finally:
        await k.aclose()
        k.store.close()

    assert "max_tokens" in load_prompt("continuation_truncated")
    from tobi_harness.prompts import render_command_prompt

    wrap = render_command_prompt("wrapup_max_steps", max_steps="30")
    assert "30" in wrap
