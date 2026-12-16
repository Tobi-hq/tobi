"""Tests for SSE streaming across all 4 native transports and AgentLoop."""

from __future__ import annotations

import io
import json

from tobi_harness.providers import ProviderRequest, ProviderResponse, ToolCallRequest
from tobi_harness.providers.anthropic import consume_anthropic_sse
from tobi_harness.providers.gemini import consume_gemini_sse
from tobi_harness.providers.openai_chat import consume_openai_chat_sse
from tobi_harness.providers.openai_responses import consume_openai_responses_sse
from tobi_harness.providers.sse import bridge_sync_stream, iter_sse_events
from tobi_harness.runtime import AgentLoop
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def test_iter_sse_events_parses_events_and_comments() -> None:
    raw = (
        b": keepalive\n"
        b"event: response.output_text.delta\n"
        b'data: {"delta": "Hello "}\n\n'
        b"data: line1\n"
        b"data: line2\n\n"
    )
    events = list(iter_sse_events(io.BytesIO(raw)))
    assert events == [
        ("response.output_text.delta", '{"delta": "Hello "}'),
        (None, "line1\nline2"),
    ]


def test_consume_openai_responses_sse_streams_text_tools_and_usage() -> None:
    events = [
        ("response.output_text.delta", '{"delta": "Checking "}'),
        ("response.output_text.delta", '{"delta": "files."}'),
        ("response.reasoning_summary_text.delta", '{"delta": "Need git status"}'),
        (
            "response.output_item.added",
            json.dumps(
                {
                    "output_index": 1,
                    "item": {
                        "id": "fc_1",
                        "call_id": "call_1",
                        "type": "function_call",
                        "name": "shell",
                    },
                }
            ),
        ),
        (
            "response.function_call_arguments.delta",
            '{"item_id": "fc_1", "delta": "{\\"command\\": "}',
        ),
        (
            "response.function_call_arguments.delta",
            '{"item_id": "fc_1", "delta": "\\"git status\\"}"}',
        ),
        (
            "response.completed",
            json.dumps(
                {
                    "response": {
                        "output": [],
                        "usage": {
                            "input_tokens": 500,
                            "output_tokens": 35,
                            "input_tokens_details": {"cached_tokens": 400},
                        },
                    }
                }
            ),
        ),
    ]
    deltas: list[str] = []
    resp = consume_openai_responses_sse(events, on_delta=deltas.append)
    assert deltas == ["Checking ", "files."]
    assert resp.text == "Checking files."
    assert resp.reasoning_content == "Need git status"
    assert resp.tool_calls[0].id == "call_1"
    assert resp.tool_calls[0].name == "shell"
    assert resp.tool_calls[0].arguments == {"command": "git status"}
    assert resp.prompt_tokens == 500
    assert resp.cached_tokens == 400
    assert resp.completion_tokens == 35


def test_consume_openai_chat_sse_streams_deltas_tools_and_usage() -> None:
    events = [
        (None, json.dumps({"choices": [{"delta": {"reasoning_content": "plan"}}]})),
        (None, json.dumps({"choices": [{"delta": {"content": "Hi "}}]})),
        (None, json.dumps({"choices": [{"delta": {"content": "there"}}]})),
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
                                        "id": "tc_0",
                                        "function": {"name": "read_file", "arguments": '{"path": '},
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
                                "tool_calls": [{"index": 0, "function": {"arguments": '"a.py"}'}}]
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
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 300,
                        "completion_tokens": 20,
                        "prompt_tokens_details": {"cached_tokens": 250},
                    },
                }
            ),
        ),
        (None, "[DONE]"),
    ]
    deltas: list[str] = []
    resp = consume_openai_chat_sse(events, on_delta=deltas.append)
    assert deltas == ["Hi ", "there"]
    assert resp.text == "Hi there"
    assert resp.reasoning_content == "plan"
    assert resp.tool_calls[0].name == "read_file"
    assert resp.tool_calls[0].arguments == {"path": "a.py"}
    assert resp.cached_tokens == 250
    assert resp.prompt_tokens == 300


def test_consume_anthropic_sse_preserves_thinking_signatures_and_cache() -> None:
    events = [
        (
            "message_start",
            json.dumps(
                {
                    "message": {
                        "usage": {
                            "input_tokens": 100,
                            "cache_read_input_tokens": 800,
                            "cache_creation_input_tokens": 50,
                        }
                    }
                }
            ),
        ),
        (
            "content_block_start",
            '{"index": 0, "content_block": {"type": "thinking", "thinking": ""}}',
        ),
        (
            "content_block_delta",
            '{"index": 0, "delta": {"type": "thinking_delta", "thinking": "step 1"}}',
        ),
        (
            "content_block_delta",
            '{"index": 0, "delta": {"type": "signature_delta", "signature": "sig_9"}}',
        ),
        ("content_block_stop", '{"index": 0}'),
        ("content_block_start", '{"index": 1, "content_block": {"type": "text", "text": ""}}'),
        ("content_block_delta", '{"index": 1, "delta": {"type": "text_delta", "text": "Done "}}'),
        ("content_block_delta", '{"index": 1, "delta": {"type": "text_delta", "text": "now."}}'),
        ("content_block_stop", '{"index": 1}'),
        (
            "content_block_start",
            '{"index": 2, "content_block": {"type": "tool_use", "id": "tu_1", "name": "grep", "input": {}}}',
        ),
        (
            "content_block_delta",
            '{"index": 2, "delta": {"type": "input_json_delta", "partial_json": "{\\"pattern\\": \\"foo\\"}"}}',
        ),
        ("content_block_stop", '{"index": 2}'),
        ("message_delta", '{"usage": {"output_tokens": 42}}'),
    ]
    deltas: list[str] = []
    resp = consume_anthropic_sse(events, on_delta=deltas.append)
    assert deltas == ["Done ", "now."]
    assert resp.text == "Done now."
    assert resp.reasoning_content == "step 1"
    assert resp.content_blocks[0]["signature"] == "sig_9"
    assert resp.tool_calls[0].name == "grep"
    assert resp.tool_calls[0].arguments == {"pattern": "foo"}
    assert resp.cached_tokens == 800
    assert resp.cache_write_tokens == 50
    assert resp.completion_tokens == 42


def test_consume_gemini_sse_streams_text_and_thought_signature() -> None:
    events = [
        (None, json.dumps({"candidates": [{"content": {"parts": [{"text": "Alpha "}]}}]})),
        (
            None,
            json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "Beta"},
                                    {
                                        "functionCall": {
                                            "name": "glob",
                                            "args": {"pattern": "*.py"},
                                        },
                                        "thoughtSignature": "ts_7",
                                    },
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 400,
                        "cachedContentTokenCount": 300,
                        "candidatesTokenCount": 18,
                    },
                }
            ),
        ),
    ]
    deltas: list[str] = []
    resp = consume_gemini_sse(events, on_delta=deltas.append)
    assert deltas == ["Alpha ", "Beta"]
    assert resp.text == "Alpha Beta"
    assert resp.tool_calls[0].thought_signature == "ts_7"
    assert resp.cached_tokens == 300
    assert resp.completion_tokens == 18


async def test_bridge_sync_stream_and_agent_loop_emit_live_deltas(tmp_path) -> None:
    from tobi_harness.kernel import ServerKernel

    seen_bridge: list[str] = []

    def _sync_worker(emit):
        emit("one-")
        emit("two")
        return ProviderResponse(text="one-two")

    b_resp = await bridge_sync_stream(_sync_worker, on_delta=seen_bridge.append)
    assert seen_bridge == ["one-", "two"]
    assert b_resp.text == "one-two"

    k = ServerKernel(
        store=SessionStore(tmp_path / "s.sqlite"),
        archive=ArchiveStore(tmp_path / "sess"),
        workspace_root=str(tmp_path),
    )
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    st = k._require_thread(tc["thread_id"])

    class _StreamingTransport:
        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            raise AssertionError("complete_stream must be preferred when available")

        async def complete_stream(self, req: ProviderRequest, on_delta=None) -> ProviderResponse:
            for chunk in ("Hel", "lo ", "stream!"):
                if on_delta is not None:
                    on_delta(chunk)
            return ProviderResponse(
                text="Hello stream!",
                tool_calls=[],
                prompt_tokens=50,
                cached_tokens=40,
                uncached_tokens=10,
                completion_tokens=5,
            )

    events: list[dict] = []
    k.subscribe(st.thread_id, events.append)
    loop = AgentLoop(kernel=k, transport=_StreamingTransport())
    await loop.run_turn(st, "turn_stream", "say hi", 1)

    delta_texts = [
        (e["payload"].get("delta") or {}).get("text")
        for e in events
        if e["event"] == "item.delta" and e["payload"].get("kind") == "assistant_message"
    ]
    assert delta_texts == ["Hel", "lo ", "stream!"]
    completed = [
        e["payload"].get("text")
        for e in events
        if e["event"] == "item.completed" and e["payload"].get("kind") == "assistant_message"
    ]
    assert completed == ["Hello stream!"]
    _ = ToolCallRequest
