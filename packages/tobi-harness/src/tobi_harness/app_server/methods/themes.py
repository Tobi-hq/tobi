"""Theme & wallpaper management RPC handlers (``theme.*``)."""

from __future__ import annotations

from typing import Any

from ...errors import (
    invalid_params,
    plugin_not_found,
    plugin_permission_denied,
)


class ThemeMethodsMixin:
    """RPC handlers for ``theme.*`` (catalog, CRUD, overrides, wallpapers, import/export)."""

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
