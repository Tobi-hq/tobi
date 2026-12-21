"""Wave-based parallel tool executor, loop guard, and cancellation recovery."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

from tobi_core.types import TurnMeta

from ..errors import SECURITY_RPC_CODES, RpcError
from ..tools.registry import _OFFLOAD_SYNC_TOOLS
from .agent_loop_helpers import (
    _canonical_tool_call_key,
    _format_malformed_args_error,
    _normalize_error_sig,
    _partition_tool_calls,
    _uid,
)
from .lazy_context import DEFAULT_TOOL_OUTPUT_SPILL_CHARS, spill_tool_output


@dataclass
class LoopGuardState:
    """Tracks consecutive identical failing tool calls/errors across loop steps."""

    last_fail_call_key: tuple[str, str] | None = None
    consec_same_call_fails: int = 0
    last_fail_error_sig: tuple[str, str] | None = None
    consec_same_error_fails: int = 0

    def record(
        self,
        tc: Any,
        ok: bool,
        out_text: str,
        llm_out_text: str,
        *,
        warn_threshold: int,
        break_threshold: int,
    ) -> tuple[bool, tuple[str, int, str] | None, str]:
        """Update consecutive failure counters and return ``(tripped, breaker_info, text)``."""
        if ok:
            self.last_fail_call_key = None
            self.consec_same_call_fails = 0
            self.last_fail_error_sig = None
            self.consec_same_error_fails = 0
            return False, None, llm_out_text

        call_key = _canonical_tool_call_key(tc)
        if call_key == self.last_fail_call_key:
            self.consec_same_call_fails += 1
        else:
            self.last_fail_call_key = call_key
            self.consec_same_call_fails = 1

        error_sig = _normalize_error_sig(tc.name, out_text)
        if error_sig is not None and error_sig == self.last_fail_error_sig:
            self.consec_same_error_fails += 1
        else:
            self.last_fail_error_sig = error_sig
            self.consec_same_error_fails = 1 if error_sig is not None else 0

        repeat_count = max(self.consec_same_call_fails, self.consec_same_error_fails)
        if repeat_count >= break_threshold:
            breaker_info = (tc.name, repeat_count, out_text.strip()[:300])
            annotated = (
                f"{llm_out_text}\n\n"
                f"[Loop Guard: Stopping after {repeat_count} consecutive identical "
                f"failures calling '{tc.name}'.]"
            )
            return True, breaker_info, annotated

        if repeat_count >= warn_threshold:
            annotated = (
                f"{llm_out_text}\n\n"
                f"[Loop Guard: You have repeated this failing '{tc.name}' action "
                f"{repeat_count} times in a row with the same failure. Stop repeating "
                "the same call—inspect the error, try a different approach, or explain "
                "the blocker to the user.]"
            )
            return False, None, annotated

        return False, None, llm_out_text


@dataclass
class ToolBatchOutcome:
    """Result summary produced after executing one LLM response's tool call batch."""

    tool_metas: list[TurnMeta] = field(default_factory=list)
    repeat_breaker_tripped: bool = False
    breaker_info: tuple[str, int, str] | None = None


async def execute_tool_batch(
    *,
    kernel: Any,
    st: Any,
    turn_id: str,
    resp: Any,
    turn_messages: list[dict[str, Any]],
    step_cursor: int,
    loop_idx: int,
    is_truncated: bool,
    eff_max_parallel: int,
    eff_repeat_warn: int,
    eff_repeat_break: int,
    guard_state: LoopGuardState,
) -> ToolBatchOutcome:
    """Execute ``resp.tool_calls`` in safe parallel/serial waves and commit ledger entries."""
    tool_metas: list[TurnMeta] = []
    repeat_breaker_tripped = False
    breaker_info: tuple[str, int, str] | None = None
    appended_count = 0
    in_flight_items: dict[int, tuple[str, Any]] = {}
    completed_wave_results: dict[int, dict[str, Any]] = {}
    is_safe_fn = getattr(st.registry, "is_concurrency_safe", None)
    needs_approval_fn = getattr(kernel, "_needs_approval", None)
    spill_chars = int(getattr(kernel, "tool_output_spill_chars", DEFAULT_TOOL_OUTPUT_SPILL_CHARS))
    resp_text_len = len(resp.text)

    def _can_run_parallel(_idx: int, _tc: Any) -> bool:
        if eff_max_parallel <= 1:
            return False
        if getattr(_tc, "parse_error", None):
            return False
        if not callable(is_safe_fn) or not is_safe_fn(_tc.name, _tc.arguments):
            return False
        if callable(needs_approval_fn) and needs_approval_fn(st, _tc.name, _tc.arguments)[0]:
            return False
        return True

    async def _run_one_call(
        idx: int,
        tc: Any,
        tc_item_id: str,
        *,
        offload_sync: bool,
        sem: asyncio.Semaphore | None,
    ) -> dict[str, Any]:
        async def _exec() -> dict[str, Any]:
            parse_error = getattr(tc, "parse_error", None)
            result_images: list[dict[str, Any]] = []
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
                tok = _OFFLOAD_SYNC_TOOLS.set(offload_sync)
                st._active_tool_use_id = tc.id or tc_item_id
                try:
                    res = await kernel._execute_tool(st, turn_id, tc.name, tc.arguments)
                    raw_imgs = getattr(res, "images", None)
                    if isinstance(raw_imgs, list):
                        for img in raw_imgs:
                            if (
                                isinstance(img, dict)
                                and img.get("type") == "image"
                                and img.get("base64")
                            ):
                                result_images.append(
                                    {
                                        "type": "image",
                                        "mime_type": str(img.get("mime_type") or "image/png"),
                                        "base64": str(img.get("base64") or ""),
                                    }
                                )
                    res_dict = res.to_dict() if hasattr(res, "to_dict") else dict(res)
                    item_status = "completed"
                except RpcError as exc:
                    is_sec = exc.code in SECURITY_RPC_CODES
                    prefix = (
                        "[Security / Permission Blocked]" if is_sec else "[Tool Execution Error]"
                    )
                    msg = exc.message
                    res_dict = {
                        "ok": False,
                        "exit_code": 126 if is_sec else 1,
                        "error": msg,
                        "output": (
                            f"{prefix} `{tc.name}` failed: {msg}. "
                            "Choose a permitted alternative or explain the issue to the user."
                        ),
                    }
                    item_status = "failed"
                finally:
                    st._active_tool_use_id = None
                    _OFFLOAD_SYNC_TOOLS.reset(tok)
                cmd_summary = json.dumps(tc.arguments, ensure_ascii=False)[:200]

            out_text = str(res_dict.get("output") or res_dict.get("error") or "")
            step_num = step_cursor + idx
            ok = bool(res_dict.get("ok", res_dict.get("exit_code", 0) == 0))
            exit_code = int(res_dict.get("exit_code", 0) or 0)
            meta = TurnMeta(
                step=step_num,
                tool_indices=[idx],
                commands=[cmd_summary],
                returncodes=[exit_code],
                raw_chars=len(out_text) + (resp_text_len if idx == 0 else 0),
                has_error=not ok,
                is_edit=bool(res_dict.get("is_edit")),
                file_paths=list(res_dict.get("file_paths") or []),
                tool_name=tc.name,
                ok=ok,
            )
            kernel.archive.archive_step(st.thread_id, meta, out_text)
            eff_spill_chars = spill_chars
            spill_kwargs: dict[str, Any] = {}
            if tc.name in ("ptc_exec", "project_tool"):
                from ..tools.structured_compress import PTC_OUTER_MAX_BYTES

                eff_spill_chars = max(spill_chars, PTC_OUTER_MAX_BYTES)
                spill_kwargs["head_chars"] = max(4_000, eff_spill_chars // 2)
                spill_kwargs["tail_chars"] = max(3_000, eff_spill_chars // 3)
            llm_out_text, spilled = spill_tool_output(
                out_text,
                thread_id=st.thread_id,
                step_num=step_num,
                tool_name=tc.name,
                max_chars=eff_spill_chars,
                **spill_kwargs,
            )
            hook_runner = getattr(kernel, "agent_hook_runner", None)
            if (
                not parse_error
                and hook_runner is not None
                and hook_runner.has_handlers("PostToolUse")
            ):
                spec_getter = getattr(st.registry, "get", None)
                tool_spec = spec_getter(tc.name) if callable(spec_getter) else None
                tool_source = str(getattr(tool_spec, "source", "") or "")
                post_dec = await hook_runner.run_post_tool_use(
                    session_id=st.thread_id,
                    cwd=st.workspace_root,
                    tool_use_id=tc.id or tc_item_id,
                    tool_name=tc.name,
                    tool_input=dict(tc.arguments or {}),
                    tool_result=res_dict,
                    tool_source=tool_source,
                )
                if post_dec.additional_contexts:
                    extra_ctx = "\n\n".join(post_dec.additional_contexts)
                    llm_out_text = f"{llm_out_text}\n\n[Plugin Hook Context]\n{extra_ctx}"
            event_res_dict = res_dict
            if (
                tc.name in ("ptc_exec", "project_tool")
                and isinstance(res_dict.get("output"), str)
                and len(res_dict["output"]) > 24_000
            ):
                event_res_dict = dict(res_dict)
                event_res_dict["output"] = llm_out_text[:24_000]
            kernel._emit(
                st.thread_id,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": tc_item_id,
                    "kind": "tool_call",
                    "status": item_status,
                    "tool_name": tc.name,
                    "args": tc.arguments,
                    "result": event_res_dict,
                    "archived_step_id": step_num,
                    "spilled": spilled,
                },
            )
            in_flight_items.pop(idx, None)
            item_res = {
                "idx": idx,
                "tc": tc,
                "out_text": out_text,
                "llm_out_text": llm_out_text,
                "images": result_images,
                "ok": ok,
                "meta": meta,
                "parse_error": parse_error,
            }
            completed_wave_results[idx] = item_res
            return item_res

        if sem is not None:
            async with sem:
                return await _exec()
        return await _exec()

    try:
        waves = _partition_tool_calls(list(resp.tool_calls), _can_run_parallel)
        for is_parallel_wave, wave in waves:
            if is_parallel_wave and len(wave) > 1:
                started_wave: list[tuple[int, Any, str]] = []
                for idx, tc in wave:
                    tc_item_id = _uid("itm")
                    kernel._emit(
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
                    in_flight_items[idx] = (tc_item_id, tc)
                    started_wave.append((idx, tc, tc_item_id))
                sem = asyncio.Semaphore(eff_max_parallel)
                active_tasks = [
                    asyncio.create_task(
                        _run_one_call(idx, tc, tc_item_id, offload_sync=True, sem=sem)
                    )
                    for idx, tc, tc_item_id in started_wave
                ]
                try:
                    wave_results = await asyncio.gather(*active_tasks)
                except BaseException:
                    for t in active_tasks:
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(*active_tasks, return_exceptions=True)
                    raise
            else:
                wave_results = []
                for idx, tc in wave:
                    tc_item_id = _uid("itm")
                    kernel._emit(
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
                    in_flight_items[idx] = (tc_item_id, tc)
                    wave_results.append(
                        await _run_one_call(idx, tc, tc_item_id, offload_sync=False, sem=None)
                    )

            wave_results.sort(key=lambda r: r["idx"])
            for item_res in wave_results:
                idx = item_res["idx"]
                tc = item_res["tc"]
                out_text = item_res["out_text"]
                llm_out_text = item_res["llm_out_text"]
                ok = item_res["ok"]
                meta = item_res["meta"]
                parse_error = item_res["parse_error"]
                tool_metas.append(meta)

                tripped, info, llm_out_text = guard_state.record(
                    tc,
                    ok,
                    out_text,
                    llm_out_text,
                    warn_threshold=eff_repeat_warn,
                    break_threshold=eff_repeat_break,
                )
                if tripped:
                    repeat_breaker_tripped = True
                    breaker_info = info

                if is_truncated and not parse_error and idx == len(resp.tool_calls) - 1:
                    llm_out_text = (
                        f"{llm_out_text}\n\n"
                        "[Note: Previous response hit max_tokens; keep subsequent edits or "
                        "tool calls compact.]"
                    )

                item_images = item_res.get("images") or []
                tool_content: Any = (
                    [{"type": "text", "text": llm_out_text}, *item_images]
                    if item_images
                    else llm_out_text
                )
                tool_msg = {
                    "role": "tool",
                    "tool_call_id": tc.id or f"call_{idx}",
                    "name": tc.name,
                    "content": tool_content,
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
        for _idx_rem, (rem_item_id, rem_tc) in sorted(in_flight_items.items()):
            try:
                kernel._emit(
                    st.thread_id,
                    "item.completed",
                    {
                        "turn_id": turn_id,
                        "item_id": rem_item_id,
                        "kind": "tool_call",
                        "status": "cancelled" if is_cancel else "failed",
                        "tool_name": rem_tc.name,
                        "args": rem_tc.arguments,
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
            done_res = completed_wave_results.get(rem_idx)
            if done_res is not None:
                done_images = done_res.get("images") or []
                done_content: Any = (
                    [{"type": "text", "text": done_res["llm_out_text"]}, *done_images]
                    if done_images
                    else done_res["llm_out_text"]
                )
                rem_msg = {
                    "role": "tool",
                    "tool_call_id": rem_id,
                    "name": rem_tc.name,
                    "content": done_content,
                }
                rem_meta = done_res["meta"]
                rem_raw = done_res["out_text"]
            else:
                rem_msg = {
                    "role": "tool",
                    "tool_call_id": rem_id,
                    "name": rem_tc.name,
                    "content": cancel_text,
                }
                rem_meta = TurnMeta(
                    step=step_cursor + rem_idx,
                    tool_indices=[rem_idx],
                    commands=[],
                    returncodes=[-1],
                    raw_chars=len(cancel_text) + (resp_text_len if rem_idx == 0 else 0),
                    has_error=True,
                    tool_name=rem_tc.name,
                    ok=False,
                )
                rem_raw = cancel_text
            msgs_to_append = (
                [*turn_messages, rem_msg] if (appended_count == 0 and rem_idx == 0) else [rem_msg]
            )
            st.engine.append_turn(
                {"messages": msgs_to_append, "raw_output": rem_raw},
                rem_meta,
            )
        st.turn_index = max(
            st.turn_index,
            step_cursor + len(resp.tool_calls) - (1 if loop_idx == 0 else 0),
        )
        try:
            kernel.store.update_thread(st.thread_id, horizon_step=st.engine.horizon_step)
        except Exception:  # noqa: BLE001
            pass
        raise

    return ToolBatchOutcome(
        tool_metas=tool_metas,
        repeat_breaker_tripped=repeat_breaker_tripped,
        breaker_info=breaker_info,
    )
