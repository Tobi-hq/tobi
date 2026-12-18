"""Regression tests for R2-Batch 2:
- R2-P1-5: `/compact` persists `horizon_step` to SQLite & `_rehydrate_thread` restores
           folded segments (`summary`, `folded=True`, `horizon_step`) from `folded_segment` events.
- R2-P1-6: `thread.configure` re-resolves `provider_protocol` on model change, consults
           `plugin_host.get_provider_meta` for plugin providers, updates `profile` on provider
           switch, and syncs `cost_model._rates.billing_mode` on `billing_mode` change.
- R2-P2-6: `_rpc_context_fold` computes `before_tokens`/`after_tokens` on the same
           `engine._active_tokens()` basis and preserves `st.last_usage` (`cached_tokens` /
           `kv_hit_rate`) instead of wiping it to empty `TokenUsage()`.
- R2-P3-1: `_segment_dict` filters `archived_steps` to steps that actually have archive files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tobi_core.types import ContextSegment, TokenUsage, TurnMeta

from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _make_kernel(tmp_path: Path) -> ServerKernel:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return ServerKernel(
        store=SessionStore(tmp_path / "tobi.sqlite"),
        archive=ArchiveStore(tmp_path / "home"),
        workspace_root=str(ws),
    )


# ---------------------------------------------------------------------------
# R2-P1-5: Compaction persistence & rehydration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_fold_persists_horizon_and_rehydrates_folded_segments(
    tmp_path: Path,
) -> None:
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc("thread.create", {"bare": True})
        tid = res["thread_id"]
        st = kernel.threads[tid]

        # Simulate 3 completed turns recorded in the event log + engine ledger.
        for step in (1, 2, 3):
            turn_id = f"trn_{step}"
            prompt = f"User prompt for step {step} " + ("alpha " * 30)
            reply = f"Assistant reply for step {step} " + ("beta " * 30)
            kernel._emit(tid, "turn.started", {"turn_id": turn_id, "step": step, "prompt": prompt})
            kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": f"itm_msg_{step}",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": reply,
                },
            )
            st.engine.append_turn(
                {
                    "messages": [
                        {"role": "user", "content": prompt},
                        {"role": "assistant", "content": reply},
                    ]
                },
                TurnMeta(step=step, raw_chars=len(prompt) + len(reply), ok=True),
            )
        st.turn_index = 3
        st.engine.config.keep_recent_turns = 1
        st.engine.config.max_segment_steps = 2
        st.engine._resegment()

        # Use deterministic summarize_fn so we can assert exact summary text after restart.
        st.engine.summarize_fn = lambda _msgs, _max_tok, _timeout: (
            "Compacted summary of steps 1-2",
            {"prompt_tokens": 200, "cached_tokens": 100, "completion_tokens": 20},
        )

        fold_res = await kernel.handle_rpc("context.fold", {"thread_id": tid})
        assert fold_res["action"] == "COMPACT"
        assert fold_res["horizon_step"] == 2

        # R2-P1-5(a): horizon_step must be persisted to SQLite.
        row = kernel.store.get_thread(tid)
        assert row is not None
        assert row["horizon_step"] == 2

        # Add a post-fold turn (step 4) so we verify mixed folded + unfolded replay.
        kernel._emit(
            tid,
            "turn.started",
            {"turn_id": "trn_4", "step": 4, "prompt": "Post-fold question"},
        )
        kernel._emit(
            tid,
            "item.completed",
            {
                "turn_id": "trn_4",
                "item_id": "itm_msg_4",
                "kind": "assistant_message",
                "status": "completed",
                "text": "Post-fold answer",
            },
        )

        # Simulate server restart with a fresh kernel backed by the same SQLite DB.
        await kernel.aclose()
        kernel2 = _make_kernel(tmp_path)
        try:
            rehydrated = kernel2._require_thread(tid)
            assert rehydrated.engine.horizon_step == 2
            segs = rehydrated.engine.segments()
            folded_segs = [s for s in segs if s.folded]
            unfolded_segs = [s for s in segs if not s.folded]
            assert len(folded_segs) == 1
            assert folded_segs[0].start_step == 1
            assert folded_segs[0].end_step == 2
            assert folded_segs[0].summary == "Compacted summary of steps 1-2"
            assert len(unfolded_segs) >= 1
            assert all(s.start_step >= 3 for s in unfolded_segs)

            rendered = rehydrated.engine.render()
            # Folded summary is rendered; raw text of compacted turns 1 & 2 is NOT re-emitted.
            assert any(
                "Compacted summary of steps 1-2" in str(m.get("content", "")) for m in rendered
            )
            assert not any("User prompt for step 1" in str(m.get("content", "")) for m in rendered)
            assert not any("User prompt for step 2" in str(m.get("content", "")) for m in rendered)
            # Unfolded turns 3 & 4 are preserved verbatim.
            assert any("User prompt for step 3" in str(m.get("content", "")) for m in rendered)
            assert any("Post-fold question" in str(m.get("content", "")) for m in rendered)
            assert any("Post-fold answer" in str(m.get("content", "")) for m in rendered)
        finally:
            await kernel2.aclose()
    finally:
        await kernel.aclose()


@pytest.mark.asyncio
async def test_rehydrate_multiple_folds_and_rollback_pruning(tmp_path: Path) -> None:
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc("thread.create", {"bare": True})
        tid = res["thread_id"]

        for step in (1, 2, 3, 4):
            kernel._emit(
                tid,
                "turn.started",
                {"turn_id": f"trn_{step}", "step": step, "prompt": f"Prompt {step}"},
            )
            kernel._emit(
                tid,
                "item.completed",
                {
                    "turn_id": f"trn_{step}",
                    "item_id": f"itm_{step}",
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": f"Reply {step}",
                },
            )
        # Emit two folded segments: [1..2] and [3..4]
        kernel._emit(
            tid,
            "item.completed",
            {
                "turn_id": None,
                "item_id": "itm_fold_1",
                "kind": "folded_segment",
                "status": "completed",
                "segment": {
                    "segment_id": "seg_01",
                    "goal": "First phase",
                    "status": "done",
                    "folded": True,
                    "summary": "Summary phase 1",
                    "start_step": 1,
                    "end_step": 2,
                    "pinned": False,
                    "summary_tokens": 5,
                },
            },
        )
        kernel._emit(
            tid,
            "item.completed",
            {
                "turn_id": None,
                "item_id": "itm_fold_2",
                "kind": "folded_segment",
                "status": "completed",
                "segment": {
                    "segment_id": "seg_02",
                    "goal": "Second phase",
                    "status": "done",
                    "folded": True,
                    "summary": "Summary phase 2",
                    "start_step": 3,
                    "end_step": 4,
                    "pinned": False,
                    "summary_tokens": 5,
                },
            },
        )
        # Roll back to trn_3: fold [3..4] should be pruned, fold [1..2] kept.
        kernel._emit(tid, "thread.rolled_back", {"target_turn_id": "trn_3"})

        kernel.threads.pop(tid, None)
        st = kernel._require_thread(tid)
        segs = st.engine.segments()
        assert len(segs) == 1
        assert segs[0].folded is True
        assert segs[0].summary == "Summary phase 1"
        assert segs[0].goal == "First phase"
        assert st.engine.horizon_step == 2
        rendered = st.engine.render()
        assert any("Summary phase 1" in str(m.get("content", "")) for m in rendered)
        assert not any("Summary phase 2" in str(m.get("content", "")) for m in rendered)
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# R2-P1-6: Mid-thread model/provider switch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_thread_configure_model_switch_reresolves_protocol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc(
            "thread.create",
            {"bare": True, "model": "claude-sonnet-4-5", "provider_protocol": "anthropic_messages"},
        )
        tid = res["thread_id"]
        st = kernel.threads[tid]
        assert st.provider_protocol == "anthropic_messages"

        # Switching to gpt-5 without explicit provider_protocol must re-resolve to openai_responses.
        cfg = await kernel.handle_rpc("thread.configure", {"thread_id": tid, "model": "gpt-5"})
        assert cfg["model"] == "gpt-5"
        assert cfg["provider_protocol"] == "openai_responses"
        assert st.provider_protocol == "openai_responses"
        assert kernel.store.get_thread(tid)["provider_protocol"] == "openai_responses"

        # Switching to gemini-2.5-pro must re-resolve to gemini.
        cfg2 = await kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "model": "gemini-2.5-pro"}
        )
        assert cfg2["provider_protocol"] == "gemini"
        assert st.provider_protocol == "gemini"
    finally:
        await kernel.aclose()


@pytest.mark.asyncio
async def test_thread_configure_gateway_model_switch_reresolves_protocol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc(
            "thread.create",
            {"bare": True, "provider": "opencode-go", "model": "claude-sonnet-4-5"},
        )
        tid = res["thread_id"]
        st = kernel.threads[tid]
        assert st.provider == "opencode-go"
        assert st.provider_protocol == "anthropic_messages"

        # Switching model on opencode-go gateway from claude to gpt-5 must update protocol.
        cfg = await kernel.handle_rpc("thread.configure", {"thread_id": tid, "model": "gpt-5"})
        assert cfg["provider_protocol"] == "openai_responses"
        assert st.provider_protocol == "openai_responses"
    finally:
        await kernel.aclose()


@pytest.mark.asyncio
async def test_thread_configure_plugin_provider_updates_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc(
            "thread.create",
            {"bare": True, "provider": "anthropic", "model": "claude-sonnet-4-5"},
        )
        tid = res["thread_id"]
        st = kernel.threads[tid]

        fake_meta: dict[str, Any] = {
            "provider": "acme-sub",
            "mode": "custom_transport",
            "protocol_id": "acme_custom_v1",
            "default_model": "acme-coder-2",
            "billing_mode": "subscription",
            "profile": "midtier-fast",
        }
        monkeypatch.setattr(
            kernel.plugin_host,
            "get_provider_meta",
            lambda name: fake_meta if name == "acme-sub" else None,
        )

        cfg = await kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "provider": "acme-sub"}
        )
        assert cfg["provider"] == "acme-sub"
        assert cfg["model"] == "acme-coder-2"
        assert cfg["provider_protocol"] == "acme_custom_v1"
        assert cfg["profile"] == "midtier-fast"
        assert st.billing_mode == "subscription"
        assert st.cost_model.billing_mode == "subscription"
        assert st.cost_model._rates.billing_mode == "subscription"
    finally:
        await kernel.aclose()


@pytest.mark.asyncio
async def test_thread_configure_provider_profile_and_billing_mode_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc(
            "thread.create",
            {"bare": True, "provider": "anthropic", "model": "claude-sonnet-4-5"},
        )
        tid = res["thread_id"]
        st = kernel.threads[tid]
        assert st.profile_name == "frontier-cloud"
        assert st.billing_mode == "pay_as_you_go"
        assert st.cost_model._rates.billing_mode == "pay_as_you_go"

        # Switch to local-vllm -> profile updates to local-vllm, billing_mode to self_hosted
        cfg_local = await kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "provider": "local-vllm"}
        )
        assert cfg_local["profile"] == "local-vllm"
        assert st.profile_name == "local-vllm"
        assert st.billing_mode == "self_hosted"
        assert st.cost_model._rates.billing_mode == "self_hosted"
        assert kernel.store.get_thread(tid)["profile"] == "local-vllm"

        # Switch to deepseek -> profile updates to midtier-fast
        cfg_ds = await kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "provider": "deepseek"}
        )
        assert cfg_ds["profile"] == "midtier-fast"
        assert st.profile_name == "midtier-fast"
        assert st.billing_mode == "pay_as_you_go"
        assert st.cost_model._rates.billing_mode == "pay_as_you_go"

        # Explicit billing_mode update must sync cost_model._rates.billing_mode
        await kernel.handle_rpc(
            "thread.configure", {"thread_id": tid, "billing_mode": "subscription"}
        )
        assert st.billing_mode == "subscription"
        assert st.cost_model.billing_mode == "subscription"
        assert st.cost_model._rates.billing_mode == "subscription"
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# R2-P2-6: `/compact` telemetry math & `st.last_usage` preservation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_fold_same_basis_tokens_and_preserves_last_usage(tmp_path: Path) -> None:
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc("thread.create", {"bare": True})
        tid = res["thread_id"]
        st = kernel.threads[tid]

        # Populate two segments of ~400 chars (~100 tokens) each.
        for step in (1, 2):
            body = f"Step {step} content: " + ("word " * 80)
            st.engine.append_turn(
                {"messages": [{"role": "user", "content": body}]},
                TurnMeta(step=step, raw_chars=len(body), ok=True),
            )
        st.engine.config.keep_recent_turns = 1
        st.engine.config.max_segment_steps = 1
        st.engine._resegment()
        st.engine.summarize_fn = lambda _msgs, _max_tok, _timeout: ("Short summary.", {})

        # Simulate a prior LLM turn whose prompt_tokens includes a huge 50k static prefix + tools.
        st.last_usage = TokenUsage(
            prompt_tokens=50_000,
            cached_tokens=40_000,
            uncached_tokens=10_000,
            completion_tokens=500,
        )

        expected_before = st.engine._active_tokens()
        assert expected_before < 1_000

        fold_res = await kernel.handle_rpc("context.fold", {"thread_id": tid})
        assert fold_res["action"] == "COMPACT"
        # Same-basis calculation: NOT inflated by the 50k static prefix + tool schemas.
        assert fold_res["before_tokens"] == expected_before
        assert fold_res["after_tokens"] == st.engine._active_tokens()
        assert fold_res["saved_tokens"] == max(0, expected_before - fold_res["after_tokens"])
        assert fold_res["saved_tokens"] < expected_before

        # st.last_usage must NOT be wiped to empty TokenUsage().
        assert st.last_usage.prompt_tokens == 50_000
        assert st.last_usage.cached_tokens == 40_000
        tel = fold_res["telemetry"]
        assert tel["prompt_tokens"] == 50_000
        assert tel["cached_tokens"] == 40_000
        assert tel["kv_hit_rate"] == pytest.approx(0.8, abs=1e-4)
        # Telemetry's est_active_tokens reflects the newly compacted engine active tokens.
        assert tel["est_active_tokens"] == fold_res["after_tokens"]
    finally:
        await kernel.aclose()


# ---------------------------------------------------------------------------
# R2-P3-1: `archived_steps` filters to existing archive files
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_segment_dict_filters_archived_steps_to_existing_files(tmp_path: Path) -> None:
    kernel = _make_kernel(tmp_path)
    try:
        res = await kernel.handle_rpc("thread.create", {"bare": True})
        tid = res["thread_id"]
        st = kernel.threads[tid]

        # Only steps 2 and 4 have tool outputs archived; steps 1, 3, 5 are text-only / skipped.
        kernel.archive.archive_step(
            tid, TurnMeta(step=2, tool_name="read_file", ok=True), "file contents"
        )
        kernel.archive.archive_step(
            tid, TurnMeta(step=4, tool_name="run_shell", ok=True), "command output"
        )

        seg = ContextSegment(
            id="seg_01",
            start_step=1,
            end_step=5,
            goal="Inspect repo",
            summary="Read files and ran tests",
            folded=True,
        )
        seg_dict = kernel._segment_dict(st, seg)
        assert seg_dict["archived_steps"] == [2, 4]

        # Synthetic fork summary at step 0 has no archive file -> empty list.
        fork_seg = ContextSegment(
            id="seg_fork_summary",
            start_step=0,
            end_step=0,
            goal="Fork summary",
            summary="Summary",
            folded=True,
        )
        assert kernel._segment_dict(st, fork_seg)["archived_steps"] == []
    finally:
        await kernel.aclose()
