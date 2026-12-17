"""Tests for model self-identity in static prefix / turn reminders and subagent model/effort routing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from tobi_harness.kernel import ServerKernel
from tobi_harness.prompts import render_base_system_prompt
from tobi_harness.providers.types import ProviderConfig, ProviderRequest, ProviderResponse
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class _CaptureTransport:
    def __init__(self, label: str = "fake") -> None:
        self.label = label
        self.requests: list[ProviderRequest] = []

    async def complete_stream(
        self,
        req: ProviderRequest,
        on_delta: Any = None,
        on_reasoning_delta: Any = None,
    ) -> ProviderResponse:
        self.requests.append(req)
        text = f"ok from {req.model} effort={req.effort}"
        if on_delta:
            on_delta(text)
        return ProviderResponse(text=text, prompt_tokens=20, completion_tokens=8)


def _setup_kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ServerKernel, Path]:
    home = tmp_path / "home"
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(home))
    k = ServerKernel(
        store=SessionStore(home / "sessions.sqlite"),
        archive=ArchiveStore(home / "sessions"),
        workspace_root=str(ws),
    )
    return k, ws


def test_render_base_system_prompt_includes_model_and_effort(tmp_path: Path) -> None:
    rendered = render_base_system_prompt(
        workspace_root=str(tmp_path),
        shell_kind="git-bash",
        sandbox_policy="workspace-write",
        approval_policy="on-request",
        profile_name="frontier-cloud",
        model="gpt-5-codex",
        provider="openai",
        reasoning_effort="high",
    )
    assert "openai / gpt-5-codex" in rendered
    assert "high" in rendered


async def test_mid_thread_configure_preserves_static_prefix_and_emits_reminder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _setup_kernel(tmp_path, monkeypatch)
    transport = _CaptureTransport()

    async def fake_resolve(*, model: str = "", provider: str | None = None, **kwargs: Any):
        return (
            ProviderConfig(
                provider=provider or "openai",
                protocol="openai_responses",
                api_key="test",
                api_base="https://api.example.invalid/v1",
                model=model or "gpt-4o-mini",
            ),
            transport,
        )

    tc = await k.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(ws),
            "provider": "openai",
            "model": "gpt-4o-mini",
            "reasoning_effort": "low",
        },
    )
    tid = tc["thread_id"]
    st = k._require_thread(tid)
    orig_prefix = st.static_prefix
    assert "openai / gpt-4o-mini" in orig_prefix
    assert "low" in orig_prefix

    with patch.object(k, "resolve_provider_and_transport", side_effect=fake_resolve):
        await k.handle_rpc(
            "thread.configure",
            {"thread_id": tid, "model": "gpt-5-codex", "reasoning_effort": "high"},
        )
        assert st.static_prefix == orig_prefix
        assert st.pending_runtime_identity_note is not None
        assert "gpt-5-codex" in st.pending_runtime_identity_note

        await k.handle_rpc("turn.start", {"thread_id": tid, "prompt": "What model are you?"})
        if st.active_task is not None:
            await st.active_task

    assert st.pending_runtime_identity_note is None
    assert len(transport.requests) == 1
    first_req = transport.requests[0]
    assert first_req.system_prompt == orig_prefix
    assert first_req.effort == "high"
    user_contents = [
        str(m.get("content", "")) for m in first_req.messages if m.get("role") == "user"
    ]
    assert any("gpt-5-codex" in c and "high" in c for c in user_contents)


async def test_subagent_honors_models_subagent_config_and_explicit_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, ws = _setup_kernel(tmp_path, monkeypatch)
    await k.handle_rpc(
        "provider.set",
        {
            "name": "openai",
            "protocol": "openai_responses",
            "api_key": "sk-openai",
            "default_model": "gpt-5-codex",
            "models": ["gpt-5-codex", "gpt-5-mini"],
        },
    )
    await k.handle_rpc(
        "provider.set",
        {
            "name": "anthropic",
            "protocol": "anthropic_messages",
            "api_key": "sk-anth",
            "default_model": "claude-sonnet-4",
            "models": ["claude-sonnet-4", "claude-haiku-3-5"],
        },
    )
    await k.handle_rpc(
        "config.set",
        {"key": "models.subagent", "value": "anthropic / claude-haiku-3-5", "scope": "user"},
    )

    tc = await k.handle_rpc(
        "thread.create",
        {
            "workspace_root": str(ws),
            "provider": "openai",
            "model": "gpt-5-codex",
            "reasoning_effort": "medium",
        },
    )
    tid = tc["thread_id"]
    parent = k._require_thread(tid)

    # 1. `action="models"` discovers enabled providers/models & configured default
    models_res = await k._execute_tool(parent, "turn_1", "subagent", {"action": "models"})
    assert models_res.ok is True
    models_data = json.loads(models_res.output)
    assert models_data["configured_subagent_default"] == "anthropic / claude-haiku-3-5"
    prov_names = {p["provider"] for p in models_data["providers"]}
    assert {"openai", "anthropic"}.issubset(prov_names)

    captured_calls: list[dict[str, Any]] = []

    async def fake_resolve(*, model: str = "", provider: str | None = None, **kwargs: Any):
        captured_calls.append(
            {"provider": provider, "model": model, "thread_id": kwargs.get("thread_id")}
        )
        return (
            ProviderConfig(
                provider=provider or "openai",
                protocol="anthropic_messages" if provider == "anthropic" else "openai_responses",
                api_key="test",
                api_base="https://api.example.invalid/v1",
                model=model or "gpt-5-codex",
            ),
            _CaptureTransport(),
        )

    with patch.object(k, "resolve_provider_and_transport", side_effect=fake_resolve):
        # 2. Without explicit model -> uses `models.subagent` from config.toml + inherits parent effort
        r_cfg = await k._execute_tool(
            parent,
            "turn_1",
            "subagent",
            {
                "action": "spawn",
                "goal": "Use configured subagent model",
                "profile": "explore",
                "background": False,
            },
        )
        assert r_cfg.ok is True
        d_cfg = json.loads(r_cfg.output)["run"]
        assert d_cfg["provider"] == "anthropic"
        assert d_cfg["model"] == "claude-haiku-3-5"
        assert d_cfg["reasoning_effort"] == "medium"

        # 3. Explicit `model="openai / gpt-5-mini"` + `effort="high"` overrides config
        r_exp = await k._execute_tool(
            parent,
            "turn_1",
            "subagent",
            {
                "action": "spawn",
                "goal": "Use explicit mini with high effort",
                "profile": "explore",
                "model": "openai / gpt-5-mini",
                "effort": "high",
                "background": False,
            },
        )
        assert r_exp.ok is True
        d_exp = json.loads(r_exp.output)["run"]
        assert d_exp["provider"] == "openai"
        assert d_exp["model"] == "gpt-5-mini"
        assert d_exp["reasoning_effort"] == "high"
        child_st = k._require_thread(d_exp["child_thread_id"])
        assert child_st.reasoning_effort == "high"
        assert "openai / gpt-5-mini" in child_st.static_prefix

        # 4. Invalid effort is rejected cleanly with actionable error
        r_bad_eff = await k._execute_tool(
            parent,
            "turn_1",
            "subagent",
            {
                "action": "spawn",
                "goal": "Bad effort",
                "effort": "turbo",
            },
        )
        assert r_bad_eff.ok is False
        assert "invalid effort" in (r_bad_eff.error or "")

        # 5. Disabled provider is rejected cleanly
        await k.handle_rpc(
            "config.set", {"key": "disabled_providers", "value": ["anthropic"], "scope": "user"}
        )
        r_disabled = await k._execute_tool(
            parent,
            "turn_1",
            "subagent",
            {
                "action": "spawn",
                "goal": "Disabled provider test",
                "provider": "anthropic",
                "model": "claude-sonnet-4",
            },
        )
        assert r_disabled.ok is False
        assert "disabled" in (r_disabled.error or "")
