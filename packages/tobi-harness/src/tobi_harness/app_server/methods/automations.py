"""Automation schedule, run review inbox, and daemon RPC handlers."""

from __future__ import annotations

from typing import Any

from ...errors import (
    invalid_params,
)


class AutomationMethodsMixin:
    """RPC handlers for ``automation.*`` and ``daemon.*`` management."""

    # ------------------------------------------------------------------
    # §6 Automations & Daemon RPCs (automation.*, daemon.*)
    # ------------------------------------------------------------------
    async def _rpc_automation_list(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = params.get("workspace_root") or self.default_workspace
        source = str(params.get("source") or "all")
        enabled = params.get("enabled")
        if enabled is not None:
            enabled = bool(enabled)
        items = self.automations.list_automations(
            workspace_root=ws,
            source=source,
            enabled=enabled,
        )
        return {"automations": items}

    async def _rpc_automation_get(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        ws = params.get("workspace_root") or self.default_workspace
        rec = self.automations.get_automation(automation_id, workspace_root=ws)
        return {
            "automation": rec,
            "recent_runs": list(rec.get("recent_runs") or []),
        }

    async def _rpc_automation_create(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = str(params.get("workspace_root") or self.default_workspace)
        enabled = bool(params.get("enabled", True))
        raw_def: dict[str, Any] = {}
        template_id = params.get("template_id")
        if template_id:
            tpl = next(
                (
                    t
                    for t in self.automations.list_templates()
                    if t.get("template_id") == template_id
                ),
                None,
            )
            if tpl is None:
                raise invalid_params(f"Unknown template_id: {template_id!r}")
            for k in (
                "name",
                "description",
                "icon",
                "tags",
                "prompt",
                "trigger",
                "execution",
                "guardrails",
                "delivery",
            ):
                if k in tpl:
                    raw_def[k] = tpl[k]
        nested = params.get("definition")
        if isinstance(nested, dict):
            raw_def.update(nested)
        for k, v in params.items():
            if k not in ("workspace_root", "enabled", "template_id", "definition"):
                raw_def[k] = v
        rec = self.automations.create(ws, raw_def, enabled=enabled)
        return {"automation": rec}

    async def _rpc_automation_update(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        patch = dict(params.get("patch") or {})
        for k, v in params.items():
            if k not in ("automation_id", "id", "patch"):
                patch.setdefault(k, v)
        rec = self.automations.update(automation_id, patch)
        return {"automation": rec}

    async def _rpc_automation_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        return self.automations.delete(automation_id)

    async def _rpc_automation_enable(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        ws = params.get("workspace_root") or self.default_workspace
        rec = self.automations.enable(automation_id, workspace_root=ws)
        return {"automation": rec}

    async def _rpc_automation_disable(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        ws = params.get("workspace_root") or self.default_workspace
        rec = self.automations.disable(automation_id, workspace_root=ws)
        return {"automation": rec}

    async def _rpc_automation_trust(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        ws = str(params.get("workspace_root") or self.default_workspace)
        sha256 = str(params.get("sha256") or "")
        granted_policy = params.get("granted_sandbox_policy")
        enable = bool(params.get("enable", True))
        rec = self.automations.trust(
            ws,
            automation_id,
            sha256,
            granted_sandbox_policy=granted_policy,
            enable=enable,
        )
        return {"automation": rec}

    async def _rpc_automation_template_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"templates": self.automations.list_templates()}

    async def _rpc_automation_triggers_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        return {"triggers": self.plugin_host.list_triggers()}

    async def _rpc_automation_sinks_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        return {"sinks": self.plugin_host.list_sinks()}

    async def _rpc_automation_run_trigger(self, params: dict[str, Any]) -> dict[str, Any]:
        automation_id = str(params.get("automation_id") or params.get("id") or "").strip()
        if not automation_id:
            raise invalid_params("automation_id is required")
        ws = params.get("workspace_root") or self.default_workspace
        trigger_kind = str(params.get("trigger_kind") or params.get("trigger_type") or "manual")
        res = await self.automations.trigger_run(
            automation_id,
            workspace_root=ws,
            trigger_kind=trigger_kind,
            prompt_override=params.get("prompt_override"),
            dedup_key=params.get("dedup_key"),
            trigger_payload=params.get("trigger_payload"),
            wait=bool(params.get("wait", False)),
        )
        if res.get("deduped"):
            return {
                "deduped": True,
                "dedup_key": res.get("dedup_key"),
                "run_id": res.get("run_id"),
                "run": res.get("existing_run"),
                "existing_run": res.get("existing_run"),
            }
        return {
            "deduped": False,
            "run_id": res.get("run_id"),
            "run": res,
        }

    async def _rpc_automation_run_list(self, params: dict[str, Any]) -> dict[str, Any]:
        runs = self.automations.list_runs(
            automation_id=params.get("automation_id"),
            workspace_root=params.get("workspace_root"),
            status=params.get("status"),
            limit=int(params.get("limit", 50)),
            offset=int(params.get("offset", 0)),
        )
        return {"runs": runs}

    async def _rpc_automation_run_get(self, params: dict[str, Any]) -> dict[str, Any]:
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            raise invalid_params("run_id is required")
        run = self.automations.get_run(run_id)
        return {"run": run}

    async def _rpc_automation_run_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            raise invalid_params("run_id is required")
        run = await self.automations.cancel_run(run_id)
        return {"run": run, "cancelled": True}

    async def _rpc_automation_run_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            raise invalid_params("run_id is required")
        mode = str(params.get("mode") or params.get("policy") or "merge")
        run = await self.automations.apply_run(
            run_id,
            target_branch=params.get("target_branch"),
            mode=mode,
            cleanup_worktree=bool(params.get("cleanup_worktree", True)),
        )
        return {"run": run, "applied": True}

    async def _rpc_automation_run_discard(self, params: dict[str, Any]) -> dict[str, Any]:
        run_id = str(params.get("run_id") or "").strip()
        if not run_id:
            raise invalid_params("run_id is required")
        run = await self.automations.discard_run(run_id)
        return {"run": run, "discarded": True}

    async def _rpc_daemon_status(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.daemon.status()

    async def _rpc_daemon_install(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.daemon.install(auto_start=bool(params.get("auto_start", True)))

    async def _rpc_daemon_uninstall(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.daemon.uninstall()

    async def _rpc_daemon_start(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.daemon.start()

    async def _rpc_daemon_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.daemon.stop()
