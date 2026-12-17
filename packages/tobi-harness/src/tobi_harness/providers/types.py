"""Native LLM wire-protocol data contracts and endpoint resolution.

All four first-class protocols (``openai_responses``, ``anthropic_messages``,
``openai_chat``, ``gemini``) use Python stdlib ``urllib.request`` so Tobi runs
with zero mandatory third-party HTTP/SDK dependencies.
"""

from __future__ import annotations

import fnmatch
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from tobi_core.types import ProviderProtocol

from ..paths import config_path, credentials_path
from .retry import ProviderError
from .store import PROVIDER_PRESETS, load_config, load_credentials

_ORIG_LOAD_CONFIG = load_config
_ORIG_LOAD_CREDENTIALS = load_credentials
_CONFIG_CACHE: dict[
    tuple[str, tuple[int, int] | None, str | None, tuple[int, int] | None], dict[str, Any]
] = {}
_CREDS_CACHE: dict[tuple[str, tuple[int, int] | None], dict[str, str]] = {}


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _cached_load_config(workspace_root: str | None = None) -> dict[str, Any]:
    if load_config is not _ORIG_LOAD_CONFIG:
        return load_config(workspace_root=workspace_root, scope="effective")
    user_p = config_path("user")
    user_sig = _file_sig(user_p)
    ws_p_str: str | None = None
    ws_sig: tuple[int, int] | None = None
    if workspace_root:
        ws_p = config_path("workspace", workspace_root)
        ws_p_str = str(ws_p)
        ws_sig = _file_sig(ws_p)
    key = (str(user_p), user_sig, ws_p_str, ws_sig)
    cached = _CONFIG_CACHE.get(key)
    if cached is not None:
        return cached
    cfg = load_config(workspace_root=workspace_root, scope="effective")
    if len(_CONFIG_CACHE) >= 64:
        _CONFIG_CACHE.clear()
    _CONFIG_CACHE[key] = cfg
    return cfg


def _cached_load_credentials() -> dict[str, str]:
    if load_credentials is not _ORIG_LOAD_CREDENTIALS:
        return load_credentials()
    creds_p = credentials_path()
    key = (str(creds_p), _file_sig(creds_p))
    cached = _CREDS_CACHE.get(key)
    if cached is not None:
        return cached
    creds = load_credentials()
    if len(_CREDS_CACHE) >= 16:
        _CREDS_CACHE.clear()
    _CREDS_CACHE[key] = creds
    return creds


@dataclass
class ToolCallRequest:
    """Normalized tool invocation decoded from a native provider response."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    thought_signature: str | None = None
    raw_arguments: str | None = None
    parse_error: str | None = None


def parse_tool_arguments(raw_args: Any) -> tuple[dict[str, Any], str | None, str | None]:
    """Decode tool-call arguments without silently swallowing malformed JSON.

    Returns ``(arguments, raw_arguments, parse_error)``. When valid (or empty),
    ``raw_arguments`` and ``parse_error`` are ``None``. When invalid JSON or a
    non-object JSON value is encountered, ``arguments`` is ``{}`` while
    ``raw_arguments`` and ``parse_error`` carry the exact diagnostic details.
    """
    if raw_args is None:
        return {}, None, None
    if isinstance(raw_args, dict):
        return dict(raw_args), None, None
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped or stripped == "{}":
            return {}, None, None
        try:
            parsed = json.loads(stripped)
        except ValueError as exc:
            return {}, raw_args, f"Invalid JSON arguments: {exc}"
        if not isinstance(parsed, dict):
            return (
                {},
                raw_args,
                f"Invalid JSON arguments: expected JSON object, got {type(parsed).__name__}",
            )
        return parsed, None, None
    raw_str = json.dumps(raw_args, ensure_ascii=False)
    return (
        {},
        raw_str,
        f"Invalid JSON arguments: expected JSON object, got {type(raw_args).__name__}",
    )


@dataclass
class ProviderRequest:
    """Protocol-agnostic completion request passed to a :class:`ProviderTransport`."""

    model: str
    messages: list[dict[str, Any]]
    system_prompt: str = ""
    tools: list[dict[str, Any]] = field(default_factory=list)
    max_tokens: int = 8192
    temperature: float = 0.2
    timeout_s: float = 180.0
    cache_key: str | None = None
    horizon_msg_idx: int | None = None
    disable_tools: bool = False
    effort: str | None = None
    extra_body: dict[str, Any] = field(default_factory=dict)
    prefill_text: str | None = None


@dataclass
class ProviderResponse:
    """Normalized completion response preserving native reasoning blocks and cache usage."""

    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    reasoning_content: str | None = None
    content_blocks: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    cached_tokens: int = 0
    uncached_tokens: int = 0
    cache_write_tokens: int = 0
    completion_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)
    stop_reason: str | None = None
    truncated: bool = False


@dataclass
class ProviderConfig:
    """Resolved provider endpoint, credentials, retry policy, and model-quirk overrides."""

    protocol: ProviderProtocol
    model: str
    api_key: str = ""
    api_base: str = ""
    provider: str | None = None
    timeout_s: float | None = None
    max_retries: int | None = None
    retry_base_delay_s: float | None = None
    retry_max_delay_s: float | None = None
    thinking_budgets: dict[str, int] | None = None
    reasoning_models: list[str] | None = None
    include_encrypted_reasoning: bool | None = None
    extra_headers: dict[str, str] | None = None
    extra_body: dict[str, Any] | None = None
    protocol_options: dict[str, Any] | None = None


def apply_extra_headers(headers: dict[str, str], config: ProviderConfig) -> None:
    """Case-insensitively merge ``config.extra_headers`` into outgoing request headers."""
    extra = config.extra_headers
    if not isinstance(extra, dict) or not extra:
        return
    for raw_k, raw_v in extra.items():
        key = str(raw_k or "").strip()
        if not key or raw_v is None:
            continue
        low = key.lower()
        for existing in [k for k in headers if k.lower() == low]:
            headers.pop(existing, None)
        headers[key] = str(raw_v)


def apply_protocol_payload_options(
    payload: dict[str, Any],
    config: ProviderConfig,
    req: ProviderRequest,
) -> dict[str, Any]:
    """Apply plugin-declared ``extra_body`` and whitelisted ``protocol_options`` safely."""
    out = dict(payload)
    if isinstance(config.extra_body, dict) and config.extra_body:
        out.update(config.extra_body)
    if isinstance(req.extra_body, dict) and req.extra_body:
        out.update(req.extra_body)
    opts = config.protocol_options if isinstance(config.protocol_options, dict) else {}
    if opts.get("force_store_false"):
        out["store"] = False
    if opts.get("instructions_from_system") and not out.get("instructions"):
        out["instructions"] = req.system_prompt or "You are a helpful coding assistant."
    strip_keys = opts.get("strip_body_keys")
    if isinstance(strip_keys, (list, tuple, set)):
        for k in strip_keys:
            if isinstance(k, str) and k:
                out.pop(k, None)
    return out


def resolve_endpoint_url(
    api_base: str,
    default_suffix: str,
    protocol_options: dict[str, Any] | None = None,
) -> str:
    """Build the target URL from ``api_base``, honoring optional ``protocol_options.endpoint_path``."""
    base = api_base.rstrip("/")
    opts = protocol_options if isinstance(protocol_options, dict) else {}
    override = str(opts.get("endpoint_path") or "").strip()
    if override:
        if override.startswith(("http://", "https://")):
            return override
        rel = override if override.startswith("/") else f"/{override}"
        return f"{base}{rel}"
    return base if base.endswith(default_suffix) else f"{base}{default_suffix}"


def apply_provider_session_headers(
    headers: dict[str, str],
    config: ProviderConfig,
    req: ProviderRequest,
    *,
    fallback_session_id: str | None = None,
) -> None:
    """Attach provider-specific session affinity headers (e.g. OpenCode ``x-opencode-session``)."""
    prov = (config.provider or "").strip().lower()
    base = (config.api_base or "").strip().lower()
    if prov in ("opencode", "opencode-go") or "opencode.ai/" in base:
        session_id = (req.cache_key or "").strip() or (fallback_session_id or "").strip()
        if session_id:
            headers.setdefault("x-opencode-session", session_id)


_VALID_PROTOCOLS: frozenset[str] = frozenset(
    {"anthropic_messages", "openai_responses", "openai_chat", "gemini"}
)


def _opt_pos_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if f > 0 else None


def _opt_nonneg_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    return f if f >= 0 else None


def _opt_nonneg_int(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, int):
        return None
    return val if val >= 0 else None


def _opt_thinking_budgets(val: Any) -> dict[str, int] | None:
    if not isinstance(val, dict):
        return None
    cleaned: dict[str, int] = {}
    for k, v in val.items():
        if isinstance(k, str) and not isinstance(v, bool) and isinstance(v, int) and v > 0:
            key = k.strip().lower()
            if key:
                cleaned[key] = v
    return cleaned or None


def _opt_str_list(val: Any) -> list[str] | None:
    if not isinstance(val, list):
        return None
    cleaned = [str(item).strip() for item in val if isinstance(item, str) and item.strip()]
    return cleaned or None


def _extract_transport_overrides(
    cfg: dict[str, Any], entry: dict[str, Any] | None = None
) -> dict[str, Any]:
    retry_global = cfg.get("retry") if isinstance(cfg.get("retry"), dict) else {}
    ent = entry if isinstance(entry, dict) else {}
    retry_prov = ent.get("retry") if isinstance(ent.get("retry"), dict) else {}

    timeout_s = _opt_pos_float(ent.get("timeout_s"))
    if timeout_s is None:
        timeout_s = _opt_pos_float(retry_prov.get("timeout_s"))
    if timeout_s is None:
        timeout_s = _opt_pos_float(retry_global.get("timeout_s"))

    max_retries = _opt_nonneg_int(ent.get("max_retries"))
    if max_retries is None:
        max_retries = _opt_nonneg_int(retry_prov.get("max_retries"))
    if max_retries is None:
        max_retries = _opt_nonneg_int(retry_global.get("max_retries"))

    retry_base_delay_s = _opt_nonneg_float(
        ent.get("retry_base_delay_s")
        if ent.get("retry_base_delay_s") is not None
        else ent.get("base_delay_s")
    )
    if retry_base_delay_s is None:
        retry_base_delay_s = _opt_nonneg_float(
            retry_prov.get("retry_base_delay_s")
            if retry_prov.get("retry_base_delay_s") is not None
            else retry_prov.get("base_delay_s")
        )
    if retry_base_delay_s is None:
        retry_base_delay_s = _opt_nonneg_float(
            retry_global.get("retry_base_delay_s")
            if retry_global.get("retry_base_delay_s") is not None
            else retry_global.get("base_delay_s")
        )

    retry_max_delay_s = _opt_nonneg_float(
        ent.get("retry_max_delay_s")
        if ent.get("retry_max_delay_s") is not None
        else ent.get("max_delay_s")
    )
    if retry_max_delay_s is None:
        retry_max_delay_s = _opt_nonneg_float(
            retry_prov.get("retry_max_delay_s")
            if retry_prov.get("retry_max_delay_s") is not None
            else retry_prov.get("max_delay_s")
        )
    if retry_max_delay_s is None:
        retry_max_delay_s = _opt_nonneg_float(
            retry_global.get("retry_max_delay_s")
            if retry_global.get("retry_max_delay_s") is not None
            else retry_global.get("max_delay_s")
        )

    thinking_budgets = _opt_thinking_budgets(ent.get("thinking_budgets"))
    reasoning_models = _opt_str_list(ent.get("reasoning_models"))
    raw_inc = ent.get("include_encrypted_reasoning")
    include_encrypted_reasoning = raw_inc if isinstance(raw_inc, bool) else None

    return {
        "timeout_s": timeout_s,
        "max_retries": max_retries,
        "retry_base_delay_s": retry_base_delay_s,
        "retry_max_delay_s": retry_max_delay_s,
        "thinking_budgets": thinking_budgets,
        "reasoning_models": reasoning_models,
        "include_encrypted_reasoning": include_encrypted_reasoning,
    }


def _match_protocol_override(
    model: str, overrides: dict[str, Any] | None
) -> ProviderProtocol | None:
    if not isinstance(overrides, dict) or not overrides:
        return None
    low = (model or "").strip().lower()
    if not low:
        return None
    bare = low.rsplit("/", 1)[-1] if "/" in low else low

    # Exact match first
    for key, val in overrides.items():
        if not isinstance(key, str) or not isinstance(val, str):
            continue
        proto = val.strip()
        if proto not in _VALID_PROTOCOLS:
            continue
        klow = key.strip().lower()
        if klow in (low, bare):
            return proto  # type: ignore[return-value]

    # Longest prefix or glob match
    best_proto: ProviderProtocol | None = None
    best_len = -1
    for key, val in overrides.items():
        if not isinstance(key, str) or not isinstance(val, str):
            continue
        proto = val.strip()
        if proto not in _VALID_PROTOCOLS:
            continue
        klow = key.strip().lower()
        if not klow:
            continue
        matched = False
        if any(ch in klow for ch in "*?["):
            matched = fnmatch.fnmatchcase(low, klow) or fnmatch.fnmatchcase(bare, klow)
        else:
            matched = low.startswith(klow) or bare.startswith(klow)
        if matched and len(klow) > best_len:
            best_len = len(klow)
            best_proto = proto  # type: ignore[assignment]
    return best_proto


class ProviderTransport(Protocol):
    """Protocol implemented by all 4 native wire-protocol transports."""

    async def complete(self, req: ProviderRequest) -> ProviderResponse: ...
    def complete_sync(self, req: ProviderRequest) -> ProviderResponse: ...


def infer_protocol(
    model: str,
    explicit: ProviderProtocol | None = None,
    *,
    protocol_overrides: dict[str, Any] | None = None,
) -> ProviderProtocol:
    """Infer wire protocol from model name when not explicitly overridden."""
    if explicit:
        return explicit
    overrides = protocol_overrides
    if overrides is None:
        cfg = _cached_load_config()
        raw_ov = cfg.get("protocol_overrides")
        if isinstance(raw_ov, dict):
            overrides = raw_ov
    matched = _match_protocol_override(model, overrides)
    if matched is not None:
        return matched
    low = (model or "").lower()
    if "claude" in low or "anthropic" in low:
        return "anthropic_messages"
    if "gemini" in low or "google/" in low:
        return "gemini"
    if any(tok in low for tok in ("deepseek", "qwen", "kimi", "glm", "llama", "mistral")):
        return "openai_chat"
    if low.startswith(("gpt-5", "o1", "o3", "o4", "codex")):
        return "openai_responses"
    return "openai_chat"


def _default_base_for(proto: ProviderProtocol, model: str, env: os._Environ[str]) -> str:
    if proto == "anthropic_messages":
        return env.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com"
    if proto == "gemini":
        return env.get("GEMINI_API_BASE") or "https://generativelanguage.googleapis.com/v1beta"
    low = (model or "").lower()
    if "deepseek" in low and not env.get("OPENAI_BASE_URL"):
        return "https://api.deepseek.com/v1"
    if "openrouter" in low and not env.get("OPENAI_BASE_URL"):
        return "https://openrouter.ai/api/v1"
    return env.get("OPENAI_BASE_URL") or env.get("OPENAI_API_BASE") or "https://api.openai.com/v1"


def _resolve_gateway_model_route(
    model: str,
    *,
    provider: str | None,
    base: str,
    protocol_overrides: dict[str, Any] | None,
) -> tuple[ProviderProtocol | None, str | None]:
    """Resolve provider-scoped per-model protocol and base URL (cache first, OpenCode fallback)."""
    from .pricing import resolve_model_route

    cached_proto, cached_base = resolve_model_route(model, provider=provider)
    if cached_proto is not None or cached_base is not None:
        return cached_proto, cached_base

    clean_base = (base or "").strip().rstrip("/")
    low_base = clean_base.lower()
    if low_base.endswith(
        (
            "opencode.ai/inference/go/v1",
            "opencode.ai/inference/go",
            "opencode.ai/inference/v1",
            "opencode.ai/inference",
        )
    ):
        root = clean_base[:-3] if low_base.endswith("/v1") else clean_base
        inferred = infer_protocol(model, protocol_overrides=protocol_overrides)
        if inferred == "anthropic_messages":
            return inferred, f"{root}/anthropic/v1"
        if inferred == "gemini":
            return inferred, f"{root}/google/v1beta"
        return inferred, f"{root}/openai/v1"
    return None, None


def _disabled_providers(cfg: dict[str, Any]) -> set[str]:
    raw = cfg.get("disabled_providers")
    if not isinstance(raw, list):
        return set()
    return {str(item).strip() for item in raw if isinstance(item, str) and item.strip()}


def _entry_is_usable(
    name: str,
    entry: dict[str, Any],
    creds: dict[str, str],
) -> bool:
    if creds.get(name) or (isinstance(entry.get("api_key"), str) and entry["api_key"]):
        return True
    preset = PROVIDER_PRESETS.get(name)
    env = os.environ
    if entry.get("api_key_env") and env.get(str(entry["api_key_env"])):
        return True
    if preset and any(env.get(v) for v in preset.env_vars):
        return True
    base = str(entry.get("api_base") or (preset.api_base if preset else "") or "")
    is_local = base.startswith(("http://127.0.0.1", "http://localhost", "http://0.0.0.0"))
    return (
        entry.get("requires_key") is False
        or entry.get("billing_mode") == "self_hosted"
        or (preset is not None and not preset.requires_key)
        or (preset is None and bool(entry.get("api_base")))
        or is_local
    )


def _first_enabled_configured_provider(
    toml_providers: dict[str, Any],
    creds: dict[str, str],
    disabled_set: set[str],
) -> str | None:
    for name, entry in toml_providers.items():
        if name in disabled_set or not isinstance(entry, dict):
            continue
        if _entry_is_usable(name, entry, creds):
            return name
    for name, val in creds.items():
        if val and name not in disabled_set and name in PROVIDER_PRESETS:
            return name
    return None


def resolve_thread_defaults(
    *,
    provider: str | None = None,
    model: str | None = None,
    provider_protocol: ProviderProtocol | None = None,
    profile: str | None = None,
    billing_mode: str | None = None,
    workspace_root: str | None = None,
) -> dict[str, Any]:
    """Compute initial Thread provider/model/profile/billing defaults from config.toml."""
    cfg = _cached_load_config(workspace_root)
    creds = _cached_load_credentials()
    disabled_set = _disabled_providers(cfg)
    toml_providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    raw_default = (
        cfg.get("default_provider") if isinstance(cfg.get("default_provider"), str) else None
    )
    default_provider = raw_default if (raw_default and raw_default not in disabled_set) else None

    active_provider = provider.strip() if isinstance(provider, str) and provider.strip() else None
    if active_provider is None and model and "/" in model:
        prefix, _ = model.split("/", 1)
        if prefix not in disabled_set:
            if (prefix in toml_providers or prefix in creds) and not (
                default_provider == "openrouter" and prefix != "openrouter"
            ):
                active_provider = prefix
            elif default_provider is None and prefix in PROVIDER_PRESETS:
                active_provider = prefix
    if active_provider is None:
        active_provider = default_provider
    if active_provider is None and not (model or "").strip():
        active_provider = _first_enabled_configured_provider(toml_providers, creds, disabled_set)

    entry = (
        toml_providers.get(active_provider)
        if active_provider and isinstance(toml_providers.get(active_provider), dict)
        else {}
    )
    preset = PROVIDER_PRESETS.get(active_provider) if active_provider else None

    resolved_model = (
        (model or "").strip()
        or str(entry.get("default_model") or "").strip()
        or (preset.default_model if preset else "")
        or str(cfg.get("default_model") or "").strip()
        or "claude-sonnet-4-5"
    )
    proto_overrides = (
        cfg.get("protocol_overrides") if isinstance(cfg.get("protocol_overrides"), dict) else None
    )
    resolved_base = str(entry.get("api_base") or "") or (preset.api_base if preset else "")
    route_proto: ProviderProtocol | None = None
    if provider_protocol is None:
        route_proto, _ = _resolve_gateway_model_route(
            resolved_model,
            provider=active_provider,
            base=resolved_base,
            protocol_overrides=proto_overrides,
        )
    resolved_proto = (
        provider_protocol
        or route_proto
        or entry.get("protocol")
        or (preset.protocol if preset else None)
        or infer_protocol(resolved_model, protocol_overrides=proto_overrides)
    )
    resolved_profile = (
        profile
        or entry.get("profile")
        or cfg.get("profile")
        or (preset.profile if preset else None)
        or "frontier-cloud"
    )
    resolved_billing = (
        billing_mode
        or entry.get("billing_mode")
        or cfg.get("billing_mode")
        or (preset.billing_mode if preset else None)
        or "pay_as_you_go"
    )
    return {
        "provider": active_provider,
        "model": resolved_model,
        "provider_protocol": resolved_proto,
        "profile": resolved_profile,
        "billing_mode": resolved_billing,
    }


def resolve_provider_config(
    *,
    model: str = "",
    protocol: ProviderProtocol | None = None,
    api_key: str | None = None,
    api_base: str | None = None,
    provider: str | None = None,
    workspace_root: str | None = None,
) -> ProviderConfig | None:
    """Resolve active API credentials and endpoint from args, config.toml, credentials.json, or env.

    Precedence:
      1. Explicit ``api_key`` / ``api_base`` arguments
      2. Named ``provider`` (or ``<provider>/<model>`` prefix, or ``default_provider`` in
         ``config.toml``): reads ``~/.tobi/config.toml`` + ``<workspace>/.tobi/config.toml``
         and ``~/.tobi/credentials.json``
      3. Credential-only preset match in ``~/.tobi/credentials.json``
      4. Environment variables (``TOBI_API_KEY``, ``ANTHROPIC_API_KEY``, ``OPENAI_API_KEY``, etc.)
      5. ``None`` when unconfigured (enabling deterministic offline Echo fallback in tests)
    """
    env = os.environ
    cfg = _cached_load_config(workspace_root)
    creds = _cached_load_credentials()
    disabled_set = _disabled_providers(cfg)
    toml_providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    raw_default = (
        cfg.get("default_provider") if isinstance(cfg.get("default_provider"), str) else None
    )
    default_provider = raw_default if (raw_default and raw_default not in disabled_set) else None

    wire_model = (model or "").strip()
    active_provider = provider.strip() if isinstance(provider, str) and provider.strip() else None

    if active_provider is None and "/" in wire_model:
        prefix, rest = wire_model.split("/", 1)
        if (
            prefix not in disabled_set
            and not (default_provider == "openrouter" and prefix != "openrouter")
            and (
                prefix in toml_providers
                or prefix in creds
                or (default_provider is None and prefix in PROVIDER_PRESETS)
            )
        ):
            active_provider = prefix
            wire_model = rest
    elif active_provider and wire_model.startswith(f"{active_provider}/"):
        wire_model = wire_model[len(active_provider) + 1 :]

    if active_provider is None:
        active_provider = default_provider
    if active_provider is None and not wire_model:
        active_provider = _first_enabled_configured_provider(toml_providers, creds, disabled_set)

    proto_overrides = (
        cfg.get("protocol_overrides") if isinstance(cfg.get("protocol_overrides"), dict) else None
    )

    def _resolve_named_provider(provider_name: str, model_name: str) -> ProviderConfig | None:
        entry = (
            toml_providers.get(provider_name)
            if isinstance(toml_providers.get(provider_name), dict)
            else {}
        )
        preset = PROVIDER_PRESETS.get(provider_name)
        resolved_model = (
            model_name
            or str(entry.get("default_model") or "").strip()
            or (preset.default_model if preset else "")
            or str(cfg.get("default_model") or "").strip()
        )
        resolved_proto: ProviderProtocol = (
            protocol
            or entry.get("protocol")
            or (preset.protocol if preset else None)
            or infer_protocol(resolved_model, protocol_overrides=proto_overrides)
        )
        resolved_base = (
            api_base
            or env.get("TOBI_API_BASE")
            or str(entry.get("api_base") or "")
            or (
                preset.api_base
                if preset
                else _default_base_for(resolved_proto, resolved_model, env)
            )
        )
        route_proto, route_base = _resolve_gateway_model_route(
            resolved_model,
            provider=provider_name,
            base=resolved_base,
            protocol_overrides=proto_overrides,
        )
        if protocol is None and route_proto is not None:
            resolved_proto = route_proto
        if api_base is None and not env.get("TOBI_API_BASE") and route_base is not None:
            resolved_base = route_base
        resolved_key = (
            api_key
            or env.get("TOBI_API_KEY")
            or creds.get(provider_name, "")
            or str(entry.get("api_key") or "")
        )
        if not resolved_key:
            env_candidates: list[str] = []
            if entry.get("api_key_env"):
                env_candidates.append(str(entry["api_key_env"]))
            if preset:
                env_candidates.extend(preset.env_vars)
            for var in env_candidates:
                if env.get(var):
                    resolved_key = env[var]
                    break

        is_local = resolved_base.startswith(
            ("http://127.0.0.1", "http://localhost", "http://0.0.0.0")
        )
        key_optional = (
            (entry.get("requires_key") is False)
            or (entry.get("billing_mode") == "self_hosted")
            or (preset is not None and not preset.requires_key)
            or (preset is None and bool(entry.get("api_base")))
            or is_local
        )
        has_named_explicit_base = bool(
            api_base
            or env.get("TOBI_API_BASE")
            or (provider_name in toml_providers and entry.get("api_base") and key_optional)
        )
        if not resolved_key and not has_named_explicit_base:
            return None
        overrides = _extract_transport_overrides(cfg, entry)
        return ProviderConfig(
            protocol=resolved_proto,
            model=resolved_model,
            api_key=resolved_key,
            api_base=resolved_base.rstrip("/"),
            provider=provider_name,
            **overrides,
        )

    # Path A: Named or default provider entry (config.toml / credentials.json / preset)
    if active_provider:
        return _resolve_named_provider(active_provider, wire_model)

    # Path B: Credential-only preset or environment variable resolution
    proto = infer_protocol(wire_model, protocol, protocol_overrides=proto_overrides)
    key = api_key or env.get("TOBI_API_KEY") or ""
    base = api_base or env.get("TOBI_API_BASE") or ""
    low = wire_model.lower()
    enabled_creds = {k: v for k, v in creds.items() if k not in disabled_set}

    if not key:
        if proto == "anthropic_messages":
            key = enabled_creds.get("anthropic") or env.get("ANTHROPIC_API_KEY") or ""
        elif proto == "gemini":
            key = (
                enabled_creds.get("gemini")
                or env.get("GEMINI_API_KEY")
                or env.get("GOOGLE_API_KEY")
                or ""
            )
        else:
            if "deepseek" in low:
                key = (
                    enabled_creds.get("deepseek")
                    or env.get("DEEPSEEK_API_KEY")
                    or env.get("OPENAI_API_KEY")
                    or ""
                )
            elif "openrouter" in low:
                key = (
                    enabled_creds.get("openrouter")
                    or env.get("OPENROUTER_API_KEY")
                    or env.get("OPENAI_API_KEY")
                    or ""
                )
            else:
                key = (
                    enabled_creds.get("openai")
                    or env.get("OPENAI_API_KEY")
                    or enabled_creds.get("deepseek")
                    or env.get("DEEPSEEK_API_KEY")
                    or enabled_creds.get("openrouter")
                    or env.get("OPENROUTER_API_KEY")
                    or ""
                )

    if not base:
        base = _default_base_for(proto, wire_model, env)

    has_explicit_base = bool(
        api_base
        or env.get("TOBI_API_BASE")
        or env.get("OPENAI_BASE_URL")
        or env.get("OPENAI_API_BASE")
        or env.get("ANTHROPIC_BASE_URL")
        or env.get("GEMINI_API_BASE")
    )
    if not key and not has_explicit_base:
        fallback_provider = _first_enabled_configured_provider(toml_providers, creds, disabled_set)
        if fallback_provider:
            return _resolve_named_provider(fallback_provider, wire_model)
        return None
    overrides = _extract_transport_overrides(cfg)
    return ProviderConfig(
        protocol=proto,
        model=wire_model,
        api_key=key,
        api_base=base.rstrip("/"),
        **overrides,
    )


__all__ = [
    "ProviderConfig",
    "ProviderError",
    "ProviderRequest",
    "ProviderResponse",
    "ProviderTransport",
    "ToolCallRequest",
    "apply_extra_headers",
    "apply_protocol_payload_options",
    "apply_provider_session_headers",
    "infer_protocol",
    "parse_tool_arguments",
    "resolve_endpoint_url",
    "resolve_provider_config",
    "resolve_thread_defaults",
]
