"""Tests for background LLM conversation auto-title generation and settings routing."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.kernel.title_generator import generate_thread_title, sanitize_generated_title
from tobi_harness.providers.types import ProviderConfig, ProviderResponse
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _make_kernel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    response_text: str = "Done.",
) -> tuple[ServerKernel, Path]:
    home = tmp_path / "home"
    ws = tmp_path / "ws"
    home.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(home))
    k = ServerKernel(
        store=SessionStore(home / "sessions.sqlite"),
        archive=ArchiveStore(home / "sessions"),
        workspace_root=str(ws),
    )
    return k, ws


async def test_generate_thread_title_transport_path_preserves_kv_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    seen_resolve: list[dict[str, Any]] = []
    seen_reqs: list[Any] = []

    class _FakeTitleTransport:
        async def complete(self, req: Any) -> ProviderResponse:
            seen_reqs.append(req)
            return ProviderResponse(text="Refactor Context Compaction")

    async def _fake_resolve(**kwargs: Any) -> tuple[ProviderConfig, Any]:
        seen_resolve.append(kwargs)
        return (
            ProviderConfig(
                protocol="openai_responses",
                model=str(kwargs.get("model") or "gpt-mini"),
                provider=kwargs.get("provider"),
            ),
            _FakeTitleTransport(),
        )

    monkeypatch.setattr(k, "resolve_provider_and_transport", _fake_resolve)
    await k.handle_rpc(
        "config.set",
        {"key": "models.title", "value": "openai / gpt-4o-mini", "scope": "user"},
    )
    created = await k.handle_rpc(
        "thread.create",
        {"workspace_root": str(ws), "provider": "anthropic", "model": "claude-sonnet"},
    )
    st = k._require_thread(created["thread_id"])
    title = await generate_thread_title(k, st, "Refactor the compaction engine for KV cache")
    assert title == "Refactor Context Compaction"
    assert len(seen_resolve) == 1
    assert seen_resolve[0]["provider"] == "openai"
    assert seen_resolve[0]["model"] == "gpt-4o-mini"
    assert seen_resolve[0]["cache_key"] is None
    assert seen_resolve[0]["thread_id"] == ""
    assert len(seen_reqs) == 1
    assert seen_reqs[0].tools == []
    assert seen_reqs[0].disable_tools is True
    assert seen_reqs[0].cache_key is None
    await k.aclose()


def test_sanitize_generated_title_strips_think_markdown_quotes_and_punctuation() -> None:
    raw = '<think>user wants a plugin</think>\n标题： **"将 InstaADE 重写为 Tobi 插件。"\nExtra line ignored'
    assert sanitize_generated_title(raw) == "将 InstaADE 重写为 Tobi 插件"
    long_raw = "Title: `Refactor Sandbox Synchronization Engine Across Multiple Cloud Providers And Worktrees`"
    sanitized = sanitize_generated_title(long_raw, max_len=40)
    assert len(sanitized) <= 40
    assert sanitized.endswith("…")


async def test_auto_title_placeholder_then_background_llm_update_with_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    seen_calls: list[tuple[str | None, str | None]] = []

    async def _fake_title(
        system_prompt: str,
        user_msg: str,
        provider: str | None,
        model: str | None,
    ) -> str:
        seen_calls.append((provider, model))
        assert "InsForge/InstaADE" in user_msg
        assert "concise" in system_prompt.lower()
        return '"将 InstaADE 重写为 Tobi 插件"'

    k.title_generator_override = _fake_title

    created = await k.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(ws),
            "provider": "openai",
            "model": "gpt-6.3-astra",
            "provider_protocol": "openai_responses",
        },
    )
    tid = created["thread_id"]
    events: list[dict[str, Any]] = []
    global_events: list[tuple[str, dict[str, Any]]] = []
    unsub = k.subscribe(tid, events.append)
    unsub_global = k.subscribe_global(lambda m, p: global_events.append((m, p)))

    long_prompt = (
        "来写一个插件，把 https://github.com/InsForge/InstaADE 重写成 tobi 的插件 "
        "并补齐实时文件同步与端口映射支持"
    )
    await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": long_prompt})

    # Immediate truncated placeholder was emitted first, followed by background LLM title.
    st = k._require_thread(tid)
    title_task = k._title_tasks.get(tid)
    if title_task is not None:
        await title_task

    assert st.title == "将 InstaADE 重写为 Tobi 插件"
    assert (k.store.get_thread(tid) or {}).get("title") == "将 InstaADE 重写为 Tobi 插件"
    assert seen_calls == [("openai", "gpt-6.3-astra")]
    renamed_titles = [e["payload"]["title"] for e in events if e.get("event") == "thread.renamed"]
    assert len(renamed_titles) == 2
    assert renamed_titles[0].endswith("…")
    assert renamed_titles[1] == "将 InstaADE 重写为 Tobi 插件"
    assert any(
        m == "thread.updated" and p.get("title") == "将 InstaADE 重写为 Tobi 插件"
        for m, p in global_events
    )
    unsub()
    unsub_global()
    await k.aclose()


async def test_auto_title_uses_configured_lightweight_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    await k.handle_rpc(
        "config.set",
        {"key": "models.title", "value": "deepseek / deepseek-v4.1-flash", "scope": "user"},
    )
    seen_calls: list[tuple[str | None, str | None]] = []

    async def _fake_title(_sys: str, _usr: str, provider: str | None, model: str | None) -> str:
        seen_calls.append((provider, model))
        return "Configure Lightweight Title Model"

    k.title_generator_override = _fake_title
    created = await k.handle_rpc(
        "thread.create",
        {"workspace_root": str(ws), "provider": "openai", "model": "gpt-6.3-astra"},
    )
    tid = created["thread_id"]
    await k.handle_rpc(
        "turn.start",
        {"thread_id": tid, "prompt": "Help configure models.title in settings"},
    )
    if tid in k._title_tasks:
        await k._title_tasks[tid]
    assert seen_calls == [("deepseek", "deepseek-v4.1-flash")]
    assert k._require_thread(tid).title == "Configure Lightweight Title Model"
    await k.aclose()


async def test_auto_title_respects_manual_rename_disabled_toggle_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _make_kernel(tmp_path, monkeypatch)
    gate = asyncio.Event()

    async def _slow_title(*_args: Any) -> str:
        await gate.wait()
        return "LLM Late Title"

    k.title_generator_override = _slow_title
    created = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    tid1 = created["thread_id"]
    await k.handle_rpc("turn.start", {"thread_id": tid1, "prompt": "First message for thread one"})

    # User manually renames before the LLM responds.
    await k.handle_rpc("thread.rename", {"thread_id": tid1, "title": "My Custom Name"})
    gate.set()
    if tid1 in k._title_tasks:
        await k._title_tasks[tid1]
    assert k._require_thread(tid1).title == "My Custom Name"

    # Toggle ui.auto_title=False skips LLM call completely.
    called = False

    async def _fail_if_called(*_args: Any) -> str:
        nonlocal called
        called = True
        return "Should Not Run"

    k.title_generator_override = _fail_if_called
    await k.handle_rpc("config.set", {"key": "ui.auto_title", "value": False, "scope": "user"})
    created2 = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    tid2 = created2["thread_id"]
    await k.handle_rpc("turn.start", {"thread_id": tid2, "prompt": "Disabled auto title prompt"})
    if tid2 in k._title_tasks:
        await k._title_tasks[tid2]
    assert called is False
    assert k._require_thread(tid2).title == "Disabled auto title prompt"

    # Failure in LLM override never breaks turn execution and preserves placeholder.
    await k.handle_rpc("config.set", {"key": "ui.auto_title", "value": True, "scope": "user"})

    async def _raising_title(*_args: Any) -> str:
        raise RuntimeError("transient gateway error")

    k.title_generator_override = _raising_title
    created3 = await k.handle_rpc("thread.create", {"workspace_root": str(ws)})
    tid3 = created3["thread_id"]
    turn_res = await k.handle_rpc("turn.start", {"thread_id": tid3, "prompt": "Resilience check"})
    assert turn_res["turn_id"]
    if tid3 in k._title_tasks:
        await k._title_tasks[tid3]
    assert k._require_thread(tid3).title == "Resilience check"
    await k.aclose()
