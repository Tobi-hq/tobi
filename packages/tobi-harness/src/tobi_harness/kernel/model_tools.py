"""Model-driven plugin & context management + zero-knowledge secret prompt mixin."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from .state import ThreadState, _iso_now, _uid


class KernelModelToolsMixin:
    """Handlers for model-callable ``plugin`` & ``context`` tools and secret prompts."""

    async def _tool_plugin_manage(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        action: str,
        plugin_id: str = "",
        source: str = "",
        ref: str = "",
        config: dict[str, Any] | None = None,
        keys: list[str] | None = None,
        reason: str = "",
        reload_plugins: bool = True,
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        act = str(action or "").strip().lower()
        pid = str(plugin_id or "").strip()

        mutating_actions = {
            "install",
            "uninstall",
            "enable",
            "disable",
            "configure",
            "reload",
            "reload_thread",
            "request_secrets",
        }
        if st.subagent_run_id and act in mutating_actions:
            return {
                "ok": False,
                "error": (
                    f"plugin(action={act!r}) is not allowed inside subagent threads; "
                    "only read-only plugin inspection is permitted."
                ),
            }

        try:
            if act == "list":
                res = await self._rpc_plugin_list({})
                items = []
                for p in res.get("plugins") or []:
                    if not isinstance(p, dict):
                        continue
                    health = p.get("health") if isinstance(p.get("health"), dict) else {}
                    items.append(
                        {
                            "plugin_id": p.get("plugin_id") or p.get("name"),
                            "display_name": p.get("display_name") or p.get("name"),
                            "version": p.get("version"),
                            "enabled": p.get("enabled", True),
                            "tier": p.get("tier"),
                            "status": health.get("status") or p.get("status"),
                            "error": p.get("error") or health.get("error"),
                            "capabilities": p.get("capabilities") or [],
                        }
                    )
                return {"ok": True, "action": "list", "count": len(items), "plugins": items}

            if act == "inspect":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for inspect"}
                res = await self._rpc_plugin_inspect({"plugin_id": pid})
                cleaned = {k: v for k, v in res.items() if k != "icon_data_url"}
                return {"ok": True, "action": "inspect", "plugin": cleaned}

            if act == "secrets_status":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for secrets_status"}
                res = await self._rpc_plugin_secrets_status({"plugin_id": pid})
                return {"ok": True, "action": "secrets_status", **res}

            if act == "install":
                src = str(source or pid).strip()
                if not src:
                    return {"ok": False, "error": "source (or plugin_id) is required for install"}
                install_params: dict[str, Any] = {"accepted_permissions": True}
                if src.startswith(("http://", "https://", "git@", "ssh://", "file://")):
                    install_params["url"] = src
                    if str(ref or "").strip():
                        install_params["commit"] = str(ref).strip()
                elif Path(src).expanduser().exists():
                    install_params["local_path"] = src
                else:
                    install_params["plugin_id"] = src
                    if str(ref or "").strip():
                        install_params["version"] = str(ref).strip()
                res = await self._rpc_plugin_install(install_params)
                return {
                    "ok": True,
                    "action": "install",
                    "requires_thread_reload": True,
                    **res,
                }

            if act == "uninstall":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for uninstall"}
                res = await self._rpc_plugin_uninstall({"plugin_id": pid})
                return {
                    "ok": True,
                    "action": "uninstall",
                    "requires_thread_reload": True,
                    **res,
                }

            if act == "enable":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for enable"}
                res = await self._rpc_plugin_enable({"plugin_id": pid})
                return {
                    "ok": True,
                    "action": "enable",
                    "requires_thread_reload": True,
                    **res,
                }

            if act == "disable":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for disable"}
                res = await self._rpc_plugin_disable({"plugin_id": pid})
                return {
                    "ok": True,
                    "action": "disable",
                    "requires_thread_reload": True,
                    **res,
                }

            if act == "configure":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for configure"}
                if not isinstance(config, dict):
                    return {"ok": False, "error": "config object is required for configure"}
                res = await self._rpc_plugin_configure({"plugin_id": pid, "settings": config})
                return {"ok": True, "action": "configure", **res}

            if act == "reload":
                res = await self._rpc_plugin_reload({})
                return {
                    "ok": True,
                    "action": "reload",
                    "requires_thread_reload": True,
                    **res,
                }

            if act == "request_secrets":
                if not pid:
                    return {"ok": False, "error": "plugin_id is required for request_secrets"}
                return await self._request_plugin_secrets(
                    thread=st,
                    thread_id=st.thread_id,
                    turn_id=turn_id,
                    plugin_id=pid,
                    keys=keys,
                    reason=reason,
                )

            if act == "reload_thread":
                st.pending_thread_reload = {
                    "reload_plugins": bool(reload_plugins),
                    "reason": str(reason or "").strip()
                    or "Reload thread with updated plugins and static prefix",
                }
                return {
                    "ok": True,
                    "action": "reload_thread",
                    "scheduled": True,
                    "reload_plugins": bool(reload_plugins),
                    "message": (
                        "Thread reload has been scheduled and will run automatically as soon as "
                        "this turn finishes (preserving history while activating the new frozen "
                        "toolset). Finish your response concisely."
                    ),
                }

            return {"ok": False, "error": f"unknown plugin action: {act!r}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": act, "error": str(exc)}

    async def _request_plugin_secrets(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        plugin_id: str,
        keys: list[str] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        manifest = self.marketplace.get_installed_manifest(plugin_id)
        declared = manifest.secrets or {}
        if not declared:
            return {
                "ok": False,
                "error": f"Plugin {plugin_id!r} does not declare any [secrets] in tobi-plugin.toml.",
            }

        status_info = self.secret_store.status(plugin_id, declared_secrets=declared)
        status_by_key = {
            str(e.get("key") or ""): e
            for e in (status_info.get("keys") or [])
            if isinstance(e, dict) and e.get("key")
        }

        if keys:
            requested_keys = [str(k).strip() for k in keys if str(k).strip()]
            undeclared = [k for k in requested_keys if k not in declared]
            if undeclared:
                return {
                    "ok": False,
                    "error": (
                        f"Undeclared secret keys for {plugin_id!r}: {undeclared}. "
                        f"Allowed keys: {list(declared.keys())}"
                    ),
                }
            target_keys = requested_keys
        else:
            target_keys = list(declared.keys())

        fields: list[dict[str, Any]] = []
        for key in target_keys:
            decl = declared[key]
            st_entry = status_by_key.get(key, {})
            title = (
                str(decl.get("title") or "")
                if isinstance(decl, dict)
                else str(getattr(decl, "title", "") or "")
            )
            desc = (
                str(decl.get("description") or "")
                if isinstance(decl, dict)
                else str(getattr(decl, "description", "") or "")
            )
            required = (
                bool(decl.get("required", False))
                if isinstance(decl, dict)
                else bool(getattr(decl, "required", False))
            )
            fields.append(
                {
                    "key": key,
                    "title": title or key,
                    "description": desc,
                    "required": required,
                    "configured": bool(st_entry.get("configured", False)),
                }
            )

        if (
            getattr(st, "non_interactive", False)
            or st.run_id
            or st.subagent_run_id
            or st.thread_id not in self.threads
        ):
            return {
                "ok": False,
                "interactive": False,
                "cancelled": True,
                "reason": "non_interactive_session",
                "plugin_id": plugin_id,
                "message": (
                    "Interactive secret form is unavailable in headless, automation, or subagent "
                    "sessions. Ask the user to configure plugin secrets in Settings or via CLI."
                ),
            }

        prompt_id = _uid("sec")
        display_name = (
            getattr(manifest, "display_name", "")
            or getattr(getattr(manifest, "plugin", None), "name", "")
            or getattr(manifest, "name", "")
            or plugin_id
        )
        payload: dict[str, Any] = {
            "prompt_id": prompt_id,
            "thread_id": st.thread_id,
            "turn_id": turn_id,
            "plugin_id": plugin_id,
            "plugin_name": str(display_name),
            "reason": str(reason or "").strip(),
            "fields": fields,
            "created_at": _iso_now(),
        }
        st.pending_secret_prompt = payload
        self._emit(
            st.thread_id,
            "plugin.secret_prompt.requested",
            {"thread_id": st.thread_id, "secret_prompt": payload},
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        st.pending_secret_prompt_futures[prompt_id] = fut
        try:
            res = await fut
        finally:
            st.pending_secret_prompt_futures.pop(prompt_id, None)
            if st.pending_secret_prompt and st.pending_secret_prompt.get("prompt_id") == prompt_id:
                st.pending_secret_prompt = None

        if res.get("cancelled"):
            return {
                "ok": False,
                "status": "cancelled",
                "cancelled": True,
                "prompt_id": prompt_id,
                "plugin_id": plugin_id,
                "configured_keys": res.get("configured_keys", []),
                "missing_required_keys": res.get("missing_required_keys", []),
                "message": "User cancelled the secret configuration form.",
            }

        return {
            "ok": True,
            "status": "submitted",
            "cancelled": False,
            "prompt_id": prompt_id,
            "plugin_id": plugin_id,
            "updated_keys": res.get("updated_keys", []),
            "configured_keys": res.get("configured_keys", []),
            "missing_required_keys": res.get("missing_required_keys", []),
            "reloaded": bool(res.get("reloaded", False)),
            "requires_thread_reload": bool(res.get("reloaded", False)),
        }

    async def _rpc_plugin_secret_prompt_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        """Resolve a zero-knowledge secret prompt without exposing secret values to the model."""
        from ..errors import invalid_params

        thread_id = str(params.get("thread_id") or "").strip()
        prompt_id = str(params.get("prompt_id") or "").strip()
        if not thread_id or not prompt_id:
            raise invalid_params("thread_id and prompt_id are required")

        st = self._require_thread(thread_id)
        cancelled = bool(params.get("cancelled", False))
        reload_plugin = bool(params.get("reload_plugin", True))
        client_id = str(params.get("client_id") or "").strip() or None

        pending = st.pending_secret_prompt
        plugin_id = str(
            (pending.get("plugin_id") if isinstance(pending, dict) else "")
            or params.get("plugin_id")
            or ""
        ).strip()
        if not plugin_id:
            raise invalid_params("plugin_id could not be determined for secret prompt")

        manifest = self.marketplace.get_installed_manifest(plugin_id)
        declared = manifest.secrets or {}
        declared_keys = list(declared.keys())
        updated_keys: list[str] = []
        reloaded = False

        if not cancelled:
            raw_secrets = params.get("secrets")
            if not isinstance(raw_secrets, dict):
                raise invalid_params("secrets must be a JSON object when not cancelled")
            filtered: dict[str, str] = {}
            for k, v in raw_secrets.items():
                sk = str(k).strip()
                sv = str(v) if v is not None else ""
                if sk in declared and sv.strip():
                    filtered[sk] = sv
            if filtered:
                updated_keys = self.secret_store.set_secrets(
                    plugin_id,
                    filtered,
                    declared_keys=declared_keys,
                )
                if reload_plugin and (
                    self.plugin_host.is_running
                    or any(
                        r.get("plugin_id") == plugin_id and r.get("enabled", True)
                        for r in self.marketplace.list_installed()
                    )
                ):
                    await self._sync_stable_plugins(force_reload=True)
                    reloaded = True

        fresh_status = self.secret_store.status(plugin_id, declared_secrets=declared)
        fresh_entries = [e for e in (fresh_status.get("keys") or []) if isinstance(e, dict)]
        configured_keys = [str(e["key"]) for e in fresh_entries if e.get("configured")]
        missing_required_keys = [
            str(e["key"]) for e in fresh_entries if e.get("required") and not e.get("configured")
        ]

        sanitized_result = {
            "cancelled": cancelled,
            "plugin_id": plugin_id,
            "updated_keys": updated_keys,
            "configured_keys": configured_keys,
            "missing_required_keys": missing_required_keys,
            "reloaded": reloaded,
        }

        fut = st.pending_secret_prompt_futures.get(prompt_id)
        accepted = False
        if fut is not None and not fut.done():
            fut.set_result(sanitized_result)
            accepted = True
        if st.pending_secret_prompt and st.pending_secret_prompt.get("prompt_id") == prompt_id:
            st.pending_secret_prompt = None
        if accepted:
            self._emit(
                thread_id,
                "plugin.secret_prompt.resolved",
                {
                    "thread_id": thread_id,
                    "prompt_id": prompt_id,
                    "plugin_id": plugin_id,
                    "cancelled": cancelled,
                    "updated_keys": updated_keys,
                    "configured_keys": configured_keys,
                    "missing_required_keys": missing_required_keys,
                    "reloaded": reloaded,
                    "resolved_by": client_id,
                },
            )
        return {
            "accepted": accepted,
            "prompt_id": prompt_id,
            **sanitized_result,
        }

    async def _execute_deferred_thread_reload(
        self, thread_id: str, reload_req: dict[str, Any]
    ) -> None:
        """Run a model-scheduled thread reload right after the active turn completes."""
        try:
            res = await self._rpc_thread_reload(
                {
                    "thread_id": thread_id,
                    "reload_plugins": bool(reload_req.get("reload_plugins", True)),
                    "reload_static_prefix": True,
                    "archive_parent": True,
                }
            )
            new_thread = res.get("thread") if isinstance(res, dict) else None
            new_id = ""
            if isinstance(res, dict):
                new_id = str(
                    res.get("thread_id")
                    or (new_thread.get("thread_id") if isinstance(new_thread, dict) else "")
                    or ""
                )
            if new_id:
                self._emit_global(
                    "thread.reloaded",
                    {
                        "old_thread_id": thread_id,
                        "new_thread_id": new_id,
                        "thread": new_thread if isinstance(new_thread, dict) else res,
                        "reason": str(reload_req.get("reason") or ""),
                    },
                )
        except Exception as exc:  # noqa: BLE001
            self._emit(
                thread_id,
                "error",
                {
                    "kind": "error",
                    "status": "completed",
                    "error": {
                        "type": type(exc).__name__,
                        "message": f"Scheduled thread reload failed: {exc}",
                    },
                },
            )

    async def _tool_context_manage(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        action: str,
        segment_id: str = "",
        step_range: list[int] | None = None,
        instructions: str = "",
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        act = str(action or "").strip().lower()
        try:
            if act == "inspect":
                res = await self._rpc_context_inspect({"thread_id": st.thread_id})
                budget = int(res.get("context_budget") or 0)
                active_tokens = int(st.engine._active_tokens())
                util_pct = round((active_tokens / budget) * 100.0, 1) if budget > 0 else 0.0
                segs_summary = []
                for s in res.get("segments") or []:
                    if not isinstance(s, dict):
                        continue
                    segs_summary.append(
                        {
                            "id": s.get("id"),
                            "step_start": s.get("step_start"),
                            "step_end": s.get("step_end"),
                            "tokens": s.get("tokens"),
                            "folded": bool(s.get("folded", False)),
                            "pinned": bool(s.get("pinned", False)),
                            "has_error": bool(s.get("has_error", False)),
                            "summary": str(s.get("summary") or "")[:140],
                        }
                    )
                return {
                    "ok": True,
                    "action": "inspect",
                    "thread_id": st.thread_id,
                    "context_budget": budget,
                    "active_tokens": active_tokens,
                    "utilization_pct": util_pct,
                    "horizon_step": res.get("horizon_step", 0),
                    "pinned_segment_ids": res.get("pinned_segment_ids", []),
                    "archived_step_count": len(res.get("archived_step_ids") or []),
                    "segments": segs_summary,
                }

            if act in ("pin", "unpin"):
                pin_params: dict[str, Any] = {
                    "thread_id": st.thread_id,
                    "pinned": act == "pin",
                }
                if str(segment_id or "").strip():
                    pin_params["segment_id"] = str(segment_id).strip()
                elif isinstance(step_range, list) and len(step_range) == 2:
                    pin_params["step_range"] = [int(step_range[0]), int(step_range[1])]
                else:
                    return {
                        "ok": False,
                        "error": f"segment_id or step_range [lo, hi] is required for {act}",
                    }
                res = await self._rpc_context_pin(pin_params)
                return {"ok": True, "action": act, **res}

            if act == "compact":
                fold_params: dict[str, Any] = {"thread_id": st.thread_id}
                if str(instructions or "").strip():
                    fold_params["instructions"] = str(instructions).strip()
                res = await self._rpc_context_fold(fold_params)
                return {
                    "ok": True,
                    "action": "compact",
                    "fold_action": res.get("action"),
                    "reason": res.get("reason"),
                    "folded_segments": res.get("segments", []),
                    "horizon_step": res.get("horizon_step"),
                    "before_tokens": res.get("before_tokens"),
                    "after_tokens": res.get("after_tokens"),
                    "saved_tokens": res.get("saved_tokens"),
                }

            return {"ok": False, "error": f"unknown context action: {act!r}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": act, "error": str(exc)}

    async def _tool_automation_manage(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        action: str,
        automation_id: str = "",
        run_id: str = "",
        name: str = "",
        prompt: str = "",
        description: str = "",
        cron: str = "",
        trigger: dict[str, Any] | None = None,
        template_id: str = "",
        enabled: bool | None = None,
        workspace_root: str = "",
        source: str = "all",
        definition: dict[str, Any] | None = None,
        patch: dict[str, Any] | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        del turn_id
        st = thread if thread is not None else self._require_thread(thread_id)
        act = str(action or "").strip().lower()
        aid = str(automation_id or "").strip()
        rid = str(run_id or "").strip()
        ws = str(workspace_root or st.workspace_root or self.default_workspace)

        if act == "trust":
            return {
                "ok": False,
                "error": (
                    "Models cannot trust repo-shared .tobi/automations/*.toml files; "
                    "the user must explicitly review and trust their SHA-256 hash."
                ),
            }

        mutating_actions = {
            "create",
            "update",
            "enable",
            "disable",
            "delete",
            "run_now",
            "cancel_run",
        }
        if act in mutating_actions:
            if st.subagent_run_id or st.run_id:
                return {
                    "ok": False,
                    "error": (
                        f"automation(action={act!r}) is not allowed inside subagents or "
                        "background automation runs; only read-only inspection is permitted."
                    ),
                }
            if getattr(st, "plan_mode", False):
                return {
                    "ok": False,
                    "error": (
                        f"automation(action={act!r}) is blocked while read-only Plan Mode is active."
                    ),
                }

        try:
            if act == "list":
                list_params: dict[str, Any] = {"workspace_root": ws, "source": source or "all"}
                if enabled is not None:
                    list_params["enabled"] = bool(enabled)
                res = await self._rpc_automation_list(list_params)
                items = []
                for a in res.get("automations") or []:
                    if not isinstance(a, dict):
                        continue
                    adef = a.get("definition") if isinstance(a.get("definition"), dict) else {}
                    items.append(
                        {
                            "id": a.get("id") or a.get("automation_id"),
                            "name": a.get("name") or adef.get("name"),
                            "description": a.get("description") or adef.get("description"),
                            "enabled": a.get("enabled", True),
                            "source": a.get("source"),
                            "trusted": a.get("trusted"),
                            "trigger": a.get("trigger") or adef.get("trigger"),
                            "next_run_at": a.get("next_run_at"),
                            "last_run_status": a.get("last_run_status"),
                        }
                    )
                return {"ok": True, "action": "list", "count": len(items), "automations": items}

            if act == "get":
                if not aid:
                    return {"ok": False, "error": "automation_id is required for get"}
                res = await self._rpc_automation_get({"automation_id": aid, "workspace_root": ws})
                return {"ok": True, "action": "get", **res}

            if act == "templates":
                res = await self._rpc_automation_template_list({})
                return {"ok": True, "action": "templates", **res}

            if act == "runs":
                run_params: dict[str, Any] = {"limit": max(1, min(100, int(limit or 20)))}
                if aid:
                    run_params["automation_id"] = aid
                res = await self._rpc_automation_run_list(run_params)
                return {"ok": True, "action": "runs", **res}

            if act == "run_get":
                if not rid:
                    return {"ok": False, "error": "run_id is required for run_get"}
                res = await self._rpc_automation_run_get({"run_id": rid})
                return {"ok": True, "action": "run_get", **res}

            if act == "create":
                create_params: dict[str, Any] = {
                    "workspace_root": ws,
                    "enabled": True if enabled is None else bool(enabled),
                }
                if str(template_id or "").strip():
                    create_params["template_id"] = str(template_id).strip()
                merged_def: dict[str, Any] = (
                    dict(definition) if isinstance(definition, dict) else {}
                )
                if str(name or "").strip():
                    merged_def["name"] = str(name).strip()
                if str(prompt or "").strip():
                    merged_def["prompt"] = str(prompt).strip()
                if str(description or "").strip():
                    merged_def["description"] = str(description).strip()
                if isinstance(trigger, dict) and trigger:
                    merged_def["trigger"] = dict(trigger)
                elif str(cron or "").strip():
                    merged_def["trigger"] = {"type": "cron", "cron": str(cron).strip()}
                elif "trigger" not in merged_def and not create_params.get("template_id"):
                    merged_def["trigger"] = {"type": "manual"}
                if merged_def:
                    create_params["definition"] = merged_def
                res = await self._rpc_automation_create(create_params)
                return {"ok": True, "action": "create", **res}

            if act == "update":
                if not aid:
                    return {"ok": False, "error": "automation_id is required for update"}
                merged_patch: dict[str, Any] = dict(patch) if isinstance(patch, dict) else {}
                if str(name or "").strip():
                    merged_patch["name"] = str(name).strip()
                if str(prompt or "").strip():
                    merged_patch["prompt"] = str(prompt).strip()
                if str(description or "").strip():
                    merged_patch["description"] = str(description).strip()
                if enabled is not None:
                    merged_patch["enabled"] = bool(enabled)
                if isinstance(trigger, dict) and trigger:
                    merged_patch["trigger"] = dict(trigger)
                elif str(cron or "").strip():
                    merged_patch["trigger"] = {"type": "cron", "cron": str(cron).strip()}
                if not merged_patch:
                    return {
                        "ok": False,
                        "error": "update requires patch or at least one field (name, prompt, cron, trigger, enabled, description)",
                    }
                res = await self._rpc_automation_update(
                    {"automation_id": aid, "patch": merged_patch}
                )
                return {"ok": True, "action": "update", **res}

            if act == "enable":
                if not aid:
                    return {"ok": False, "error": "automation_id is required for enable"}
                res = await self._rpc_automation_enable(
                    {"automation_id": aid, "workspace_root": ws}
                )
                return {"ok": True, "action": "enable", **res}

            if act == "disable":
                if not aid:
                    return {"ok": False, "error": "automation_id is required for disable"}
                res = await self._rpc_automation_disable(
                    {"automation_id": aid, "workspace_root": ws}
                )
                return {"ok": True, "action": "disable", **res}

            if act == "delete":
                if not aid:
                    return {"ok": False, "error": "automation_id is required for delete"}
                res = await self._rpc_automation_delete({"automation_id": aid})
                return {"ok": True, "action": "delete", **res}

            if act == "run_now":
                if not aid:
                    return {"ok": False, "error": "automation_id is required for run_now"}
                res = await self._rpc_automation_run_trigger(
                    {"automation_id": aid, "workspace_root": ws}
                )
                return {"ok": True, "action": "run_now", **res}

            if act == "cancel_run":
                if not rid:
                    return {"ok": False, "error": "run_id is required for cancel_run"}
                res = await self._rpc_automation_run_cancel({"run_id": rid})
                return {"ok": True, "action": "cancel_run", **res}

            return {"ok": False, "error": f"unknown automation action: {act!r}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": act, "error": str(exc)}

    async def _tool_ptc_exec(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        code: str,
        description: str = "",
        timeout_s: float = 120.0,
    ) -> Any:
        from ..tools.ptc_runtime import run_ptc_worker

        st = thread if thread is not None else self._require_thread(thread_id)
        return await run_ptc_worker(
            kernel=self,
            st=st,
            turn_id=turn_id,
            mode="script",
            code=str(code or ""),
            timeout_s=float(timeout_s or 120.0),
        )

    async def _tool_project_tool(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        action: str,
        name: str = "",
        args: dict[str, Any] | None = None,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        code: str = "",
        overwrite: bool = False,
        timeout_s: float = 120.0,
    ) -> Any:
        from ..tools.core import ToolResult
        from ..tools.project_tools import (
            delete_project_tool,
            discover_project_tools,
            get_project_tool,
            save_project_tool,
            trust_project_tool,
        )
        from ..tools.ptc_runtime import run_ptc_worker

        st = thread if thread is not None else self._require_thread(thread_id)
        act = str(action or "").strip().lower()
        tname = str(name or "").strip()

        if act == "trust":
            return ToolResult(
                ok=False,
                error=(
                    "project_tool(action='trust') is forbidden for models; "
                    "untrusted .tobi/tools/*.py scripts are trusted only when the user approves execution."
                ),
                exit_code=126,
                tool_name="project_tool",
            )

        if st.subagent_run_id and act in ("save", "delete"):
            return ToolResult(
                ok=False,
                error=(
                    f"project_tool(action={act!r}) is not allowed inside subagent threads; "
                    "only list, inspect, and run are permitted."
                ),
                exit_code=126,
                tool_name="project_tool",
            )

        try:
            if act == "list":
                specs = discover_project_tools(st.workspace_root)
                out = {
                    "ok": True,
                    "action": "list",
                    "count": len(specs),
                    "tools": [s.to_summary_dict() for s in specs],
                }
                return ToolResult(
                    ok=True,
                    output=json.dumps(out, ensure_ascii=False, indent=2),
                    tool_name="project_tool",
                )

            if act == "inspect":
                if not tname:
                    return ToolResult(
                        ok=False,
                        error="name is required for project_tool(action='inspect')",
                        exit_code=1,
                        tool_name="project_tool",
                    )
                spec = get_project_tool(st.workspace_root, tname)
                if spec is None:
                    return ToolResult(
                        ok=False,
                        error=f"Project tool {tname!r} not found in .tobi/tools/",
                        exit_code=1,
                        tool_name="project_tool",
                    )
                src = spec.path.read_text(encoding="utf-8", errors="replace")
                out = {
                    "ok": True,
                    "action": "inspect",
                    "tool": spec.to_summary_dict(),
                    "code": src,
                }
                return ToolResult(
                    ok=True,
                    output=json.dumps(out, ensure_ascii=False, indent=2),
                    tool_name="project_tool",
                )

            if act == "save":
                import hashlib

                approved_map = getattr(st, "_human_approved_project_tools", None)
                approved_code_sha = (
                    approved_map.pop(f"save:{tname}", None)
                    if isinstance(approved_map, dict)
                    else None
                )
                code_sha = hashlib.sha256(str(code or "").encode("utf-8")).hexdigest()
                spec = save_project_tool(
                    st.workspace_root,
                    name=tname,
                    description=description,
                    code=code,
                    parameters=parameters,
                    overwrite=bool(overwrite),
                )
                # Only pin global SHA-256 trust when a human explicitly approved this exact code
                # (never self-trust silently under Full Access / approval_policy="never").
                human_approved = bool(approved_code_sha and approved_code_sha == code_sha)
                if human_approved:
                    trust_project_tool(spec.path, spec.sha256, name=spec.name)
                out = {
                    "ok": True,
                    "action": "save",
                    "tool": {**spec.to_summary_dict(), "trusted": human_approved},
                    "usage": (
                        f"Saved to {spec.path}. Run in normal mode via "
                        f"project_tool(action='run', name={spec.name!r}, args={{...}}) "
                        f"or inside ptc_exec via await tobi.project_tool({spec.name!r}, {{...}})."
                    ),
                }
                return ToolResult(
                    ok=True,
                    output=json.dumps(out, ensure_ascii=False, indent=2),
                    tool_name="project_tool",
                    is_edit=True,
                    file_paths=[str(spec.path)],
                )

            if act == "delete":
                if not tname:
                    return ToolResult(
                        ok=False,
                        error="name is required for project_tool(action='delete')",
                        exit_code=1,
                        tool_name="project_tool",
                    )
                deleted = delete_project_tool(st.workspace_root, tname)
                if not deleted:
                    return ToolResult(
                        ok=False,
                        error=f"Project tool {tname!r} not found in .tobi/tools/",
                        exit_code=1,
                        tool_name="project_tool",
                    )
                out = {"ok": True, "action": "delete", "name": tname}
                return ToolResult(
                    ok=True,
                    output=json.dumps(out, ensure_ascii=False),
                    tool_name="project_tool",
                    is_edit=True,
                )

            if act == "run":
                import hashlib

                if not tname:
                    return ToolResult(
                        ok=False,
                        error="name is required for project_tool(action='run')",
                        exit_code=1,
                        tool_name="project_tool",
                    )
                spec = get_project_tool(st.workspace_root, tname)
                if spec is None or not spec.has_run_entry:
                    return ToolResult(
                        ok=False,
                        error=f"Project tool {tname!r} not found (or missing run(args, tobi)) in .tobi/tools/",
                        exit_code=1,
                        tool_name="project_tool",
                    )
                # Read bytes ONCE and verify exact SHA-256 to eliminate TOCTOU races.
                raw_bytes = spec.path.read_bytes()
                actual_sha = hashlib.sha256(raw_bytes).hexdigest()
                if actual_sha != spec.sha256:
                    return ToolResult(
                        ok=False,
                        error=f"Project tool {tname!r} changed on disk during verification; aborting.",
                        exit_code=126,
                        tool_name="project_tool",
                    )
                if not spec.trusted:
                    from .approval_rules import normalize_approval_policy

                    approved_map = getattr(st, "_human_approved_project_tools", None)
                    approved_sha = (
                        approved_map.pop(f"run:{tname}", None)
                        if isinstance(approved_map, dict)
                        else None
                    )
                    if approved_sha == actual_sha:
                        trust_project_tool(spec.path, actual_sha, name=spec.name)
                    elif normalize_approval_policy(st.approval_policy) != "never":
                        return ToolResult(
                            ok=False,
                            error=(
                                f"Project tool {tname!r} is untrusted (sha256={actual_sha[:12]}) "
                                "and does not match a human-approved digest; aborting."
                            ),
                            exit_code=126,
                            tool_name="project_tool",
                        )
                verified_code = raw_bytes.decode("utf-8")
                return await run_ptc_worker(
                    kernel=self,
                    st=st,
                    turn_id=turn_id,
                    mode="project_tool",
                    code=verified_code,
                    tool_path=str(spec.path),
                    tool_args=args if isinstance(args, dict) else {},
                    timeout_s=float(timeout_s or 120.0),
                )

            return ToolResult(
                ok=False,
                error=f"Unknown project_tool action: {act!r}",
                exit_code=1,
                tool_name="project_tool",
            )
        except Exception as exc:  # noqa: BLE001
            return ToolResult(
                ok=False,
                error=str(exc),
                output=f"[project_tool error] {exc}",
                exit_code=1,
                tool_name="project_tool",
            )

    async def _tool_sandbox_manage(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        action: str,
        name: str = "",
        snapshot_id: str = "",
        instance_id: str = "",
        count: int = 1,
        workspace_mode: str = "worktree",
        relay_artifacts: bool = False,
        include_tier2: bool = True,
        paths: list[str] | None = None,
        destination: str = "relay",
    ) -> dict[str, Any]:
        """Model-callable sandbox scaling & snapshot manager (never switches current thread sandbox)."""
        st = thread if thread is not None else self._require_thread(thread_id)
        act = str(action or "").strip().lower()
        mutating_actions = {"snapshot_save", "fork", "artifact_export", "destroy_fork"}

        if st.subagent_run_id and act in mutating_actions:
            return {
                "ok": False,
                "error": (
                    f"sandbox_manage(action={act!r}) is not allowed inside subagent threads; "
                    "only read-only status/snapshot_list are permitted."
                ),
            }
        if st.sandbox_policy == "read-only" and act in mutating_actions:
            return {
                "ok": False,
                "error": (
                    f"sandbox_manage(action={act!r}) is blocked under read-only sandbox policy."
                ),
            }

        ws = str(st.workspace_root or "").strip()
        backend_id = str(st.sandbox_backend or "local-os")

        try:
            if act == "status":
                env_res = await self._rpc_sandbox_env_status(
                    {"workspace_root": ws, "backend_id": backend_id}
                )
                global_res = await self._rpc_sandbox_global_list({"include_snapshots": False})
                return {
                    "ok": True,
                    "action": "status",
                    "thread_id": st.thread_id,
                    "backend_id": backend_id,
                    "policy": st.sandbox_policy,
                    "env": env_res,
                    "active_forks": [
                        f for f in global_res.get("forks") or [] if f.get("source_root") == ws
                    ],
                }

            if act == "snapshot_list":
                res = await self._rpc_sandbox_snapshot_list(
                    {"backend_id": backend_id, "workspace_root": ws}
                )
                return {"ok": True, "action": "snapshot_list", **res}

            if act == "snapshot_save":
                snap_name = str(name or "").strip() or f"ckpt-{st.turn_index}"
                res = await self._rpc_sandbox_snapshot_save(
                    {
                        "thread_id": st.thread_id,
                        "name": snap_name,
                        "include_tier2": bool(include_tier2),
                    }
                )
                return {"ok": True, "action": "snapshot_save", **res}

            if act == "fork":
                clamped = max(1, min(4, int(count or 1)))
                payload: dict[str, Any] = {
                    "count": clamped,
                    "workspace_mode": str(workspace_mode or "worktree").strip() or "worktree",
                    "relay_artifacts": bool(relay_artifacts),
                }
                if str(snapshot_id or "").strip():
                    payload["snapshot_id"] = str(snapshot_id).strip()
                else:
                    payload["source_thread_id"] = st.thread_id
                res = await self._rpc_sandbox_fork(payload)
                return {"ok": True, "action": "fork", **res}

            if act == "artifact_export":
                payload = {
                    "thread_id": st.thread_id,
                    "destination": str(destination or "relay").strip() or "relay",
                }
                if paths:
                    payload["paths"] = list(paths)
                res = await self._rpc_sandbox_artifact_export(payload)
                return {"ok": True, "action": "artifact_export", **res}

            if act == "destroy_fork":
                iid = str(instance_id or "").strip()
                if not iid:
                    return {"ok": False, "error": "instance_id is required for destroy_fork"}
                res = await self._rpc_sandbox_fork_destroy(
                    {"instance_id": iid, "backend_id": backend_id}
                )
                return {"ok": True, "action": "destroy_fork", **res}

            return {"ok": False, "error": f"Unknown sandbox_manage action: {act!r}"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": act, "error": str(exc)}
