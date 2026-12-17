"""Runtime facade connecting Tobi core transports to Stable Tier Provider Plugins.

Re-exports:
  * Transport wrappers from :mod:`.plugin_transports` (Tier A ``RetryingPluginNativeTransport``,
    Tier B ``PluginCustomTransport``, sync ``DeferredPluginTransport``)
  * OAuth / Device-Code / single-flight refresh flow in :mod:`.plugin_oauth`
  * ``BUILTIN_PROTOCOL_DESCRIPTORS`` & ``PluginProviderManager`` (catalog + model discovery +
    transport resolution)
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from ..plugins.manifest import encode_plugin_icon
from .discovery import DiscoveredModel
from .plugin_oauth import PluginOAuthMixin, _AuthFlow
from .plugin_transports import (
    DeferredPluginTransport,
    PluginCustomTransport,
    RetryingPluginNativeTransport,
)
from .quota import get_header_quota_snapshot, get_provider_response_headers
from .retry import ProviderError
from .store import (
    _VALID_PROTOCOLS,
    PROVIDER_PRESETS,
    load_all_oauth_tokens,
    load_config,
    load_credentials,
    load_oauth_tokens,
    save_oauth_tokens,
    summarize_oauth_state,
)
from .types import ProviderConfig, ProviderTransport

BUILTIN_PROTOCOL_DESCRIPTORS: tuple[dict[str, Any], ...] = (
    {
        "id": "openai_responses",
        "label": "OpenAI Responses",
        "source": "builtin",
        "plugin_id": None,
        "plugin_name": None,
        "default_api_base": "https://api.openai.com/v1",
        "requires_api_key": True,
    },
    {
        "id": "anthropic_messages",
        "label": "Anthropic Messages",
        "source": "builtin",
        "plugin_id": None,
        "plugin_name": None,
        "default_api_base": "https://api.anthropic.com",
        "requires_api_key": True,
    },
    {
        "id": "openai_chat",
        "label": "OpenAI Chat Completions",
        "source": "builtin",
        "plugin_id": None,
        "plugin_name": None,
        "default_api_base": "https://api.openai.com/v1",
        "requires_api_key": True,
    },
    {
        "id": "gemini",
        "label": "Google Gemini",
        "source": "builtin",
        "plugin_id": None,
        "plugin_name": None,
        "default_api_base": "https://generativelanguage.googleapis.com/v1beta",
        "requires_api_key": True,
    },
)


class PluginProviderManager(PluginOAuthMixin):
    """Coordinates provider plugin OAuth flows, catalog discovery, and transports."""

    def __init__(self, kernel: Any) -> None:
        self.kernel = kernel
        self._flows: dict[str, _AuthFlow] = {}
        self._refresh_locks: dict[str, asyncio.Lock] = {}
        self._resolve_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
        self._quota_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def _capture_loop(self) -> None:
        with contextlib.suppress(RuntimeError):
            self._loop = asyncio.get_running_loop()

    def _owner_for_provider_or_protocol(
        self, *, provider_id: str = "", protocol_id: str = ""
    ) -> str | None:
        host = self.kernel.plugin_host
        if provider_id:
            meta = host.get_provider_meta(provider_id)
            if meta:
                return str(meta.get("plugin_id") or "")
        if protocol_id:
            meta = host.get_protocol_meta(protocol_id)
            if meta:
                return str(meta.get("plugin_id") or "")
        return None

    def invalidate_cache(self, provider_id: str | None = None) -> None:
        if provider_id is None:
            self._resolve_cache.clear()
            self._quota_cache.clear()
            return
        target = provider_id.strip().lower()
        for key in [k for k in self._resolve_cache if k[0] == target]:
            self._resolve_cache.pop(key, None)
        self._quota_cache.pop(target, None)

    def mark_needs_reauth(self, provider_id: str) -> None:
        tokens = load_oauth_tokens(provider_id)
        if tokens is not None:
            updated = dict(tokens)
            updated["needs_reauth"] = True
            save_oauth_tokens(provider_id, updated)
        self.invalidate_cache(provider_id)

    async def aclose(self) -> None:
        for fid in list(self._flows.keys()):
            await self._cleanup_flow(self._flows.pop(fid))
        self._resolve_cache.clear()
        self._quota_cache.clear()

    async def _cleanup_flow(self, flow: _AuthFlow) -> None:
        if flow.expiry_task is not None and not flow.expiry_task.done():
            flow.expiry_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await flow.expiry_task
            flow.expiry_task = None
        servers = list(flow.loopback_servers)
        flow.loopback_servers.clear()
        for srv in servers:
            srv.close()
            with contextlib.suppress(Exception):
                await srv.wait_closed()

    def _plugin_settings_for(self, plugin_id: str) -> dict[str, Any]:
        if not plugin_id:
            return {}
        try:
            return self.kernel.marketplace.get_plugin_settings(plugin_id)
        except Exception:  # noqa: BLE001
            return {}

    def _plugin_icon_for(self, plugin_id: str) -> str | None:
        spec = self.kernel.plugin_host._loaded_specs.get(plugin_id)
        if spec is None:
            return None
        p_meta = spec.manifest.get("plugin") or {}
        return encode_plugin_icon(spec.plugin_dir, p_meta.get("icon"))

    # ------------------------------------------------------------------
    # Protocols & Providers Catalog
    # ------------------------------------------------------------------
    def list_builtin_protocols(self) -> list[dict[str, Any]]:
        return [dict(item) for item in BUILTIN_PROTOCOL_DESCRIPTORS]

    def list_protocols(self) -> list[dict[str, Any]]:
        out = self.list_builtin_protocols()
        for item in self.kernel.plugin_host.list_custom_protocols():
            proto_id = str(item.get("protocol_id") or "").strip().lower()
            if not proto_id:
                continue
            out.append(
                {
                    "id": proto_id,
                    "label": str(item.get("protocol_label") or proto_id),
                    "source": "plugin",
                    "plugin_id": item.get("plugin_id"),
                    "plugin_name": item.get("plugin_name"),
                    "default_api_base": str(item.get("default_api_base") or ""),
                    "requires_api_key": bool(item.get("requires_api_key", True)),
                }
            )
        return out

    def list_plugin_providers(
        self,
        *,
        cfg: dict[str, Any] | None = None,
        oauth_map: dict[str, dict[str, Any]] | None = None,
        api_creds: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        eff_cfg = cfg if cfg is not None else {}
        toml_providers = (
            eff_cfg.get("providers") if isinstance(eff_cfg.get("providers"), dict) else {}
        )
        raw_disabled = eff_cfg.get("disabled_providers")
        disabled_set = (
            {str(x).strip() for x in raw_disabled if isinstance(x, str) and x.strip()}
            if isinstance(raw_disabled, list)
            else set()
        )
        default_provider = eff_cfg.get("default_provider")
        tokens_map = oauth_map if oauth_map is not None else load_all_oauth_tokens()
        creds = api_creds if api_creds is not None else load_credentials()

        out: list[dict[str, Any]] = []
        for meta in self.kernel.plugin_host.list_providers():
            pid = str(meta.get("provider_id") or "").strip().lower()
            if not pid:
                continue
            plugin_id = str(meta.get("plugin_id") or "")
            entry = toml_providers.get(pid) if isinstance(toml_providers.get(pid), dict) else {}
            oauth_tokens = tokens_map.get(pid)
            auth_state = summarize_oauth_state(oauth_tokens)
            has_api_key = bool(creds.get(pid))
            if not auth_state["authenticated"] and has_api_key:
                auth_state = {
                    "authenticated": True,
                    "mode": "api_key",
                    "account_id": None,
                    "account_label": None,
                    "expires_at": None,
                    "needs_reauth": False,
                }
            mode = str(meta.get("mode") or "native_adapter")
            protocol = str(
                entry.get("protocol")
                or (
                    meta.get("protocol_id")
                    if mode == "custom_transport" and meta.get("protocol_id")
                    else meta.get("protocol")
                )
                or "openai_responses"
            )
            out.append(
                {
                    "name": pid,
                    "label": str(meta.get("label") or pid),
                    "protocol": protocol,
                    "api_base": str(entry.get("api_base") or meta.get("default_api_base") or ""),
                    "default_model": str(
                        entry.get("default_model") or meta.get("default_model") or ""
                    ),
                    "profile": str(entry.get("profile") or meta.get("profile") or "frontier-cloud"),
                    "billing_mode": str(
                        entry.get("billing_mode") or meta.get("billing_mode") or "pay_as_you_go"
                    ),
                    "docs_url": str(meta.get("docs_url") or ""),
                    "is_default": default_provider == pid and pid not in disabled_set,
                    "disabled": pid in disabled_set,
                    "in_config": pid in toml_providers,
                    "has_key": bool(auth_state["authenticated"] or has_api_key),
                    "key_source": (
                        "oauth" if oauth_tokens else ("credentials.json" if has_api_key else "none")
                    ),
                    "key_masked": "",
                    "source": "plugin",
                    "plugin_id": plugin_id,
                    "plugin_name": str(meta.get("plugin_name") or plugin_id),
                    "plugin_icon": self._plugin_icon_for(plugin_id),
                    "mode": mode,
                    "auth_modes": list(meta.get("auth_modes") or ["oauth_pkce"]),
                    "auth_state": auth_state,
                    "supports_model_discovery": bool(meta.get("supports_model_discovery", True)),
                    "requires_api_key": bool(meta.get("requires_api_key", True)),
                }
            )
        return out

    # ------------------------------------------------------------------
    # Model Discovery & Native Adapter / Custom Transport Resolution
    # ------------------------------------------------------------------
    async def list_plugin_provider_models(self, provider_id: str) -> list[DiscoveredModel]:
        tokens = await self.ensure_fresh_tokens(provider_id)
        creds = load_credentials()
        meta = self.kernel.plugin_host.get_provider_meta(provider_id)
        plugin_id = str(meta.get("plugin_id") or "") if meta else ""
        rows = await self.kernel.plugin_host.provider_list_models(
            provider_id=provider_id,
            tokens=tokens,
            api_base=str((meta or {}).get("default_api_base") or ""),
            api_key=creds.get(provider_id, ""),
            settings=self._plugin_settings_for(plugin_id),
        )
        return self._rows_to_discovered_models(rows)

    async def list_protocol_models(
        self, protocol_id: str, *, api_base: str = "", api_key: str = ""
    ) -> list[DiscoveredModel]:
        meta = self.kernel.plugin_host.get_protocol_meta(protocol_id)
        plugin_id = str(meta.get("plugin_id") or "") if meta else ""
        rows = await self.kernel.plugin_host.provider_list_models(
            protocol_id=protocol_id,
            api_base=api_base or str((meta or {}).get("default_api_base") or ""),
            api_key=api_key,
            settings=self._plugin_settings_for(plugin_id),
        )
        return self._rows_to_discovered_models(rows)

    @staticmethod
    def _rows_to_discovered_models(rows: list[dict[str, Any]]) -> list[DiscoveredModel]:
        out: list[DiscoveredModel] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            mid = str(row.get("id") or "").strip()
            if not mid:
                continue
            out.append(
                DiscoveredModel(
                    id=mid,
                    name=str(row.get("name") or mid),
                    context_window=row.get("context_window"),
                    max_input_tokens=row.get("max_input_tokens"),
                    max_output_tokens=row.get("max_output_tokens"),
                    pricing=row.get("pricing"),
                    capabilities=row.get("capabilities"),
                    protocol=row.get("protocol"),
                    api_base=row.get("api_base"),
                )
            )
        return out

    async def resolve_native_adapter_config(
        self,
        provider_id: str,
        *,
        model: str,
        thread_id: str = "",
        cache_key: str | None = None,
        workspace_root: str | None = None,
        force_refresh: bool = False,
    ) -> ProviderConfig:
        meta = self.kernel.plugin_host.get_provider_meta(provider_id)
        if meta is None:
            raise ProviderError(
                f"Provider {provider_id!r} is not loaded",
                status_code=401,
                retryable=False,
            )
        tokens = await self.ensure_fresh_tokens(provider_id, force_refresh=force_refresh)
        auth_modes = [str(m) for m in (meta.get("auth_modes") or [])]
        if tokens is None and "none" not in auth_modes and "api_key" not in auth_modes:
            raise ProviderError(
                f"Provider {provider_id!r} requires sign-in before sending requests.",
                status_code=401,
                retryable=False,
            )
        if tokens is None and "api_key" in auth_modes:
            api_key = load_credentials().get(provider_id, "")
            if api_key:
                tokens = {"access_token": api_key, "auth_mode": "api_key"}
            elif "none" not in auth_modes:
                raise ProviderError(
                    f"Provider {provider_id!r} requires sign-in or an API key.",
                    status_code=401,
                    retryable=False,
                )

        eff_model = (model or "").strip() or str(meta.get("default_model") or "")
        c_key = (provider_id.strip().lower(), eff_model)
        now = time.time()
        resolved_payload: dict[str, Any] | None = None
        if not force_refresh and c_key in self._resolve_cache:
            exp, cached_data = self._resolve_cache[c_key]
            if now < exp:
                resolved_payload = cached_data
            else:
                self._resolve_cache.pop(c_key, None)

        if resolved_payload is None:
            plugin_id = str(meta.get("plugin_id") or "")
            settings = self._plugin_settings_for(plugin_id)
            resolved_payload = await self.kernel.plugin_host.provider_resolve_request(
                provider_id,
                model=eff_model,
                tokens=tokens,
                settings=settings,
                thread_id=thread_id,
                cache_key=cache_key,
            )
            ttl = int(resolved_payload.get("cache_ttl_s") or 0)
            if ttl > 0:
                self._resolve_cache[c_key] = (now + min(ttl, 3600), resolved_payload)

        protocol = str(
            resolved_payload.get("protocol") or meta.get("protocol") or "openai_responses"
        )
        api_base = str(
            resolved_payload.get("api_base") or meta.get("default_api_base") or ""
        ).rstrip("/")
        headers = dict(resolved_payload.get("headers") or {})
        extra_body = dict(resolved_payload.get("extra_body") or {})
        protocol_options = dict(resolved_payload.get("protocol_options") or {})

        return ProviderConfig(
            protocol=protocol,  # type: ignore[arg-type]
            model=eff_model,
            api_key="",
            api_base=api_base,
            provider=provider_id,
            extra_headers=headers or None,
            extra_body=extra_body or None,
            protocol_options=protocol_options or None,
        )

    def _effective_provider_name(
        self,
        *,
        model: str,
        provider: str | None,
        workspace_root: str | None,
    ) -> tuple[str | None, str]:
        cfg = load_config(workspace_root=workspace_root, scope="effective")
        creds = load_credentials()
        raw_disabled = cfg.get("disabled_providers")
        disabled_set = (
            {str(x).strip() for x in raw_disabled if isinstance(x, str) and x.strip()}
            if isinstance(raw_disabled, list)
            else set()
        )
        toml_providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
        raw_default = cfg.get("default_provider")
        default_provider = (
            raw_default
            if isinstance(raw_default, str) and raw_default not in disabled_set
            else None
        )
        wire_model = (model or "").strip()
        active_provider = (
            provider.strip() if isinstance(provider, str) and provider.strip() else None
        )

        if active_provider is None and "/" in wire_model:
            prefix, rest = wire_model.split("/", 1)
            plugin_match = self.kernel.plugin_host.get_provider_meta(prefix) is not None
            if (
                prefix not in disabled_set
                and not (default_provider == "openrouter" and prefix != "openrouter")
                and (
                    prefix in toml_providers
                    or prefix in creds
                    or plugin_match
                    or (default_provider is None and prefix in PROVIDER_PRESETS)
                )
            ):
                active_provider = prefix
                wire_model = rest
        elif active_provider and wire_model.startswith(f"{active_provider}/"):
            wire_model = wire_model[len(active_provider) + 1 :]

        if active_provider is None:
            active_provider = default_provider
        return active_provider, wire_model

    async def resolve_transport(
        self,
        *,
        model: str = "",
        protocol: str | None = None,
        api_key: str | None = None,
        api_base: str | None = None,
        provider: str | None = None,
        workspace_root: str | None = None,
        thread_id: str = "",
        cache_key: str | None = None,
    ) -> tuple[ProviderConfig, ProviderTransport] | None:
        from . import make_transport, resolve_provider_config

        self._capture_loop()
        await self.kernel._ensure_stable_plugins_loaded()

        eff_provider, wire_model = self._effective_provider_name(
            model=model,
            provider=provider,
            workspace_root=workspace_root,
        )

        # Case 1: Active provider is declared by an enabled plugin.
        if eff_provider:
            pmeta = self.kernel.plugin_host.get_provider_meta(eff_provider)
            if pmeta is not None:
                mode = str(pmeta.get("mode") or "native_adapter")
                if mode == "agent_bridge":
                    raise ProviderError(
                        f"Provider {eff_provider!r} uses 'agent_bridge' mode, which is reserved for Phase 2.",
                        status_code=501,
                        retryable=False,
                    )
                cfg_map = load_config(workspace_root=workspace_root, scope="effective")
                toml_provs = (
                    cfg_map.get("providers") if isinstance(cfg_map.get("providers"), dict) else {}
                )
                entry = (
                    toml_provs.get(eff_provider)
                    if isinstance(toml_provs.get(eff_provider), dict)
                    else {}
                )
                eff_model = (
                    wire_model
                    or str(entry.get("default_model") or "").strip()
                    or str(pmeta.get("default_model") or "")
                )
                if mode == "native_adapter":
                    cfg = await self.resolve_native_adapter_config(
                        eff_provider,
                        model=eff_model,
                        thread_id=thread_id,
                        cache_key=cache_key,
                        workspace_root=workspace_root,
                    )
                    transport = RetryingPluginNativeTransport(
                        self,
                        provider_id=eff_provider,
                        model=eff_model,
                        initial_config=cfg,
                        transport_factory=make_transport,
                        thread_id=thread_id,
                        cache_key=cache_key,
                        workspace_root=workspace_root,
                    )
                    return cfg, transport
                # Tier B: custom_transport owned directly by plugin
                cfg = ProviderConfig(
                    protocol=str(
                        entry.get("protocol")
                        or pmeta.get("protocol_id")
                        or pmeta.get("protocol")
                        or eff_provider
                    ),  # type: ignore[arg-type]
                    model=eff_model,
                    api_key=load_credentials().get(eff_provider, "")
                    or str(entry.get("api_key") or ""),
                    api_base=str(entry.get("api_base") or pmeta.get("default_api_base") or ""),
                    provider=eff_provider,
                )
                return cfg, PluginCustomTransport(
                    self,
                    config=cfg,
                    provider_id=eff_provider,
                    protocol_id=str(pmeta.get("protocol_id") or ""),
                    workspace_root=workspace_root,
                )

        # Case 2: Standard config/env/preset provider (may reference a plugin custom protocol).
        prov_cfg = resolve_provider_config(
            model=model,
            protocol=protocol,  # type: ignore[arg-type]
            api_key=api_key,
            api_base=api_base,
            provider=provider,
            workspace_root=workspace_root,
        )
        if prov_cfg is None:
            return None
        if prov_cfg.protocol not in _VALID_PROTOCOLS:
            proto_meta = self.kernel.plugin_host.get_protocol_meta(prov_cfg.protocol)
            if proto_meta is None:
                raise ProviderError(
                    f"Custom protocol {prov_cfg.protocol!r} is provided by a plugin that is disabled or not installed.",
                    status_code=503,
                    retryable=False,
                )
            return prov_cfg, PluginCustomTransport(
                self,
                config=prov_cfg,
                provider_id=str(prov_cfg.provider or ""),
                protocol_id=str(prov_cfg.protocol),
                workspace_root=workspace_root,
            )
        return prov_cfg, make_transport(prov_cfg)

    async def get_quota(self, provider_id: str, *, force_refresh: bool = False) -> dict[str, Any]:
        self._capture_loop()
        pid = provider_id.strip()
        cache_key = pid.lower()
        now = time.time()
        if not force_refresh and cache_key in self._quota_cache:
            exp, cached = self._quota_cache[cache_key]
            if now < exp:
                return dict(cached)
            self._quota_cache.pop(cache_key, None)

        await self.kernel._ensure_stable_plugins_loaded()
        resp_headers = get_provider_response_headers(pid)
        header_snap = get_header_quota_snapshot(pid)

        meta = self.kernel.plugin_host.get_provider_meta(pid)
        if meta is not None:
            plugin_id = str(meta.get("plugin_id") or "")
            settings = self._plugin_settings_for(plugin_id)
            tokens: dict[str, Any] | None = None
            with contextlib.suppress(Exception):
                tokens = await self.ensure_fresh_tokens(pid)
            if tokens is None and "api_key" in [str(m) for m in (meta.get("auth_modes") or [])]:
                api_key = load_credentials().get(pid, "")
                if api_key:
                    tokens = {"access_token": api_key, "auth_mode": "api_key"}
            try:
                raw_res = await self.kernel.plugin_host.provider_get_quota(
                    pid,
                    tokens=tokens,
                    settings=settings,
                    response_headers=resp_headers,
                )
            except Exception:  # noqa: BLE001 - fall back cleanly to header snapshot if plugin fails
                raw_res = {}
            if isinstance(raw_res, dict) and raw_res.get("supported"):
                norm_windows: list[dict[str, Any]] = []
                for w in raw_res.get("windows") or []:
                    if not isinstance(w, dict) or not str(w.get("label") or "").strip():
                        continue
                    used_pct = w.get("used_percent")
                    rem_pct = w.get("remaining_percent")
                    if used_pct is None and isinstance(rem_pct, (int, float)):
                        used_pct = round(max(0.0, min(100.0, 100.0 - float(rem_pct))), 1)
                    if rem_pct is None and isinstance(used_pct, (int, float)):
                        rem_pct = round(max(0.0, min(100.0, 100.0 - float(used_pct))), 1)
                    norm_windows.append(
                        {
                            "label": str(w["label"]).strip(),
                            "used_percent": float(used_pct)
                            if isinstance(used_pct, (int, float))
                            else None,
                            "remaining_percent": float(rem_pct)
                            if isinstance(rem_pct, (int, float))
                            else None,
                            "used": float(w["used"])
                            if isinstance(w.get("used"), (int, float))
                            else None,
                            "limit": float(w["limit"])
                            if isinstance(w.get("limit"), (int, float))
                            else None,
                            "unit": str(w.get("unit") or ""),
                            "reset_at": float(w["reset_at"])
                            if isinstance(w.get("reset_at"), (int, float))
                            else None,
                            "detail": str(w["detail"]) if w.get("detail") is not None else None,
                        }
                    )
                note_val = raw_res.get("note")
                if norm_windows or note_val:
                    ttl = max(5, min(600, int(raw_res.get("cache_ttl_s") or 60)))
                    snapshot: dict[str, Any] = {
                        "provider_id": pid,
                        "supported": True,
                        "source": "plugin",
                        "plan_label": raw_res.get("plan_label"),
                        "windows": norm_windows,
                        "note": note_val,
                        "fetched_at": float(raw_res.get("fetched_at") or now),
                    }
                    self._quota_cache[cache_key] = (now + ttl, snapshot)
                    return dict(snapshot)

        if header_snap is not None:
            return header_snap

        return {
            "provider_id": pid,
            "supported": False,
            "source": "none",
            "windows": [],
            "fetched_at": now,
        }

    def has_configured_provider_plugins(self, workspace_root: str | None = None) -> bool:
        installed = [
            r
            for r in self.kernel.marketplace.list_installed()
            if r.get("enabled", True) and "providers" in (r.get("capabilities") or [])
        ]
        return bool(installed)


__all__ = [
    "BUILTIN_PROTOCOL_DESCRIPTORS",
    "DeferredPluginTransport",
    "PluginCustomTransport",
    "PluginProviderManager",
    "RetryingPluginNativeTransport",
]
