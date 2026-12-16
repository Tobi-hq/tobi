"""Regression tests for the six reviewer-reported defects + P1 wiring gaps.

Each test targets one concrete bug so a re-introduction fails loudly:

  #1 (engine)  — folded segments must project IN PLACE, never inject a
                 mid-conversation ``role: "system"`` message.
  #2 (app-srv) — ``tobi-app-server`` accepts ``--stdio`` and ``--stdio-rpc``.
  #3 (ws)      — per-connection Router binds its own sender (live fan-out).
  #4a (ckpt)   — checkpoint snapshots the full worktree (staged+unstaged+untracked).
  #4b (rollback) — turn.rollback resolves the ref to a tree SHA before read-tree.
  #5 (rehydrate) — _require_thread rehydrates a persisted thread after restart.
  #6 (shell)   — user-pref pwsh gets ``-Command``.
  #7a (hooks)  — llm/before-request & llm/after-response fire; tools use shared hooks.
  #7c (TTL)    — /cost and context.inspect do NOT reset the cache-TTL clock.
"""

from __future__ import annotations

import pytest
from tobi_core import CompactContextEngine, TurnMeta

from tobi_harness.app_server.__main__ import main as app_server_main
from tobi_harness.kernel import ServerKernel
from tobi_harness.sandbox.shell_resolver import resolve_shell
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _kernel(tmp_path, **kw) -> ServerKernel:
    return ServerKernel(
        store=SessionStore(tmp_path / "s.sqlite"),
        archive=ArchiveStore(tmp_path / "sess"),
        **kw,
    )


# --------------------------------------------------------------------------
# Bug #1 — engine in-place fold projection (no mid-conversation system msg)
# --------------------------------------------------------------------------
def test_fold_projection_preserves_roles_and_never_inserts_system():
    eng = CompactContextEngine()
    for step in range(1, 4):
        eng.append_turn(
            {"messages": [{"role": "user", "content": f"m{step}"}]},
            TurnMeta(step=step, raw_chars=400, tool_name="read_file", ok=True),
        )
    from tobi_core import CompactionPlan

    sid = eng.segments()[0].id
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[sid]))
    rendered = eng.render()
    # No message may carry role="system" here (the ledger had none).
    assert all(m.get("role") != "system" for m in rendered), rendered
    # The compacted first message is projected in place, keeping its original role.
    folded = [m for m in rendered if str(m.get("_compacted_of", "")).startswith("seg_")]
    assert len(folded) == 1
    assert folded[0]["role"] == "user"
    assert folded[0]["content"].startswith("[Compacted:")


def test_fold_projection_all_roles_are_provider_legal():
    """Rendered roles must be a subset of {system, user, assistant, tool} with no
    system appearing after the first user/assistant turn."""
    eng = CompactContextEngine()
    eng.append_turn(
        {"messages": [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}]},
        TurnMeta(step=1, raw_chars=100, tool_name="read_file", ok=True),
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "q2"}]},
        TurnMeta(step=2, raw_chars=100, tool_name="grep", ok=True),
    )
    from tobi_core import CompactionPlan

    sid = eng.segments()[0].id
    eng.commit_fold(CompactionPlan(action="COMPACT", segments=[sid]))
    rendered = eng.render()
    legal = {"system", "user", "assistant", "tool"}
    assert all(m.get("role") in legal for m in rendered)
    # No system message after index 0.
    for i, m in enumerate(rendered):
        if m.get("role") == "system":
            assert i == 0, rendered


# --------------------------------------------------------------------------
# Bug #2 — app-server --stdio / --stdio-rpc alias parses
# --------------------------------------------------------------------------
@pytest.mark.parametrize("flag", ["--stdio", "--stdio-rpc"])
def test_app_server_stdio_flag_parses(flag, monkeypatch):
    captured = {}

    async def fake_serve(kernel, authenticated=True):
        captured["called"] = True

    import tobi_harness.app_server.__main__ as m

    monkeypatch.setattr(m, "serve_stdio", fake_serve)
    app_server_main([flag, "--workspace", "."])
    assert captured.get("called") is True


# --------------------------------------------------------------------------
# Bug #3 — per-WS Router binds its own sender; attach installs a subscription
# --------------------------------------------------------------------------
async def test_ws_session_router_binds_sender_and_subscribes(tmp_path):
    k = _kernel(tmp_path)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]

    from tobi_harness.app_server.router import Router

    router = Router(k, authenticated=True)
    sent: list = []

    async def send(msg):
        sent.append(msg)

    router.bind_send(send)
    resp = await router.handle({"id": 1, "method": "thread.attach", "params": {"thread_id": tid}})
    assert "result" in resp
    # Attaching installed a live subscription on the kernel for this thread.
    assert tid in router._subs

    # Emitting a new event on the thread should reach our bound sender.
    import asyncio

    k._emit(tid, "item.completed", {"turn_id": "t", "item_id": "i", "kind": "assistant_message"})
    await asyncio.sleep(0.05)
    assert any("thread.event" in (m.get("method") if isinstance(m, dict) else "") for m in sent)


# --------------------------------------------------------------------------
# Bug #4a — checkpoint includes unstaged + untracked working-tree files
# --------------------------------------------------------------------------
def _init_git_repo(path):
    from tobi_harness.kernel import _run_git

    _run_git(["init", "-q"], str(path))
    _run_git(["config", "user.email", "t@t"], str(path))
    _run_git(["config", "user.name", "t"], str(path))


def _git(args, cwd):
    from tobi_harness.kernel import _run_git

    res = _run_git(args, str(cwd))
    assert res is not None and res.returncode == 0, (args, res.stderr if res else "spawn failed")
    return res


def test_checkpoint_captures_unstaged_and_untracked(tmp_path):
    import uuid

    repo = tmp_path / f"repo_{uuid.uuid4().hex[:8]}"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "tracked.txt").write_text("v1")
    _git(["add", "."], repo)
    _git(["commit", "-qm", "init"], repo)

    k = _kernel(tmp_path)
    # Build ThreadState directly via internal helper for determinism.
    st = k._new_thread_state(
        thread_id="thr_test",
        workspace_root=str(repo),
        title=None,
        model="m",
        provider_protocol="anthropic_messages",
        profile_name="frontier-cloud",
        billing_mode="pay_as_you_go",
        sandbox_policy="workspace-write",
        approval_policy="on-request",
        frozen_toolset_digest="",
        static_prefix="",
    )
    # Unstaged edit + untracked file.
    (repo / "tracked.txt").write_text("v2-unstaged")
    (repo / "new.txt").write_text("untracked")
    ref = k._capture_checkpoint(st, "turn_x")
    assert ref.startswith("refs/tobi/checkpoints/")
    # The captured tree must include the unstaged edit and the untracked file.
    show = _git(["ls-tree", "-r", "--name-only", ref], repo)
    names = set(show.stdout.split())
    assert "new.txt" in names, names
    blob = _git(["show", f"{ref}:tracked.txt"], repo)
    assert blob.stdout.strip() == "v2-unstaged", blob.stdout


# --------------------------------------------------------------------------
# Bug #4b — turn.rollback resolves ref -> tree SHA (does not pass turn_id)
# --------------------------------------------------------------------------
def test_turn_rollback_resolves_tree_and_restores(tmp_path):
    import asyncio
    import uuid

    repo = tmp_path / f"repo_{uuid.uuid4().hex[:8]}"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "f.txt").write_text("original")
    _git(["add", "."], repo)
    _git(["commit", "-qm", "init"], repo)

    k = _kernel(tmp_path)
    tc = asyncio.new_event_loop().run_until_complete(
        k.handle_rpc(
            "thread.create",
            {"workspace_root": str(repo), "bare": True, "approval_policy": "never"},
        )
    )
    tid = tc["thread_id"]
    st = k._require_thread(tid)
    # Capture a checkpoint then mutate the tree, then roll back to it.
    ref = k._capture_checkpoint(st, "turn_cp")
    from tobi_harness.app_server.methods import RpcMethodsMixin  # noqa: F401
    from tobi_harness.errors import RpcError

    # Insert a turn row carrying the checkpoint ref.
    k.store.create_turn(
        {
            "turn_id": "turn_cp",
            "thread_id": tid,
            "prompt": "p",
            "seq_start": 1,
            "checkpoint_ref": ref,
        }
    )
    (repo / "f.txt").write_text("mutated")
    (repo / "extra.txt").write_text("x")
    res = asyncio.new_event_loop().run_until_complete(
        k.handle_rpc(
            "turn.rollback",
            {"thread_id": tid, "target_turn_id": "turn_cp", "restore_workspace": True},
        )
    )
    assert res["rolled_back"] is True
    # Tracked content is restored to the checkpoint snapshot.
    assert (repo / "f.txt").read_text().strip() == "original"
    # (git read-tree --reset -u restores tracked paths; untracked files are left
    #  in place by git by design — rollback must not crash on a valid ref.)
    _ = RpcError  # imported for parity/clarity


# --------------------------------------------------------------------------
# Bug #5 — rehydrate a persisted thread after a "restart"
# --------------------------------------------------------------------------
async def test_require_thread_rehydrates_after_restart(tmp_path):
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k1 = ServerKernel(store=store, archive=archive)
    tc = await k1.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]

    # New kernel (simulated process restart) with empty in-memory threads.
    k2 = ServerKernel(store=store, archive=archive)
    assert tid not in k2.threads
    st = k2._require_thread(tid)  # must rehydrate, not raise
    assert st.thread_id == tid
    assert tid in k2.threads
    # And it is usable.
    snap = await k2.handle_rpc("thread.attach", {"thread_id": tid})
    assert snap["thread_id"] == tid


# --------------------------------------------------------------------------
# Bug #6 — user-pref pwsh gets -Command
# --------------------------------------------------------------------------
def test_user_pref_pwsh_includes_command(monkeypatch):
    import tobi_harness.sandbox.shell_resolver as sr

    monkeypatch.setattr(sr, "platform", "win32", raising=False)
    # Force the pwsh executable to "exist".
    monkeypatch.setattr("pathlib.Path.exists", lambda self: True)
    # Force resolution to return a pwsh.exe path.
    monkeypatch.setattr(
        sr.shutil, "which", lambda name: "C:/pwsh/pwsh.exe" if "pwsh" in name else None
    )
    spec = resolve_shell(user_pref="C:/pwsh/pwsh.exe")
    assert spec is not None
    assert spec.kind == "pwsh"
    assert "-Command" in spec.argv_prefix, spec.argv_prefix
    # And the fully-composed argv carries -Command before the payload.
    argv = spec.wrap("echo hi")
    assert "-Command" in argv, argv


# --------------------------------------------------------------------------
# Bug #7a — llm hooks fire; tool dispatch uses the shared hook registry
# --------------------------------------------------------------------------
async def test_llm_hooks_and_tool_hooks_fire(tmp_path):
    seen = {"before": 0, "after": 0, "tool": 0}

    async def before(req):
        seen["before"] += 1
        return req

    async def after(resp):
        seen["after"] += 1
        return resp

    def tool_hook(args, thread, turn, name):
        seen["tool"] += 1
        return args

    async def runner(**kw):
        return {"assistant_text": "hi", "tool_calls": [], "usage": {"prompt_tokens": 4}}

    k = _kernel(tmp_path, agent_runner=runner)
    k.hook_registry.add("llm/before-request", before)
    k.hook_registry.add("llm/after-response", after)
    k.hook_registry.add("tools/pre-execute", tool_hook)

    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]
    await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "go"})
    import asyncio

    for _ in range(50):
        await asyncio.sleep(0.02)
        st = k._require_thread(tid)
        if st.active_task is None or st.active_task.done():
            break
    assert seen["before"] == 1, seen
    assert seen["after"] == 1, seen


async def test_tool_dispatch_uses_shared_hook_registry(tmp_path):
    calls = {"n": 0}

    def tool_hook(args, thread, turn, name):
        calls["n"] += 1
        return args

    k = _kernel(tmp_path)
    k.hook_registry.add("tools/pre-execute", tool_hook)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    st = k._require_thread(tc["thread_id"])
    # The per-thread registry must share the kernel's hook registry.
    assert st.registry.hook.registry is k.hook_registry


# --------------------------------------------------------------------------
# Bug #7c — /cost and context.inspect must NOT reset the cache-TTL clock
# --------------------------------------------------------------------------
async def test_cost_and_inspect_do_not_reset_ttl(tmp_path):
    k = _kernel(tmp_path)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]
    st = k._require_thread(tid)
    st.cost_model.last_llm_call_ts = 1000.0

    await k.handle_rpc("command.execute", {"thread_id": tid, "command": "cost"})
    assert st.cost_model.last_llm_call_ts == 1000.0, "cost reset TTL clock"

    await k.handle_rpc("context.inspect", {"thread_id": tid})
    assert st.cost_model.last_llm_call_ts == 1000.0, "inspect reset TTL clock"


async def test_inspect_uses_latest_usage_without_double_counting(tmp_path):
    from tobi_core.types import TokenUsage

    k = _kernel(tmp_path)
    tc = await k.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "model": "claude-sonnet-4-5"},
    )
    tid = tc["thread_id"]
    st = k._require_thread(tid)

    # Simulate one real LLM call with real token counts.
    turn_usage = TokenUsage(
        prompt_tokens=10_000,
        cached_tokens=8_000,
        uncached_tokens=2_000,
        completion_tokens=500,
    )
    real_tel = k._build_telemetry(st, turn_usage, record_llm_call=True)
    sess_after_turn = real_tel["cost"]["session_cost_usd"]
    saved_after_turn = real_tel["cost"]["cache_saved_usd"]
    assert sess_after_turn > 0

    # Read-only inspect / /cost must report latest prompt/cached/active tokens without
    # re-accumulating session_cost_usd or cache_saved_usd.
    ins = await k.handle_rpc("context.inspect", {"thread_id": tid})
    tel = ins["telemetry"]
    assert tel["prompt_tokens"] == 10_000
    assert tel["cached_tokens"] == 8_000
    assert tel["est_active_tokens"] == 10_000
    assert tel["cost"]["session_cost_usd"] == sess_after_turn
    assert tel["cost"]["cache_saved_usd"] == saved_after_turn

    cost_cmd = await k.handle_rpc("command.execute", {"thread_id": tid, "command": "cost"})
    assert cost_cmd["telemetry"]["prompt_tokens"] == 10_000
    assert cost_cmd["telemetry"]["cost"]["session_cost_usd"] == sess_after_turn


async def test_app_server_exposes_async_serve_entrypoint(monkeypatch, tmp_path):
    import tobi_harness.app_server as app_server
    import tobi_harness.app_server.__main__ as app_server_main

    serve_fn = getattr(app_server, "serve", None)
    assert callable(serve_fn)

    captured: dict = {}
    sentinel_kernel = object()

    def fake_build_kernel(*, workspace_root=None):
        captured["workspace_root"] = workspace_root
        return sentinel_kernel

    async def fake_run_http(kernel, host, port, version):
        captured["kernel"] = kernel
        captured["host"] = host
        captured["port"] = port
        captured["version"] = version

    monkeypatch.setattr(app_server_main, "build_kernel", fake_build_kernel)
    monkeypatch.setattr(app_server_main, "_run_http", fake_run_http)
    monkeypatch.setenv("TOBI_WORKSPACE_ROOT", str(tmp_path))

    await serve_fn(host="127.0.0.1", port=8765)
    assert captured == {
        "workspace_root": str(tmp_path),
        "kernel": sentinel_kernel,
        "host": "127.0.0.1",
        "port": 8765,
        "version": "0.1.0",
    }
