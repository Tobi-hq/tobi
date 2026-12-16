"""Tests for Milestone 1-3 upgrades:
- serve_stdio single-envelope notifications & Router.close() cleanup
- WebSocket disconnect unsubscribe
- _rehydrate_thread restoring horizon_step, turn_index & ledger from turn.started
- subproc Windows safety (DEVNULL stdin + CREATE_NO_WINDOW)
- Pure-.md prompt loading & non-bare static_prefix
- 4 native ProviderTransport payload/response handlers
- Multi-step AgentLoop with tool execution + KV-warm /btw
- CompactContextEngine single-pass compaction (.md prompt) + role-safe projection
"""

from __future__ import annotations

import asyncio
import subprocess
import sys

import pytest
from tobi_core import CompactConfig, CompactContextEngine, CompactionPlan, TurnMeta
from tobi_core.compact import format_compact_prompt

from tobi_harness.app_server.router import Router, serve_stdio
from tobi_harness.kernel import ServerKernel
from tobi_harness.prompts import load_prompt, render_base_system_prompt, render_command_prompt
from tobi_harness.providers import (
    ProviderConfig,
    ProviderRequest,
    ProviderResponse,
    ToolCallRequest,
    infer_protocol,
    make_transport,
    resolve_provider_config,
)
from tobi_harness.providers.anthropic import build_anthropic_payload, parse_anthropic_response
from tobi_harness.providers.gemini import build_gemini_payload, parse_gemini_response
from tobi_harness.providers.openai_chat import build_openai_chat_payload, parse_openai_chat_response
from tobi_harness.providers.openai_responses import (
    build_openai_responses_payload,
    parse_openai_responses_response,
)
from tobi_harness.runtime import AgentLoop
from tobi_harness.sandbox import subproc
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


# ---------------------------------------------------------------------------
# 1. serve_stdio single-envelope notifications & Router.close()
# ---------------------------------------------------------------------------
async def test_serve_stdio_emits_single_jsonrpc_notification(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k = ServerKernel(store=store, archive=archive)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]

    sent: list[dict] = []

    class _FakeTransport:
        def __init__(self, handler, **kw):
            self.handler = handler

        async def send(self, env):
            sent.append(env)

        async def send_notification(self, method, params=None):
            raise AssertionError("serve_stdio must bind transport.send, not send_notification")

        async def serve(self):
            await self.handler(
                {"jsonrpc": "2.0", "id": 1, "method": "thread.attach", "params": {"thread_id": tid}}
            )
            k._emit(tid, "item.delta", {"turn_id": "t1", "item_id": "i1", "delta": {"text": "x"}})
            await asyncio.sleep(0.05)

    import tobi_harness.app_server.router as router_mod

    monkeypatch.setattr(router_mod, "StdioTransport", _FakeTransport)
    await serve_stdio(k, authenticated=True)
    # Subscription must be cleaned up when serve_stdio exits.
    assert k.threads[tid].subscribers == []
    assert len(sent) == 1
    assert sent[0]["method"] == "thread.event"
    assert sent[0]["params"]["event"] == "item.delta"


async def test_router_close_unsubscribes(tmp_path):
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k = ServerKernel(store=store, archive=archive)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]

    router = Router(k, authenticated=True)
    await router.handle({"id": 1, "method": "thread.attach", "params": {"thread_id": tid}})
    assert len(k.threads[tid].subscribers) == 1
    router.close()
    assert k.threads[tid].subscribers == []


# ---------------------------------------------------------------------------
# 2. _rehydrate_thread restores horizon_step, turn_index, and ledger
# ---------------------------------------------------------------------------
async def test_rehydrate_restores_horizon_and_turns(tmp_path):
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k1 = ServerKernel(store=store, archive=archive)
    tc = await k1.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]
    await k1.handle_rpc("turn.start", {"thread_id": tid, "prompt": "first prompt"})
    for _ in range(50):
        await asyncio.sleep(0.02)
        if k1._require_thread(tid).active_turn_id is None:
            break
    store.update_thread(tid, horizon_step=1)

    k2 = ServerKernel(store=store, archive=archive)
    st2 = k2._require_thread(tid)
    assert st2.turn_index >= 1
    assert st2.engine.horizon_step == 1
    assert any("first prompt" in str(m.get("content", "")) for m in st2.engine.ledger)


# ---------------------------------------------------------------------------
# 3. subproc Windows safety
# ---------------------------------------------------------------------------
def test_subproc_passes_devnull_and_no_window(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["kw"] = kw
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subproc.subprocess, "run", fake_run)
    monkeypatch.setattr(subproc.sys, "platform", "win32")
    res = subproc.run_sync(["git", "status"])
    assert res.returncode == 0
    assert seen["kw"]["stdin"] is subprocess.DEVNULL
    assert seen["kw"]["creationflags"] & getattr(subproc.subprocess, "CREATE_NO_WINDOW", 0x08000000)


# ---------------------------------------------------------------------------
# 4. Pure-.md prompt system
# ---------------------------------------------------------------------------
async def test_pure_md_prompts_loaded_in_non_bare_thread(tmp_path):
    base = load_prompt("base")
    assert "Tobi" in base
    rendered_env = render_base_system_prompt(
        workspace_root=str(tmp_path),
        shell_kind="git-bash",
        sandbox_policy="workspace-write",
        approval_policy="on-request",
        profile_name="frontier-cloud",
    )
    assert "git-bash" in rendered_env
    assert str(tmp_path) in render_command_prompt("cmd_init", workspace_root=str(tmp_path))

    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k = ServerKernel(store=store, archive=archive)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": False})
    st = k._require_thread(tc["thread_id"])
    assert "Tobi" in st.static_prefix
    assert "shell" in st.registry.names()


# ---------------------------------------------------------------------------
# 5. Native ProviderTransport payload builders & parsers
# ---------------------------------------------------------------------------
def test_anthropic_payload_breakpoints_and_thinking_parse():
    req = ProviderRequest(
        model="claude-sonnet-4-5",
        system_prompt="You are Tobi.",
        messages=[
            {"role": "user", "content": "step 1"},
            {"role": "assistant", "content": "checking"},
            {"role": "user", "content": "step 2"},
        ],
        tools=[{"name": "read_file", "description": "read", "input_schema": {"type": "object"}}],
        horizon_msg_idx=0,
        disable_tools=True,
    )
    p = build_anthropic_payload(req)
    assert p["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert p["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert p["tool_choice"] == {"type": "none"}

    resp = parse_anthropic_response(
        {
            "content": [
                {"type": "thinking", "thinking": "internal", "signature": "sig_1"},
                {"type": "text", "text": "hello"},
                {"type": "tool_use", "id": "tu_1", "name": "read_file", "input": {"path": "a.py"}},
            ],
            "usage": {
                "input_tokens": 100,
                "cache_read_input_tokens": 900,
                "cache_creation_input_tokens": 50,
                "output_tokens": 25,
            },
        }
    )
    assert resp.text == "hello"
    assert resp.reasoning_content == "internal"
    assert resp.cached_tokens == 900
    assert resp.cache_write_tokens == 50
    assert resp.prompt_tokens == 1050
    assert resp.tool_calls[0].name == "read_file"


def test_openai_chat_responses_and_gemini_roundtrip():
    assert infer_protocol("deepseek-chat") == "openai_chat"
    assert infer_protocol("gpt-5") == "openai_responses"
    assert infer_protocol("gemini-2.5-pro") == "gemini"
    assert infer_protocol("claude-sonnet-4-5") == "anthropic_messages"

    chat_p = build_openai_chat_payload(
        ProviderRequest(
            model="openai/deepseek-chat",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=[{"name": "grep", "description": "g", "input_schema": {"type": "object"}}],
            disable_tools=True,
        )
    )
    assert chat_p["model"] == "deepseek-chat"
    assert chat_p["tool_choice"] == "none"
    chat_r = parse_openai_chat_response(
        {
            "choices": [{"message": {"content": "ok", "reasoning_content": "thought"}}],
            "usage": {
                "prompt_tokens": 500,
                "completion_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": 400},
            },
        }
    )
    assert chat_r.reasoning_content == "thought"
    assert chat_r.cached_tokens == 400

    resp_p = build_openai_responses_payload(
        ProviderRequest(
            model="gpt-5",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            cache_key="thr_123",
            effort="high",
        )
    )
    assert resp_p["prompt_cache_key"] == "thr_123"
    assert resp_p["reasoning"] == {"effort": "high"}
    resp_r = parse_openai_responses_response(
        {
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}],
            "usage": {
                "input_tokens": 200,
                "output_tokens": 10,
                "input_tokens_details": {"cached_tokens": 150},
            },
        }
    )
    assert resp_r.text == "done"
    assert resp_r.cached_tokens == 150

    gem_p = build_gemini_payload(
        ProviderRequest(
            model="gemini-2.5-pro",
            system_prompt="sys",
            messages=[
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "function": {"name": "read_file", "arguments": '{"path":"a.py"}'},
                            "thoughtSignature": "ts_abc",
                        }
                    ],
                }
            ],
        )
    )
    assert gem_p["contents"][0]["parts"][0]["thoughtSignature"] == "ts_abc"
    gem_r = parse_gemini_response(
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "functionCall": {"name": "read_file", "args": {"path": "a.py"}},
                                "thoughtSignature": "ts_1",
                            }
                        ]
                    }
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 300,
                "cachedContentTokenCount": 250,
                "candidatesTokenCount": 15,
            },
        }
    )
    assert gem_r.cached_tokens == 250
    assert gem_r.tool_calls[0].thought_signature == "ts_1"


def test_resolve_provider_config_offline_returns_none(monkeypatch):
    for var in (
        "TOBI_API_KEY",
        "TOBI_API_BASE",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_API_BASE",
        "DEEPSEEK_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "GEMINI_API_BASE",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    assert resolve_provider_config(model="claude-sonnet-4-5") is None
    assert isinstance(
        make_transport(
            ProviderConfig(
                protocol="openai_chat", model="deepseek-chat", api_base="http://127.0.0.1:8000/v1"
            )
        ),
        object,
    )


# ---------------------------------------------------------------------------
# 6. Multi-step AgentLoop + CompactContextEngine + /btw
# ---------------------------------------------------------------------------
async def test_agent_loop_executes_tool_and_completes(tmp_path):
    (tmp_path / "hello.txt").write_text("secret-value\n", encoding="utf-8")
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k = ServerKernel(store=store, archive=archive)
    tc = await k.handle_rpc(
        "thread.create",
        {"workspace_root": str(tmp_path), "bare": True, "approval_policy": "never"},
    )
    st = k._require_thread(tc["thread_id"])

    calls: list[ProviderRequest] = []

    class _FakeTransport:
        def complete_sync(self, req):
            return ProviderResponse(text="")

        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            calls.append(req)
            if len(calls) == 1:
                return ProviderResponse(
                    text="Let me read hello.txt",
                    tool_calls=[
                        ToolCallRequest(id="c1", name="read_file", arguments={"path": "hello.txt"})
                    ],
                    prompt_tokens=100,
                    cached_tokens=50,
                    uncached_tokens=50,
                    completion_tokens=20,
                )
            # Second step sees tool output in messages
            assert any("secret-value" in str(m.get("content", "")) for m in req.messages)
            return ProviderResponse(
                text="The file contains secret-value.",
                prompt_tokens=150,
                cached_tokens=100,
                uncached_tokens=50,
                completion_tokens=15,
            )

    events: list[dict] = []
    k.subscribe(st.thread_id, events.append)
    loop = AgentLoop(kernel=k, transport=_FakeTransport())
    await loop.run_turn(st, "turn_1", "Read hello.txt", 1)

    assert len(calls) == 2
    assert any(
        e["event"] == "item.completed" and e["payload"].get("kind") == "tool_call" for e in events
    )
    assert any(
        e["event"] == "item.completed"
        and e["payload"].get("kind") == "assistant_message"
        and "secret-value" in e["payload"].get("text", "")
        for e in events
    )
    assert archive.list_steps(st.thread_id) == [1]


def test_compact_engine_with_summarize_fn_and_role_safe_projection():
    prompt_txt = format_compact_prompt(1, 3, instructions="Keep error stack")
    assert "steps 1 through 3" in prompt_txt
    assert "Keep error stack" in prompt_txt

    summarize_calls = []

    def fake_summarize(messages, max_tokens, timeout_s):
        summarize_calls.append(messages[-1]["content"])
        return (
            "Compacted steps 1-2: read src/app.py and grepped target symbols.",
            {"prompt_tokens": 500, "cached_tokens": 450, "completion_tokens": 40},
        )

    cfg = CompactConfig(context_budget=100, compact_trigger_ratio=0.5, keep_recent_turns=0)
    eng = CompactContextEngine(config=cfg, summarize_fn=fake_summarize)
    eng.append_turn(
        {
            "messages": [
                {"role": "user", "content": "check app"},
                {
                    "role": "assistant",
                    "content": "reading",
                    "tool_calls": [
                        {"id": "c1", "function": {"name": "read_file", "arguments": "{}"}}
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "content": "x" * 400},
            ]
        },
        TurnMeta(step=1, raw_chars=400, tool_name="read_file", file_paths=["src/app.py"], ok=True),
    )
    eng.append_turn(
        {"messages": [{"role": "user", "content": "next " + ("y" * 400)}]},
        TurnMeta(step=2, raw_chars=400, tool_name="grep", ok=True),
    )
    plan = eng.on_turn(eng._turn_metas[-1])
    assert plan is not None
    assert plan.action == "COMPACT"
    assert len(summarize_calls) == 1
    assert eng.compaction_totals["compaction_calls"] == 1
    assert eng.compaction_totals["prompt_tokens"] == 500
    assert eng.compaction_totals["cached_tokens"] == 450
    rendered = eng.render()
    # Role safety: no system mid-conversation, no orphaned tool_calls metadata on compacted block.
    for idx, m in enumerate(rendered):
        assert m.get("role") != "system" or idx == 0
        assert not (m.get("tool_calls") and str(m.get("_compacted_of", "")))
    assert any("Compacted steps 1-2: read src/app.py" in m.get("content", "") for m in rendered)
    _ = CompactionPlan
    _ = sys.platform
    _ = pytest


async def test_context_btw_with_provider_does_not_mutate_ledger(tmp_path, monkeypatch):
    store = SessionStore(tmp_path / "s.sqlite")
    archive = ArchiveStore(tmp_path / "sess")
    k = ServerKernel(store=store, archive=archive)
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(tmp_path), "bare": True})
    tid = tc["thread_id"]
    st = k._require_thread(tid)
    ledger_before = list(st.engine.ledger)
    horizon_before = st.engine.horizon_step

    class _FakeBtwTransport:
        async def complete(self, req: ProviderRequest) -> ProviderResponse:
            assert req.disable_tools is True
            assert req.cache_key == tid
            return ProviderResponse(
                text="Side answer",
                prompt_tokens=80,
                cached_tokens=70,
                completion_tokens=10,
            )

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    import tobi_harness.providers as prov_mod

    monkeypatch.setattr(prov_mod, "make_transport", lambda cfg: _FakeBtwTransport())
    res = await k.handle_rpc("context.btw", {"thread_id": tid, "question": "why?"})
    assert res["answer"] == "Side answer"
    assert res["ephemeral"] is True
    assert res["usage"]["cached_tokens"] == 70
    assert list(st.engine.ledger) == ledger_before
    assert st.engine.horizon_step == horizon_before
