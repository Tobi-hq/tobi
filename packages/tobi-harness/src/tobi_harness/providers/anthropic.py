"""Native Anthropic Messages API (``/v1/messages``) transport.

Preserves:
  * up to 4 explicit ``cache_control: {"type": "ephemeral"}`` breakpoints
    (system prompt, last tool definition, fold horizon boundary, latest tail)
  * verbatim ``thinking`` + ``signature`` blocks across turns
  * exact ``cache_read_input_tokens`` & ``cache_creation_input_tokens`` usage
  * ``tool_choice: {"type": "none"}`` for KV-warm Fork 1/2 and ``/btw``
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
import uuid
from collections.abc import Callable, Iterable
from functools import lru_cache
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

MAX_CACHE_BREAKPOINTS = 4
_EPHEMERAL = {"type": "ephemeral"}


@lru_cache(maxsize=1024)
def _parse_tool_args_cached(raw_args: str) -> dict[str, Any]:
    if not raw_args or raw_args == "{}":
        return {}
    try:
        parsed = json.loads(raw_args)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _to_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for t in tools:
        out.append(
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
            }
        )
    return out


_ANTHROPIC_IMAGE_SOURCE_TYPE = "base64"


def _normalize_anthropic_blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, list):
        blocks: list[dict[str, Any]] = []
        for item in content:
            if not isinstance(item, dict):
                blocks.append({"type": "text", "text": str(item)})
            elif item.get("type") == "image" and "source" not in item and item.get("base64"):
                b64_data = str(item.get("base64") or "")
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": _ANTHROPIC_IMAGE_SOURCE_TYPE,
                            "media_type": str(item.get("mime_type") or "image/png"),
                            "data": b64_data,
                        },
                    }
                )
            else:
                blocks.append(dict(item))
        return blocks
    text = str(content or "")
    return [{"type": "text", "text": text}] if text else []


def _append_anthropic_message(out: list[dict[str, Any]], role: str, content: Any) -> None:
    """Append a message while merging adjacent same-role turns for strict alternation."""
    if out and out[-1]["role"] == role:
        merged = [
            *_normalize_anthropic_blocks(out[-1].get("content")),
            *_normalize_anthropic_blocks(content),
        ]
        if merged:
            out[-1]["content"] = merged
        return
    out.append({"role": role, "content": content})


def _sanitize_assistant_blocks(raw_blocks: list[Any]) -> list[dict[str, Any]]:
    """Keep valid thinking/redacted_thinking blocks verbatim; drop corrupt signatureless ones."""
    blocks: list[dict[str, Any]] = []
    for raw in raw_blocks:
        if not isinstance(raw, dict):
            continue
        btype = raw.get("type")
        if btype == "thinking":
            sig = raw.get("signature")
            if not isinstance(sig, str) or not sig.strip():
                continue
        elif btype == "redacted_thinking":
            data = raw.get("data")
            if not isinstance(data, str) or not data:
                continue
        blocks.append(dict(raw))
    return blocks


def _to_anthropic_messages_with_horizon(
    messages: list[dict[str, Any]],
    horizon_idx: int | None = None,
) -> tuple[list[dict[str, Any]], int | None]:
    out: list[dict[str, Any]] = []
    mapped_horizon: int | None = None
    valid_horizon = horizon_idx is not None and 0 <= horizon_idx < len(messages)
    for orig_idx, m in enumerate(messages):
        role = m.get("role", "user")
        if role == "system":
            if valid_horizon and orig_idx <= horizon_idx and out:
                mapped_horizon = len(out) - 1
            continue
        if role == "tool":
            raw_content = m.get("content")
            tool_content: Any = (
                _normalize_anthropic_blocks(raw_content)
                if isinstance(raw_content, list)
                else str(raw_content or "")
            )
            block = {
                "type": "tool_result",
                "tool_use_id": m.get("tool_call_id") or m.get("id") or "tool_0",
                "content": tool_content,
            }
            _append_anthropic_message(out, "user", [block])
            if valid_horizon and orig_idx <= horizon_idx and out:
                mapped_horizon = len(out) - 1
            continue
        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if isinstance(m.get("content_blocks"), list) and m["content_blocks"]:
                blocks = _sanitize_assistant_blocks(m["content_blocks"])
            if not blocks:
                if m.get("content"):
                    blocks.append({"type": "text", "text": str(m["content"])})
                for tc in m.get("tool_calls") or ():
                    fn = tc.get("function") or {}
                    raw_args = fn.get("arguments") or "{}"
                    if isinstance(raw_args, str):
                        parsed = dict(_parse_tool_args_cached(raw_args))
                    else:
                        parsed = raw_args
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc.get("id") or "tool_0",
                            "name": fn.get("name") or tc.get("name") or "",
                            "input": parsed if isinstance(parsed, dict) else {},
                        }
                    )
            if blocks:
                _append_anthropic_message(out, "assistant", blocks)
            if valid_horizon and orig_idx <= horizon_idx and out:
                mapped_horizon = len(out) - 1
            continue
        content = m.get("content")
        if isinstance(content, list):
            _append_anthropic_message(out, "user", _normalize_anthropic_blocks(content))
        else:
            _append_anthropic_message(out, "user", str(content or ""))
        if valid_horizon and orig_idx <= horizon_idx and out:
            mapped_horizon = len(out) - 1
    return out, mapped_horizon


def _to_anthropic_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out, _ = _to_anthropic_messages_with_horizon(messages)
    return out


_NON_CACHEABLE_BLOCK_TYPES = frozenset({"thinking", "redacted_thinking"})


def _apply_breakpoints(payload: dict[str, Any], *, horizon_idx: int | None = None) -> None:
    """Attach up to 4 ``cache_control`` breakpoints without mutating callers."""
    used = 0
    if isinstance(payload.get("tools"), list) and payload["tools"] and used < MAX_CACHE_BREAKPOINTS:
        payload["tools"][-1] = {**payload["tools"][-1], "cache_control": _EPHEMERAL}
        used += 1
    if (
        isinstance(payload.get("system"), list)
        and payload["system"]
        and used < MAX_CACHE_BREAKPOINTS
    ):
        payload["system"][-1] = {**payload["system"][-1], "cache_control": _EPHEMERAL}
        used += 1
    msgs = payload.get("messages") or []
    targets: list[int] = []
    if horizon_idx is not None and 0 <= horizon_idx < len(msgs):
        targets.append(horizon_idx)
    if msgs:
        targets.append(len(msgs) - 1)
    for idx in sorted(set(targets)):
        if used >= MAX_CACHE_BREAKPOINTS:
            break
        m = msgs[idx]
        c = m.get("content")
        if isinstance(c, str) and c:
            m["content"] = [{"type": "text", "text": c, "cache_control": _EPHEMERAL}]
            used += 1
        elif isinstance(c, list) and c:
            target_blk_idx: int | None = None
            for b_idx in range(len(c) - 1, -1, -1):
                blk = c[b_idx]
                if isinstance(blk, dict) and blk.get("type") not in _NON_CACHEABLE_BLOCK_TYPES:
                    target_blk_idx = b_idx
                    break
            if target_blk_idx is not None:
                m["content"] = [
                    *c[:target_blk_idx],
                    {**c[target_blk_idx], "cache_control": _EPHEMERAL},
                    *c[target_blk_idx + 1 :],
                ]
                used += 1


_ANTHROPIC_THINKING_BUDGETS: dict[str, int] = {
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "max": 32768,
}


def build_anthropic_payload(
    req: ProviderRequest,
    *,
    thinking_budgets: dict[str, int] | None = None,
) -> dict[str, Any]:
    model = req.model.split("/", 1)[-1] if req.model.startswith("anthropic/") else req.model
    msgs, mapped_horizon_idx = _to_anthropic_messages_with_horizon(
        req.messages, horizon_idx=req.horizon_msg_idx
    )
    if req.prefill_text:
        _append_anthropic_message(msgs, "assistant", req.prefill_text)
    max_toks = int(req.max_tokens)
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_toks,
        "messages": msgs,
    }
    if req.system_prompt:
        payload["system"] = [{"type": "text", "text": req.system_prompt}]
    if req.tools:
        payload["tools"] = _to_anthropic_tools(req.tools)
        if req.disable_tools:
            payload["tool_choice"] = {"type": "none"}
    budgets = dict(_ANTHROPIC_THINKING_BUDGETS)
    if isinstance(thinking_budgets, dict):
        for k, v in thinking_budgets.items():
            if isinstance(k, str) and not isinstance(v, bool) and isinstance(v, int) and v > 0:
                budgets[k.strip().lower()] = v
    effort_budget = budgets.get(str(req.effort or "").strip().lower())
    if effort_budget is not None:
        payload["thinking"] = {"type": "enabled", "budget_tokens": effort_budget}
        payload["max_tokens"] = max(max_toks, effort_budget + 4096)
    elif req.temperature is not None:
        payload["temperature"] = float(req.temperature)
    _apply_breakpoints(payload, horizon_idx=mapped_horizon_idx)
    return payload


def parse_anthropic_response(data: dict[str, Any]) -> ProviderResponse:
    texts: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    thinking_parts: list[str] = []
    raw_blocks = list(data.get("content") or ())
    for blk in raw_blocks:
        if not isinstance(blk, dict):
            continue
        btype = blk.get("type")
        if btype == "text":
            texts.append(str(blk.get("text") or ""))
        elif btype == "thinking":
            thinking_parts.append(str(blk.get("thinking") or ""))
        elif btype == "tool_use":
            args, raw_arg, parse_err = parse_tool_arguments(blk.get("input"))
            tool_calls.append(
                ToolCallRequest(
                    id=str(blk.get("id") or ""),
                    name=str(blk.get("name") or ""),
                    arguments=args,
                    raw_arguments=raw_arg,
                    parse_error=parse_err,
                )
            )
    u = data.get("usage") or {}
    cached = int(u.get("cache_read_input_tokens") or 0)
    cwrite = int(u.get("cache_creation_input_tokens") or 0)
    uncached = int(u.get("input_tokens") or 0)
    raw_stop = data.get("stop_reason")
    stop_reason = str(raw_stop) if raw_stop is not None else None
    return ProviderResponse(
        text="".join(texts),
        tool_calls=tool_calls,
        reasoning_content="\n".join(thinking_parts) if thinking_parts else None,
        content_blocks=raw_blocks,
        prompt_tokens=cached + cwrite + uncached,
        cached_tokens=cached,
        uncached_tokens=uncached,
        cache_write_tokens=cwrite,
        completion_tokens=int(u.get("output_tokens") or 0),
        raw=data,
        stop_reason=stop_reason,
        truncated=stop_reason == "max_tokens",
    )


def consume_anthropic_sse(
    events: Iterable[tuple[str | None, str]],
    on_delta: Callable[[str], Any] | None = None,
    on_reasoning_delta: Callable[[str], Any] | None = None,
) -> ProviderResponse:
    """Assemble a :class:`ProviderResponse` from Anthropic Messages SSE events."""
    blocks_by_idx: dict[int, dict[str, Any]] = {}
    text_bufs: dict[int, list[str]] = {}
    thinking_bufs: dict[int, list[str]] = {}
    sig_bufs: dict[int, list[str]] = {}
    json_bufs: dict[int, list[str]] = {}
    usage: dict[str, int] = {
        "input_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "output_tokens": 0,
    }
    stop_reason: str | None = None
    loads = json.loads

    for ev_name, data_str in events:
        if not data_str or data_str == "[DONE]":
            continue
        try:
            obj = loads(data_str)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        etype = ev_name or str(obj.get("type") or "")

        if etype == "error" or obj.get("type") == "error":
            raise classify_stream_error(obj.get("error") or obj, raw_body=data_str)

        if etype == "message_start":
            msg_obj = obj.get("message") or {}
            u = msg_obj.get("usage") or {}
            for k in usage:
                if u.get(k) is not None:
                    usage[k] = int(u[k] or 0)
            if msg_obj.get("stop_reason") is not None:
                stop_reason = str(msg_obj["stop_reason"])
        elif etype == "content_block_start":
            idx = int(obj.get("index", len(blocks_by_idx)) or 0)
            blk = dict(obj.get("content_block") or {})
            blocks_by_idx[idx] = blk
            btype = blk.get("type")
            if btype == "tool_use":
                json_bufs[idx] = []
            elif btype == "text":
                init_txt = blk.get("text")
                text_bufs[idx] = [str(init_txt)] if init_txt else []
            elif btype == "thinking":
                init_th = blk.get("thinking")
                thinking_bufs[idx] = [str(init_th)] if init_th else []
                init_sig = blk.get("signature")
                if init_sig:
                    sig_bufs[idx] = [str(init_sig)]
        elif etype == "content_block_delta":
            idx = int(obj.get("index", 0) or 0)
            blk = blocks_by_idx.get(idx)
            if blk is None:
                blk = {"type": "text", "text": ""}
                blocks_by_idx[idx] = blk
            delta = obj.get("delta") or {}
            dtype = delta.get("type")
            if dtype == "text_delta":
                txt = delta.get("text")
                if txt:
                    s_txt = txt if isinstance(txt, str) else str(txt)
                    tbuf = text_bufs.get(idx)
                    if tbuf is None:
                        init_txt = blk.get("text")
                        tbuf = [str(init_txt)] if init_txt else []
                        text_bufs[idx] = tbuf
                    tbuf.append(s_txt)
                    if on_delta is not None:
                        on_delta(s_txt)
            elif dtype == "thinking_delta":
                th = delta.get("thinking")
                if th:
                    s_th = th if isinstance(th, str) else str(th)
                    thbuf = thinking_bufs.get(idx)
                    if thbuf is None:
                        init_th = blk.get("thinking")
                        thbuf = [str(init_th)] if init_th else []
                        thinking_bufs[idx] = thbuf
                    thbuf.append(s_th)
                    if on_reasoning_delta is not None:
                        on_reasoning_delta(s_th)
            elif dtype == "signature_delta":
                sig = delta.get("signature")
                if sig:
                    s_sig = sig if isinstance(sig, str) else str(sig)
                    sbuf = sig_bufs.get(idx)
                    if sbuf is None:
                        init_sig = blk.get("signature")
                        sbuf = [str(init_sig)] if init_sig else []
                        sig_bufs[idx] = sbuf
                    sbuf.append(s_sig)
            elif dtype == "input_json_delta":
                pj = delta.get("partial_json")
                if pj:
                    json_bufs.setdefault(idx, []).append(pj if isinstance(pj, str) else str(pj))
        elif etype == "content_block_stop":
            pass
        elif etype == "message_delta":
            delta_obj = obj.get("delta") or {}
            if isinstance(delta_obj, dict) and delta_obj.get("stop_reason") is not None:
                stop_reason = str(delta_obj["stop_reason"])
            u = obj.get("usage") or {}
            for k in usage:
                if u.get(k) is not None:
                    usage[k] = int(u[k] or 0)

    for idx, tbuf in text_bufs.items():
        if idx in blocks_by_idx:
            blocks_by_idx[idx]["text"] = "".join(tbuf)
    for idx, thbuf in thinking_bufs.items():
        if idx in blocks_by_idx:
            blocks_by_idx[idx]["thinking"] = "".join(thbuf)
    for idx, sbuf in sig_bufs.items():
        if idx in blocks_by_idx and sbuf:
            blocks_by_idx[idx]["signature"] = "".join(sbuf)
    tool_parse_errors: dict[int, tuple[str | None, str | None]] = {}
    for idx, jbuf in json_bufs.items():
        if idx in blocks_by_idx:
            raw_json = "".join(jbuf)
            if raw_json.strip():
                args, raw_arg, parse_err = parse_tool_arguments(raw_json)
                blocks_by_idx[idx]["input"] = args
                if parse_err is not None:
                    tool_parse_errors[idx] = (raw_arg, parse_err)

    sorted_indices = sorted(blocks_by_idx)
    raw_blocks = [blocks_by_idx[i] for i in sorted_indices]
    resp = parse_anthropic_response(
        {"content": raw_blocks, "usage": usage, "stop_reason": stop_reason}
    )
    if tool_parse_errors:
        tc_pos = 0
        for idx in sorted_indices:
            if blocks_by_idx[idx].get("type") == "tool_use":
                if idx in tool_parse_errors and tc_pos < len(resp.tool_calls):
                    raw_arg, parse_err = tool_parse_errors[idx]
                    resp.tool_calls[tc_pos].raw_arguments = raw_arg
                    resp.tool_calls[tc_pos].parse_error = parse_err
                tc_pos += 1
    return resp


class AnthropicTransport:
    """Native Anthropic Messages API (``/v1/messages``) transport."""

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        opts = config.protocol_options if isinstance(config.protocol_options, dict) else {}
        if opts.get("endpoint_path"):
            self.url = resolve_endpoint_url(config.api_base, "/v1/messages", opts)
        else:
            base = config.api_base.rstrip("/")
            if base.endswith("/v1/messages"):
                self.url = base
            elif base.endswith("/v1"):
                self.url = f"{base}/messages"
            else:
                self.url = f"{base}/v1/messages"
        self._fallback_session_id = f"tobi-{uuid.uuid4().hex[:16]}"

    def _build_headers(self, req: ProviderRequest, *, stream: bool) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if stream:
            headers["Accept"] = "text/event-stream"
        opts = (
            self.config.protocol_options if isinstance(self.config.protocol_options, dict) else {}
        )
        extra_keys_low = {
            str(k).strip().lower() for k in (self.config.extra_headers or {}) if str(k).strip()
        }
        omit_x_key = bool(opts.get("omit_x_api_key")) or (
            "authorization" in extra_keys_low and not self.config.api_key
        )
        if not omit_x_key:
            headers["x-api-key"] = self.config.api_key
        apply_provider_session_headers(
            headers,
            self.config,
            req,
            fallback_session_id=self._fallback_session_id,
        )
        apply_extra_headers(headers, self.config)
        return headers

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        opts = (
            self.config.protocol_options if isinstance(self.config.protocol_options, dict) else {}
        )
        if opts.get("force_stream"):
            return self.complete_stream_sync(req)
        payload = apply_protocol_payload_options(
            build_anthropic_payload(req, thinking_budgets=self.config.thinking_budgets),
            self.config,
            req,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = self._build_headers(req, stream=False)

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
        return parse_anthropic_response(data)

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
                **build_anthropic_payload(req, thinking_budgets=self.config.thinking_budgets),
                "stream": True,
            },
            self.config,
            req,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = self._build_headers(req, stream=True)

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
                parsed = parse_anthropic_response(json.loads(resp.read().decode("utf-8")))
                if parsed.reasoning_content and emit_reasoning is not None:
                    emit_reasoning(parsed.reasoning_content)
                if parsed.text and emit_delta is not None:
                    emit_delta(parsed.text)
                return parsed
            return consume_anthropic_sse(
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
    "AnthropicTransport",
    "build_anthropic_payload",
    "consume_anthropic_sse",
    "parse_anthropic_response",
]
