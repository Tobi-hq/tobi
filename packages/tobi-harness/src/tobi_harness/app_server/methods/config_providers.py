"""Config, provider, pricing, and MCP server RPC handlers."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Any

from ...errors import (
    invalid_params,
)
from ...paths import config_path, tobi_home

_VALID_SKILL_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


class ConfigProviderMethodsMixin:
    """RPC handlers for ``config.*``, ``provider.*``, and ``pricing.*`` operations."""

    # ------------------------------------------------------------------
    # §7.4 config.*
    # ------------------------------------------------------------------
    async def _rpc_config_get(self, params: dict[str, Any]) -> dict[str, Any]:
        key = params.get("key")
        scope = params.get("scope", "effective")
        cfg = self._read_config(scope)
        if key:
            return {"key": key, "value": cfg.get(key), "scope": scope}
        return {"config": _redact(cfg), "scope": scope}

    async def _rpc_config_set(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers.store import dumps_toml

        key = params["key"]
        value = params.get("value")
        scope = params.get("scope", "user")
        path = config_path(scope, self.default_workspace)
        path.parent.mkdir(parents=True, exist_ok=True)
        cfg = self._read_toml(path)
        cfg[key] = value
        path.write_text(dumps_toml(cfg), encoding="utf-8")
        if key == "pricing":
            self._reload_pricing_state()
        # Static-prefix / toolset-affecting keys require a new thread.
        requires_new_thread = key in {
            "model",
            "profile",
            "mcp",
            "plugins",
            "append_system_prompt",
            "ui.intelligent_ui",
            "ui.inline_glossary",
            "tools.ptc_enabled",
        }
        return {"key": key, "value": value, "requires_new_thread": requires_new_thread}

    async def _rpc_provider_list(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers import (
            PROVIDER_PRESETS,
            list_configured_providers,
            load_all_oauth_tokens,
            load_config,
            load_credentials,
        )
        from ...providers.store import _VALID_PROTOCOLS

        if hasattr(self, "_ensure_stable_plugins_loaded"):
            await self._ensure_stable_plugins_loaded()

        ws = params.get("workspace_root") or self.default_workspace
        status = list_configured_providers(workspace_root=ws)
        prov_mgr = getattr(self, "provider_plugins", None)
        protocols = prov_mgr.list_protocols() if prov_mgr is not None else []
        allowed_proto_ids = set(_VALID_PROTOCOLS) | {
            str(p.get("id") or "").strip().lower() for p in protocols if p.get("id")
        }
        if prov_mgr is not None:
            status["protocols"] = protocols
            cfg = load_config(workspace_root=ws, scope="effective")
            oauth_map = load_all_oauth_tokens()
            api_creds = load_credentials()
            plugin_items = prov_mgr.list_plugin_providers(
                cfg=cfg,
                oauth_map=oauth_map,
                api_creds=api_creds,
            )
            plugin_by_name = {item["name"]: item for item in plugin_items}
        else:
            plugin_items = []
            plugin_by_name = {}

        merged_providers: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for raw_item in status.get("providers", []):
            item = dict(raw_item)
            name = str(item.get("name") or "")
            seen_names.add(name)
            p_override = plugin_by_name.get(name)
            if p_override is not None:
                merged_providers.append(p_override)
                continue
            is_preset = name in PROVIDER_PRESETS
            proto = str(item.get("protocol") or "openai_chat")
            item["source"] = "builtin" if is_preset else "custom"
            item["plugin_id"] = None
            item["plugin_name"] = None
            item["auth_modes"] = (
                ["none"] if is_preset and not PROVIDER_PRESETS[name].requires_key else ["api_key"]
            )
            item["auth_state"] = {
                "authenticated": bool(item.get("has_key")),
                "mode": "api_key" if item.get("has_key") else None,
                "account_id": None,
                "account_label": None,
                "expires_at": None,
                "needs_reauth": False,
            }
            if proto not in allowed_proto_ids:
                item["missing_protocol_plugin"] = True
            merged_providers.append(item)

        for p_item in plugin_items:
            if p_item["name"] not in seen_names:
                merged_providers.append(p_item)

        status["providers"] = merged_providers
        return status

    async def _rpc_provider_set(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers import (
            PROVIDER_PRESETS,
            save_provider_config,
        )

        if hasattr(self, "_ensure_stable_plugins_loaded"):
            await self._ensure_stable_plugins_loaded()

        name = params.get("name")
        if not name or not isinstance(name, str):
            raise invalid_params("provider name is required")

        prov_mgr = getattr(self, "provider_plugins", None)
        protocols = prov_mgr.list_protocols() if prov_mgr is not None else []
        allowed_proto_ids = {
            str(p.get("id") or "").strip().lower() for p in protocols if p.get("id")
        }
        plugin_meta = (
            self.plugin_host.get_provider_meta(name) if hasattr(self, "plugin_host") else None
        )
        preset = PROVIDER_PRESETS.get(name)

        default_plugin_proto = None
        if plugin_meta is not None:
            default_plugin_proto = (
                plugin_meta.get("protocol_id")
                if plugin_meta.get("mode") == "custom_transport" and plugin_meta.get("protocol_id")
                else plugin_meta.get("protocol")
            )
        protocol = (
            params.get("protocol")
            or default_plugin_proto
            or (preset.protocol if preset else "openai_chat")
        )
        proto_meta = (
            self.plugin_host.get_protocol_meta(str(protocol))
            if hasattr(self, "plugin_host")
            else None
        )
        api_base = (
            params.get("api_base")
            or (plugin_meta.get("default_api_base") if plugin_meta else "")
            or (proto_meta.get("default_api_base") if proto_meta else "")
            or (preset.api_base if preset else "")
        )
        if not api_base and plugin_meta is not None:
            api_base = f"plugin://{name}"
        if not api_base and proto_meta is not None:
            api_base = f"plugin-protocol://{protocol}"
        if not api_base:
            raise invalid_params("api_base is required for custom provider")
        try:
            saved = save_provider_config(
                name,
                protocol=protocol,
                api_base=api_base,
                default_model=params.get("default_model")
                or params.get("model")
                or (plugin_meta.get("default_model") if plugin_meta else "")
                or (preset.default_model if preset else ""),
                profile=params.get("profile")
                or (plugin_meta.get("profile") if plugin_meta else None)
                or (preset.profile if preset else None),
                billing_mode=params.get("billing_mode")
                or (plugin_meta.get("billing_mode") if plugin_meta else None)
                or (preset.billing_mode if preset else None),
                api_key_env=params.get("api_key_env"),
                api_key=params.get("api_key"),
                set_default=bool(params.get("set_default", False)),
                scope=params.get("scope", "user"),
                workspace_root=params.get("workspace_root") or self.default_workspace,
                allowed_protocols=allowed_proto_ids,
            )
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        ws = params.get("workspace_root") or self.default_workspace
        return {"saved": saved, "status": await self._rpc_provider_list({"workspace_root": ws})}

    async def _rpc_provider_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers import remove_provider_config

        if hasattr(self, "_ensure_stable_plugins_loaded"):
            await self._ensure_stable_plugins_loaded()

        name = params.get("name")
        if not name or not isinstance(name, str):
            raise invalid_params("provider name is required")
        plugin_meta = (
            self.plugin_host.get_provider_meta(name) if hasattr(self, "plugin_host") else None
        )
        if plugin_meta is not None and not params.get("force"):
            raise invalid_params(
                f"Provider {name!r} is managed by plugin {plugin_meta.get('plugin_id')!r}; disable or uninstall the plugin to remove it."
            )
        try:
            removed = remove_provider_config(
                name,
                remove_credential=bool(params.get("remove_credential", True)),
                scope=params.get("scope", "user"),
                workspace_root=params.get("workspace_root") or self.default_workspace,
            )
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        ws = params.get("workspace_root") or self.default_workspace
        return {"removed": removed, "status": await self._rpc_provider_list({"workspace_root": ws})}

    async def _fetch_and_cache_provider_models(
        self,
        params: dict[str, Any],
        *,
        timeout_s: float = 8.0,
    ) -> tuple[str | None, str, str, list[Any], str | None, int]:

        from ...providers import (
            PROVIDER_PRESETS,
            cache_discovered_models,
            fetch_provider_models,
            load_config,
            load_credentials,
        )

        ws = params.get("workspace_root") or self.default_workspace
        cfg = load_config(workspace_root=ws, scope="effective")
        creds = load_credentials()
        prov_name = params.get("provider") or cfg.get("default_provider")
        provs = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
        entry = provs.get(prov_name) if prov_name and isinstance(provs.get(prov_name), dict) else {}
        preset = PROVIDER_PRESETS.get(prov_name) if prov_name else None

        if hasattr(self, "_ensure_stable_plugins_loaded"):
            await self._ensure_stable_plugins_loaded()
        prov_mgr = getattr(self, "provider_plugins", None)
        if prov_name and hasattr(self, "plugin_host") and prov_mgr is not None:
            pmeta = self.plugin_host.get_provider_meta(str(prov_name))
            if pmeta is not None:
                p_proto = str(
                    pmeta.get("protocol_id")
                    if pmeta.get("mode") == "custom_transport" and pmeta.get("protocol_id")
                    else pmeta.get("protocol") or "openai_responses"
                )
                p_base = str(entry.get("api_base") or pmeta.get("default_api_base") or "")
                try:
                    p_models = await prov_mgr.list_plugin_provider_models(str(prov_name))
                except Exception as exc:  # noqa: BLE001
                    return prov_name, p_proto, p_base, [], str(exc), 0
                cached = (
                    cache_discovered_models(p_models, provider=str(prov_name)) if p_models else 0
                )
                if cached > 0:
                    self._reload_pricing_state()
                return prov_name, p_proto, p_base, p_models, None, cached

        protocol = (
            params.get("protocol")
            or entry.get("protocol")
            or (preset.protocol if preset else "openai_chat")
        )
        api_base = (
            params.get("api_base") or entry.get("api_base") or (preset.api_base if preset else "")
        )
        api_key = (
            params.get("api_key")
            or (creds.get(prov_name, "") if prov_name else "")
            or str(entry.get("api_key") or "")
        )

        if hasattr(self, "plugin_host") and prov_mgr is not None:
            proto_meta = self.plugin_host.get_protocol_meta(str(protocol))
            if proto_meta is not None:
                try:
                    p_models = await prov_mgr.list_protocol_models(
                        str(protocol), api_base=api_base, api_key=api_key
                    )
                except Exception as exc:  # noqa: BLE001
                    return prov_name, str(protocol), api_base, [], str(exc), 0
                cached = cache_discovered_models(p_models, provider=prov_name) if p_models else 0
                if cached > 0:
                    self._reload_pricing_state()
                return prov_name, str(protocol), api_base, p_models, None, cached

        if not api_base:
            return prov_name, protocol, api_base, [], "missing api_base", 0

        models, err = await asyncio.to_thread(
            fetch_provider_models,
            protocol=protocol,
            api_base=api_base,
            api_key=api_key,
            timeout_s=timeout_s,
        )
        cached = 0
        if models:
            cached = cache_discovered_models(models, provider=prov_name)
            if cached > 0:
                self._reload_pricing_state()
        return prov_name, protocol, api_base, models, err, cached

    async def _rpc_provider_models(self, params: dict[str, Any]) -> dict[str, Any]:
        from dataclasses import asdict

        from ...providers import load_pricing_cache, resolve_model_capabilities

        (
            prov_name,
            protocol,
            api_base,
            models,
            err,
            _cached,
        ) = await self._fetch_and_cache_provider_models(params)
        cache = load_pricing_cache()
        out_models: list[dict[str, Any]] = []
        for m in models:
            row = asdict(m)
            inline_cap = row.get("capabilities")
            if isinstance(inline_cap, dict):
                row["capabilities_spec"] = inline_cap
                row["capabilities_source"] = "provider_models"
            else:
                resolved_cap = resolve_model_capabilities(
                    m.id,
                    provider=prov_name,
                    cache=cache,
                )
                row["capabilities_spec"] = resolved_cap["capabilities_spec"]
                row["capabilities_source"] = resolved_cap["capabilities_source"]
            out_models.append(row)
        return {
            "provider": prov_name,
            "protocol": protocol,
            "api_base": api_base,
            "models": out_models,
            "error": err,
        }

    # ------------------------------------------------------------------
    # §7.4b Provider Plugin OAuth / Device-Code Auth RPCs (provider.auth.*)
    # ------------------------------------------------------------------
    async def _rpc_provider_auth_start(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider") or "").strip()
        if not provider:
            raise invalid_params("provider is required")
        mode = params.get("mode")
        try:
            return await self.provider_plugins.auth_start(
                provider, mode=str(mode) if mode else None
            )
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc

    async def _rpc_provider_auth_poll(self, params: dict[str, Any]) -> dict[str, Any]:
        flow_id = str(params.get("flow_id") or "").strip()
        if not flow_id:
            raise invalid_params("flow_id is required")
        try:
            return await self.provider_plugins.auth_poll(flow_id)
        except KeyError as exc:
            raise invalid_params(str(exc)) from exc

    async def _rpc_provider_auth_complete(self, params: dict[str, Any]) -> dict[str, Any]:
        flow_id = str(params.get("flow_id") or "").strip()
        if not flow_id:
            raise invalid_params("flow_id is required")
        code = params.get("code")
        redirect_url = params.get("redirect_url")
        if not code and not redirect_url:
            raise invalid_params("code or redirect_url is required")
        try:
            return await self.provider_plugins.auth_complete(
                flow_id,
                code=str(code) if code is not None else None,
                redirect_url=str(redirect_url) if redirect_url is not None else None,
            )
        except (KeyError, ValueError, RuntimeError) as exc:
            raise invalid_params(str(exc)) from exc

    async def _rpc_provider_auth_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        flow_id = str(params.get("flow_id") or "").strip()
        if not flow_id:
            raise invalid_params("flow_id is required")
        return await self.provider_plugins.auth_cancel(flow_id)

    async def _rpc_provider_auth_logout(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider") or "").strip()
        if not provider:
            raise invalid_params("provider is required")
        ws = params.get("workspace_root") or self.default_workspace
        res = await self.provider_plugins.auth_logout(provider)
        status = await self._rpc_provider_list({"workspace_root": ws})
        return {**res, "status": status}

    async def _rpc_provider_auth_status(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider") or "").strip()
        if not provider:
            raise invalid_params("provider is required")
        return await self.provider_plugins.auth_status(provider)

    async def _rpc_provider_quota(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers import load_config

        provider = str(params.get("provider") or "").strip()
        if not provider:
            tid = str(params.get("thread_id") or "").strip()
            if tid:
                st = self.threads.get(tid)
                if st is not None and getattr(st, "provider", None):
                    provider = str(st.provider).strip()
                else:
                    row = self.store.get_thread(tid)
                    if row and row.get("provider"):
                        provider = str(row["provider"]).strip()
        if not provider:
            ws = params.get("workspace_root") or self.default_workspace
            cfg = load_config(workspace_root=ws, scope="effective")
            provider = str(cfg.get("default_provider") or "").strip()
        if not provider:
            return {"provider_id": "", "supported": False, "source": "none", "windows": []}
        return await self.provider_plugins.get_quota(
            provider,
            force_refresh=bool(params.get("force_refresh", False)),
        )

    def _reload_pricing_state(self) -> None:
        from ...providers import load_pricing_overrides

        if hasattr(self.pricing_resolver, "_user"):
            self.pricing_resolver._user = load_pricing_overrides(self.default_workspace)
        if hasattr(self.pricing_resolver, "reload_remote"):
            self.pricing_resolver.reload_remote()
        for st in getattr(self, "threads", {}).values():
            st.cost_model.set_model(st.model)
            st.engine.config.context_budget = self._config_for(
                st.profile_name,
                model=st.model,
                provider=st.provider,
                workspace_root=st.workspace_root,
            ).context_budget

    def _resolve_model_pricing_payload(
        self,
        model: str,
        workspace_root: str | None,
        billing_mode: str = "pay_as_you_go",
        *,
        provider: str | None = None,
    ) -> dict[str, Any]:
        from tobi_core.cost import PricingResolver, normalize_model_name

        from ...paths import pricing_cache_path
        from ...providers import (
            load_pricing_overrides,
            resolve_model_capabilities,
            resolve_model_limits,
        )

        user_overrides = load_pricing_overrides(workspace_root=workspace_root)
        cache_path = pricing_cache_path()
        gateway_live = getattr(self.pricing_resolver, "_gateway", None)
        eff_rates, eff_source = PricingResolver(
            user_overrides=user_overrides,
            remote_cache_path=cache_path,
            gateway_live=gateway_live,
        ).resolve(model, billing_mode)  # type: ignore[arg-type]
        synced_rates, synced_source = PricingResolver(
            user_overrides={},
            remote_cache_path=cache_path,
            gateway_live=gateway_live,
        ).resolve(model, billing_mode)  # type: ignore[arg-type]
        norm = normalize_model_name(model)
        override_key = (
            model if model in user_overrides else (norm if norm in user_overrides else None)
        )
        limits = resolve_model_limits(
            model,
            provider=provider,
            workspace_root=workspace_root,
        )
        caps = resolve_model_capabilities(
            model,
            provider=provider,
        )
        return {
            "model": model,
            "pricing_source": eff_source,
            "rates": eff_rates.model_dump(),
            "has_user_override": eff_source == "user_override",
            "user_override_key": override_key,
            "user_override_rates": (
                eff_rates.model_dump() if eff_source == "user_override" else None
            ),
            "synced_source": synced_source,
            "synced_rates": (
                None if synced_source == "estimated_ratio" else synced_rates.model_dump()
            ),
            "context_window": limits["context_window"],
            "max_input_tokens": limits["max_input_tokens"],
            "max_output_tokens": limits["max_output_tokens"],
            "limits_source": limits["limits_source"],
            "has_user_limits_override": limits["has_user_override"],
            "user_limits_override_key": limits["user_override_key"],
            "user_override_limits": limits["user_override_limits"],
            "synced_limits_source": limits["synced_source"],
            "synced_limits": limits["synced_limits"],
            "synced_capabilities": caps["capabilities_spec"],
            "capabilities_source": caps["capabilities_source"],
        }

    async def _rpc_pricing_get(self, params: dict[str, Any]) -> dict[str, Any]:

        from ...paths import pricing_cache_path
        from ...providers import refresh_pricing_cache

        model = str(params.get("model") or "").strip()
        if not model:
            raise invalid_params("model is required")
        ws = params.get("workspace_root") or self.default_workspace
        billing_mode = str(params.get("billing_mode") or "pay_as_you_go")
        provider = str(params.get("provider") or "").strip() or None
        auto_fetch = bool(params.get("auto_fetch", False))

        if auto_fetch:
            cache_missing = not pricing_cache_path().exists()
            tasks: list[Any] = []
            if cache_missing:
                tasks.append(asyncio.to_thread(refresh_pricing_cache, timeout_s=5.0))
            if provider and (
                cache_missing
                or self._resolve_model_pricing_payload(
                    model, ws, billing_mode, provider=provider
                ).get("synced_limits_source")
                is None
            ):
                tasks.append(
                    self._fetch_and_cache_provider_models(
                        {"provider": provider, "workspace_root": ws},
                        timeout_s=4.0,
                    )
                )
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
                self._reload_pricing_state()

        return self._resolve_model_pricing_payload(model, ws, billing_mode, provider=provider)

    async def _rpc_pricing_refresh(self, params: dict[str, Any]) -> dict[str, Any]:

        from ...providers import refresh_pricing_cache

        ws = params.get("workspace_root") or self.default_workspace
        model = params.get("model")
        provider = str(params.get("provider") or "").strip() or None

        tasks: list[Any] = [asyncio.to_thread(refresh_pricing_cache)]
        if provider:
            tasks.append(
                self._fetch_and_cache_provider_models(
                    {"provider": provider, "workspace_root": ws},
                    timeout_s=6.0,
                )
            )
        results = await asyncio.gather(*tasks, return_exceptions=True)

        count = 0
        info: str | None = None
        remote_res = results[0]
        if isinstance(remote_res, tuple) and len(remote_res) == 2:
            count, info = int(remote_res[0] or 0), remote_res[1]
        elif isinstance(remote_res, Exception):
            info = str(remote_res)

        if provider and len(results) > 1 and isinstance(results[1], tuple):
            _, _, _, prov_models, _, prov_cached = results[1]
            if prov_models:
                if count <= 0:
                    count = len(prov_models)
                prov_note = f"provider:{prov_cached}"
                info = f"{info}+{prov_note}" if info else prov_note

        self._reload_pricing_state()
        out: dict[str, Any] = {"entries": count, "info": info}
        if model:
            out.update(self._resolve_model_pricing_payload(str(model), ws, provider=provider))
        return out

    async def _rpc_pricing_capabilities(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...paths import pricing_cache_path
        from ...providers import (
            load_pricing_cache,
            refresh_pricing_cache,
            resolve_model_capabilities,
        )

        provider = str(params.get("provider") or "").strip() or None
        raw_models = params.get("models")
        if not isinstance(raw_models, list):
            raise invalid_params("models list is required")
        auto_fetch = bool(params.get("auto_fetch", False))
        if auto_fetch and not pricing_cache_path().exists():
            try:
                await asyncio.to_thread(refresh_pricing_cache, timeout_s=5.0)
                self._reload_pricing_state()
            except Exception:  # noqa: BLE001
                pass

        cache = load_pricing_cache()
        out: dict[str, dict[str, Any]] = {}
        seen: set[str] = set()
        for item in raw_models[:500]:
            mid = str(item or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            resolved = resolve_model_capabilities(mid, provider=provider, cache=cache)
            out[mid] = {
                "spec": resolved["capabilities_spec"],
                "source": resolved["capabilities_source"],
            }
        return {"capabilities": out}

    def _read_config(self, scope: str) -> dict[str, Any]:
        from ...providers.store import load_config

        return load_config(workspace_root=self.default_workspace, scope=scope)

    def _read_toml(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        try:
            import tomllib

            return tomllib.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    # ------------------------------------------------------------------
    # §7.4 extensions / remote / worktree / doctor
    # ------------------------------------------------------------------
    def _mcp_merged_servers(self, ws_root: str | None = None) -> list[dict[str, Any]]:
        ws = str(ws_root or self.default_workspace or "").strip()
        by_name: dict[str, dict[str, Any]] = {}
        scope_paths: list[tuple[str, Path]] = [("user", config_path("user"))]
        if ws:
            scope_paths.append(("project", config_path("workspace", ws)))
        for scope_label, cfg_p in scope_paths:
            cfg = self._read_toml(cfg_p)
            mcp_tbl = cfg.get("mcp")
            if not isinstance(mcp_tbl, dict):
                continue
            for raw_name, entry in mcp_tbl.items():
                if not isinstance(entry, dict):
                    continue
                sname = str(raw_name)
                enabled = bool(entry.get("enabled", True))
                transport = str(entry.get("transport") or ("http" if entry.get("url") else "stdio"))
                env_dict = entry.get("env") if isinstance(entry.get("env"), dict) else {}
                rec: dict[str, Any] = {
                    "name": sname,
                    "transport": transport,
                    "env_keys": sorted(str(k) for k in env_dict.keys()),
                    "enabled": enabled,
                    "scope": scope_label,
                    "source": "config",
                    "status": "configured" if enabled else "disabled",
                }
                if entry.get("command"):
                    rec["command"] = str(entry["command"])
                if isinstance(entry.get("args"), list):
                    rec["args"] = [str(a) for a in entry["args"]]
                if entry.get("url"):
                    rec["url"] = str(entry["url"])
                by_name[sname] = rec

        for rt in self.mcp_servers:
            if not isinstance(rt, dict):
                continue
            sname = str(rt.get("name") or "")
            if not sname:
                continue
            connected = bool(rt.get("connected", True))
            if sname in by_name:
                by_name[sname]["connected"] = connected
                if by_name[sname]["enabled"] and connected:
                    by_name[sname]["status"] = "connected"
            else:
                env_dict = rt.get("env") if isinstance(rt.get("env"), dict) else {}
                rec = {
                    "name": sname,
                    "transport": str(rt.get("transport") or ("http" if rt.get("url") else "stdio")),
                    "env_keys": list(rt.get("env_keys") or sorted(str(k) for k in env_dict.keys())),
                    "enabled": bool(rt.get("enabled", True)),
                    "scope": str(rt.get("scope") or "user"),
                    "source": "runtime",
                    "connected": connected,
                    "status": "connected" if connected else "disconnected",
                }
                if rt.get("command"):
                    rec["command"] = str(rt["command"])
                if isinstance(rt.get("args"), list):
                    rec["args"] = [str(a) for a in rt["args"]]
                if rt.get("url"):
                    rec["url"] = str(rt["url"])
                by_name[sname] = rec
        if hasattr(self, "plugin_mcp"):
            for srv in self.plugin_mcp.list_servers():
                sname = str(srv.get("name") or "")
                if sname and sname not in by_name:
                    by_name[sname] = srv
        return [by_name[k] for k in sorted(by_name)]

    def _validate_mcp_name(self, name: str) -> str:
        import re

        clean = name.strip()
        if not clean or not re.match(r"^[a-zA-Z0-9._-]+$", clean):
            raise invalid_params(f"Invalid MCP server name {name!r}; must match ^[a-zA-Z0-9._-]+$")
        return clean

    async def _rpc_mcp_list(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        ws = params.get("workspace_root") or (
            self._require_thread(str(tid)).workspace_root if tid else self.default_workspace
        )
        return {"servers": self._mcp_merged_servers(ws)}

    async def _rpc_mcp_add(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers.store import dumps_toml

        name = self._validate_mcp_name(str(params.get("name") or ""))
        transport = str(params.get("transport") or "stdio").strip().lower()
        if transport not in ("stdio", "http", "sse"):
            raise invalid_params(f"invalid MCP transport: {transport!r}")
        raw_scope = str(params.get("scope") or "user").strip().lower()
        norm_scope = "workspace" if raw_scope in ("project", "workspace") else "user"
        ws = str(params.get("workspace_root") or self.default_workspace)
        entry: dict[str, Any] = {
            "transport": transport,
            "enabled": bool(params.get("enabled", True)),
        }
        if transport == "stdio":
            cmd = str(params.get("command") or "").strip()
            if not cmd:
                raise invalid_params("command is required for stdio MCP server")
            entry["command"] = cmd
            raw_args = params.get("args")
            if isinstance(raw_args, list):
                entry["args"] = [str(a) for a in raw_args]
        else:
            url = str(params.get("url") or "").strip()
            if not url:
                raise invalid_params(f"url is required for {transport} MCP server")
            entry["url"] = url
        raw_env = params.get("env")
        if isinstance(raw_env, dict) and raw_env:
            entry["env"] = {str(k): str(v) for k, v in raw_env.items()}

        cfg_p = config_path(norm_scope, ws)
        cfg_p.parent.mkdir(parents=True, exist_ok=True)
        cfg = self._read_toml(cfg_p)
        mcp_tbl = dict(cfg.get("mcp") or {}) if isinstance(cfg.get("mcp"), dict) else {}
        mcp_tbl[name] = entry
        cfg["mcp"] = mcp_tbl
        cfg_p.write_text(dumps_toml(cfg), encoding="utf-8")
        return {
            "name": name,
            "scope": "project" if norm_scope == "workspace" else "user",
            "requires_new_thread": True,
            "apply_hint": "/reload --apply",
            "servers": self._mcp_merged_servers(ws),
        }

    async def _rpc_mcp_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers.store import dumps_toml

        name = self._validate_mcp_name(str(params.get("name") or ""))
        ws = str(params.get("workspace_root") or self.default_workspace)
        raw_scope = params.get("scope")
        candidates: list[Path]
        if raw_scope:
            norm = "workspace" if str(raw_scope).lower() in ("project", "workspace") else "user"
            candidates = [config_path(norm, ws)]
        else:
            candidates = [config_path("workspace", ws), config_path("user")]
        removed = False
        for cfg_p in candidates:
            cfg = self._read_toml(cfg_p)
            mcp_tbl = cfg.get("mcp")
            if isinstance(mcp_tbl, dict) and name in mcp_tbl:
                del mcp_tbl[name]
                cfg["mcp"] = mcp_tbl
                cfg_p.write_text(dumps_toml(cfg), encoding="utf-8")
                removed = True
                break
        if not removed:
            raise invalid_params(f"MCP server {name!r} not found")
        return {
            "name": name,
            "removed": True,
            "requires_new_thread": True,
            "apply_hint": "/reload --apply",
            "servers": self._mcp_merged_servers(ws),
        }

    async def _rpc_mcp_toggle(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers.store import dumps_toml

        name = self._validate_mcp_name(str(params.get("name") or ""))
        if "enabled" not in params:
            raise invalid_params("enabled is required")
        enabled = bool(params["enabled"])
        ws = str(params.get("workspace_root") or self.default_workspace)
        raw_scope = params.get("scope")
        if raw_scope:
            norm = "workspace" if str(raw_scope).lower() in ("project", "workspace") else "user"
            candidates = [config_path(norm, ws)]
        else:
            candidates = [config_path("workspace", ws), config_path("user")]
        found = False
        for cfg_p in candidates:
            cfg = self._read_toml(cfg_p)
            mcp_tbl = cfg.get("mcp")
            if isinstance(mcp_tbl, dict) and isinstance(mcp_tbl.get(name), dict):
                mcp_tbl[name]["enabled"] = enabled
                cfg["mcp"] = mcp_tbl
                cfg_p.write_text(dumps_toml(cfg), encoding="utf-8")
                found = True
                break
        if not found:
            raise invalid_params(f"MCP server {name!r} not found")
        return {
            "name": name,
            "enabled": enabled,
            "requires_new_thread": True,
            "apply_hint": "/reload --apply",
            "servers": self._mcp_merged_servers(ws),
        }

    # ------------------------------------------------------------------
    # §7.6 import.* (Claude Code / Codex MCP & Skills importer)
    # ------------------------------------------------------------------
    async def _rpc_import_scan(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...importers import scan_external_configs

        return scan_external_configs()

    async def _rpc_import_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...importers import apply_external_import

        raw_mcp = params.get("mcp_ids", [])
        raw_skills = params.get("skill_ids", [])
        if not isinstance(raw_mcp, list) or not isinstance(raw_skills, list):
            raise invalid_params("mcp_ids and skill_ids must be arrays")
        return apply_external_import(
            mcp_ids=[str(x) for x in raw_mcp if isinstance(x, str)],
            skill_ids=[str(x) for x in raw_skills if isinstance(x, str)],
            overwrite=bool(params.get("overwrite", False)),
        )

    # ------------------------------------------------------------------
    # §7.7 skills.* (discovered & user-managed SKILL.md skills)
    # ------------------------------------------------------------------
    def _resolve_skills_workspace(self, params: dict[str, Any]) -> str:
        raw_ws = str(params.get("workspace_root") or "").strip()
        if raw_ws:
            return raw_ws
        tid = params.get("thread_id")
        if tid:
            threads = getattr(self, "threads", {})
            st = threads.get(str(tid)) if isinstance(threads, dict) else None
            if st is not None and getattr(st, "workspace_root", None):
                return str(st.workspace_root)
        return str(self.default_workspace or "")

    def _list_skills_payload(self, ws: str) -> list[dict[str, Any]]:
        raw_skills = self._mention_discover_skills(ws)
        user_skills_root = os.path.normcase(str((tobi_home() / "skills").resolve(strict=False)))
        out: list[dict[str, Any]] = []
        for sk in raw_skills:
            meta = sk.get("metadata") or {}
            path_str = str(meta.get("path") or "")
            scope = str(meta.get("scope") or "global")
            plugin_id = sk.get("plugin_id") or None
            removable = False
            if not plugin_id and path_str:
                skill_parent = os.path.normcase(
                    str(Path(path_str).resolve(strict=False).parent.parent)
                )
                removable = skill_parent == user_skills_root
            out.append(
                {
                    "name": str(sk.get("label") or ""),
                    "ref": str(sk.get("ref") or sk.get("label") or ""),
                    "description": str(sk.get("description") or ""),
                    "scope": scope,
                    "path": path_str,
                    "plugin_id": plugin_id,
                    "removable": removable,
                }
            )
        return out

    async def _rpc_skills_list(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = self._resolve_skills_workspace(params)
        return {"skills": self._list_skills_payload(ws)}

    async def _rpc_skills_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        name = str(params.get("name") or "").strip()
        if not name or name in (".", "..") or not _VALID_SKILL_NAME_RE.match(name):
            raise invalid_params(f"Invalid skill name: {name!r}")

        skills_root = tobi_home() / "skills"
        raw_target = skills_root / name
        resolved_root = skills_root.resolve(strict=False)

        if raw_target.is_symlink():
            if raw_target.parent.resolve(strict=False) != resolved_root:
                raise invalid_params(f"User skill {name!r} not found")
            raw_target.unlink()
        else:
            resolved_target = raw_target.resolve(strict=False)
            if (
                os.path.normcase(str(resolved_target.parent))
                != os.path.normcase(str(resolved_root))
                or not resolved_target.is_dir()
                or not (resolved_target / "SKILL.md").is_file()
            ):
                raise invalid_params(f"User skill {name!r} not found")
            shutil.rmtree(resolved_target)

        ws = self._resolve_skills_workspace(params)
        return {
            "name": name,
            "removed": True,
            "requires_new_thread": True,
            "skills": self._list_skills_payload(ws),
        }


def _redact(cfg: dict[str, Any]) -> dict[str, Any]:
    redacted: dict[str, Any] = {}
    for k, v in cfg.items():
        if isinstance(v, dict):
            redacted[k] = _redact(v)
        elif isinstance(v, list):
            redacted[k] = [_redact(x) if isinstance(x, dict) else x for x in v]
        elif any(
            s in k.lower() for s in ("token", "key", "secret", "password")
        ) and not k.lower().endswith("_env"):
            redacted[k] = "***redacted***"
        else:
            redacted[k] = v
    return redacted
