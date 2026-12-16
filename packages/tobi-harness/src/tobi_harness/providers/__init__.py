"""Native LLM wire-protocol factory, discovery, pricing, and persistent store."""

from __future__ import annotations

from .anthropic import AnthropicTransport
from .discovery import DiscoveredModel, fetch_provider_models, parse_models_response
from .gemini import GeminiTransport
from .openai_chat import OpenAIChatTransport
from .openai_responses import OpenAIResponsesTransport
from .pricing import (
    LITELLM_PRICING_URL,
    MODELS_DEV_URL,
    OPENROUTER_MODELS_URL,
    WELL_KNOWN_CONTEXT_WINDOWS,
    WELL_KNOWN_MODEL_LIMITS,
    cache_discovered_models,
    load_pricing_cache,
    load_pricing_overrides,
    merge_pricing_cache,
    parse_litellm_pricing,
    parse_models_dev_catalog,
    parse_openrouter_pricing,
    refresh_pricing_cache,
    resolve_model_capabilities,
    resolve_model_context_window,
    resolve_model_limits,
    resolve_model_route,
    resolve_or_fetch_pricing,
    save_pricing_override,
)
from .retry import (
    ProviderError,
    classify_http_error,
    classify_stream_error,
    urlopen_with_retry,
)
from .store import (
    PROVIDER_PRESETS,
    ProviderPreset,
    delete_credential,
    dumps_toml,
    list_configured_providers,
    load_config,
    load_credentials,
    mask_secret,
    remove_provider_config,
    save_provider_config,
    set_credential,
)
from .types import (
    ProviderConfig,
    ProviderRequest,
    ProviderResponse,
    ProviderTransport,
    ToolCallRequest,
    infer_protocol,
    resolve_provider_config,
    resolve_thread_defaults,
)


def make_transport(config: ProviderConfig) -> ProviderTransport:
    """Instantiate the native wire-protocol transport matching ``config.protocol``."""
    if config.protocol == "anthropic_messages":
        return AnthropicTransport(config)
    if config.protocol == "openai_responses":
        return OpenAIResponsesTransport(config)
    if config.protocol == "gemini":
        return GeminiTransport(config)
    return OpenAIChatTransport(config)


__all__ = [
    "AnthropicTransport",
    "DiscoveredModel",
    "GeminiTransport",
    "LITELLM_PRICING_URL",
    "MODELS_DEV_URL",
    "OPENROUTER_MODELS_URL",
    "OpenAIChatTransport",
    "OpenAIResponsesTransport",
    "PROVIDER_PRESETS",
    "ProviderConfig",
    "ProviderError",
    "ProviderPreset",
    "ProviderRequest",
    "ProviderResponse",
    "ProviderTransport",
    "ToolCallRequest",
    "WELL_KNOWN_CONTEXT_WINDOWS",
    "WELL_KNOWN_MODEL_LIMITS",
    "cache_discovered_models",
    "classify_http_error",
    "classify_stream_error",
    "delete_credential",
    "dumps_toml",
    "fetch_provider_models",
    "infer_protocol",
    "list_configured_providers",
    "load_config",
    "load_credentials",
    "load_pricing_cache",
    "load_pricing_overrides",
    "make_transport",
    "mask_secret",
    "merge_pricing_cache",
    "parse_litellm_pricing",
    "parse_models_dev_catalog",
    "parse_models_response",
    "parse_openrouter_pricing",
    "refresh_pricing_cache",
    "remove_provider_config",
    "resolve_model_capabilities",
    "resolve_model_context_window",
    "resolve_model_limits",
    "resolve_model_route",
    "resolve_or_fetch_pricing",
    "resolve_provider_config",
    "resolve_thread_defaults",
    "save_pricing_override",
    "save_provider_config",
    "set_credential",
    "urlopen_with_retry",
]
