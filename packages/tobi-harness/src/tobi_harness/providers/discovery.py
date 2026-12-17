"""Live model discovery (`GET /models`) across all 4 native protocols."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from tobi_core.types import ProviderProtocol

from .retry import open_http_request

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

_MTOK = 1_000_000.0
_API_KIND_TO_PROTOCOL: dict[str, ProviderProtocol] = {
    "responses": "openai_responses",
    "chat-completions": "openai_chat",
    "messages": "anthropic_messages",
    "generate-content": "gemini",
}
_API_KIND_PRIORITY: tuple[str, ...] = (
    "responses",
    "messages",
    "generate-content",
    "chat-completions",
)
_CHAT_MODEL_TYPES = frozenset({"chat", "completion", "responses", "text"})


@dataclass(frozen=True)
class DiscoveredModel:
    """Model metadata discovered from a provider's live ``/models`` endpoint."""

    id: str
    name: str | None = None
    context_window: int | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None
    pricing: dict[str, float] | None = None
    capabilities: dict[str, Any] | None = None
    protocol: ProviderProtocol | None = None
    api_base: str | None = None


def _to_pos_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        num = int(float(val))
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if num >= 0.0 else None


def _extract_inline_pricing(item: dict[str, Any]) -> dict[str, float] | None:
    """Extract USD/MTok rates from OpenRouter or OpenCode Inference inline model pricing."""
    raw = item.get("pricing")
    if isinstance(raw, dict):
        prompt_tok = _to_float(raw.get("prompt"))
        comp_tok = _to_float(raw.get("completion"))
        if prompt_tok is not None or comp_tok is not None:
            p_uncached = round((prompt_tok or 0.0) * _MTOK, 6)
            p_output = round((comp_tok or 0.0) * _MTOK, 6)
            if p_uncached > 0.0 or p_output > 0.0:
                cache_read_tok = _to_float(raw.get("input_cache_read"))
                cache_write_tok = _to_float(raw.get("input_cache_write"))
                p_cached = (
                    round(cache_read_tok * _MTOK, 6)
                    if cache_read_tok is not None
                    else round(p_uncached * 0.1, 6)
                )
                p_cache_write = (
                    round(cache_write_tok * _MTOK, 6) if cache_write_tok is not None else p_uncached
                )
                return {
                    "p_cached": p_cached,
                    "p_uncached": p_uncached,
                    "p_cache_write": p_cache_write,
                    "p_output": p_output,
                    "cache_ttl_s": 300.0,
                }

    cost = item.get("cost")
    text_cost = cost.get("text") if isinstance(cost, dict) else None
    if isinstance(text_cost, dict):
        inp = text_cost.get("input") if isinstance(text_cost.get("input"), dict) else {}
        out = text_cost.get("output") if isinstance(text_cost.get("output"), dict) else {}
        in_price = _to_float(inp.get("price"))
        out_price = _to_float(out.get("price"))
        if in_price is not None or out_price is not None:
            p_uncached = round(in_price or 0.0, 6)
            p_output = round(out_price or 0.0, 6)
            if p_uncached > 0.0 or p_output > 0.0:
                cache_tbl = inp.get("cache") if isinstance(inp.get("cache"), dict) else {}
                c_read = _to_float(cache_tbl.get("read"))
                c_write = _to_float(cache_tbl.get("write"))
                p_cached = round(c_read, 6) if c_read is not None else round(p_uncached * 0.1, 6)
                p_cache_write = round(c_write, 6) if c_write is not None else p_uncached
                return {
                    "p_cached": p_cached,
                    "p_uncached": p_uncached,
                    "p_cache_write": p_cache_write,
                    "p_output": p_output,
                    "cache_ttl_s": 300.0,
                }
    return None


def _extract_model_route(item: dict[str, Any]) -> tuple[ProviderProtocol | None, str | None]:
    """Extract per-model ``(protocol, base_url)`` from OpenCode Inference ``api`` blocks."""
    api = item.get("api")
    if not isinstance(api, dict) or not api:
        return None, None
    rec = str(item.get("recommended_api") or "").strip().lower()
    candidates: list[str] = []
    if rec:
        candidates.append(rec)
    candidates.extend(_API_KIND_PRIORITY)
    seen: set[str] = set()
    for kind in candidates:
        if kind in seen or kind not in _API_KIND_TO_PROTOCOL:
            continue
        seen.add(kind)
        entry = api.get(kind)
        if not isinstance(entry, dict):
            continue
        raw_base = entry.get("base_url")
        base_url = str(raw_base or "").strip().rstrip("/") or None
        return _API_KIND_TO_PROTOCOL[kind], base_url
    return None, None


def _first_pos_int(mapping: Any, keys: tuple[str, ...]) -> int | None:
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        parsed = _to_pos_int(mapping.get(key))
        if parsed is not None:
            return parsed
    return None


def _extract_context_window(item: dict[str, Any]) -> int | None:
    top_val = _first_pos_int(
        item,
        (
            "context_length",
            "context_window",
            "max_model_len",
            "max_context_length",
            "max_context_tokens",
            "inputTokenLimit",
        ),
    )
    if top_val is not None:
        return top_val
    for nested_key, sub_keys in (
        ("top_provider", ("context_length",)),
        ("limits", ("context", "context_length", "context_window")),
        ("limit", ("context", "context_length", "context_window")),
    ):
        val = _first_pos_int(item.get(nested_key), sub_keys)
        if val is not None:
            return val
    return None


def _extract_max_input_tokens(item: dict[str, Any]) -> int | None:
    top_val = _first_pos_int(
        item,
        ("max_input_tokens", "input_token_limit", "inputTokenLimit", "max_prompt_tokens"),
    )
    if top_val is not None:
        return top_val
    for nested_key in ("limits", "limit"):
        val = _first_pos_int(item.get(nested_key), ("input", "max_input"))
        if val is not None:
            return val
    return None


def _extract_max_output_tokens(item: dict[str, Any]) -> int | None:
    top_val = _first_pos_int(
        item,
        (
            "max_output_tokens",
            "max_completion_tokens",
            "output_token_limit",
            "outputTokenLimit",
        ),
    )
    if top_val is not None:
        return top_val
    for nested_key, sub_keys in (
        ("top_provider", ("max_completion_tokens", "max_output_tokens")),
        ("limits", ("output", "max_output")),
        ("limit", ("output", "max_output")),
    ):
        val = _first_pos_int(item.get(nested_key), sub_keys)
        if val is not None:
            return val
    return None


def _as_bool_opt(val: Any) -> bool | None:
    return val if isinstance(val, bool) else None


def _extract_inline_capabilities(
    protocol: ProviderProtocol,
    item: dict[str, Any],
    model_id: str,
) -> dict[str, Any] | None:
    """Extract normalized ``{types, capabilities, modalities}`` when metadata exists."""
    arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else None
    raw_params = item.get("supported_parameters")
    params: set[str] | None = (
        {str(p).strip().lower() for p in raw_params if isinstance(p, str)}
        if isinstance(raw_params, list)
        else None
    )
    direct_caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else None
    top_modalities = item.get("modalities") if isinstance(item.get("modalities"), dict) else None
    mode = str(item.get("mode") or "").strip().lower()

    has_top_flags = any(
        isinstance(item.get(k), bool)
        for k in (
            "supports_vision",
            "supports_reasoning",
            "supports_function_calling",
            "supports_tool_choice",
            "supports_audio_input",
            "supports_video_input",
            "reasoning",
            "tool_call",
        )
    )
    has_arch = bool(
        arch
        and (
            isinstance(arch.get("input_modalities"), list)
            or isinstance(arch.get("output_modalities"), list)
            or isinstance(arch.get("modality"), str)
        )
    )
    has_top_modalities = bool(
        top_modalities
        and (
            isinstance(top_modalities.get("input"), list)
            or isinstance(top_modalities.get("output"), list)
        )
    )
    if not (
        has_arch or has_top_modalities or params is not None or direct_caps or has_top_flags or mode
    ):
        return None

    low_id = model_id.lower()
    in_mods: set[str] = set()
    if arch and isinstance(arch.get("input_modalities"), list):
        in_mods = {str(m).strip().lower() for m in arch["input_modalities"] if isinstance(m, str)}
    elif arch and isinstance(arch.get("modality"), str):
        in_side = arch["modality"].split("->", 1)[0].lower()
        for tok in ("text", "image", "audio", "video"):
            if tok in in_side:
                in_mods.add(tok)
    elif top_modalities and isinstance(top_modalities.get("input"), list):
        for raw_mod in top_modalities["input"]:
            if not isinstance(raw_mod, str):
                continue
            m = raw_mod.strip().lower()
            if m in ("text", "image", "audio", "video"):
                in_mods.add(m)
            elif m.startswith("image/"):
                in_mods.add("image")
            elif m.startswith("audio/"):
                in_mods.add("audio")
            elif m.startswith("video/"):
                in_mods.add("video")

    out_mods: set[str] = set()
    if arch and isinstance(arch.get("output_modalities"), list):
        out_mods = {str(m).strip().lower() for m in arch["output_modalities"] if isinstance(m, str)}
    elif top_modalities and isinstance(top_modalities.get("output"), list):
        out_mods = {str(m).strip().lower() for m in top_modalities["output"] if isinstance(m, str)}

    is_embed = (
        mode == "embedding"
        or "embedding" in out_mods
        or any(tok in low_id for tok in ("embed", "bge-", "text-embedding"))
    )
    is_rerank = mode == "rerank" or "rerank" in low_id
    is_text = (
        (not is_embed and not is_rerank)
        or ("text" in out_mods)
        or mode in ("chat", "completion", "responses")
    )

    reasoning = _as_bool_opt(item.get("supports_reasoning"))
    if reasoning is None:
        reasoning = _as_bool_opt(item.get("reasoning"))
    if reasoning is None and direct_caps is not None:
        rcap = direct_caps.get("reasoning")
        reasoning = (
            _as_bool_opt(rcap.get("supported")) if isinstance(rcap, dict) else _as_bool_opt(rcap)
        )
    if reasoning is None and params is not None:
        reasoning = bool(params & {"reasoning", "include_reasoning"})

    tools = _as_bool_opt(item.get("supports_function_calling"))
    if tools is None:
        tools = _as_bool_opt(item.get("supports_tool_choice"))
    if tools is None:
        tools = _as_bool_opt(item.get("tool_call"))
    if tools is None and direct_caps is not None:
        tcap = direct_caps.get("tools")
        tools = (
            _as_bool_opt(tcap.get("supported")) if isinstance(tcap, dict) else _as_bool_opt(tcap)
        )
    if tools is None and params is not None:
        tools = bool(params & {"tools", "tool_choice"})
    if tools is None:
        tools = bool(is_text)

    vision = _as_bool_opt(item.get("supports_vision"))
    if vision is None and direct_caps is not None:
        vision = _as_bool_opt(direct_caps.get("vision"))
    if vision is None and in_mods:
        vision = "image" in in_mods

    audio = _as_bool_opt(item.get("supports_audio_input"))
    if audio is None and direct_caps is not None:
        audio = _as_bool_opt(direct_caps.get("audio"))
    if audio is None and in_mods:
        audio = "audio" in in_mods

    video = _as_bool_opt(item.get("supports_video_input"))
    if video is None and direct_caps is not None:
        video = _as_bool_opt(direct_caps.get("video"))
    if video is None and in_mods:
        video = "video" in in_mods

    _ = protocol
    return {
        "types": {
            "text": bool(is_text),
            "embedding": bool(is_embed),
            "rerank": bool(is_rerank),
        },
        "capabilities": {
            "reasoning": bool(reasoning) if reasoning is not None else False,
            "tools": bool(tools),
        },
        "modalities": {
            "vision": bool(vision) if vision is not None else False,
            "audio": bool(audio) if audio is not None else False,
            "video": bool(video) if video is not None else False,
        },
    }


def parse_models_response(protocol: ProviderProtocol, payload: Any) -> list[DiscoveredModel]:
    """Parse provider ``/models`` JSON payload into deduplicated :class:`DiscoveredModel`s."""
    items: list[Any]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        if protocol == "gemini" and isinstance(payload.get("models"), list):
            items = payload["models"]
        elif isinstance(payload.get("data"), list):
            items = payload["data"]
        elif isinstance(payload.get("models"), list):
            items = payload["models"]
        else:
            items = []
    else:
        return []

    seen: set[str] = set()
    out: list[DiscoveredModel] = []
    for raw in items:
        if isinstance(raw, str):
            mid = raw.strip()
            if mid and mid not in seen:
                seen.add(mid)
                out.append(DiscoveredModel(id=mid))
            continue
        if not isinstance(raw, dict):
            continue

        if isinstance(raw.get("api"), dict) and isinstance(raw.get("type"), str):
            raw_type = raw["type"].strip().lower()
            if raw_type and raw_type not in _CHAT_MODEL_TYPES:
                continue

        if protocol == "gemini":
            methods = raw.get("supportedGenerationMethods")
            if isinstance(methods, list) and "generateContent" not in methods:
                continue
            mid = str(raw.get("name") or raw.get("id") or "").strip()
            if mid.startswith("models/"):
                mid = mid[len("models/") :]
            display = str(raw.get("displayName") or "").strip() or None
        else:
            mid = str(raw.get("id") or raw.get("name") or "").strip()
            display = str(raw.get("display_name") or raw.get("name") or "").strip() or None

        if not mid or mid in seen:
            continue
        seen.add(mid)
        if display == mid:
            display = None
        route_proto, route_base = _extract_model_route(raw)
        out.append(
            DiscoveredModel(
                id=mid,
                name=display,
                context_window=_extract_context_window(raw),
                max_input_tokens=_extract_max_input_tokens(raw),
                max_output_tokens=_extract_max_output_tokens(raw),
                pricing=_extract_inline_pricing(raw),
                capabilities=_extract_inline_capabilities(protocol, raw, mid),
                protocol=route_proto,
                api_base=route_base,
            )
        )
    return out


def _candidate_model_urls(protocol: ProviderProtocol, api_base: str) -> list[str]:
    base = (api_base or "").strip().rstrip("/")
    if not base:
        return []
    if protocol == "anthropic_messages":
        return [f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"]
    if protocol == "gemini":
        return [f"{base}/models"]
    parsed = urllib.parse.urlparse(base)
    if not parsed.path or parsed.path == "/":
        return [f"{base}/v1/models", f"{base}/models"]
    low_base = base.lower()
    if low_base.endswith(("opencode.ai/inference", "opencode.ai/inference/go")):
        return [f"{base}/v1/models", f"{base}/models"]
    return [f"{base}/models"]


def fetch_provider_models(
    *,
    protocol: ProviderProtocol,
    api_base: str,
    api_key: str = "",
    timeout_s: float = 8.0,
) -> tuple[list[DiscoveredModel], str | None]:
    """Fetch available models from a provider endpoint via pooled ``httpx`` (or ``urllib`` fallback).

    Never raises; returns ``(models, None)`` or ``([], error_message)``.
    """
    urls = _candidate_model_urls(protocol, api_base)
    if not urls:
        return [], "missing api_base"

    headers: dict[str, str] = {"Accept": "application/json", "User-Agent": "tobi-harness/0.1"}
    if protocol == "anthropic_messages":
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            headers["x-api-key"] = api_key
    elif protocol != "gemini" and api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    last_err: str | None = None
    for url in urls:
        req_url = url
        if protocol == "gemini" and api_key:
            sep = "&" if "?" in req_url else "?"
            req_url = f"{req_url}{sep}key={urllib.parse.quote(api_key)}"
        req = urllib.request.Request(req_url, headers=headers, method="GET")
        try:
            with open_http_request(req, timeout_s=timeout_s) as resp:
                raw_bytes = resp.read()
            payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            models = parse_models_response(protocol, payload)
            return models, None
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}: {exc.reason}"
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_err = str(exc)
        except Exception as exc:  # noqa: BLE001
            if httpx is not None and isinstance(exc, httpx.HTTPStatusError):
                last_err = f"HTTP {exc.response.status_code}: {exc.response.reason_phrase}"
            elif httpx is not None and isinstance(exc, httpx.HTTPError):
                last_err = str(exc)
            else:
                raise
    return [], last_err or "unable to fetch models"


__all__ = [
    "DiscoveredModel",
    "fetch_provider_models",
    "parse_models_response",
]
