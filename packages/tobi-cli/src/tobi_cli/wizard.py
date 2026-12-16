"""Pi / OpenCode-style interactive CLI provider setup wizard and status formatter."""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable
from typing import Any, TextIO

from tobi_harness.providers import (
    PROVIDER_PRESETS,
    DiscoveredModel,
    fetch_provider_models,
    list_configured_providers,
    load_config,
    load_credentials,
    mask_secret,
    resolve_or_fetch_pricing,
    save_pricing_override,
    save_provider_config,
)

_CUSTOM_PROTOCOLS: tuple[tuple[str, str, str], ...] = (
    (
        "openai_chat",
        "OpenAI Chat Completions (DeepSeek / OpenRouter / vLLM / most relays)",
        "gpt-4o",
    ),
    ("openai_responses", "OpenAI Responses API (GPT-5 / Codex)", "gpt-5"),
    ("anthropic_messages", "Anthropic Messages API (Claude)", "claude-sonnet-4-5"),
    ("gemini", "Google Gemini GenerateContent API", "gemini-2.5-pro"),
)

_BILLING_MODES: tuple[tuple[str, str], ...] = (
    ("pay_as_you_go", "Pay-as-you-go cloud API (1:20 cached-vs-uncached cost gating)"),
    ("subscription", "Fixed subscription plan"),
    ("self_hosted", "Self-hosted local GPU / vLLM / Ollama"),
)

_PAGE_LIMIT = 20


def format_provider_status(status: dict[str, Any]) -> str:
    """Format configured providers into a readable terminal summary."""
    lines: list[str] = []
    default_p = status.get("default_provider") or "(none)"
    default_m = status.get("default_model") or "(auto)"
    lines.append(f"Default provider: {default_p}  |  Default model: {default_m}")

    providers = status.get("providers") or []
    if not providers:
        lines.append("Configured providers: none yet")
        lines.append("Run `tobi connect` or `tobi auth login` to configure one interactively.")
    else:
        lines.append("")
        lines.append("Configured providers:")
        for p in providers:
            mark = "*" if p.get("is_default") else " "
            key_str = (
                f"{p.get('key_masked')} ({p.get('key_source')})" if p.get("has_key") else "none"
            )
            lines.append(
                f" {mark} {p['name']:<14} protocol={p['protocol']:<18} "
                f"model={p.get('default_model') or '-':<24} key={key_str}"
            )
            if p.get("api_base"):
                lines.append(f"   {'':<14} api_base={p['api_base']}")

    lines.append("")
    lines.append(f"Config TOML:      {status.get('config_path')}")
    lines.append(f"Credentials JSON: {status.get('credentials_path')}")
    return "\n".join(lines)


def _make_prompt_readers(
    input_fn: Callable[[str], str] | None,
    secret_fn: Callable[[str], str] | None,
    out: TextIO,
) -> tuple[Callable[[str], str], Callable[[str], str]]:
    def ask(prompt: str) -> str:
        if input_fn is not None:
            return input_fn(prompt)
        out.write(prompt)
        out.flush()
        return input()

    def ask_secret(prompt: str) -> str:
        if secret_fn is not None:
            return secret_fn(prompt)
        out.flush()
        return getpass.getpass(prompt)

    return ask, ask_secret


def _choose_provider_interactive(
    ask: Callable[[str], str],
    out: TextIO,
    *,
    configured_names: set[str],
    default_provider: str | None,
    custom_configured: list[str],
) -> str | None:
    preset_keys = list(PROVIDER_PRESETS.keys())
    out.write("\nTobi Provider Setup — choose a provider to configure:\n")
    for idx, key in enumerate(preset_keys, start=1):
        preset = PROVIDER_PRESETS[key]
        badges: list[str] = []
        if key in configured_names:
            badges.append("configured")
        if default_provider == key:
            badges.append("default")
        badge_str = f" [{' · '.join(badges)}]" if badges else ""
        out.write(f"  {idx}. {preset.label:<30} ({key}){badge_str}\n")
    custom_idx = len(preset_keys) + 1
    extra_hint = f" (existing: {', '.join(custom_configured)})" if custom_configured else ""
    out.write(f"  {custom_idx}. Custom provider / relay / proxy{extra_hint}\n\n")
    out.flush()

    while True:
        try:
            raw = ask(f"Select provider [1-{custom_idx} or name, Enter to cancel]: ")
        except (EOFError, KeyboardInterrupt):
            out.write("\nCancelled.\n")
            out.flush()
            return None
        choice = (raw or "").strip()
        if not choice:
            out.write("Cancelled.\n")
            out.flush()
            return None
        if choice.isdigit():
            num = int(choice)
            if 1 <= num <= len(preset_keys):
                return preset_keys[num - 1]
            if num == custom_idx:
                return "custom"
        low = choice.lower()
        if low in PROVIDER_PRESETS or low in configured_names or low == "custom":
            return low
        out.write(f"Unknown selection {choice!r}. Enter 1-{custom_idx} or a provider name.\n")
        out.flush()


def _format_model_line(idx: int, m: DiscoveredModel) -> str:
    parts = [f"  {idx:>2}. {m.id}"]
    meta: list[str] = []
    if m.context_window:
        meta.append(f"{m.context_window // 1000}k ctx")
    if m.pricing:
        meta.append(f"${m.pricing.get('p_uncached', 0):.2f}/${m.pricing.get('p_output', 0):.2f}/M")
    if meta:
        parts.append(f"({', '.join(meta)})")
    return "  ".join(parts)


def _select_model_from_discovery(
    ask: Callable[[str], str],
    out: TextIO,
    *,
    models: list[DiscoveredModel],
    fallback_model: str,
) -> tuple[str, dict[str, float] | None]:
    by_id = {m.id: m for m in models}
    default_id = fallback_model if fallback_model in by_id else models[0].id
    visible = list(models)

    while True:
        shown = visible[:_PAGE_LIMIT]
        out.write(f"\nDiscovered {len(models)} model(s)")
        if len(visible) != len(models):
            out.write(f" (showing {len(shown)} matching)")
        elif len(models) > _PAGE_LIMIT:
            out.write(f" (showing first {_PAGE_LIMIT}; type text to filter)")
        out.write(":\n")
        for idx, m in enumerate(shown, start=1):
            out.write(_format_model_line(idx, m) + "\n")
        out.write("   0. Enter model ID manually\n")
        out.flush()

        raw = ask(
            f"Select model [1-{len(shown)}, filter/model ID, 0=manual, default={default_id}]: "
        ).strip()
        if not raw:
            picked = by_id.get(default_id)
            return default_id, (picked.pricing if picked else None)
        if raw == "0":
            manual = ask(f"Default model [{fallback_model}]: ").strip() or fallback_model
            picked = by_id.get(manual)
            return manual, (picked.pricing if picked else None)
        if raw.isdigit():
            num = int(raw)
            if 1 <= num <= len(shown):
                picked = shown[num - 1]
                return picked.id, picked.pricing
            out.write(f"Enter 1-{len(shown)} or 0.\n")
            out.flush()
            continue
        if raw in by_id:
            picked = by_id[raw]
            return picked.id, picked.pricing
        low = raw.lower()
        filtered = [m for m in models if low in m.id.lower() or (m.name and low in m.name.lower())]
        if len(filtered) == 1:
            picked = filtered[0]
            out.write(f"Matched {picked.id}\n")
            out.flush()
            return picked.id, picked.pricing
        if filtered:
            visible = filtered
            default_id = filtered[0].id
            continue
        return raw, None


def _parse_manual_pricing(raw: str) -> tuple[float, float, float] | None:
    parts = [p.strip() for p in raw.replace(" ", ",").split(",") if p.strip()]
    if len(parts) not in (2, 3):
        return None
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 for n in nums):
        return None
    if len(nums) == 2:
        uncached, output = nums
        cached = round(uncached * 0.1, 6)
    else:
        uncached, cached, output = nums
    return uncached, cached, output


def run_provider_wizard(
    *,
    preset: str | None = None,
    input_fn: Callable[[str], str] | None = None,
    secret_fn: Callable[[str], str] | None = None,
    fetch_models_fn: Callable[..., tuple[list[DiscoveredModel], str | None]] | None = None,
    resolve_pricing_fn: Callable[..., tuple[Any, str, str | None]] | None = None,
    out: TextIO | None = None,
    workspace_root: str | None = None,
) -> dict[str, Any] | None:
    """Run an interactive Pi/OpenCode-style provider configuration wizard."""
    stream = out or sys.stdout
    ask, ask_secret = _make_prompt_readers(input_fn, secret_fn, stream)
    model_fetcher = fetch_models_fn or fetch_provider_models
    pricing_resolver = resolve_pricing_fn or resolve_or_fetch_pricing

    status = list_configured_providers(workspace_root=workspace_root)
    cfg = load_config(workspace_root=workspace_root, scope="effective")
    creds = load_credentials()
    toml_providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    configured_names = {p["name"] for p in status.get("providers", [])}
    custom_configured = [n for n in toml_providers if n not in PROVIDER_PRESETS]

    chosen = preset.strip() if isinstance(preset, str) and preset.strip() else None
    if chosen is None:
        chosen = _choose_provider_interactive(
            ask,
            stream,
            configured_names=configured_names,
            default_provider=status.get("default_provider"),
            custom_configured=custom_configured,
        )
        if chosen is None:
            return None

    try:
        is_custom = chosen == "custom"
        if is_custom:
            while True:
                name_raw = ask("Provider name (e.g. my-relay): ").strip()
                if name_raw and "/" not in name_raw and not any(ch.isspace() for ch in name_raw):
                    name = name_raw
                    break
                stream.write("Provider name must be non-empty without spaces or '/'.\n")
                stream.flush()

            existing_entry = (
                toml_providers.get(name) if isinstance(toml_providers.get(name), dict) else {}
            )
            stream.write("\nWire protocol:\n")
            for idx, (proto_id, desc, _) in enumerate(_CUSTOM_PROTOCOLS, start=1):
                stream.write(f"  {idx}. {proto_id:<18} — {desc}\n")
            stream.flush()
            proto_raw = ask("Protocol [1-4, default 1]: ").strip()
            proto_idx = int(proto_raw) - 1 if proto_raw.isdigit() else 0
            if not (0 <= proto_idx < len(_CUSTOM_PROTOCOLS)):
                proto_idx = 0
            protocol, _, fallback_model = _CUSTOM_PROTOCOLS[proto_idx]
            if existing_entry.get("protocol"):
                protocol = str(existing_entry["protocol"])

            existing_base = str(existing_entry.get("api_base") or "")
            while True:
                base_prompt = (
                    f"API Base URL [{existing_base}]: "
                    if existing_base
                    else "API Base URL (e.g. https://relay.example.com/v1): "
                )
                api_base = ask(base_prompt).strip() or existing_base
                if api_base:
                    break
                stream.write("API Base URL is required.\n")
                stream.flush()
            fallback_model = str(existing_entry.get("default_model") or fallback_model)
            preset_obj = None
        else:
            name = chosen
            preset_obj = PROVIDER_PRESETS.get(name)
            existing_entry = (
                toml_providers.get(name) if isinstance(toml_providers.get(name), dict) else {}
            )
            protocol = str(
                existing_entry.get("protocol")
                or (preset_obj.protocol if preset_obj else "openai_chat")
            )
            d_base = str(
                existing_entry.get("api_base") or (preset_obj.api_base if preset_obj else "")
            )
            fallback_model = str(
                existing_entry.get("default_model")
                or (preset_obj.default_model if preset_obj else "gpt-4o")
            )
            api_base = ask(f"API Base URL [{d_base}]: ").strip() or d_base
            while not api_base:
                api_base = ask("API Base URL (required): ").strip()

        is_local = api_base.startswith(("http://127.0.0.1", "http://localhost", "http://0.0.0.0"))
        key_required = False if (preset_obj and not preset_obj.requires_key) or is_local else True

        # Prompt API Key BEFORE fetching /models so authenticated endpoints can return models.
        existing_key = creds.get(name, "")
        entered_key = ""
        while True:
            if existing_key:
                k_prompt = f"API Key [Enter to keep {mask_secret(existing_key)}]: "
            elif not key_required:
                k_prompt = "API Key (optional for local/self-hosted, Enter to skip): "
            else:
                k_prompt = "API Key (saved locally with chmod 0600, input hidden): "
            entered_key = ask_secret(k_prompt).strip()
            if entered_key or existing_key or not key_required:
                break
            retry = ask("No API key entered. Retry entering API key? [y/N]: ").strip().lower()
            if retry not in ("y", "yes"):
                break

        effective_key = entered_key or existing_key

        # Auto-fetch available models from provider /models before falling back to manual entry.
        stream.write(f"Fetching models from {api_base}...\n")
        stream.flush()
        discovered, fetch_err = model_fetcher(
            protocol=protocol, api_base=api_base, api_key=effective_key
        )
        discovered_pricing: dict[str, float] | None = None
        if discovered:
            default_model, discovered_pricing = _select_model_from_discovery(
                ask, stream, models=discovered, fallback_model=fallback_model
            )
        else:
            if fetch_err:
                stream.write(
                    f"Model auto-discovery skipped ({fetch_err}); enter model ID manually.\n"
                )
                stream.flush()
            default_model = ask(f"Default model [{fallback_model}]: ").strip() or fallback_model

        # Billing mode
        if is_custom or not preset_obj:
            stream.write("\nBilling mode:\n")
            for idx, (b_id, b_desc) in enumerate(_BILLING_MODES, start=1):
                stream.write(f"  {idx}. {b_id:<14} — {b_desc}\n")
            stream.flush()
            b_raw = ask("Billing mode [1-3, default 1]: ").strip()
            b_idx = int(b_raw) - 1 if b_raw.isdigit() else 0
            if not (0 <= b_idx < len(_BILLING_MODES)):
                b_idx = 0
            billing_mode = _BILLING_MODES[b_idx][0]
            profile = "local-vllm" if billing_mode == "self_hosted" else "frontier-cloud"
        else:
            billing_mode = str(existing_entry.get("billing_mode") or preset_obj.billing_mode)
            profile = str(existing_entry.get("profile") or preset_obj.profile)

        # Auto-resolve / fetch model pricing when not self_hosted
        pricing_summary = "self_hosted ($0)"
        pricing_source = "self_hosted"
        if billing_mode != "self_hosted":
            stream.write(f"Resolving pricing for '{default_model}'...\n")
            stream.flush()
            rates, p_source, p_note = pricing_resolver(
                default_model,
                discovered_pricing=discovered_pricing,
                billing_mode=billing_mode,
                fetch_remote=True,
                workspace_root=workspace_root,
            )
            pricing_source = p_source
            if p_source != "estimated_ratio":
                pricing_summary = (
                    f"${rates.p_uncached:.4g} in / ${rates.p_cached:.4g} cached / "
                    f"${rates.p_output:.4g} out per MTok ({p_source})"
                )
                stream.write(f"Pricing: {pricing_summary}\n")
                stream.flush()
            else:
                hint = f" ({p_note})" if p_note else ""
                stream.write(
                    f"No catalog price found for '{default_model}'{hint}; "
                    "using ratio gating (USD spend shows n/a).\n"
                )
                stream.flush()
                custom_p = ask(
                    "Optional custom price $/MTok (uncached,cached,output e.g. 0.27,0.07,1.10; Enter to skip): "
                ).strip()
                if custom_p:
                    parsed_p = _parse_manual_pricing(custom_p)
                    if parsed_p is not None:
                        u_p, c_p, o_p = parsed_p
                        save_pricing_override(
                            default_model,
                            p_uncached=u_p,
                            p_cached=c_p,
                            p_output=o_p,
                            scope="user",
                            workspace_root=workspace_root,
                        )
                        pricing_source = "user_override"
                        pricing_summary = f"${u_p:.4g} in / ${c_p:.4g} cached / ${o_p:.4g} out per MTok (user_override)"
                    else:
                        stream.write("Invalid price format; skipped override.\n")
                        stream.flush()
                        pricing_summary = "estimated_ratio (USD=n/a)"
                else:
                    pricing_summary = "estimated_ratio (USD=n/a)"

        default_ans = ask(f"Set '{name}' as default provider? [Y/n]: ").strip().lower()
        set_default = default_ans in ("", "y", "yes")
    except (EOFError, KeyboardInterrupt):
        stream.write("\nCancelled.\n")
        stream.flush()
        return None

    saved = save_provider_config(
        name,
        protocol=protocol,
        api_base=api_base,
        default_model=default_model,
        profile=profile,
        billing_mode=billing_mode,
        api_key=entered_key or None,
        set_default=set_default,
        scope="user",
        workspace_root=workspace_root,
    )

    key_display = mask_secret(effective_key) if effective_key else "(none)"
    stream.write(
        "\n"
        f"Saved provider '{name}' {'(default)' if set_default else ''}\n"
        f"  protocol:    {protocol}\n"
        f"  api_base:    {saved['api_base']}\n"
        f"  model:       {default_model}\n"
        f"  pricing:     {pricing_summary}\n"
        f"  profile:     {profile}  |  billing: {billing_mode}\n"
        f"  api_key:     {key_display}\n"
        f"  config:      {saved['config_path']}\n"
        f"  credentials: {saved['credentials_path']}\n"
        "\nTry it now:\n" + ("  tobi\n" if set_default else f"  tobi --provider {name}\n")
    )
    stream.flush()
    return {
        "provider": name,
        "protocol": protocol,
        "api_base": saved["api_base"],
        "default_model": default_model,
        "profile": profile,
        "billing_mode": billing_mode,
        "pricing_source": pricing_source,
        "is_default": set_default,
        "has_key": bool(effective_key),
    }


__all__ = ["format_provider_status", "run_provider_wizard"]
