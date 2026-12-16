"""Tests for dirty-tree & Git-worktree safe checkpoint capture and ``turn.rollback``."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from tobi_harness.kernel import ServerKernel
from tobi_harness.sandbox.local_session import (
    LocalOsSandboxBackend,
    resolve_git_dir,
)
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _git(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(["init", "-q"], repo)
    _git(["config", "user.email", "test@example.com"], repo)
    _git(["config", "user.name", "Tobi Test"], repo)
    (repo / "staged.txt").write_text("v0-staged\n", encoding="utf-8")
    (repo / "unstaged.txt").write_text("v0-unstaged\n", encoding="utf-8")
    (repo / "clean.txt").write_text("v0-clean\n", encoding="utf-8")
    _git(["add", "."], repo)
    _git(["commit", "-qm", "init"], repo)


def _porcelain_map(repo: Path) -> dict[str, str]:
    out = _git(["status", "--porcelain"], repo)
    result: dict[str, str] = {}
    for line in out.splitlines():
        if len(line) >= 4:
            result[line[3:].strip()] = line[:2]
    return result


async def _wait_turn_done(kernel: ServerKernel, tid: str) -> None:
    for _ in range(100):
        await asyncio.sleep(0.02)
        st = kernel._require_thread(tid)
        if st.active_turn_id is None:
            return
    raise AssertionError("turn did not finish in time")


async def test_dirty_tree_rollback_preserves_staged_unstaged_untracked_and_unrelated_files(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)

    # Pre-existing dirty user state BEFORE the turn:
    # 1. staged edit on staged.txt
    # 2. unstaged edit on unstaged.txt
    # 3. pre-existing untracked file user_untracked.txt
    (repo / "staged.txt").write_text("v1-user-staged\n", encoding="utf-8")
    _git(["add", "staged.txt"], repo)
    (repo / "unstaged.txt").write_text("v1-user-unstaged\n", encoding="utf-8")
    (repo / "user_untracked.txt").write_text("user pre-existing notes\n", encoding="utf-8")
    status_before = _porcelain_map(repo)
    assert status_before == {
        "staged.txt": "M ",
        "unstaged.txt": " M",
        "user_untracked.txt": "??",
    }

    async def agent_runner(**kw):
        # Agent edits tracked/dirty files, deletes clean.txt, and adds agent_added.txt
        # via tracked file_paths; user also creates an unrelated untracked file in parallel.
        (repo / "unstaged.txt").write_text("v2-agent-overwrite\n", encoding="utf-8")
        (repo / "clean.txt").unlink()
        (repo / "user_untracked.txt").write_text("agent touched untracked\n", encoding="utf-8")
        (repo / "agent_added.txt").write_text("created by agent\n", encoding="utf-8")
        (repo / "user_parallel.txt").write_text("user created during turn\n", encoding="utf-8")
        return {
            "assistant_text": "Applied patches.",
            "tool_calls": [
                {
                    "name": "apply_patch",
                    "args": {"path": "agent_added.txt"},
                    "result": {
                        "ok": True,
                        "is_edit": True,
                        "file_paths": [
                            "unstaged.txt",
                            "clean.txt",
                            "user_untracked.txt",
                            "agent_added.txt",
                        ],
                        "output": "patched",
                    },
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    k = ServerKernel(
        store=SessionStore(tmp_path / "s.sqlite"),
        archive=ArchiveStore(tmp_path / "sess"),
        agent_runner=agent_runner,
    )
    tc = await k.handle_rpc(
        "thread.create",
        {"workspace_root": str(repo), "bare": True, "approval_policy": "never"},
    )
    tid = tc["thread_id"]
    turn_res = await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "edit files"})
    await _wait_turn_done(k, tid)

    rb = await k.handle_rpc(
        "turn.rollback",
        {"thread_id": tid, "target_turn_id": turn_res["turn_id"], "restore_workspace": True},
    )
    assert rb["rolled_back"] is True

    # File contents restored accurately to pre-turn dirty state.
    assert (repo / "staged.txt").read_text(encoding="utf-8") == "v1-user-staged\n"
    assert (repo / "unstaged.txt").read_text(encoding="utf-8") == "v1-user-unstaged\n"
    assert (repo / "clean.txt").read_text(encoding="utf-8") == "v0-clean\n"
    assert (repo / "user_untracked.txt").read_text(encoding="utf-8") == "user pre-existing notes\n"

    # Agent-created file was removed; unrelated user untracked file survived!
    assert not (repo / "agent_added.txt").exists()
    assert (repo / "user_parallel.txt").read_text(encoding="utf-8") == "user created during turn\n"

    # Real Git index was NEVER clobbered: staged stayed staged, unstaged stayed unstaged,
    # and untracked files stayed untracked!
    status_after = _porcelain_map(repo)
    assert status_after == {
        "staged.txt": "M ",
        "unstaged.txt": " M",
        "user_untracked.txt": "??",
        "user_parallel.txt": "??",
    }


async def test_git_worktree_checkpoint_and_rollback(tmp_path: Path) -> None:
    main_repo = tmp_path / "main"
    wt_dir = tmp_path / "wt"
    _init_repo(main_repo)
    _git(["worktree", "add", "-q", "-b", "wt-branch", str(wt_dir)], main_repo)

    # Confirm .git in the worktree is a file, not a directory.
    assert (wt_dir / ".git").is_file()
    resolved = resolve_git_dir(wt_dir)
    assert resolved is not None and resolved.is_dir()

    # Dirty worktree state before the turn.
    (wt_dir / "unstaged.txt").write_text("wt-user-dirty\n", encoding="utf-8")
    (wt_dir / "wt_notes.txt").write_text("wt untracked\n", encoding="utf-8")

    async def runner(**kw):
        (wt_dir / "unstaged.txt").write_text("wt-agent-edit\n", encoding="utf-8")
        (wt_dir / "wt_agent_new.txt").write_text("temp\n", encoding="utf-8")
        return {"assistant_text": "done", "tool_calls": [], "usage": {"prompt_tokens": 5}}

    k = ServerKernel(
        store=SessionStore(tmp_path / "s.sqlite"),
        archive=ArchiveStore(tmp_path / "sess"),
        agent_runner=runner,
    )
    tc = await k.handle_rpc(
        "thread.create",
        {"workspace_root": str(wt_dir), "bare": True, "approval_policy": "never"},
    )
    tid = tc["thread_id"]
    turn_res = await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "worktree edit"})
    await _wait_turn_done(k, tid)

    prev = await k.handle_rpc(
        "turn.rollback_preview",
        {"thread_id": tid, "target_turn_id": turn_res["turn_id"]},
    )
    assert prev["has_checkpoint"] is True
    assert prev["has_file_changes"] is True

    rb = await k.handle_rpc(
        "turn.rollback",
        {"thread_id": tid, "target_turn_id": turn_res["turn_id"], "restore_workspace": True},
    )
    assert rb["rolled_back"] is True
    assert (wt_dir / "unstaged.txt").read_text(encoding="utf-8") == "wt-user-dirty\n"
    assert (wt_dir / "wt_notes.txt").read_text(encoding="utf-8") == "wt untracked\n"
    assert not (wt_dir / "wt_agent_new.txt").exists()
    assert _porcelain_map(wt_dir) == {"unstaged.txt": " M", "wt_notes.txt": "??"}


async def test_local_os_session_checkpoint_restore_preserves_index_and_cleans_added(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "sess_repo"
    _init_repo(repo)
    (repo / "staged.txt").write_text("staged-v1\n", encoding="utf-8")
    _git(["add", "staged.txt"], repo)
    (repo / "pre_untracked.txt").write_text("keep me untracked\n", encoding="utf-8")

    backend = LocalOsSandboxBackend()
    sess = await backend.create_session("thr_dirty", str(repo), "workspace-write")
    ckpt = await sess.checkpoint_create("turn_1")
    assert ckpt.startswith("refs/tobi/checkpoints/thr_dirty/turn_1")

    (repo / "staged.txt").write_text("mutated\n", encoding="utf-8")
    (repo / "pre_untracked.txt").write_text("corrupted\n", encoding="utf-8")
    (repo / "sub" / "added.txt").parent.mkdir(parents=True, exist_ok=True)
    (repo / "sub" / "added.txt").write_text("should be removed\n", encoding="utf-8")

    assert await sess.checkpoint_restore(ckpt) is True
    assert (repo / "staged.txt").read_text(encoding="utf-8") == "staged-v1\n"
    assert (repo / "pre_untracked.txt").read_text(encoding="utf-8") == "keep me untracked\n"
    assert not (repo / "sub" / "added.txt").exists()
    assert not (repo / "sub").exists()
    assert _porcelain_map(repo) == {
        "staged.txt": "M ",
        "pre_untracked.txt": "??",
    }
