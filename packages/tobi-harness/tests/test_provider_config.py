"""Tests for non-env multi-provider configuration, credentials.json, and kernel wiring."""

from __future__ import annotations

import os
import tomllib

from tobi_harness.kernel import ServerKernel
from tobi_harness.paths import config_path, credentials_path
from tobi_harness.providers import (
    delete_credential,
    dumps_toml,
    list_configured_providers,
    load_config,
    load_credentials,
    remove_provider_config,
    resolve_provider_config,
    resolve_thread_defaults,
    save_provider_config,
    set_credential,
)
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def _clear_provider_env(monkeypatch) -> None:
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


def test_toml_roundtrip_nested_and_dotted_provider_names() -> None:
    sample = {
        "default_provider": "my.relay",
        "default_model": "claude-sonnet-4-5",
        "providers": {
            "deepseek": {
                "protocol": "openai_chat",
                "api_base": "https://api.deepseek.com/v1",
                "default_model": "deepseek-chat",
                "profile": "midtier-fast",
                "billing_mode": "pay_as_you_go",
            },
            "my.relay": {
                "protocol": "anthropic_messages",
                "api_base": "https://relay.example.com",
                "default_model": "claude-sonnet-4-5",
            },
        },
    }
    text = dumps_toml(sample)
    assert tomllib.loads(text) == sample


def test_save_provider_separates_secrets_and_isolates_workspace(
    tobi_home, workspace, monkeypatch
) -> None:
    _clear_provider_env(monkeypatch)

    save_provider_config(
        "deepseek",
        protocol="openai_chat",
        api_base="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        profile="midtier-fast",
        billing_mode="pay_as_you_go",
        api_key="sk-ds-secret-998877",
        set_default=True,
        scope="user",
    )

    user_toml = config_path("user").read_text(encoding="utf-8")
    assert "sk-ds-secret-998877" not in user_toml
    assert load_credentials()["deepseek"] == "sk-ds-secret-998877"
    if os.name != "nt":
        assert (credentials_path().stat().st_mode & 0o777) == 0o600

    # Workspace override never gets api_key written to workspace config.toml
    save_provider_config(
        "deepseek",
        protocol="openai_chat",
        api_base="https://ws-proxy.internal/v1",
        default_model="deepseek-reasoner",
        api_key="sk-ws-key-12345678",
        scope="workspace",
        workspace_root=str(workspace),
    )
    ws_toml = config_path("workspace", str(workspace)).read_text(encoding="utf-8")
    assert "sk-ws-key-12345678" not in ws_toml
    assert load_credentials()["deepseek"] == "sk-ws-key-12345678"

    resolved = resolve_provider_config(workspace_root=str(workspace))
    assert resolved is not None
    assert resolved.provider == "deepseek"
    assert resolved.model == "deepseek-reasoner"
    assert resolved.api_base == "https://ws-proxy.internal/v1"
    assert resolved.api_key == "sk-ws-key-12345678"
    assert resolved.protocol == "openai_chat"


def test_resolve_precedence_prefix_and_local_vllm(tobi_home, monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    assert resolve_provider_config(model="claude-sonnet-4-5") is None

    # Local vLLM works with zero API key when configured in config.toml
    save_provider_config(
        "local-vllm",
        protocol="openai_chat",
        api_base="http://127.0.0.1:8000/v1",
        default_model="Qwen/Qwen3.8-27B",
        profile="local-vllm",
        billing_mode="self_hosted",
        set_default=False,
    )
    vllm = resolve_provider_config(provider="local-vllm")
    assert vllm is not None
    assert vllm.api_key == ""
    assert vllm.api_base == "http://127.0.0.1:8000/v1"
    assert vllm.model == "Qwen/Qwen3.8-27B"

    # Custom relay + <provider>/<model> syntax
    save_provider_config(
        "my-relay",
        protocol="anthropic_messages",
        api_base="https://relay.example.com",
        default_model="claude-sonnet-4-5",
        api_key="sk-relay-secret-abcd",
        set_default=False,
    )
    prefixed = resolve_provider_config(model="my-relay/claude-opus-4-1")
    assert prefixed is not None
    assert prefixed.provider == "my-relay"
    assert prefixed.protocol == "anthropic_messages"
    assert prefixed.model == "claude-opus-4-1"
    assert prefixed.api_key == "sk-relay-secret-abcd"

    # Credential-only preset lookup without config.toml entry
    set_credential("openai", "sk-openai-only-12345")
    oa = resolve_provider_config(model="gpt-5")
    assert oa is not None
    assert oa.protocol == "openai_responses"
    assert oa.api_key == "sk-openai-only-12345"

    assert delete_credential("openai") is True
    assert remove_provider_config("my-relay", remove_credential=True) is True
    assert "my-relay" not in load_config().get("providers", {})


def test_openrouter_model_id_not_hijacked_when_default_provider(tobi_home, monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    save_provider_config(
        "openrouter",
        protocol="openai_chat",
        api_base="https://openrouter.ai/api/v1",
        default_model="anthropic/claude-sonnet-4-5",
        api_key="sk-or-1234567890",
        set_default=True,
    )
    set_credential("anthropic", "sk-ant-other-99999")

    resolved = resolve_provider_config(model="anthropic/claude-sonnet-4-5")
    assert resolved is not None
    assert resolved.provider == "openrouter"
    assert resolved.protocol == "openai_chat"
    assert resolved.model == "anthropic/claude-sonnet-4-5"
    assert resolved.api_key == "sk-or-1234567890"


async def test_kernel_thread_create_configure_provider_rpcs_and_redaction(
    tobi_home, workspace, monkeypatch
) -> None:
    _clear_provider_env(monkeypatch)
    save_provider_config(
        "deepseek",
        protocol="openai_chat",
        api_base="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        profile="midtier-fast",
        billing_mode="pay_as_you_go",
        api_key="sk-ds-secret-value-99",
        set_default=True,
    )

    store = SessionStore(workspace / "state.sqlite")
    archive = ArchiveStore(workspace / "sessions")
    k = ServerKernel(store=store, archive=archive, workspace_root=str(workspace))

    # provider.list & config.get redact secrets
    plist = await k.handle_rpc("provider.list", {})
    assert plist["default_provider"] == "deepseek"
    ds = next(p for p in plist["providers"] if p["name"] == "deepseek")
    assert ds["has_key"] is True
    assert "sk-ds-secret-value-99" not in str(plist)

    # provider.set adds another provider via RPC without leaking secret
    pset = await k.handle_rpc(
        "provider.set",
        {
            "name": "custom-gw",
            "protocol": "openai_responses",
            "api_base": "https://gw.example.com/v1",
            "default_model": "gpt-5",
            "api_key": "sk-gw-topsecret-8877",
        },
    )
    assert "sk-gw-topsecret-8877" not in str(pset)
    assert load_credentials()["custom-gw"] == "sk-gw-topsecret-8877"

    # thread.create uses default_provider from config.toml automatically
    defaults = resolve_thread_defaults(workspace_root=str(workspace))
    assert defaults["provider"] == "deepseek"
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(workspace), "bare": True})
    assert tc["provider"] == "deepseek"
    assert tc["model"] == "deepseek-chat"
    assert tc["provider_protocol"] == "openai_chat"

    # thread.configure switches provider cleanly
    conf = await k.handle_rpc(
        "thread.configure", {"thread_id": tc["thread_id"], "provider": "custom-gw"}
    )
    assert conf["provider"] == "custom-gw"
    assert conf["model"] == "gpt-5"
    assert conf["provider_protocol"] == "openai_responses"

    # /connect list & /connect deepseek via command.execute
    cmd_list = await k.handle_rpc(
        "command.execute", {"command": "connect", "args": "list", "thread_id": tc["thread_id"]}
    )
    assert cmd_list["kind"] == "message"
    assert "deepseek" in cmd_list["output"]

    cmd_switch = await k.handle_rpc(
        "command.execute", {"command": "connect", "args": "deepseek", "thread_id": tc["thread_id"]}
    )
    assert cmd_switch["provider"] == "deepseek"
    assert k._require_thread(tc["thread_id"]).model == "deepseek-chat"

    listed = list_configured_providers(workspace_root=str(workspace))
    assert any(p["name"] == "custom-gw" for p in listed["providers"])
