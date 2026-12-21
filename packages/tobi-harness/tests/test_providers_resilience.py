"""Tests for provider transport resilience, retry/error classification, and protocol fixes."""

from __future__ import annotations

import email.utils
import http.client
import io
import json
import socket
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tobi_harness.paths import config_path
from tobi_harness.providers import (
    AnthropicTransport,
    GeminiTransport,
    OpenAIChatTransport,
    OpenAIResponsesTransport,
    ProviderConfig,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    ToolCallRequest,
    classify_http_error,
    infer_protocol,
    load_pricing_overrides,
    refresh_pricing_cache,
    resolve_or_fetch_pricing,
    resolve_provider_config,
    resolve_thread_defaults,
    urlopen_with_retry,
)
from tobi_harness.providers.anthropic import (
    build_anthropic_payload,
    consume_anthropic_sse,
    parse_anthropic_response,
)
from tobi_harness.providers.gemini import (
    _sanitize_gemini_schema,
    build_gemini_payload,
    consume_gemini_sse,
    parse_gemini_response,
)
from tobi_harness.providers.openai_chat import consume_openai_chat_sse, parse_openai_chat_response
from tobi_harness.providers.openai_responses import (
    build_openai_responses_payload,
    consume_openai_responses_sse,
    parse_openai_responses_response,
)
from tobi_harness.providers.retry import ProviderError as RetryProviderError
from tobi_harness.providers.retry import stream_with_retry
from tobi_harness.providers.sse import iter_sse_events
from tobi_harness.providers.types import ProviderError as TypesProviderError
from tobi_harness.tools.registry import _obj_schema


def _make_http_error(
    code: int,
    body: str = "",
    headers: dict[str, str] | None = None,
    reason: str = "Error",
) -> urllib.error.HTTPError:
    msg = email.message.Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    return urllib.error.HTTPError(
        url="https://api.example.test/v1/test",
        code=code,
        msg=reason,
        hdrs=msg,
        fp=io.BytesIO(body.encode("utf-8")),
    )


class _FakeHTTPResponse:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        content_type: str = "application/json",
        fail_after: int | None = None,
        fail_exc: Exception | None = None,
    ) -> None:
        self._chunks = chunks
        self.headers = {"Content-Type": content_type}
        self._fail_after = fail_after
        self._fail_exc = fail_exc

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: Any) -> bool:
        return False

    def read(self) -> bytes:
        if self._fail_after is not None and self._fail_exc is not None:
            raise self._fail_exc
        return b"".join(self._chunks)

    def __iter__(self):
        for idx, chunk in enumerate(self._chunks):
            if self._fail_after is not None and idx == self._fail_after and self._fail_exc:
                raise self._fail_exc
            yield chunk
        if (
            self._fail_after is not None
            and self._fail_after >= len(self._chunks)
            and self._fail_exc is not None
        ):
            raise self._fail_exc


# ---------------------------------------------------------------------------
# 1. Shared contract exports & ProviderError classification
# ---------------------------------------------------------------------------
def test_provider_error_reexports_and_dataclass_defaults() -> None:
    assert ProviderError is RetryProviderError
    assert ProviderError is TypesProviderError
    assert issubclass(ProviderError, RuntimeError)

    tc = ToolCallRequest(id="c1", name="read_file")
    assert tc.raw_arguments is None
    assert tc.parse_error is None

    resp = ProviderResponse()
    assert resp.stop_reason is None
    assert resp.truncated is False


@pytest.mark.parametrize(
    ("code", "body", "expected_kind", "expected_retryable"),
    [
        (429, '{"error": "rate limited"}', "rate_limit", True),
        (529, '{"error": "overloaded"}', "overloaded", True),
        (500, "internal error", "server_error", True),
        (502, "bad gateway", "server_error", True),
        (503, "service unavailable", "server_error", True),
        (504, "gateway timeout", "server_error", True),
        (401, "invalid api key", "auth", False),
        (403, "forbidden", "auth", False),
        (400, '{"error": {"code": "context_length_exceeded"}}', "context_overflow", False),
        (400, "prompt is too long: 210000 tokens > 200000 maximum", "context_overflow", False),
        (413, "maximum context length exceeded", "context_overflow", False),
        (422, "input exceeds the maximum number of tokens", "context_overflow", False),
        (400, "request has too many tokens", "context_overflow", False),
        (400, '{"error": "invalid model name"}', "bad_request", False),
        (422, '{"error": "validation failed"}', "bad_request", False),
    ],
)
def test_classify_http_error_status_and_patterns(
    code: int, body: str, expected_kind: str, expected_retryable: bool
) -> None:
    exc = _make_http_error(code, body=body)
    err = classify_http_error(exc)
    assert isinstance(err, ProviderError)
    assert err.kind == expected_kind
    assert err.status_code == code
    assert err.retryable is expected_retryable
    assert body in err.body


def test_classify_http_error_retry_after_and_network_timeout() -> None:
    err_num = classify_http_error(
        _make_http_error(429, "slow down", headers={"Retry-After": "2.5"})
    )
    assert err_num.retry_after_s == pytest.approx(2.5)

    future = datetime.now(UTC) + timedelta(seconds=10)
    http_date = email.utils.format_datetime(future, usegmt=True)
    err_date = classify_http_error(_make_http_error(429, headers={"Retry-After": http_date}))
    assert err_date.retry_after_s is not None
    assert 5.0 <= err_date.retry_after_s <= 12.0

    err_ms = classify_http_error(_make_http_error(429, headers={"retry-after-ms": "750"}))
    assert err_ms.retry_after_s == pytest.approx(0.75)

    assert classify_http_error(TimeoutError("timed out")).kind == "timeout"
    assert classify_http_error(TimeoutError("timed out")).retryable is True
    assert classify_http_error(urllib.error.URLError(TimeoutError("inner"))).kind == "timeout"

    gai_err = classify_http_error(socket.gaierror("name resolution failed"))
    assert gai_err.kind == "network"
    assert gai_err.retryable is True

    net_err = classify_http_error(urllib.error.URLError("dns failure"))
    assert net_err.kind == "network"
    assert net_err.retryable is True

    conn_err = classify_http_error(ConnectionResetError("reset by peer"))
    assert conn_err.kind == "network"
    assert conn_err.retryable is True

    inc_err = classify_http_error(http.client.IncompleteRead(b"partial"))
    assert inc_err.kind == "network"
    assert inc_err.retryable is True

    unk_err = classify_http_error(ValueError("unexpected"))
    assert unk_err.kind == "unknown"
    assert unk_err.retryable is False


# ---------------------------------------------------------------------------
# 2. urlopen_with_retry & stream_with_retry
# ---------------------------------------------------------------------------
def test_urlopen_with_retry_succeeds_after_transient_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise _make_http_error(429, "rate limit", headers={"Retry-After": "1.25"})
        if attempts == 2:
            raise _make_http_error(503, "unavailable")
        return _FakeHTTPResponse([b'{"ok": true}'])

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    resp = urlopen_with_retry(
        lambda: urllib.request.Request("https://api.example.test/v1/chat"),
        timeout_s=5.0,
        max_retries=3,
        base_delay_s=0.5,
        max_delay_s=8.0,
        sleep_fn=sleeps.append,
    )
    assert attempts == 3
    assert len(sleeps) == 2
    assert sleeps[0] == pytest.approx(1.25)
    assert 0.5 <= sleeps[1] <= 1.0
    assert json.loads(resp.read().decode("utf-8")) == {"ok": True}


def test_urlopen_with_retry_does_not_retry_non_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        raise _make_http_error(401, "invalid key")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProviderError) as exc_info:
        urlopen_with_retry(
            lambda: urllib.request.Request("https://api.example.test/v1/chat"),
            timeout_s=5.0,
            max_retries=3,
            sleep_fn=sleeps.append,
        )
    assert attempts == 1
    assert sleeps == []
    assert exc_info.value.kind == "auth"
    assert exc_info.value.retryable is False


def test_urlopen_with_retry_exhausts_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        raise _make_http_error(529, "overloaded")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProviderError) as exc_info:
        urlopen_with_retry(
            lambda: urllib.request.Request("https://api.example.test/v1/chat"),
            timeout_s=5.0,
            max_retries=2,
            base_delay_s=0.2,
            max_delay_s=1.0,
            sleep_fn=sleeps.append,
        )
    assert attempts == 3
    assert len(sleeps) == 2
    assert exc_info.value.kind == "overloaded"
    assert exc_info.value.retryable is True


def test_stream_with_retry_retries_before_first_chunk_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return _FakeHTTPResponse(
                [b"data: {}\n\n"],
                content_type="text/event-stream",
                fail_after=0,
                fail_exc=http.client.IncompleteRead(b""),
            )
        return _FakeHTTPResponse(
            [b'data: {"choices": [{"delta": {"content": "hello"}, "finish_reason": "stop"}]}\n\n'],
            content_type="text/event-stream",
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    deltas: list[str] = []
    resp = stream_with_retry(
        lambda: urllib.request.Request("https://api.example.test/v1/chat"),
        lambda r, d, rd: consume_openai_chat_sse(
            iter_sse_events(r),
            on_delta=d,
            on_reasoning_delta=rd,
        ),
        timeout_s=5.0,
        on_delta=deltas.append,
        max_retries=2,
        sleep_fn=sleeps.append,
    )
    assert attempts == 2
    assert len(sleeps) == 1
    assert deltas == ["hello"]
    assert resp.text == "hello"


def test_stream_with_retry_does_not_retry_after_chunk_emitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        return _FakeHTTPResponse(
            [
                b'data: {"choices": [{"delta": {"content": "part1"}}]}\n\n',
                b'data: {"choices": [{"delta": {"content": "part2"}}]}\n\n',
            ],
            content_type="text/event-stream",
            fail_after=1,
            fail_exc=http.client.IncompleteRead(b"cut"),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    deltas: list[str] = []
    with pytest.raises(ProviderError) as exc_info:
        stream_with_retry(
            lambda: urllib.request.Request("https://api.example.test/v1/chat"),
            lambda r, d, rd: consume_openai_chat_sse(
                iter_sse_events(r),
                on_delta=d,
                on_reasoning_delta=rd,
            ),
            timeout_s=5.0,
            on_delta=deltas.append,
            max_retries=3,
            sleep_fn=sleeps.append,
        )
    assert attempts == 1
    assert sleeps == []
    assert deltas == ["part1"]
    assert exc_info.value.kind == "network"
    assert exc_info.value.retryable is True


def test_all_four_transports_wire_retry_on_sync_and_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    req = ProviderRequest(model="test-model", messages=[{"role": "user", "content": "hi"}])

    cases = [
        (
            AnthropicTransport(
                ProviderConfig(
                    protocol="anthropic_messages",
                    model="claude-sonnet-4-5",
                    api_key="k",
                    api_base="https://api.anthropic.com",
                )
            ),
            {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": {}},
        ),
        (
            OpenAIResponsesTransport(
                ProviderConfig(
                    protocol="openai_responses",
                    model="gpt-5",
                    api_key="k",
                    api_base="https://api.openai.com/v1",
                )
            ),
            {
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                "usage": {},
            },
        ),
        (
            OpenAIChatTransport(
                ProviderConfig(
                    protocol="openai_chat",
                    model="deepseek-chat",
                    api_key="k",
                    api_base="https://api.deepseek.com/v1",
                )
            ),
            {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}},
        ),
        (
            GeminiTransport(
                ProviderConfig(
                    protocol="gemini",
                    model="gemini-2.5-pro",
                    api_key="k",
                    api_base="https://generativelanguage.googleapis.com/v1beta",
                )
            ),
            {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ok"}]}}],
                "usageMetadata": {},
            },
        ),
    ]

    for transport, ok_payload in cases:
        body_bytes = json.dumps(ok_payload).encode("utf-8")
        # Sync retry
        sync_calls = 0

        def _fake_sync_open(_r: Any, timeout: float = 10.0, _body: bytes = body_bytes) -> Any:
            nonlocal sync_calls
            sync_calls += 1
            if sync_calls == 1:
                raise _make_http_error(429, "retry me")
            return _FakeHTTPResponse([_body], content_type="application/json")

        monkeypatch.setattr(urllib.request, "urlopen", _fake_sync_open)
        r_sync = transport.complete_sync(req)
        assert sync_calls == 2
        assert r_sync.text == "ok"

        # Stream retry
        stream_calls = 0

        def _fake_stream_open(_r: Any, timeout: float = 10.0, _body: bytes = body_bytes) -> Any:
            nonlocal stream_calls
            stream_calls += 1
            if stream_calls == 1:
                raise _make_http_error(503, "busy")
            return _FakeHTTPResponse([_body], content_type="application/json")

        monkeypatch.setattr(urllib.request, "urlopen", _fake_stream_open)
        deltas: list[str] = []
        r_stream = transport.complete_stream_sync(req, on_delta=deltas.append)
        assert stream_calls == 2
        assert r_stream.text == "ok"
        assert deltas == ["ok"]


# ---------------------------------------------------------------------------
# 3. Malformed tool-call JSON (no silent {})
# ---------------------------------------------------------------------------
def test_malformed_tool_call_json_anthropic_sync_and_sse() -> None:
    # Non-streaming with string / non-dict input
    resp_sync = parse_anthropic_response(
        {
            "content": [
                {
                    "type": "tool_use",
                    "id": "tu_1",
                    "name": "apply_patch",
                    "input": '{"path": "a.py"',
                },
                {"type": "tool_use", "id": "tu_2", "name": "read_file", "input": ["not", "dict"]},
            ],
            "stop_reason": "tool_use",
            "usage": {},
        }
    )
    assert resp_sync.tool_calls[0].arguments == {}
    assert resp_sync.tool_calls[0].raw_arguments == '{"path": "a.py"'
    assert resp_sync.tool_calls[0].parse_error is not None
    assert "Invalid JSON arguments" in resp_sync.tool_calls[0].parse_error

    assert resp_sync.tool_calls[1].arguments == {}
    assert resp_sync.tool_calls[1].raw_arguments == '["not", "dict"]'
    assert resp_sync.tool_calls[1].parse_error is not None
    assert "expected JSON object" in resp_sync.tool_calls[1].parse_error

    # SSE truncated mid-JSON without content_block_stop + max_tokens
    sse_events = [
        (
            "content_block_start",
            '{"index": 0, "content_block": {"type": "tool_use", "id": "tu_3", "name": "apply_patch", "input": {}}}',
        ),
        (
            "content_block_delta",
            '{"index": 0, "delta": {"type": "input_json_delta", "partial_json": "{\\"path\\": \\"x.py\\", \\"patch\\": \\"unterminated"}}',
        ),
        (
            "message_delta",
            '{"delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 100}}',
        ),
    ]
    resp_sse = consume_anthropic_sse(sse_events)
    assert resp_sse.stop_reason == "max_tokens"
    assert resp_sse.truncated is True
    assert len(resp_sse.tool_calls) == 1
    tc = resp_sse.tool_calls[0]
    assert tc.arguments == {}
    assert tc.raw_arguments == '{"path": "x.py", "patch": "unterminated'
    assert tc.parse_error is not None
    assert "Invalid JSON arguments" in tc.parse_error
    # content_blocks must stay clean wire-format (no private error keys injected)
    assert set(resp_sse.content_blocks[0].keys()) <= {"type", "id", "name", "input"}


def test_malformed_tool_call_json_openai_responses_sync_and_sse() -> None:
    resp_sync = parse_openai_responses_response(
        {
            "status": "completed",
            "output": [
                {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "shell",
                    "arguments": '{"command": ',
                },
                {
                    "type": "function_call",
                    "call_id": "call_2",
                    "name": "shell",
                    "arguments": "[1, 2]",
                },
                {"type": "function_call", "call_id": "call_3", "name": "noop", "arguments": ""},
            ],
        }
    )
    assert resp_sync.tool_calls[0].arguments == {}
    assert resp_sync.tool_calls[0].raw_arguments == '{"command": '
    assert resp_sync.tool_calls[0].parse_error is not None
    assert "Invalid JSON arguments" in resp_sync.tool_calls[0].parse_error

    assert resp_sync.tool_calls[1].arguments == {}
    assert resp_sync.tool_calls[1].raw_arguments == "[1, 2]"
    assert resp_sync.tool_calls[1].parse_error is not None

    assert resp_sync.tool_calls[2].arguments == {}
    assert resp_sync.tool_calls[2].raw_arguments is None
    assert resp_sync.tool_calls[2].parse_error is None

    # SSE malformed JSON
    sse_events = [
        (
            "response.output_item.added",
            json.dumps(
                {
                    "output_index": 0,
                    "item": {
                        "id": "fc_1",
                        "call_id": "call_9",
                        "type": "function_call",
                        "name": "apply_patch",
                    },
                }
            ),
        ),
        ("response.function_call_arguments.delta", '{"item_id": "fc_1", "delta": "{\\"path\\": "}'),
        (
            "response.incomplete",
            json.dumps(
                {
                    "response": {
                        "status": "incomplete",
                        "incomplete_details": {"reason": "max_output_tokens"},
                        "output": [],
                    }
                }
            ),
        ),
    ]
    resp_sse = consume_openai_responses_sse(sse_events)
    assert resp_sse.stop_reason == "max_output_tokens"
    assert resp_sse.truncated is True
    assert resp_sse.tool_calls[0].arguments == {}
    assert resp_sse.tool_calls[0].raw_arguments == '{"path": '
    assert resp_sse.tool_calls[0].parse_error is not None


def test_malformed_tool_call_json_openai_chat_sync_and_sse() -> None:
    resp_sync = parse_openai_chat_response(
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "function": {"name": "read_file", "arguments": "{bad json"},
                            },
                            {"id": "c2", "function": {"name": "read_file", "arguments": "42"}},
                        ],
                    },
                }
            ]
        }
    )
    assert resp_sync.tool_calls[0].arguments == {}
    assert resp_sync.tool_calls[0].raw_arguments == "{bad json"
    assert resp_sync.tool_calls[0].parse_error is not None
    assert resp_sync.tool_calls[1].arguments == {}
    assert resp_sync.tool_calls[1].raw_arguments == "42"
    assert resp_sync.tool_calls[1].parse_error is not None

    sse_events = [
        (
            None,
            json.dumps(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "tc_1",
                                        "function": {
                                            "name": "apply_patch",
                                            "arguments": '{"path": ',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }
            ),
        ),
        (
            None,
            json.dumps(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [{"index": 0, "function": {"arguments": '"a.py"'}}]
                            },
                            "finish_reason": "length",
                        }
                    ]
                }
            ),
        ),
        (None, "[DONE]"),
    ]
    resp_sse = consume_openai_chat_sse(sse_events)
    assert resp_sse.stop_reason == "length"
    assert resp_sse.truncated is True
    assert resp_sse.tool_calls[0].arguments == {}
    assert resp_sse.tool_calls[0].raw_arguments == '{"path": "a.py"'
    assert resp_sse.tool_calls[0].parse_error is not None


# ---------------------------------------------------------------------------
# 4. stop_reason & truncated across all 4 transports (sync & SSE)
# ---------------------------------------------------------------------------
def test_stop_reason_and_truncated_all_four_transports() -> None:
    # Anthropic
    a_trunc = parse_anthropic_response(
        {"content": [{"type": "text", "text": "cut"}], "stop_reason": "max_tokens"}
    )
    assert a_trunc.stop_reason == "max_tokens"
    assert a_trunc.truncated is True
    a_ok = parse_anthropic_response(
        {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
    )
    assert a_ok.stop_reason == "end_turn"
    assert a_ok.truncated is False

    a_sse_ok = consume_anthropic_sse(
        [
            ("content_block_start", '{"index": 0, "content_block": {"type": "text", "text": ""}}'),
            (
                "content_block_delta",
                '{"index": 0, "delta": {"type": "text_delta", "text": "done"}}',
            ),
            (
                "message_delta",
                '{"delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}}',
            ),
        ]
    )
    assert a_sse_ok.stop_reason == "end_turn"
    assert a_sse_ok.truncated is False

    # OpenAI Responses
    r_trunc = parse_openai_responses_response(
        {
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [],
        }
    )
    assert r_trunc.stop_reason == "max_output_tokens"
    assert r_trunc.truncated is True

    r_filter = parse_openai_responses_response(
        {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}, "output": []}
    )
    assert r_filter.stop_reason == "content_filter"
    assert r_filter.truncated is False

    r_ok = parse_openai_responses_response({"status": "completed", "output": []})
    assert r_ok.stop_reason == "completed"
    assert r_ok.truncated is False

    # OpenAI Chat
    c_trunc = parse_openai_chat_response(
        {"choices": [{"finish_reason": "length", "message": {"content": "cut"}}]}
    )
    assert c_trunc.stop_reason == "length"
    assert c_trunc.truncated is True
    c_ok = parse_openai_chat_response(
        {"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]}
    )
    assert c_ok.stop_reason == "stop"
    assert c_ok.truncated is False

    # Gemini
    g_trunc = parse_gemini_response(
        {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "cut"}]}}]}
    )
    assert g_trunc.stop_reason == "MAX_TOKENS"
    assert g_trunc.truncated is True
    g_ok = parse_gemini_response(
        {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ok"}]}}]}
    )
    assert g_ok.stop_reason == "STOP"
    assert g_ok.truncated is False

    g_sse = consume_gemini_sse(
        [
            (None, json.dumps({"candidates": [{"content": {"parts": [{"text": "hi"}]}}]})),
            (
                None,
                json.dumps(
                    {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
                ),
            ),
        ]
    )
    assert g_sse.stop_reason == "MAX_TOKENS"
    assert g_sse.truncated is True


# ---------------------------------------------------------------------------
# 5. OpenAIResponsesTransport reasoning item preservation (sync + SSE + input)
# ---------------------------------------------------------------------------
def test_openai_responses_preserves_reasoning_items_roundtrip() -> None:
    reasoning_item = {
        "type": "reasoning",
        "id": "rs_123",
        "encrypted_content": "gAAAAABencrypted_blob",
        "summary": [{"type": "summary_text", "text": "Analyzed file structure"}],
    }
    sse_events = [
        ("response.reasoning_summary_text.delta", '{"delta": "Analyzed file structure"}'),
        ("response.output_item.done", json.dumps({"output_index": 0, "item": reasoning_item})),
        ("response.output_text.delta", '{"delta": "Reading file."}'),
        (
            "response.output_item.done",
            json.dumps(
                {
                    "output_index": 1,
                    "item": {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "read_file",
                        "arguments": '{"path": "a.py"}',
                    },
                }
            ),
        ),
        (
            "response.completed",
            json.dumps(
                {
                    "response": {
                        "status": "completed",
                        "output": [],
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                    }
                }
            ),
        ),
    ]
    sse_resp = consume_openai_responses_sse(sse_events)
    assert any(
        b.get("type") == "reasoning" and b.get("encrypted_content") == "gAAAAABencrypted_blob"
        for b in sse_resp.content_blocks
    )

    # Feed assistant turn (in exact AgentLoop shape: content + content_blocks + tool_calls) into next request
    next_req = ProviderRequest(
        model="gpt-5",
        messages=[
            {"role": "user", "content": "check a.py"},
            {
                "role": "assistant",
                "content": sse_resp.text,
                "content_blocks": sse_resp.content_blocks,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path": "a.py"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "file body"},
        ],
    )
    payload = build_openai_responses_payload(next_req)
    inp = payload["input"]
    # Order: user -> reasoning (verbatim) -> message -> function_call -> function_call_output
    assert inp[0]["role"] == "user"
    assert inp[1] == reasoning_item
    assert inp[2]["type"] == "message"
    assert inp[3]["type"] == "function_call"
    assert inp[3]["call_id"] == "call_1"
    assert inp[4]["type"] == "function_call_output"
    # No duplicate function_call items
    assert sum(1 for item in inp if item.get("type") == "function_call") == 1


def test_openai_responses_ignores_foreign_anthropic_content_blocks() -> None:
    req = ProviderRequest(
        model="gpt-5",
        messages=[
            {
                "role": "assistant",
                "content": "hello",
                "content_blocks": [
                    {"type": "thinking", "thinking": "claude thought", "signature": "sig_1"},
                    {"type": "text", "text": "hello"},
                ],
            }
        ],
    )
    payload = build_openai_responses_payload(req)
    assert len(payload["input"]) == 1
    assert payload["input"][0]["type"] == "message"


# ---------------------------------------------------------------------------
# 6. Gemini JSON Schema sanitization & SSE thoughtSignature preservation
# ---------------------------------------------------------------------------
def test_gemini_sanitizes_json_schema_recursively_without_mutating() -> None:
    original_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "path": {"type": "string", "default": "README.md"},
            "default": {"type": "string", "description": "Parameter literally named default"},
            "nested": _obj_schema(
                {
                    "items_list": {
                        "type": "array",
                        "items": _obj_schema(
                            {"name": {"type": "string", "default": "x"}}, ["name"]
                        ),
                    }
                },
                ["items_list"],
            ),
            "union_field": {
                "anyOf": [
                    _obj_schema({"a": {"type": "integer"}}, ["a"]),
                    {"type": "string", "default": "fallback"},
                ]
            },
        },
        "required": ["path"],
    }
    snapshot = json.dumps(original_schema, sort_keys=True)

    payload = build_gemini_payload(
        ProviderRequest(
            model="gemini-2.5-pro",
            messages=[{"role": "user", "content": "hi"}],
            tools=[{"name": "edit", "description": "Edit", "input_schema": original_schema}],
        )
    )
    # Original schema must NOT be mutated (frozen toolset invariant)
    assert json.dumps(original_schema, sort_keys=True) == snapshot

    params = payload["tools"][0]["functionDeclarations"][0]["parameters"]
    assert "additionalProperties" not in params
    assert "$schema" not in params
    assert "default" not in params["properties"]["path"]
    # Parameter literally named "default" must be preserved!
    assert "default" in params["properties"]
    assert params["properties"]["default"]["type"] == "string"
    # Nested object & array items & anyOf must be sanitized
    assert "additionalProperties" not in params["properties"]["nested"]
    item_schema = params["properties"]["nested"]["properties"]["items_list"]["items"]
    assert "additionalProperties" not in item_schema
    assert "default" not in item_schema["properties"]["name"]
    assert "additionalProperties" not in params["properties"]["union_field"]["anyOf"][0]
    assert "default" not in params["properties"]["union_field"]["anyOf"][1]

    # Direct helper check
    assert _sanitize_gemini_schema(_obj_schema({"x": {"type": "string"}}, ["x"])) == {
        "type": "object",
        "properties": {"x": {"type": "string"}},
        "required": ["x"],
    }


def test_gemini_sse_preserves_thought_signature_variants() -> None:
    # Thought signature on preceding thought part AND directly on functionCall part
    events = [
        (
            None,
            json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": "thinking...",
                                        "thought": True,
                                        "thoughtSignature": "sig_prev",
                                    }
                                ]
                            }
                        }
                    ]
                }
            ),
        ),
        (
            None,
            json.dumps(
                {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "read_file",
                                            "args": {"path": "a.py"},
                                        }
                                    },
                                    {
                                        "functionCall": {
                                            "name": "grep",
                                            "args": {"pattern": "foo"},
                                        },
                                        "thoughtSignature": "sig_direct",
                                    },
                                ]
                            },
                        }
                    ]
                }
            ),
        ),
    ]
    reasoning_chunks: list[str] = []
    resp = consume_gemini_sse(events, on_reasoning_delta=reasoning_chunks.append)
    assert reasoning_chunks == ["thinking..."]
    assert resp.stop_reason == "STOP"
    assert resp.truncated is False
    assert resp.tool_calls[0].thought_signature == "sig_prev"
    assert resp.tool_calls[1].thought_signature == "sig_direct"


# ---------------------------------------------------------------------------
# 7. Wave 2: OpenAI Responses encrypted reasoning include
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("model", "effort", "expect_include"),
    [
        ("gpt-5", None, True),
        ("openai/gpt-5-mini", None, True),
        ("o1-preview", None, True),
        ("o3-mini", None, True),
        ("o4-mini", None, True),
        ("codex-mini-latest", None, True),
        ("gpt-4.1", "medium", True),
        ("gpt-4.1", None, False),
        ("gpt-4o", None, False),
    ],
)
def test_openai_responses_encrypted_reasoning_include(
    model: str, effort: str | None, expect_include: bool
) -> None:
    payload = build_openai_responses_payload(
        ProviderRequest(
            model=model,
            effort=effort,
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert payload["store"] is False
    if expect_include:
        assert payload.get("include") == ["reasoning.encrypted_content"]
    else:
        assert "include" not in payload


# ---------------------------------------------------------------------------
# 8. Wave 2: Anthropic strict role alternation & thinking signature guard
# ---------------------------------------------------------------------------
def test_anthropic_thinking_signature_guard_and_role_merging() -> None:
    req = ProviderRequest(
        model="claude-sonnet-4-5",
        messages=[
            {"role": "user", "content": "part 1"},
            {"role": "user", "content": "part 2"},
            {
                "role": "assistant",
                "content": "fallback text",
                "content_blocks": [
                    {"type": "thinking", "thinking": "missing sig"},
                    {"type": "thinking", "thinking": "blank sig", "signature": "   "},
                    {"type": "thinking", "thinking": "valid", "signature": "sig_ok"},
                    {"type": "redacted_thinking", "data": "enc_data"},
                    {"type": "redacted_thinking", "data": ""},
                    {"type": "text", "text": "answer 1"},
                ],
            },
            {"role": "assistant", "content": "answer 2"},
            {"role": "tool", "tool_call_id": "tu_1", "content": "tool out"},
            {"role": "user", "content": "follow up"},
        ],
    )
    payload = build_anthropic_payload(req)
    msgs = payload["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]

    # Adjacent user messages merged
    assert msgs[0]["content"] == [
        {"type": "text", "text": "part 1"},
        {"type": "text", "text": "part 2"},
    ]

    # Assistant blocks keep valid thinking + redacted_thinking, drop corrupt ones, and merge answer 2
    asst_blocks = msgs[1]["content"]
    assert asst_blocks == [
        {"type": "thinking", "thinking": "valid", "signature": "sig_ok"},
        {"type": "redacted_thinking", "data": "enc_data"},
        {"type": "text", "text": "answer 1"},
        {"type": "text", "text": "answer 2"},
    ]

    # Adjacent tool_result (user) + user message merged
    assert msgs[2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "tu_1",
        "content": "tool out",
    }
    assert msgs[2]["content"][1]["type"] == "text"
    assert msgs[2]["content"][1]["text"] == "follow up"


def test_anthropic_corrupt_only_thinking_falls_back_and_prefill_merges() -> None:
    req = ProviderRequest(
        model="claude-sonnet-4-5",
        messages=[
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "content": "kept text",
                "content_blocks": [{"type": "thinking", "thinking": "no sig"}],
            },
        ],
        prefill_text="prefill",
    )
    payload = build_anthropic_payload(req)
    msgs = payload["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert [b["text"] for b in msgs[1]["content"]] == ["kept text", "prefill"]


# ---------------------------------------------------------------------------
# 9. Wave 2: HTTP-200 mid-stream error detection across all 4 SSE consumers
# ---------------------------------------------------------------------------
def test_http200_sse_errors_all_four_providers() -> None:
    # Anthropic
    with pytest.raises(ProviderError) as ant_ov:
        consume_anthropic_sse(
            [
                ("message_start", '{"message": {"usage": {"input_tokens": 10}}}'),
                (
                    "error",
                    '{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}',
                ),
            ]
        )
    assert ant_ov.value.kind == "overloaded"
    assert ant_ov.value.retryable is True

    with pytest.raises(ProviderError) as ant_ctx:
        consume_anthropic_sse(
            [
                (
                    "error",
                    '{"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long: 250000 tokens"}}',
                ),
            ]
        )
    assert ant_ctx.value.kind == "context_overflow"
    assert ant_ctx.value.retryable is False

    # OpenAI Responses: event: error & event: response.failed
    with pytest.raises(ProviderError) as oai_r_rl:
        consume_openai_responses_sse(
            [
                (
                    "error",
                    '{"type": "error", "code": "rate_limit_exceeded", "message": "Rate limit reached"}',
                ),
            ]
        )
    assert oai_r_rl.value.kind == "rate_limit"
    assert oai_r_rl.value.retryable is True

    with pytest.raises(ProviderError) as oai_r_ctx:
        consume_openai_responses_sse(
            [
                (
                    "response.failed",
                    json.dumps(
                        {
                            "type": "response.failed",
                            "response": {
                                "status": "failed",
                                "error": {
                                    "code": "context_length_exceeded",
                                    "message": "Your input exceeds the context window.",
                                },
                            },
                        }
                    ),
                ),
            ]
        )
    assert oai_r_ctx.value.kind == "context_overflow"
    assert oai_r_ctx.value.retryable is False

    # OpenAI Chat / OpenRouter / DeepSeek
    with pytest.raises(ProviderError) as chat_ov:
        consume_openai_chat_sse(
            [
                (
                    None,
                    json.dumps(
                        {
                            "error": {
                                "code": 529,
                                "type": "overloaded_error",
                                "message": "Upstream overloaded",
                            }
                        }
                    ),
                ),
            ]
        )
    assert chat_ov.value.kind == "overloaded"
    assert chat_ov.value.status_code == 529
    assert chat_ov.value.retryable is True

    with pytest.raises(ProviderError) as chat_choice_err:
        consume_openai_chat_sse(
            [
                (
                    None,
                    json.dumps(
                        {
                            "choices": [
                                {
                                    "error": {
                                        "code": 429,
                                        "message": "Rate limit exceeded",
                                    }
                                }
                            ]
                        }
                    ),
                ),
            ]
        )
    assert chat_choice_err.value.kind == "rate_limit"
    assert chat_choice_err.value.retryable is True

    # Gemini
    with pytest.raises(ProviderError) as gem_rl:
        consume_gemini_sse(
            [
                (
                    None,
                    json.dumps(
                        {
                            "error": {
                                "code": 429,
                                "status": "RESOURCE_EXHAUSTED",
                                "message": "Quota exceeded",
                            }
                        }
                    ),
                ),
            ]
        )
    assert gem_rl.value.kind == "rate_limit"
    assert gem_rl.value.status_code == 429
    assert gem_rl.value.retryable is True

    with pytest.raises(ProviderError) as gem_ctx:
        consume_gemini_sse(
            [
                (
                    None,
                    json.dumps(
                        {
                            "error": {
                                "code": 400,
                                "status": "INVALID_ARGUMENT",
                                "message": "Input exceeds the maximum number of tokens",
                            }
                        }
                    ),
                ),
            ]
        )
    assert gem_ctx.value.kind == "context_overflow"
    assert gem_ctx.value.retryable is False


def test_stream_with_retry_retries_pre_delta_http200_sse_error_and_stops_post_delta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    transport = AnthropicTransport(
        ProviderConfig(
            protocol="anthropic_messages",
            model="claude-sonnet-4-5",
            api_key="k",
            api_base="https://api.anthropic.com",
        )
    )
    req = ProviderRequest(model="claude-sonnet-4-5", messages=[{"role": "user", "content": "hi"}])

    # Case 1: Pre-delta overloaded_error (even after message_start) retries and succeeds
    attempts = 0

    def fake_pre_delta_open(_r: Any, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return _FakeHTTPResponse(
                [
                    b'event: message_start\ndata: {"message": {"usage": {"input_tokens": 5}}}\n\n',
                    b'event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}\n\n',
                ],
                content_type="text/event-stream",
            )
        return _FakeHTTPResponse(
            [
                b'event: content_block_start\ndata: {"index": 0, "content_block": {"type": "text", "text": ""}}\n\n',
                b'event: content_block_delta\ndata: {"index": 0, "delta": {"type": "text_delta", "text": "recovered"}}\n\n',
                b'event: message_delta\ndata: {"delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}\n\n',
            ],
            content_type="text/event-stream",
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_pre_delta_open)
    deltas: list[str] = []
    resp = transport.complete_stream_sync(req, on_delta=deltas.append)
    assert attempts == 2
    assert len(sleeps) == 1
    assert deltas == ["recovered"]
    assert resp.text == "recovered"

    # Case 2: Post-delta overloaded_error MUST NOT retry
    sleeps.clear()
    post_attempts = 0

    def fake_post_delta_open(_r: Any, timeout: float = 10.0) -> Any:
        nonlocal post_attempts
        post_attempts += 1
        return _FakeHTTPResponse(
            [
                b'event: content_block_start\ndata: {"index": 0, "content_block": {"type": "text", "text": ""}}\n\n',
                b'event: content_block_delta\ndata: {"index": 0, "delta": {"type": "text_delta", "text": "partial "}}\n\n',
                b'event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded mid-stream"}}\n\n',
            ],
            content_type="text/event-stream",
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_post_delta_open)
    partial_deltas: list[str] = []
    with pytest.raises(ProviderError) as exc_info:
        transport.complete_stream_sync(req, on_delta=partial_deltas.append)
    assert post_attempts == 1
    assert sleeps == []
    assert partial_deltas == ["partial "]
    assert exc_info.value.kind == "overloaded"
    assert exc_info.value.retryable is True

    # Case 3: Non-retryable pre-delta context_overflow MUST NOT retry
    sleeps.clear()
    ctx_attempts = 0

    def fake_ctx_open(_r: Any, timeout: float = 10.0) -> Any:
        nonlocal ctx_attempts
        ctx_attempts += 1
        return _FakeHTTPResponse(
            [
                b'event: error\ndata: {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long"}}\n\n',
            ],
            content_type="text/event-stream",
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_ctx_open)
    with pytest.raises(ProviderError) as ctx_info:
        transport.complete_stream_sync(req)
    assert ctx_attempts == 1
    assert sleeps == []
    assert ctx_info.value.kind == "context_overflow"
    assert ctx_info.value.retryable is False


# ---------------------------------------------------------------------------
# 10. P1 De-Hardcoding: ProviderConfig, [retry], [protocol_overrides], [pricing]
# ---------------------------------------------------------------------------
def test_resolve_provider_config_loads_retry_timeout_and_provider_overrides(
    tobi_home, workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = config_path("user")
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(
        """
[retry]
max_retries = 5
base_delay_s = 0.25
max_delay_s = 4.0
timeout_s = 90.0

[protocol_overrides]
"custom-proto-*" = "openai_responses"
"acme/my-claude-clone" = "anthropic_messages"
"invalid-model" = "not_a_protocol"

[providers.my_oai]
protocol = "openai_responses"
api_base = "https://gateway.example.test/v1"
default_model = "o5-preview"
api_key = "sk-test"
timeout_s = 45.0
max_retries = 1
retry_base_delay_s = 0.1
retry_max_delay_s = 2.0
reasoning_models = ["o5", "acme-reason-*"]
include_encrypted_reasoning = true

[providers.my_ant]
protocol = "anthropic_messages"
api_base = "https://ant.example.test"
default_model = "claude-sonnet-4-5"
api_key = "sk-ant"

[providers.my_ant.thinking_budgets]
low = 1024
high = 24000
ultra = 48000
""",
        encoding="utf-8",
    )

    # Path A: provider-level overrides beat global [retry]
    oai_cfg = resolve_provider_config(provider="my_oai", workspace_root=str(workspace))
    assert oai_cfg is not None
    assert oai_cfg.timeout_s == 45.0
    assert oai_cfg.max_retries == 1
    assert oai_cfg.retry_base_delay_s == 0.1
    assert oai_cfg.retry_max_delay_s == 2.0
    assert oai_cfg.reasoning_models == ["o5", "acme-reason-*"]
    assert oai_cfg.include_encrypted_reasoning is True

    # Provider without its own retry inherits global [retry] + keeps thinking_budgets
    ant_cfg = resolve_provider_config(provider="my_ant", workspace_root=str(workspace))
    assert ant_cfg is not None
    assert ant_cfg.timeout_s == 90.0
    assert ant_cfg.max_retries == 5
    assert ant_cfg.retry_base_delay_s == 0.25
    assert ant_cfg.retry_max_delay_s == 4.0
    assert ant_cfg.thinking_budgets == {"low": 1024, "high": 24000, "ultra": 48000}

    # Path B (env-only) inherits global [retry] and [protocol_overrides]
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    env_cfg = resolve_provider_config(model="custom-proto-v2", workspace_root=str(workspace))
    assert env_cfg is not None
    assert env_cfg.protocol == "openai_responses"
    assert env_cfg.max_retries == 5
    assert env_cfg.timeout_s == 90.0

    # infer_protocol & resolve_thread_defaults honor [protocol_overrides] and ignore invalid entries
    assert infer_protocol("custom-proto-99") == "openai_responses"
    assert infer_protocol("acme/my-claude-clone") == "anthropic_messages"
    assert infer_protocol("invalid-model") == "openai_chat"
    assert infer_protocol("foo-bar", protocol_overrides={"foo-": "gemini"}) == "gemini"
    td = resolve_thread_defaults(model="custom-proto-v3", workspace_root=str(workspace))
    assert td["provider_protocol"] == "openai_responses"


def test_transports_plumb_timeout_retry_thinking_budgets_and_reasoning_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    # 1. Anthropic custom thinking budgets + config timeout_s + max_retries=0
    seen_timeouts: list[float] = []
    seen_bodies: list[dict[str, Any]] = []

    def fake_ant_open(http_req: urllib.request.Request, timeout: float = 10.0) -> Any:
        seen_timeouts.append(timeout)
        seen_bodies.append(json.loads(http_req.data.decode("utf-8")))  # type: ignore[union-attr]
        return _FakeHTTPResponse(
            [
                json.dumps(
                    {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}
                ).encode("utf-8")
            ]
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_ant_open)
    ant_t = AnthropicTransport(
        ProviderConfig(
            protocol="anthropic_messages",
            model="claude-sonnet-4-5",
            api_key="k",
            api_base="https://api.anthropic.com",
            timeout_s=42.0,
            thinking_budgets={"high": 24000, "ultra": 48000},
        )
    )
    ant_t.complete_sync(
        ProviderRequest(
            model="claude-sonnet-4-5",
            effort="ultra",
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert seen_timeouts[-1] == pytest.approx(42.0)
    assert seen_bodies[-1]["thinking"] == {"type": "enabled", "budget_tokens": 48000}
    assert seen_bodies[-1]["max_tokens"] == 48000 + 4096

    # Explicit non-default req.timeout_s wins over config.timeout_s
    ant_t.complete_sync(
        ProviderRequest(
            model="claude-sonnet-4-5",
            timeout_s=12.0,
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert seen_timeouts[-1] == pytest.approx(12.0)

    # 2. Gemini custom thinking budgets
    gem_payload = build_gemini_payload(
        ProviderRequest(
            model="gemini-2.5-pro",
            effort="low",
            messages=[{"role": "user", "content": "hi"}],
        ),
        thinking_budgets={"low": 1500},
    )
    assert gem_payload["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 1500

    # 3. OpenAI Responses reasoning_models + include_encrypted_reasoning toggle
    custom_r = build_openai_responses_payload(
        ProviderRequest(model="o5-mini", messages=[{"role": "user", "content": "hi"}]),
        reasoning_models=["o5"],
    )
    assert custom_r.get("include") == ["reasoning.encrypted_content"]

    opt_out = build_openai_responses_payload(
        ProviderRequest(model="gpt-5", effort="high", messages=[{"role": "user", "content": "hi"}]),
        include_encrypted_reasoning=False,
    )
    assert "include" not in opt_out

    opt_in = build_openai_responses_payload(
        ProviderRequest(model="gpt-4o", messages=[{"role": "user", "content": "hi"}]),
        include_encrypted_reasoning=True,
    )
    assert opt_in.get("include") == ["reasoning.encrypted_content"]

    # 4. OpenAI Chat honors config.max_retries = 0 (fails immediately without sleeping)
    attempts = 0

    def fake_429(_r: Any, timeout: float = 10.0) -> Any:
        nonlocal attempts
        attempts += 1
        raise _make_http_error(429, "rate limited")

    monkeypatch.setattr(urllib.request, "urlopen", fake_429)
    chat_t = OpenAIChatTransport(
        ProviderConfig(
            protocol="openai_chat",
            model="deepseek-chat",
            api_key="k",
            api_base="https://api.deepseek.com/v1",
            max_retries=0,
        )
    )
    with pytest.raises(ProviderError) as exc_info:
        chat_t.complete_sync(
            ProviderRequest(model="deepseek-chat", messages=[{"role": "user", "content": "hi"}])
        )
    assert attempts == 1
    assert sleeps == []
    assert exc_info.value.kind == "rate_limit"


def test_pricing_config_offline_and_catalog_urls_overrides(
    tobi_home, workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = config_path("user")
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(
        """
[pricing]
offline = true

[pricing.catalog_urls]
litellm = "https://mirror.internal.test/litellm.json"
openrouter = ""
models_dev = ""
""",
        encoding="utf-8",
    )

    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network must not be called when [pricing].offline = true")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_network)

    # load_pricing_overrides must not treat offline or catalog_urls as model rates
    assert load_pricing_overrides(workspace_root=str(workspace)) == {}

    # refresh_pricing_cache returns 0 without touching network
    count, info = refresh_pricing_cache(workspace_root=str(workspace))
    assert count == 0
    assert "offline" in (info or "").lower()

    # resolve_or_fetch_pricing skips remote fetch and stays honestly estimated_ratio
    _rates, source, note = resolve_or_fetch_pricing(
        "totally-unknown-airgapped-model",
        fetch_remote=True,
        workspace_root=str(workspace),
    )
    assert source == "estimated_ratio"
    assert "offline" in (note or "").lower()

    # Now disable offline and verify custom catalog_urls are used & empty URLs skipped
    cfg_file.write_text(
        """
[pricing]
offline = false

[pricing.catalog_urls]
litellm = "https://mirror.internal.test/litellm.json"
openrouter = ""
models_dev = ""
""",
        encoding="utf-8",
    )
    fetched_urls: list[str] = []

    def _fake_mirror_open(req: urllib.request.Request, timeout: float = 8.0) -> Any:
        fetched_urls.append(req.full_url)
        body = json.dumps(
            {
                "mirror-model-1": {
                    "mode": "chat",
                    "input_cost_per_token": 0.000002,
                    "output_cost_per_token": 0.000008,
                }
            }
        ).encode("utf-8")
        return _FakeHTTPResponse([body], content_type="application/json")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_mirror_open)
    cnt2, src2 = refresh_pricing_cache(workspace_root=str(workspace))
    assert fetched_urls == ["https://mirror.internal.test/litellm.json"]
    assert cnt2 >= 1
    assert src2 is not None and "litellm" in src2


def test_urlopen_with_retry_sets_default_user_agent_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_ua: list[str | None] = []

    def _capture_urlopen(req: urllib.request.Request, timeout: float = 8.0) -> Any:
        ua = next(
            (v for k, v in req.header_items() if k.lower() == "user-agent"),
            None,
        )
        seen_ua.append(ua)
        return _FakeHTTPResponse([b"{}"], content_type="application/json")

    monkeypatch.setattr(urllib.request, "urlopen", _capture_urlopen)

    urlopen_with_retry(
        lambda: urllib.request.Request("https://example.test/v1/chat/completions", method="POST"),
        timeout_s=5.0,
        max_retries=0,
    )
    urlopen_with_retry(
        lambda: urllib.request.Request(
            "https://example.test/v1/chat/completions",
            headers={"User-Agent": "custom-client/2.0"},
            method="POST",
        ),
        timeout_s=5.0,
        max_retries=0,
    )

    assert len(seen_ua) == 2
    assert seen_ua[0] is not None and seen_ua[0].startswith("tobi-harness/")
    assert seen_ua[1] == "custom-client/2.0"


def test_classify_blocking_io_and_eagain_retryable() -> None:
    import errno as _errno

    bio_err = classify_http_error(
        BlockingIOError(_errno.EAGAIN, "Resource temporarily unavailable")
    )
    assert bio_err.kind == "network"
    assert bio_err.retryable is True

    os_err = classify_http_error(OSError(_errno.EAGAIN, "Resource temporarily unavailable"))
    assert os_err.kind == "network"
    assert os_err.retryable is True


def test_httpx_client_disables_http2_and_refreshes_on_system_proxy_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tobi_harness.providers import retry as retry_mod

    if retry_mod.httpx is None:
        pytest.skip("httpx not installed")

    captured_kwargs: list[dict[str, Any]] = []

    class _DummyClient:
        def __init__(self, **kwargs: Any) -> None:
            captured_kwargs.append(dict(kwargs))

        def close(self) -> None:
            pass

    proxy_state = {"https": "http://127.0.0.1:7890"}
    monkeypatch.setattr(retry_mod.httpx, "Client", _DummyClient)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: dict(proxy_state))
    retry_mod.close_httpx_client()
    try:
        c1 = retry_mod._get_httpx_client()
        assert captured_kwargs[-1]["http2"] is False
        assert captured_kwargs[-1]["trust_env"] is True
        # Same system proxies -> cached client reused
        assert retry_mod._get_httpx_client() is c1

        # System proxy toggled at runtime -> fresh client created
        proxy_state.clear()
        c2 = retry_mod._get_httpx_client()
        assert c2 is not c1
        assert len(captured_kwargs) == 2
    finally:
        retry_mod.close_httpx_client()
