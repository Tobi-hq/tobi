"""Model pricing catalog fetch, local cache, and TOML override management."""

from __future__ import annotations

import gzip
import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from tobi_core.cost import PricingResolver, normalize_model_name
from tobi_core.types import BillingMode, CloudCostRates, PricingSource, ProviderProtocol

from ..paths import config_path, pricing_cache_path
from .discovery import DiscoveredModel, parse_models_response
from .retry import open_http_request
from .store import _VALID_PROTOCOLS, dumps_toml, load_config, read_toml_file

try:
    import httpx

    _HTTPX_ERR_TYPES: tuple[type[BaseException], ...] = (httpx.HTTPError,)
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]
    _HTTPX_ERR_TYPES = ()

_PRICING_FETCH_ERRORS: tuple[type[BaseException], ...] = (
    urllib.error.URLError,
    urllib.error.HTTPError,
    TimeoutError,
    OSError,
    ValueError,
    EOFError,
    *_HTTPX_ERR_TYPES,
)

LITELLM_PRICING_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
MODELS_DEV_URL = "https://models.dev/api.json"

_CAP_SOURCE_RANK: dict[str, int] = {
    "remote_cache": 0,
    "litellm": 1,
    "openrouter": 2,
    "models_dev": 3,
    "provider_models": 4,
}

_MTOK = 1_000_000.0
_FLOAT_RATE_KEYS = frozenset(
    {
        "p_cached",
        "p_uncached",
        "p_cache_write",
        "p_output",
        "cache_ttl_s",
        "long_context_multiplier",
    }
)


_MMDD_RE = re.compile(r"-\d{4}$")
_VARIANT_SUFFIX_RE = re.compile(r":(free|batch|tee|nitro|extended)$")


def _normalize_capabilities_spec(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    types_raw = raw.get("types")
    caps_raw = raw.get("capabilities")
    mods_raw = raw.get("modalities")
    if not any(isinstance(d, dict) for d in (types_raw, caps_raw, mods_raw)):
        return None
    t = types_raw if isinstance(types_raw, dict) else {}
    c = caps_raw if isinstance(caps_raw, dict) else {}
    m = mods_raw if isinstance(mods_raw, dict) else {}
    is_embed = bool(t.get("embedding", False))
    is_rerank = bool(t.get("rerank", False))
    is_text = bool(t.get("text", not is_embed and not is_rerank))
    return {
        "types": {
            "text": is_text,
            "embedding": is_embed,
            "rerank": is_rerank,
        },
        "capabilities": {
            "reasoning": bool(c.get("reasoning", False)),
            "tools": bool(c.get("tools", is_text)),
        },
        "modalities": {
            "vision": bool(m.get("vision", False)),
            "audio": bool(m.get("audio", False)),
            "video": bool(m.get("video", False)),
        },
    }


def _apply_higher_rank_capabilities(target: dict[str, Any], incoming: dict[str, Any]) -> None:
    inc_spec = _normalize_capabilities_spec(incoming.get("capabilities_spec"))
    if inc_spec is None:
        return
    inc_src = str(incoming.get("capabilities_source") or "remote_cache")
    cur_spec = _normalize_capabilities_spec(target.get("capabilities_spec"))
    cur_src = str(target.get("capabilities_source") or "remote_cache")
    if cur_spec is None or _CAP_SOURCE_RANK.get(inc_src, 0) >= _CAP_SOURCE_RANK.get(cur_src, 0):
        target["capabilities_spec"] = inc_spec
        target["capabilities_source"] = inc_src


def _merge_catalog_entry(
    out: dict[str, dict[str, Any]],
    key: str,
    entry: dict[str, Any],
    *,
    prefer_new: bool = False,
) -> None:
    if not key or not entry:
        return
    existing = out.get(key)
    if existing is None:
        out[key] = dict(entry)
        return
    new_has_price = "p_uncached" in entry or "p_output" in entry
    old_has_price = "p_uncached" in existing or "p_output" in existing
    if new_has_price and (prefer_new or not old_has_price):
        merged = dict(existing)
        merged.update(entry)
        _apply_higher_rank_capabilities(merged, existing)
        _apply_higher_rank_capabilities(merged, entry)
        out[key] = merged
    else:
        merged = dict(entry)
        merged.update(existing)
        _apply_higher_rank_capabilities(merged, existing)
        _apply_higher_rank_capabilities(merged, entry)
        out[key] = merged


def _index_rate_aliases(out: dict[str, dict[str, Any]], raw_id: str, rates: dict[str, Any]) -> None:
    low_id = raw_id.strip().lower()
    is_free = low_id.endswith(":free")
    cleaned = _VARIANT_SUFFIX_RE.sub("", low_id)
    norm = normalize_model_name(cleaned)
    if not norm:
        return
    if is_free:
        # Never index $0 rates from :free variants, but retain limit + capability metadata if missing.
        meta_only = {
            k: rates[k]
            for k in (
                "context_window",
                "max_input_tokens",
                "max_output_tokens",
                "capabilities_spec",
                "capabilities_source",
            )
            if k in rates
        }
        if not meta_only:
            return
        _merge_catalog_entry(out, norm, meta_only, prefer_new=False)
        mmdd_stripped = _MMDD_RE.sub("", norm)
        if mmdd_stripped and mmdd_stripped != norm:
            _merge_catalog_entry(out, mmdd_stripped, meta_only, prefer_new=False)
        return
    _merge_catalog_entry(out, norm, rates, prefer_new=(cleaned == norm))
    mmdd_stripped = _MMDD_RE.sub("", norm)
    if mmdd_stripped and mmdd_stripped != norm:
        _merge_catalog_entry(out, mmdd_stripped, rates, prefer_new=False)


def _pos_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if num >= 0.0 else None


def _pos_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = int(val)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def parse_litellm_pricing(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Parse LiteLLM ``model_prices_and_context_window.json`` into USD/MTok & limits dicts."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out

    for model_key, entry in raw.items():
        if (
            not isinstance(model_key, str)
            or model_key == "sample_spec"
            or not isinstance(entry, dict)
        ):
            continue
        mode = str(entry.get("mode") or "").lower()
        if mode and mode not in ("chat", "completion", "responses"):
            continue
        rates: dict[str, Any] = {}
        in_tok = _pos_float(entry.get("input_cost_per_token"))
        out_tok = _pos_float(entry.get("output_cost_per_token"))
        if in_tok is not None or out_tok is not None:
            p_uncached = round((in_tok or 0.0) * _MTOK, 6)
            p_output = round((out_tok or 0.0) * _MTOK, 6)
            if p_uncached > 0.0 or p_output > 0.0:
                read_tok = _pos_float(entry.get("cache_read_input_token_cost"))
                write_tok = _pos_float(entry.get("cache_creation_input_token_cost"))
                p_cached = (
                    round(read_tok * _MTOK, 6)
                    if read_tok is not None
                    else round(p_uncached * 0.1, 6)
                )
                p_cache_write = round(write_tok * _MTOK, 6) if write_tok is not None else p_uncached
                rates.update(
                    {
                        "p_cached": p_cached,
                        "p_uncached": p_uncached,
                        "p_cache_write": p_cache_write,
                        "p_output": p_output,
                        "cache_ttl_s": 300.0,
                    }
                )
        max_in = _pos_int(entry.get("max_input_tokens"))
        max_out = _pos_int(entry.get("max_output_tokens"))
        ctx = max_in or _pos_int(entry.get("max_tokens"))
        if ctx and ctx >= 1024:
            rates["context_window"] = ctx
        if max_in and max_in >= 1024:
            rates["max_input_tokens"] = max_in
        if max_out and max_out >= 64:
            rates["max_output_tokens"] = max_out
        if any(
            isinstance(entry.get(k), bool)
            for k in (
                "supports_reasoning",
                "supports_function_calling",
                "supports_tool_choice",
                "supports_vision",
                "supports_audio_input",
                "supports_video_input",
            )
        ):
            low_k = model_key.lower()
            is_embed = "embed" in low_k
            is_rerank = "rerank" in low_k
            is_text = not is_embed and not is_rerank
            rates["capabilities_spec"] = {
                "types": {
                    "text": is_text,
                    "embedding": is_embed,
                    "rerank": is_rerank,
                },
                "capabilities": {
                    "reasoning": bool(entry.get("supports_reasoning", False)),
                    "tools": bool(
                        entry.get("supports_function_calling")
                        if isinstance(entry.get("supports_function_calling"), bool)
                        else entry.get("supports_tool_choice", is_text)
                    ),
                },
                "modalities": {
                    "vision": bool(entry.get("supports_vision", False)),
                    "audio": bool(entry.get("supports_audio_input", False)),
                    "video": bool(entry.get("supports_video_input", False)),
                },
            }
            rates["capabilities_source"] = "litellm"
        if rates:
            _index_rate_aliases(out, model_key, rates)
    return out


def parse_models_dev_catalog(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Parse ``https://models.dev/api.json`` into pricing, limits, and capability dicts."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out

    for prov_id, prov_entry in raw.items():
        if not isinstance(prov_id, str) or not isinstance(prov_entry, dict):
            continue
        models_tbl = prov_entry.get("models")
        if not isinstance(models_tbl, dict):
            continue
        for model_key, entry in models_tbl.items():
            if not isinstance(model_key, str) or not isinstance(entry, dict):
                continue
            mid = str(entry.get("id") or model_key).strip()
            if not mid:
                continue
            low_id = mid.lower()
            spec: dict[str, Any] = {}

            cost = entry.get("cost")
            if isinstance(cost, dict):
                p_in = _pos_float(cost.get("input"))
                p_out = _pos_float(cost.get("output"))
                if (p_in is not None and p_in > 0.0) or (p_out is not None and p_out > 0.0):
                    p_uncached = round(p_in or 0.0, 6)
                    p_output = round(p_out or 0.0, 6)
                    p_cr = _pos_float(cost.get("cache_read"))
                    p_cw = _pos_float(cost.get("cache_write"))
                    spec.update(
                        {
                            "p_cached": round(p_cr, 6)
                            if p_cr is not None
                            else round(p_uncached * 0.1, 6),
                            "p_uncached": p_uncached,
                            "p_cache_write": round(p_cw, 6) if p_cw is not None else p_uncached,
                            "p_output": p_output,
                            "cache_ttl_s": 300.0,
                        }
                    )

            limit = entry.get("limit")
            if isinstance(limit, dict):
                ctx = _pos_int(limit.get("context"))
                max_in = _pos_int(limit.get("input"))
                max_out = _pos_int(limit.get("output"))
                if ctx and ctx >= 1024:
                    spec["context_window"] = ctx
                elif max_in and max_in >= 1024:
                    spec["context_window"] = max_in
                if max_in and max_in >= 1024:
                    spec["max_input_tokens"] = max_in
                if max_out and max_out >= 64:
                    spec["max_output_tokens"] = max_out

            mods = entry.get("modalities")
            in_mods = (
                {str(x).strip().lower() for x in mods.get("input", []) if isinstance(x, str)}
                if isinstance(mods, dict) and isinstance(mods.get("input"), list)
                else set()
            )
            out_mods = (
                {str(x).strip().lower() for x in mods.get("output", []) if isinstance(x, str)}
                if isinstance(mods, dict) and isinstance(mods.get("output"), list)
                else set()
            )
            is_embed = "embedding" in out_mods or any(
                tok in low_id for tok in ("embed", "bge-", "text-embedding")
            )
            is_rerank = "rerank" in low_id
            is_text = (not is_embed and not is_rerank) or ("text" in out_mods)
            spec["capabilities_spec"] = {
                "types": {
                    "text": is_text,
                    "embedding": is_embed,
                    "rerank": is_rerank,
                },
                "capabilities": {
                    "reasoning": bool(entry.get("reasoning", False)),
                    "tools": bool(entry.get("tool_call", is_text)),
                },
                "modalities": {
                    "vision": "image" in in_mods,
                    "audio": "audio" in in_mods,
                    "video": "video" in in_mods,
                },
            }
            spec["capabilities_source"] = "models_dev"

            _index_rate_aliases(out, mid, spec)
            if prov_id and "/" not in mid:
                _index_rate_aliases(out, f"{prov_id}/{mid}", spec)
    return out


def parse_openrouter_pricing(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Parse OpenRouter ``/api/v1/models`` JSON into USD/MTok, limits & capability dicts."""
    out: dict[str, dict[str, Any]] = {}
    for m in parse_models_response("openai_chat", raw):
        is_free = m.id.lower().endswith(":free")
        entry: dict[str, Any] = {}
        if m.pricing and not is_free:
            entry.update(m.pricing)
        if m.context_window and m.context_window >= 1024:
            entry["context_window"] = int(m.context_window)
        if m.max_input_tokens and m.max_input_tokens >= 1024:
            entry["max_input_tokens"] = int(m.max_input_tokens)
        if m.max_output_tokens and m.max_output_tokens >= 64:
            entry["max_output_tokens"] = int(m.max_output_tokens)
        cap_spec = _normalize_capabilities_spec(getattr(m, "capabilities", None))
        if cap_spec is not None:
            entry["capabilities_spec"] = cap_spec
            entry["capabilities_source"] = "openrouter"
        if not entry:
            continue
        _index_rate_aliases(out, m.id, entry)
        if not is_free:
            cleaned_id = _VARIANT_SUFFIX_RE.sub("", m.id)
            if cleaned_id:
                _merge_catalog_entry(out, cleaned_id, entry, prefer_new=False)
    return out


def load_pricing_cache() -> dict[str, dict[str, Any]]:
    path = pricing_cache_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, dict)}


def merge_pricing_cache(entries: dict[str, dict[str, Any]]) -> Path:
    """Merge pricing, token-limit & capability entries into ``~/.tobi/pricing_cache.json``."""
    path = pricing_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_pricing_cache()
    for k, v in entries.items():
        if isinstance(k, str) and isinstance(v, dict):
            prev = current.get(k)
            if isinstance(prev, dict):
                merged = dict(prev)
                merged.update(v)
                _apply_higher_rank_capabilities(merged, prev)
                _apply_higher_rank_capabilities(merged, v)
                current[k] = merged
            else:
                current[k] = dict(v)
    path.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _fetch_json(url: str, timeout_s: float) -> Any:
    last_exc: Exception | None = None
    for attempt in range(2):
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "User-Agent": "tobi-harness/0.1",
            },
            method="GET",
        )
        try:
            with open_http_request(req, timeout_s=timeout_s) as resp:
                raw = resp.read()
                if raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8", errors="replace"))
        except TimeoutError as exc:
            last_exc = exc
            break
        except (urllib.error.URLError, OSError) as exc:
            last_exc = exc
            if isinstance(getattr(exc, "reason", None), TimeoutError) or attempt >= 1:
                break
        except Exception as exc:  # noqa: BLE001
            if httpx is not None and isinstance(exc, httpx.TimeoutException):
                last_exc = exc
                break
            if httpx is not None and isinstance(exc, httpx.HTTPError):
                last_exc = exc
                if attempt >= 1:
                    break
            else:
                raise
    assert last_exc is not None
    raise last_exc


def _load_pricing_settings(workspace_root: str | None = None) -> tuple[bool, dict[str, str]]:
    """Read ``[pricing].offline`` and ``[pricing.catalog_urls]`` from ``config.toml``."""
    cfg = load_config(workspace_root=workspace_root, scope="effective")
    raw_pricing = cfg.get("pricing")
    if not isinstance(raw_pricing, dict):
        return False, {}
    offline = raw_pricing.get("offline") is True
    raw_urls = raw_pricing.get("catalog_urls")
    urls: dict[str, str] = {}
    if isinstance(raw_urls, dict):
        for key in ("models_dev", "openrouter", "litellm"):
            if key in raw_urls:
                val = raw_urls[key]
                if isinstance(val, str):
                    urls[key] = val.strip()
                elif val is False or val is None:
                    urls[key] = ""
    return offline, urls


def refresh_pricing_cache(
    *,
    timeout_s: float = 8.0,
    workspace_root: str | None = None,
    offline: bool | None = None,
    catalog_urls: dict[str, str] | None = None,
) -> tuple[int, str | None]:
    """Fetch public model catalogs and merge into ``~/.tobi/pricing_cache.json``.

    Honors ``[pricing].offline = true`` and ``[pricing.catalog_urls]`` overrides
    from ``config.toml``. Fetches enabled catalogs concurrently (with gzip) so
    pricing, token limits, and model capabilities from all sources are cached
    together in a single fast round-trip, returning ``(total_entries, source_info)``.
    """
    cfg_offline, cfg_urls = _load_pricing_settings(workspace_root=workspace_root)
    is_offline = cfg_offline if offline is None else bool(offline)
    if is_offline:
        return 0, "offline (remote pricing fetch disabled)"

    effective_urls: dict[str, str] = {
        "models_dev": MODELS_DEV_URL,
        "openrouter": OPENROUTER_MODELS_URL,
        "litellm": LITELLM_PRICING_URL,
    }
    effective_urls.update(cfg_urls)
    if isinstance(catalog_urls, dict):
        for key in ("models_dev", "openrouter", "litellm"):
            if key in catalog_urls:
                val = catalog_urls[key]
                effective_urls[key] = val.strip() if isinstance(val, str) else ""

    all_specs = (
        ("models_dev", effective_urls["models_dev"], parse_models_dev_catalog),
        ("openrouter", effective_urls["openrouter"], parse_openrouter_pricing),
        ("litellm", effective_urls["litellm"], parse_litellm_pricing),
    )
    specs = tuple((label, url, parser) for label, url, parser in all_specs if url)
    if not specs:
        return 0, "no pricing catalog URLs configured"

    def _pull_one(
        label: str, url: str, parser: Any
    ) -> tuple[str, dict[str, dict[str, Any]] | None, str | None]:
        try:
            payload = _fetch_json(url, timeout_s)
            parsed = parser(payload)
            if parsed:
                return label, parsed, None
            return label, None, f"{label}: empty catalog"
        except _PRICING_FETCH_ERRORS as exc:
            return label, None, f"{label}: {exc}"

    results: dict[str, tuple[dict[str, dict[str, Any]] | None, str | None]] = {}
    pool = ThreadPoolExecutor(max_workers=len(specs))
    try:
        future_map = {
            pool.submit(_pull_one, label, url, parser): label for label, url, parser in specs
        }
        done, not_done = wait(future_map.keys(), timeout=timeout_s + 4.0)
        for fut in done:
            label = future_map[fut]
            try:
                _, parsed, err = fut.result()
                results[label] = (parsed, err)
            except Exception as exc:  # noqa: BLE001
                results[label] = (None, f"{label}: {exc}")
        for fut in not_done:
            label = future_map[fut]
            fut.cancel()
            results[label] = (None, f"{label}: timed out")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    merged: dict[str, dict[str, Any]] = {}
    sources: list[str] = []
    errors: list[str] = []
    # Merge pricing OpenRouter -> models_dev -> LiteLLM (canonical direct-API pricing wins),
    # while capabilities respect _CAP_SOURCE_RANK (models_dev > openrouter > litellm).
    for label in ("openrouter", "models_dev", "litellm"):
        parsed, err = results.get(label, (None, f"{label}: not run"))
        if parsed:
            for k, v in parsed.items():
                prev = merged.get(k)
                if prev is None:
                    merged[k] = dict(v)
                else:
                    combined = dict(prev)
                    combined.update(v)
                    _apply_higher_rank_capabilities(combined, prev)
                    _apply_higher_rank_capabilities(combined, v)
                    merged[k] = combined
            sources.append(f"{label}:{len(parsed)}")
        elif err:
            errors.append(err)

    if merged:
        merge_pricing_cache(merged)
        return len(merged), "+".join(sources)
    return 0, "; ".join(errors)


def _coerce_rate_dict(raw: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for k in _FLOAT_RATE_KEYS:
        val = _pos_float(raw.get(k))
        if val is not None:
            cleaned[k] = val
    thresh = raw.get("long_context_threshold")
    if isinstance(thresh, int) and not isinstance(thresh, bool) and thresh > 0:
        cleaned["long_context_threshold"] = thresh
    return cleaned


def load_pricing_overrides(workspace_root: str | None = None) -> dict[str, dict[str, Any]]:
    """Read ``[pricing.*]`` overrides from ``~/.tobi/config.toml`` + workspace config."""
    cfg = load_config(workspace_root=workspace_root, scope="effective")
    raw_pricing = cfg.get("pricing")
    if not isinstance(raw_pricing, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for model_key, entry in raw_pricing.items():
        if model_key == "catalog_urls":
            continue
        if isinstance(model_key, str) and isinstance(entry, dict):
            coerced = _coerce_rate_dict(entry)
            if "p_uncached" in coerced or "p_output" in coerced:
                out[model_key] = coerced
    return out


def save_pricing_override(
    model: str,
    *,
    p_uncached: float,
    p_cached: float,
    p_output: float,
    p_cache_write: float | None = None,
    cache_ttl_s: float = 300.0,
    scope: str = "user",
    workspace_root: str | None = None,
) -> dict[str, float]:
    """Persist ``[pricing."<model>"]`` overrides into ``config.toml``."""
    clean_model = (model or "").strip()
    if not clean_model:
        raise ValueError("model must not be empty")
    entry: dict[str, float] = {
        "p_cached": round(float(p_cached), 6),
        "p_uncached": round(float(p_uncached), 6),
        "p_cache_write": round(
            float(p_cache_write if p_cache_write is not None else p_uncached), 6
        ),
        "p_output": round(float(p_output), 6),
        "cache_ttl_s": round(float(cache_ttl_s), 2),
    }
    target = config_path(scope, workspace_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    cfg = read_toml_file(target)
    pricing_tbl = dict(cfg.get("pricing") or {})
    pricing_tbl[clean_model] = entry
    cfg["pricing"] = pricing_tbl
    target.write_text(dumps_toml(cfg), encoding="utf-8")
    return entry


def resolve_or_fetch_pricing(
    model: str,
    *,
    discovered_pricing: dict[str, float] | None = None,
    billing_mode: BillingMode = "pay_as_you_go",
    fetch_remote: bool = True,
    workspace_root: str | None = None,
) -> tuple[CloudCostRates, PricingSource, str | None]:
    """Resolve model pricing, fetching public catalogs automatically if needed."""
    if discovered_pricing and model:
        norm = normalize_model_name(model)
        seed: dict[str, dict[str, float]] = {model: discovered_pricing}
        if norm:
            seed[norm] = discovered_pricing
        merge_pricing_cache(seed)

    cache_path = pricing_cache_path()
    resolver = PricingResolver(
        user_overrides=load_pricing_overrides(workspace_root=workspace_root),
        remote_cache_path=cache_path,
    )
    rates, source = resolver.resolve(model, billing_mode)
    note: str | None = None
    if source == "estimated_ratio" and fetch_remote and billing_mode != "self_hosted":
        cfg_offline, _ = _load_pricing_settings(workspace_root=workspace_root)
        if cfg_offline:
            note = "offline (remote pricing fetch disabled)"
        else:
            count, info = (
                refresh_pricing_cache(workspace_root=workspace_root)
                if workspace_root is not None
                else refresh_pricing_cache()
            )
            if count > 0:
                resolver = PricingResolver(
                    user_overrides=load_pricing_overrides(workspace_root=workspace_root),
                    remote_cache_path=cache_path,
                )
                rates, source = resolver.resolve(model, billing_mode)
                note = f"fetched {count} models from {info}"
            else:
                note = info
    return rates, source, note


WELL_KNOWN_MODEL_LIMITS: tuple[tuple[str, int, int], ...] = (
    ("deepseek-v4", 1_048_576, 65_536),
    ("deepseek-v3", 131_072, 8_192),
    ("deepseek-r1", 131_072, 65_536),
    ("deepseek-chat", 131_072, 8_192),
    ("deepseek-reasoner", 131_072, 65_536),
    ("gemini-3", 1_048_576, 65_536),
    ("gemini-2.5", 1_048_576, 65_536),
    ("gemini-2.0", 1_048_576, 8_192),
    ("gpt-5", 400_000, 128_000),
    ("gpt-4.1", 1_048_576, 32_768),
    ("gpt-4o", 128_000, 16_384),
    ("o4", 200_000, 100_000),
    ("o3", 200_000, 100_000),
    ("o1", 200_000, 100_000),
    ("claude-opus-4", 200_000, 32_000),
    ("claude-sonnet-4", 200_000, 64_000),
    ("claude-3-7", 200_000, 64_000),
    ("claude-", 200_000, 8_192),
    ("glm-5", 200_000, 65_536),
    ("glm-4.5", 131_072, 65_536),
    ("glm-4", 131_072, 8_192),
    ("kimi-k2", 262_144, 32_768),
    ("moonshot-", 131_072, 16_384),
    ("qwen3", 262_144, 32_768),
    ("qwen2.5", 131_072, 8_192),
    ("qwen-", 131_072, 8_192),
    ("minimax-", 204_800, 32_768),
    ("grok-4", 256_000, 32_768),
    ("grok-3", 131_072, 16_384),
    ("llama-4", 1_048_576, 16_384),
    ("llama-3", 131_072, 8_192),
    ("mistral-", 131_072, 8_192),
    ("codestral", 256_000, 8_192),
)

WELL_KNOWN_CONTEXT_WINDOWS: tuple[tuple[str, int], ...] = tuple(
    (prefix, ctx) for prefix, ctx, _ in WELL_KNOWN_MODEL_LIMITS
)


def cache_discovered_models(
    models: list[DiscoveredModel],
    *,
    provider: str | None = None,
) -> int:
    """Persist context/token limits and inline pricing from ``provider /models`` discovery."""
    if not models:
        return 0
    seed: dict[str, dict[str, Any]] = {}
    prov = (provider or "").strip()
    cached_count = 0
    for m in models:
        mid = (getattr(m, "id", "") or "").strip()
        if not mid:
            continue
        entry: dict[str, Any] = {}
        pricing = getattr(m, "pricing", None)
        if isinstance(pricing, dict) and pricing:
            entry.update(pricing)
        ctx = _pos_int(getattr(m, "context_window", None))
        max_in = _pos_int(getattr(m, "max_input_tokens", None))
        max_out = _pos_int(getattr(m, "max_output_tokens", None))
        has_limits = False
        if ctx and ctx >= 1024:
            entry["context_window"] = ctx
            has_limits = True
        if max_in and max_in >= 1024:
            entry["max_input_tokens"] = max_in
            has_limits = True
        if max_out and max_out >= 64:
            entry["max_output_tokens"] = max_out
            has_limits = True
        cap_spec = _normalize_capabilities_spec(getattr(m, "capabilities", None))
        if cap_spec is not None:
            entry["capabilities_spec"] = cap_spec
            entry["capabilities_source"] = "provider_models"
        if has_limits:
            entry["limits_source"] = "provider_models"

        raw_proto = getattr(m, "protocol", None)
        m_proto = (
            raw_proto.strip()
            if isinstance(raw_proto, str) and raw_proto.strip() in _VALID_PROTOCOLS
            else None
        )
        raw_base = getattr(m, "api_base", None)
        m_base = (
            raw_base.strip().rstrip("/") if isinstance(raw_base, str) and raw_base.strip() else None
        )

        if not entry and not (prov and (m_proto or m_base)):
            continue
        cached_count += 1
        if prov:
            prov_entry = dict(entry)
            if m_proto:
                prov_entry["model_protocol"] = m_proto
            if m_base:
                prov_entry["model_api_base"] = m_base
            seed[f"{prov}::{mid}"] = dict(prov_entry)
            low_mid = mid.lower()
            if low_mid != mid:
                seed[f"{prov}::{low_mid}"] = dict(prov_entry)
        if entry:
            seed[mid] = dict(entry)
            low_mid = mid.lower()
            if low_mid != mid and low_mid not in seed:
                seed[low_mid] = dict(entry)
            norm = normalize_model_name(mid)
            if norm and norm not in seed:
                seed[norm] = dict(entry)
    if seed:
        merge_pricing_cache(seed)
    return cached_count


def _extract_limits_fields(raw: Any) -> tuple[int | None, int | None, int | None]:
    if not isinstance(raw, dict):
        return None, None, None
    ctx = _pos_int(raw.get("context_window"))
    if ctx is not None and ctx < 1024:
        ctx = None
    max_in = _pos_int(raw.get("max_input_tokens"))
    if max_in is not None and max_in < 1024:
        max_in = None
    max_out = _pos_int(raw.get("max_output_tokens"))
    if max_out is not None and max_out < 64:
        max_out = None
    return ctx, max_in, max_out


def resolve_model_limits(
    model: str,
    *,
    provider: str | None = None,
    workspace_root: str | None = None,
    fallback: int = 200_000,
) -> dict[str, Any]:
    """Resolve model context window and input/output token limits with source provenance."""
    clean_model = (model or "").strip()
    clean_prov = (provider or "").strip() or None
    norm = normalize_model_name(clean_model) if clean_model else ""
    mmdd_stripped = _MMDD_RE.sub("", norm) if norm else ""

    # 1. Explicit config.toml overrides ([pricing.<model>] and [providers.<name>].context_window)
    cfg = load_config(workspace_root=workspace_root, scope="effective")
    provs = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    raw_pricing = cfg.get("pricing") if isinstance(cfg.get("pricing"), dict) else {}

    user_ctx: int | None = None
    user_in: int | None = None
    user_out: int | None = None
    user_override_key: str | None = None

    for key in (clean_model, norm):
        if not key:
            continue
        entry = raw_pricing.get(key)
        ctx, max_in, max_out = _extract_limits_fields(entry)
        if ctx is not None or max_in is not None or max_out is not None:
            user_override_key = key
            user_ctx, user_in, user_out = ctx, max_in, max_out
            break

    if user_ctx is None and clean_prov and isinstance(provs.get(clean_prov), dict):
        prov_ctx = _pos_int(provs[clean_prov].get("context_window"))
        if prov_ctx and prov_ctx >= 1024:
            user_ctx = prov_ctx

    has_user_override = user_ctx is not None or user_in is not None or user_out is not None
    user_override_limits = (
        {
            "context_window": user_ctx,
            "max_input_tokens": user_in,
            "max_output_tokens": user_out,
        }
        if has_user_override
        else None
    )

    # 2. Synced limits (provider_models -> remote_cache -> well_known)
    synced_ctx: int | None = None
    synced_in: int | None = None
    synced_out: int | None = None
    synced_source: str | None = None

    cache = load_pricing_cache()
    if cache and (clean_model or norm):
        candidates: list[tuple[str, bool]] = []
        if clean_prov and clean_model:
            candidates.append((f"{clean_prov}::{clean_model}", True))
            low_model = clean_model.lower()
            if low_model != clean_model:
                candidates.append((f"{clean_prov}::{low_model}", True))
        for k in (clean_model, clean_model.lower(), norm, mmdd_stripped):
            if k:
                candidates.append((k, False))

        seen_keys: set[str] = set()
        for key, is_prov_scoped in candidates:
            if key in seen_keys:
                continue
            seen_keys.add(key)
            entry = cache.get(key)
            ctx, max_in, max_out = _extract_limits_fields(entry)
            if ctx is None and max_in is None and max_out is None:
                continue
            if synced_source is None:
                synced_source = (
                    "provider_models"
                    if is_prov_scoped
                    or (isinstance(entry, dict) and entry.get("limits_source") == "provider_models")
                    else "remote_cache"
                )
            if synced_ctx is None and ctx is not None:
                synced_ctx = ctx
            if synced_in is None and max_in is not None:
                synced_in = max_in
            if synced_out is None and max_out is not None:
                synced_out = max_out
            if synced_ctx is not None and synced_in is not None and synced_out is not None:
                break

    if norm:
        for prefix, wk_ctx, wk_out in WELL_KNOWN_MODEL_LIMITS:
            if norm.startswith(prefix) or prefix in norm:
                if synced_source is None:
                    synced_source = "well_known"
                if synced_ctx is None:
                    synced_ctx = wk_ctx
                if synced_out is None:
                    synced_out = wk_out
                break

    synced_limits = (
        {
            "context_window": synced_ctx,
            "max_input_tokens": synced_in,
            "max_output_tokens": synced_out,
        }
        if synced_source is not None
        and (synced_ctx is not None or synced_in is not None or synced_out is not None)
        else None
    )

    eff_ctx = (
        user_ctx if user_ctx is not None else (synced_ctx if synced_ctx is not None else fallback)
    )
    eff_in = user_in if user_in is not None else synced_in
    eff_out = user_out if user_out is not None else synced_out
    limits_source = "user_override" if has_user_override else (synced_source or "default")

    return {
        "context_window": eff_ctx,
        "max_input_tokens": eff_in,
        "max_output_tokens": eff_out,
        "limits_source": limits_source,
        "has_user_override": has_user_override,
        "user_override_key": user_override_key,
        "user_override_limits": user_override_limits,
        "synced_source": synced_source,
        "synced_limits": synced_limits,
    }


def resolve_model_context_window(
    model: str,
    *,
    provider: str | None = None,
    workspace_root: str | None = None,
    fallback: int = 200_000,
) -> int:
    """Resolve model context window from config overrides, pricing cache, or well-known specs."""
    return int(
        resolve_model_limits(
            model,
            provider=provider,
            workspace_root=workspace_root,
            fallback=fallback,
        )["context_window"]
    )


_CAP_ALIAS_SUFFIX_RE = re.compile(r"-(free|highspeed|preview|latest|thinking)$")


def resolve_model_capabilities(
    model: str,
    *,
    provider: str | None = None,
    cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve model capabilities & modalities from cached provider/catalog metadata."""
    clean_model = (model or "").strip()
    clean_prov = (provider or "").strip() or None
    if not clean_model:
        return {"capabilities_spec": None, "capabilities_source": None}

    resolved_cache = cache if cache is not None else load_pricing_cache()
    if not resolved_cache:
        return {"capabilities_spec": None, "capabilities_source": None}

    norm = normalize_model_name(clean_model)
    mmdd_stripped = _MMDD_RE.sub("", norm) if norm else ""

    candidates: list[tuple[str, bool]] = []
    if clean_prov:
        candidates.append((f"{clean_prov}::{clean_model}", True))
        low_m = clean_model.lower()
        if low_m != clean_model:
            candidates.append((f"{clean_prov}::{low_m}", True))
    for k in (clean_model, clean_model.lower(), norm, mmdd_stripped):
        if k:
            candidates.append((k, False))
    for base in tuple(k for k in (norm, mmdd_stripped) if k):
        stripped = _CAP_ALIAS_SUFFIX_RE.sub("", base)
        if stripped and stripped != base:
            candidates.append((stripped, False))
        if stripped.endswith("flash"):
            candidates.append((f"{stripped}x", False))
        if base.endswith("flash"):
            candidates.append((f"{base}x", False))

    seen_keys: set[str] = set()
    best_spec: dict[str, Any] | None = None
    best_src: str | None = None
    best_rank = -1
    for key, is_prov_scoped in candidates:
        if key in seen_keys:
            continue
        seen_keys.add(key)
        entry = resolved_cache.get(key)
        if not isinstance(entry, dict):
            continue
        spec = _normalize_capabilities_spec(entry.get("capabilities_spec"))
        if spec is None:
            continue
        src = str(
            entry.get("capabilities_source")
            or ("provider_models" if is_prov_scoped else "remote_cache")
        )
        rank = _CAP_SOURCE_RANK.get(src, 0)
        if is_prov_scoped:
            rank += 10
        if rank > best_rank:
            best_rank = rank
            best_spec = spec
            best_src = src
        if is_prov_scoped and rank >= 14:
            break

    return {
        "capabilities_spec": best_spec,
        "capabilities_source": best_src,
    }


def resolve_model_route(
    model: str,
    *,
    provider: str | None = None,
    cache: dict[str, Any] | None = None,
) -> tuple[ProviderProtocol | None, str | None]:
    """Return provider-scoped ``(protocol, api_base)`` cached from ``/models`` discovery."""
    clean_prov = (provider or "").strip()
    clean_model = (model or "").strip()
    if not clean_prov or not clean_model:
        return None, None

    resolved_cache = cache if cache is not None else load_pricing_cache()
    if not resolved_cache:
        return None, None

    for candidate in (clean_model, clean_model.lower()):
        entry = resolved_cache.get(f"{clean_prov}::{candidate}")
        if not isinstance(entry, dict):
            continue
        raw_proto = entry.get("model_protocol")
        proto: ProviderProtocol | None = (
            raw_proto.strip()  # type: ignore[assignment]
            if isinstance(raw_proto, str) and raw_proto.strip() in _VALID_PROTOCOLS
            else None
        )
        raw_base = entry.get("model_api_base")
        api_base = (
            raw_base.strip().rstrip("/") if isinstance(raw_base, str) and raw_base.strip() else None
        )
        if proto is not None or api_base is not None:
            return proto, api_base
    return None, None


__all__ = [
    "LITELLM_PRICING_URL",
    "MODELS_DEV_URL",
    "OPENROUTER_MODELS_URL",
    "WELL_KNOWN_CONTEXT_WINDOWS",
    "WELL_KNOWN_MODEL_LIMITS",
    "cache_discovered_models",
    "load_pricing_cache",
    "load_pricing_overrides",
    "merge_pricing_cache",
    "parse_litellm_pricing",
    "parse_models_dev_catalog",
    "parse_openrouter_pricing",
    "refresh_pricing_cache",
    "resolve_model_capabilities",
    "resolve_model_context_window",
    "resolve_model_limits",
    "resolve_model_route",
    "resolve_or_fetch_pricing",
    "save_pricing_override",
]
