"""Tests for Pi/OpenCode-style provider wizard, CLI auth/connect, and /connect command."""

from __future__ import annotations

import io
import json

from tobi_cli import commands as C
from tobi_cli._runtime import dispatch
from tobi_cli.cli import _split_prompt, _thread_create_params, build_parser
from tobi_cli.client import RpcClient, make_transport
from tobi_cli.wizard import run_provider_wizard
from tobi_core.types import CloudCostRates
from tobi_harness.providers import (
    PROVIDER_PRESETS,
    DiscoveredModel,
    load_config,
    load_credentials,
    load_pricing_overrides,
    resolve_provider_config,
)


def _clear_provider_env(monkeypatch) -> None:
    for var in (
        "TOBI_API_KEY",
        "TOBI_API_BASE",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


def test_cli_parse_provider_connect_and_auth() -> None:
    rest, prompt = _split_prompt(["--provider", "deepseek", "fix", "tests"])
    assert prompt == "fix tests"
    assert rest == ["--provider", "deepseek"]

    args = build_parser().parse_args(rest)
    params = _thread_create_params(args, "/ws")
    assert params["provider"] == "deepseek"

    c_args = build_parser().parse_args(["connect", "deepseek", "--model", "deepseek-chat"])
    assert c_args.command == "connect"
    assert c_args.provider == "deepseek"
    assert c_args.model == "deepseek-chat"

    a_args = build_parser().parse_args(
        [
            "auth",
            "login",
            "my-relay",
            "--protocol",
            "anthropic_messages",
            "--api-base",
            "https://relay.example.com",
            "--api-key",
            "sk-1234",
            "--no-default",
            "--json",
        ]
    )
    assert a_args.command == "auth"
    assert a_args.action == "login"
    assert a_args.provider == "my-relay"
    assert a_args.protocol == "anthropic_messages"
    assert a_args.set_default is False
    assert a_args.json is True


def test_wizard_preset_deepseek_interactive(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    ds_idx = str(list(PROVIDER_PRESETS.keys()).index("deepseek") + 1)
    # Prompts: pick deepseek, keep base, model #2 (deepseek-reasoner), default Y
    answers = iter([ds_idx, "", "2", ""])
    secrets = iter(["sk-wizard-ds-9999"])
    buf = io.StringIO()

    result = run_provider_wizard(
        input_fn=lambda _: next(answers),
        secret_fn=lambda _: next(secrets),
        fetch_models_fn=lambda **kw: (
            [
                DiscoveredModel(id="deepseek-chat"),
                DiscoveredModel(id="deepseek-reasoner"),
            ],
            None,
        ),
        resolve_pricing_fn=lambda model, **kw: (
            CloudCostRates(p_uncached=0.55, p_cached=0.14, p_output=2.19),
            "remote_cache",
            None,
        ),
        out=buf,
    )
    assert result is not None
    assert result["provider"] == "deepseek"
    assert result["default_model"] == "deepseek-reasoner"
    assert result["pricing_source"] == "remote_cache"
    assert result["is_default"] is True
    assert "sk-w...9999" in buf.getvalue()
    assert "sk-wizard-ds-9999" not in buf.getvalue()

    resolved = resolve_provider_config()
    assert resolved is not None
    assert resolved.provider == "deepseek"
    assert resolved.model == "deepseek-reasoner"
    assert resolved.api_key == "sk-wizard-ds-9999"


def test_wizard_local_vllm_fallback_and_custom_relay_with_pricing_override(monkeypatch) -> None:
    _clear_provider_env(monkeypatch)
    preset_names = list(PROVIDER_PRESETS.keys())
    vllm_idx = str(preset_names.index("local-vllm") + 1)
    custom_idx = str(len(preset_names) + 1)

    # 1. Local vLLM with blank API key and /models failure -> manual fallback
    vllm_answers = iter([vllm_idx, "", "Qwen/Qwen3-32B", "n"])
    vllm_secrets = iter([""])
    vllm_res = run_provider_wizard(
        input_fn=lambda _: next(vllm_answers),
        secret_fn=lambda _: next(vllm_secrets),
        fetch_models_fn=lambda **kw: ([], "connection refused"),
        out=io.StringIO(),
    )
    assert vllm_res is not None
    assert vllm_res["provider"] == "local-vllm"
    assert vllm_res["has_key"] is False
    cfg_vllm = resolve_provider_config(provider="local-vllm")
    assert cfg_vllm is not None
    assert cfg_vllm.model == "Qwen/Qwen3-32B"
    assert cfg_vllm.api_key == ""

    # 2. Custom relay ("magpie", openai_responses) with filter discovery + manual pricing override
    custom_answers = iter(
        [
            custom_idx,
            "magpie",
            "2",  # openai_responses
            "http://127.0.0.1:3425/v1",
            "flash",  # substring filter matches single discovered model!
            "1",  # pay_as_you_go
            "0.27,0.07,1.10",  # custom $/MTok override when pricing lookup is estimated_ratio
            "y",
        ]
    )
    custom_secrets = iter(["sk-magpie-88887777"])
    custom_res = run_provider_wizard(
        input_fn=lambda _: next(custom_answers),
        secret_fn=lambda _: next(custom_secrets),
        fetch_models_fn=lambda **kw: (
            [
                DiscoveredModel(id="claude-sonnet-4-5"),
                DiscoveredModel(id="auto/deepseek-v4.1-flash", context_window=128000),
            ],
            None,
        ),
        resolve_pricing_fn=lambda model, **kw: (
            CloudCostRates(),
            "estimated_ratio",
            "offline",
        ),
        out=io.StringIO(),
    )
    assert custom_res is not None
    assert custom_res["provider"] == "magpie"
    assert custom_res["protocol"] == "openai_responses"
    assert custom_res["default_model"] == "auto/deepseek-v4.1-flash"
    assert custom_res["pricing_source"] == "user_override"

    resolved = resolve_provider_config()
    assert resolved is not None
    assert resolved.provider == "magpie"
    assert resolved.protocol == "openai_responses"
    assert resolved.model == "auto/deepseek-v4.1-flash"
    assert resolved.api_base == "http://127.0.0.1:3425/v1"
    assert resolved.api_key == "sk-magpie-88887777"
    overrides = load_pricing_overrides()
    assert overrides["auto/deepseek-v4.1-flash"]["p_uncached"] == 0.27
    assert overrides["auto/deepseek-v4.1-flash"]["p_cached"] == 0.07
    assert overrides["auto/deepseek-v4.1-flash"]["p_output"] == 1.10


async def test_cli_auth_models_and_pricing_subcommands(monkeypatch, capsys) -> None:
    _clear_provider_env(monkeypatch)
    await dispatch(
        build_parser().parse_args(
            [
                "auth",
                "login",
                "magpie",
                "--protocol",
                "openai_responses",
                "--api-base",
                "http://127.0.0.1:3425/v1",
                "--api-key",
                "sk-magpie-1234",
                "--model",
                "claude-sonnet-4-5",
            ]
        )
    )
    capsys.readouterr()

    import tobi_harness.providers as prov_mod

    monkeypatch.setattr(
        prov_mod,
        "fetch_provider_models",
        lambda **kw: ([DiscoveredModel(id="claude-sonnet-4-5"), DiscoveredModel(id="gpt-5")], None),
    )
    rc_m = await dispatch(build_parser().parse_args(["auth", "models", "--json"]))
    assert rc_m == 0
    m_out = json.loads(capsys.readouterr().out)
    assert [m["id"] for m in m_out["models"]] == ["claude-sonnet-4-5", "gpt-5"]

    monkeypatch.setattr(prov_mod, "refresh_pricing_cache", lambda **kw: (12, "openrouter"))
    rc_p = await dispatch(
        build_parser().parse_args(["auth", "pricing", "claude-sonnet-4-5", "--json"])
    )
    assert rc_p == 0
    p_out = json.loads(capsys.readouterr().out)
    assert p_out["entries_refreshed"] == 12
    assert p_out["source"] == "bundled"


async def test_cli_non_interactive_auth_login_status_logout(monkeypatch, capsys) -> None:
    _clear_provider_env(monkeypatch)

    rc = await dispatch(
        build_parser().parse_args(
            [
                "auth",
                "login",
                "deepseek",
                "--api-key",
                "sk-cli-ds-123456",
                "--model",
                "deepseek-chat",
                "--json",
            ]
        )
    )
    assert rc == 0
    login_out = json.loads(capsys.readouterr().out)
    assert login_out["saved"]["name"] == "deepseek"
    assert load_credentials()["deepseek"] == "sk-cli-ds-123456"

    rc_status = await dispatch(build_parser().parse_args(["auth", "status", "--json"]))
    assert rc_status == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["default_provider"] == "deepseek"
    assert "sk-cli-ds-123456" not in json.dumps(status_out)

    rc_logout = await dispatch(
        build_parser().parse_args(["auth", "logout", "deepseek", "--remove-config", "--json"])
    )
    assert rc_logout == 0
    logout_out = json.loads(capsys.readouterr().out)
    assert logout_out["removed"] is True
    assert "deepseek" not in load_credentials()
    assert "deepseek" not in load_config().get("providers", {})


async def test_slash_connect_command_dispatch(fake_kernel) -> None:
    assert C.is_known("/connect")
    assert C.is_known("/provider")
    assert not C.is_client_local("/connect")

    client = RpcClient(make_transport("inprocess", kernel=fake_kernel))
    await client.start()
    try:
        ctx = C.CommandContext(client=client, thread_id="thr_001")
        res = await C.dispatch(C.parse_command("/connect deepseek"), ctx)
        assert res.handled and not res.local
        assert res.method == "command.execute"
        assert res.params == {
            "command": "connect",
            "args": "deepseek",
            "raw_input": "/connect deepseek",
            "thread_id": "thr_001",
        }
    finally:
        await client.close()
