"""``ModelCapabilityProfile`` presets controlling caching & compaction strategy."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from typing import Any

from .types import ProviderProtocol


@dataclass
class FrontierCloudProfile:
    """Capability profile for frontier cloud models with explicit KV cache breakpoints."""

    name: str = "frontier-cloud"
    provider_protocol: ProviderProtocol = "anthropic_messages"
    supports_prefill: bool = False
    supports_cache_control: bool = True
    supports_structured_output: bool = True
    context_window: int = 200_000
    compact_trigger_ratio: float = 0.72
    max_cache_breakpoints: int = 4

    def annotate_request(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Place up to ``max_cache_breakpoints`` Anthropic ephemeral breakpoints.

        Breakpoints are placed at the static prefix head and the active tail.
        This is a no-op for non-cache-control-worthy single-message requests.
        """
        if not messages:
            return messages
        out = list(messages)
        out[0] = dict(out[0])
        _mark_cache(out[0])
        if len(out) > 1:
            out[-1] = dict(out[-1])
            _mark_cache(out[-1])
        return out


@dataclass
class MidtierFastProfile:
    """Capability profile for fast mid-tier cloud models using lower compaction triggers."""

    name: str = "midtier-fast"
    provider_protocol: ProviderProtocol = "openai_chat"
    supports_prefill: bool = False
    supports_cache_control: bool = False
    supports_structured_output: bool = True
    context_window: int = 128_000
    compact_trigger_ratio: float = 0.65

    def annotate_request(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return messages


@dataclass
class LocalVllmProfile:
    """Capability profile for self-hosted vLLM/SGLang models with prefill support."""

    name: str = "local-vllm"
    provider_protocol: ProviderProtocol = "openai_chat"
    supports_prefill: bool = True
    supports_cache_control: bool = False
    supports_structured_output: bool = False
    context_window: int = 32_768
    compact_trigger_ratio: float = 0.60
    prefill: str = "<think>\n</think>\n\n{"
    prefill_extra: dict[str, Any] = field(
        default_factory=lambda: {"continue_final_message": True, "add_generation_prompt": False}
    )

    def annotate_request(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return messages


def _mark_cache(msg: dict[str, Any]) -> None:
    content = msg.get("content")
    if isinstance(content, str):
        msg["content"] = [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}]
    elif isinstance(content, list) and content:
        last = content[-1]
        if isinstance(last, dict) and "cache_control" not in last:
            new_content = list(content)
            new_last = dict(last)
            new_last["cache_control"] = {"type": "ephemeral"}
            new_content[-1] = new_last
            msg["content"] = new_content


_PROFILES = {
    "frontier-cloud": FrontierCloudProfile,
    "midtier-fast": MidtierFastProfile,
    "local-vllm": LocalVllmProfile,
}


def get_profile(
    name: str,
    overrides: dict[str, Any] | None = None,
) -> FrontierCloudProfile | MidtierFastProfile | LocalVllmProfile:
    """Return a capability profile preset, optionally applying config overrides."""
    cls = _PROFILES.get(name, FrontierCloudProfile)
    prof = cls()
    if not isinstance(overrides, dict) or not overrides:
        return prof

    valid_fields = {f.name for f in fields(prof)} - {"name"}
    updates: dict[str, Any] = {}
    for key, raw in overrides.items():
        if key not in valid_fields or raw is None:
            continue
        if key == "context_window":
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and int(raw) > 0:
                updates[key] = int(raw)
        elif key == "compact_trigger_ratio":
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                val = float(raw)
                if 0.0 < val <= 1.0:
                    updates[key] = val
        elif key == "max_cache_breakpoints":
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and int(raw) >= 0:
                updates[key] = int(raw)
        elif key in ("supports_prefill", "supports_cache_control", "supports_structured_output"):
            if isinstance(raw, bool):
                updates[key] = raw
        elif key == "prefill":
            if isinstance(raw, str):
                updates[key] = raw
        elif key == "prefill_extra":
            if isinstance(raw, dict):
                updates[key] = dict(raw)
        elif key == "provider_protocol":
            if isinstance(raw, str) and raw.strip():
                updates[key] = raw.strip()
    return replace(prof, **updates) if updates else prof
