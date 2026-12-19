"""Thread snapshot, telemetry, segment, rehydration, and Git checkpoint builders."""

from __future__ import annotations

import time
from typing import Any

from tobi_core.types import TokenUsage, TurnMeta

from ..errors import thread_not_found
from .approval_rules import normalize_approval_policy
from .state import ThreadState


class KernelBuildersMixin:
    """Telemetry, segment, snapshot, thread rehydration, and checkpoint helpers."""

    # =====================================================================
    # Builders
    # =====================================================================
    def _build_telemetry(
        self,
        st: ThreadState,
        usage: TokenUsage,
        *,
        record_llm_call: bool = False,
        output_tps: float | None = None,
        generation_ms: int | None = None,
        ttft_ms: int | None = None,
        use_engine_active: bool = False,
    ) -> dict[str, Any]:
        cost_model = st.cost_model
        now = time.time()
        # Only a real LLM turn refreshes the cache-TTL timer and accumulates
        # turn/session USD spend. Read-only snapshot callers (/cost, /context,
        # context.inspect) must NOT reset the TTL clock or double-count spend.
        if record_llm_call:
            cost_model.record_llm_call(now)
            turn_cost = cost_model.turn_cost(usage)
            cost_model.savings(usage)
            st.last_usage = usage
            st.last_turn_cost_usd = turn_cost
            st.last_output_tps = output_tps
            st.last_generation_ms = generation_ms
            st.last_ttft_ms = ttft_ms
            st.automation_total_tokens += usage.prompt_tokens + usage.completion_tokens
            st.automation_llm_turns += 1
            if st.run_id and self.automations is not None:
                viol_status, viol_reason = self.automations.check_run_guardrails(
                    st.run_id,
                    cost_usd=None
                    if cost_model.pricing_source == "estimated_ratio"
                    else cost_model.session_cost_usd,
                    pricing_source=cost_model.pricing_source,
                    total_tokens=st.automation_total_tokens,
                    turns_used=st.automation_llm_turns,
                )
                if viol_status is not None and st.automation_guardrail_status is None:
                    st.automation_guardrail_status = viol_status
                    st.automation_guardrail_reason = viol_reason
        else:
            if (
                usage.prompt_tokens == 0
                and usage.completion_tokens == 0
                and usage.cached_tokens == 0
            ):
                usage = st.last_usage
            turn_cost = (
                None
                if cost_model.pricing_source == "estimated_ratio"
                else (st.last_turn_cost_usd if st.last_turn_cost_usd is not None else 0.0)
            )
            if output_tps is None:
                output_tps = st.last_output_tps
            if generation_ms is None:
                generation_ms = st.last_generation_ms
            if ttft_ms is None:
                ttft_ms = st.last_ttft_ms
        rates = cost_model.rates()
        prompt = usage.prompt_tokens or 1
        kv = usage.cached_tokens / prompt if usage.prompt_tokens else 0.0
        est_active = (
            st.engine._active_tokens()
            if use_engine_active
            else (usage.prompt_tokens or st.engine._active_tokens())
        )
        cliff = cost_model.long_context_cliff(est_active)
        is_estimated = cost_model.pricing_source == "estimated_ratio"
        cost_dict = {
            "pricing_source": cost_model.pricing_source,
            "billing_mode": cost_model.billing_mode,
            "turn_cost_usd": None if is_estimated else turn_cost,
            "session_cost_usd": None if is_estimated else cost_model.session_cost_usd,
            "cache_saved_usd": None if is_estimated else cost_model.cache_saved_usd,
            "long_context_cliff": cliff.model_dump() if hasattr(cliff, "model_dump") else cliff,
        }
        ttl_dict = {
            "cache_ttl_s": rates.cache_ttl_s,
            "seconds_remaining": cost_model.seconds_remaining(now),
            "ttl_expired": cost_model.ttl_expired(now),
        }
        ct = st.engine.compaction_totals
        compaction_totals_dict = {
            "compaction_calls": int(ct.get("compaction_calls", 0)),
            "prompt_tokens": int(ct.get("prompt_tokens", 0)),
            "cached_tokens": int(ct.get("cached_tokens", 0)),
            "completion_tokens": int(ct.get("completion_tokens", 0)),
        }
        return {
            "source": "main",
            "model": st.model,
            "profile": st.profile_name,
            "prompt_tokens": usage.prompt_tokens,
            "cached_tokens": usage.cached_tokens,
            "uncached_tokens": usage.uncached_tokens,
            "cache_write_tokens": usage.cache_write_tokens,
            "output_tokens": usage.completion_tokens,
            "output_tps": output_tps,
            "generation_ms": generation_ms,
            "ttft_ms": ttft_ms,
            "kv_hit_rate": round(kv, 4),
            "horizon_step": st.engine.horizon_step,
            "est_active_tokens": est_active,
            "context_budget": st.engine.config.context_budget,
            "cost": cost_dict,
            "cache_ttl": ttl_dict,
            "compaction_totals": compaction_totals_dict,
        }

    def _segment_dict(self, st: ThreadState, seg: Any) -> dict[str, Any]:
        archive = getattr(self, "archive", None)
        archived_steps = [
            step
            for step in range(seg.start_step, seg.end_step + 1)
            if archive is not None and archive.has_step(st.thread_id, step)
        ]
        return {
            "segment_id": seg.id,
            "goal": seg.goal,
            "status": seg.status,
            "folded": bool(getattr(seg, "folded", False)),
            "summary": seg.summary,
            "start_step": seg.start_step,
            "end_step": seg.end_step,
            "archived_steps": archived_steps,
            "pinned": seg.pinned,
            "raw_tokens": seg.raw_tokens,
            "summary_tokens": seg.summary_tokens,
        }

    def _thread_snapshot(self, st: ThreadState) -> dict[str, Any]:
        subagent_meta = None
        if st.parent_thread_id and hasattr(self, "subagent_manager"):
            subagent_meta = self.subagent_manager.get_meta_for_child_thread(st.thread_id)
        return {
            "thread_id": st.thread_id,
            "parent_thread_id": st.parent_thread_id,
            "subagent_meta": subagent_meta,
            "workspace_root": st.workspace_root,
            "project_id": st.project_id,
            "additional_roots": list(st.additional_roots),
            "title": st.title,
            "provider": st.provider,
            "model": st.model,
            "provider_protocol": st.provider_protocol,
            "profile": st.profile_name,
            "billing_mode": st.billing_mode,
            "sandbox_backend": st.sandbox_backend,
            "sandbox_policy": st.sandbox_policy,
            "approval_policy": st.approval_policy,
            "frozen_toolset_digest": st.frozen_toolset_digest,
            "horizon_step": st.engine.horizon_step,
            "head_seq": self.store.head_seq(st.thread_id),
            "active_turn_id": st.active_turn_id,
            "pending_approvals": self.store.list_pending_approvals(st.thread_id),
            "plan_mode": st.plan_mode,
            "goal_mode": bool(getattr(st, "goal_mode", False)),
            "llm_auto_approve": bool(getattr(st, "llm_auto_approve", False)),
            "reasoning_effort": st.reasoning_effort,
            "plan_goal": st.plan_goal,
            "plan_steps": list(st.plan_steps),
            "pending_plan_approval": st.pending_plan_approval,
            "pending_question": st.pending_question,
            "pending_secret_prompt": st.pending_secret_prompt,
        }

    def _meta_from_turn_row(self, t: dict[str, Any]) -> TurnMeta:
        return TurnMeta(step=int(t.get("seq_start", 0) or 0), raw_chars=len(t.get("prompt") or ""))

    def _require_thread(self, thread_id: str) -> ThreadState:
        st = self.threads.get(thread_id)
        if st is None:
            # Rehydrate from disk after a server restart so `tobi -c` / `tobi -r`
            # (and remote clients) can resume persisted threads.
            row = self.store.get_thread(thread_id)
            if row is None:
                raise thread_not_found(thread_id)
            st = self._rehydrate_thread(row)
            self.threads[thread_id] = st
        return st

    def _rehydrate_thread(self, row: dict[str, Any]) -> ThreadState:
        """Rebuild an in-memory ThreadState from a persisted thread row.

        The canonical event log in SQLite is the source of truth; we reconstruct
        the ledger/segments by replaying turn events into a fresh ContextEngine so
        ``horizon_step`` and rendered prefix stay consistent with the persisted
        history (FKV-prefix stability preserved: we replay, never rewrite).
        """
        proj_id = row.get("project_id")
        ro_roots: list[str] = []
        if proj_id:
            proj = self.store.get_project(proj_id)
            if proj is not None:
                ro_roots = [f["path"] for f in (proj.get("folders") or []) if f.get("readonly")]
        parent_tid = row.get("parent_thread_id")
        subagent_run_id: str | None = None
        allow_subagent_tool = True
        allowed_tools: list[str] | None = None
        extra_core_tools: list[Any] | None = None
        if parent_tid and hasattr(self, "subagent_manager"):
            run_row = self.store.get_subagent_run_by_child_thread(row["thread_id"])
            if run_row is not None:
                subagent_run_id = str(run_row["run_id"])
                allow_subagent_tool = False
                allowed_tools = list(run_row.get("allowed_tools") or [])
                handle = str(run_row.get("name") or run_row.get("role") or "subagent")
                extra_core_tools = self.subagent_manager.build_board_tools(
                    parent_thread_id=str(parent_tid),
                    sender_name=handle,
                    child_thread_id=row["thread_id"],
                )
        try:
            events = self.store.events_since(row["thread_id"], 0)
        except Exception:  # noqa: BLE001
            events = []

        sb_backend = str(row.get("sandbox_backend") or "").strip() or "local-os"
        sb_config = (
            row.get("sandbox_config") if isinstance(row.get("sandbox_config"), dict) else None
        )
        if sb_backend == "local-os":
            # Backfill legacy persisted threads created before sandbox_backend column existed.
            inferred_sb: str | None = None
            for ev in events:
                if ev.get("event") in ("thread.created", "thread.reloaded"):
                    pl = ev.get("payload") or {}
                    cand = str(pl.get("sandbox_backend") or "").strip()
                    if cand and cand != "local-os":
                        inferred_sb = cand
                        break
            if inferred_sb is None:
                import re

                prefix_txt = str(row.get("static_prefix") or "")
                m_sb = re.search(
                    r"(?:Sandbox backend|sandbox_backend)\s*[:=]\s*`?([a-zA-Z0-9._-]+)`?",
                    prefix_txt,
                )
                if m_sb and m_sb.group(1) != "local-os":
                    inferred_sb = m_sb.group(1)
            if inferred_sb:
                sb_backend = inferred_sb
                try:
                    self.store.update_thread(
                        row["thread_id"],
                        sandbox_backend=sb_backend,
                        updated_at=row.get("updated_at"),
                    )
                except Exception:  # noqa: BLE001
                    pass

        st = self._new_thread_state(
            thread_id=row["thread_id"],
            workspace_root=row.get("workspace_root") or self.default_workspace,
            title=row.get("title"),
            provider=row.get("provider"),
            model=row.get("model"),
            provider_protocol=row.get("provider_protocol"),
            profile_name=row.get("profile"),
            billing_mode=row.get("billing_mode"),
            sandbox_policy=row.get("sandbox_policy"),
            approval_policy=normalize_approval_policy(row.get("approval_policy")),
            frozen_toolset_digest=row.get("frozen_toolset_digest"),
            static_prefix=row.get("static_prefix"),
            project_id=proj_id,
            additional_roots=list(row.get("additional_roots") or []),
            readonly_roots=ro_roots,
            parent_thread_id=parent_tid,
            subagent_run_id=subagent_run_id,
            sandbox_backend=sb_backend,
            sandbox_config=sb_config,
            extra_core_tools=extra_core_tools,
            allow_subagent_tool=allow_subagent_tool,
            allowed_tools=allowed_tools,
            reasoning_effort=row.get("reasoning_effort"),
            plan_mode=bool(row.get("plan_mode", False)),
            goal_mode=bool(row.get("goal_mode", False)),
            llm_auto_approve=bool(row.get("llm_auto_approve", False)),
        )
        # Replay persisted turn.started events (which carry prompt & step) or
        # fall back to store.list_turns() to rebuild the fold ledger, and
        # restore the persisted monotonic horizon_step.
        turns = self.store.list_turns(st.thread_id)
        if not st.title:
            for tr in turns:
                p = tr.get("prompt")
                if isinstance(p, str) and p.strip():
                    clean = " ".join(p.strip().split())
                    st.title = clean[:57] + "…" if len(clean) > 60 else clean
                    break
        st.turn_index = self._replay_events_into_engine(st.engine, events, turns)
        persisted_horizon = int(row.get("horizon_step") or 0)
        if persisted_horizon > st.engine.horizon_step:
            st.engine._horizon_step = persisted_horizon
            st.engine._rendered_cache = None
            st.engine._rendered_steps = None
        return st

    # =====================================================================
    # Git checkpoint (best-effort; tolerate non-git dirs)
    # =====================================================================
    # Git checkpoints (works in standard repos and Git worktrees)
    # =====================================================================
    def _capture_checkpoint(self, st: ThreadState, turn_id: str) -> str:
        """Snapshot the full working tree (staged + unstaged + untracked).

        Delegates to ``create_git_checkpoint`` which resolves ``--git-dir``
        (handling worktree ``.git`` files) and writes via a throwaway
        ``GIT_INDEX_FILE`` without mutating the user's real index or HEAD.
        """
        from ..sandbox.local_session import create_git_checkpoint

        return create_git_checkpoint(st.workspace_root, st.thread_id, turn_id)
