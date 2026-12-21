"""Thread continuation, history replay, fork, and reload handlers."""

from __future__ import annotations

import asyncio
import copy
import json
import time
from typing import Any

from tobi_core.compact.engine import CompactContextEngine
from tobi_core.cost import CloudApiCostModel
from tobi_core.types import TurnMeta

from ..errors import TURN_ALREADY_RUNNING, RpcError
from ..sandbox.launcher import SandboxLauncher
from ..tools.registry import ToolRegistry
from .state import ThreadState, _uid


class KernelThreadContinuationMixin:
    """Mixin handling thread history replay, continuation, fork, and plugin reload."""

    def _clone_engine_state(self, src: CompactContextEngine, dst: CompactContextEngine) -> None:
        dst._ledger = copy.deepcopy(src._ledger)
        dst._turn_metas = [m.model_copy(deep=True) for m in src._turn_metas]
        dst._turn_msg_counts = dict(src._turn_msg_counts)
        dst._raw_outputs = copy.deepcopy(src._raw_outputs)
        dst._segments = [s.model_copy(deep=True) for s in src._segments]
        dst._horizon_step = src._horizon_step
        dst._last_meta = src._last_meta.model_copy(deep=True) if src._last_meta else None
        dst.compaction_totals = dict(src.compaction_totals)
        dst._rendered_cache = None

    @staticmethod
    def _apply_folded_record(engine: CompactContextEngine, rec: dict[str, Any]) -> None:
        s_step = int(rec.get("start_step") or 0)
        e_step = int(rec.get("end_step") or 0)
        summary = rec.get("summary")
        summary_str = str(summary) if summary is not None else ""
        summary_tokens = int(rec.get("summary_tokens") or 0) or max(1, len(summary_str) // 4)
        goal = rec.get("goal")
        pinned = rec.get("pinned")
        matched = [
            seg
            for seg in engine._segments
            if not seg.folded and seg.start_step >= s_step and seg.end_step <= e_step
        ]
        if not matched:
            matched = [
                seg
                for seg in engine._segments
                if not seg.folded and seg.end_step >= s_step and seg.start_step <= e_step
            ]
        for idx, seg in enumerate(matched):
            seg.folded = True
            seg.summary = summary_str if idx == 0 else "Included in compacted summary above."
            seg.summary_tokens = summary_tokens if idx == 0 else max(1, len(seg.summary) // 4)
            if idx == 0 and isinstance(goal, str) and goal:
                seg.goal = goal
            if pinned is not None:
                seg.pinned = bool(pinned)
        if e_step > engine._horizon_step:
            engine._horizon_step = e_step
        engine._rendered_cache = None
        engine._rendered_steps = None

    def _replay_events_into_engine(
        self,
        engine: CompactContextEngine,
        events: list[dict[str, Any]],
        turns_fallback: list[dict[str, Any]],
    ) -> int:
        from tobi_core.types import ContextSegment

        buckets: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        folded_records: list[dict[str, Any]] = []
        max_step = 0
        had_rollback = False

        for ev in events:
            ev_name = ev.get("event")
            payload = ev.get("payload")
            if not isinstance(payload, dict):
                continue
            if ev_name == "thread.rolled_back":
                target_tid = str(payload.get("target_turn_id") or "")
                had_rollback = True
                if target_tid and target_tid in buckets:
                    rollback_step = int(buckets[target_tid]["step"])
                    pos = order.index(target_tid)
                    for dropped in order[pos:]:
                        buckets.pop(dropped, None)
                    del order[pos:]
                    folded_records = [
                        rec
                        for rec in folded_records
                        if int(rec.get("end_step") or 0) < rollback_step
                    ]
                continue
            if ev_name == "turn.started":
                tid = str(payload.get("turn_id") or "")
                step = int(payload.get("step") or 0) or (max_step + 1)
                max_step = max(max_step, step)
                prompt_text = str(payload.get("prompt") or "")
                bucket: dict[str, Any] = {
                    "step": step,
                    "messages": [{"role": "user", "content": prompt_text}] if prompt_text else [],
                    "tool_name": None,
                    "has_error": bool(payload.get("has_error", False)),
                    "is_edit": False,
                    "file_paths": [],
                }
                if tid:
                    buckets[tid] = bucket
                    order.append(tid)
            elif ev_name == "item.completed":
                raw = payload.get("item") if isinstance(payload.get("item"), dict) else payload
                if not isinstance(raw, dict):
                    continue
                kind = raw.get("kind")
                if kind == "folded_segment":
                    seg_data = raw.get("segment")
                    if isinstance(seg_data, dict):
                        folded_records.append(seg_data)
                    continue
                tid = str(raw.get("turn_id") or payload.get("turn_id") or "")
                bucket = buckets.get(tid) if tid else (buckets[order[-1]] if order else None)
                if bucket is None:
                    continue
                if kind == "assistant_message":
                    text = str(raw.get("text") or "")
                    reasoning = raw.get("reasoning")
                    if text or (isinstance(reasoning, str) and reasoning.strip()):
                        msg: dict[str, Any] = {"role": "assistant", "content": text}
                        if isinstance(reasoning, str) and reasoning.strip():
                            msg["reasoning_content"] = reasoning
                        bucket["messages"].append(msg)
                elif kind == "tool_call":
                    tname = str(raw.get("tool_name") or "tool")
                    args = raw.get("arguments") or raw.get("args") or {}
                    res_obj = raw.get("result")
                    res_dict = res_obj if isinstance(res_obj, dict) else {}
                    ok = raw.get("ok", res_dict.get("ok", True))
                    out_text = str(
                        raw.get("stdout")
                        or res_dict.get("output")
                        or raw.get("stderr")
                        or res_dict.get("error")
                        or ""
                    )
                    call_id = str(raw.get("item_id") or f"call_{len(bucket['messages'])}")
                    bucket["messages"].append(
                        {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": call_id,
                                    "type": "function",
                                    "function": {
                                        "name": tname,
                                        "arguments": json.dumps(args, ensure_ascii=False)
                                        if isinstance(args, dict)
                                        else str(args),
                                    },
                                }
                            ],
                        }
                    )
                    bucket["messages"].append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "name": tname,
                            "content": out_text,
                        }
                    )
                    bucket["tool_name"] = tname
                    if ok is False:
                        bucket["has_error"] = True
                    if res_dict.get("is_edit"):
                        bucket["is_edit"] = True
                    for fp in res_dict.get("file_paths") or []:
                        if isinstance(fp, str) and fp not in bucket["file_paths"]:
                            bucket["file_paths"].append(fp)

        by_range: dict[tuple[int, int], dict[str, Any]] = {}
        for rec in folded_records:
            s_step = int(rec.get("start_step") or 0)
            e_step = int(rec.get("end_step") or 0)
            by_range[(s_step, e_step)] = rec
        ordered_folds = sorted(
            by_range.values(),
            key=lambda r: (int(r.get("start_step") or 0), int(r.get("end_step") or 0)),
        )
        zero_folds = [
            r
            for r in ordered_folds
            if int(r.get("start_step") or 0) <= 0 and int(r.get("end_step") or 0) <= 0
        ]
        positive_folds = [r for r in ordered_folds if int(r.get("end_step") or 0) > 0]

        def _restore_fold_goals() -> None:
            for rec in positive_folds:
                goal = rec.get("goal")
                if not isinstance(goal, str) or not goal:
                    continue
                s_step = int(rec.get("start_step") or 0)
                e_step = int(rec.get("end_step") or 0)
                for seg in engine._segments:
                    if seg.folded and seg.start_step >= s_step and seg.end_step <= e_step:
                        seg.goal = goal
                        break
            for rec in zero_folds:
                seg_id = str(rec.get("segment_id") or "seg_fork_summary")
                if any(s.id == seg_id for s in engine._segments):
                    continue
                summary_str = str(rec.get("summary") or "")
                engine._segments.insert(
                    0,
                    ContextSegment(
                        id=seg_id,
                        start_step=0,
                        end_step=0,
                        goal=str(rec.get("goal") or ""),
                        summary=summary_str,
                        status=str(rec.get("status") or "done"),
                        folded=True,
                        pinned=bool(rec.get("pinned", False)),
                        summary_tokens=int(rec.get("summary_tokens") or 0)
                        or max(1, len(summary_str) // 4),
                    ),
                )
            if positive_folds or zero_folds:
                engine._rendered_cache = None
                engine._rendered_steps = None

        if order or had_rollback:
            fold_idx = 0
            for i, tid in enumerate(order):
                b = buckets[tid]
                msgs = b["messages"]
                raw_chars = sum(len(str(m.get("content") or "")) for m in msgs)
                meta = TurnMeta(
                    step=b["step"],
                    raw_chars=raw_chars,
                    tool_name=b["tool_name"],
                    has_error=b["has_error"],
                    is_edit=b["is_edit"],
                    file_paths=b["file_paths"],
                    ok=not b["has_error"],
                )
                engine.append_turn({"messages": msgs}, meta)
                next_step = buckets[order[i + 1]]["step"] if i + 1 < len(order) else None
                while fold_idx < len(positive_folds):
                    f_end = int(positive_folds[fold_idx].get("end_step") or 0)
                    if next_step is None or f_end < next_step:
                        self._apply_folded_record(engine, positive_folds[fold_idx])
                        fold_idx += 1
                    else:
                        break
            while fold_idx < len(positive_folds):
                self._apply_folded_record(engine, positive_folds[fold_idx])
                fold_idx += 1
            _restore_fold_goals()
            return max_step

        fold_idx = 0
        for idx, t in enumerate(turns_fallback, start=1):
            prompt_text = str(t.get("prompt") or "")
            meta = TurnMeta(
                step=idx,
                raw_chars=len(prompt_text),
                ok=t.get("status") != "failed",
            )
            engine.append_turn({"messages": [{"role": "user", "content": prompt_text}]}, meta)
            max_step = max(max_step, idx)
            next_step = idx + 1 if idx < len(turns_fallback) else None
            while fold_idx < len(positive_folds):
                f_end = int(positive_folds[fold_idx].get("end_step") or 0)
                if next_step is None or f_end < next_step:
                    self._apply_folded_record(engine, positive_folds[fold_idx])
                    fold_idx += 1
                else:
                    break
        while fold_idx < len(positive_folds):
            self._apply_folded_record(engine, positive_folds[fold_idx])
            fold_idx += 1
        _restore_fold_goals()
        return max_step

    def _clone_continuation_history(
        self,
        *,
        parent: ThreadState,
        new_id: str,
        target_workspace: str,
        title: str,
        digest: str,
        static_prefix: str,
        registry: ToolRegistry,
        sandbox_launcher: SandboxLauncher,
        sandbox_session: Any,
        turns: list[dict[str, Any]],
        is_partial: bool = False,
    ) -> tuple[ThreadState, int]:
        """Copy canonical history, compaction state, and archives into a new ThreadState."""
        parent_id = parent.thread_id
        cost_model = CloudApiCostModel(
            resolver=self.pricing_resolver, model=parent.model, billing_mode=parent.billing_mode
        )
        from ..providers import make_transport, resolve_provider_config
        from ..providers.plugin_bridge import DeferredPluginTransport
        from ..providers.store import _VALID_PROTOCOLS
        from ..runtime import make_summarize_fn

        prov_cfg = resolve_provider_config(
            model=parent.model,
            protocol=parent.provider_protocol,
            provider=parent.provider,
            workspace_root=target_workspace,
        )
        plugin_mgr = getattr(self, "provider_plugins", None)
        is_plugin_owned = bool(
            plugin_mgr is not None
            and prov_cfg is not None
            and (
                prov_cfg.protocol not in _VALID_PROTOCOLS
                or (
                    prov_cfg.provider
                    and self.plugin_host.get_provider_meta(prov_cfg.provider) is not None
                )
            )
        )
        if is_plugin_owned and plugin_mgr is not None:
            summarize_fn = make_summarize_fn(
                transport=DeferredPluginTransport(
                    plugin_mgr,
                    model=parent.model,
                    protocol=parent.provider_protocol,
                    provider=parent.provider,
                    workspace_root=target_workspace,
                    thread_id=new_id,
                ),
                model=(prov_cfg.model if prov_cfg is not None else parent.model),
                system_prompt=static_prefix,
                tools=registry.schema(),
                cache_key=new_id,
            )
        elif prov_cfg is not None:
            summarize_fn = make_summarize_fn(
                transport=make_transport(prov_cfg),
                model=prov_cfg.model,
                system_prompt=static_prefix,
                tools=registry.schema(),
                cache_key=new_id,
            )
        elif plugin_mgr is not None and plugin_mgr.has_configured_provider_plugins(
            target_workspace
        ):
            summarize_fn = make_summarize_fn(
                transport=DeferredPluginTransport(
                    plugin_mgr,
                    model=parent.model,
                    protocol=parent.provider_protocol,
                    provider=parent.provider,
                    workspace_root=target_workspace,
                    thread_id=new_id,
                ),
                model=parent.model,
                system_prompt=static_prefix,
                tools=registry.schema(),
                cache_key=new_id,
            )
        else:
            summarize_fn = None
        engine = CompactContextEngine(
            config=self._config_for(
                parent.profile_name,
                model=parent.model,
                provider=parent.provider,
                workspace_root=target_workspace,
            ),
            cost_model=cost_model,
            summarize_fn=summarize_fn,
        )

        turn_id_map = {t["turn_id"]: _uid("turn") for t in turns}
        allowed_turn_ids = set(turn_id_map.keys())
        parent_events = self.store.events_since(parent_id, 0)

        cutoff_seq = 0
        if is_partial and turns:
            last_src_tid = turns[-1]["turn_id"]
            for ev in parent_events:
                pl = ev.get("payload")
                if not isinstance(pl, dict):
                    continue
                ev_tid = pl.get("turn_id") or (
                    pl["item"].get("turn_id") if isinstance(pl.get("item"), dict) else None
                )
                if ev_tid == last_src_tid:
                    cutoff_seq = max(cutoff_seq, int(ev.get("seq_id") or 0))
            if cutoff_seq == 0:
                cutoff_seq = int(turns[-1].get("seq_end") or 0)

        skip_events = {
            "item.delta",
            "item.started",
            "approval.requested",
            "approval.resolved",
            "thread.created",
            "thread.forked",
            "thread.reloaded",
            "thread.renamed",
            "thread.configured",
            "thread.rolled_back",
        }
        copied_events: list[dict[str, Any]] = []
        for ev in parent_events:
            if is_partial and cutoff_seq > 0 and int(ev.get("seq_id") or 0) > cutoff_seq:
                break
            ev_name = ev.get("event")
            if ev_name in skip_events:
                continue
            pl = ev.get("payload")
            if not isinstance(pl, dict):
                continue
            item_pl = pl.get("item") if isinstance(pl.get("item"), dict) else None
            ev_tid = pl.get("turn_id") or (item_pl.get("turn_id") if item_pl else None)
            if ev_tid and ev_tid not in allowed_turn_ids:
                continue
            new_pl = copy.deepcopy(pl)
            if ev_tid and ev_tid in turn_id_map:
                mapped_tid = turn_id_map[ev_tid]
                if "turn_id" in new_pl:
                    new_pl["turn_id"] = mapped_tid
                if isinstance(new_pl.get("item"), dict) and "turn_id" in new_pl["item"]:
                    new_pl["item"]["turn_id"] = mapped_tid
            if "thread_id" in new_pl:
                new_pl["thread_id"] = new_id
            copied_events.append(
                {
                    "event": ev_name,
                    "payload": new_pl,
                    "timestamp": ev.get("timestamp"),
                    "_mapped_turn_id": turn_id_map.get(ev_tid) if ev_tid else None,
                }
            )

        if not is_partial and len(parent.engine.ledger) > 0:
            self._clone_engine_state(parent.engine, engine)
            cont_turn_index = max(parent.turn_index, len(turns))
            horizon = parent.engine.horizon_step
        else:
            cont_turn_index = self._replay_events_into_engine(engine, copied_events, turns)
            horizon = min(parent.engine.horizon_step, cont_turn_index)
            engine._horizon_step = horizon

        self.store.create_thread(
            {
                "thread_id": new_id,
                "workspace_root": target_workspace,
                "title": title,
                "provider": parent.provider,
                "model": parent.model,
                "provider_protocol": parent.provider_protocol,
                "profile": parent.profile_name,
                "billing_mode": parent.billing_mode,
                "sandbox_backend": parent.sandbox_backend,
                "sandbox_config": parent.sandbox_config,
                "sandbox_policy": parent.sandbox_policy,
                "approval_policy": parent.approval_policy,
                "frozen_toolset_digest": digest,
                "static_prefix": static_prefix,
                "horizon_step": horizon,
                "parent_thread_id": parent_id,
                "project_id": parent.project_id,
                "additional_roots": list(parent.additional_roots),
                "reasoning_effort": parent.reasoning_effort,
                "plan_mode": parent.plan_mode,
                "goal_mode": parent.goal_mode,
                "llm_auto_approve": parent.llm_auto_approve,
            }
        )

        seq_ranges: dict[str, list[int]] = {}
        for ev in copied_events:
            seq = self.store.append_event(
                new_id, ev["event"], ev["payload"], ts=ev.get("timestamp")
            )
            mtid = ev.get("_mapped_turn_id")
            if mtid:
                if mtid not in seq_ranges:
                    seq_ranges[mtid] = [seq, seq]
                else:
                    seq_ranges[mtid][1] = seq

        for t in turns:
            new_tid = turn_id_map[t["turn_id"]]
            status = t.get("status") or "completed"
            s_start, s_end = seq_ranges.get(new_tid, [0, 0])
            self.store.create_turn(
                {
                    "turn_id": new_tid,
                    "thread_id": new_id,
                    "status": status,
                    "checkpoint_ref": t.get("checkpoint_ref"),
                    "prompt": t.get("prompt"),
                    "seq_start": s_start,
                    "seq_end": s_end,
                }
            )
            self.store.finish_turn(new_tid, status, s_end)

        self.archive.copy_steps(parent_id, new_id, max_step=cont_turn_index if is_partial else None)

        new_state = ThreadState(
            thread_id=new_id,
            workspace_root=target_workspace,
            title=title,
            provider=parent.provider,
            model=parent.model,
            provider_protocol=parent.provider_protocol,
            profile_name=parent.profile_name,
            billing_mode=parent.billing_mode,
            sandbox_policy=parent.sandbox_policy,
            approval_policy=parent.approval_policy,
            frozen_toolset_digest=digest,
            static_prefix=static_prefix,
            registry=registry,
            engine=engine,
            cost_model=cost_model,
            sandbox=sandbox_launcher,
            sandbox_backend=parent.sandbox_backend,
            sandbox_config=(
                dict(parent.sandbox_config) if isinstance(parent.sandbox_config, dict) else None
            ),
            sandbox_session=sandbox_session,
            plugin_generation=(self.plugin_manager._generation, self._stable_generation),
            bare=parent.bare,
            append_system_prompt=parent.append_system_prompt,
            project_id=parent.project_id,
            additional_roots=list(parent.additional_roots),
            readonly_roots=list(parent.readonly_roots),
            turn_index=cont_turn_index,
            parent_thread_id=parent_id,
            allow_thread_tools=set(parent.allow_thread_tools),
            plan_mode=parent.plan_mode,
            goal_mode=parent.goal_mode,
            llm_auto_approve=parent.llm_auto_approve,
            non_interactive=parent.non_interactive,
            reasoning_effort=parent.reasoning_effort,
            plan_goal=parent.plan_goal,
            plan_steps=copy.deepcopy(parent.plan_steps),
        )
        self.threads[new_id] = new_state
        if hasattr(sandbox_session, "set_sync_update_callback"):
            sandbox_session.set_sync_update_callback(
                lambda st_dict, tid=new_id: self._on_sandbox_sync_updated(
                    {
                        "thread_id": tid,
                        "session_id": st_dict.get("session_id", ""),
                        "status": st_dict,
                    }
                )
            )
        return new_state, horizon

    async def _rpc_thread_fork(self, params: dict[str, Any]) -> dict[str, Any]:
        parent_id = params["thread_id"]
        parent = self._require_thread(parent_id)
        from_turn = params.get("from_turn_id")
        use_worktree = bool(params.get("worktree", False))
        mode = str(params.get("mode") or "full").strip().lower()
        if mode not in {"full", "summary", "clean"}:
            from ..errors import invalid_params

            raise invalid_params(f"invalid fork mode: {mode!r} (expected full|summary|clean)")
        new_id = _uid("thr")

        target_workspace = parent.workspace_root
        if use_worktree:
            wt = await self._rpc_worktree_create(
                {"workspace_root": parent.workspace_root, "name": f"fork-{new_id[-8:]}"}
            )
            target_workspace = wt["path"]

        all_turns = self.store.list_turns(parent_id)
        finished_turns = [t for t in all_turns if t.get("status") not in ("running", "rolled_back")]
        turns = list(finished_turns)
        is_partial = False
        if from_turn:
            ids = [t["turn_id"] for t in finished_turns]
            if from_turn in ids:
                cut = ids.index(from_turn) + 1
                turns = finished_turns[:cut]
                is_partial = cut < len(finished_turns)
        if mode in ("clean", "summary"):
            turns = []
            is_partial = False

        explicit_title = str(params.get("title") or "").strip()
        base_title = self._derive_thread_title(parent, all_turns)
        fork_title = explicit_title or f"{base_title} (fork)"

        from .threads import _load_workspace_config, _resolve_shell_pref, _resolve_tools_kwargs

        toml_cfg = _load_workspace_config(target_workspace)
        shell_pref = _resolve_shell_pref(toml_cfg)
        tools_kwargs = _resolve_tools_kwargs(toml_cfg)
        if parent.sandbox_backend != "local-os":
            await self._ensure_stable_plugins_loaded()
        sandbox_session = await self.sandbox_registry.create_session(
            parent.sandbox_backend,
            new_id,
            target_workspace,
            policy=parent.sandbox_policy,
            config=dict(parent.sandbox_config) if isinstance(parent.sandbox_config, dict) else None,
        )
        fork_launcher = SandboxLauncher(
            workspace_root=target_workspace,
            policy=parent.sandbox_policy,
            user_shell_pref=shell_pref,
        )
        reg_sandbox = (
            sandbox_session
            if getattr(sandbox_session, "fs_mode", "host_shared") == "proxied"
            else fork_launcher
        )
        registry = ToolRegistry(
            target_workspace,
            archive_store=self.archive,
            sandbox=reg_sandbox,
            additional_roots=list(parent.additional_roots),
            readonly_roots=list(parent.readonly_roots),
            task_manager=self.task_manager,
            subagent_manager=self.subagent_manager,
            thread_id=new_id,
            session_store=self.store,
            marketplace=self.marketplace,
            plan_handler=self,
            intelligent_ui_mode=getattr(parent.registry, "intelligent_ui_mode", "auto"),
            ptc_enabled=getattr(parent.registry, "ptc_enabled", True),
            **tools_kwargs,
        )
        registry.hook.registry = self.hook_registry
        fork_specs = (
            list(self.extra_tools)
            if parent.bare
            else [
                *self.extra_tools,
                *self._collect_plugin_tool_specs(),
                *self._collect_stable_plugin_tool_specs(
                    thread_id=new_id, workspace_root=target_workspace
                ),
            ]
        )
        self._populate_registry_with_lazy_tools(
            registry,
            fork_specs,
            workspace_root=target_workspace,
            bare=parent.bare,
            write_schemas=not parent.bare,
        )
        self._apply_proxied_core_tools(registry, sandbox_session)
        digest = registry.freeze()

        new_state, horizon = self._clone_continuation_history(
            parent=parent,
            new_id=new_id,
            target_workspace=target_workspace,
            title=fork_title,
            digest=digest,
            static_prefix=parent.static_prefix,
            registry=registry,
            sandbox_launcher=fork_launcher,
            sandbox_session=sandbox_session,
            turns=turns,
            is_partial=is_partial,
        )
        if mode == "summary":
            parts: list[str] = []
            for seg in parent.engine.segments():
                if getattr(seg, "summary", ""):
                    parts.append(f"- {seg.id}: {seg.summary}")
            if not parts:
                for t in finished_turns[-5:]:
                    p_txt = str(t.get("prompt") or "").strip()
                    if p_txt:
                        parts.append(f"- {p_txt[:140]}")
            summary_txt = "\n".join(parts) or f"Forked summary from {parent_id}"
            from tobi_core.types import ContextSegment

            fork_seg = ContextSegment(
                id="seg_fork_summary",
                start_step=0,
                end_step=0,
                goal=f"Summary of {parent_id}",
                summary=summary_txt,
                status="done",
                folded=True,
            )
            new_state.engine._segments.append(fork_seg)
            self._emit(
                new_id,
                "item.completed",
                {
                    "turn_id": None,
                    "item_id": _uid("itm_fold"),
                    "kind": "folded_segment",
                    "status": "completed",
                    "segment": self._segment_dict(new_state, fork_seg),
                },
            )
        self._emit(
            new_id,
            "thread.forked",
            {
                "thread_id": new_id,
                "parent_thread_id": parent_id,
                "from_turn_id": from_turn,
                "mode": mode,
                "workspace_root": target_workspace,
            },
        )
        self._emit_global(
            "thread.created",
            {
                "thread_id": new_id,
                "workspace_root": target_workspace,
                "title": fork_title,
                "model": parent.model,
                "provider": parent.provider,
                "parent_thread_id": parent_id,
            },
        )
        return {
            "thread_id": new_id,
            "parent_thread_id": parent_id,
            "horizon_step": horizon,
            "title": fork_title,
            "mode": mode,
            "workspace_root": target_workspace,
            "copied_turns": len(turns),
        }

    def _get_thread_reload_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_thread_reload_lock", None)
        if not isinstance(lock, asyncio.Lock):
            lock = asyncio.Lock()
            self._thread_reload_lock = lock
        return lock

    async def _rpc_thread_reload(self, params: dict[str, Any]) -> dict[str, Any]:
        """Reload runtime plugins/static prefix into a seamless continuation thread."""
        parent_id = params["thread_id"]
        reload_plugins = bool(params.get("reload_plugins", True))
        reload_static_prefix = bool(params.get("reload_static_prefix", True))
        archive_parent = bool(params.get("archive_parent", True))

        async with self._get_thread_reload_lock():
            parent = self._require_thread(parent_id)
            is_cancelling = getattr(self, "_is_thread_cancelling", None)
            if parent.active_turn_id is not None or (
                callable(is_cancelling) and is_cancelling(parent_id)
            ):
                raise RpcError(
                    TURN_ALREADY_RUNNING,
                    "Cannot reload thread while a Turn is actively running or cancelling",
                )

            if reload_plugins:
                busy_threads = [
                    t.thread_id
                    for t in self.threads.values()
                    if t.active_turn_id is not None
                    or (callable(is_cancelling) and is_cancelling(t.thread_id))
                ]
                if busy_threads:
                    raise RpcError(
                        TURN_ALREADY_RUNNING,
                        "Cannot reload plugins while another thread has an active Turn running or cancelling",
                        {"active_threads": busy_threads},
                    )

            reload_sentinel = f"__reload__:{parent_id}"
            guarded_threads: list[ThreadState] = [parent]
            parent.active_turn_id = reload_sentinel
            if reload_plugins:
                for other in self.threads.values():
                    if other is not parent and other.active_turn_id is None:
                        other.active_turn_id = reload_sentinel
                        guarded_threads.append(other)

            try:
                if reload_plugins:
                    try:
                        await self.plugin_manager.reload_all()
                        self.plugin_scopes = list(self.plugin_manager.scopes)
                        await self._sync_stable_plugins(force_reload=True)
                    finally:
                        # Release sibling thread guards once global plugin reload finishes;
                        # keep parent guarded until new_state takes ownership of sandbox_session.
                        for other in guarded_threads[1:]:
                            if other.active_turn_id == reload_sentinel:
                                other.active_turn_id = None
                        guarded_threads = [parent]

                new_id = _uid("thr")
                target_workspace = parent.workspace_root
                all_turns = self.store.list_turns(parent_id)
                turns = [t for t in all_turns if t.get("status") not in ("running", "rolled_back")]
                explicit_title = str(params.get("title") or "").strip()
                reload_title = explicit_title or self._derive_thread_title(parent, all_turns)

                sandbox_session = parent.sandbox_session
                if (
                    reload_plugins
                    and parent.sandbox_backend != "local-os"
                    and sandbox_session is not None
                ):
                    try:
                        await sandbox_session.status()
                    except Exception:  # noqa: BLE001
                        sandbox_session = await self.sandbox_registry.create_session(
                            parent.sandbox_backend,
                            new_id,
                            target_workspace,
                            policy=parent.sandbox_policy,
                            config=(
                                dict(parent.sandbox_config)
                                if isinstance(parent.sandbox_config, dict)
                                else None
                            ),
                        )
                elif sandbox_session is None:
                    if parent.sandbox_backend != "local-os":
                        await self._ensure_stable_plugins_loaded()
                    sandbox_session = await self.sandbox_registry.create_session(
                        parent.sandbox_backend,
                        new_id,
                        target_workspace,
                        policy=parent.sandbox_policy,
                        config=(
                            dict(parent.sandbox_config)
                            if isinstance(parent.sandbox_config, dict)
                            else None
                        ),
                    )

                from .threads import (
                    _load_workspace_config,
                    _resolve_shell_pref,
                    _resolve_tools_kwargs,
                )

                toml_cfg = _load_workspace_config(target_workspace)
                shell_pref = _resolve_shell_pref(toml_cfg)
                tools_kwargs = _resolve_tools_kwargs(toml_cfg)
                reload_launcher = SandboxLauncher(
                    workspace_root=target_workspace,
                    policy=parent.sandbox_policy,
                    user_shell_pref=shell_pref,
                )
                reg_sandbox = (
                    sandbox_session
                    if getattr(sandbox_session, "fs_mode", "host_shared") == "proxied"
                    else reload_launcher
                )
                registry = ToolRegistry(
                    target_workspace,
                    archive_store=self.archive,
                    sandbox=reg_sandbox,
                    additional_roots=list(parent.additional_roots),
                    readonly_roots=list(parent.readonly_roots),
                    task_manager=self.task_manager,
                    subagent_manager=self.subagent_manager,
                    thread_id=new_id,
                    session_store=self.store,
                    marketplace=self.marketplace,
                    plan_handler=self,
                    intelligent_ui_mode=getattr(parent.registry, "intelligent_ui_mode", "auto"),
                    ptc_enabled=getattr(parent.registry, "ptc_enabled", True),
                    **tools_kwargs,
                )
                registry.hook.registry = self.hook_registry
                reload_specs = (
                    list(self.extra_tools)
                    if parent.bare
                    else [
                        *self.extra_tools,
                        *self._collect_plugin_tool_specs(),
                        *self._collect_stable_plugin_tool_specs(
                            thread_id=new_id, workspace_root=target_workspace
                        ),
                    ]
                )
                deferred_catalog = self._populate_registry_with_lazy_tools(
                    registry,
                    reload_specs,
                    workspace_root=target_workspace,
                    bare=parent.bare,
                    write_schemas=not parent.bare,
                )
                if reload_static_prefix:
                    new_static_prefix = self._build_static_prefix(
                        target_workspace,
                        bare=parent.bare,
                        append=parent.append_system_prompt,
                        sandbox_policy=parent.sandbox_policy,
                        approval_policy=parent.approval_policy,
                        profile_name=parent.profile_name,
                        model=parent.model,
                        provider=parent.provider,
                        reasoning_effort=parent.reasoning_effort,
                        additional_roots=list(parent.additional_roots),
                        deferred_tools_section=deferred_catalog,
                        sandbox_session=sandbox_session,
                        sandbox_backend=parent.sandbox_backend,
                        ptc_enabled=getattr(parent.registry, "ptc_enabled", True),
                        inline_glossary="<inline_glossary>" in (parent.static_prefix or ""),
                    )
                else:
                    new_static_prefix = parent.static_prefix
                static_prefix_changed = new_static_prefix != parent.static_prefix
                self._apply_proxied_core_tools(registry, sandbox_session)
                new_digest = registry.freeze()
                toolset_changed = new_digest != parent.frozen_toolset_digest

                new_state, horizon = self._clone_continuation_history(
                    parent=parent,
                    new_id=new_id,
                    target_workspace=target_workspace,
                    title=reload_title,
                    digest=new_digest,
                    static_prefix=new_static_prefix,
                    registry=registry,
                    sandbox_launcher=reload_launcher,
                    sandbox_session=sandbox_session,
                    turns=turns,
                    is_partial=False,
                )
                # Preserve cost/TTL state on the continuation thread for honest KV tracking.
                new_state.last_usage = parent.last_usage
                new_state.last_turn_cost_usd = parent.last_turn_cost_usd
                for attr in ("last_llm_call_ts", "session_cost_usd", "cache_saved_usd"):
                    if hasattr(parent.cost_model, attr) and hasattr(new_state.cost_model, attr):
                        setattr(new_state.cost_model, attr, getattr(parent.cost_model, attr))

                ttl_expired = parent.cost_model.ttl_expired(time.time())
                kv_penalty_free = ttl_expired or (not toolset_changed and not static_prefix_changed)

                archived_parent_id = parent_id if archive_parent else None
                self._emit(
                    new_id,
                    "thread.reloaded",
                    {
                        "thread_id": new_id,
                        "parent_thread_id": parent_id,
                        "archived_parent_thread_id": archived_parent_id,
                        "horizon_step": horizon,
                        "frozen_toolset_digest": new_digest,
                        "toolset_changed": toolset_changed,
                        "static_prefix_changed": static_prefix_changed,
                        "ttl_expired": ttl_expired,
                        "kv_penalty_free": kv_penalty_free,
                        "sandbox_backend": parent.sandbox_backend,
                        "sandbox_policy": parent.sandbox_policy,
                    },
                )
                # Preserve original thread timestamps so reloading does not scramble sidebar
                # ordering or turn every reloaded conversation's relative time into "now".
                parent_row = self.store.get_thread(parent_id)
                if parent_row:
                    ts_updates: dict[str, Any] = {}
                    if parent_row.get("created_at") is not None:
                        ts_updates["created_at"] = parent_row["created_at"]
                    if parent_row.get("updated_at") is not None:
                        ts_updates["updated_at"] = parent_row["updated_at"]
                    if ts_updates:
                        self.store.update_thread(new_id, **ts_updates)
                self._emit_global(
                    "thread.created",
                    {
                        "thread_id": new_id,
                        "workspace_root": target_workspace,
                        "title": reload_title,
                        "model": parent.model,
                        "provider": parent.provider,
                        "parent_thread_id": parent_id,
                    },
                )
                return {
                    "thread_id": new_id,
                    "parent_thread_id": parent_id,
                    "archived_parent_thread_id": archived_parent_id,
                    "horizon_step": horizon,
                    "frozen_toolset_digest": new_digest,
                    "toolset_changed": toolset_changed,
                    "static_prefix_changed": static_prefix_changed,
                    "ttl_expired": ttl_expired,
                    "kv_penalty_free": kv_penalty_free,
                    "sandbox_backend": parent.sandbox_backend,
                    "sandbox_policy": parent.sandbox_policy,
                }
            finally:
                for guarded in guarded_threads:
                    if guarded.active_turn_id == reload_sentinel:
                        guarded.active_turn_id = None

    async def _rpc_thread_reload_all(self, params: dict[str, Any]) -> dict[str, Any]:
        """Batch-reload all idle threads (skipping any actively running or cancelling threads).

        Reloads plugins once up front when no thread is busy, then sequentially
        re-freezes each idle candidate thread via ``_rpc_thread_reload(..., reload_plugins=False)``.
        """
        raw_ids = params.get("thread_ids")
        reload_plugins = bool(params.get("reload_plugins", True))
        reload_static_prefix = bool(params.get("reload_static_prefix", True))
        archive_parent = bool(params.get("archive_parent", True))

        if isinstance(raw_ids, list):
            candidate_ids = list(
                dict.fromkeys(str(tid).strip() for tid in raw_ids if str(tid).strip())
            )
        else:
            candidate_ids = list(self.threads.keys())

        is_cancelling = getattr(self, "_is_thread_cancelling", None)

        def _is_busy(tid: str) -> bool:
            st = self.threads.get(tid)
            if st is not None and st.active_turn_id is not None:
                return True
            return bool(callable(is_cancelling) and is_cancelling(tid))

        skipped_running_ids: list[str] = []
        idle_ids: list[str] = []
        for tid in candidate_ids:
            if _is_busy(tid):
                skipped_running_ids.append(tid)
            else:
                idle_ids.append(tid)

        plugins_reloaded = False
        if reload_plugins:
            async with self._get_thread_reload_lock():
                any_busy = any(_is_busy(tid) for tid in list(self.threads.keys()))
                if not any_busy:
                    reload_sentinel = "__reload_all__"
                    guarded: list[ThreadState] = []
                    for st in self.threads.values():
                        if st.active_turn_id is None:
                            st.active_turn_id = reload_sentinel
                            guarded.append(st)
                    try:
                        await self.plugin_manager.reload_all()
                        self.plugin_scopes = list(self.plugin_manager.scopes)
                        await self._sync_stable_plugins(force_reload=True)
                        plugins_reloaded = True
                    finally:
                        for st in guarded:
                            if st.active_turn_id == reload_sentinel:
                                st.active_turn_id = None

        reloaded: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        for tid in idle_ids:
            if _is_busy(tid):
                skipped_running_ids.append(tid)
                continue
            try:
                res = await self._rpc_thread_reload(
                    {
                        "thread_id": tid,
                        "reload_plugins": False,
                        "reload_static_prefix": reload_static_prefix,
                        "archive_parent": archive_parent,
                    }
                )
                reloaded.append(
                    {
                        "old_thread_id": tid,
                        "new_thread_id": str(res.get("thread_id") or tid),
                        "archived_parent_thread_id": res.get("archived_parent_thread_id"),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                failed.append({"thread_id": tid, "error": str(exc)})

        return {
            "reloaded": reloaded,
            "skipped_running_ids": skipped_running_ids,
            "failed": failed,
            "plugins_reloaded": plugins_reloaded,
        }
