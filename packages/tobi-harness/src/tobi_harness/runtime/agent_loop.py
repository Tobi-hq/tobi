"""Multi-step LLM <-> Tool execution loop for ``ServerKernel``."""

from __future__ import annotations

import asyncio
import inspect
import itertools
import json
import time
from typing import Any

from tobi_core.types import TokenUsage, TurnMeta

from ..providers import ProviderRequest, ProviderTransport
from .agent_loop_helpers import (
    _EMERGENCY_COMPACT_INSTRUCTIONS,
    _GOAL_DONE_MARKERS,
    DEFAULT_GOAL_MAX_STEPS,
    DEFAULT_MAX_EMERGENCY_COMPACTIONS,
    DEFAULT_MAX_GOAL_CONTINUATIONS,
    DEFAULT_MAX_PARALLEL_TOOLS,
    DEFAULT_MAX_STEPS,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MAX_TRUNCATION_CONTINUATIONS,
    DEFAULT_REPEAT_BREAK_THRESHOLD,
    DEFAULT_REPEAT_WARN_THRESHOLD,
    DEFAULT_TEMPERATURE,
    DEFAULT_WRAP_UP_MAX_TOKENS,
    _content_char_count,
    _estimate_overhead_tokens,
    _is_context_overflow,
    _is_response_truncated,
    _resolve_horizon_msg_idx,
    _uid,
    build_user_message_content,
    make_summarize_fn,
    resolve_agent_settings,
)
from .agent_loop_tools import LoopGuardState, execute_tool_batch


class AgentLoop:
    """Multi-step coding agent loop driving ``ProviderTransport`` + ``ServerKernel``."""

    def __init__(
        self,
        *,
        kernel: Any,
        transport: ProviderTransport,
        model: str | None = None,
        max_steps: int | None = None,
        max_tokens: int | None = None,
        wrap_up_max_tokens: int | None = None,
        temperature: float | None = None,
        max_truncation_continuations: int | None = None,
        max_emergency_compactions: int | None = None,
        repeat_warn_threshold: int | None = None,
        repeat_break_threshold: int | None = None,
        max_parallel_tools: int | None = None,
    ) -> None:
        self.kernel = kernel
        self.transport = transport
        self.model = model
        self._explicit_max_steps = max_steps
        self._explicit_max_tokens = max_tokens
        self._explicit_wrap_up_max_tokens = wrap_up_max_tokens
        self._explicit_temperature = temperature
        self._explicit_max_truncation_continuations = max_truncation_continuations
        self._explicit_max_emergency_compactions = max_emergency_compactions
        self._explicit_repeat_warn_threshold = repeat_warn_threshold
        self._explicit_repeat_break_threshold = repeat_break_threshold
        self._explicit_max_parallel_tools = max_parallel_tools

        # Populate initial defaults from user config (refreshed per-thread in run_turn).
        init_cfg = self._resolve_settings(None)
        self.max_steps = init_cfg["max_steps"]
        self.max_tokens = init_cfg["max_tokens"]
        self.wrap_up_max_tokens = init_cfg["wrap_up_max_tokens"]
        self.temperature = init_cfg["temperature"]
        self.max_truncation_continuations = init_cfg["max_truncation_continuations"]
        self.max_emergency_compactions = init_cfg["max_emergency_compactions"]
        self.repeat_warn_threshold = init_cfg["repeat_warn_threshold"]
        self.repeat_break_threshold = init_cfg["repeat_break_threshold"]
        self.max_parallel_tools = init_cfg["max_parallel_tools"]

    def _resolve_settings(self, st: Any | None) -> dict[str, Any]:
        return resolve_agent_settings(
            st,
            model=self.model,
            explicit_max_steps=self._explicit_max_steps,
            explicit_max_tokens=self._explicit_max_tokens,
            explicit_wrap_up_max_tokens=self._explicit_wrap_up_max_tokens,
            explicit_temperature=self._explicit_temperature,
            explicit_max_truncation_continuations=self._explicit_max_truncation_continuations,
            explicit_max_emergency_compactions=self._explicit_max_emergency_compactions,
            explicit_repeat_warn_threshold=self._explicit_repeat_warn_threshold,
            explicit_repeat_break_threshold=self._explicit_repeat_break_threshold,
            explicit_max_parallel_tools=self._explicit_max_parallel_tools,
        )

    async def _invoke_transport(
        self,
        st: Any,
        turn_id: str,
        asst_item_id: str,
        prov_req: ProviderRequest,
    ) -> tuple[Any, bool, bool, float | None, int, int | None]:
        """Execute one transport call with streaming deltas and timing telemetry."""
        streamed_any = False
        streamed_reasoning = False
        req_start = time.perf_counter()
        first_delta_at: float | None = None

        def _emit_delta(chunk: str, *, _item_id: str = asst_item_id) -> None:
            nonlocal streamed_any, first_delta_at
            if not chunk:
                return
            if first_delta_at is None:
                first_delta_at = time.perf_counter()
            streamed_any = True
            self.kernel._emit(
                st.thread_id,
                "item.delta",
                {
                    "turn_id": turn_id,
                    "item_id": _item_id,
                    "kind": "assistant_message",
                    "delta": {"text": chunk},
                },
            )

        def _emit_reasoning_delta(chunk: str, *, _item_id: str = asst_item_id) -> None:
            nonlocal streamed_reasoning, first_delta_at
            if not chunk:
                return
            if first_delta_at is None:
                first_delta_at = time.perf_counter()
            streamed_reasoning = True
            self.kernel._emit(
                st.thread_id,
                "item.delta",
                {
                    "turn_id": turn_id,
                    "item_id": _item_id,
                    "kind": "assistant_message",
                    "delta": {"reasoning": chunk},
                },
            )

        stream_fn = getattr(self.transport, "complete_stream", None)
        if callable(stream_fn):
            supports_reasoning_cb = False
            try:
                sig = inspect.signature(stream_fn)
                supports_reasoning_cb = "on_reasoning_delta" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
            except (TypeError, ValueError):
                supports_reasoning_cb = False
            if supports_reasoning_cb:
                resp = await stream_fn(
                    prov_req,
                    on_delta=_emit_delta,
                    on_reasoning_delta=_emit_reasoning_delta,
                )
            else:
                resp = await stream_fn(prov_req, on_delta=_emit_delta)
        else:
            resp = await self.transport.complete(prov_req)

        req_end = time.perf_counter()
        total_s = max(req_end - req_start, 0.001)
        ttft_ms = (
            max(0, round((first_delta_at - req_start) * 1000))
            if first_delta_at is not None
            else None
        )
        has_reasoning = bool(getattr(resp, "reasoning_content", None))
        if not has_reasoning and first_delta_at is not None and (req_end - first_delta_at) >= 0.05:
            decode_s = req_end - first_delta_at
        else:
            decode_s = total_s
        generation_ms = max(1, round(decode_s * 1000))
        out_tokens = int(resp.completion_tokens or 0)
        output_tps = round(out_tokens / max(decode_s, 0.001), 1) if out_tokens > 0 else None
        return resp, streamed_any, streamed_reasoning, output_tps, generation_ms, ttft_ms

    def _emit_static_assistant_message(
        self,
        st: Any,
        turn_id: str,
        text: str,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None:
        item_id = _uid("itm")
        self.kernel._emit(
            st.thread_id,
            "item.started",
            {"turn_id": turn_id, "item_id": item_id, "kind": "assistant_message"},
        )
        if text:
            self.kernel._emit(
                st.thread_id,
                "item.delta",
                {
                    "turn_id": turn_id,
                    "item_id": item_id,
                    "kind": "assistant_message",
                    "delta": {"text": text},
                },
            )
        payload: dict[str, Any] = {
            "turn_id": turn_id,
            "item_id": item_id,
            "kind": "assistant_message",
            "status": "completed",
            "text": text,
            "is_final": True,
        }
        if extra:
            payload.update(extra)
        self.kernel._emit(st.thread_id, "item.completed", payload)

    async def _run_max_steps_wrapup(
        self,
        st: Any,
        turn_id: str,
        tools_schema: list[dict[str, Any]],
        step_cursor: int,
        *,
        eff_max_steps: int,
        eff_wrap_up_max_tokens: int,
        eff_temperature: float,
    ) -> None:
        """Perform one final tool-disabled wrap-up call when ``max_steps`` is exhausted."""
        from ..prompts import render_command_prompt

        wrap_user = {
            "role": "user",
            "content": render_command_prompt(
                "wrapup_max_steps",
                max_steps=str(eff_max_steps),
            ),
        }
        rendered = st.engine.render()
        messages = [*rendered, wrap_user]
        req_ctx = {
            "messages": messages,
            "tools": tools_schema,
            "thread_id": st.thread_id,
            "system_prompt": st.static_prefix,
        }
        req_ctx = await self.kernel.hook_registry.run("llm/before-request", req_ctx)
        messages = req_ctx.get("messages", messages)

        asst_item_id = _uid("itm")
        self.kernel._emit(
            st.thread_id,
            "item.started",
            {"turn_id": turn_id, "item_id": asst_item_id, "kind": "assistant_message"},
        )
        prov_req = ProviderRequest(
            model=self.model or st.model,
            system_prompt=st.static_prefix,
            messages=messages,
            tools=tools_schema,
            max_tokens=eff_wrap_up_max_tokens,
            temperature=eff_temperature,
            cache_key=st.thread_id,
            horizon_msg_idx=_resolve_horizon_msg_idx(st.engine, len(messages)),
            disable_tools=True,
            effort=getattr(st, "reasoning_effort", None),
        )
        fallback_text = (
            f"Reached the maximum step limit ({eff_max_steps} steps) before finishing. "
            "Reply 'continue' to resume from where we left off."
        )
        resp: Any = None
        output_tps: float | None = None
        generation_ms: int | None = None
        ttft_ms: int | None = None
        streamed_any = False
        streamed_reasoning = False
        try:
            (
                resp,
                streamed_any,
                streamed_reasoning,
                output_tps,
                generation_ms,
                ttft_ms,
            ) = await self._invoke_transport(st, turn_id, asst_item_id, prov_req)
        except Exception:  # noqa: BLE001
            resp = None

        wrap_text = (resp.text if resp is not None and resp.text else "").strip() or fallback_text
        if resp is not None:
            after_ctx = {
                "assistant_text": resp.text,
                "tool_calls": [],
                "usage": {
                    "prompt_tokens": resp.prompt_tokens,
                    "cached_tokens": resp.cached_tokens,
                    "uncached_tokens": resp.uncached_tokens,
                    "cache_write_tokens": resp.cache_write_tokens,
                    "completion_tokens": resp.completion_tokens,
                },
            }
            await self.kernel.hook_registry.run("llm/after-response", after_ctx)
            if resp.reasoning_content and not streamed_reasoning:
                self.kernel._emit(
                    st.thread_id,
                    "item.delta",
                    {
                        "turn_id": turn_id,
                        "item_id": asst_item_id,
                        "kind": "assistant_message",
                        "delta": {"reasoning": resp.reasoning_content},
                    },
                )
        if not streamed_any:
            self.kernel._emit(
                st.thread_id,
                "item.delta",
                {
                    "turn_id": turn_id,
                    "item_id": asst_item_id,
                    "kind": "assistant_message",
                    "delta": {"text": wrap_text},
                },
            )
        completed_wrap: dict[str, Any] = {
            "turn_id": turn_id,
            "item_id": asst_item_id,
            "kind": "assistant_message",
            "status": "completed",
            "text": wrap_text,
            "is_final": True,
            "max_steps_reached": True,
        }
        if resp is not None and resp.reasoning_content:
            completed_wrap["reasoning"] = resp.reasoning_content
        self.kernel._emit(st.thread_id, "item.completed", completed_wrap)

        wrap_asst: dict[str, Any] = {"role": "assistant", "content": wrap_text}
        if resp is not None and resp.reasoning_content:
            wrap_asst["reasoning_content"] = resp.reasoning_content
        wrap_meta = TurnMeta(
            step=step_cursor,
            raw_chars=len(wrap_text) + len(wrap_user["content"]),
            tool_name=None,
            ok=True,
        )
        st.engine.append_turn({"messages": [wrap_user, wrap_asst]}, wrap_meta)
        wrap_overhead = _estimate_overhead_tokens(getattr(st, "static_prefix", ""), tools_schema)
        wrap_observed = (
            int(resp.prompt_tokens) + int(resp.completion_tokens or 0)
            if resp is not None and int(resp.prompt_tokens or 0) > 0
            else 0
        )
        plan = await self._run_engine_on_turn(
            st,
            wrap_meta,
            observed_prompt_tokens=wrap_observed,
            overhead_tokens=wrap_overhead,
        )
        self._emit_fold_if_needed(st, turn_id, plan)
        if resp is not None:
            self._emit_telemetry(
                st,
                turn_id,
                resp,
                output_tps=output_tps,
                generation_ms=generation_ms,
                ttft_ms=ttft_ms,
            )
        st.turn_index = max(st.turn_index, step_cursor)

    def _sync_summarize_context(self, st: Any, *, temperature: float) -> None:
        summarize_fn = getattr(st.engine, "summarize_fn", None)
        bind_ctx = getattr(summarize_fn, "_bind_runtime_context", None)
        if callable(bind_ctx):
            bind_ctx(
                effort=getattr(st, "reasoning_effort", None),
                engine=st.engine,
                temperature=temperature,
            )

    def _accrue_compaction_billing(self, st: Any, before_totals: dict[str, Any]) -> None:
        after_totals = dict(getattr(st.engine, "compaction_totals", {}) or {})
        delta_calls = int(after_totals.get("compaction_calls", 0)) - int(
            before_totals.get("compaction_calls", 0)
        )
        if delta_calls <= 0:
            return
        d_prompt = max(
            0,
            int(after_totals.get("prompt_tokens", 0)) - int(before_totals.get("prompt_tokens", 0)),
        )
        d_cached = max(
            0,
            int(after_totals.get("cached_tokens", 0)) - int(before_totals.get("cached_tokens", 0)),
        )
        d_cache_write = max(
            0,
            int(after_totals.get("cache_write_tokens", 0))
            - int(before_totals.get("cache_write_tokens", 0)),
        )
        if "uncached_tokens" in after_totals:
            d_uncached = max(
                0,
                int(after_totals.get("uncached_tokens", 0))
                - int(before_totals.get("uncached_tokens", 0)),
            )
        else:
            d_uncached = max(0, d_prompt - d_cached - d_cache_write)
        d_completion = max(
            0,
            int(after_totals.get("completion_tokens", 0))
            - int(before_totals.get("completion_tokens", 0)),
        )
        if d_prompt <= 0 and d_completion <= 0:
            return

        if hasattr(st, "automation_total_tokens"):
            st.automation_total_tokens += d_prompt + d_completion

        cost_model = getattr(st, "cost_model", None)
        engine_cost_model = getattr(st.engine, "cost_model", None)
        # CompactContextEngine.commit_fold() already bills self.cost_model when wired;
        # only bill st.cost_model here if it is a distinct instance or engine has none.
        if cost_model is not None and engine_cost_model is not cost_model:
            comp_usage = TokenUsage(
                prompt_tokens=d_prompt,
                cached_tokens=d_cached,
                uncached_tokens=d_uncached,
                cache_write_tokens=d_cache_write,
                completion_tokens=d_completion,
            )
            rec_fn = getattr(cost_model, "record_llm_call", None)
            if callable(rec_fn):
                rec_fn(time.time())
            cost_model.turn_cost(comp_usage)
            cost_model.savings(comp_usage)

        automations = getattr(self.kernel, "automations", None)
        if getattr(st, "run_id", None) and automations is not None:
            pricing_source = getattr(cost_model, "pricing_source", "estimated_ratio")
            cost_usd = (
                None
                if cost_model is None or pricing_source == "estimated_ratio"
                else cost_model.session_cost_usd
            )
            viol_status, viol_reason = automations.check_run_guardrails(
                st.run_id,
                cost_usd=cost_usd,
                pricing_source=pricing_source,
                total_tokens=getattr(st, "automation_total_tokens", 0),
                turns_used=getattr(st, "automation_llm_turns", 0),
            )
            if viol_status is not None and getattr(st, "automation_guardrail_status", None) is None:
                st.automation_guardrail_status = viol_status
                st.automation_guardrail_reason = viol_reason

    async def _run_engine_on_turn(
        self,
        st: Any,
        meta: TurnMeta,
        *,
        observed_prompt_tokens: int | None = None,
        overhead_tokens: int = 0,
    ) -> Any:
        before_totals = dict(getattr(st.engine, "compaction_totals", {}) or {})
        on_turn_fn = st.engine.on_turn
        accepts_obs = False
        try:
            sig = inspect.signature(on_turn_fn)
            params = sig.parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            accepts_obs = has_varkw or (
                "observed_prompt_tokens" in params and "overhead_tokens" in params
            )
        except (TypeError, ValueError):
            accepts_obs = False

        if accepts_obs:
            plan = await asyncio.to_thread(
                on_turn_fn,
                meta,
                observed_prompt_tokens=observed_prompt_tokens,
                overhead_tokens=overhead_tokens,
            )
        else:
            plan = await asyncio.to_thread(on_turn_fn, meta)
        self._accrue_compaction_billing(st, before_totals)
        return plan

    async def run_turn(
        self,
        st: Any,
        turn_id: str,
        prompt: str,
        base_step: int,
        *,
        image_blocks: list[dict[str, Any]] | None = None,
    ) -> None:
        """Execute up to ``max_steps`` LLM <-> tool cycles for a single user turn."""
        settings = self._resolve_settings(st)
        is_goal_mode = bool(getattr(st, "goal_mode", False)) and not bool(
            getattr(st, "plan_mode", False)
        )
        eff_max_steps: int = settings["max_steps"]
        if is_goal_mode and self._explicit_max_steps is None:
            goal_steps = settings["goal_max_steps"]
            if goal_steps <= 0 or eff_max_steps <= 0:
                eff_max_steps = 0
            else:
                eff_max_steps = max(eff_max_steps, goal_steps)
        eff_max_tokens: int = settings["max_tokens"]
        eff_wrap_up_max_tokens: int = settings["wrap_up_max_tokens"]
        eff_temperature: float = settings["temperature"]
        eff_max_trunc_cont: int = settings["max_truncation_continuations"]
        eff_max_goal_cont: int = settings["max_goal_continuations"]
        eff_max_emerg_comp: int = settings["max_emergency_compactions"]
        eff_repeat_warn: int = settings["repeat_warn_threshold"]
        eff_repeat_break: int = settings["repeat_break_threshold"]
        eff_max_parallel: int = settings["max_parallel_tools"]

        tools_schema = st.registry.schema()
        overhead_tokens = _estimate_overhead_tokens(getattr(st, "static_prefix", ""), tools_schema)
        self._sync_summarize_context(st, temperature=eff_temperature)

        # Agent Plugins 1.1 SessionStart & UserPromptSubmit hooks (context is appended
        # strictly to this turn's user message so static_prefix KV cache stays intact).
        hook_runner = getattr(self.kernel, "agent_hook_runner", None)
        hook_contexts: list[str] = []
        if hook_runner is not None:
            is_fresh_root = (
                int(getattr(st, "turn_index", 0) or 0) == 0
                and not getattr(st, "subagent_run_id", None)
                and not getattr(st, "_session_start_hooks_ran", False)
            )
            if is_fresh_root:
                st._session_start_hooks_ran = True
                if hook_runner.has_handlers("SessionStart"):
                    ss_dec = await hook_runner.run_session_start(
                        session_id=st.thread_id,
                        cwd=st.workspace_root,
                    )
                    hook_contexts.extend(ss_dec.additional_contexts)
            if hook_runner.has_handlers("UserPromptSubmit"):
                ups_dec = await hook_runner.run_user_prompt_submit(
                    session_id=st.thread_id,
                    cwd=st.workspace_root,
                    prompt=prompt,
                )
                if ups_dec.decision == "deny":
                    deny_text = f"[Plugin Hook Blocked] {ups_dec.reason or 'Prompt denied'}"
                    self._emit_static_assistant_message(st, turn_id, deny_text)
                    self.kernel.store.update_thread(
                        st.thread_id, horizon_step=st.engine.horizon_step
                    )
                    return
                hook_contexts.extend(ups_dec.additional_contexts)

        effective_prompt = (
            f"{prompt}\n\n[Plugin Hook Context]\n" + "\n\n".join(hook_contexts)
            if hook_contexts
            else prompt
        )
        pending_user: list[dict[str, Any]] = [
            {"role": "user", "content": build_user_message_content(effective_prompt, image_blocks)}
        ]
        step_cursor = base_step
        last_prompt_tokens = 0
        emergency_compactions = 0
        truncation_continuations = 0
        goal_continuations = 0
        stop_hook_continuations = 0
        guard_state = LoopGuardState()
        completed_normally = False

        step_iter = itertools.count() if eff_max_steps <= 0 else range(eff_max_steps)
        for loop_idx in step_iter:
            asst_item_id = _uid("itm")
            asst_started = False
            step_overflow_retries = 0

            while True:
                rendered = st.engine.render()
                messages = [*rendered, *pending_user]
                req_ctx = {
                    "messages": messages,
                    "tools": tools_schema,
                    "thread_id": st.thread_id,
                    "system_prompt": st.static_prefix,
                }
                req_ctx = await self.kernel.hook_registry.run("llm/before-request", req_ctx)
                messages = req_ctx.get("messages", messages)

                if not asst_started:
                    self.kernel._emit(
                        st.thread_id,
                        "item.started",
                        {"turn_id": turn_id, "item_id": asst_item_id, "kind": "assistant_message"},
                    )
                    asst_started = True

                prov_req = ProviderRequest(
                    model=self.model or st.model,
                    system_prompt=st.static_prefix,
                    messages=messages,
                    tools=tools_schema,
                    max_tokens=eff_max_tokens,
                    temperature=eff_temperature,
                    cache_key=st.thread_id,
                    horizon_msg_idx=_resolve_horizon_msg_idx(st.engine, len(messages)),
                    effort=getattr(st, "reasoning_effort", None),
                )
                try:
                    (
                        resp,
                        streamed_any,
                        streamed_reasoning,
                        output_tps,
                        generation_ms,
                        ttft_ms,
                    ) = await self._invoke_transport(st, turn_id, asst_item_id, prov_req)
                    break
                except Exception as exc:  # noqa: BLE001
                    if (
                        _is_context_overflow(exc)
                        and step_overflow_retries < 1
                        and emergency_compactions < eff_max_emerg_comp
                    ):
                        step_overflow_retries += 1
                        emergency_compactions += 1
                        before_totals = dict(getattr(st.engine, "compaction_totals", {}) or {})
                        plan = await asyncio.to_thread(
                            st.engine.compact, _EMERGENCY_COMPACT_INSTRUCTIONS
                        )
                        self._accrue_compaction_billing(st, before_totals)
                        self._emit_fold_if_needed(st, turn_id, plan)
                        if plan is not None and plan.action != "HOLD":
                            last_prompt_tokens = 0
                            self.kernel.store.update_thread(
                                st.thread_id, horizon_step=st.engine.horizon_step
                            )
                            continue
                    raise

            after_ctx = {
                "assistant_text": resp.text,
                "tool_calls": [
                    {"id": tc.id, "name": tc.name, "args": tc.arguments} for tc in resp.tool_calls
                ],
                "usage": {
                    "prompt_tokens": resp.prompt_tokens,
                    "cached_tokens": resp.cached_tokens,
                    "uncached_tokens": resp.uncached_tokens,
                    "cache_write_tokens": resp.cache_write_tokens,
                    "completion_tokens": resp.completion_tokens,
                },
            }
            await self.kernel.hook_registry.run("llm/after-response", after_ctx)

            is_truncated = _is_response_truncated(resp)
            stop_reason = getattr(resp, "stop_reason", None)

            if resp.reasoning_content and not streamed_reasoning:
                self.kernel._emit(
                    st.thread_id,
                    "item.delta",
                    {
                        "turn_id": turn_id,
                        "item_id": asst_item_id,
                        "kind": "assistant_message",
                        "delta": {"reasoning": resp.reasoning_content},
                    },
                )
            if resp.text and not streamed_any:
                self.kernel._emit(
                    st.thread_id,
                    "item.delta",
                    {
                        "turn_id": turn_id,
                        "item_id": asst_item_id,
                        "kind": "assistant_message",
                        "delta": {"text": resp.text},
                    },
                )
            has_more_steps = eff_max_steps <= 0 or (loop_idx + 1) < eff_max_steps
            will_continue_turn = (
                bool(resp.tool_calls)
                or (
                    is_truncated
                    and truncation_continuations < eff_max_trunc_cont
                    and has_more_steps
                )
                or (
                    not is_truncated
                    and is_goal_mode
                    and goal_continuations < eff_max_goal_cont
                    and has_more_steps
                    and not any(
                        marker in (resp.text or "").lower() for marker in _GOAL_DONE_MARKERS
                    )
                )
            )
            completed_asst: dict[str, Any] = {
                "turn_id": turn_id,
                "item_id": asst_item_id,
                "kind": "assistant_message",
                "status": "completed",
                "text": resp.text,
                "is_final": not will_continue_turn,
            }
            if resp.reasoning_content:
                completed_asst["reasoning"] = resp.reasoning_content
            if is_truncated:
                completed_asst["truncated"] = True
            if stop_reason:
                completed_asst["stop_reason"] = stop_reason
            self.kernel._emit(st.thread_id, "item.completed", completed_asst)

            # Build canonical assistant ledger entry (preserving thinking/reasoning)
            asst_msg: dict[str, Any] = {"role": "assistant", "content": resp.text}
            if resp.reasoning_content:
                asst_msg["reasoning_content"] = resp.reasoning_content
            if resp.content_blocks:
                asst_msg["content_blocks"] = resp.content_blocks
            if resp.tool_calls:
                asst_msg["tool_calls"] = [
                    {
                        "id": tc.id or f"call_{i}",
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                        },
                        **(
                            {"thoughtSignature": tc.thought_signature}
                            if tc.thought_signature
                            else {}
                        ),
                    }
                    for i, tc in enumerate(resp.tool_calls)
                ]

            turn_messages = [*pending_user, asst_msg]
            pending_user = []

            if not resp.tool_calls:
                meta = TurnMeta(
                    step=step_cursor,
                    raw_chars=len(resp.text)
                    + sum(_content_char_count(m.get("content")) for m in turn_messages),
                    tool_name=None,
                    ok=True,
                )
                st.engine.append_turn({"messages": turn_messages}, meta)
                observed_tokens = (
                    int(resp.prompt_tokens) + int(resp.completion_tokens or 0)
                    if int(resp.prompt_tokens or 0) > 0
                    else 0
                )
                plan = await self._run_engine_on_turn(
                    st,
                    meta,
                    observed_prompt_tokens=observed_tokens,
                    overhead_tokens=overhead_tokens,
                )
                compacted = bool(plan is not None and plan.action != "HOLD" and plan.segments)
                self._emit_fold_if_needed(st, turn_id, plan)
                self._emit_telemetry(
                    st,
                    turn_id,
                    resp,
                    output_tps=output_tps,
                    generation_ms=generation_ms,
                    ttft_ms=ttft_ms,
                    use_engine_active=compacted,
                )
                last_prompt_tokens = 0 if compacted else int(resp.prompt_tokens or 0)
                step_cursor += 1
                st.turn_index = max(st.turn_index, step_cursor - 1)

                has_more_steps = eff_max_steps <= 0 or (loop_idx + 1) < eff_max_steps
                if (
                    is_truncated
                    and truncation_continuations < eff_max_trunc_cont
                    and has_more_steps
                ):
                    from ..prompts import load_prompt

                    truncation_continuations += 1
                    pending_user = [
                        {"role": "user", "content": load_prompt("continuation_truncated")}
                    ]
                    continue

                if (
                    not is_truncated
                    and is_goal_mode
                    and goal_continuations < eff_max_goal_cont
                    and has_more_steps
                ):
                    low_text = (resp.text or "").lower()
                    if not any(marker in low_text for marker in _GOAL_DONE_MARKERS):
                        from ..prompts import load_prompt

                        goal_continuations += 1
                        pending_user = [
                            {"role": "user", "content": load_prompt("goal_continuation")}
                        ]
                        continue

                if is_truncated:
                    notice = (
                        "Response reached the max_tokens output limit and was truncated. "
                        "Reply 'continue' if you want me to keep going."
                    )
                    self._emit_static_assistant_message(
                        st, turn_id, notice, extra={"truncated": True}
                    )
                    notice_meta = TurnMeta(
                        step=step_cursor,
                        raw_chars=len(notice),
                        tool_name=None,
                        ok=True,
                    )
                    st.engine.append_turn(
                        {"messages": [{"role": "assistant", "content": notice}]}, notice_meta
                    )
                    notice_plan = await self._run_engine_on_turn(
                        st,
                        notice_meta,
                        observed_prompt_tokens=last_prompt_tokens or None,
                        overhead_tokens=overhead_tokens,
                    )
                    self._emit_fold_if_needed(st, turn_id, notice_plan)
                    step_cursor += 1
                    st.turn_index = max(st.turn_index, step_cursor - 1)

                if (
                    not is_truncated
                    and hook_runner is not None
                    and hook_runner.has_handlers("Stop")
                    and stop_hook_continuations < 5
                    and has_more_steps
                ):
                    stop_dec = await hook_runner.run_stop(
                        session_id=st.thread_id,
                        cwd=st.workspace_root,
                        continuation_active=stop_hook_continuations > 0,
                    )
                    if stop_dec.decision == "continue" and stop_dec.reason:
                        stop_hook_continuations += 1
                        pending_user = [
                            {
                                "role": "user",
                                "content": f"[Plugin Stop Hook Continuation]\n{stop_dec.reason}",
                            }
                        ]
                        continue

                completed_normally = True
                break

            truncation_continuations = 0
            outcome = await execute_tool_batch(
                kernel=self.kernel,
                st=st,
                turn_id=turn_id,
                resp=resp,
                turn_messages=turn_messages,
                step_cursor=step_cursor,
                loop_idx=loop_idx,
                is_truncated=is_truncated,
                eff_max_parallel=eff_max_parallel,
                eff_repeat_warn=eff_repeat_warn,
                eff_repeat_break=eff_repeat_break,
                guard_state=guard_state,
            )

            step_cursor += len(outcome.tool_metas)
            st.turn_index = max(st.turn_index, step_cursor - (1 if loop_idx == 0 else 0))
            observed_tokens = (
                int(resp.prompt_tokens) + int(resp.completion_tokens or 0)
                if int(resp.prompt_tokens or 0) > 0
                else 0
            )
            plan = await self._run_engine_on_turn(
                st,
                outcome.tool_metas[-1],
                observed_prompt_tokens=observed_tokens,
                overhead_tokens=overhead_tokens,
            )
            compacted = bool(plan is not None and plan.action != "HOLD" and plan.segments)
            self._emit_fold_if_needed(st, turn_id, plan)
            self._emit_telemetry(
                st,
                turn_id,
                resp,
                output_tps=output_tps,
                generation_ms=generation_ms,
                ttft_ms=ttft_ms,
                use_engine_active=compacted,
            )
            last_prompt_tokens = 0 if compacted else int(resp.prompt_tokens or 0)

            if outcome.repeat_breaker_tripped:
                b_tool, b_count, b_err = outcome.breaker_info or (
                    "tool",
                    eff_repeat_break,
                    "",
                )
                summary_text = (
                    f"Stopped automatically after {b_count} consecutive identical failures "
                    f"calling `{b_tool}`."
                    + (f"\n\nLast error: {b_err}" if b_err else "")
                    + "\n\nPlease review the error or provide guidance on how to proceed."
                )
                self._emit_static_assistant_message(
                    st, turn_id, summary_text, extra={"loop_breaker": True}
                )
                breaker_meta = TurnMeta(
                    step=step_cursor,
                    raw_chars=len(summary_text),
                    tool_name=None,
                    ok=False,
                    has_error=True,
                )
                st.engine.append_turn(
                    {"messages": [{"role": "assistant", "content": summary_text}]},
                    breaker_meta,
                )
                breaker_plan = await self._run_engine_on_turn(
                    st,
                    breaker_meta,
                    observed_prompt_tokens=last_prompt_tokens or None,
                    overhead_tokens=overhead_tokens,
                )
                self._emit_fold_if_needed(st, turn_id, breaker_plan)
                step_cursor += 1
                st.turn_index = max(st.turn_index, step_cursor - 1)
                completed_normally = True
                break

        if not completed_normally and eff_max_steps > 0:
            await self._run_max_steps_wrapup(
                st,
                turn_id,
                tools_schema,
                step_cursor,
                eff_max_steps=eff_max_steps,
                eff_wrap_up_max_tokens=eff_wrap_up_max_tokens,
                eff_temperature=eff_temperature,
            )

        self.kernel.store.update_thread(st.thread_id, horizon_step=st.engine.horizon_step)

    def _emit_fold_if_needed(self, st: Any, turn_id: str, plan: Any) -> None:
        if plan is None or plan.action == "HOLD":
            return
        for sid in plan.segments:
            seg = next((s for s in st.engine.segments() if s.id == sid), None)
            if seg is None:
                continue
            self.kernel._emit(
                st.thread_id,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": _uid("itm_fold"),
                    "kind": "folded_segment",
                    "status": "completed",
                    "segment": self.kernel._segment_dict(st, seg),
                },
            )

    def _emit_telemetry(
        self,
        st: Any,
        turn_id: str,
        resp: Any,
        *,
        output_tps: float | None = None,
        generation_ms: int | None = None,
        ttft_ms: int | None = None,
        use_engine_active: bool = False,
    ) -> None:
        usage = TokenUsage(
            prompt_tokens=resp.prompt_tokens,
            cached_tokens=resp.cached_tokens,
            uncached_tokens=resp.uncached_tokens,
            cache_write_tokens=resp.cache_write_tokens,
            completion_tokens=resp.completion_tokens,
        )
        tel = self.kernel._build_telemetry(
            st,
            usage,
            record_llm_call=True,
            output_tps=output_tps,
            generation_ms=generation_ms,
            ttft_ms=ttft_ms,
            use_engine_active=use_engine_active,
        )
        self.kernel._emit(
            st.thread_id,
            "item.completed",
            {
                "turn_id": turn_id,
                "item_id": _uid("itm_tel"),
                "kind": "telemetry",
                "status": "completed",
                "telemetry": tel,
            },
        )


__all__ = [
    "DEFAULT_GOAL_MAX_STEPS",
    "DEFAULT_MAX_EMERGENCY_COMPACTIONS",
    "DEFAULT_MAX_GOAL_CONTINUATIONS",
    "DEFAULT_MAX_PARALLEL_TOOLS",
    "DEFAULT_MAX_STEPS",
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MAX_TRUNCATION_CONTINUATIONS",
    "DEFAULT_REPEAT_BREAK_THRESHOLD",
    "DEFAULT_REPEAT_WARN_THRESHOLD",
    "DEFAULT_TEMPERATURE",
    "DEFAULT_WRAP_UP_MAX_TOKENS",
    "AgentLoop",
    "build_user_message_content",
    "make_summarize_fn",
]
