"""Real multi-step LLM <-> Tool execution loop for ``ServerKernel``."""

from __future__ import annotations

import asyncio
import inspect
import json
import time
import uuid
from typing import Any

from tobi_core.compact import SummarizeFn
from tobi_core.types import TokenUsage, TurnMeta

from ..errors import SECURITY_RPC_CODES, RpcError
from ..providers import ProviderRequest, ProviderTransport
from .lazy_context import DEFAULT_TOOL_OUTPUT_SPILL_CHARS, spill_tool_output

DEFAULT_MAX_STEPS = 30
DEFAULT_GOAL_MAX_STEPS = 120
DEFAULT_MAX_TOKENS = 8192
DEFAULT_WRAP_UP_MAX_TOKENS = 2048
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TRUNCATION_CONTINUATIONS = 2
DEFAULT_MAX_GOAL_CONTINUATIONS = 3
DEFAULT_MAX_EMERGENCY_COMPACTIONS = 2
DEFAULT_REPEAT_WARN_THRESHOLD = 3
DEFAULT_REPEAT_BREAK_THRESHOLD = 5

_GOAL_DONE_MARKERS = (
    "[goal_complete]",
    "<goal_complete/>",
    "[goal_blocked]",
    "<goal_blocked/>",
)


def _load_agent_section(workspace_root: str | None = None) -> dict[str, Any]:
    try:
        from ..providers import load_config

        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        return {}
    agent = cfg.get("agent")
    return dict(agent) if isinstance(agent, dict) else {}


def _opt_int(raw: Any, *, minimum: int = 0) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = int(raw)
        if val >= minimum:
            return val
    return None


def _opt_float(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


def _resolve_model_max_output(
    model: str | None,
    *,
    provider: str | None = None,
    workspace_root: str | None = None,
) -> int | None:
    if not model:
        return None
    try:
        from ..providers import resolve_model_limits

        limits = resolve_model_limits(model, provider=provider, workspace_root=workspace_root)
    except Exception:  # noqa: BLE001
        return None
    return _opt_int(limits.get("max_output_tokens"), minimum=1)


_EMERGENCY_COMPACT_INSTRUCTIONS = "Emergency compaction due to context length limit"


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _content_char_count(content: Any) -> int:
    if isinstance(content, list):
        total = 0
        for blk in content:
            if not isinstance(blk, dict):
                total += len(str(blk))
            elif blk.get("type") == "image":
                total += 4000
            else:
                total += len(str(blk.get("text") or ""))
        return total
    return len(str(content or ""))


def build_user_message_content(
    prompt: str,
    image_blocks: list[dict[str, Any]] | None = None,
) -> str | list[dict[str, Any]]:
    """Build string or multimodal user message content preserving canonical blocks."""
    if not image_blocks:
        return prompt
    blocks: list[dict[str, Any]] = []
    if prompt:
        blocks.append({"type": "text", "text": prompt})
    blocks.extend(image_blocks)
    return blocks


def _resolve_horizon_msg_idx(engine: Any, msg_count: int) -> int | None:
    """Resolve the rendered message index of the compaction horizon safely."""
    fn = getattr(engine, "rendered_horizon_index", None)
    if not callable(fn):
        return None
    idx = fn()
    if isinstance(idx, int) and 0 <= idx < msg_count:
        return idx
    return None


def _is_context_overflow(exc: BaseException) -> bool:
    return getattr(exc, "kind", None) == "context_overflow"


def _is_response_truncated(resp: Any) -> bool:
    if hasattr(resp, "truncated"):
        return bool(getattr(resp, "truncated", False))
    stop_reason = str(getattr(resp, "stop_reason", "") or "").strip().lower()
    return stop_reason in ("max_tokens", "length", "max_output_tokens")


def _canonical_tool_call_key(tc: Any) -> tuple[str, str]:
    parse_error = getattr(tc, "parse_error", None)
    if parse_error:
        raw = str(getattr(tc, "raw_arguments", None) or "")
        return (str(tc.name), f"__parse_error__:{raw[:200]}")
    try:
        canon = json.dumps(tc.arguments, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        canon = repr(tc.arguments)
    return (str(tc.name), canon)


def _normalize_error_sig(tool_name: str, text: str) -> tuple[str, str] | None:
    compact = " ".join(str(text or "").strip().split())
    if not compact:
        return None
    return (str(tool_name), compact[:240])


def _format_malformed_args_error(tc: Any, *, truncated: bool) -> str:
    parse_error = str(getattr(tc, "parse_error", None) or "invalid JSON")
    raw_args = getattr(tc, "raw_arguments", None)
    if raw_args is None:
        snippet = "<none>"
    else:
        raw_str = str(raw_args)
        snippet = raw_str[:500] + ("...[truncated]" if len(raw_str) > 500 else "")
    if truncated:
        return (
            f"Error: Tool call '{tc.name}' was NOT executed because the model response was "
            f"truncated at max_tokens, leaving incomplete/invalid JSON arguments "
            f"({parse_error}). Raw arguments snippet: {snippet!r}. "
            "Retry with smaller edits or chunks so the tool call fits within max_tokens."
        )
    return (
        f"Error: Tool call '{tc.name}' was NOT executed because its JSON arguments could not "
        f"be parsed ({parse_error}). Raw arguments snippet: {snippet!r}. "
        "Please retry the tool call with valid JSON arguments."
    )


def make_summarize_fn(
    *,
    transport: ProviderTransport,
    model: str,
    system_prompt: str,
    tools: list[dict[str, Any]],
    cache_key: str | None = None,
) -> SummarizeFn:
    """Create a synchronous KV-warm compaction ``SummarizeFn`` backed by ``ProviderTransport``."""

    def _summarize(
        messages: list[dict[str, Any]], max_tokens: int, timeout_s: float
    ) -> tuple[str | None, dict[str, Any]]:
        try:
            resp = transport.complete_sync(
                ProviderRequest(
                    model=model,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    temperature=0.0,
                    timeout_s=timeout_s,
                    cache_key=cache_key,
                    disable_tools=True,
                )
            )
            return resp.text, {
                "prompt_tokens": resp.prompt_tokens,
                "cached_tokens": resp.cached_tokens,
                "completion_tokens": resp.completion_tokens,
            }
        except Exception as exc:  # noqa: BLE001
            return None, {"error": str(exc)}

    return _summarize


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

    def _resolve_settings(self, st: Any | None) -> dict[str, Any]:
        ws_root = getattr(st, "workspace_root", None) if st is not None else None
        agent_cfg = _load_agent_section(ws_root)

        max_steps = (
            max(0, int(self._explicit_max_steps))
            if self._explicit_max_steps is not None
            else (_opt_int(agent_cfg.get("max_steps"), minimum=1) or DEFAULT_MAX_STEPS)
        )

        if self._explicit_max_tokens is not None:
            max_tokens = max(1, int(self._explicit_max_tokens))
        else:
            cfg_max_tokens = _opt_int(agent_cfg.get("max_tokens"), minimum=1)
            if cfg_max_tokens is not None:
                max_tokens = cfg_max_tokens
            else:
                eff_model = self.model or (getattr(st, "model", None) if st is not None else None)
                eff_provider = getattr(st, "provider", None) if st is not None else None
                model_out = _resolve_model_max_output(
                    eff_model, provider=eff_provider, workspace_root=ws_root
                )
                max_tokens = (
                    min(DEFAULT_MAX_TOKENS, model_out)
                    if model_out is not None
                    else DEFAULT_MAX_TOKENS
                )

        if self._explicit_wrap_up_max_tokens is not None:
            wrap_up_max_tokens = max(1, int(self._explicit_wrap_up_max_tokens))
        else:
            cfg_wrap = _opt_int(agent_cfg.get("wrap_up_max_tokens"), minimum=1)
            wrap_up_max_tokens = (
                cfg_wrap if cfg_wrap is not None else min(DEFAULT_WRAP_UP_MAX_TOKENS, max_tokens)
            )

        if self._explicit_temperature is not None:
            temperature = float(self._explicit_temperature)
        else:
            cfg_temp = _opt_float(agent_cfg.get("temperature"))
            temperature = cfg_temp if cfg_temp is not None else DEFAULT_TEMPERATURE

        if self._explicit_max_truncation_continuations is not None:
            max_trunc = max(0, int(self._explicit_max_truncation_continuations))
        else:
            cfg_trunc = _opt_int(agent_cfg.get("max_truncation_continuations"), minimum=0)
            max_trunc = cfg_trunc if cfg_trunc is not None else DEFAULT_MAX_TRUNCATION_CONTINUATIONS

        if self._explicit_max_emergency_compactions is not None:
            max_emerg = max(0, int(self._explicit_max_emergency_compactions))
        else:
            cfg_emerg = _opt_int(agent_cfg.get("max_emergency_compactions"), minimum=0)
            max_emerg = cfg_emerg if cfg_emerg is not None else DEFAULT_MAX_EMERGENCY_COMPACTIONS

        if self._explicit_repeat_warn_threshold is not None:
            repeat_warn = max(2, int(self._explicit_repeat_warn_threshold))
        else:
            cfg_warn = _opt_int(agent_cfg.get("repeat_warn_threshold"), minimum=2)
            repeat_warn = cfg_warn if cfg_warn is not None else DEFAULT_REPEAT_WARN_THRESHOLD

        if self._explicit_repeat_break_threshold is not None:
            repeat_break = max(repeat_warn + 1, int(self._explicit_repeat_break_threshold))
        else:
            cfg_break = _opt_int(agent_cfg.get("repeat_break_threshold"), minimum=3)
            repeat_break = max(
                repeat_warn + 1,
                cfg_break if cfg_break is not None else DEFAULT_REPEAT_BREAK_THRESHOLD,
            )

        cfg_goal_steps = _opt_int(agent_cfg.get("goal_max_steps"), minimum=10)
        goal_max_steps = (
            cfg_goal_steps if cfg_goal_steps is not None else max(max_steps, DEFAULT_GOAL_MAX_STEPS)
        )
        cfg_goal_cont = _opt_int(agent_cfg.get("max_goal_continuations"), minimum=0)
        max_goal_cont = (
            cfg_goal_cont if cfg_goal_cont is not None else DEFAULT_MAX_GOAL_CONTINUATIONS
        )

        return {
            "max_steps": max_steps,
            "goal_max_steps": goal_max_steps,
            "max_tokens": max_tokens,
            "wrap_up_max_tokens": wrap_up_max_tokens,
            "temperature": temperature,
            "max_truncation_continuations": max_trunc,
            "max_goal_continuations": max_goal_cont,
            "max_emergency_compactions": max_emerg,
            "repeat_warn_threshold": repeat_warn,
            "repeat_break_threshold": repeat_break,
        }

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
        plan = await asyncio.to_thread(st.engine.on_turn, wrap_meta)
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
            eff_max_steps = max(eff_max_steps, settings["goal_max_steps"])
        eff_max_tokens: int = settings["max_tokens"]
        eff_wrap_up_max_tokens: int = settings["wrap_up_max_tokens"]
        eff_temperature: float = settings["temperature"]
        eff_max_trunc_cont: int = settings["max_truncation_continuations"]
        eff_max_goal_cont: int = settings["max_goal_continuations"]
        eff_max_emerg_comp: int = settings["max_emergency_compactions"]
        eff_repeat_warn: int = settings["repeat_warn_threshold"]
        eff_repeat_break: int = settings["repeat_break_threshold"]

        tools_schema = st.registry.schema()
        pending_user: list[dict[str, Any]] = [
            {"role": "user", "content": build_user_message_content(prompt, image_blocks)}
        ]
        step_cursor = base_step
        last_prompt_tokens = 0
        emergency_compactions = 0
        truncation_continuations = 0
        goal_continuations = 0
        last_fail_call_key: tuple[str, str] | None = None
        consec_same_call_fails = 0
        last_fail_error_sig: tuple[str, str] | None = None
        consec_same_error_fails = 0
        completed_normally = False

        for loop_idx in range(eff_max_steps):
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
                        plan = await asyncio.to_thread(
                            st.engine.compact, _EMERGENCY_COMPACT_INSTRUCTIONS
                        )
                        self._emit_fold_if_needed(st, turn_id, plan)
                        if plan is not None and plan.action != "HOLD":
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
            completed_asst: dict[str, Any] = {
                "turn_id": turn_id,
                "item_id": asst_item_id,
                "kind": "assistant_message",
                "status": "completed",
                "text": resp.text,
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
                plan = await asyncio.to_thread(st.engine.on_turn, meta)
                self._emit_fold_if_needed(st, turn_id, plan)
                self._emit_telemetry(
                    st,
                    turn_id,
                    resp,
                    output_tps=output_tps,
                    generation_ms=generation_ms,
                    ttft_ms=ttft_ms,
                )
                last_prompt_tokens = resp.prompt_tokens
                step_cursor += 1
                st.turn_index = max(st.turn_index, step_cursor - 1)

                if (
                    is_truncated
                    and truncation_continuations < eff_max_trunc_cont
                    and (loop_idx + 1) < eff_max_steps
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
                    and (loop_idx + 1) < eff_max_steps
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
                    notice_plan = await asyncio.to_thread(st.engine.on_turn, notice_meta)
                    self._emit_fold_if_needed(st, turn_id, notice_plan)
                    step_cursor += 1
                    st.turn_index = max(st.turn_index, step_cursor - 1)

                completed_normally = True
                break

            # Execute tool calls sequentially through kernel approval + archive.
            # If cancellation or an exception interrupts mid-batch, append synthetic
            # cancelled tool results for all remaining tool_call_ids so the canonical
            # ledger never contains unmatched assistant.tool_calls.
            truncation_continuations = 0
            tool_metas: list[TurnMeta] = []
            repeat_breaker_tripped = False
            breaker_info: tuple[str, int, str] | None = None
            appended_count = 0
            in_flight_item_id: str | None = None
            in_flight_tc: Any = None

            try:
                for idx, tc in enumerate(resp.tool_calls):
                    tc_item_id = _uid("itm")
                    self.kernel._emit(
                        st.thread_id,
                        "item.started",
                        {
                            "turn_id": turn_id,
                            "item_id": tc_item_id,
                            "kind": "tool_call",
                            "status": "running",
                            "tool_name": tc.name,
                            "args": tc.arguments,
                        },
                    )
                    in_flight_item_id = tc_item_id
                    in_flight_tc = tc
                    parse_error = getattr(tc, "parse_error", None)
                    if parse_error:
                        err_msg = _format_malformed_args_error(tc, truncated=is_truncated)
                        res_dict: dict[str, Any] = {
                            "ok": False,
                            "exit_code": 1,
                            "error": err_msg,
                            "output": err_msg,
                            "parse_error": str(parse_error),
                        }
                        item_status = "failed"
                        cmd_summary = str(getattr(tc, "raw_arguments", None) or "")[:200]
                    else:
                        try:
                            res = await self.kernel._execute_tool(
                                st, turn_id, tc.name, tc.arguments
                            )
                            res_dict = res.to_dict() if hasattr(res, "to_dict") else dict(res)
                            item_status = "completed"
                        except RpcError as exc:
                            is_sec = exc.code in SECURITY_RPC_CODES
                            prefix = (
                                "[Security / Permission Blocked]"
                                if is_sec
                                else "[Tool Execution Error]"
                            )
                            msg = exc.message
                            res_dict = {
                                "ok": False,
                                "exit_code": 126 if is_sec else 1,
                                "error": msg,
                                "output": (
                                    f"{prefix} `{tc.name}` failed: {msg}. "
                                    "Choose a permitted alternative or explain the issue to "
                                    "the user."
                                ),
                            }
                            item_status = "failed"
                        cmd_summary = json.dumps(tc.arguments, ensure_ascii=False)[:200]

                    out_text = str(res_dict.get("output") or res_dict.get("error") or "")
                    step_num = step_cursor if idx == 0 else (step_cursor + idx)
                    ok = bool(res_dict.get("ok", res_dict.get("exit_code", 0) == 0))
                    exit_code = int(res_dict.get("exit_code", 0) or 0)
                    meta = TurnMeta(
                        step=step_num,
                        tool_indices=[idx],
                        commands=[cmd_summary],
                        returncodes=[exit_code],
                        raw_chars=len(out_text) + (len(resp.text) if idx == 0 else 0),
                        has_error=not ok,
                        is_edit=bool(res_dict.get("is_edit")),
                        file_paths=list(res_dict.get("file_paths") or []),
                        tool_name=tc.name,
                        ok=ok,
                    )
                    tool_metas.append(meta)
                    self.kernel.archive.archive_step(st.thread_id, meta, out_text)
                    spill_chars = getattr(
                        self.kernel, "tool_output_spill_chars", DEFAULT_TOOL_OUTPUT_SPILL_CHARS
                    )
                    llm_out_text, spilled = spill_tool_output(
                        out_text,
                        thread_id=st.thread_id,
                        step_num=step_num,
                        tool_name=tc.name,
                        max_chars=int(spill_chars),
                    )

                    if ok:
                        last_fail_call_key = None
                        consec_same_call_fails = 0
                        last_fail_error_sig = None
                        consec_same_error_fails = 0
                    else:
                        call_key = _canonical_tool_call_key(tc)
                        if call_key == last_fail_call_key:
                            consec_same_call_fails += 1
                        else:
                            last_fail_call_key = call_key
                            consec_same_call_fails = 1

                        error_sig = _normalize_error_sig(tc.name, out_text)
                        if error_sig is not None and error_sig == last_fail_error_sig:
                            consec_same_error_fails += 1
                        else:
                            last_fail_error_sig = error_sig
                            consec_same_error_fails = 1 if error_sig is not None else 0

                        repeat_count = max(consec_same_call_fails, consec_same_error_fails)
                        if repeat_count >= eff_repeat_break:
                            repeat_breaker_tripped = True
                            breaker_info = (tc.name, repeat_count, out_text.strip()[:300])
                            llm_out_text = (
                                f"{llm_out_text}\n\n"
                                f"[Loop Guard: Stopping after {repeat_count} consecutive identical "
                                f"failures calling '{tc.name}'.]"
                            )
                        elif repeat_count >= eff_repeat_warn:
                            llm_out_text = (
                                f"{llm_out_text}\n\n"
                                f"[Loop Guard: You have repeated this failing '{tc.name}' action "
                                f"{repeat_count} times in a row with the same failure. Stop repeating "
                                "the same call—inspect the error, try a different approach, or explain "
                                "the blocker to the user.]"
                            )

                    if is_truncated and not parse_error and idx == len(resp.tool_calls) - 1:
                        llm_out_text = (
                            f"{llm_out_text}\n\n"
                            "[Note: Previous response hit max_tokens; keep subsequent edits or "
                            "tool calls compact.]"
                        )

                    self.kernel._emit(
                        st.thread_id,
                        "item.completed",
                        {
                            "turn_id": turn_id,
                            "item_id": tc_item_id,
                            "kind": "tool_call",
                            "status": item_status,
                            "tool_name": tc.name,
                            "args": tc.arguments,
                            "result": res_dict,
                            "archived_step_id": step_num,
                            "spilled": spilled,
                        },
                    )
                    in_flight_item_id = None
                    in_flight_tc = None
                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tc.id or f"call_{idx}",
                        "name": tc.name,
                        "content": llm_out_text,
                    }
                    st.engine.append_turn(
                        {
                            "messages": [*turn_messages, tool_msg] if idx == 0 else [tool_msg],
                            "raw_output": out_text,
                        },
                        meta,
                    )
                    turn_messages.append(tool_msg)
                    appended_count = idx + 1
            except BaseException as exc:
                cancel_text = "[Cancelled before execution]"
                is_cancel = isinstance(exc, asyncio.CancelledError)
                if in_flight_item_id is not None and in_flight_tc is not None:
                    try:
                        self.kernel._emit(
                            st.thread_id,
                            "item.completed",
                            {
                                "turn_id": turn_id,
                                "item_id": in_flight_item_id,
                                "kind": "tool_call",
                                "status": "cancelled" if is_cancel else "failed",
                                "tool_name": in_flight_tc.name,
                                "args": in_flight_tc.arguments,
                                "result": {
                                    "ok": False,
                                    "exit_code": -1,
                                    "error": cancel_text,
                                    "output": cancel_text,
                                },
                            },
                        )
                    except Exception:  # noqa: BLE001
                        pass
                for rem_idx in range(appended_count, len(resp.tool_calls)):
                    rem_tc = resp.tool_calls[rem_idx]
                    rem_id = rem_tc.id or f"call_{rem_idx}"
                    cancel_msg = {
                        "role": "tool",
                        "tool_call_id": rem_id,
                        "name": rem_tc.name,
                        "content": cancel_text,
                    }
                    cancel_meta = TurnMeta(
                        step=step_cursor + rem_idx,
                        tool_indices=[rem_idx],
                        commands=[],
                        returncodes=[-1],
                        raw_chars=len(cancel_text) + (len(resp.text) if rem_idx == 0 else 0),
                        has_error=True,
                        tool_name=rem_tc.name,
                        ok=False,
                    )
                    msgs_to_append = (
                        [*turn_messages, cancel_msg]
                        if (appended_count == 0 and rem_idx == 0)
                        else [cancel_msg]
                    )
                    st.engine.append_turn(
                        {"messages": msgs_to_append, "raw_output": cancel_text},
                        cancel_meta,
                    )
                st.turn_index = max(
                    st.turn_index,
                    step_cursor + len(resp.tool_calls) - (1 if loop_idx == 0 else 0),
                )
                try:
                    self.kernel.store.update_thread(
                        st.thread_id, horizon_step=st.engine.horizon_step
                    )
                except Exception:  # noqa: BLE001
                    pass
                raise

            step_cursor += len(tool_metas)
            st.turn_index = max(st.turn_index, step_cursor - (1 if loop_idx == 0 else 0))
            plan = await asyncio.to_thread(st.engine.on_turn, tool_metas[-1])
            self._emit_fold_if_needed(st, turn_id, plan)
            self._emit_telemetry(
                st,
                turn_id,
                resp,
                output_tps=output_tps,
                generation_ms=generation_ms,
                ttft_ms=ttft_ms,
            )
            last_prompt_tokens = resp.prompt_tokens

            if repeat_breaker_tripped:
                b_tool, b_count, b_err = breaker_info or (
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
                breaker_plan = await asyncio.to_thread(st.engine.on_turn, breaker_meta)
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
        _ = last_prompt_tokens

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


__all__ = ["AgentLoop", "make_summarize_fn"]
