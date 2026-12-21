"""Slash command registry execution and core session/lifecycle slash handlers."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from ...errors import (
    invalid_params,
)


class CommandCoreMethodsMixin:
    """RPC handlers for ``command.list`` and core ``command.execute`` routing."""

    # ------------------------------------------------------------------
    # §7.2 command.list / execute
    # ------------------------------------------------------------------
    async def _rpc_command_list(self, params: dict[str, Any]) -> dict[str, Any]:
        await self._ensure_stable_plugins_loaded()
        cmds = list(self.commands.values())
        seen = {c["name"] for c in cmds}
        for pc in self.plugin_host.list_commands():
            cname = str(pc.get("name") or "")
            if not cname or cname in seen:
                continue
            seen.add(cname)
            cmds.append(
                {
                    "name": cname,
                    "aliases": list(pc.get("aliases") or []),
                    "args_schema": pc.get("args_schema") or {"type": "object", "properties": {}},
                    "description": str(pc.get("description") or ""),
                    "scope": "thread",
                    "category": "plugin",
                    "plugin_id": pc.get("plugin_id"),
                }
            )
        ws = self._resolve_command_workspace(params)
        for sk in self._mention_discover_skills(ws):
            meta = sk.get("metadata") if isinstance(sk.get("metadata"), dict) else {}
            if meta.get("user_invocable", True) is False:
                continue
            sname = str(sk.get("label") or "").strip()
            if not sname or sname in seen:
                continue
            seen.add(sname)
            skill_path = str(meta.get("path") or "").strip()
            entry: dict[str, Any] = {
                "name": sname,
                "aliases": [],
                "args_schema": {"type": "object", "properties": {}},
                "description": str(sk.get("description") or f"Run {sname} skill"),
                "scope": "global",
                "category": "skill",
            }
            if skill_path:
                entry["skill_path"] = skill_path
            cmds.append(entry)
        return {"commands": cmds}

    async def _rpc_command_execute(self, params: dict[str, Any]) -> dict[str, Any]:
        name = (params.get("command") or "").lstrip("/")
        canonical = (
            name
            if name in self.commands
            else next(
                (c["name"] for c in self.commands.values() if name in (c.get("aliases") or [])),
                None,
            )
        )
        if canonical is not None:
            handler = getattr(self, f"_cmd_{canonical.replace('-', '_')}", None)
            if handler is None:
                return {"kind": "message", "output": f"/{canonical}: acknowledged"}
            result = handler(params)
            if hasattr(result, "__await__"):
                result = await result
            return result

        await self._ensure_stable_plugins_loaded()
        for pc in self.plugin_host.list_commands():
            cname = str(pc.get("name") or "").lstrip("/")
            aliases = [str(a).lstrip("/") for a in (pc.get("aliases") or [])]
            if name == cname or name in aliases:
                tid = str(params.get("thread_id") or "")
                ws = self._require_thread(tid).workspace_root if tid else self.default_workspace
                return await self.plugin_host.invoke_command(
                    str(pc["plugin_id"]),
                    cname,
                    args=str(params.get("args") or ""),
                    parsed_args=params.get("parsed_args")
                    if isinstance(params.get("parsed_args"), dict)
                    else None,
                    thread_id=tid,
                    workspace_root=ws,
                )
        ws = self._resolve_command_workspace(params)
        needle = name.lower()
        for sk in self._mention_discover_skills(ws):
            meta = sk.get("metadata") if isinstance(sk.get("metadata"), dict) else {}
            if meta.get("user_invocable", True) is False:
                continue
            sname = str(sk.get("label") or "").strip()
            sref = str(sk.get("ref") or "").strip()
            if not sname or (sname.lower() != needle and sref.lower() != needle):
                continue
            from ...prompts import render_command_prompt

            args = str(params.get("args") or "").strip()
            user_args_block = f"\n\nUser request:\n{args}" if args else ""
            prompt = render_command_prompt(
                "cmd_skill_invoke",
                skill_name=sname,
                skill_path=str(meta.get("path") or ""),
                user_args_block=user_args_block,
            )
            disp = f"/{sname} {args}".strip()
            return {"kind": "prompt", "prompt": prompt, "display_prompt": disp, "output": disp}
        raise invalid_params(f"unknown command: {name}")

    def _cmd_status(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        return {
            "kind": "message",
            "output": (
                f"thread_id={st.thread_id} head_seq={self.store.head_seq(st.thread_id)} "
                f"provider={st.provider or 'auto'} model={st.model} profile={st.profile_name} "
                f"sandbox={st.sandbox_policy} digest={st.frozen_toolset_digest[:16]}..."
            ),
        }

    async def _cmd_connect(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers import PROVIDER_PRESETS, list_configured_providers

        tid = params.get("thread_id")
        ws = self._require_thread(tid).workspace_root if tid else self.default_workspace
        args = str(params.get("args") or "").strip()
        status = list_configured_providers(workspace_root=ws)
        summary = _format_providers_summary(status)
        if args in ("list", "status"):
            return {"kind": "message", "output": summary, "providers": status}
        if not args:
            return {
                "kind": "provider_wizard",
                "output": summary,
                "providers": status,
                "ui_action": {"type": "open_settings", "category": "models"},
            }
        parts = args.split(None, 1)
        prov_name = parts[0].strip()
        model_override = parts[1].strip() if len(parts) > 1 else None
        known = {p["name"] for p in status.get("providers", [])} | set(PROVIDER_PRESETS)
        if prov_name not in known:
            raise invalid_params(f"unknown provider: {prov_name}")
        if tid:
            cfg_params: dict[str, Any] = {"thread_id": tid, "provider": prov_name}
            if model_override:
                cfg_params["model"] = model_override
            res = await self._rpc_thread_configure(cfg_params)
            return {
                "kind": "message",
                "output": (
                    f"Switched thread {tid} to provider={res.get('provider')} "
                    f"model={res.get('model')} ({res.get('provider_protocol')})"
                ),
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        return {"kind": "message", "output": summary, "provider": prov_name, "providers": status}

    async def _cmd_provider(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._cmd_connect(params)

    def _cmd_require_thread(self, params: dict[str, Any], cmd_name: str) -> Any:
        tid = params.get("thread_id")
        if not tid:
            raise invalid_params(f"thread_id is required for /{cmd_name}")
        return self._require_thread(str(tid))

    def _cmd_cost(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "cost")
        from tobi_core.types import TokenUsage

        tel = self._build_telemetry(st, TokenUsage())
        cost = tel["cost"]
        src = cost.get("pricing_source")
        if src == "estimated_ratio":
            spend_str = "estimated_ratio (USD cost unavailable)"
        else:
            turn_usd = cost.get("turn_cost_usd")
            sess_usd = cost.get("session_cost_usd")
            saved_usd = cost.get("cache_saved_usd")
            spend_str = (
                f"turn=${turn_usd or 0:.4f} session=${sess_usd or 0:.4f} "
                f"saved=${saved_usd or 0:.4f} ({src})"
            )
        out = (
            f"Cost ({tel['model']}, {tel['profile']}): {spend_str}\n"
            f"Tokens: prompt={tel['prompt_tokens']} cached={tel['cached_tokens']} "
            f"output={tel['output_tokens']} active={tel['est_active_tokens']}/{tel['context_budget']} "
            f"kv_hit={tel['kv_hit_rate'] * 100:.1f}%"
        )
        return {
            "kind": "message",
            "output": out,
            "telemetry": tel,
            "ui_action": {"type": "open_telemetry"},
        }

    def _cmd_hooks(self, params: dict[str, Any]) -> dict[str, Any]:
        items = self.hook_registry.describe()
        lines = [f"Registered middleware hooks ({len(items)}):"]
        for item in items:
            if isinstance(item, dict):
                ev = item.get("event") or item.get("name") or "hook"
                cnt = item.get("count")
                handlers = item.get("handlers") or item.get("names")
                detail = (
                    f"{cnt} handlers"
                    if cnt is not None
                    else (", ".join(str(h) for h in handlers) if handlers else "active")
                )
                lines.append(f" - {ev}: {detail}")
            else:
                lines.append(f" - {item}")
        return {"kind": "items", "items": items, "output": "\n".join(lines)}

    async def _cmd_reload(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_args = str(params.get("args") or "").strip()
        parsed = params.get("parsed_args") if isinstance(params.get("parsed_args"), dict) else {}
        tokens = raw_args.lower().split()
        apply_mode = (
            bool(parsed.get("apply"))
            or parsed.get("mode") == "thread"
            or any(t in ("--apply", "apply", "thread") for t in tokens)
        )
        tid = params.get("thread_id")

        if apply_mode:
            if not tid:
                raise invalid_params("thread_id is required for /reload --apply")
            res = await self._rpc_thread_reload(
                {
                    "thread_id": str(tid),
                    "reload_plugins": True,
                    "reload_static_prefix": True,
                }
            )
            ttl_note = (
                "KV TTL expired (zero penalty)"
                if res["ttl_expired"]
                else (
                    "no prefix/toolset change (KV-warm)"
                    if res["kv_penalty_free"]
                    else "re-froze toolset/static prefix on continuation thread"
                )
            )
            return {
                "kind": "action",
                "action": "switch_thread",
                "thread_id": res["thread_id"],
                "parent_thread_id": res["parent_thread_id"],
                "archived_parent_thread_id": res.get("archived_parent_thread_id"),
                "output": f"Reloaded thread -> {res['thread_id']} ({ttl_note}).",
                "toolset_changed": res["toolset_changed"],
                "static_prefix_changed": res["static_prefix_changed"],
                "ttl_expired": res["ttl_expired"],
                "kv_penalty_free": res["kv_penalty_free"],
                "horizon_step": res["horizon_step"],
                "frozen_toolset_digest": res["frozen_toolset_digest"],
                "sandbox_backend": res["sandbox_backend"],
                "sandbox_policy": res["sandbox_policy"],
            }

        reloaded = await self._rpc_plugin_reload({})
        toolset_changed = False
        static_prefix_changed = False
        ttl_expired = False
        if tid:
            from ...kernel.threads import _load_workspace_config, _resolve_tools_kwargs
            from ...tools.registry import ToolRegistry

            st = self._require_thread(str(tid))
            toml_cfg = _load_workspace_config(st.workspace_root)
            tools_kwargs = _resolve_tools_kwargs(toml_cfg)
            reg_sandbox = (
                st.sandbox_session
                if getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
                else st.sandbox
            )
            reg = ToolRegistry(
                st.workspace_root,
                archive_store=self.archive,
                sandbox=reg_sandbox,
                additional_roots=list(st.additional_roots),
                readonly_roots=list(st.readonly_roots),
                task_manager=self.task_manager,
                subagent_manager=self.subagent_manager,
                thread_id=st.thread_id,
                session_store=self.store,
                marketplace=self.marketplace,
                plan_handler=self,
                intelligent_ui_mode=getattr(st.registry, "intelligent_ui_mode", "auto"),
                ptc_enabled=getattr(st.registry, "ptc_enabled", True),
                **tools_kwargs,
            )
            specs = (
                list(self.extra_tools)
                if st.bare
                else [
                    *self.extra_tools,
                    *self._collect_plugin_tool_specs(),
                    *self._collect_stable_plugin_tool_specs(
                        thread_id=st.thread_id, workspace_root=st.workspace_root
                    ),
                ]
            )
            deferred_catalog = self._populate_registry_with_lazy_tools(
                reg,
                specs,
                workspace_root=st.workspace_root,
                bare=st.bare,
                write_schemas=False,
            )
            self._apply_proxied_core_tools(reg, st.sandbox_session)
            fresh_digest = reg.freeze()
            toolset_changed = fresh_digest != st.frozen_toolset_digest
            fresh_prefix = self._build_static_prefix(
                st.workspace_root,
                bare=st.bare,
                append=st.append_system_prompt,
                sandbox_policy=st.sandbox_policy,
                approval_policy=st.approval_policy,
                profile_name=st.profile_name,
                model=st.model,
                provider=st.provider,
                reasoning_effort=st.reasoning_effort,
                additional_roots=list(st.additional_roots),
                deferred_tools_section=deferred_catalog,
                sandbox_session=st.sandbox_session,
                sandbox_backend=st.sandbox_backend,
                ptc_enabled=getattr(st.registry, "ptc_enabled", True),
                inline_glossary="<inline_glossary>" in (st.static_prefix or ""),
            )
            static_prefix_changed = fresh_prefix != st.static_prefix
            ttl_expired = st.cost_model.ttl_expired(time.time())

        hint_suffix = (
            " New tools or static prefix detected — run /reload --apply to switch to a continuation thread."
            if (toolset_changed or static_prefix_changed)
            else ""
        )
        return {
            "kind": "message",
            "output": f"Runtime plugins, themes, UI slots, and commands reloaded.{hint_suffix}",
            "reloaded": reloaded,
            "toolset_changed": toolset_changed,
            "static_prefix_changed": static_prefix_changed,
            "ttl_expired": ttl_expired,
            "apply_hint": "/reload --apply",
        }

    async def _cmd_reload_plugins(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._cmd_reload(params)

    def _cmd_export(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "export")
        events = self.store.events_since(st.thread_id, 0)
        from tobi_core.types import TokenUsage

        tel = self._build_telemetry(st, TokenUsage())
        payload = json.dumps(
            {"thread_id": st.thread_id, "title": st.title, "events": events, "telemetry": tel},
            indent=2,
            default=str,
        )
        return {
            "kind": "message",
            "output": f"Exported thread {st.thread_id} ({len(events)} events).",
            "export_json": payload,
            "telemetry": tel,
        }

    async def _cmd_btw(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        if not tid:
            raise invalid_params("thread_id is required for /btw")
        question = str(params.get("args") or "").strip()
        if not question:
            raw_input = str(params.get("raw_input") or "").strip()
            if raw_input.lower().startswith("/btw"):
                question = raw_input[4:].strip()
        if not question:
            return {
                "kind": "action",
                "action": "open_btw",
                "output": "Usage: /btw <question>",
            }
        res = await self._rpc_context_btw({"thread_id": tid, "question": question})
        return {
            "kind": "ephemeral",
            "output": res["answer"],
            "answer": res["answer"],
            "usage": res["usage"],
            "ephemeral": True,
        }

    def _resolve_command_workspace(self, params: dict[str, Any]) -> str:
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

    def _cmd_init(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = self._resolve_command_workspace(params)
        from ...prompts import render_command_prompt

        args = str(params.get("args") or "").strip()
        extra_instructions = f"\n\nAdditional user guidance: {args}" if args else ""
        prompt = render_command_prompt(
            "cmd_init", workspace_root=ws, extra_instructions=extra_instructions
        )
        disp = f"/init {args}".strip()
        return {"kind": "prompt", "prompt": prompt, "display_prompt": disp, "output": disp}

    def _cmd_review(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = self._resolve_command_workspace(params)
        from ...prompts import render_command_prompt

        args = str(params.get("args") or "").strip()
        scope_clause = f" (scope: {args})" if args else ""
        prompt = render_command_prompt("cmd_review", workspace_root=ws, scope_clause=scope_clause)
        disp = f"/review {args}".strip()
        return {"kind": "prompt", "prompt": prompt, "display_prompt": disp, "output": disp}

    def _cmd_grill_me(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = self._resolve_command_workspace(params)
        from ...prompts import render_command_prompt

        args = str(params.get("args") or "").strip()
        topic_clause = f" focusing on: {args}" if args else ""
        prompt = render_command_prompt("cmd_grill_me", workspace_root=ws, topic_clause=topic_clause)
        disp = f"/grill-me {args}".strip()
        return {"kind": "prompt", "prompt": prompt, "display_prompt": disp, "output": disp}

    async def _cmd_automations(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self.threads.get(str(tid)) if tid else None
        ws = str(params.get("workspace_root") or "") or (
            st.workspace_root if st is not None else self.default_workspace
        )
        raw_args = str(params.get("args") or "").strip()
        parts = raw_args.split() if raw_args else ["list"]
        sub = parts[0].lower()
        target = parts[1] if len(parts) > 1 else ""

        if sub == "list":
            items = self.automations.list_automations(workspace_root=ws)
            lines = [f"Automations ({len(items)}):"]
            for it in items:
                defn = it.get("definition") or {}
                trig = (defn.get("trigger") or {}).get("kind", "manual")
                lines.append(
                    f" - {it['id']} [{it.get('source', 'user')}] enabled={it.get('enabled')} "
                    f"trust={it.get('trust_state', 'trusted')} trigger={trig} name={defn.get('name', '')}"
                )
            res_out: dict[str, Any] = {
                "kind": "message",
                "output": "\n".join(lines),
                "automations": items,
            }
            if not raw_args:
                res_out["ui_action"] = {"type": "open_view", "view": "automations"}
            return res_out
        if sub == "runs":
            runs = self.automations.list_runs(
                automation_id=target or None, workspace_root=ws, limit=25
            )
            lines = [f"Automation runs ({len(runs)}):"]
            for r in runs:
                lines.append(
                    f" - {r['run_id']} auto={r['automation_id']} status={r['status']} "
                    f"+{r.get('diff_add', 0)}/-{r.get('diff_del', 0)}"
                )
            return {"kind": "message", "output": "\n".join(lines), "runs": runs}
        if sub == "run" and target:
            res = await self.automations.trigger_run(
                target, workspace_root=ws, trigger_kind="manual"
            )
            return {
                "kind": "message",
                "output": f"Triggered automation {target}: run_id={res.get('run_id')} status={res.get('status')}",
                "run": res,
            }
        if sub == "enable" and target:
            rec = self.automations.enable(target, workspace_root=ws)
            return {"kind": "message", "output": f"Enabled automation {target}", "automation": rec}
        if sub == "disable" and target:
            rec = self.automations.disable(target, workspace_root=ws)
            return {"kind": "message", "output": f"Disabled automation {target}", "automation": rec}
        if sub == "trust" and target:
            info = self.automations.get_automation(target, workspace_root=ws)
            sha = str(parts[2] if len(parts) > 2 else (info.get("sha256") or ""))
            rec = self.automations.trust(ws, target, sha)
            return {
                "kind": "message",
                "output": f"Trusted automation {target} ({sha[:12]})",
                "automation": rec,
            }
        if sub == "apply" and target:
            policy = parts[2] if len(parts) > 2 else "merge"
            run = await self.automations.apply_run(target, mode=policy)
            return {"kind": "message", "output": f"Applied automation run {target}", "run": run}
        if sub == "discard" and target:
            run = await self.automations.discard_run(target)
            return {"kind": "message", "output": f"Discarded automation run {target}", "run": run}
        return {
            "kind": "message",
            "output": "Usage: /automations <list|runs [id]|run <id>|enable <id>|disable <id>|trust <id>|apply <run_id>|discard <run_id>>",
        }

    async def _cmd_auto(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._cmd_automations(params)

    async def _cmd_clear(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        create_params: dict[str, Any] = {
            "workspace_root": str(
                params.get("workspace_root")
                or (st.workspace_root if st else self.default_workspace)
            ),
        }
        if st is not None:
            if st.provider:
                create_params["provider"] = st.provider
            create_params["model"] = st.model
            create_params["provider_protocol"] = st.provider_protocol
            create_params["profile"] = st.profile_name
            create_params["billing_mode"] = st.billing_mode
            create_params["sandbox_policy"] = st.sandbox_policy
            create_params["approval_policy"] = st.approval_policy
            create_params["sandbox_backend"] = st.sandbox_backend
        created = await self._rpc_thread_create(create_params)
        return {
            "kind": "action",
            "action": "switch_thread",
            "thread_id": created["thread_id"],
            "output": f"Started fresh thread {created['thread_id']}.",
        }

    async def _cmd_compact(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "compact")
        instructions = str(params.get("args") or "").strip() or None
        res = await self._rpc_context_fold(
            {"thread_id": st.thread_id, "instructions": instructions}
        )
        segs = res.get("segments") or []
        before_t = int(res.get("before_tokens") or 0)
        after_t = int(res.get("after_tokens") or 0)
        saved_t = int(res.get("saved_tokens") or 0)
        if res["action"] != "HOLD" and segs:
            output = (
                f"Compacted {len(segs)} segment(s): "
                f"{before_t:,} → {after_t:,} tokens (saved {saved_t:,}, "
                f"horizon_step={res['horizon_step']})."
            )
        else:
            reason = res.get("reason") or "no_eligible_segments"
            output = (
                f"Nothing to compact ({reason}; active {after_t:,} tokens, "
                f"horizon_step={res['horizon_step']})."
            )
        return {
            "kind": "message",
            "output": output,
            **res,
        }

    async def _cmd_context(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "context")
        res = await self._rpc_context_inspect({"thread_id": st.thread_id})
        tel = res["telemetry"]
        segs = res.get("segments") or []
        arch = res.get("archived_step_ids") or []
        pinned = res.get("pinned_segment_ids") or []
        lines = [
            f"Context for {st.thread_id} ({tel['model']}, {tel['profile']}):",
            f"  Tokens: {tel['est_active_tokens']}/{res['context_budget']} active, "
            f"kv_hit={tel['kv_hit_rate'] * 100:.1f}%, horizon_step={res['horizon_step']}",
            f"  Segments: {len(segs)} (pinned: {len(pinned)}) | Archived steps: {len(arch)}",
        ]
        for seg in segs[-8:]:
            pin_mark = " [PINNED]" if seg.get("pinned") else ""
            state_mark = "compacted" if seg.get("folded") else "active"
            seg_id = seg.get("segment_id") or seg.get("id") or "seg"
            lines.append(
                f"   - {seg_id} [{seg.get('status')}/{state_mark}]{pin_mark}: "
                f"{str(seg.get('summary') or seg.get('goal') or '')[:80]}"
            )
        return {
            "kind": "message",
            "output": "\n".join(lines),
            "telemetry": tel,
            "ui_action": {"type": "open_telemetry"},
            **res,
        }

    def _cmd_resume(self, params: dict[str, Any]) -> dict[str, Any]:
        query = str(params.get("args") or "").strip()
        threads = self.store.list_threads(limit=30)
        if query:
            matches = [
                t
                for t in threads
                if t.get("thread_id") == query
                or str(t.get("thread_id") or "").startswith(query)
                or query.lower() in str(t.get("title") or "").lower()
            ]
            if len(matches) == 1 or any(m.get("thread_id") == query for m in matches):
                target = next((m for m in matches if m.get("thread_id") == query), matches[0])
                return {
                    "kind": "action",
                    "action": "switch_thread",
                    "thread_id": target["thread_id"],
                    "output": f"Resuming thread {target['thread_id']} ({target.get('title') or 'untitled'}).",
                }
            if not matches:
                return {
                    "kind": "message",
                    "output": f"No saved thread matching {query!r}.",
                }
            threads = matches
        lines = [f"Saved threads ({len(threads)}):"]
        for t in threads[:15]:
            lines.append(
                f" - {t['thread_id']} | {t.get('title') or '(untitled)'} | {t.get('model') or '-'}"
            )
        return {
            "kind": "message",
            "output": "\n".join(lines),
            "threads": threads,
            "ui_action": {"type": "open_palette", "scope": "threads"},
        }

    async def _cmd_rewind(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "rewind")
        arg_turn = str(params.get("args") or "").strip()
        turns = self.store.list_turns(st.thread_id)
        target_turn = None
        if arg_turn:
            target_turn = next(
                (t for t in turns if t.get("turn_id") == arg_turn and t.get("checkpoint_ref")),
                None,
            )
        else:
            for t in reversed(turns):
                if t.get("checkpoint_ref"):
                    target_turn = t
                    break
        if target_turn is None:
            return {
                "kind": "message",
                "output": "No turn checkpoint found to rewind in this thread.",
            }
        restore = (Path(st.workspace_root) / ".git").exists() or (
            st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        )
        res = await self._rpc_turn_rollback(
            {
                "thread_id": st.thread_id,
                "target_turn_id": target_turn["turn_id"],
                "restore_workspace": restore,
            }
        )
        return {
            "kind": "message",
            "output": (
                f"Rewound thread {st.thread_id} to checkpoint {target_turn['turn_id']}"
                + (" (workspace restored)." if restore else " (marker only; not a Git repo).")
            ),
            "ui_action": {"type": "refresh_workspace"},
            **res,
        }

    async def _cmd_fork(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "fork")
        raw = str(params.get("args") or "").strip()
        mode = "full"
        title: str | None = None
        if raw:
            toks = raw.split(None, 1)
            if toks[0].lower() in ("full", "summary", "clean"):
                mode = toks[0].lower()
                title = toks[1].strip() if len(toks) > 1 else None
            else:
                title = raw
        fork_params: dict[str, Any] = {"thread_id": st.thread_id, "mode": mode}
        if title:
            fork_params["title"] = title
        res = await self._rpc_thread_fork(fork_params)
        return {
            "kind": "action",
            "action": "switch_thread",
            "thread_id": res["thread_id"],
            "parent_thread_id": st.thread_id,
            "output": f"Forked {st.thread_id} -> {res['thread_id']} (mode={mode}).",
            **res,
        }

    async def _cmd_rename(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "rename")
        title = str(params.get("args") or "").strip()
        if not title:
            return {"kind": "message", "output": "Usage: /rename <new title>"}
        res = await self._rpc_thread_rename({"thread_id": st.thread_id, "title": title})
        return {
            "kind": "message",
            "output": f"Renamed thread to {res['title']!r}.",
            "ui_action": {"type": "refresh_threads"},
            **res,
        }

    async def _cmd_plan(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        raw = str(params.get("args") or "").strip()
        low = raw.lower()
        if not raw:
            if st is None:
                return {"kind": "message", "output": "Usage: /plan <on|off|status|task>"}
            res = await self._rpc_thread_configure(
                {"thread_id": st.thread_id, "plan_mode": not st.plan_mode}
            )
            state_str = "ON" if res["plan_mode"] else "OFF"
            return {
                "kind": "message",
                "output": f"Plan mode is now {state_str} for thread {st.thread_id}.",
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        if low in ("on", "off", "enable", "disable", "status"):
            if st is None:
                return {"kind": "message", "output": "An active thread is required for /plan."}
            if low == "status":
                state_str = "ON" if st.plan_mode else "OFF"
                return {"kind": "message", "output": f"Plan mode: {state_str}"}
            target = low in ("on", "enable")
            res = await self._rpc_thread_configure({"thread_id": st.thread_id, "plan_mode": target})
            state_str = "ON" if res["plan_mode"] else "OFF"
            return {
                "kind": "message",
                "output": f"Plan mode is now {state_str} for thread {st.thread_id}.",
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        if st is not None and not st.plan_mode:
            await self._rpc_thread_configure({"thread_id": st.thread_id, "plan_mode": True})
        return {
            "kind": "prompt",
            "prompt": raw,
            "display_prompt": raw,
            "plan_mode": True,
            "goal_mode": False,
            "output": raw,
        }

    async def _cmd_goal(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        raw = str(params.get("args") or "").strip()
        low = raw.lower()
        if not raw:
            if st is None:
                return {
                    "kind": "message",
                    "output": (
                        "Goal mode enabled for the next conversation. "
                        "Send your goal or run /goal <task>."
                    ),
                    "goal_mode": True,
                    "plan_mode": False,
                }
            res = await self._rpc_thread_configure(
                {"thread_id": st.thread_id, "goal_mode": not getattr(st, "goal_mode", False)}
            )
            state_str = "ON" if res["goal_mode"] else "OFF"
            return {
                "kind": "message",
                "output": f"Goal mode is now {state_str} for thread {st.thread_id}.",
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        if low in ("on", "off", "enable", "disable", "status"):
            if low == "status":
                if st is None:
                    return {"kind": "message", "output": "Goal mode: OFF (no active thread)"}
                state_str = "ON" if getattr(st, "goal_mode", False) else "OFF"
                return {"kind": "message", "output": f"Goal mode: {state_str}"}
            target = low in ("on", "enable")
            if st is None:
                out: dict[str, Any] = {
                    "kind": "message",
                    "output": (
                        f"Goal mode {'enabled' if target else 'disabled'} for the next conversation."
                    ),
                    "goal_mode": target,
                }
                if target:
                    out["plan_mode"] = False
                return out
            res = await self._rpc_thread_configure({"thread_id": st.thread_id, "goal_mode": target})
            state_str = "ON" if res["goal_mode"] else "OFF"
            return {
                "kind": "message",
                "output": f"Goal mode is now {state_str} for thread {st.thread_id}.",
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        if st is not None and not getattr(st, "goal_mode", False):
            await self._rpc_thread_configure({"thread_id": st.thread_id, "goal_mode": True})
        return {
            "kind": "prompt",
            "prompt": raw,
            "display_prompt": raw,
            "goal_mode": True,
            "plan_mode": False,
            "output": raw,
        }


def _format_providers_summary(status: dict[str, Any]) -> str:
    provs = status.get("providers") or []
    if not provs:
        return "No providers configured yet. Run `tobi connect` or `tobi auth login`."
    lines = ["Configured providers:"]
    for p in provs:
        mark = "*" if p.get("is_default") else " "
        key_info = (
            f"key={p.get('key_masked')} ({p.get('key_source')})" if p.get("has_key") else "key=none"
        )
        lines.append(
            f" {mark} {p['name']}  protocol={p['protocol']}  model={p['default_model'] or '-'}  "
            f"base={p['api_base']}  {key_info}"
        )
    return "\n".join(lines)
