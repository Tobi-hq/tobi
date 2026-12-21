"""Isolated LLM-based security approval classifier with hard structural guardrails."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from ..prompts import load_prompt
from .approval_rules import (
    PRIVILEGE_ESCALATION_ROOTS,
    classify_command_risk,
    extract_command_prefix,
)

logger = logging.getLogger(__name__)

LlmDecision = Literal["allow", "ask", "deny"]
ApproverOverrideFn = Callable[[str, str, str | None, str | None], Awaitable[str]]

_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL | re.IGNORECASE)
_INHERIT_SENTINELS = frozenset({"", "inherit default", "inherit", "default"})


@dataclass(frozen=True, slots=True)
class LlmApprovalVerdict:
    """Structured verdict produced by the isolated security classifier."""

    decision: LlmDecision
    summary: str
    risk_reason: str
    model: str
    provider: str | None = None
    hard_capped: bool = False


def parse_approver_model_setting(raw: Any) -> tuple[str | None, str | None]:
    """Parse ``models.approver`` (`'Inherit default'`, `'provider / model'`, or `'model'`)."""
    if not isinstance(raw, str):
        return None, None
    clean = raw.strip()
    if clean.lower() in _INHERIT_SENTINELS:
        return None, None
    if " / " in clean:
        prov, mod = clean.split(" / ", 1)
        p_clean = prov.strip() or None
        m_clean = mod.strip() or None
        return p_clean, m_clean
    return None, clean


def is_hard_disallowed_for_llm_allow(st: Any, name: str, args: dict[str, Any]) -> bool:
    """Return True when Layer-1 invariants or read-only policy forbid LLM auto-allow."""
    if getattr(st, "sandbox_policy", None) == "read-only":
        return True
    if name == "project_tool":
        return True
    if name != "shell":
        return False
    cmd = str((args or {}).get("command") or "")
    os_enforced = False
    sandbox = getattr(st, "sandbox", None)
    status_fn = getattr(sandbox, "sandbox_status", None)
    if callable(status_fn):
        os_enforced = bool(getattr(status_fn(), "enforced", False))
    assessment = classify_command_risk(
        cmd,
        policy=st.sandbox_policy,
        workspace_root=st.workspace_root,
        os_enforced=os_enforced,
    )
    if assessment.blocked_in_sandbox:
        return True
    if assessment.has_structural_invariant:
        return True
    if assessment.permission_override in ("deny", "ask"):
        return True
    if sandbox is not None:
        allowed, _ = sandbox.command_allowed(cmd)
        if not allowed:
            return True
    tokens = extract_command_prefix(cmd)
    if tokens and tokens[0].lower() in PRIVILEGE_ESCALATION_ROOTS:
        return True
    return False


def _extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = item.get("text")
                if isinstance(txt, str) and txt.strip():
                    parts.append(txt.strip())
        return "\n".join(parts).strip()
    return ""


def extract_recent_user_prompts(st: Any, limit: int = 3) -> list[str]:
    """Extract only canonical user prompts from the ledger (never tool outputs)."""
    engine = getattr(st, "engine", None)
    ledger_fn = getattr(engine, "ledger", None)
    if not callable(ledger_fn):
        return []
    prompts: list[str] = []
    for msg in ledger_fn():
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        text = _extract_text_from_content(msg.get("content"))
        if text:
            prompts.append(text[:600])
    return prompts[-max(1, limit) :]


def parse_llm_approval_json(raw_text: str) -> tuple[LlmDecision, str, str] | None:
    """Parse ``{"decision", "summary", "risk_reason"}`` strictly; return None on invalid JSON."""
    if not isinstance(raw_text, str):
        return None
    text = raw_text.strip()
    if not text:
        return None
    fence = _FENCE_RE.match(text)
    if fence:
        text = fence.group(1).strip()

    obj: Any = None
    try:
        obj = json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            obj = json.loads(text[start : end + 1])
        except ValueError:
            return None

    if not isinstance(obj, dict):
        return None
    raw_decision = str(obj.get("decision") or "").strip().lower()
    if raw_decision not in ("allow", "ask", "deny"):
        return None
    summary = str(obj.get("summary") or "").strip()[:500]
    risk_reason = str(obj.get("risk_reason") or "").strip()[:500]
    return raw_decision, summary, risk_reason  # type: ignore[return-value]


def _build_classifier_user_message(
    st: Any,
    *,
    name: str,
    args: dict[str, Any],
    reason: str,
    command_preview: str,
) -> str:
    user_prompts = extract_recent_user_prompts(st, limit=3)
    intent_block = (
        "\n".join(f"- {p}" for p in user_prompts)
        if user_prompts
        else "- (no prior user messages recorded)"
    )
    try:
        args_json = json.dumps(args or {}, ensure_ascii=False)
    except (TypeError, ValueError):
        args_json = str(args or {})
    if len(args_json) > 1500:
        args_json = args_json[:1500] + "…"
    return (
        f"<context>\n"
        f"workspace_root: {getattr(st, 'workspace_root', '')}\n"
        f"sandbox_policy: {getattr(st, 'sandbox_policy', '')}\n"
        f"approval_policy: {getattr(st, 'approval_policy', '')}\n"
        f"</context>\n\n"
        f"<recent_user_requests>\n{intent_block}\n</recent_user_requests>\n\n"
        f"<pending_action>\n"
        f"tool_name: {name}\n"
        f"deterministic_gate_reason: {reason}\n"
        f"command_preview: {command_preview}\n"
        f"raw_args: {args_json}\n"
        f"</pending_action>"
    )


async def evaluate_llm_approval(
    st: Any,
    *,
    name: str,
    args: dict[str, Any],
    reason: str,
    command_preview: str,
    approver_override: ApproverOverrideFn | None = None,
    timeout_s: float = 15.0,
    kernel: Any | None = None,
) -> LlmApprovalVerdict | None:
    """Evaluate a gated tool call using an isolated LLM call; fail-closed returns None."""
    from ..providers import ProviderRequest, load_config, make_transport, resolve_provider_config

    ws = getattr(st, "workspace_root", None)
    try:
        cfg_map = load_config(workspace_root=ws, scope="effective")
    except Exception:  # noqa: BLE001
        cfg_map = {}

    pref_provider, pref_model = parse_approver_model_setting(cfg_map.get("models.approver"))
    eff_model = pref_model or getattr(st, "model", None)
    eff_provider = pref_provider if pref_model else (pref_provider or getattr(st, "provider", None))
    eff_protocol = (
        getattr(st, "provider_protocol", None)
        if (pref_provider is None and pref_model is None)
        else None
    )

    system_prompt = load_prompt("auto_approver")
    user_msg = _build_classifier_user_message(
        st,
        name=name,
        args=args,
        reason=reason,
        command_preview=command_preview,
    )

    raw_response: str | None = None
    used_model = str(eff_model or "default")
    used_provider = eff_provider
    try:
        if approver_override is not None:
            raw_response = await asyncio.wait_for(
                approver_override(system_prompt, user_msg, eff_provider, eff_model),
                timeout=timeout_s,
            )
        else:
            if kernel is not None and hasattr(kernel, "resolve_provider_and_transport"):
                resolved = await kernel.resolve_provider_and_transport(
                    model=eff_model or "",
                    protocol=eff_protocol,
                    provider=eff_provider,
                    workspace_root=ws,
                    thread_id=str(getattr(st, "thread_id", "") or ""),
                    cache_key=str(getattr(st, "thread_id", "") or "") or None,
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
            used_model = prov_cfg.model
            used_provider = prov_cfg.provider
            req = ProviderRequest(
                messages=[{"role": "user", "content": user_msg}],
                model=prov_cfg.model,
                system_prompt=system_prompt,
                tools=[],
                temperature=0.0,
                max_tokens=512,
                stream=False,
            )
            resp = await asyncio.wait_for(transport.complete(req), timeout=timeout_s)
            raw_response = getattr(resp, "text", None) or getattr(resp, "content", None) or ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("LLM approver failed cleanly (fail-closed to human modal): %s", exc)
        return None

    parsed = parse_llm_approval_json(raw_response or "")
    if parsed is None:
        return None
    decision, summary, risk_reason = parsed
    hard_capped = False
    if decision == "allow" and is_hard_disallowed_for_llm_allow(st, name, args):
        decision = "ask"
        hard_capped = True

    return LlmApprovalVerdict(
        decision=decision,
        summary=summary,
        risk_reason=risk_reason,
        model=used_model,
        provider=used_provider,
        hard_capped=hard_capped,
    )


__all__ = [
    "LlmApprovalVerdict",
    "LlmDecision",
    "evaluate_llm_approval",
    "extract_recent_user_prompts",
    "is_hard_disallowed_for_llm_allow",
    "parse_approver_model_setting",
    "parse_llm_approval_json",
]
