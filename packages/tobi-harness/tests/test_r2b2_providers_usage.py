"""Unit tests for R2-Batch 2 provider usage parsing fixes (R2-P1-1, R2-P1-2, R2-P2-5)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from tobi_core.cost import CloudApiCostModel
from tobi_core.types import TokenUsage

from tobi_harness.providers.gemini import consume_gemini_sse, parse_gemini_response
from tobi_harness.providers.openai_chat import (
    consume_openai_chat_sse,
    parse_openai_chat_response,
)
from tobi_harness.providers.plugin_transports import PluginCustomTransport
from tobi_harness.providers.types import ProviderConfig, ProviderRequest


def test_openai_chat_deepseek_does_not_double_bill_cache_miss():
    payload = {
        "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 100_000,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 100_000,
            "completion_tokens": 0,
        },
    }
    resp = parse_openai_chat_response(payload)
    assert resp.prompt_tokens == 100_000
    assert resp.cached_tokens == 0
    assert resp.uncached_tokens == 100_000
    assert resp.cache_write_tokens == 0

    cm = CloudApiCostModel(model="deepseek-chat")
    cost = cm.turn_cost(
        TokenUsage(
            prompt_tokens=resp.prompt_tokens,
            cached_tokens=resp.cached_tokens,
            uncached_tokens=resp.uncached_tokens,
            cache_write_tokens=resp.cache_write_tokens,
            completion_tokens=resp.completion_tokens,
        )
    )
    assert cost == pytest.approx(0.0270)


def test_openai_chat_sse_deepseek_does_not_double_bill_cache_miss():
    events = [
        (
            None,
            json.dumps(
                {
                    "choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": 100_000,
                        "prompt_cache_hit_tokens": 20_000,
                        "prompt_cache_miss_tokens": 80_000,
                        "completion_tokens": 500,
                    },
                }
            ),
        ),
        (None, "[DONE]"),
    ]
    resp = consume_openai_chat_sse(events)
    assert resp.prompt_tokens == 100_000
    assert resp.cached_tokens == 20_000
    assert resp.uncached_tokens == 80_000
    assert resp.cache_write_tokens == 0
    assert resp.completion_tokens == 500


def test_gemini_response_includes_thoughts_token_count():
    data = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": "thinking...", "thought": True},
                        {"text": "answer"},
                    ]
                },
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 5000,
            "cachedContentTokenCount": 3000,
            "candidatesTokenCount": 500,
            "thoughtsTokenCount": 12_000,
        },
    }
    resp = parse_gemini_response(data)
    assert resp.prompt_tokens == 5000
    assert resp.cached_tokens == 3000
    assert resp.uncached_tokens == 2000
    assert resp.completion_tokens == 12_500


def test_gemini_sse_includes_thoughts_token_count():
    events = [
        (
            None,
            json.dumps(
                {
                    "candidates": [
                        {
                            "content": {"parts": [{"text": "reason", "thought": True}]},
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
                            "content": {"parts": [{"text": "done"}]},
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 4000,
                        "cachedContentTokenCount": 1000,
                        "candidatesTokenCount": 300,
                        "thoughtsTokenCount": 7000,
                    },
                }
            ),
        ),
    ]
    resp = consume_gemini_sse(events)
    assert resp.prompt_tokens == 4000
    assert resp.cached_tokens == 1000
    assert resp.uncached_tokens == 3000
    assert resp.completion_tokens == 7300


def test_plugin_custom_transport_defaults_omitted_uncached_tokens():
    class _FakePluginHost:
        def __init__(self, raw: dict[str, Any]) -> None:
            self._raw = raw

        async def provider_stream_complete(
            self, payload: dict[str, Any], on_chunk: Any = None, timeout: float = 30.0
        ) -> dict[str, Any]:
            return self._raw

    def _make_transport(raw: dict[str, Any]) -> PluginCustomTransport:
        bridge = SimpleNamespace(
            _loop=None,
            _capture_loop=lambda: None,
            _owner_for_provider_or_protocol=lambda **_: "",
            kernel=SimpleNamespace(
                marketplace=SimpleNamespace(get_plugin_settings=lambda _: {}),
                plugin_host=_FakePluginHost(raw),
            ),
        )
        cfg = ProviderConfig(protocol="openai_chat", model="custom-model")
        return PluginCustomTransport(bridge, config=cfg, protocol_id="custom")

    req = ProviderRequest(model="custom-model", messages=[{"role": "user", "content": "hi"}])

    # Omitted uncached_tokens -> derived from prompt - cached - cache_write
    tr_omitted = _make_transport(
        {
            "text": "ok",
            "prompt_tokens": 10_000,
            "cached_tokens": 3_000,
            "cache_write_tokens": 1_000,
            "completion_tokens": 200,
        }
    )
    resp1 = asyncio.run(tr_omitted.complete(req))
    assert resp1.uncached_tokens == 6_000

    # Explicit uncached_tokens=0 is respected
    tr_explicit = _make_transport(
        {
            "text": "ok",
            "prompt_tokens": 10_000,
            "cached_tokens": 10_000,
            "uncached_tokens": 0,
            "completion_tokens": 50,
        }
    )
    resp2 = asyncio.run(tr_explicit.complete(req))
    assert resp2.uncached_tokens == 0
