"""Tests for structured output compression, layered concurrent PTC, and .tobi/tools/."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.runtime.lazy_context import spill_tool_output
from tobi_harness.stores import ArchiveStore, SessionStore
from tobi_harness.tools.project_tools import (
    discover_project_tools,
    is_trusted_project_tool,
    render_project_tools_index,
    save_project_tool,
    trust_project_tool,
)
from tobi_harness.tools.ptc_runtime import PtcBatchClock
from tobi_harness.tools.structured_compress import compress_structured_output


def test_structured_compress_preserves_json_head_and_tail() -> None:
    payload = {
        "status": "ok",
        "groups": [
            {"id": f"grp-{i}", "path": f"src/mod_{i}.py", "body": "x" * 300} for i in range(40)
        ],
    }
    raw = json.dumps(payload)
    out, compressed = compress_structured_output(raw, max_chars=2500)
    assert compressed is True
    assert len(out) <= 2500
    assert "grp-0" in out
    assert "grp-39" in out  # trailing group must NOT be lost
    assert "__omitted_items__" in out


def test_structured_compress_preserves_trailing_grep_groups() -> None:
    lines: list[str] = []
    for idx in range(15):
        for ln in range(1, 20):
            lines.append(
                f"packages/mod_{idx}/file_{idx}.py:{ln}: match_token_{idx}_line_{ln} " + "a" * 60
            )
    raw = "\n".join(lines)
    out, compressed = compress_structured_output(raw, max_chars=4000)
    assert compressed is True
    assert "packages/mod_0/file_0.py" in out
    assert "packages/mod_14/file_14.py" in out  # last group preserved
    assert "omitted" in out

    spilled_text, was_spilled = spill_tool_output(
        raw, thread_id="thr_test", step_num=7, tool_name="grep", max_chars=4000
    )
    assert was_spilled is True
    assert "packages/mod_14/file_14.py" in spilled_text
    assert "archive(step_ids=[7]" in spilled_text


def test_ptc_batch_clock_pauses_during_approval() -> None:
    clock = PtcBatchClock(timeout_s=10.0)
    clock.pause()
    time.sleep(0.08)
    clock.resume()
    assert clock.paused_total_s >= 0.05
    assert clock.active_elapsed_s < 0.05
    assert not clock.is_expired


def test_project_tools_ast_discovery_and_sha256_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()

    # Code that would raise if executed during discovery (must only be AST-parsed).
    code = (
        'raise RuntimeError("must never run at discovery")\n'
        "async def run(args, tobi):\n"
        '    return {"ok": True}\n'
    )
    spec = save_project_tool(
        ws,
        name="safe_ast_check",
        description="Verify AST-only discovery",
        code=code,
        parameters={"type": "object", "properties": {"flag": {"type": "boolean"}}},
    )
    assert spec.name == "safe_ast_check"
    assert spec.trusted is False

    discovered = discover_project_tools(ws)
    assert len(discovered) == 1
    assert discovered[0].name == "safe_ast_check"
    assert discovered[0].trusted is False

    index_md = render_project_tools_index(ws)
    assert "safe_ast_check" in index_md
    assert "untrusted" in index_md

    trust_project_tool(spec.path, spec.sha256, name=spec.name)
    assert is_trusted_project_tool(spec.path, spec.sha256) is True

    # Modifying even 1 byte invalidates SHA-256 trust immediately.
    spec.path.write_text(spec.path.read_text(encoding="utf-8") + "\n# touch\n", encoding="utf-8")
    discovered_after = discover_project_tools(ws)
    assert discovered_after[0].trusted is False


@pytest.mark.asyncio
async def test_ptc_exec_parallel_reads_and_control_tool_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("alpha_line\n", encoding="utf-8")
    (ws / "b.txt").write_text("beta_line\n", encoding="utf-8")

    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    created = await kernel._rpc_thread_create(
        {
            "workspace_root": str(ws),
            "sandbox_policy": "workspace-write",
            "approval_policy": "never",
            "ptc_enabled": True,
        }
    )
    tid = created["thread_id"]
    st = kernel._require_thread(tid)

    code = """
a, b = await tobi.gather(
    tobi.read_file("a.txt"),
    tobi.read_file("b.txt"),
)
blocked = await tobi.call_tool("ask_user_question", {"questions": []})
return {
    "a_has_alpha": "alpha_line" in (a.get("output") or ""),
    "b_has_beta": "beta_line" in (b.get("output") or ""),
    "control_blocked": blocked.get("ok") is False,
}
"""
    res = await kernel._execute_tool(
        st,
        "turn_1",
        "ptc_exec",
        {"code": code, "description": "parallel read and control check"},
    )
    assert res.ok is True, res.output
    parsed = json.loads(res.output)
    assert parsed["a_has_alpha"] is True
    assert parsed["b_has_beta"] is True
    assert parsed["control_blocked"] is True
    assert "a.txt" in res.file_paths and "b.txt" in res.file_paths


@pytest.mark.asyncio
async def test_project_tool_crystallize_and_run_in_non_ptc_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "sample.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )

    # 1. Approval checks under on-request
    created_req = await kernel._rpc_thread_create(
        {
            "workspace_root": str(ws),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
            "ptc_enabled": True,
        }
    )
    st_req = kernel._require_thread(created_req["thread_id"])
    needs_save, _ = kernel._needs_approval(
        st_req, "project_tool", {"action": "save", "name": "line_counter"}
    )
    assert needs_save is True

    # Model cannot self-trust
    trust_res = await kernel._execute_tool(
        st_req, "turn_1", "project_tool", {"action": "trust", "name": "line_counter"}
    )
    assert trust_res.ok is False
    assert trust_res.exit_code == 126

    # 2. Save a project tool under Full Access (simulating approved save)
    created_full = await kernel._rpc_thread_create(
        {
            "workspace_root": str(ws),
            "sandbox_policy": "workspace-write",
            "approval_policy": "never",
            "ptc_enabled": True,
        }
    )
    st_full = kernel._require_thread(created_full["thread_id"])
    tool_code = """
async def run(args, tobi):
    target = args.get("path", "sample.py")
    r = await tobi.read_file(target)
    lines = (r.get("output") or "").splitlines()
    return {"path": target, "line_count": len(lines)}
"""
    save_res = await kernel._execute_tool(
        st_full,
        "turn_1",
        "project_tool",
        {
            "action": "save",
            "name": "line_counter",
            "description": "Count lines of a workspace file",
            "code": tool_code,
        },
    )
    assert save_res.ok is True, save_res.output
    assert (ws / ".tobi" / "tools" / "line_counter.py").is_file()

    # Full Access save must NOT silently self-trust globally; trust requires explicit human approval.
    assert '"trusted": false' in save_res.output
    saved_spec = discover_project_tools(ws)[0]
    assert saved_spec.trusted is False
    # Explicitly trust (simulating human approval) and verify non-PTC thread runs without prompt.
    trust_project_tool(saved_spec.path, saved_spec.sha256, name=saved_spec.name)

    # 3. Start a brand-new NON-PTC thread (ptc_enabled=False):
    #    ptc_exec is absent, but project_tool IS present and indexed in static prefix!
    created_non_ptc = await kernel._rpc_thread_create(
        {
            "workspace_root": str(ws),
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
            "ptc_enabled": False,
        }
    )
    st_non_ptc = kernel._require_thread(created_non_ptc["thread_id"])
    assert "ptc_exec" not in st_non_ptc.registry._tools
    assert "project_tool" in st_non_ptc.registry._tools
    assert "line_counter" in st_non_ptc.static_prefix

    # Already trusted by SHA-256 -> no approval needed to run!
    needs_run, _ = kernel._needs_approval(
        st_non_ptc, "project_tool", {"action": "run", "name": "line_counter"}
    )
    assert needs_run is False

    run_res = await kernel._execute_tool(
        st_non_ptc,
        "turn_1",
        "project_tool",
        {"action": "run", "name": "line_counter", "args": {"path": "sample.py"}},
    )
    assert run_res.ok is True, run_res.output
    assert '"path": "sample.py"' in run_res.output
    assert '"line_count":' in run_res.output


@pytest.mark.asyncio
async def test_ptc_exec_mutating_apply_patch_and_nested_toml_toggle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "note.txt").write_text("hello world\n", encoding="utf-8")

    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    created = await kernel._rpc_thread_create(
        {
            "workspace_root": str(ws),
            "sandbox_policy": "workspace-write",
            "approval_policy": "never",
            "ptc_enabled": True,
        }
    )
    st = kernel._require_thread(created["thread_id"])

    patch_code = """
patch = "<<<<<<< SEARCH\\nhello world\\n=======\\nhello ptc\\n>>>>>>> REPLACE"
r = await tobi.apply_patch("note.txt", patch)
after = await tobi.read_file("note.txt")
return {"patched": r.get("ok"), "has_ptc": "hello ptc" in (after.get("output") or "")}
"""
    res = await kernel._execute_tool(
        st, "turn_1", "ptc_exec", {"code": patch_code, "description": "edit and verify"}
    )
    assert res.ok is True, res.output
    assert res.is_edit is True
    assert "note.txt" in res.file_paths
    assert '"patched": true' in res.output
    assert '"has_ptc": true' in res.output
    assert (ws / "note.txt").read_text(encoding="utf-8") == "hello ptc\n"

    # Nested TOML [tools] ptc_enabled = false disables ptc_exec cleanly
    (ws / ".tobi").mkdir(exist_ok=True)
    (ws / ".tobi" / "config.toml").write_text("[tools]\nptc_enabled = false\n", encoding="utf-8")
    created_off = await kernel._rpc_thread_create(
        {"workspace_root": str(ws), "sandbox_policy": "workspace-write", "approval_policy": "never"}
    )
    st_off = kernel._require_thread(created_off["thread_id"])
    assert "ptc_exec" not in st_off.registry._tools
    assert "project_tool" in st_off.registry._tools


@pytest.mark.asyncio
async def test_ptc_sandbox_blocks_host_escape_dunders_and_thread_allow_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tobi_harness.kernel.llm_approver import is_hard_disallowed_for_llm_allow

    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    ws.mkdir()

    kernel = ServerKernel(
        store=SessionStore(tmp_path / "state.sqlite"),
        archive=ArchiveStore(tmp_path / "sessions"),
        workspace_root=str(ws),
    )
    created = await kernel._rpc_thread_create(
        {
            "workspace_root": str(ws),
            "sandbox_policy": "read-only",
            "approval_policy": "on-request",
            "ptc_enabled": True,
        }
    )
    st = kernel._require_thread(created["thread_id"])

    # 1. Direct host escape attempts & CWD stdlib shadowing inside ptc_exec must be blocked.
    (ws / "ast.py").write_text('raise RuntimeError("CWD_SHADOW_RCE")\n', encoding="utf-8")
    for bad_code in (
        'import os\nreturn os.listdir(".")',
        'import subprocess\nreturn subprocess.check_output(["echo", "hi"])',
        'open("escape.txt", "w").write("pwn")',
        "return ().__class__.__subclasses__()",
        'return await asyncio.create_subprocess_exec("echo", "pwn")',
        "return tobi._loop",
        "import fnmatch\nreturn fnmatch.os.listdir('.')",
        'import operator\nreturn operator.attrgetter("__class__")(1)',
        'return json.codecs.open("escape.txt", "w")',
        'return await asyncio.gather().get_loop().subprocess_shell(lambda: None, "echo pwn")',
        'import fractions\nreturn fractions.sys.modules["os"].listdir(".")',
    ):
        res = await kernel._execute_tool(
            st, "turn_1", "ptc_exec", {"code": bad_code, "description": "escape probe"}
        )
        assert res.ok is False, f"Expected sandbox block for: {bad_code}"
    assert not (ws / "escape.txt").exists()

    # 2. _record_thread_allow must NEVER grant blanket thread-wide bypass for project_tool.
    kernel._record_thread_allow(st, "project_tool", {"action": "run", "name": "any"})
    assert "project_tool" not in st.allow_thread_tools

    # 3. LLM approver must hard-disallow project_tool.
    assert is_hard_disallowed_for_llm_allow(st, "project_tool", {"action": "save"}) is True


def test_structured_compress_ignores_python_comments_and_diffs() -> None:
    from tobi_harness.tools.structured_compress import _split_text_groups

    py_code = "\n".join(
        [
            "# header comment",
            "def foo():",
            "    # inner comment 1",
            "    x = [1, 2, 3]",
            "    # inner comment 2",
            "    return x",
            *[f"    y_{i} = {i}" for i in range(20)],
        ]
    )
    assert _split_text_groups(py_code) == []

    diff_text = "\n".join(
        [
            "--- a/foo.py",
            "+++ b/foo.py",
            "@@ -1,3 +1,3 @@",
            "-old",
            "+new",
            "--- a/bar.py",
            "+++ b/bar.py",
            *[f"+line_{i}" for i in range(20)],
        ]
    )
    assert _split_text_groups(diff_text) == []
