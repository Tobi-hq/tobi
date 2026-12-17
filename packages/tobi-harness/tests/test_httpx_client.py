"""Unit tests verifying the pooled ``httpx`` client, retry, SSE, and discovery integration."""

from __future__ import annotations

import json
import urllib.request

import httpx
import pytest

from tobi_harness.providers.discovery import fetch_provider_models
from tobi_harness.providers.retry import (
    DEFAULT_USER_AGENT,
    ProviderError,
    read_json_with_retry,
    set_httpx_transport_for_tests,
    stream_with_retry,
)
from tobi_harness.providers.sse import iter_sse_events


def test_read_json_with_retry_via_httpx_mock_transport():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers.get("user-agent") == DEFAULT_USER_AGENT
        if calls == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "0"},
                json={"error": {"message": "rate limited"}},
            )
        return httpx.Response(200, json={"ok": True, "echo": json.loads(request.content.decode())})

    set_httpx_transport_for_tests(httpx.MockTransport(handler))
    try:
        sleeps: list[float] = []
        res = read_json_with_retry(
            lambda: urllib.request.Request(
                "https://api.example.com/v1/chat/completions",
                data=b'{"model":"test"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            ),
            timeout_s=5.0,
            max_retries=2,
            sleep_fn=sleeps.append,
        )
        assert res == {"ok": True, "echo": {"model": "test"}}
        assert calls == 2
        assert sleeps == [0.0]
    finally:
        set_httpx_transport_for_tests(None)


@pytest.mark.parametrize(
    ("status", "body", "expected_kind", "expected_retryable"),
    [
        (401, {"error": {"message": "invalid api key"}}, "auth", False),
        (400, {"error": {"message": "maximum context length exceeded"}}, "context_overflow", False),
        (400, {"error": {"message": "invalid parameter"}}, "bad_request", False),
    ],
)
def test_httpx_status_error_classification(status, body, expected_kind, expected_retryable):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    set_httpx_transport_for_tests(httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as exc_info:
            read_json_with_retry(
                lambda: urllib.request.Request("https://api.example.com/v1/responses"),
                timeout_s=5.0,
                max_retries=2,
                sleep_fn=lambda _: None,
            )
        assert exc_info.value.kind == expected_kind
        assert exc_info.value.status_code == status
        assert exc_info.value.retryable is expected_retryable
    finally:
        set_httpx_transport_for_tests(None)


def test_httpx_connect_and_timeout_errors_retry_and_recover():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("connection reset", request=request)
        if attempts == 2:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={"recovered": True})

    set_httpx_transport_for_tests(httpx.MockTransport(handler))
    try:
        sleeps: list[float] = []
        res = read_json_with_retry(
            lambda: urllib.request.Request("https://api.example.com/v1/chat/completions"),
            timeout_s=5.0,
            max_retries=3,
            base_delay_s=0.1,
            max_delay_s=0.1,
            sleep_fn=sleeps.append,
        )
        assert res == {"recovered": True}
        assert attempts == 3
        assert len(sleeps) == 2
    finally:
        set_httpx_transport_for_tests(None)


def test_httpx_sse_stream_and_midstream_no_retry():
    sse_payload = (
        b'event: delta\ndata: {"text":"Hello "}\n\n'
        b'event: delta\ndata: {"text":"world"}\n\n'
        b"data: [DONE]\n\n"
    )
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_payload,
        )

    set_httpx_transport_for_tests(httpx.MockTransport(handler))
    try:

        def _consume(resp, on_delta, on_reasoning_delta):
            parts: list[str] = []
            for _ev, data in iter_sse_events(resp):
                if data == "[DONE]":
                    break
                txt = json.loads(data)["text"]
                on_delta(txt)
                parts.append(txt)
            return "".join(parts)

        text = stream_with_retry(
            lambda: urllib.request.Request("https://api.example.com/v1/responses", method="POST"),
            _consume,
            timeout_s=5.0,
            on_delta=lambda _: None,
        )
        assert text == "Hello world"
        assert attempts == 1
    finally:
        set_httpx_transport_for_tests(None)

    class _DroppingStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"text":"partial"}\n\n'
            raise httpx.RemoteProtocolError("stream dropped mid-response")

    drop_attempts = 0

    def drop_handler(request: httpx.Request) -> httpx.Response:
        nonlocal drop_attempts
        drop_attempts += 1
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=_DroppingStream(),
        )

    set_httpx_transport_for_tests(httpx.MockTransport(drop_handler))
    try:

        def _consume_drop(resp, on_delta, on_reasoning_delta):
            for _ev, data in iter_sse_events(resp):
                on_delta(json.loads(data)["text"])
            return "unreachable"

        with pytest.raises(ProviderError) as exc_info:
            stream_with_retry(
                lambda: urllib.request.Request("https://api.example.com/v1/responses"),
                _consume_drop,
                timeout_s=5.0,
                max_retries=3,
                on_delta=lambda _: None,
                sleep_fn=lambda _: None,
            )
        assert exc_info.value.kind == "network"
        assert drop_attempts == 1
    finally:
        set_httpx_transport_for_tests(None)


def test_fetch_provider_models_via_httpx():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.example.com/v1/models"
        assert request.headers.get("authorization") == "Bearer sk-test"
        return httpx.Response(
            200,
            json={"data": [{"id": "gpt-5.2", "owned_by": "openai"}]},
        )

    set_httpx_transport_for_tests(httpx.MockTransport(handler))
    try:
        models, err = fetch_provider_models(
            protocol="openai_responses",
            api_base="https://api.example.com",
            api_key="sk-test",
        )
        assert err is None
        assert [m.id for m in models] == ["gpt-5.2"]
    finally:
        set_httpx_transport_for_tests(None)
