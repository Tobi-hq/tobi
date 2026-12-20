"""Background LLM conversation title generator (non-blocking, KV-prefix safe)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from ..prompts import load_prompt
from .llm_approver import parse_approver_model_setting

logger = logging.getLogger(__name__)

TitleOverrideFn = Callable[[str, str, str | None, str | None], Awaitable[str]]

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_PREFIX_RE = re.compile(r"^(?:title|session\s*title|标题|会话标题)\s*[:：]\s*", re.IGNORECASE)
_SURROUND_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'),
    ("'", "'"),
    ("`", "`"),
    ("“", "”"),
    ("‘", "’"),
    ("《", "》"),
    ("「", "」"),
    ("【", "】"),
)


def _lookup_setting(cfg_map: dict[str, Any], dotted_key: str) -> Any:
    """Read either a flat dotted key (`ui.auto_title`) or nested TOML table (`ui.auto_title`)."""
    if dotted_key in cfg_map:
        return cfg_map[dotted_key]
    parts = dotted_key.split(".")
    cur: Any = cfg_map
    for part in parts:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def is_auto_title_enabled(cfg_map: dict[str, Any]) -> bool:
    """Return True unless ``ui.auto_title`` is explicitly disabled."""
    raw = _lookup_setting(cfg_map, "ui.auto_title")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"false", "0", "no", "off"}:
            return False
        if low in {"true", "1", "yes", "on"}:
            return True
    return True


def parse_title_model_setting(raw: Any) -> tuple[str | None, str | None]:
    """Parse ``models.title`` (``'Inherit default'``, ``'provider / model'``, or ``'model'``)."""
    return parse_approver_model_setting(raw)


def sanitize_generated_title(raw: str, *, max_len: int = 60) -> str:
    """Normalize raw LLM title output into a clean single-line session title."""
    cleaned = _THINK_BLOCK_RE.sub("", str(raw or "")).strip()
    if not cleaned:
        return ""
    line = ""
    for candidate in cleaned.splitlines():
        s = candidate.strip()
        if s:
            line = s
            break
    if not line:
        return ""
    line = _PREFIX_RE.sub("", line).strip()
    line = line.lstrip("#*-•> ").strip()
    changed = True
    while changed and len(line) >= 2:
        changed = False
        for left, right in _SURROUND_PAIRS:
            if line.startswith(left) and line.endswith(right):
                line = line[len(left) : len(line) - len(right)].strip()
                changed = True
    line = " ".join(line.split())
    line = line.rstrip(".。:：;；!！?？")
    if not line:
        return ""
    if len(line) > max_len:
        line = line[: max(1, max_len - 1)].rstrip() + "…"
    return line


async def generate_thread_title(
    kernel: Any,
    st: Any,
    first_prompt: str,
    *,
    timeout_s: float = 25.0,
) -> str | None:
    """Generate a concise title for ``st`` using ``models.title`` or the thread's model.

    Runs completely out-of-band without mutating the thread ledger, toolset, or
    KV-cache state (``cache_key=None``). Never raises.
    """
    prompt_text = str(first_prompt or "").strip()
    if not prompt_text:
        return None

    from ..providers import ProviderRequest, load_config, make_transport, resolve_provider_config

    ws = getattr(st, "workspace_root", None)
    try:
        cfg_map = load_config(workspace_root=ws, scope="effective")
    except Exception:  # noqa: BLE001
        cfg_map = {}

    if not is_auto_title_enabled(cfg_map):
        return None

    pref_provider, pref_model = parse_title_model_setting(_lookup_setting(cfg_map, "models.title"))
    if pref_model:
        eff_model = pref_model
        eff_provider = pref_provider
        eff_protocol = None
    elif pref_provider:
        eff_model = getattr(st, "model", None)
        eff_provider = pref_provider
        eff_protocol = None
    else:
        eff_model = getattr(st, "model", None)
        eff_provider = getattr(st, "provider", None)
        eff_protocol = getattr(st, "provider_protocol", None)

    system_prompt = load_prompt("title_generator")
    snippet = prompt_text if len(prompt_text) <= 2000 else prompt_text[:2000] + "\n...[truncated]"
    user_msg = f"<first_user_message>\n{snippet}\n</first_user_message>"

    override: TitleOverrideFn | None = getattr(kernel, "title_generator_override", None)
    raw_response: str | None = None
    try:
        if override is not None:
            raw_response = await asyncio.wait_for(
                override(system_prompt, user_msg, eff_provider, eff_model),
                timeout=timeout_s,
            )
        else:
            if kernel is not None and hasattr(kernel, "resolve_provider_and_transport"):
                resolved = await kernel.resolve_provider_and_transport(
                    model=eff_model or "",
                    protocol=eff_protocol,
                    provider=eff_provider,
                    workspace_root=ws,
                    thread_id="",
                    cache_key=None,
                )
                if resolved is None:
                    return None
                prov_cfg, transport = resolved
            else:
                prov_cfg = resolve_provider_config(
                    model=eff_model,
                    protocol=eff_protocol,
                    provider=eff_provider,
                    workspace_root=ws,
                )
                if prov_cfg is None:
                    return None
                transport = make_transport(prov_cfg)

            req = ProviderRequest(
                model=prov_cfg.model,
                messages=[{"role": "user", "content": user_msg}],
                system_prompt=system_prompt,
                tools=[],
                disable_tools=True,
                effort="low",
                max_tokens=1024,
                temperature=0.2,
                timeout_s=timeout_s,
            )
            resp = await asyncio.wait_for(transport.complete(req), timeout=timeout_s)
            raw_response = getattr(resp, "text", None) or getattr(resp, "content", None) or ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("Background auto-title generation skipped: %s", exc)
        return None

    title = sanitize_generated_title(raw_response or "")
    return title or None


__all__ = [
    "TitleOverrideFn",
    "generate_thread_title",
    "is_auto_title_enabled",
    "parse_title_model_setting",
    "sanitize_generated_title",
]
