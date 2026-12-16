"""Tests for live model discovery, remote pricing catalog fetch/cache, and kernel wiring."""

from __future__ import annotations

from tobi_core.types import TokenUsage

from tobi_harness.kernel import ServerKernel
from tobi_harness.paths import pricing_cache_path
from tobi_harness.providers import (
    DiscoveredModel,
    load_pricing_cache,
    load_pricing_overrides,
    merge_pricing_cache,
    parse_litellm_pricing,
    parse_models_response,
    parse_openrouter_pricing,
    resolve_or_fetch_pricing,
    save_pricing_override,
    save_provider_config,
)
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


def test_parse_models_response_all_protocols() -> None:
    oai = parse_models_response(
        "openai_responses",
        {
            "data": [
                {"id": "gpt-5", "context_length": 400000},
                {
                    "id": "deepseek/deepseek-chat",
                    "context_length": 128000,
                    "pricing": {
                        "prompt": "0.00000027",
                        "completion": "0.0000011",
                        "input_cache_read": "0.00000007",
                    },
                },
                {"id": "gpt-5"},  # duplicate ignored
            ]
        },
    )
    assert [m.id for m in oai] == ["gpt-5", "deepseek/deepseek-chat"]
    assert oai[0].context_window == 400000
    assert oai[1].pricing is not None
    assert oai[1].pricing["p_uncached"] == 0.27
    assert oai[1].pricing["p_cached"] == 0.07
    assert oai[1].pricing["p_output"] == 1.1

    ant = parse_models_response(
        "anthropic_messages",
        {"data": [{"id": "claude-sonnet-4-5", "display_name": "Claude Sonnet 4.5"}]},
    )
    assert len(ant) == 1
    assert ant[0].id == "claude-sonnet-4-5"
    assert ant[0].name == "Claude Sonnet 4.5"

    gem = parse_models_response(
        "gemini",
        {
            "models": [
                {
                    "name": "models/gemini-2.5-pro",
                    "displayName": "Gemini 2.5 Pro",
                    "inputTokenLimit": 1000000,
                    "supportedGenerationMethods": ["generateContent"],
                },
                {
                    "name": "models/text-embedding-004",
                    "supportedGenerationMethods": ["embedContent"],
                },
            ]
        },
    )
    assert [m.id for m in gem] == ["gemini-2.5-pro"]
    assert gem[0].context_window == 1000000


def test_parse_litellm_and_openrouter_pricing_and_resolve(
    tobi_home, workspace, monkeypatch
) -> None:
    litellm = parse_litellm_pricing(
        {
            "sample_spec": {"input_cost_per_token": 0.1},
            "gemini-2.5-pro": {
                "mode": "chat",
                "input_cost_per_token": 0.00000125,
                "output_cost_per_token": 0.00001,
                "cache_read_input_token_cost": 0.0000003125,
            },
            "text-embedding-3-small": {
                "mode": "embedding",
                "input_cost_per_token": 0.00000002,
            },
        }
    )
    assert "gemini-2.5-pro" in litellm
    assert "text-embedding-3-small" not in litellm
    assert litellm["gemini-2.5-pro"]["p_uncached"] == 1.25
    assert litellm["gemini-2.5-pro"]["p_cached"] == 0.3125
    assert litellm["gemini-2.5-pro"]["p_output"] == 10.0

    or_prices = parse_openrouter_pricing(
        {
            "data": [
                {
                    "id": "qwen/qwen3-coder",
                    "pricing": {"prompt": "0.0000005", "completion": "0.000002"},
                },
                {
                    "id": "deepseek/deepseek-v4.1-flash-1017",
                    "pricing": {
                        "prompt": "0.00000014",
                        "completion": "0.00000028",
                        "input_cache_read": "0.000000035",
                    },
                },
                {
                    "id": "deepseek/deepseek-v4.1-flash-1017:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
            ]
        }
    )
    assert or_prices["qwen3-coder"]["p_uncached"] == 0.5
    assert or_prices["qwen3-coder"]["p_cached"] == 0.05
    # MMDD stripped alias resolves auto/deepseek-v4.1-flash cleanly and skips :free
    assert or_prices["deepseek-v4.1-flash"]["p_uncached"] == 0.14
    assert or_prices["deepseek-v4.1-flash"]["p_cached"] == 0.035

    # Inline discovered pricing merges into pricing_cache.json
    rates, source, _ = resolve_or_fetch_pricing(
        "auto/deepseek-v4.1-flash",
        discovered_pricing={
            "p_cached": 0.03,
            "p_uncached": 0.14,
            "p_cache_write": 0.14,
            "p_output": 0.28,
            "cache_ttl_s": 300.0,
        },
        fetch_remote=False,
        workspace_root=str(workspace),
    )
    assert source == "remote_cache"
    assert rates.p_uncached == 0.14
    assert pricing_cache_path().exists()
    assert "deepseek-v4.1-flash" in load_pricing_cache()

    # Remote refresh fallback path when initial resolve is estimated_ratio
    import tobi_harness.providers.pricing as pricing_mod

    monkeypatch.setattr(
        pricing_mod,
        "refresh_pricing_cache",
        lambda **kw: (
            merge_pricing_cache(
                {
                    "grok-3": {
                        "p_cached": 0.75,
                        "p_uncached": 3.0,
                        "p_cache_write": 3.0,
                        "p_output": 15.0,
                        "cache_ttl_s": 300.0,
                    }
                }
            )
            and (1, "litellm")
        ),
    )
    g_rates, g_src, g_note = resolve_or_fetch_pricing(
        "xai/grok-3", fetch_remote=True, workspace_root=str(workspace)
    )
    assert g_src == "remote_cache"
    assert g_rates.p_uncached == 3.0
    assert "fetched 1 models" in (g_note or "")

    # User override in config.toml beats remote_cache
    save_pricing_override(
        "xai/grok-3",
        p_uncached=2.5,
        p_cached=0.25,
        p_output=12.0,
        scope="user",
    )
    assert "xai/grok-3" in load_pricing_overrides()
    ov_rates, ov_src, _ = resolve_or_fetch_pricing(
        "xai/grok-3", fetch_remote=False, workspace_root=str(workspace)
    )
    assert ov_src == "user_override"
    assert ov_rates.p_uncached == 2.5


async def test_kernel_uses_pricing_cache_and_overrides_and_rpcs(
    tobi_home, workspace, monkeypatch
) -> None:
    merge_pricing_cache(
        {
            "deepseek-v4.1-flash": {
                "p_cached": 0.02,
                "p_uncached": 0.20,
                "p_cache_write": 0.20,
                "p_output": 0.80,
                "cache_ttl_s": 600.0,
            }
        }
    )
    save_provider_config(
        "magpie",
        protocol="openai_responses",
        api_base="http://127.0.0.1:3425/v1",
        default_model="auto/deepseek-v4.1-flash",
        api_key="sk-magpie-123456",
        set_default=True,
    )

    k = ServerKernel(
        store=SessionStore(workspace / "state.sqlite"),
        archive=ArchiveStore(workspace / "sessions"),
        workspace_root=str(workspace),
    )
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(workspace), "bare": True})
    st = k._require_thread(tc["thread_id"])
    assert st.cost_model.pricing_source == "remote_cache"
    usd = st.cost_model.turn_cost(TokenUsage(prompt_tokens=1_000_000, uncached_tokens=1_000_000))
    assert usd == 0.20

    import tobi_harness.providers as prov_mod

    monkeypatch.setattr(
        prov_mod,
        "fetch_provider_models",
        lambda **kw: ([DiscoveredModel(id="auto/deepseek-v4.1-flash")], None),
    )
    m_res = await k.handle_rpc("provider.models", {})
    assert m_res["provider"] == "magpie"
    assert m_res["models"][0]["id"] == "auto/deepseek-v4.1-flash"

    monkeypatch.setattr(prov_mod, "refresh_pricing_cache", lambda **kw: (42, "litellm"))
    p_res = await k.handle_rpc("pricing.refresh", {"model": "auto/deepseek-v4.1-flash"})
    assert p_res["entries"] == 42
    assert p_res["pricing_source"] == "remote_cache"


async def test_context_window_extraction_and_resolution(tmp_path) -> None:
    from tobi_harness.kernel import ServerKernel
    from tobi_harness.providers import (
        parse_litellm_pricing,
        parse_openrouter_pricing,
        resolve_model_context_window,
        save_provider_config,
    )
    from tobi_harness.providers.pricing import merge_pricing_cache
    from tobi_harness.stores.archive_store import ArchiveStore
    from tobi_harness.stores.session_store import SessionStore

    litellm = parse_litellm_pricing(
        {
            "coralbricks/deepseek-v4.1-flash": {
                "mode": "chat",
                "input_cost_per_token": 0.30 / 1_000_000,
                "output_cost_per_token": 1.20 / 1_000_000,
                "max_input_tokens": 1_048_576,
            }
        }
    )
    assert litellm["deepseek-v4.1-flash"]["context_window"] == 1_048_576

    openrouter = parse_openrouter_pricing(
        {
            "data": [
                {
                    "id": "google/gemini-2.5-pro",
                    "context_length": 1_048_576,
                    "pricing": {"prompt": "0.00000125", "completion": "0.00001"},
                }
            ]
        }
    )
    assert openrouter["gemini-2.5-pro"]["context_window"] == 1_048_576

    # Offline / well-known fallback for DeepSeek V4.1 before cache is even populated
    assert resolve_model_context_window("auto/deepseek-v4.1-flash") == 1_048_576

    # Cached metadata overrides fallback (e.g. custom 512k entry in cache)
    merge_pricing_cache(
        {
            "custom-large-model": {
                "p_cached": 0.1,
                "p_uncached": 1.0,
                "p_cache_write": 1.0,
                "p_output": 2.0,
                "context_window": 524_288,
            }
        }
    )
    assert resolve_model_context_window("myprov/custom-large-model") == 524_288

    # Thread creation picks up 1,048,576 instead of profile default 200,000
    save_provider_config(
        "magpie",
        protocol="openai_responses",
        api_base="http://127.0.0.1:3425/v1",
        default_model="auto/deepseek-v4.1-flash",
        api_key="sk-test",
        set_default=True,
    )
    ws = tmp_path / "ws"
    ws.mkdir()
    k = ServerKernel(
        store=SessionStore(ws / "state.sqlite"),
        archive=ArchiveStore(ws / "sessions"),
        workspace_root=str(ws),
    )
    tc = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
    st = k._require_thread(tc["thread_id"])
    assert st.engine.config.context_budget == 1_048_576
    ins = await k.handle_rpc("context.inspect", {"thread_id": tc["thread_id"]})
    assert ins["context_budget"] == 1_048_576


async def test_pricing_get_override_precedence_and_live_reload(
    tobi_home, workspace, monkeypatch
) -> None:
    import tobi_harness.providers as prov_mod

    merge_pricing_cache(
        {
            "deepseek-v4.1-flash": {
                "p_cached": 0.02,
                "p_uncached": 0.20,
                "p_cache_write": 0.20,
                "p_output": 0.80,
                "cache_ttl_s": 600.0,
            }
        }
    )
    k = ServerKernel(
        store=SessionStore(workspace / "state.sqlite"),
        archive=ArchiveStore(workspace / "sessions"),
        workspace_root=str(workspace),
    )

    res1 = await k.handle_rpc("pricing.get", {"model": "auto/deepseek-v4.1-flash"})
    assert res1["pricing_source"] == "remote_cache"
    assert res1["has_user_override"] is False
    assert res1["synced_source"] == "remote_cache"
    assert res1["synced_rates"]["p_uncached"] == 0.20

    await k.handle_rpc(
        "config.set",
        {
            "key": "pricing",
            "value": {
                "auto/deepseek-v4.1-flash": {
                    "p_uncached": 0.55,
                    "p_output": 2.19,
                    "p_cached": 0.14,
                    "p_cache_write": 0.55,
                }
            },
            "scope": "user",
        },
    )
    res2 = await k.handle_rpc("pricing.get", {"model": "auto/deepseek-v4.1-flash"})
    assert res2["pricing_source"] == "user_override"
    assert res2["has_user_override"] is True
    assert res2["user_override_key"] == "auto/deepseek-v4.1-flash"
    assert res2["user_override_rates"]["p_uncached"] == 0.55
    assert res2["synced_source"] == "remote_cache"
    assert res2["synced_rates"]["p_uncached"] == 0.20

    def _refresh(**_kw):
        merge_pricing_cache(
            {
                "deepseek-v4.1-flash": {
                    "p_cached": 0.03,
                    "p_uncached": 0.30,
                    "p_cache_write": 0.30,
                    "p_output": 0.90,
                    "cache_ttl_s": 600.0,
                }
            }
        )
        return (1, "litellm")

    monkeypatch.setattr(prov_mod, "refresh_pricing_cache", _refresh)
    res3 = await k.handle_rpc("pricing.refresh", {"model": "auto/deepseek-v4.1-flash"})
    assert res3["pricing_source"] == "user_override"
    assert res3["has_user_override"] is True
    assert res3["user_override_rates"]["p_uncached"] == 0.55
    assert res3["synced_rates"]["p_uncached"] == 0.30

    await k.handle_rpc("config.set", {"key": "pricing", "value": {}, "scope": "user"})
    res4 = await k.handle_rpc("pricing.get", {"model": "auto/deepseek-v4.1-flash"})
    assert res4["pricing_source"] == "remote_cache"
    assert res4["has_user_override"] is False
    assert res4["rates"]["p_uncached"] == 0.30


async def test_remove_provider_config_all_scopes_and_cleanup(tobi_home, workspace) -> None:
    from tobi_harness.providers import load_config, load_credentials, remove_provider_config

    save_provider_config(
        "magpie",
        protocol="openai_responses",
        api_base="http://127.0.0.1:3425/v1",
        default_model="auto/deepseek-v4.1-flash",
        api_key="sk-test-magpie",
        set_default=True,
        scope="user",
    )
    save_provider_config(
        "magpie",
        protocol="openai_responses",
        api_base="http://127.0.0.1:3425/v1",
        default_model="auto/deepseek-v4.1-flash",
        set_default=True,
        scope="workspace",
        workspace_root=str(workspace),
    )

    k = ServerKernel(
        store=SessionStore(workspace / "state.sqlite"),
        archive=ArchiveStore(workspace / "sessions"),
        workspace_root=str(workspace),
    )
    try:
        for sc in ("user", "workspace"):
            await k.handle_rpc(
                "config.set",
                {
                    "key": "provider_models",
                    "value": {"magpie": ["auto/deepseek-v4.1-flash"]},
                    "scope": sc,
                },
            )
            await k.handle_rpc(
                "config.set",
                {"key": "hidden_models", "value": {"magpie": ["legacy-model"]}, "scope": sc},
            )
            await k.handle_rpc(
                "config.set",
                {
                    "key": "models.default",
                    "value": "magpie / auto/deepseek-v4.1-flash",
                    "scope": sc,
                },
            )
            await k.handle_rpc(
                "config.set",
                {"key": "models.fold", "value": "magpie / auto/deepseek-v4.1-flash", "scope": sc},
            )

        res = await k.handle_rpc(
            "provider.remove",
            {"name": "magpie", "remove_credential": True, "scope": "all"},
        )
        assert res["removed"] is True
        assert res["status"]["providers"] == []
        assert res["status"]["default_provider"] is None
        assert res["status"]["default_model"] is None

        for sc in ("user", "workspace"):
            cfg = load_config(workspace_root=str(workspace), scope=sc)
            assert "providers" not in cfg
            assert "default_provider" not in cfg
            assert "default_model" not in cfg
            assert "provider_models" not in cfg
            assert "hidden_models" not in cfg
            assert "models.default" not in cfg
            assert "models.fold" not in cfg

        assert "magpie" not in load_credentials()
        assert remove_provider_config("magpie", scope="all", workspace_root=str(workspace)) is False
    finally:
        k.store.close()


async def test_discovered_limits_resolution_honesty_and_priority(
    tobi_home, workspace, monkeypatch
) -> None:
    from tobi_core.cost import PricingResolver

    import tobi_harness.providers as prov_mod
    from tobi_harness.paths import pricing_cache_path
    from tobi_harness.providers import cache_discovered_models, resolve_model_limits

    # 1. parse_models_response extracts context_window, max_input_tokens, max_output_tokens
    parsed = parse_models_response(
        "openai_chat",
        {
            "data": [
                {
                    "id": "auto/deepseek-v4.1-flash",
                    "context_length": 1_048_576,
                    "max_input_tokens": 900_000,
                    "top_provider": {"max_completion_tokens": 65_536},
                },
                {
                    "id": "custom/limit-only-model",
                    "limits": {"context": 262_144, "input": 200_000, "output": 32_768},
                },
            ]
        },
    )
    assert parsed[0].context_window == 1_048_576
    assert parsed[0].max_input_tokens == 900_000
    assert parsed[0].max_output_tokens == 65_536
    assert parsed[1].context_window == 262_144
    assert parsed[1].max_input_tokens == 200_000
    assert parsed[1].max_output_tokens == 32_768

    # 2. Caching limits-only entries preserves pricing honesty (Invariant #10)
    cached_cnt = cache_discovered_models(parsed, provider="magpie")
    assert cached_cnt == 2
    resolver = PricingResolver(remote_cache_path=pricing_cache_path())
    _rates, src = resolver.resolve("custom/limit-only-model")
    assert src == "estimated_ratio"

    # 3. resolve_model_limits priority: user_override > provider_models > remote_cache > well_known
    lim_prov = resolve_model_limits("custom/limit-only-model", provider="magpie")
    assert lim_prov["context_window"] == 262_144
    assert lim_prov["max_input_tokens"] == 200_000
    assert lim_prov["max_output_tokens"] == 32_768
    assert lim_prov["limits_source"] == "provider_models"
    assert lim_prov["has_user_override"] is False

    lim_wk = resolve_model_limits("auto/glm-5.3-flash")
    assert lim_wk["context_window"] == 200_000
    assert lim_wk["max_output_tokens"] == 65_536
    assert lim_wk["limits_source"] == "well_known"

    # 4. ServerKernel RPCs: provider.models caches limits, pricing.get returns limits, config.set overrides
    save_provider_config(
        "magpie",
        protocol="openai_responses",
        api_base="http://127.0.0.1:3425/v1",
        default_model="custom/limit-only-model",
        api_key="sk-test-limits",
        set_default=True,
    )
    k = ServerKernel(
        store=SessionStore(workspace / "state.sqlite"),
        archive=ArchiveStore(workspace / "sessions"),
        workspace_root=str(workspace),
    )
    try:
        monkeypatch.setattr(
            prov_mod,
            "fetch_provider_models",
            lambda **kw: (
                [
                    DiscoveredModel(
                        id="custom/gateway-512k",
                        context_window=524_288,
                        max_input_tokens=400_000,
                        max_output_tokens=16_384,
                    )
                ],
                None,
            ),
        )
        m_res = await k.handle_rpc("provider.models", {"provider": "magpie"})
        assert m_res["models"][0]["context_window"] == 524_288
        assert m_res["models"][0]["max_output_tokens"] == 16_384

        pg = await k.handle_rpc(
            "pricing.get",
            {"model": "custom/gateway-512k", "provider": "magpie"},
        )
        assert pg["pricing_source"] == "estimated_ratio"
        assert pg["context_window"] == 524_288
        assert pg["max_input_tokens"] == 400_000
        assert pg["max_output_tokens"] == 16_384
        assert pg["synced_limits_source"] == "provider_models"
        assert pg["has_user_limits_override"] is False

        # User limits-only override in config.toml beats provider_models without faking pricing
        await k.handle_rpc(
            "config.set",
            {
                "key": "pricing",
                "value": {
                    "custom/gateway-512k": {
                        "context_window": 300_000,
                        "max_output_tokens": 24_576,
                    }
                },
                "scope": "user",
            },
        )
        pg2 = await k.handle_rpc(
            "pricing.get",
            {"model": "custom/gateway-512k", "provider": "magpie"},
        )
        assert pg2["pricing_source"] == "estimated_ratio"
        assert pg2["has_user_override"] is False
        assert pg2["has_user_limits_override"] is True
        assert pg2["limits_source"] == "user_override"
        assert pg2["context_window"] == 300_000
        assert pg2["max_output_tokens"] == 24_576
        assert pg2["synced_limits"]["context_window"] == 524_288
    finally:
        await k.aclose()
        k.store.close()


async def test_backend_model_capabilities_fetch_merge_and_rpcs(
    tobi_home, workspace, monkeypatch
) -> None:
    import tobi_harness.providers as prov_mod
    from tobi_harness.providers import (
        DiscoveredModel,
        cache_discovered_models,
        merge_pricing_cache,
        parse_litellm_pricing,
        parse_models_dev_catalog,
        parse_openrouter_pricing,
        resolve_model_capabilities,
    )

    # 1. parse_models_dev_catalog extracts pricing, limits, and full capabilities/modalities
    mdev = parse_models_dev_catalog(
        {
            "zhipuai": {
                "id": "zhipuai",
                "models": {
                    "glm-5.3-flashx": {
                        "id": "glm-5.3-flashx",
                        "reasoning": True,
                        "tool_call": True,
                        "modalities": {
                            "input": ["text", "image", "video", "pdf"],
                            "output": ["text"],
                        },
                        "cost": {"input": 0.3, "output": 1.05, "cache_read": 0.08},
                        "limit": {"context": 1_000_000, "output": 131_072},
                    },
                },
            },
            "xiaomi": {
                "id": "xiaomi",
                "models": {
                    "mimo-v2.6-pro": {
                        "id": "mimo-v2.6-pro",
                        "reasoning": True,
                        "tool_call": True,
                        "modalities": {
                            "input": ["text", "image", "audio", "video"],
                            "output": ["text"],
                        },
                        "cost": {"input": 0, "output": 0},
                        "limit": {"context": 1_048_576, "output": 131_072},
                    },
                },
            },
        }
    )
    assert mdev["glm-5.3-flashx"]["capabilities_source"] == "models_dev"
    assert mdev["glm-5.3-flashx"]["capabilities_spec"] == {
        "types": {"text": True, "embedding": False, "rerank": False},
        "capabilities": {"reasoning": True, "tools": True},
        "modalities": {"vision": True, "audio": False, "video": True},
    }
    assert mdev["glm-5.3-flashx"]["p_uncached"] == 0.3
    assert mdev["mimo-v2.6-pro"]["capabilities_spec"]["modalities"] == {
        "vision": True,
        "audio": True,
        "video": True,
    }
    assert "p_uncached" not in mdev["mimo-v2.6-pro"]  # zero-cost doesn't fabricate paid pricing

    # 2. parse_openrouter_pricing & parse_litellm_pricing extract capabilities metadata
    or_cat = parse_openrouter_pricing(
        {
            "data": [
                {
                    "id": "xiaomi/mimo-v2.6-pro",
                    "architecture": {
                        "input_modalities": ["text", "image"],
                        "output_modalities": ["text"],
                    },
                    "supported_parameters": ["tools", "reasoning"],
                    "pricing": {"prompt": "0.0000004", "completion": "0.0000008"},
                }
            ]
        }
    )
    assert or_cat["mimo-v2.6-pro"]["capabilities_source"] == "openrouter"
    assert or_cat["mimo-v2.6-pro"]["capabilities_spec"]["capabilities"] == {
        "reasoning": True,
        "tools": True,
    }
    assert or_cat["mimo-v2.6-pro"]["capabilities_spec"]["modalities"] == {
        "vision": True,
        "audio": False,
        "video": False,
    }

    lt_cat = parse_litellm_pricing(
        {
            "deepseek-chat": {
                "mode": "chat",
                "input_cost_per_token": 0.00000027,
                "output_cost_per_token": 0.0000011,
                "supports_function_calling": True,
                "supports_reasoning": False,
                "supports_vision": False,
            }
        }
    )
    assert lt_cat["deepseek-chat"]["capabilities_source"] == "litellm"
    assert lt_cat["deepseek-chat"]["capabilities_spec"]["capabilities"] == {
        "reasoning": False,
        "tools": True,
    }

    # 3. Priority: models_dev beats openrouter & litellm; alias resolves glm-5.3-flash -> glm-5.3-flashx
    merge_pricing_cache(lt_cat)
    merge_pricing_cache(or_cat)
    merge_pricing_cache(mdev)
    res_mimo = resolve_model_capabilities("auto/mimo-v2.6-pro")
    assert res_mimo["capabilities_source"] == "models_dev"
    assert res_mimo["capabilities_spec"]["modalities"]["audio"] is True

    res_glm_alias = resolve_model_capabilities("auto/glm-5.3-flash")
    assert res_glm_alias["capabilities_source"] == "models_dev"
    assert res_glm_alias["capabilities_spec"]["modalities"]["video"] is True

    # Provider /models metadata beats remote catalogs for that provider
    inline_parsed = parse_models_response(
        "openai_chat",
        {
            "data": [
                {
                    "id": "auto/mimo-v2.6-pro",
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "supported_parameters": ["tools"],
                },
                {"id": "bare-no-meta"},
            ]
        },
    )
    assert inline_parsed[0].capabilities is not None
    assert inline_parsed[1].capabilities is None
    cache_discovered_models(inline_parsed, provider="magpie")
    res_prov = resolve_model_capabilities("auto/mimo-v2.6-pro", provider="magpie")
    assert res_prov["capabilities_source"] == "provider_models"
    assert res_prov["capabilities_spec"]["capabilities"]["reasoning"] is False
    assert res_prov["capabilities_spec"]["modalities"]["vision"] is False

    # 4. ServerKernel RPCs: provider.models, pricing.get, pricing.capabilities
    save_provider_config(
        "magpie",
        protocol="openai_responses",
        api_base="http://127.0.0.1:3425/v1",
        default_model="auto/glm-5.3-flash",
        api_key="sk-test-caps",
        set_default=True,
    )
    k = ServerKernel(
        store=SessionStore(workspace / "state_caps.sqlite"),
        archive=ArchiveStore(workspace / "sessions_caps"),
        workspace_root=str(workspace),
    )
    try:
        monkeypatch.setattr(
            prov_mod,
            "fetch_provider_models",
            lambda **kw: (
                [
                    DiscoveredModel(
                        id="auto/glm-5.3-flash",
                    )
                ],
                None,
            ),
        )
        pm = await k.handle_rpc("provider.models", {"provider": "magpie"})
        assert pm["models"][0]["capabilities_source"] == "models_dev"
        assert pm["models"][0]["capabilities_spec"]["capabilities"]["reasoning"] is True

        pg = await k.handle_rpc(
            "pricing.get",
            {"model": "auto/glm-5.3-flash", "provider": "magpie"},
        )
        assert pg["capabilities_source"] == "models_dev"
        assert pg["synced_capabilities"]["modalities"]["vision"] is True

        batch = await k.handle_rpc(
            "pricing.capabilities",
            {
                "provider": "magpie",
                "models": ["auto/glm-5.3-flash", "auto/mimo-v2.6-pro", "unknown-model"],
            },
        )
        caps_map = batch["capabilities"]
        assert caps_map["auto/glm-5.3-flash"]["source"] == "models_dev"
        assert caps_map["auto/mimo-v2.6-pro"]["source"] == "provider_models"
        assert caps_map["unknown-model"]["spec"] is None
    finally:
        await k.aclose()
        k.store.close()


def test_opencode_catalog_per_model_routes_pricing_and_transport_urls(
    tobi_home,
) -> None:
    from tobi_harness.providers import (
        PROVIDER_PRESETS,
        AnthropicTransport,
        cache_discovered_models,
        parse_models_response,
        resolve_provider_config,
        resolve_thread_defaults,
        save_provider_config,
    )

    assert "opencode" in PROVIDER_PRESETS
    assert PROVIDER_PRESETS["opencode"].api_base == "https://opencode.ai/inference/v1"

    catalog = {
        "object": "list",
        "data": [
            {
                "id": "deepseek-v4.1-flash",
                "name": "DeepSeek V4.1 Flash",
                "type": "chat",
                "recommended_api": "chat-completions",
                "modalities": {"input": ["text", "image/png"], "output": ["text"]},
                "capabilities": {
                    "tools": {"supported": True},
                    "reasoning": {"supported": True},
                },
                "limit": {"context": 200000, "input": 160000, "output": 32000},
                "cost": {
                    "text": {
                        "input": {"price": 0.6, "cache": {"read": 0.012}},
                        "output": {"price": 2.4},
                    }
                },
                "api": {
                    "chat-completions": {"base_url": "https://opencode.ai/inference/openai/v1"}
                },
            },
            {
                "id": "gpt-5-codex",
                "name": "GPT-5 Codex",
                "type": "chat",
                "recommended_api": "responses",
                "limit": {"context": 400000, "input": 272000, "output": 128000},
                "api": {"responses": {"base_url": "https://opencode.ai/inference/openai/v1"}},
            },
            {
                "id": "claude-opus-4-5",
                "name": "Claude Opus 4.5",
                "type": "chat",
                "recommended_api": "messages",
                "limit": {"context": 1000000, "output": 128000},
                "cost": {
                    "text": {
                        "input": {"price": 5.0, "cache": {"read": 0.5, "write": 6.25}},
                        "output": {"price": 25.0},
                    }
                },
                "api": {"messages": {"base_url": "https://opencode.ai/inference/anthropic/v1"}},
            },
            {
                "id": "gemini-3.5-flash",
                "name": "Gemini 3.5 Flash",
                "type": "chat",
                "recommended_api": "interactions",
                "limit": {"context": 1048576, "output": 65536},
                "api": {
                    "interactions": {"base_url": "https://opencode.ai/inference/google/v1beta"},
                    "generate-content": {"base_url": "https://opencode.ai/inference/google/v1beta"},
                },
            },
            {
                "id": "whisper-large-v3",
                "name": "Whisper 3 Large",
                "type": "transcription",
                "api": {"transcriptions": {"base_url": "https://opencode.ai/inference/openai/v1"}},
            },
        ],
    }

    parsed = parse_models_response("openai_chat", catalog)
    by_id = {m.id: m for m in parsed}
    assert set(by_id) == {
        "deepseek-v4.1-flash",
        "gpt-5-codex",
        "claude-opus-4-5",
        "gemini-3.5-flash",
    }
    assert by_id["deepseek-v4.1-flash"].protocol == "openai_chat"
    assert by_id["deepseek-v4.1-flash"].api_base == "https://opencode.ai/inference/openai/v1"
    assert by_id["deepseek-v4.1-flash"].pricing is not None
    assert by_id["deepseek-v4.1-flash"].pricing["p_uncached"] == 0.6
    assert by_id["deepseek-v4.1-flash"].pricing["p_cached"] == 0.012
    assert by_id["deepseek-v4.1-flash"].capabilities is not None
    assert by_id["deepseek-v4.1-flash"].capabilities["capabilities"]["reasoning"] is True
    assert by_id["deepseek-v4.1-flash"].capabilities["modalities"]["vision"] is True

    assert by_id["gpt-5-codex"].protocol == "openai_responses"
    assert by_id["claude-opus-4-5"].protocol == "anthropic_messages"
    assert by_id["claude-opus-4-5"].api_base == "https://opencode.ai/inference/anthropic/v1"
    assert by_id["gemini-3.5-flash"].protocol == "gemini"
    assert by_id["gemini-3.5-flash"].api_base == "https://opencode.ai/inference/google/v1beta"

    save_provider_config(
        "opencode",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/v1",
        default_model="deepseek-v4.1-flash",
        api_key="sk-opencode-test",
        set_default=True,
    )

    # Cold-cache fallback before /models is fetched
    cold_claude = resolve_provider_config(provider="opencode", model="claude-opus-4-5")
    assert cold_claude is not None
    assert cold_claude.protocol == "anthropic_messages"
    assert cold_claude.api_base == "https://opencode.ai/inference/anthropic/v1"

    cold_gemini = resolve_provider_config(provider="opencode", model="gemini-3.5-flash")
    assert cold_gemini is not None
    assert cold_gemini.protocol == "gemini"
    assert cold_gemini.api_base == "https://opencode.ai/inference/google/v1beta"

    # Cache populated from /models discovery
    cache_discovered_models(parsed, provider="opencode")

    for mid, expected_proto, expected_base in (
        ("deepseek-v4.1-flash", "openai_chat", "https://opencode.ai/inference/openai/v1"),
        ("gpt-5-codex", "openai_responses", "https://opencode.ai/inference/openai/v1"),
        ("claude-opus-4-5", "anthropic_messages", "https://opencode.ai/inference/anthropic/v1"),
        ("gemini-3.5-flash", "gemini", "https://opencode.ai/inference/google/v1beta"),
    ):
        cfg = resolve_provider_config(provider="opencode", model=mid)
        assert cfg is not None
        assert cfg.protocol == expected_proto
        assert cfg.api_base == expected_base
        assert cfg.api_key == "sk-opencode-test"
        tdefs = resolve_thread_defaults(provider="opencode", model=mid)
        assert tdefs["provider_protocol"] == expected_proto

    # Provider-scoped route must not leak to direct Anthropic preset
    save_provider_config(
        "anthropic",
        protocol="anthropic_messages",
        api_base="https://api.anthropic.com",
        default_model="claude-opus-4-5",
        api_key="sk-ant-direct",
    )
    direct_ant = resolve_provider_config(provider="anthropic", model="claude-opus-4-5")
    assert direct_ant is not None
    assert direct_ant.api_base == "https://api.anthropic.com"

    # AnthropicTransport must not produce /v1/v1/messages when api_base ends in /v1
    ant_transport = AnthropicTransport(cold_claude)
    assert ant_transport.url == "https://opencode.ai/inference/anthropic/v1/messages"


def test_opencode_go_subscription_preset_and_routing(tobi_home, workspace) -> None:
    from tobi_harness.providers import (
        PROVIDER_PRESETS,
        cache_discovered_models,
        parse_models_response,
        resolve_provider_config,
        resolve_thread_defaults,
        save_provider_config,
    )
    from tobi_harness.providers.discovery import _candidate_model_urls

    assert "opencode-go" in PROVIDER_PRESETS
    go_preset = PROVIDER_PRESETS["opencode-go"]
    assert go_preset.api_base == "https://opencode.ai/inference/go/v1"
    assert go_preset.billing_mode == "subscription"

    # Both /inference/go (without /v1) and /inference/go/v1 discover /inference/go/v1/models
    assert _candidate_model_urls("openai_chat", "https://opencode.ai/inference/go") == [
        "https://opencode.ai/inference/go/v1/models",
        "https://opencode.ai/inference/go/models",
    ]
    assert _candidate_model_urls("openai_chat", "https://opencode.ai/inference/go/v1") == [
        "https://opencode.ai/inference/go/v1/models"
    ]

    save_provider_config(
        "opencode-go",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/go/v1",
        default_model="deepseek-v4.1-flash",
        api_key="oc_sk_go_test",
        set_default=True,
    )

    # Cold-cache fallback before /models is synced
    cold_ds = resolve_provider_config(provider="opencode-go", model="deepseek-v4.1-flash")
    assert cold_ds is not None
    assert cold_ds.protocol == "openai_chat"
    assert cold_ds.api_base == "https://opencode.ai/inference/go/openai/v1"

    cold_claude = resolve_provider_config(provider="opencode-go", model="claude-haiku-5-5")
    assert cold_claude is not None
    assert cold_claude.protocol == "anthropic_messages"
    assert cold_claude.api_base == "https://opencode.ai/inference/go/anthropic/v1"

    cold_gemini = resolve_provider_config(provider="opencode-go", model="gemini-4-argon")
    assert cold_gemini is not None
    assert cold_gemini.protocol == "gemini"
    assert cold_gemini.api_base == "https://opencode.ai/inference/go/google/v1beta"

    # opencode-go/<model-id> prefix stripping
    prefixed = resolve_provider_config(
        model="opencode-go/deepseek-v4.1-flash",
        workspace_root=str(workspace),
    )
    assert prefixed is not None
    assert prefixed.model == "deepseek-v4.1-flash"
    assert prefixed.api_base == "https://opencode.ai/inference/go/openai/v1"

    # Cached discovery routing handles Go-specific protocol assignments (e.g. qwen3.8-max -> messages)
    go_catalog = {
        "object": "list",
        "data": [
            {
                "id": "qwen3.8-max",
                "name": "Qwen 3.8 Max",
                "type": "chat",
                "recommended_api": "messages",
                "api": {"messages": {"base_url": "https://opencode.ai/inference/go/anthropic/v1"}},
            },
            {
                "id": "gpt-5.6-luna",
                "name": "GPT 5.6 Luna",
                "type": "chat",
                "recommended_api": "responses",
                "api": {"responses": {"base_url": "https://opencode.ai/inference/go/openai/v1"}},
            },
        ],
    }
    parsed_go = parse_models_response("openai_chat", go_catalog)
    cache_discovered_models(parsed_go, provider="opencode-go")

    qwen_cfg = resolve_provider_config(provider="opencode-go", model="qwen3.8-max")
    assert qwen_cfg is not None
    assert qwen_cfg.protocol == "anthropic_messages"
    assert qwen_cfg.api_base == "https://opencode.ai/inference/go/anthropic/v1"

    gpt_cfg = resolve_provider_config(provider="opencode-go", model="gpt-5.6-luna")
    assert gpt_cfg is not None
    assert gpt_cfg.protocol == "openai_responses"
    assert gpt_cfg.api_base == "https://opencode.ai/inference/go/openai/v1"

    # Pay-as-you-go opencode preset remains isolated
    save_provider_config(
        "opencode",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/v1",
        default_model="deepseek-v4.1-flash-free",
        api_key="oc_sk_payg_test",
    )
    payg_qwen = resolve_provider_config(provider="opencode", model="qwen3.8-max")
    assert payg_qwen is not None
    assert payg_qwen.protocol == "openai_chat"
    assert payg_qwen.api_base == "https://opencode.ai/inference/openai/v1"

    tdefs = resolve_thread_defaults(provider="opencode-go", workspace_root=str(workspace))
    assert tdefs["provider"] == "opencode-go"
    assert tdefs["billing_mode"] == "subscription"


def test_opencode_session_header_all_transports(monkeypatch) -> None:
    import json
    import urllib.request

    from tobi_harness.providers import (
        AnthropicTransport,
        GeminiTransport,
        OpenAIChatTransport,
        OpenAIResponsesTransport,
        ProviderConfig,
        ProviderRequest,
    )

    captured_headers: list[dict[str, str]] = []

    class _FakeResp:
        def __init__(self, payload: dict[str, object]) -> None:
            self._data = json.dumps(payload).encode("utf-8")
            self.headers = {"Content-Type": "application/json"}

        def read(self) -> bytes:
            return self._data

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> bool:
            return False

    def _fake_urlopen(req, timeout=None):  # noqa: ANN001, ARG001
        captured_headers.append({k.lower(): v for k, v in req.header_items()})
        return _FakeResp(
            {
                "choices": [{"message": {"content": "ok"}}],
                "output": [],
                "content": [{"type": "text", "text": "ok"}],
                "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
            }
        )

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    req_with_session = ProviderRequest(
        model="deepseek-v4.1-flash",
        messages=[{"role": "user", "content": "hi"}],
        cache_key="thr_session_123",
    )

    # All 4 native transports attach x-opencode-session == req.cache_key on OpenCode Go URLs
    chat_t = OpenAIChatTransport(
        ProviderConfig(
            protocol="openai_chat",
            model="deepseek-v4.1-flash",
            api_key="oc_sk_go",
            api_base="https://opencode.ai/inference/go/openai/v1",
            provider="opencode-go",
        )
    )
    chat_t.complete_sync(req_with_session)
    assert captured_headers[-1].get("x-opencode-session") == "thr_session_123"
    chat_t.complete_stream_sync(req_with_session)
    assert captured_headers[-1].get("x-opencode-session") == "thr_session_123"

    resp_t = OpenAIResponsesTransport(
        ProviderConfig(
            protocol="openai_responses",
            model="gpt-5.6-luna",
            api_key="oc_sk_go",
            api_base="https://opencode.ai/inference/go/openai/v1",
            provider="opencode-go",
        )
    )
    resp_t.complete_sync(req_with_session)
    assert captured_headers[-1].get("x-opencode-session") == "thr_session_123"

    ant_t = AnthropicTransport(
        ProviderConfig(
            protocol="anthropic_messages",
            model="qwen3.8-max",
            api_key="oc_sk_go",
            api_base="https://opencode.ai/inference/go/anthropic/v1",
            provider="opencode-go",
        )
    )
    ant_t.complete_sync(req_with_session)
    assert captured_headers[-1].get("x-opencode-session") == "thr_session_123"

    gem_t = GeminiTransport(
        ProviderConfig(
            protocol="gemini",
            model="gemini-4-argon",
            api_key="oc_sk_go",
            api_base="https://opencode.ai/inference/go/google/v1beta",
            provider="opencode-go",
        )
    )
    gem_t.complete_sync(req_with_session)
    assert captured_headers[-1].get("x-opencode-session") == "thr_session_123"

    # When cache_key is absent, OpenCode still gets a stable per-transport fallback session ID
    req_no_key = ProviderRequest(
        model="deepseek-v4.1-flash",
        messages=[{"role": "user", "content": "hi"}],
        cache_key=None,
    )
    chat_t.complete_sync(req_no_key)
    fb1 = captured_headers[-1].get("x-opencode-session")
    chat_t.complete_sync(req_no_key)
    fb2 = captured_headers[-1].get("x-opencode-session")
    assert fb1 and fb1.startswith("tobi-") and fb1 == fb2

    # Non-OpenCode providers do NOT receive x-opencode-session
    openai_t = OpenAIChatTransport(
        ProviderConfig(
            protocol="openai_chat",
            model="gpt-4o",
            api_key="sk-openai",
            api_base="https://api.openai.com/v1",
            provider="openai",
        )
    )
    openai_t.complete_sync(req_with_session)
    assert "x-opencode-session" not in captured_headers[-1]


def test_disabled_provider_skipped_in_default_and_fallback_resolution(tobi_home, workspace) -> None:
    from tobi_harness.paths import config_path
    from tobi_harness.providers import (
        list_configured_providers,
        resolve_provider_config,
        resolve_thread_defaults,
        save_provider_config,
    )
    from tobi_harness.providers.store import dumps_toml, read_toml_file

    save_provider_config(
        "opencode",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/go/v1",
        default_model="deepseek-v4.1-flash",
        api_key="oc_sk_stale_disabled",
    )
    save_provider_config(
        "opencode-go",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/go/v1",
        default_model="deepseek-v4.1-flash",
        api_key="oc_sk_valid_enabled",
    )
    cfg_file = config_path("user")
    cfg = read_toml_file(cfg_file)
    cfg["disabled_providers"] = ["opencode"]
    cfg_file.write_text(dumps_toml(cfg), encoding="utf-8")

    listed = list_configured_providers(workspace_root=str(workspace))
    assert listed["default_provider"] is None
    assert listed["disabled_providers"] == ["opencode"]
    by_name = {p["name"]: p for p in listed["providers"]}
    assert by_name["opencode"]["disabled"] is True
    assert by_name["opencode-go"]["disabled"] is False

    tdefs = resolve_thread_defaults(workspace_root=str(workspace))
    assert tdefs["provider"] == "opencode-go"

    resolved = resolve_provider_config(model="deepseek-v4.1-flash", workspace_root=str(workspace))
    assert resolved is not None
    assert resolved.provider == "opencode-go"
    assert resolved.api_key == "oc_sk_valid_enabled"

    # Also ignores disabled provider even if default_provider pointed to it
    cfg["default_provider"] = "opencode"
    cfg_file.write_text(dumps_toml(cfg), encoding="utf-8")
    listed_def = list_configured_providers(workspace_root=str(workspace))
    assert listed_def["default_provider"] is None
    assert resolve_thread_defaults(workspace_root=str(workspace))["provider"] == "opencode-go"
    resolved_def = resolve_provider_config(
        model="deepseek-v4.1-flash", workspace_root=str(workspace)
    )
    assert resolved_def is not None
    assert resolved_def.provider == "opencode-go"
    assert resolved_def.api_key == "oc_sk_valid_enabled"


def test_write_server_info_records_executable_fingerprint(tobi_home) -> None:
    import json
    import sys
    from pathlib import Path

    from tobi_harness.transport.http_ws import write_server_info

    p = Path(write_server_info("127.0.0.1", 43210, "tok_test"))
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["executable"] == str(Path(sys.executable).resolve(strict=False))
    assert isinstance(data["executable_mtime_ms"], int) and data["executable_mtime_ms"] > 0
    assert isinstance(data["executable_size"], int) and data["executable_size"] > 0
    assert data["frozen"] is bool(getattr(sys, "frozen", False))
