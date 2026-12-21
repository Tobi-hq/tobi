"""Native OpenAI Chat Completions API (``/v1/chat/completions``) transport.

Targets DeepSeek, OpenRouter, Qwen, Kimi, GLM, Together, vLLM, SGLang, Ollama,
and standard Chat Completions endpoints. Preserves ``reasoning_content``, parses
``usage.prompt_tokens_details.cached_tokens``, and supports vLLM ``extra_body``
/ prefill hints.
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
import uuid
from collections.abc import Callable, Iterable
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


def _to_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def _serialize_openai_chat_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    parts: list[dict[str, Any]] = []
    for blk in content:
        if not isinstance(blk, dict):
            parts.append({"type": "text", "text": str(blk)})
            continue
        btype = blk.get("type")
        b64_data = blk.get("base64")
        if btype == "image" and b64_data:
            mime = str(blk.get("mime_type") or "image/png")
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64_data}"},
                }
            )
        else:
            parts.append(dict(blk))
    return parts


def build_openai_chat_payload(req: ProviderRequest) -> dict[str, Any]:
    model = req.model[7:] if req.model.startswith("openai/") else req.model
    msgs: list[dict[str, Any]] = []
    if req.system_prompt:
        msgs.append({"role": "system", "content": req.system_prompt})
    pending_tool_images: list[dict[str, Any]] = []

    def _flush_pending_tool_images() -> None:
        if not pending_tool_images:
            return
        msgs.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "[Image(s) returned by the preceding tool call(s)]",
                    },
                    *pending_tool_images,
                ],
            }
        )
        pending_tool_images.clear()

    for m in req.messages:
        role = m.get("role")
        if role != "tool":
            _flush_pending_tool_images()
        clean: dict[str, Any] = {
            k: m[k]
            for k in ("role", "content", "tool_calls", "tool_call_id", "name", "reasoning_content")
            if k in m
        }
        if role == "tool" and isinstance(clean.get("content"), list):
            text_chunks: list[str] = []
            for blk in clean["content"]:
                if not isinstance(blk, dict):
                    text_chunks.append(str(blk))
                    continue
                btype = blk.get("type")
                b64_data = blk.get("base64")
                if btype == "image" and b64_data:
                    mime = str(blk.get("mime_type") or "image/png")
                    pending_tool_images.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64_data}"},
                        }
                    )
                else:
                    text_chunks.append(str(blk.get("text") or ""))
            clean["content"] = "\n".join(c for c in text_chunks if c)
        elif "content" in clean:
            clean["content"] = _serialize_openai_chat_content(clean["content"])
        msgs.append(clean)
    _flush_pending_tool_images()
    if req.prefill_text:
        msgs.append({"role": "assistant", "content": req.prefill_text})
    payload: dict[str, Any] = {
        "model": model,
        "messages": msgs,
        "max_tokens": int(req.max_tokens),
        "temperature": float(req.temperature),
        "stream": False,
    }
    if req.tools:
        payload["tools"] = _to_openai_tools(req.tools)
        if req.disable_tools:
            payload["tool_choice"] = "none"
    if req.effort:
        payload["reasoning_effort"] = "high" if req.effort == "max" else req.effort
    if req.extra_body:
        payload.update(req.extra_body)
    return payload


def parse_openai_chat_response(data: dict[str, Any]) -> ProviderResponse:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    tool_calls: list[ToolCallRequest] = []
    for tc in msg.get("tool_calls") or ():
        fn = tc.get("function") or {}
        args, raw_arg, parse_err = parse_tool_arguments(fn.get("arguments"))
        tool_calls.append(
            ToolCallRequest(
                id=str(tc.get("id") or ""),
                name=str(fn.get("name") or ""),
                arguments=args,
                raw_arguments=raw_arg,
                parse_error=parse_err,
            )
        )
    u = data.get("usage") or {}
    det = u.get("prompt_tokens_details") or {}
    cached = int(
        (det.get("cached_tokens") if isinstance(det, dict) else 0)
        or u.get("prompt_cache_hit_tokens")
        or u.get("cached_tokens")
        or 0
    )
    prompt = int(u.get("prompt_tokens") or 0)
    raw_finish = choice.get("finish_reason")
    stop_reason = str(raw_finish) if raw_finish is not None else None
    return ProviderResponse(
        text=str(msg.get("content") or ""),
        tool_calls=tool_calls,
        reasoning_content=msg.get("reasoning_content"),
        prompt_tokens=prompt,
        cached_tokens=cached,
        uncached_tokens=max(0, prompt - cached),
        cache_write_tokens=0,
        completion_tokens=int(u.get("completion_tokens") or 0),
        raw=data,
        stop_reason=stop_reason,
        truncated=stop_reason == "length",
    )


def consume_openai_chat_sse(
    events: Iterable[tuple[str | None, str]],
    on_delta: Callable[[str], Any] | None = None,
    on_reasoning_delta: Callable[[str], Any] | None = None,
) -> ProviderResponse:
    """Assemble a :class:`ProviderResponse` from OpenAI Chat Completions SSE chunks."""
    texts: list[str] = []
    reasoning_parts: list[str] = []
    tc_by_idx: dict[int, dict[str, Any]] = {}
    usage_obj: dict[str, Any] = {}
    stop_reason: str | None = None

    for _ev, data_str in events:
        if not data_str:
            continue
        if data_str == "[DONE]":
            break
        try:
            chunk = json.loads(data_str)
        except ValueError:
            continue
        if not isinstance(chunk, dict):
            continue
        if chunk.get("error") is not None:
            raise classify_stream_error(chunk["error"], raw_body=data_str)
        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
            usage_obj = chunk["usage"]
        choices = chunk.get("choices") or ()
        if not choices:
            continue
        c0 = choices[0] or {}
        if c0.get("error") is not None:
            raise classify_stream_error(c0["error"], raw_body=data_str)
        if c0.get("finish_reason") is not None:
            stop_reason = str(c0["finish_reason"])
        delta = c0.get("delta") or {}
        if delta.get("content"):
            txt = str(delta["content"])
            texts.append(txt)
            if on_delta is not None:
                on_delta(txt)
        r_txt = delta.get("reasoning_content") or delta.get("reasoning")
        if r_txt:
            r_s = str(r_txt)
            reasoning_parts.append(r_s)
            if on_reasoning_delta is not None:
                on_reasoning_delta(r_s)
        for tc in delta.get("tool_calls") or ():
            if not isinstance(tc, dict):
                continue
            idx = int(tc.get("index", 0) or 0)
            slot = tc_by_idx.setdefault(idx, {"id": "", "name": "", "args_parts": []})
            if tc.get("id"):
                slot["id"] = str(tc["id"])
            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["name"] = str(fn["name"])
            if fn.get("arguments"):
                slot["args_parts"].append(str(fn["arguments"]))

    tool_calls: list[ToolCallRequest] = []
    for idx in sorted(tc_by_idx):
        slot = tc_by_idx[idx]
        raw_args = "".join(slot["args_parts"])
        args, raw_arg, parse_err = parse_tool_arguments(raw_args)
        tool_calls.append(
            ToolCallRequest(
                id=slot["id"] or f"call_{idx}",
                name=slot["name"],
                arguments=args,
                raw_arguments=raw_arg,
                parse_error=parse_err,
            )
        )

    det = usage_obj.get("prompt_tokens_details") or {}
    cached = int(
        (det.get("cached_tokens") if isinstance(det, dict) else 0)
        or usage_obj.get("prompt_cache_hit_tokens")
        or usage_obj.get("cached_tokens")
        or 0
    )
    prompt = int(usage_obj.get("prompt_tokens") or 0)
    return ProviderResponse(
        text="".join(texts),
        tool_calls=tool_calls,
        reasoning_content="".join(reasoning_parts) if reasoning_parts else None,
        prompt_tokens=prompt,
        cached_tokens=cached,
        uncached_tokens=max(0, prompt - cached),
        cache_write_tokens=0,
        completion_tokens=int(usage_obj.get("completion_tokens") or 0),
        raw={"usage": usage_obj} if usage_obj else {},
        stop_reason=stop_reason,
        truncated=stop_reason == "length",
    )


class OpenAIChatTransport:
    """Native OpenAI Chat Completions API (``/v1/chat/completions``) transport."""

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        self.url = resolve_endpoint_url(
            config.api_base,
            "/chat/completions",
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
            build_openai_chat_payload(req),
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
        return parse_openai_chat_response(data)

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
                **build_openai_chat_payload(req),
                "stream": True,
                "stream_options": {"include_usage": True},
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
                parsed = parse_openai_chat_response(json.loads(resp.read().decode("utf-8")))
                if parsed.reasoning_content and emit_reasoning is not None:
                    emit_reasoning(parsed.reasoning_content)
                if parsed.text and emit_delta is not None:
                    emit_delta(parsed.text)
                return parsed
            return consume_openai_chat_sse(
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
    "OpenAIChatTransport",
    "build_openai_chat_payload",
    "consume_openai_chat_sse",
    "parse_openai_chat_response",
]
