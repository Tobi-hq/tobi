"""Cloud API ``CostModel`` and the 5-tier ``PricingResolver`` waterfall.

Resolution order (strict):
  1. ``user_override``    — explicit config override in config.toml
  2. ``gateway_live``     — per-turn cost passthrough (OpenRouter / LiteLLM)
  3. ``remote_cache``     — background-refreshed community pricing cache
  4. ``bundled``          — snapshot shipped inside tobi-core
  5. ``estimated_ratio``  — protocol-level ratio fallback (USD fields => null)
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .types import BillingMode, CloudCostRates, LongContextCliff, PricingSource, TokenUsage

MTok = 1_000_000.0


@lru_cache(maxsize=256)
def normalize_model_name(name: str) -> str:
    """Strip provider prefixes and date suffixes for fuzzy price lookup.

    e.g. ``anthropic/claude-sonnet-4-5-20250929`` -> ``claude-sonnet-4-5``
    """
    base = name.split("/")[-1].strip().lower()
    base = re.sub(r"-(\d{8}|\d{4}-\d{2}-\d{2})$", "", base)
    base = re.sub(r"-(latest|preview|exp)$", "", base)
    return base


# A tiny bundled snapshot; real releases ship a much larger bundled_pricing.json.
BUNDLED_PRICING: dict[str, dict[str, float]] = {
    "claude-sonnet-4-5": {
        "p_cached": 0.30,
        "p_uncached": 3.00,
        "p_cache_write": 3.75,
        "p_output": 15.00,
        "cache_ttl_s": 300.0,
        "long_context_threshold": 200_000,
        "long_context_multiplier": 2.0,
    },
    "claude-opus-4-1": {
        "p_cached": 1.50,
        "p_uncached": 15.00,
        "p_cache_write": 18.75,
        "p_output": 75.00,
        "cache_ttl_s": 300.0,
    },
    "gpt-5": {
        "p_cached": 0.125,
        "p_uncached": 1.25,
        "p_cache_write": 1.25,
        "p_output": 10.00,
        "cache_ttl_s": 600.0,
    },
    "deepseek-chat": {
        "p_cached": 0.07,
        "p_uncached": 0.27,
        "p_cache_write": 0.27,
        "p_output": 1.10,
        "cache_ttl_s": 600.0,
    },
}

# Ratio fallback (uncached : cached : write : output) used for unknown models.
ESTIMATED_RATIO = {"p_cached": 0.10, "p_uncached": 1.00, "p_cache_write": 1.25, "p_output": 4.00}


def _has_rate_fields(entry: Any) -> bool:
    """Return True if a pricing dict defines actual token rates (not limits-only metadata)."""
    return isinstance(entry, dict) and (
        entry.get("p_uncached") is not None or entry.get("p_output") is not None
    )


class PricingResolver:
    """Resolves ``CloudCostRates`` + ``pricing_source`` via the 5-tier waterfall."""

    def __init__(
        self,
        user_overrides: dict[str, Any] | None = None,
        remote_cache_path: Path | None = None,
        gateway_live: dict[str, dict[str, float]] | None = None,
    ) -> None:
        self._user = user_overrides or {}
        self._remote_path = remote_cache_path
        self._remote: dict[str, dict[str, float]] | None = None
        self._gateway = gateway_live or {}

    def reload_remote(self) -> None:
        """Clear the cached remote pricing snapshot so the next resolve reloads disk."""
        self._remote = None

    def _load_remote(self) -> dict[str, dict[str, float]]:
        if self._remote is not None:
            return self._remote
        self._remote = {}
        if self._remote_path and self._remote_path.exists():
            try:
                self._remote = json.loads(self._remote_path.read_text("utf-8"))
            except (json.JSONDecodeError, OSError):
                self._remote = {}
        return self._remote

    def resolve(
        self, model: str, billing_mode: BillingMode = "pay_as_you_go"
    ) -> tuple[CloudCostRates, PricingSource]:
        key = normalize_model_name(model)

        # Tier 1: user_override
        override = next(
            (c for c in (self._user.get(model), self._user.get(key)) if _has_rate_fields(c)),
            None,
        )
        if override:
            return (
                CloudCostRates(billing_mode=billing_mode, **override),
                "user_override",
            )

        # Tier 2: gateway_live
        gw = next(
            (c for c in (self._gateway.get(model), self._gateway.get(key)) if _has_rate_fields(c)),
            None,
        )
        if gw:
            return CloudCostRates(billing_mode=billing_mode, **gw), "gateway_live"

        # Tier 3: remote_cache
        remote = self._load_remote()
        rc = next(
            (c for c in (remote.get(key), remote.get(model)) if _has_rate_fields(c)),
            None,
        )
        if rc:
            return CloudCostRates(billing_mode=billing_mode, **rc), "remote_cache"

        # Tier 4: bundled
        bundled = BUNDLED_PRICING.get(key)
        if bundled:
            return CloudCostRates(billing_mode=billing_mode, **bundled), "bundled"

        # Tier 5: estimated_ratio
        return CloudCostRates(billing_mode=billing_mode, **ESTIMATED_RATIO), "estimated_ratio"


class CloudApiCostModel:
    """Dollar cost, cache savings, long-context cliff, and TTL state."""

    def __init__(
        self,
        resolver: PricingResolver | None = None,
        model: str = "claude-sonnet-4-5",
        billing_mode: BillingMode = "pay_as_you_go",
        last_llm_call_ts: float | None = None,
    ) -> None:
        self.resolver = resolver or PricingResolver()
        self.model = model
        self.billing_mode = billing_mode
        self.last_llm_call_ts = last_llm_call_ts
        self.session_cost_usd = 0.0
        self.cache_saved_usd = 0.0
        self._rates, self.pricing_source = self.resolver.resolve(model, billing_mode)

    def set_model(self, model: str) -> None:
        """Update the active model and re-resolve its pricing rates and provenance."""
        self.model = model
        self._rates, self.pricing_source = self.resolver.resolve(model, self.billing_mode)

    def _resolve_rates(self, model: str | None = None) -> tuple[CloudCostRates, PricingSource]:
        if model and model != self.model:
            return self.resolver.resolve(model, self.billing_mode)
        return self._rates, self.pricing_source

    def rates(self, model: str | None = None) -> CloudCostRates:
        """Return resolved per-MTok rates for ``model`` (or the active thread model)."""
        return self._resolve_rates(model)[0]

    def _apply_long_context(self, rates: CloudCostRates, tokens: int) -> CloudCostRates:
        if rates.long_context_threshold and tokens > rates.long_context_threshold:
            m = rates.long_context_multiplier
            return rates.model_copy(
                update={
                    "p_cached": rates.p_cached * m,
                    "p_uncached": rates.p_uncached * m,
                    "p_cache_write": rates.p_cache_write * m,
                    "p_output": rates.p_output * m,
                }
            )
        return rates

    def turn_cost(self, usage: TokenUsage, model: str | None = None) -> float | None:
        """Return USD cost for this turn, or ``None`` for estimated_ratio or non-PAYG."""
        rates, source = self._resolve_rates(model)
        if source == "estimated_ratio" or self.billing_mode != "pay_as_you_go":
            return None
        m = (
            rates.long_context_multiplier
            if rates.long_context_threshold and usage.prompt_tokens > rates.long_context_threshold
            else 1.0
        )
        cost = (
            m
            * (
                usage.cached_tokens * rates.p_cached
                + usage.uncached_tokens * rates.p_uncached
                + usage.cache_write_tokens * rates.p_cache_write
                + usage.completion_tokens * rates.p_output
            )
            / MTok
        )
        self.session_cost_usd += cost
        return cost

    def savings(self, usage: TokenUsage, model: str | None = None) -> float | None:
        """USD saved by serving ``cached_tokens`` from cache vs uncached price."""
        rates, source = self._resolve_rates(model)
        if source == "estimated_ratio" or self.billing_mode != "pay_as_you_go":
            return None
        m = (
            rates.long_context_multiplier
            if rates.long_context_threshold and usage.prompt_tokens > rates.long_context_threshold
            else 1.0
        )
        saved = max(0.0, m * usage.cached_tokens * (rates.p_uncached - rates.p_cached) / MTok)
        self.cache_saved_usd += saved
        return saved

    def record_llm_call(self, ts: float) -> None:
        """Record the timestamp of a real LLM call to refresh the KV-cache TTL window."""
        self.last_llm_call_ts = ts

    def ttl_expired(self, now_ts: float) -> bool:
        """Return ``True`` when the KV-cache TTL has elapsed since the last LLM call."""
        if self.last_llm_call_ts is None:
            return True
        return (now_ts - self.last_llm_call_ts) > self._rates.cache_ttl_s

    def seconds_remaining(self, now_ts: float) -> float:
        if self.last_llm_call_ts is None:
            return 0.0
        return max(0.0, self._rates.cache_ttl_s - (now_ts - self.last_llm_call_ts))

    def long_context_cliff(self, active_tokens: int) -> LongContextCliff | None:
        r = self._rates
        if not r.long_context_threshold:
            return None
        return LongContextCliff(
            threshold=r.long_context_threshold,
            multiplier=r.long_context_multiplier,
            tokens_to_cliff=max(0, r.long_context_threshold - active_tokens),
        )
