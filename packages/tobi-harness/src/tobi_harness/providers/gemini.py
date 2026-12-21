"""Native Google Gemini API (``generateContent``) transport.

Preserves ``thoughtSignature`` across multi-turn tool calls, parses
``usageMetadata.cachedContentTokenCount``, and maps ``functionCall`` /
``functionResponse`` parts.
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
import uuid
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import Any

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
)

_GEMINI_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "additionalProperties",
        "$schema",
        "$id",
        "$comment",
        "default",
        "examples",
        "patternProperties",
        "unevaluatedProperties",
        "propertyNames",
        "minProperties",
        "maxProperties",
    }
)


def _sanitize_gemini_schema(schema: Any) -> Any:
    """Recursively strip JSON Schema keywords rejected by Gemini functionDeclarations."""
    if isinstance(schema, list):
        return [_sanitize_gemini_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _GEMINI_UNSUPPORTED_SCHEMA_KEYS:
            continue
        if key == "properties" and isinstance(value, dict):
            # Keys inside "properties" are parameter names, not schema keywords.
            out["properties"] = {
                prop_name: _sanitize_gemini_schema(prop_schema)
                for prop_name, prop_schema in value.items()
            }
        elif key == "items":
            out["items"] = _sanitize_gemini_schema(value)
        elif key in ("anyOf", "oneOf", "allOf") and isinstance(value, list):
            out[key] = [_sanitize_gemini_schema(sub) for sub in value]
        elif isinstance(value, dict):
            out[key] = _sanitize_gemini_schema(value)
        elif isinstance(value, list):
            out[key] = [_sanitize_gemini_schema(item) for item in value]
        else:
            out[key] = value
    return out


@lru_cache(maxsize=1024)
def _parse_tool_args_cached(raw_args: str) -> dict[str, Any]:
    if not raw_args or raw_args == "{}":
        return {}
    try:
        parsed = json.loads(raw_args)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _to_gemini_contents(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role", "user")
        if role == "system":
            continue
        if role == "tool":
            raw_content = m.get("content")
            tool_inline_parts: list[dict[str, Any]] = []
            if isinstance(raw_content, list):
                text_chunks: list[str] = []
                for blk in raw_content:
                    if not isinstance(blk, dict):
                        text_chunks.append(str(blk))
                    elif blk.get("type") == "image" and blk.get("base64"):
                        tool_inline_parts.append(
                            {
                                "inlineData": {
                                    "mimeType": str(blk.get("mime_type") or "image/png"),
                                    "data": str(blk.get("base64") or ""),
                                }
                            }
                        )
                    else:
                        text_chunks.append(str(blk.get("text") or ""))
                output_text = "\n".join(c for c in text_chunks if c)
            else:
                output_text = str(raw_content or "")
            parts_to_add: list[dict[str, Any]] = [
                {
                    "functionResponse": {
                        "name": m.get("name") or "tool",
                        "response": {"output": output_text},
                    }
                },
                *tool_inline_parts,
            ]
            if contents and contents[-1]["role"] == "user":
                contents[-1]["parts"].extend(parts_to_add)
            else:
                contents.append({"role": "user", "parts": parts_to_add})
            continue
        if role == "assistant":
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": str(m["content"])})
            for tc in m.get("tool_calls") or ():
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                if isinstance(raw_args, str):
                    args = dict(_parse_tool_args_cached(raw_args))
                else:
                    args = dict(raw_args or {})
                p: dict[str, Any] = {
                    "functionCall": {
                        "name": fn.get("name") or tc.get("name") or "",
                        "args": args if isinstance(args, dict) else {},
                    }
                }
                if tc.get("thoughtSignature"):
                    p["thoughtSignature"] = tc["thoughtSignature"]
                parts.append(p)
            if parts:
                contents.append({"role": "model", "parts": parts})
            continue
        raw_content = m.get("content")
        if isinstance(raw_content, list):
            u_parts: list[dict[str, Any]] = []
            for blk in raw_content:
                if not isinstance(blk, dict):
                    u_parts.append({"text": str(blk)})
                elif blk.get("type") == "image" and blk.get("base64"):
                    b64_data = str(blk.get("base64") or "")
                    u_parts.append(
                        {
                            "inlineData": {
                                "mimeType": str(blk.get("mime_type") or "image/png"),
                                "data": b64_data,
                            }
                        }
                    )
                else:
                    u_parts.append({"text": str(blk.get("text") or "")})
            contents.append({"role": "user", "parts": u_parts or [{"text": ""}]})
        else:
            contents.append({"role": "user", "parts": [{"text": str(raw_content or "")}]})
    return contents


_GEMINI_THINKING_BUDGETS: dict[str, int] = {
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "max": 24576,
}


def build_gemini_payload(
    req: ProviderRequest,
    *,
    thinking_budgets: dict[str, int] | None = None,
) -> dict[str, Any]:
    gen_cfg: dict[str, Any] = {
        "maxOutputTokens": int(req.max_tokens),
        "temperature": float(req.temperature),
    }
    budgets = dict(_GEMINI_THINKING_BUDGETS)
    if isinstance(thinking_budgets, dict):
        for k, v in thinking_budgets.items():
            if isinstance(k, str) and not isinstance(v, bool) and isinstance(v, int) and v > 0:
                budgets[k.strip().lower()] = v
    effort_budget = budgets.get(str(req.effort or "").strip().lower())
    if effort_budget is not None:
        gen_cfg["thinkingConfig"] = {
            "thinkingBudget": effort_budget,
            "includeThoughts": True,
        }
    payload: dict[str, Any] = {
        "contents": _to_gemini_contents(req.messages),
        "generationConfig": gen_cfg,
    }
    if req.system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": req.system_prompt}]}
    if req.tools:
        payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": _sanitize_gemini_schema(
                            t.get("input_schema") or {"type": "object", "properties": {}}
                        ),
                    }
                    for t in req.tools
                ]
            }
        ]
        if req.disable_tools:
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}
    return payload


def parse_gemini_response(data: dict[str, Any]) -> ProviderResponse:
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or ()
    texts: list[str] = []
    thinking_parts: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    pending_thought_sig: str | None = None
    for idx, part in enumerate(parts):
        if not isinstance(part, dict):
            continue
        part_sig = part.get("thoughtSignature") or part.get("thought_signature")
        if "text" in part and part.get("thought"):
            txt = str(part.get("text") or "")
            if txt:
                thinking_parts.append(txt)
            if part_sig:
                pending_thought_sig = str(part_sig)
        elif "text" in part and not part.get("thought"):
            texts.append(str(part.get("text") or ""))
            if part_sig:
                pending_thought_sig = str(part_sig)
        elif "functionCall" in part:
            fc = part["functionCall"] or {}
            args, raw_arg, parse_err = parse_tool_arguments(fc.get("args"))
            sig = str(part_sig) if part_sig else pending_thought_sig
            pending_thought_sig = None
            tool_calls.append(
                ToolCallRequest(
                    id=f"call_{idx}",
                    name=str(fc.get("name") or ""),
                    arguments=args,
                    thought_signature=sig,
                    raw_arguments=raw_arg,
                    parse_error=parse_err,
                )
            )
    u = data.get("usageMetadata") or {}
    cached = int(u.get("cachedContentTokenCount") or 0)
    prompt = int(u.get("promptTokenCount") or 0)
    candidates_tokens = int(u.get("candidatesTokenCount") or 0)
    thoughts_tokens = int(u.get("thoughtsTokenCount") or 0)
    raw_finish = cand.get("finishReason")
    stop_reason = str(raw_finish) if raw_finish is not None else None
    return ProviderResponse(
        text="".join(texts),
        tool_calls=tool_calls,
        reasoning_content="".join(thinking_parts) if thinking_parts else None,
        prompt_tokens=prompt,
        cached_tokens=cached,
        uncached_tokens=max(0, prompt - cached),
        cache_write_tokens=0,
        completion_tokens=candidates_tokens + thoughts_tokens,
        raw=data,
        stop_reason=stop_reason,
        truncated=stop_reason == "MAX_TOKENS",
    )


def consume_gemini_sse(
    events: Iterable[tuple[str | None, str]],
    on_delta: Callable[[str], Any] | None = None,
    on_reasoning_delta: Callable[[str], Any] | None = None,
) -> ProviderResponse:
    """Assemble a :class:`ProviderResponse` from Gemini ``streamGenerateContent?alt=sse``."""
    texts: list[str] = []
    thinking_parts: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    usage: dict[str, Any] = {}
    stop_reason: str | None = None
    pending_thought_sig: str | None = None

    for _ev, data_str in events:
        if not data_str or data_str == "[DONE]":
            continue
        try:
            chunk = json.loads(data_str)
        except ValueError:
            continue
        if not isinstance(chunk, dict):
            continue
        if chunk.get("error") is not None:
            raise classify_stream_error(chunk["error"], raw_body=data_str)
        if isinstance(chunk.get("usageMetadata"), dict):
            usage = chunk["usageMetadata"]
        cand = (chunk.get("candidates") or [{}])[0]
        if cand.get("finishReason") is not None:
            stop_reason = str(cand["finishReason"])
        parts = (cand.get("content") or {}).get("parts") or ()
        for part in parts:
            if not isinstance(part, dict):
                continue
            part_sig = part.get("thoughtSignature") or part.get("thought_signature")
            if "text" in part:
                txt = str(part.get("text") or "")
                if part.get("thought"):
                    if txt:
                        thinking_parts.append(txt)
                        if on_reasoning_delta is not None:
                            on_reasoning_delta(txt)
                elif txt:
                    texts.append(txt)
                    if on_delta is not None:
                        on_delta(txt)
                if part_sig:
                    pending_thought_sig = str(part_sig)
            elif "functionCall" in part:
                fc = part["functionCall"] or {}
                args, raw_arg, parse_err = parse_tool_arguments(fc.get("args"))
                sig = str(part_sig) if part_sig else pending_thought_sig
                pending_thought_sig = None
                tool_calls.append(
                    ToolCallRequest(
                        id=f"call_{len(tool_calls)}",
                        name=str(fc.get("name") or ""),
                        arguments=args,
                        thought_signature=sig,
                        raw_arguments=raw_arg,
                        parse_error=parse_err,
                    )
                )

    cached = int(usage.get("cachedContentTokenCount") or 0)
    prompt = int(usage.get("promptTokenCount") or 0)
    candidates_tokens = int(usage.get("candidatesTokenCount") or 0)
    thoughts_tokens = int(usage.get("thoughtsTokenCount") or 0)
    return ProviderResponse(
        text="".join(texts),
        tool_calls=tool_calls,
        reasoning_content="".join(thinking_parts) if thinking_parts else None,
        prompt_tokens=prompt,
        cached_tokens=cached,
        uncached_tokens=max(0, prompt - cached),
        cache_write_tokens=0,
        completion_tokens=candidates_tokens + thoughts_tokens,
        raw={"usageMetadata": usage} if usage else {},
        stop_reason=stop_reason,
        truncated=stop_reason == "MAX_TOKENS",
    )


class GeminiTransport:
    """Native Google Gemini API (``generateContent`` / ``streamGenerateContent``) transport."""

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        model = config.model.split("/", 1)[-1] if "/" in config.model else config.model
        base = config.api_base.rstrip("/")
        key_q = f"?key={config.api_key}" if config.api_key else ""
        self.url = f"{base}/models/{model}:generateContent{key_q}"
        stream_q = f"?alt=sse&key={config.api_key}" if config.api_key else "?alt=sse"
        self.stream_url = f"{base}/models/{model}:streamGenerateContent{stream_q}"
        self._fallback_session_id = f"tobi-{uuid.uuid4().hex[:16]}"

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        opts = (
            self.config.protocol_options if isinstance(self.config.protocol_options, dict) else {}
        )
        if opts.get("force_stream"):
            return self.complete_stream_sync(req)
        payload = apply_protocol_payload_options(
            build_gemini_payload(req, thinking_budgets=self.config.thinking_budgets),
            self.config,
            req,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["x-goog-api-key"] = self.config.api_key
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
            **retry_kwargs_from_config(self.config),
        )
        return parse_gemini_response(data)

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        return await asyncio.to_thread(self.complete_sync, req)

    def complete_stream_sync(
        self,
        req: ProviderRequest,
        on_delta: Callable[[str], Any] | None = None,
        on_reasoning_delta: Callable[[str], Any] | None = None,
    ) -> ProviderResponse:
        payload = apply_protocol_payload_options(
            build_gemini_payload(req, thinking_budgets=self.config.thinking_budgets),
            self.config,
            req,
        )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        stream_headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        if self.config.api_key:
            stream_headers["x-goog-api-key"] = self.config.api_key
        apply_provider_session_headers(
            stream_headers,
            self.config,
            req,
            fallback_session_id=self._fallback_session_id,
        )
        apply_extra_headers(stream_headers, self.config)

        def _make_req() -> urllib.request.Request:
            return urllib.request.Request(
                self.stream_url,
                data=body,
                headers=stream_headers,
                method="POST",
            )

        def _consume(
            resp: Any,
            emit_delta: Callable[[str], Any] | None,
            emit_reasoning: Callable[[str], Any] | None,
        ) -> ProviderResponse:
            if is_json_content_type(resp):
                parsed = parse_gemini_response(json.loads(resp.read().decode("utf-8")))
                if parsed.reasoning_content and emit_reasoning is not None:
                    emit_reasoning(parsed.reasoning_content)
                if parsed.text and emit_delta is not None:
                    emit_delta(parsed.text)
                return parsed
            return consume_gemini_sse(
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
    "GeminiTransport",
    "build_gemini_payload",
    "consume_gemini_sse",
    "parse_gemini_response",
]
