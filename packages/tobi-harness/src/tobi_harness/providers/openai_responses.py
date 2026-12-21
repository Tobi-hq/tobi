"""Native OpenAI Responses API (``/v1/responses``) transport.

Supports ``prompt_cache_key`` affinity, preserved reasoning items,
``input_tokens_details.cached_tokens``, and ``function_call`` /
``function_call_output`` items.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from .quota import record_provider_response_headers
from .retry import (
    classify_stream_error,
    read_json_with_retry,
    resolve_timeout_s,
    retry_kwargs_from_config,
    stream_with_retry,
)
from .sse import bridge_dual_sync_stream, is_json_content_type, iter_sse_events
from .types import (
    ProviderConfig,
    ProviderRequest,
    ProviderResponse,
    ToolCallRequest,
    apply_extra_headers,
    apply_protocol_payload_options,
    apply_provider_session_headers,
    parse_tool_arguments,
    resolve_endpoint_url,
)


def _to_responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role", "user")
        if role == "system":
            continue
        if role == "tool":
            raw_content = m.get("content")
            if isinstance(raw_content, list):
                out_parts: list[dict[str, Any]] = []
                for blk in raw_content:
                    if not isinstance(blk, dict):
                        out_parts.append({"type": "input_text", "text": str(blk)})
                        continue
                    btype = blk.get("type")
                    b64_data = blk.get("base64")
                    if btype == "image" and b64_data:
                        mime = str(blk.get("mime_type") or "image/png")
                        out_parts.append(
                            {
                                "type": "input_image",
                                "image_url": f"data:{mime};base64,{b64_data}",
                            }
                        )
                    elif btype == "text":
                        out_parts.append({"type": "input_text", "text": str(blk.get("text") or "")})
                    else:
                        out_parts.append(dict(blk))
                tool_output: Any = out_parts if out_parts else ""
            else:
                tool_output = str(raw_content or "")
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": m.get("tool_call_id") or "call_0",
                    "output": tool_output,
                }
            )
            continue
        if role == "assistant":
            raw_blocks = m.get("content_blocks")
            native_reasoning: list[dict[str, Any]] = []
            native_messages: list[dict[str, Any]] = []
            native_fcs: list[dict[str, Any]] = []
            if isinstance(raw_blocks, list):
                for blk in raw_blocks:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype == "reasoning":
                        native_reasoning.append(dict(blk))
                    elif btype == "message":
                        native_messages.append(dict(blk))
                    elif btype == "function_call":
                        native_fcs.append(dict(blk))
            items.extend(native_reasoning)
            if m.get("content"):
                items.append(
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": str(m["content"])}],
                    }
                )
            elif native_messages:
                items.extend(native_messages)
            tcs = m.get("tool_calls") or ()
            if tcs:
                for tc in tcs:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments") or "{}"
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": tc.get("id") or "call_0",
                            "name": fn.get("name") or tc.get("name") or "",
                            "arguments": args if isinstance(args, str) else json.dumps(args),
                        }
                    )
            elif native_fcs:
                items.extend(native_fcs)
            continue
        raw_content = m.get("content")
        if isinstance(raw_content, list):
            parts: list[dict[str, Any]] = []
            for blk in raw_content:
                if not isinstance(blk, dict):
                    parts.append({"type": "input_text", "text": str(blk)})
                    continue
                btype = blk.get("type")
                b64_data = blk.get("base64")
                if btype == "image" and b64_data:
                    mime = str(blk.get("mime_type") or "image/png")
                    parts.append(
                        {
                            "type": "input_image",
                            "image_url": f"data:{mime};base64,{b64_data}",
                        }
                    )
                elif btype == "text":
                    parts.append({"type": "input_text", "text": str(blk.get("text") or "")})
                else:
                    parts.append(dict(blk))
            items.append({"type": "message", "role": "user", "content": parts})
        else:
            items.append({"role": "user", "content": str(raw_content or "")})
    return items


_REASONING_MODEL_PREFIXES = ("gpt-5", "gpt-6", "o1", "o3", "o4", "codex")


def _is_reasoning_model(model: str, extra_models: Sequence[str] | None = None) -> bool:
    full = (model or "").strip().lower()
    bare = full.rsplit("/", 1)[-1] if "/" in full else full
    if bare.startswith(_REASONING_MODEL_PREFIXES) or "codex" in bare:
        return True
    for pat in extra_models or ():
        plow = str(pat or "").strip().lower()
        if not plow:
            continue
        if any(ch in plow for ch in "*?["):
            if fnmatch.fnmatchcase(full, plow) or fnmatch.fnmatchcase(bare, plow):
                return True
        elif full.startswith(plow) or bare.startswith(plow):
            return True
    return False


def build_openai_responses_payload(
    req: ProviderRequest,
    *,
    reasoning_models: Sequence[str] | None = None,
    include_encrypted_reasoning: bool | None = None,
) -> dict[str, Any]:
    model = req.model[7:] if req.model.startswith("openai/") else req.model
    payload: dict[str, Any] = {
        "model": model,
        "input": _to_responses_input(req.messages),
        "max_output_tokens": int(req.max_tokens),
        "store": False,
    }
    if req.system_prompt:
        payload["instructions"] = req.system_prompt
    if req.cache_key:
        payload["prompt_cache_key"] = req.cache_key
    if req.effort:
        eff_val = "high" if req.effort == "max" else req.effort
        payload["reasoning"] = {"effort": eff_val}
    if not payload.get("store"):
        should_include = (
            include_encrypted_reasoning
            if include_encrypted_reasoning is not None
            else bool(req.effort or _is_reasoning_model(model, extra_models=reasoning_models))
        )
        if should_include:
            payload["include"] = ["reasoning.encrypted_content"]
    if req.tools:
        payload["tools"] = [
            {
                "type": "function",
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            }
            for t in req.tools
        ]
        if req.disable_tools:
            payload["tool_choice"] = "none"
    return payload


def parse_openai_responses_response(data: dict[str, Any]) -> ProviderResponse:
    texts: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    reasoning_parts: list[str] = []
    output_items = list(data.get("output") or ())
    for item in output_items:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype == "message":
            for c in item.get("content") or ():
                if isinstance(c, dict) and c.get("type") in ("output_text", "text"):
                    texts.append(str(c.get("text") or ""))
        elif itype == "function_call":
            args, raw_arg, parse_err = parse_tool_arguments(item.get("arguments"))
            tool_calls.append(
                ToolCallRequest(
                    id=str(item.get("call_id") or item.get("id") or ""),
                    name=str(item.get("name") or ""),
                    arguments=args,
                    raw_arguments=raw_arg,
                    parse_error=parse_err,
                )
            )
        elif itype == "reasoning":
            for s in item.get("summary") or ():
                if isinstance(s, dict) and s.get("text"):
                    reasoning_parts.append(str(s["text"]))
    if not texts and data.get("output_text"):
        texts.append(str(data["output_text"]))
    u = data.get("usage") or {}
    det = u.get("input_tokens_details") or {}
    cached = int((det.get("cached_tokens") if isinstance(det, dict) else 0) or 0)
    prompt = int(u.get("input_tokens") or 0)
    status = data.get("status")
    incomplete_details = data.get("incomplete_details")
    incomplete_reason = (
        incomplete_details.get("reason") if isinstance(incomplete_details, dict) else None
    )
    if status == "incomplete" and incomplete_reason:
        stop_reason: str | None = str(incomplete_reason)
    elif status is not None:
        stop_reason = str(status)
    else:
        stop_reason = None
    truncated = status == "incomplete" and incomplete_reason == "max_output_tokens"
    return ProviderResponse(
        text="".join(texts),
        tool_calls=tool_calls,
        reasoning_content="\n".join(reasoning_parts) if reasoning_parts else None,
        content_blocks=output_items,
        prompt_tokens=prompt,
        cached_tokens=cached,
        uncached_tokens=max(0, prompt - cached),
        cache_write_tokens=0,
        completion_tokens=int(u.get("output_tokens") or 0),
        raw=data,
        stop_reason=stop_reason,
        truncated=truncated,
    )


def consume_openai_responses_sse(
    events: Iterable[tuple[str | None, str]],
    on_delta: Callable[[str], Any] | None = None,
    on_reasoning_delta: Callable[[str], Any] | None = None,
) -> ProviderResponse:
    """Assemble a :class:`ProviderResponse` from OpenAI Responses SSE events."""
    texts: list[str] = []
    reasoning_parts: list[str] = []
    fc_by_key: dict[str, dict[str, Any]] = {}
    fc_order: list[str] = []
    done_items_by_idx: dict[int, dict[str, Any]] = {}
    completed_resp: dict[str, Any] = {}

    for ev_name, data_str in events:
        if not data_str or data_str == "[DONE]":
            continue
        try:
            obj = json.loads(data_str)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        etype = ev_name or str(obj.get("type") or "")

        if etype == "error" or obj.get("type") == "error":
            raise classify_stream_error(obj.get("error") or obj, raw_body=data_str)
        if etype == "response.failed":
            resp_obj = obj.get("response") if isinstance(obj.get("response"), dict) else {}
            err_obj = resp_obj.get("error") or obj.get("error") or resp_obj or obj
            raise classify_stream_error(err_obj, raw_body=data_str)

        if etype == "response.output_text.delta":
            delta = str(obj.get("delta") or "")
            if delta:
                texts.append(delta)
                if on_delta is not None:
                    on_delta(delta)
        elif etype in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
            delta = str(obj.get("delta") or "")
            if delta:
                reasoning_parts.append(delta)
                if on_reasoning_delta is not None:
                    on_reasoning_delta(delta)
        elif etype == "response.output_item.added":
            item = obj.get("item") or {}
            if isinstance(item, dict) and item.get("type") == "function_call":
                key = str(
                    item.get("id")
                    or item.get("call_id")
                    or obj.get("output_index")
                    or len(fc_order)
                )
                if key not in fc_by_key:
                    fc_order.append(key)
                    fc_by_key[key] = {
                        "id": str(item.get("call_id") or item.get("id") or ""),
                        "name": str(item.get("name") or ""),
                        "args_parts": [str(item["arguments"])] if item.get("arguments") else [],
                    }
        elif etype == "response.function_call_arguments.delta":
            key = str(
                obj.get("item_id") or obj.get("output_index") or (fc_order[-1] if fc_order else "0")
            )
            slot = fc_by_key.get(key)
            if slot is not None:
                slot["args_parts"].append(str(obj.get("delta") or ""))
        elif etype == "response.function_call_arguments.done":
            key = str(
                obj.get("item_id") or obj.get("output_index") or (fc_order[-1] if fc_order else "0")
            )
            slot = fc_by_key.get(key)
            if slot is not None and obj.get("arguments") is not None:
                slot["args_parts"] = [str(obj["arguments"])]
        elif etype == "response.output_item.done":
            item = obj.get("item") or {}
            if isinstance(item, dict):
                out_idx = obj.get("output_index")
                idx_key = int(out_idx) if out_idx is not None else len(done_items_by_idx)
                done_items_by_idx[idx_key] = dict(item)
                if item.get("type") == "function_call":
                    key = str(
                        item.get("id")
                        or item.get("call_id")
                        or obj.get("output_index")
                        or len(fc_order)
                    )
                    if key not in fc_by_key:
                        fc_order.append(key)
                    fc_by_key[key] = {
                        "id": str(item.get("call_id") or item.get("id") or ""),
                        "name": str(item.get("name") or ""),
                        "args_parts": [str(item.get("arguments") or "")],
                    }
                elif item.get("type") == "reasoning" and not reasoning_parts:
                    for s in item.get("summary") or ():
                        if isinstance(s, dict) and s.get("text"):
                            reasoning_parts.append(str(s["text"]))
        elif etype in ("response.completed", "response.incomplete"):
            resp_obj = obj.get("response")
            if isinstance(resp_obj, dict):
                completed_resp = dict(resp_obj)
                if etype == "response.incomplete" and "status" not in completed_resp:
                    completed_resp["status"] = "incomplete"

    done_items = [done_items_by_idx[i] for i in sorted(done_items_by_idx)]

    if completed_resp:
        parsed_done = parse_openai_responses_response(completed_resp)
        if not texts and parsed_done.text:
            texts.append(parsed_done.text)
            if on_delta is not None:
                on_delta(parsed_done.text)
    else:
        parsed_done = ProviderResponse()

    # Preserve reasoning/output items from response.output_item.done when response.completed
    # omits them (e.g. empty output list or truncated stream).
    if parsed_done.content_blocks:
        has_reasoning_in_done = any(
            isinstance(b, dict) and b.get("type") == "reasoning" for b in parsed_done.content_blocks
        )
        streamed_reasoning_items = [
            b for b in done_items if isinstance(b, dict) and b.get("type") == "reasoning"
        ]
        if not has_reasoning_in_done and streamed_reasoning_items:
            content_blocks = [*streamed_reasoning_items, *parsed_done.content_blocks]
        else:
            content_blocks = list(parsed_done.content_blocks)
    else:
        content_blocks = done_items

    if completed_resp and not fc_order and parsed_done.tool_calls:
        return ProviderResponse(
            text="".join(texts),
            tool_calls=parsed_done.tool_calls,
            reasoning_content="".join(reasoning_parts) or parsed_done.reasoning_content,
            content_blocks=content_blocks,
            prompt_tokens=parsed_done.prompt_tokens,
            cached_tokens=parsed_done.cached_tokens,
            uncached_tokens=parsed_done.uncached_tokens,
            cache_write_tokens=parsed_done.cache_write_tokens,
            completion_tokens=parsed_done.completion_tokens,
            raw=completed_resp,
            stop_reason=parsed_done.stop_reason,
            truncated=parsed_done.truncated,
        )

    tool_calls: list[ToolCallRequest] = []
    for key in fc_order:
        slot = fc_by_key[key]
        raw_args = "".join(slot["args_parts"])
        args, raw_arg, parse_err = parse_tool_arguments(raw_args)
        tool_calls.append(
            ToolCallRequest(
                id=slot["id"],
                name=slot["name"],
                arguments=args,
                raw_arguments=raw_arg,
                parse_error=parse_err,
            )
        )

    return ProviderResponse(
        text="".join(texts),
        tool_calls=tool_calls,
        reasoning_content="".join(reasoning_parts) or parsed_done.reasoning_content,
        content_blocks=content_blocks,
        prompt_tokens=parsed_done.prompt_tokens,
        cached_tokens=parsed_done.cached_tokens,
        uncached_tokens=parsed_done.uncached_tokens,
        cache_write_tokens=parsed_done.cache_write_tokens,
        completion_tokens=parsed_done.completion_tokens,
        raw=completed_resp,
        stop_reason=parsed_done.stop_reason,
        truncated=parsed_done.truncated,
    )


class OpenAIResponsesTransport:
    """Native OpenAI Responses API (``/v1/responses``) transport."""

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        self.url = resolve_endpoint_url(
            config.api_base,
            "/responses",
            config.protocol_options,
        )
        self._fallback_session_id = f"tobi-{uuid.uuid4().hex[:16]}"

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        opts = (
            self.config.protocol_options if isinstance(self.config.protocol_options, dict) else {}
        )
        if opts.get("force_stream"):
            return self.complete_stream_sync(req)
        payload = apply_protocol_payload_options(
            build_openai_responses_payload(
                req,
                reasoning_models=self.config.reasoning_models,
                include_encrypted_reasoning=self.config.include_encrypted_reasoning,
            ),
            self.config,
            req,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        apply_provider_session_headers(
            headers,
            self.config,
            req,
            fallback_session_id=self._fallback_session_id,
        )
        apply_extra_headers(headers, self.config)

        def _make_req() -> urllib.request.Request:
            return urllib.request.Request(
                self.url,
                data=body,
                headers=headers,
                method="POST",
            )

        data = read_json_with_retry(
            _make_req,
            timeout_s=resolve_timeout_s(req.timeout_s, self.config),
            on_response=lambda resp: record_provider_response_headers(
                self.config.provider, getattr(resp, "headers", None)
            ),
            **retry_kwargs_from_config(self.config),
        )
        return parse_openai_responses_response(data)

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        return await asyncio.to_thread(self.complete_sync, req)

    def complete_stream_sync(
        self,
        req: ProviderRequest,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        payload = apply_protocol_payload_options(
            {
                **build_openai_responses_payload(
                    req,
                    reasoning_models=self.config.reasoning_models,
                    include_encrypted_reasoning=self.config.include_encrypted_reasoning,
                ),
                "stream": True,
            },
            self.config,
            req,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        apply_provider_session_headers(
            headers,
            self.config,
            req,
            fallback_session_id=self._fallback_session_id,
        )
        apply_extra_headers(headers, self.config)

        def _make_req() -> urllib.request.Request:
            return urllib.request.Request(
                self.url,
                data=body,
                headers=headers,
                method="POST",
            )

        def _consume(
            resp: Any,
            emit_delta: Callable[[str], Any] | None,
            emit_reasoning: Callable[[str], Any] | None,
        ) -> ProviderResponse:
            record_provider_response_headers(self.config.provider, getattr(resp, "headers", None))
            if is_json_content_type(resp):
                parsed = parse_openai_responses_response(json.loads(resp.read().decode("utf-8")))
                if parsed.reasoning_content and emit_reasoning is not None:
                    emit_reasoning(parsed.reasoning_content)
                if parsed.text and emit_delta is not None:
                    emit_delta(parsed.text)
                return parsed
            return consume_openai_responses_sse(
                iter_sse_events(resp),
                on_delta=emit_delta,
                on_reasoning_delta=emit_reasoning,
            )

        return stream_with_retry(
            _make_req,
            _consume,
            timeout_s=resolve_timeout_s(req.timeout_s, self.config),
            on_delta=on_delta,
            on_reasoning_delta=on_reasoning_delta,
            **retry_kwargs_from_config(self.config),
        )

    async def complete_stream(
        self,
        req: ProviderRequest,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        return await bridge_dual_sync_stream(
            lambda emit, emit_r: self.complete_stream_sync(req, emit, emit_r),
            on_delta=on_delta,
            on_reasoning_delta=on_reasoning_delta,
        )


__all__ = [
    "OpenAIResponsesTransport",
    "build_openai_responses_payload",
    "consume_openai_responses_sse",
    "parse_openai_responses_response",
]
