"""Task, subagent, plugin, plugin UI, theme, marketplace, sandbox, and doctor RPC handlers."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ...errors import (
    SANDBOX_BACKEND_NOT_FOUND,
    TURN_ALREADY_RUNNING,
    RpcError,
    invalid_params,
    plugin_not_found,
    plugin_permission_denied,
)
from ...plugins.manifest import encode_plugin_icon


class PluginMethodsMixin:
    """RPC handlers for ``task.*``, ``subagent.*``, ``plugin.*``, and ``marketplace.*``."""

    # ------------------------------------------------------------------
    # §7.6 Background Tasks & Async Subagents (task.*, subagent.*)
    # ------------------------------------------------------------------
    async def _rpc_task_list(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        include_finished = bool(params.get("include_finished", True))
        return {
            "tasks": self.task_manager.list_tasks(
                thread_id=str(tid) if tid else None,
                include_finished=include_finished,
            )
        }

    async def _rpc_task_logs(self, params: dict[str, Any]) -> dict[str, Any]:
        task_id = str(params.get("task_id") or "").strip()
        if not task_id:
            raise invalid_params("task_id is required")
        tail_lines = int(params.get("tail_lines") or 100)
        offset = (
            int(params["offset"]) if "offset" in params and params["offset"] is not None else None
        )
        try:
            return self.task_manager.read_logs(task_id, tail_lines=tail_lines, offset=offset)
        except KeyError as exc:
            raise invalid_params(str(exc)) from None

    async def _rpc_task_send_input(self, params: dict[str, Any]) -> dict[str, Any]:
        task_id = str(params.get("task_id") or "").strip()
        if not task_id:
            raise invalid_params("task_id is required")
        text = str(params.get("input") or "")
        try:
            return await self.task_manager.send_input(task_id, text)
        except KeyError as exc:
            raise invalid_params(str(exc)) from None

    async def _rpc_task_kill(self, params: dict[str, Any]) -> dict[str, Any]:
        task_id = str(params.get("task_id") or "").strip()
        if not task_id:
            raise invalid_params("task_id is required")
        try:
            return await self.task_manager.kill_task(task_id)
        except KeyError as exc:
            raise invalid_params(str(exc)) from None

    async def _rpc_subagent_list(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        include_finished = bool(params.get("include_finished", True))
        return {
            "runs": self.subagent_manager.list_runs(
                thread_id=str(tid) if tid else None,
                include_finished=include_finished,
            )
        }

    async def _rpc_subagent_status(self, params: dict[str, Any]) -> dict[str, Any]:
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            raise invalid_params("run_id is required")
        run = self.subagent_manager.get_run(run_id)
        if run is None:
            raise invalid_params(f"unknown run_id: {run_id}")
        return {"run": run.to_dict()}

    async def _rpc_subagent_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        """Cancel a running subagent run."""
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            raise invalid_params("run_id is required")
        try:
            return await self.subagent_manager.cancel_run(run_id)
        except KeyError as exc:
            raise invalid_params(str(exc)) from None

    async def _rpc_subagent_send(self, params: dict[str, Any]) -> dict[str, Any]:
        """Send a follow-up message to an existing subagent's child thread."""
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            child_tid = str(params.get("child_thread_id") or "").strip()
            if child_tid:
                found = self.subagent_manager.get_run_by_child_thread(child_tid)
                if found is not None:
                    run_id = found.run_id
        if not run_id:
            raise invalid_params("run_id or child_thread_id is required")
        message = str(params.get("message") or "").strip()
        if not message:
            raise invalid_params("message is required")
        background = bool(params.get("background", True))
        try:
            return await self.subagent_manager.send_message(run_id, message, background=background)
        except KeyError as exc:
            raise invalid_params(str(exc)) from None

    async def _rpc_swarm_status(self, params: dict[str, Any]) -> dict[str, Any]:
        """Return roster members and recent messages for a parent thread's Swarm Board."""
        thread_id = str(params.get("thread_id") or "").strip()
        if not thread_id:
            raise invalid_params("thread_id is required")
        limit = int(params.get("message_limit") or 50)
        return self.swarm_board.status(thread_id, message_limit=limit)

    async def _rpc_swarm_post(self, params: dict[str, Any]) -> dict[str, Any]:
        """Post a message to the Swarm Message Board and optionally wake ``@mentions``."""
        thread_id = str(params.get("thread_id") or "").strip()
        if not thread_id:
            raise invalid_params("thread_id is required")
        text = str(params.get("text") or "").strip()
        if not text:
            raise invalid_params("text is required")
        sender = str(params.get("sender") or "user").strip() or "user"
        auto_wake = bool(params.get("auto_wake", True))
        msg = self.swarm_board.post(
            thread_id,
            sender=sender,
            text=text,
            sender_thread_id=params.get("sender_thread_id"),
            auto_wake=auto_wake,
        )
        return {"message": msg, "head_seq": msg["seq"]}

    async def _rpc_swarm_messages(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read Swarm Message Board posts after ``since_seq``."""
        thread_id = str(params.get("thread_id") or "").strip()
        if not thread_id:
            raise invalid_params("thread_id is required")
        since_seq = int(params.get("since_seq") or 0)
        limit = int(params.get("limit") or 100)
        return self.swarm_board.read(thread_id, since_seq=since_seq, limit=limit)

    async def _rpc_plugin_list(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self.plugin_scopes and not self.plugin_manager.initialized:
            await self.plugin_manager.load_all()
            self.plugin_scopes = list(self.plugin_manager.scopes)
        await self._ensure_stable_plugins_loaded()

        thread_id = params.get("thread_id")
        thread_gen: tuple[int, int] | None = None
        if thread_id:
            st = self._require_thread(str(thread_id))
            thread_gen = st.plugin_generation
        cur_gen = (self.plugin_manager._generation, self._stable_generation)
        requires_new_thread = thread_gen is not None and thread_gen != cur_gen

        plugins_out: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        load_err_by_pid: dict[str, str] = {}
        for err_rec in getattr(self, "_stable_load_errors", []) or []:
            if isinstance(err_rec, dict) and err_rec.get("plugin_id") and err_rec.get("error"):
                load_err_by_pid[str(err_rec["plugin_id"])] = str(err_rec["error"])

        for rec in self.marketplace.list_installed():
            pid = str(rec.get("plugin_id") or "")
            if not pid:
                continue
            seen_ids.add(pid)
            loaded = pid in self.plugin_host._loaded_meta
            settings_schema: dict[str, Any] = {}
            secrets_schema: dict[str, Any] = {}
            settings_vals: dict[str, Any] = {}
            providers_meta: list[dict[str, Any]] = []
            provider_auth_states: dict[str, dict[str, Any]] = {}
            description = ""
            install_path_str = str(rec.get("install_path") or "")
            install_dir = Path(install_path_str) if install_path_str else None
            icon: str | None = None
            spec_format = str(rec.get("spec_format") or "tobi")
            spec_version = rec.get("spec_version")
            capabilities_list = list(rec.get("capabilities") or [])
            try:
                from ...providers.store import (
                    load_all_oauth_tokens,
                    load_credentials,
                    summarize_oauth_state,
                )

                man = self.marketplace.get_installed_manifest(pid)
                description = man.plugin.description
                spec_format = man.plugin.spec_format
                spec_version = man.plugin.spec_version
                capabilities_list = man.capability_names()
                has_python_worker = (
                    man.capabilities.backend is not None
                    or man.capabilities.sandbox is not None
                    or bool(man.capabilities.providers)
                )
                if not has_python_worker and bool(rec.get("enabled", True)):
                    loaded = True
                settings_schema = {k: v.model_dump() for k, v in man.settings.items()}
                secrets_schema = {k: v.model_dump() for k, v in man.secrets.items()}
                settings_vals = self.marketplace.get_plugin_settings(pid, manifest=man)
                icon = encode_plugin_icon(install_dir, man.plugin.icon or rec.get("icon"))
                providers_meta = [p.model_dump() for p in man.capabilities.providers]
                if providers_meta:
                    oauth_map = load_all_oauth_tokens()
                    api_creds = load_credentials()
                    for pspec in providers_meta:
                        prov_id = str(pspec.get("provider_id") or "").strip().lower()
                        if not prov_id:
                            continue
                        st_summary = summarize_oauth_state(oauth_map.get(prov_id))
                        if not st_summary["authenticated"] and api_creds.get(prov_id):
                            st_summary = {
                                "authenticated": True,
                                "mode": "api_key",
                                "account_id": None,
                                "account_label": None,
                                "expires_at": None,
                                "needs_reauth": False,
                            }
                        provider_auth_states[prov_id] = st_summary
            except Exception:  # noqa: BLE001
                icon = encode_plugin_icon(install_dir, rec.get("icon"))
            plugins_out.append(
                {
                    "plugin_id": pid,
                    "name": rec.get("name") or pid,
                    "version": rec.get("version") or "0.0.0",
                    "description": description,
                    "icon": icon,
                    "tier": rec.get("tier") or "stable",
                    "plugin_api": rec.get("plugin_api") or "1",
                    "spec_format": spec_format,
                    "spec_version": spec_version,
                    "enabled": bool(rec.get("enabled", True)),
                    "trust_tier": rec.get("trust_tier") or "community",
                    "source": rec.get("source") or "",
                    "install_path": str(rec.get("install_path") or ""),
                    "capabilities": capabilities_list,
                    "permissions": dict(rec.get("permissions") or {}),
                    "providers": providers_meta,
                    "provider_auth_states": provider_auth_states,
                    "settings": settings_vals,
                    "settings_schema": settings_schema,
                    "secrets_schema": secrets_schema,
                    "loaded": loaded,
                    "error": None if loaded else load_err_by_pid.get(pid),
                    "health": {
                        "ok": loaded or not rec.get("enabled", True),
                        "host_running": self.plugin_host.is_running,
                        "error": None if loaded else load_err_by_pid.get(pid),
                    },
                    "requires_new_thread": requires_new_thread,
                }
            )

        # Include directly loaded Stable Tier plugins (if not in registry.json)
        for pid, spec in self.plugin_host._loaded_specs.items():
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
            plug_meta = spec.manifest.get("plugin") or {}
            plugins_out.append(
                {
                    "plugin_id": pid,
                    "name": pid,
                    "version": str(plug_meta.get("version") or "0.0.0"),
                    "icon": encode_plugin_icon(spec.plugin_dir, plug_meta.get("icon")),
                    "tier": "stable",
                    "plugin_api": "1",
                    "enabled": True,
                    "capabilities": [],
                    "permissions": dict(spec.permissions or {}),
                    "loaded": True,
                    "health": {"ok": True, "host_running": self.plugin_host.is_running},
                    "requires_new_thread": requires_new_thread,
                }
            )

        # Include Kernel Tier PluginScope entries
        for s in self.plugin_scopes:
            h = s.health()
            plugins_out.append(
                {
                    **h,
                    "plugin_id": h.get("plugin"),
                    "tier": "kernel",
                    "plugin_api": "kernel",
                    "enabled": True,
                    "requires_new_thread": requires_new_thread,
                }
            )

        return {
            "plugins": plugins_out,
            "host": self.plugin_host.health(),
            "requires_new_thread": requires_new_thread,
        }

    async def _rpc_plugin_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(
            self.marketplace.inspect,
            local_path=params.get("local_path"),
            url=params.get("url"),
            commit=params.get("commit"),
        )

    async def _rpc_plugin_install(self, params: dict[str, Any]) -> dict[str, Any]:
        res = await asyncio.to_thread(
            self.marketplace.install,
            plugin_id=params.get("plugin_id"),
            source=params.get("source"),
            version=params.get("version"),
            url=params.get("url"),
            local_path=params.get("local_path"),
            accepted_permissions=bool(params.get("accepted_permissions", False)),
            commit=params.get("commit"),
        )
        if res.get("tier") == "kernel":
            await self.plugin_manager.reload_all()
            self.plugin_scopes = list(self.plugin_manager.scopes)
        else:
            await self._sync_stable_plugins(force_reload=True)
        return res

    async def _rpc_plugin_uninstall(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        declared_provider_ids: list[str] = []
        try:
            man = self.marketplace.get_installed_manifest(plugin_id)
            declared_provider_ids = [
                str(p.provider_id or "").strip().lower()
                for p in man.capabilities.providers
                if str(p.provider_id or "").strip()
            ]
        except Exception:  # noqa: BLE001
            pass
        if self.plugin_host.is_running and plugin_id in self.plugin_host._loaded_specs:
            try:
                await self.plugin_host.unload_plugin(plugin_id)
            except Exception:  # noqa: BLE001
                pass
        self.sandbox_registry.unregister_plugin(plugin_id)
        if declared_provider_ids:
            from ...providers.store import delete_oauth_tokens

            for pid_key in declared_provider_ids:
                delete_oauth_tokens(pid_key)
                if hasattr(self, "provider_plugins"):
                    self.provider_plugins.invalidate_cache(pid_key)
        res = await asyncio.to_thread(self.marketplace.uninstall, plugin_id)
        if self.plugin_host.is_running:
            await self._sync_stable_plugins(force_reload=True)
        else:
            self._sync_themes()
            self._sync_slots()
            self._stable_generation += 1
        return res

    async def _rpc_plugin_enable(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        res = await asyncio.to_thread(self.marketplace.enable, plugin_id)
        await self._sync_stable_plugins(force_reload=True)
        if hasattr(self, "provider_plugins"):
            self.provider_plugins.invalidate_cache()
        return res

    async def _rpc_plugin_disable(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        self.sandbox_registry.unregister_plugin(plugin_id)
        # Preserve persisted OAuth tokens on disable so re-enabling does not force re-login.
        res = await asyncio.to_thread(self.marketplace.disable, plugin_id)
        await self._sync_stable_plugins(force_reload=True)
        if hasattr(self, "provider_plugins"):
            self.provider_plugins.invalidate_cache()
        return res

    async def _rpc_plugin_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        settings = params.get("settings")
        if not isinstance(settings, dict):
            raise invalid_params("settings must be a JSON object")
        res = await asyncio.to_thread(self.marketplace.configure, plugin_id, settings)
        if self.plugin_host.is_running and plugin_id in self.plugin_host._loaded_specs:
            await self.plugin_host.configure_plugin(plugin_id, res["settings"])
        return res

    async def _rpc_plugin_secrets_set(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        secrets = params.get("secrets")
        if not isinstance(secrets, dict):
            raise invalid_params("secrets must be a JSON object")
        manifest = self.marketplace.get_installed_manifest(plugin_id)
        updated = self.secret_store.set_secrets(
            plugin_id,
            secrets,
            declared_keys=list(manifest.secrets.keys()),
        )
        if self.plugin_host.is_running or any(
            r.get("plugin_id") == plugin_id and r.get("enabled", True)
            for r in self.marketplace.list_installed()
        ):
            await self._sync_stable_plugins(force_reload=True)
        return {"plugin_id": plugin_id, "updated_keys": updated}

    async def _rpc_plugin_secrets_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        keys = params.get("keys")
        if not isinstance(keys, list):
            raise invalid_params("keys must be a list of strings")
        self.marketplace.get_installed_manifest(plugin_id)
        removed = self.secret_store.delete_secrets(plugin_id, [str(k) for k in keys])
        if self.plugin_host.is_running:
            await self._sync_stable_plugins(force_reload=True)
        return {"plugin_id": plugin_id, "removed_keys": removed}

    async def _rpc_plugin_secrets_status(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        manifest = self.marketplace.get_installed_manifest(plugin_id)
        return self.secret_store.status(plugin_id, declared_secrets=manifest.secrets)

    async def _rpc_plugin_reload(self, params: dict[str, Any]) -> dict[str, Any]:
        kernel_res = await self.plugin_manager.reload_all(extra_dir=params.get("plugins_dir"))
        self.plugin_scopes = list(self.plugin_manager.scopes)
        stable_res = await self._sync_stable_plugins(force_reload=True)
        return {
            **kernel_res,
            "stable": stable_res,
            "requires_new_thread": True,
        }

    # ------------------------------------------------------------------
    # §8.3 Frontend UI RPCs (plugin.ui.*)
    # ------------------------------------------------------------------
    async def _rpc_plugin_ui_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        self._sync_slots()
        slot_res = self.slot_registry.list_entries(
            slot=params.get("slot"),
            slot_key=params.get("slot_key"),
            include_suppressed=bool(params.get("include_suppressed", False)),
        )
        entries = list(slot_res.get("entries") or [])
        conflicts = list(slot_res.get("conflicts") or [])
        plugin_icons: dict[str, str | None] = {}
        for rec in self.marketplace.list_installed():
            pid = str(rec.get("plugin_id") or "")
            if not pid:
                continue
            inst_dir = Path(str(rec.get("install_path") or ""))
            icon_ref = rec.get("icon")
            try:
                man = self.marketplace.get_installed_manifest(pid)
                icon_ref = man.plugin.icon or icon_ref
            except Exception:  # noqa: BLE001
                pass
            plugin_icons[pid] = encode_plugin_icon(inst_dir, icon_ref)
        for pid, spec in self.plugin_host._loaded_specs.items():
            if pid not in plugin_icons or not plugin_icons[pid]:
                plug_meta = spec.manifest.get("plugin") if isinstance(spec.manifest, dict) else None
                if isinstance(plug_meta, dict):
                    plugin_icons[pid] = encode_plugin_icon(spec.plugin_dir, plug_meta.get("icon"))

        views: list[dict[str, Any]] = []
        enriched_entries: list[dict[str, Any]] = []
        for entry in entries:
            kind_or_layer = entry.get("layer") or entry.get("kind") or "declarative"
            p_icon = plugin_icons.get(entry["plugin_id"])
            enriched = {
                **entry,
                "layer": kind_or_layer,
                "kind": entry.get("kind", kind_or_layer),
                "plugin_icon": p_icon,
            }
            enriched_entries.append(enriched)
            v: dict[str, Any] = {
                "plugin_id": entry["plugin_id"],
                "view_id": entry["view_id"],
                "slot": entry.get("raw_slot") or entry["canonical_slot"],
                "canonical_slot": entry["canonical_slot"],
                "raw_slot": entry.get("raw_slot") or entry["canonical_slot"],
                "slot_mode": entry.get("slot_mode", "list"),
                "slot_key": entry.get("slot_key"),
                "order": entry.get("order", 100),
                "title": entry.get("title") or entry["view_id"],
                "icon": entry.get("icon"),
                "plugin_icon": p_icon,
                "kind": entry.get("kind", kind_or_layer),
                "layer": kind_or_layer,
                "default_pinned": bool(entry.get("default_pinned", False)),
                "settings_group": entry.get("settings_group", "plugins"),
                "has_action_handler": bool(entry.get("has_action_handler", False)),
            }
            if entry.get("entry_html") is not None:
                v["entry_html"] = entry["entry_html"]
            views.append(v)

        return {
            "views": views,
            "entries": enriched_entries,
            "conflicts": conflicts,
        }

    async def _rpc_plugin_ui_render(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        view_id = str(params.get("view_id") or "").strip()
        if not plugin_id or not view_id:
            raise invalid_params("plugin_id and view_id are required")
        await self._ensure_stable_plugins_loaded()
        tid = params.get("thread_id")
        ws = self._require_thread(str(tid)).workspace_root if tid else self.default_workspace
        render_params = params.get("params") if isinstance(params.get("params"), dict) else {}
        raw = await self.plugin_host.render_ui(
            plugin_id,
            view_id,
            thread_id=tid,
            workspace_root=ws,
            params=render_params,
        )
        if isinstance(raw, dict) and isinstance(raw.get("tree"), dict):
            return {
                "plugin_id": plugin_id,
                "view_id": view_id,
                **raw,
            }
        if isinstance(raw, dict):
            return {
                **raw,
                "plugin_id": plugin_id,
                "view_id": view_id,
                "tree": raw,
            }
        return {"plugin_id": plugin_id, "view_id": view_id, "tree": raw}

    async def _rpc_plugin_ui_action(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        view_id = str(params.get("view_id") or "").strip()
        action_id = str(params.get("action_id") or "").strip()
        if not plugin_id or not view_id or not action_id:
            raise invalid_params("plugin_id, view_id, and action_id are required")
        await self._ensure_stable_plugins_loaded()
        tid = params.get("thread_id")
        ws = self._require_thread(str(tid)).workspace_root if tid else self.default_workspace
        values = params.get("values") if isinstance(params.get("values"), dict) else {}
        return await self.plugin_host.ui_action(
            plugin_id,
            view_id,
            action_id,
            values=values,
            thread_id=tid,
            workspace_root=ws,
        )

    async def _rpc_plugin_ui_token(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        view_id = str(params.get("view_id") or "").strip()
        if not plugin_id or not view_id:
            raise invalid_params("plugin_id and view_id are required")
        if "/" not in plugin_id:
            raise invalid_params(f"invalid plugin_id: {plugin_id!r}")

        manifest = None
        installed_rec = next(
            (r for r in self.marketplace.list_installed() if r.get("plugin_id") == plugin_id),
            None,
        )
        spec = self.plugin_host._loaded_specs.get(plugin_id)
        if spec is not None:
            from ...plugins.manifest import load_manifest

            manifest = load_manifest(spec.plugin_dir)
        else:
            if installed_rec is None:
                raise plugin_not_found(plugin_id)
            if not installed_rec.get("enabled", True):
                raise plugin_permission_denied(f"Plugin {plugin_id!r} is disabled")
            manifest = self.marketplace.get_installed_manifest(plugin_id)

        fe = manifest.capabilities.frontend if manifest else None
        slot_spec = (
            next((wv for wv in fe.webview_slots if wv.id == view_id), None)
            if fe is not None
            else None
        )
        if slot_spec is None:
            raise invalid_params(f"Unknown webview slot {view_id!r} for plugin {plugin_id!r}")

        declared_perms = manifest.permissions.model_dump() if manifest else {}
        accepted_perms = (
            installed_rec.get("permissions")
            if isinstance(installed_rec, dict)
            and isinstance(installed_rec.get("permissions"), dict)
            else None
        )
        if accepted_perms is not None:
            effective_perms: dict[str, Any] = {}
            for k, v in declared_perms.items():
                if isinstance(v, bool):
                    effective_perms[k] = bool(v and accepted_perms.get(k, False))
                elif isinstance(v, list):
                    accepted_list = accepted_perms.get(k)
                    if isinstance(accepted_list, list):
                        accepted_set = set(accepted_list)
                        effective_perms[k] = [item for item in v if item in accepted_set]
                    else:
                        effective_perms[k] = []
                else:
                    effective_perms[k] = v
        else:
            effective_perms = declared_perms

        minted = self.plugin_ui_tokens.mint(plugin_id, view_id, thread_id=params.get("thread_id"))
        pub, short_name = plugin_id.split("/", 1)
        entry_html = slot_spec.entry_html or "index.html"
        url = f"/plugin-ui/{minted['token']}/{pub}/{short_name}/{view_id}/{entry_html}"
        return {
            **minted,
            "url": url,
            "entry_html": entry_html,
            "slot": slot_spec.slot,
            "title": slot_spec.title or slot_spec.id,
            "default_pinned": bool(getattr(slot_spec, "default_pinned", False)),
            "settings_group": getattr(slot_spec, "settings_group", "plugins"),
            "permissions": effective_perms,
        }

    # ------------------------------------------------------------------
    # §8.3b Theme Plugin RPCs (theme.*)
    # ------------------------------------------------------------------
    async def _rpc_theme_list(self, params: dict[str, Any]) -> dict[str, Any]:
        before = {tid: t.model_dump() for tid, t in self.theme_registry._themes.items()}
        self._sync_themes()
        if before:
            changed = [
                tid
                for tid, t in self.theme_registry._themes.items()
                if before.get(tid) != t.model_dump()
            ]
            if changed:
                self._emit_global("theme.updated", {"changed_theme_ids": changed})
        themes = self.theme_registry.list_themes()
        appearance = params.get("appearance")
        if appearance in ("light", "dark"):
            themes = [t for t in themes if t.get("appearance") == appearance]
        return {
            "themes": themes,
            "overrides": self.theme_registry.get_overrides(),
        }

    async def _rpc_theme_get(self, params: dict[str, Any]) -> dict[str, Any]:
        theme_id = str(params.get("theme_id") or "").strip()
        if not theme_id:
            raise invalid_params("theme_id is required")
        self._sync_themes()
        theme = self.theme_registry.get_theme(theme_id)
        return {
            **theme,
            "theme": theme,
            "overrides": self.theme_registry.get_overrides(),
        }

    def _resolve_theme_override_permission(self, plugin_id: Any) -> tuple[str | None, bool]:
        if plugin_id is None:
            return None, True
        pid = str(plugin_id).strip()
        if not pid:
            return None, True
        installed_rec = next(
            (r for r in self.marketplace.list_installed() if r.get("plugin_id") == pid),
            None,
        )
        spec = self.plugin_host._loaded_specs.get(pid)
        if spec is not None:
            declared = bool((spec.permissions or {}).get("theme_override", False))
        else:
            if installed_rec is None:
                raise plugin_not_found(pid)
            if not installed_rec.get("enabled", True):
                raise plugin_permission_denied(f"Plugin {pid!r} is disabled")
            man = self.marketplace.get_installed_manifest(pid)
            declared = bool(man.permissions.theme_override)
        if isinstance(installed_rec, dict) and isinstance(installed_rec.get("permissions"), dict):
            has_permission = bool(declared and installed_rec["permissions"].get("theme_override"))
        else:
            has_permission = declared
        return pid, has_permission

    async def _rpc_theme_override(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id, has_permission = self._resolve_theme_override_permission(params.get("plugin_id"))
        if plugin_id is not None and not has_permission:
            raise plugin_permission_denied(
                f"Plugin {plugin_id!r} lacks permission 'theme_override'"
            )

        if params.get("clear"):
            self.theme_registry.clear_overrides()
            return {"cleared": True, "overrides": {}}

        tokens = params.get("tokens")
        if not isinstance(tokens, dict):
            raise invalid_params("tokens must be a JSON object")

        overrides = self.theme_registry.set_override(
            tokens,
            plugin_id=plugin_id,
            has_permission=has_permission,
            replace=bool(params.get("replace", False)),
        )
        tid = params.get("thread_id")
        if tid and str(tid) in self.threads:
            self._emit(
                str(tid),
                "theme.overridden",
                {"overrides": overrides, "plugin_id": plugin_id},
            )
        return {"overrides": overrides, "plugin_id": plugin_id}

    async def _rpc_theme_clear_override(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id, has_permission = self._resolve_theme_override_permission(params.get("plugin_id"))
        if plugin_id is not None and not has_permission:
            raise plugin_permission_denied(
                f"Plugin {plugin_id!r} lacks permission 'theme_override'"
            )
        self.theme_registry.clear_overrides()
        tid = params.get("thread_id")
        if tid and str(tid) in self.threads:
            self._emit(
                str(tid),
                "theme.overridden",
                {"overrides": {}, "plugin_id": plugin_id, "cleared": True},
            )
        return {"cleared": True, "overrides": {}}

    async def _rpc_theme_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        theme_id = str(params.get("theme_id") or "").strip()
        if not theme_id:
            raise invalid_params("theme_id is required")
        self._sync_themes()
        result = self.theme_registry.delete_user_theme(
            theme_id,
            user_themes_dir=getattr(self, "user_themes_dir", None),
        )
        deleted_id = str(result.get("theme_id") or theme_id)
        was_active = False
        try:
            user_cfg = self._read_config("user")
            active_id = str(user_cfg.get("ui.theme_id") or "").strip()
            if active_id and active_id in (theme_id, deleted_id):
                was_active = True
                await self._rpc_config_set({"key": "ui.theme_id", "value": "", "scope": "user"})
        except Exception:  # noqa: BLE001
            pass
        self._emit_global(
            "theme.deleted",
            {
                "theme_id": deleted_id,
                "was_active": was_active,
                "fallback_appearance": result.get("appearance") or "dark",
            },
        )
        return {
            **result,
            "was_active": was_active,
            "fallback_appearance": result.get("appearance") or "dark",
        }

    async def _rpc_theme_save(self, params: dict[str, Any]) -> dict[str, Any]:
        payload = params.get("theme") if isinstance(params.get("theme"), dict) else params
        if not isinstance(payload, dict):
            raise invalid_params("theme payload must be a JSON object")
        self._sync_themes()
        result = self.theme_registry.save_user_theme(
            payload,
            user_themes_dir=getattr(self, "user_themes_dir", None),
        )
        self._emit_global(
            "theme.saved",
            {"theme_id": result["theme"]["id"], "summary": result["summary"]},
        )
        return result

    async def _rpc_theme_wallpaper_add(self, params: dict[str, Any]) -> dict[str, Any]:
        data_base64 = str(params.get("data_base64") or "").strip()
        if not data_base64:
            raise invalid_params("data_base64 is required")
        theme_id = str(params.get("theme_id") or "").strip() or None
        filename = str(params.get("filename") or "").strip()
        label = str(params.get("label") or "").strip()
        self._sync_themes()
        result = self.theme_registry.add_wallpaper_asset(
            theme_id=theme_id,
            filename=filename,
            data_base64=data_base64,
            label=label,
            user_themes_dir=getattr(self, "user_themes_dir", None),
        )
        if result.get("theme"):
            self._emit_global("theme.saved", {"theme_id": result["theme"]["id"]})
        return result

    async def _rpc_theme_wallpaper_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        theme_id = str(params.get("theme_id") or "").strip()
        if not theme_id:
            raise invalid_params("theme_id is required")
        raw_idx = params.get("index")
        idx: int | None = None
        if raw_idx is not None:
            if isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
                raise invalid_params("index must be an integer")
            idx = raw_idx
        rel_file = str(params.get("file") or "").strip() or None
        self._sync_themes()
        result = self.theme_registry.remove_wallpaper_asset(
            theme_id,
            index=idx,
            file=rel_file,
            user_themes_dir=getattr(self, "user_themes_dir", None),
        )
        self._emit_global("theme.saved", {"theme_id": result["theme"]["id"]})
        return result

    async def _rpc_theme_export(self, params: dict[str, Any]) -> dict[str, Any]:
        theme_id = str(params.get("theme_id") or "").strip()
        if not theme_id:
            raise invalid_params("theme_id is required")
        include_assets = bool(params.get("include_assets", True))
        self._sync_themes()
        bundle = self.theme_registry.export_theme(theme_id, include_assets=include_assets)
        return {"bundle": bundle}

    async def _rpc_theme_import(self, params: dict[str, Any]) -> dict[str, Any]:
        bundle = params.get("bundle") if isinstance(params.get("bundle"), dict) else params
        if not isinstance(bundle, dict):
            raise invalid_params("bundle must be a JSON object")
        overwrite = bool(params.get("overwrite", False))
        self._sync_themes()
        result = self.theme_registry.import_theme(
            bundle,
            overwrite=overwrite,
            user_themes_dir=getattr(self, "user_themes_dir", None),
        )
        self._emit_global(
            "theme.saved",
            {"theme_id": result["theme"]["id"], "summary": result["summary"]},
        )
        return result

    # ------------------------------------------------------------------
    # §8.1 Marketplace RPCs (marketplace.*)
    # ------------------------------------------------------------------
    async def _rpc_marketplace_source_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.marketplace.source_list()

    async def _rpc_marketplace_source_add(self, params: dict[str, Any]) -> dict[str, Any]:
        alias = str(params.get("alias") or "").strip()
        url = str(params.get("url") or "").strip()
        if not alias or not url:
            raise invalid_params("alias and url are required")
        return await asyncio.to_thread(
            self.marketplace.source_add,
            alias,
            url,
            branch=str(params.get("branch") or "main"),
            enabled=bool(params.get("enabled", True)),
            sync=bool(params.get("sync", True)),
        )

    async def _rpc_marketplace_source_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        alias = str(params.get("alias") or "").strip()
        if not alias:
            raise invalid_params("alias is required")
        return self.marketplace.source_remove(alias)

    async def _rpc_marketplace_sync(self, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(
            self.marketplace.sync,
            alias=params.get("alias"),
        )

    async def _rpc_marketplace_search(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.marketplace.search(
            query=params.get("query"),
            capability=params.get("capability"),
            trust_tier=params.get("trust_tier"),
            source=params.get("source"),
            limit=int(params.get("limit", 50)),
            cursor=params.get("cursor"),
        )

    async def _rpc_marketplace_detail(self, params: dict[str, Any]) -> dict[str, Any]:
        plugin_id = str(params.get("plugin_id") or "").strip()
        if not plugin_id:
            raise invalid_params("plugin_id is required")
        return self.marketplace.detail(
            plugin_id,
            source=params.get("source"),
            version=params.get("version"),
        )

    # ------------------------------------------------------------------
    # §8.4 Sandbox Backend & Session RPCs (sandbox.*)
    # ------------------------------------------------------------------
    async def _rpc_sandbox_backend_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        out: dict[str, Any] = {
            "backends": [b.model_dump() for b in self.sandbox_registry.list_backends()]
        }
        ws_root = str(params.get("workspace_root") or "").strip()
        if ws_root:
            from ...kernel.threads import _resolve_workspace_sandbox_defaults

            default_backend, default_config = _resolve_workspace_sandbox_defaults(ws_root)
            if default_backend:
                out["default_backend"] = default_backend
            if default_config:
                out["default_config"] = default_config
        return out

    async def _rpc_sandbox_backend_targets(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        backend_id = str(params.get("backend_id") or "").strip()
        if not backend_id:
            raise RpcError(-32602, "backend_id is required")
        ws_root = str(params.get("workspace_root") or "").strip() or None
        backends = {b.backend_id: b for b in self.sandbox_registry.list_backends()}
        info = backends.get(backend_id)
        if info is None:
            raise RpcError(SANDBOX_BACKEND_NOT_FOUND, f"Unknown sandbox backend: {backend_id!r}")
        if not info.plugin_id or not info.supports_targets:
            return {
                "backend_id": backend_id,
                "supports_targets": False,
                "targets": [],
            }
        host = getattr(self, "plugin_host", None)
        if host is None or not host.is_running:
            return {
                "backend_id": backend_id,
                "supports_targets": True,
                "targets": [],
            }
        res = await host.sandbox_backend_targets(backend_id, workspace_root=ws_root)
        return {
            "backend_id": backend_id,
            "supports_targets": bool(res.get("supports_targets", True)),
            "targets": list(res.get("targets") or []),
        }

    async def _rpc_sandbox_session_status(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        status = await st.sandbox_session.status()
        out = status.model_dump() if hasattr(status, "model_dump") else dict(status)
        if "supports_port_forward" not in out:
            supports_pf = getattr(st.sandbox_session, "_supports_port_forward", None)
            if supports_pf is None:
                info = getattr(st.sandbox_session, "info", None)
                supports_pf = bool(getattr(info, "supports_port_forward", False))
            out["supports_port_forward"] = bool(supports_pf)
        if "supports_file_sync" not in out:
            supports_fs = getattr(st.sandbox_session, "_supports_file_sync", None)
            if supports_fs is None:
                supports_fs = bool(
                    getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
                )
            out["supports_file_sync"] = bool(supports_fs)
        return out

    async def _rpc_sandbox_port_list(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        supports_pf = bool(getattr(st.sandbox_session, "_supports_port_forward", False))
        if hasattr(st.sandbox_session, "port_list"):
            ports = await st.sandbox_session.port_list()
        else:
            ports = []
        return {
            "thread_id": st.thread_id,
            "backend_id": st.sandbox_backend,
            "supports_port_forward": supports_pf,
            "ports": list(ports),
        }

    async def _rpc_sandbox_port_forward(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "port_forward"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support port forwarding"
            )
        raw_remote = params.get("remote_port")
        if isinstance(raw_remote, bool) or not isinstance(raw_remote, int):
            raise invalid_params("remote_port must be an integer between 1 and 65535")
        if not (1 <= raw_remote <= 65535):
            raise invalid_params("remote_port must be between 1 and 65535")
        raw_local = params.get("local_port")
        local_port: int | None = None
        if raw_local is not None:
            if isinstance(raw_local, bool) or not isinstance(raw_local, int):
                raise invalid_params("local_port must be an integer between 1 and 65535")
            if not (1 <= raw_local <= 65535):
                raise invalid_params("local_port must be between 1 and 65535")
            local_port = int(raw_local)
        protocol = str(params.get("protocol") or "http").strip().lower() or "http"
        if protocol not in ("http", "https", "tcp"):
            raise invalid_params(f"Unsupported port protocol: {protocol!r}")
        info = await st.sandbox_session.port_forward(
            remote_port=int(raw_remote),
            local_port=local_port,
            protocol=protocol,
            label=str(params.get("label") or ""),
            public_preview=bool(params.get("public_preview", False)),
        )
        return {
            "thread_id": st.thread_id,
            "port": info,
            **dict(info),
        }

    async def _rpc_sandbox_port_unforward(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "port_unforward"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support port forwarding"
            )
        fid = str(params.get("forward_id") or "").strip()
        if not fid and params.get("remote_port") is not None:
            raw_rp = params.get("remote_port")
            if isinstance(raw_rp, bool) or not isinstance(raw_rp, int):
                raise invalid_params("remote_port must be an integer")
            if hasattr(st.sandbox_session, "port_list"):
                for entry in await st.sandbox_session.port_list():
                    if int(entry.get("remote_port") or 0) == int(raw_rp):
                        fid = str(entry.get("forward_id") or "").strip()
                        if fid:
                            break
        if not fid:
            raise invalid_params("forward_id or matching remote_port is required")
        ok = await st.sandbox_session.port_unforward(fid)
        return {
            "thread_id": st.thread_id,
            "forward_id": fid,
            "unforwarded": bool(ok),
        }

    async def _rpc_sandbox_sync_status(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if hasattr(st.sandbox_session, "sync_status"):
            status = await st.sandbox_session.sync_status()
        else:
            status = {
                "session_id": getattr(st.sandbox_session, "session_id", ""),
                "thread_id": st.thread_id,
                "backend_id": st.sandbox_backend,
                "state": "idle",
            }
        data = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        data.setdefault("thread_id", st.thread_id)
        data.setdefault("backend_id", st.sandbox_backend)
        return data

    async def _rpc_sandbox_sync_start(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "sync_start"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support workspace file sync"
            )
        if hasattr(st.sandbox_session, "set_sync_update_callback"):
            st.sandbox_session.set_sync_update_callback(
                lambda st_dict, tid=st.thread_id: self._on_sandbox_sync_updated(
                    {
                        "thread_id": tid,
                        "session_id": st_dict.get("session_id", ""),
                        "status": st_dict,
                    }
                )
            )
        raw_interval = params.get("interval_ms", 1000)
        if (
            isinstance(raw_interval, bool)
            or not isinstance(raw_interval, int)
            or raw_interval < 100
        ):
            raise invalid_params("interval_ms must be an integer >= 100")
        raw_ignore = params.get("ignore")
        ignore_list = [str(x) for x in raw_ignore] if isinstance(raw_ignore, list) else None
        status = await st.sandbox_session.sync_start(
            local_path=str(params["local_path"]) if params.get("local_path") else None,
            remote_path=str(params.get("remote_path") or "."),
            direction=str(params.get("direction") or "bidirectional"),
            watch=bool(params.get("watch", True)),
            ignore=ignore_list,
            delete=bool(params.get("delete", False)),
            interval_ms=int(raw_interval),
            conflict=str(params.get("conflict") or "newer"),
        )
        data = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        data.setdefault("thread_id", st.thread_id)
        data.setdefault("backend_id", st.sandbox_backend)
        return data

    async def _rpc_sandbox_sync_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "sync_stop"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support workspace file sync"
            )
        sync_id = str(params["sync_id"]) if params.get("sync_id") else None
        stopped = await st.sandbox_session.sync_stop(sync_id=sync_id)
        return {
            "thread_id": st.thread_id,
            "sync_id": sync_id or "",
            "stopped": bool(stopped),
        }

    async def _rpc_sandbox_sync_now(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        if not hasattr(st.sandbox_session, "sync_now"):
            raise invalid_params(
                f"Sandbox backend {st.sandbox_backend!r} does not support workspace file sync"
            )
        sync_id = str(params["sync_id"]) if params.get("sync_id") else None
        direction = str(params["direction"]) if params.get("direction") else None
        status = await st.sandbox_session.sync_now(sync_id=sync_id, direction=direction)
        data = status.model_dump() if hasattr(status, "model_dump") else dict(status or {})
        data.setdefault("thread_id", st.thread_id)
        data.setdefault("backend_id", st.sandbox_backend)
        return data

    async def _rpc_sandbox_session_suspend(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.active_turn_id is not None:
            raise RpcError(
                TURN_ALREADY_RUNNING,
                "Cannot suspend sandbox session while a Turn is actively running",
            )
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        status = await st.sandbox_session.suspend()
        return status.model_dump() if hasattr(status, "model_dump") else dict(status)

    async def _rpc_sandbox_session_resume(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if st.sandbox_session is None:
            raise invalid_params("thread has no sandbox session")
        status = await st.sandbox_session.resume()
        return status.model_dump() if hasattr(status, "model_dump") else dict(status)

    async def _rpc_remote_info(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...transport.http_ws import read_server_info

        info = read_server_info() or {}
        token = info.get("token")
        masked = (token[:4] + "…" + token[-4:]) if token else None
        url = info.get("url") or ""
        active = bool(url and token)
        return {
            "active": active,
            "url": url,
            "pairing_token_masked": masked,
            "has_token": bool(token),
            "attach_command": f"tobi attach {params.get('thread_id', '<thread_id>')}",
            "qr_payload": url,
        }

    async def _rpc_doctor_check(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...doctor import run_doctor

        return run_doctor()
