"""Model, config, MCP, plugin, agent, task, and worktree slash handlers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ...errors import (
    ARCHIVE_STEP_MISSING,
    RpcError,
    invalid_params,
)
from .config_providers import _redact


class CommandOpsMethodsMixin:
    """Server-side slash-command handlers for model, config, memory, and status ops."""

    async def _cmd_model(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        raw = str(params.get("args") or "").strip()
        if not raw:
            if st is not None:
                msg = (
                    f"Active model: provider={st.provider or 'auto'} model={st.model} "
                    f"profile={st.profile_name} ({st.provider_protocol})"
                )
            else:
                cfg = self._read_config("effective")
                msg = (
                    f"Default model: provider={cfg.get('default_provider') or 'auto'} "
                    f"model={cfg.get('model') or 'auto'}"
                )
            return {
                "kind": "message",
                "output": msg,
                "ui_action": {"type": "open_settings", "category": "models"},
            }
        toks = raw.split(None, 1)
        if st is not None:
            cfg_p: dict[str, Any] = {"thread_id": st.thread_id}
            if len(toks) == 2:
                cfg_p["provider"] = toks[0]
                cfg_p["model"] = toks[1]
            else:
                cfg_p["model"] = toks[0]
            res = await self._rpc_thread_configure(cfg_p)
            return {
                "kind": "message",
                "output": f"Updated thread model to {res['model']} (provider={res.get('provider') or 'auto'}).",
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        res_cfg = await self._rpc_config_set({"key": "model", "value": toks[-1], "scope": "user"})
        return {
            "kind": "message",
            "output": f"Updated default user model to {toks[-1]}.",
            **res_cfg,
        }

    async def _cmd_effort(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        raw = str(params.get("args") or "").strip().lower()
        if not raw:
            cur = (
                (st.reasoning_effort or "default")
                if st is not None
                else str(self._read_config("effective").get("reasoning_effort") or "default")
            )
            return {
                "kind": "message",
                "output": f"Reasoning effort: {cur} (valid: low|medium|high|max|default)",
            }
        if st is not None:
            res = await self._rpc_thread_configure(
                {"thread_id": st.thread_id, "reasoning_effort": raw}
            )
            return {
                "kind": "message",
                "output": f"Reasoning effort set to {res['reasoning_effort'] or 'default'}.",
                "ui_action": {"type": "refresh_thread"},
                **res,
            }
        val = None if raw == "default" else raw
        res_cfg = await self._rpc_config_set(
            {"key": "reasoning_effort", "value": val, "scope": "user"}
        )
        return {"kind": "message", "output": f"Default reasoning effort set to {raw}.", **res_cfg}

    async def _cmd_fast(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        raw = str(params.get("args") or "").strip().lower()
        if st is None:
            return {"kind": "message", "output": "An active thread is required for /fast."}
        if raw in ("on", "true", "1", "fast"):
            target_profile = "midtier-fast"
        elif raw in ("off", "false", "0", "standard"):
            target_profile = "frontier-cloud"
        elif not raw:
            target_profile = (
                "frontier-cloud" if st.profile_name == "midtier-fast" else "midtier-fast"
            )
        else:
            raise invalid_params(f"invalid /fast argument: {raw!r} (expected on|off)")
        res = await self._rpc_thread_configure(
            {"thread_id": st.thread_id, "profile": target_profile}
        )
        enabled = target_profile == "midtier-fast"
        return {
            "kind": "message",
            "output": f"Fast mode {'ON' if enabled else 'OFF'} (profile={res['profile']}).",
            "ui_action": {"type": "refresh_thread"},
            **res,
        }

    async def _cmd_permissions(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        raw = str(params.get("args") or "").strip().lower()
        if st is None:
            return {"kind": "message", "output": "An active thread is required for /permissions."}
        if not raw:
            rules = self.approval_rules.list_rules(workspace_root=st.workspace_root)
            rule_note = (
                f", auto_approval_rules={len(rules)} (`/permissions rules`)" if rules else ""
            )
            return {
                "kind": "message",
                "output": (
                    f"Thread approval_policy={st.approval_policy} "
                    f"(valid: ask|on-request|full, sandbox_policy={st.sandbox_policy}{rule_note})."
                ),
            }
        if raw == "rules":
            rules = self.approval_rules.list_rules(workspace_root=st.workspace_root)
            if not rules:
                return {"kind": "message", "output": "No saved auto-approval command prefix rules."}
            lines = ["Saved auto-approval command prefix rules:"]
            for r in rules:
                scope = "workspace" if r.get("workspace_root") else "global"
                lines.append(f"  • {r['prefix_display']} ({scope}, id={r['rule_id']})")
            return {"kind": "message", "output": "\n".join(lines), "rules": rules}
        if raw == "clear":
            cleared = self.approval_rules.clear_rules(workspace_root=st.workspace_root)
            return {
                "kind": "message",
                "output": f"Cleared {cleared} saved auto-approval prefix rule(s) for this workspace.",
                "cleared": cleared,
            }
        mapping = {
            "ask": "always-ask",
            "always-ask": "always-ask",
            "on-request": "on-request",
            "auto": "on-request",
            "full": "never",
            "never": "never",
        }
        policy = mapping.get(raw)
        if policy is None:
            raise invalid_params(f"invalid approval policy: {raw!r} (expected ask|on-request|full)")
        res = await self._rpc_thread_configure(
            {"thread_id": st.thread_id, "approval_policy": policy}
        )
        return {
            "kind": "message",
            "output": f"Updated approval_policy to {res['approval_policy']}.",
            "ui_action": {"type": "refresh_thread"},
            **res,
        }

    async def _cmd_sandbox(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        backends = (await self._rpc_sandbox_backend_list({})).get("backends") or []
        names = ", ".join(str(b.get("backend_id") or "") for b in backends)
        if st is not None:
            fs_mode = getattr(st.sandbox_session, "fs_mode", "host_shared")
            out = (
                f"Sandbox: policy={st.sandbox_policy} backend={st.sandbox_backend} "
                f"fs_mode={fs_mode}\n"
                f"Available backends: {names}\n"
                "Note: sandbox_backend is frozen at thread start (start a new thread to switch)."
            )
        else:
            out = f"Available sandbox backends: {names}"
        return {"kind": "message", "output": out, "backends": backends}

    async def _cmd_config(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = str(params.get("args") or "").strip()
        if not raw:
            res = await self._rpc_config_get({"scope": "effective"})
            cfg = res.get("config") or {}
            lines = ["Effective config (redacted):"]
            for k in sorted(cfg):
                lines.append(f" - {k} = {json.dumps(cfg[k], ensure_ascii=False)}")
            return {
                "kind": "message",
                "output": "\n".join(lines),
                "config": cfg,
                "ui_action": {"type": "open_settings", "category": "general"},
            }
        key: str
        val_raw: str | None = None
        if raw.startswith("set "):
            rest = raw[4:].strip()
            parts = rest.split(None, 1)
            key = parts[0]
            val_raw = parts[1] if len(parts) > 1 else ""
        elif "=" in raw:
            key, val_raw = (p.strip() for p in raw.split("=", 1))
        else:
            parts = raw.split(None, 1)
            key = parts[0]
            val_raw = parts[1].strip() if len(parts) > 1 else None
        if val_raw is None:
            got = await self._rpc_config_get({"key": key, "scope": "effective"})
            return {
                "kind": "message",
                "output": f"{key} = {json.dumps(_redact({'v': got.get('value')})['v'], ensure_ascii=False)}",
                **got,
            }
        try:
            parsed_val = json.loads(val_raw)
        except ValueError:
            if val_raw.lower() == "true":
                parsed_val = True
            elif val_raw.lower() == "false":
                parsed_val = False
            else:
                parsed_val = val_raw
        res_set = await self._rpc_config_set({"key": key, "value": parsed_val, "scope": "user"})
        out = f"Set {key} = {json.dumps(parsed_val, ensure_ascii=False)}"
        out_dict: dict[str, Any] = {"kind": "message", "output": out, **res_set}
        if res_set.get("requires_new_thread"):
            out_dict["apply_hint"] = "/reload --apply"
            out_dict["output"] = f"{out} (run /reload --apply or start a new thread to apply)."
        return out_dict

    async def _cmd_memory(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...runtime.memory_store import (
            detect_memory_secret,
            global_memory_dir,
            list_memory_files,
            resolve_project_memory_dir,
        )

        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        ws = str(
            params.get("workspace_root") or (st.workspace_root if st else self.default_workspace)
        )
        raw = str(params.get("args") or "").strip()
        if raw.lower().startswith("add "):
            rest = raw[4:].strip()
            target_scope = "global"
            if rest.startswith("--project "):
                target_scope = "project"
                note = rest[len("--project ") :].strip()
            elif rest == "--project":
                note = ""
            else:
                note = rest
            if not note:
                raise invalid_params("Usage: /memory add [--project] <note>")
            secret_hit = detect_memory_secret(note)
            if secret_hit:
                raise invalid_params(f"Refused to save memory note containing {secret_hit}")
            mem_dir = (
                resolve_project_memory_dir(ws) if target_scope == "project" else global_memory_dir()
            )
            mem_file = mem_dir / "MEMORY.md"
            mem_file.parent.mkdir(parents=True, exist_ok=True)
            prefix = (
                "\n"
                if mem_file.exists()
                and not mem_file.read_text("utf-8", errors="replace").endswith("\n")
                else ""
            )
            with mem_file.open("a", encoding="utf-8") as fh:
                fh.write(f"{prefix}- {note}\n")
            return {
                "kind": "message",
                "output": f"Saved {target_scope} memory note to {mem_file} (disk-only; run /reload --apply or start a new thread to inject).",
                "path": str(mem_file),
                "scope": target_scope,
                "requires_new_thread": True,
                "apply_hint": "/reload --apply",
            }
        rules = self._mention_discover_rules(ws)
        glob_dir = global_memory_dir()
        proj_dir = resolve_project_memory_dir(ws)
        glob_files = list_memory_files(glob_dir)
        proj_files = list_memory_files(proj_dir)
        mem_files = [*proj_files, *glob_files]
        lines = [f"Rules & Memory files ({len(rules) + len(mem_files)}):"]
        for r in rules:
            lines.append(f" - [{r['metadata']['scope']}] {r['label']} ({r['metadata']['path']})")
        for mf in proj_files:
            lines.append(f" - [project-memory] {mf.name} ({mf})")
        for mf in glob_files:
            lines.append(f" - [global-memory] {mf.name} ({mf})")
        out_dict: dict[str, Any] = {
            "kind": "message",
            "output": "\n".join(lines),
            "rules": rules,
            "memory_files": [str(p) for p in mem_files],
        }
        if not raw:
            out_dict["ui_action"] = {"type": "open_settings", "category": "context"}
        return out_dict

    async def _cmd_mcp(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        ws = str(
            params.get("workspace_root") or (st.workspace_root if st else self.default_workspace)
        )
        raw = str(params.get("args") or "").strip()
        parts = raw.split() if raw else ["list"]
        sub = parts[0].lower()
        if sub in ("list", "status"):
            res = await self._rpc_mcp_list({"thread_id": tid, "workspace_root": ws})
            servers = res["servers"]
            lines = [f"MCP servers ({len(servers)}):"]
            for s in servers:
                target = (
                    s.get("url")
                    or " ".join(
                        [str(s.get("command") or ""), *(str(a) for a in (s.get("args") or []))]
                    ).strip()
                )
                lines.append(
                    f" - {s['name']} [{s.get('transport')}] status={s.get('status')} "
                    f"scope={s.get('scope', 'user')} {target}"
                )
            out_dict: dict[str, Any] = {
                "kind": "message",
                "output": "\n".join(lines),
                "servers": servers,
            }
            if not raw:
                out_dict["ui_action"] = {
                    "type": "open_view",
                    "view": "plugins",
                    "tab": "installed",
                    "section": "mcp",
                }
            return out_dict
        if sub == "add":
            if len(parts) < 3:
                raise invalid_params("Usage: /mcp add <name> <command_or_url> [args...]")
            sname = parts[1]
            target = parts[2]
            extra_args = parts[3:]
            if target.startswith(("http://", "https://")):
                add_p: dict[str, Any] = {
                    "name": sname,
                    "transport": "http",
                    "url": target,
                    "workspace_root": ws,
                }
            else:
                add_p = {
                    "name": sname,
                    "transport": "stdio",
                    "command": target,
                    "args": extra_args,
                    "workspace_root": ws,
                }
            added = await self._rpc_mcp_add(add_p)
            return {
                "kind": "message",
                "output": f"Added MCP server {sname!r} (run /reload --apply or start a new thread to activate tools).",
                **added,
            }
        if sub in ("remove", "rm"):
            if len(parts) < 2:
                raise invalid_params("Usage: /mcp remove <name>")
            removed = await self._rpc_mcp_remove({"name": parts[1], "workspace_root": ws})
            return {
                "kind": "message",
                "output": f"Removed MCP server {parts[1]!r} (run /reload --apply for changes to take effect).",
                **removed,
            }
        if sub in ("enable", "disable"):
            if len(parts) < 2:
                raise invalid_params(f"Usage: /mcp {sub} <name>")
            toggled = await self._rpc_mcp_toggle(
                {"name": parts[1], "enabled": sub == "enable", "workspace_root": ws}
            )
            return {
                "kind": "message",
                "output": f"{'Enabled' if sub == 'enable' else 'Disabled'} MCP server {parts[1]!r} (run /reload --apply to update tools).",
                **toggled,
            }
        raise invalid_params("Usage: /mcp <list|add|remove|enable|disable> ...")

    async def _cmd_plugins(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        raw = str(params.get("args") or "").strip()
        parts = raw.split() if raw else ["list"]
        sub = parts[0].lower()
        if sub == "list":
            res = await self._rpc_plugin_list({"thread_id": tid} if tid else {})
            plugs = res.get("plugins") or []
            lines = [f"Installed plugins ({len(plugs)}):"]
            for p in plugs:
                lines.append(
                    f" - {p['plugin_id']} v{p.get('version', '?')} "
                    f"enabled={p.get('enabled', True)} tier={p.get('tier', 'stable')}"
                )
            out_dict: dict[str, Any] = {
                "kind": "message",
                "output": "\n".join(lines),
                **res,
            }
            if not raw:
                out_dict["ui_action"] = {"type": "open_view", "view": "plugins"}
            return out_dict
        if sub in ("enable", "disable", "uninstall") and len(parts) >= 2:
            pid = parts[1]
            fn = getattr(self, f"_rpc_plugin_{sub}")
            res = await fn({"plugin_id": pid})
            return {
                "kind": "message",
                "output": f"{sub.capitalize()}d plugin {pid!r} (run /reload --apply or start a new thread).",
                "apply_hint": "/reload --apply",
                **res,
            }
        if sub == "install" and len(parts) >= 2:
            target = parts[1]
            inst_p: dict[str, Any] = {"accepted_permissions": True}
            if os.path.exists(target):
                inst_p["local_path"] = target
            elif "://" in target:
                inst_p["url"] = target
            else:
                inst_p["plugin_id"] = target
            res = await self._rpc_plugin_install(inst_p)
            return {
                "kind": "message",
                "output": f"Installed plugin {res.get('plugin_id', target)!r} (run /reload --apply to enable tools).",
                "apply_hint": "/reload --apply",
                **res,
            }
        raise invalid_params("Usage: /plugins <list|install|enable|disable|uninstall> [target]")

    async def _cmd_skills(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        ws = str(
            params.get("workspace_root") or (st.workspace_root if st else self.default_workspace)
        )
        skills = self._mention_discover_skills(ws)
        lines = [f"Discovered SKILL.md skills ({len(skills)}):"]
        for sk in skills:
            lines.append(
                f" - {sk['label']} [{sk['metadata'].get('scope')}]: {sk.get('description', '')}"
            )
        return {"kind": "message", "output": "\n".join(lines), "skills": skills}

    def _cmd_agents(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        profiles: list[dict[str, Any]] = []
        runs: list[dict[str, Any]] = (
            list(self.subagent_manager.list_runs(thread_id=str(tid) if tid else None))
            if hasattr(self, "subagent_manager")
            else []
        )
        for scope in self.plugin_scopes:
            reg = getattr(scope, "registry", None) or getattr(scope, "subagent_registry", None)
            if reg is not None:
                if hasattr(reg, "list_profiles"):
                    for p in reg.list_profiles():
                        profiles.append(p.to_dict() if hasattr(p, "to_dict") else dict(p))
                if hasattr(reg, "list_runs"):
                    for r in reg.list_runs():
                        runs.append(r.to_dict() if hasattr(r, "to_dict") else dict(r))
        if not profiles:
            try:
                import sys

                sub_src = Path(__file__).resolve().parents[4] / "plugins" / "subagent" / "src"
                if sub_src.is_dir() and str(sub_src) not in sys.path:
                    sys.path.insert(0, str(sub_src))
                from tobi_plugin_subagent import DEFAULT_PROFILES  # type: ignore

                profiles = [p.to_dict() for p in DEFAULT_PROFILES.values()]
            except Exception:  # noqa: BLE001
                profiles = [
                    {"name": "default", "description": "General-purpose isolated subagent run."},
                    {
                        "name": "explore",
                        "description": "Read-only exploration / research subagent.",
                    },
                    {"name": "edit", "description": "Scoped editing subagent with write tools."},
                ]
        active_n = len([r for r in runs if r.get("status") == "running"])
        lines = [f"Subagent profiles ({len(profiles)}), runs ({len(runs)}, active={active_n}):"]
        for p in profiles:
            lines.append(f" - {p.get('name')}: {p.get('description', '')}")
        for r in runs[:10]:
            lines.append(
                f" * {r.get('run_id')} [{r.get('profile')}/{r.get('status')}]: {str(r.get('goal') or '')[:60]}"
            )
        out_dict: dict[str, Any] = {
            "kind": "message",
            "output": "\n".join(lines),
            "profiles": profiles,
            "runs": runs,
        }
        raw_args = str(params.get("args") or "").strip()
        if tid and not raw_args:
            out_dict["ui_action"] = {"type": "open_inspector", "tab": "tasks"}
        return out_dict

    async def _cmd_tasks(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        raw = str(params.get("args") or "").strip()
        parts = raw.split() if raw else ["list"]
        sub = parts[0].lower()
        if sub == "list":
            tasks = self.task_manager.list_tasks(thread_id=str(tid) if tid else None)
            lines = [f"Background shell tasks ({len(tasks)}):"]
            for t in tasks:
                lines.append(
                    f" - {t['task_id']} [{t['status']}] pid={t.get('pid')} "
                    f"daemon={t.get('is_daemon')} {t['command']}"
                )
            out_dict: dict[str, Any] = {
                "kind": "message",
                "output": "\n".join(lines),
                "tasks": tasks,
            }
            if tid and not raw:
                out_dict["ui_action"] = {"type": "open_inspector", "tab": "tasks"}
            return out_dict
        if sub == "logs" and len(parts) >= 2:
            res = await self._rpc_task_logs({"task_id": parts[1], "tail_lines": 100})
            return {
                "kind": "message",
                "output": res.get("output") or f"(no output for {parts[1]})",
                **res,
            }
        if sub in ("kill", "stop") and len(parts) >= 2:
            res = await self._rpc_task_kill({"task_id": parts[1]})
            return {
                "kind": "message",
                "output": f"Stopped background task {parts[1]}.",
                **res,
            }
        raise invalid_params("Usage: /tasks <list|logs <task_id>|kill <task_id>>")

    async def _cmd_bg(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._cmd_tasks(params)

    async def _cmd_diff(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "diff")
        status = await self._rpc_git_status({"thread_id": st.thread_id})
        diff_res = await self._rpc_git_diff({"thread_id": st.thread_id})
        summary = str((diff_res.get("stats") or {}).get("summary") or "").strip()
        if not status.get("git"):
            out = "Workspace is not a Git repository."
        else:
            staged = len(status.get("staged") or [])
            unstaged = len(status.get("unstaged") or [])
            untracked = len(status.get("untracked") or [])
            head_line = (
                f"Git diff ({status.get('branch') or 'HEAD'}): "
                f"{staged} staged, {unstaged} unstaged, {untracked} untracked"
            )
            out = f"{head_line}\n{summary}" if summary else head_line
        return {
            "kind": "message",
            "output": out,
            "status": status,
            "diff": diff_res,
            "ui_action": {"type": "open_inspector", "tab": "review"},
        }

    async def _cmd_doctor(self, params: dict[str, Any]) -> dict[str, Any]:
        report = await self._rpc_doctor_check({})
        checks = report.get("checks") or []
        lines = [f"Doctor check ({'OK' if report.get('ok') else 'ISSUES FOUND'}):"]
        for c in checks:
            badge = "PASS" if c.get("ok") else "FAIL"
            line = f" [{badge}] {c.get('name')}: {c.get('detail')}"
            if c.get("hint"):
                line += f" (hint: {c['hint']})"
            lines.append(line)
        return {"kind": "message", "output": "\n".join(lines), "report": report}

    async def _cmd_remote_control(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        info = await self._rpc_remote_info({"thread_id": tid} if tid else {})
        status = (
            "active" if info.get("active") else "inactive (start `tobi serve` or Desktop server)"
        )
        lines = [
            f"Remote-Control: {status}",
            f"URL: {info.get('url') or '-'}",
            f"Token: {info.get('pairing_token_masked') or '-'}",
            f"Attach: {info.get('attach_command')}",
        ]
        return {
            "kind": "message",
            "output": "\n".join(lines),
            "remote": info,
            "ui_action": {"type": "open_remote_modal"},
        }

    async def _cmd_pin(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._cmd_pin_helper(params, pinned=True, cmd_name="pin")

    async def _cmd_unpin(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._cmd_pin_helper(params, pinned=False, cmd_name="unpin")

    async def _cmd_pin_helper(
        self, params: dict[str, Any], *, pinned: bool, cmd_name: str
    ) -> dict[str, Any]:
        st = self._cmd_require_thread(params, cmd_name)
        arg = str(params.get("args") or "").strip()
        if not arg:
            segs = [self._segment_dict(st, s) for s in st.engine.segments()]
            lines = [f"Context segments ({len(segs)}):"]
            for s in segs:
                mark = (
                    "PINNED" if s.get("pinned") else ("COMPACTED" if s.get("folded") else "ACTIVE")
                )
                sid = s.get("segment_id") or s.get("id") or "seg"
                lines.append(
                    f" - {sid} [{mark}]: {str(s.get('summary') or s.get('goal') or '')[:80]}"
                )
            return {"kind": "message", "output": "\n".join(lines), "segments": segs}
        res = await self._rpc_context_pin(
            {"thread_id": st.thread_id, "segment_id": arg, "pinned": pinned}
        )
        return {
            "kind": "message",
            "output": f"{'Pinned' if pinned else 'Unpinned'} segment {arg!r} (updated={res['count']}).",
            **res,
        }

    async def _cmd_archive(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._cmd_require_thread(params, "archive")
        arg = str(params.get("args") or "").strip()
        if not arg:
            steps = self.archive.list_steps(st.thread_id)
            if not steps:
                return {
                    "kind": "message",
                    "output": "No archived steps in this thread.",
                    "steps": [],
                }
            return {
                "kind": "message",
                "output": f"Archived steps ({len(steps)}): "
                + ", ".join(f"step_{s}" for s in steps),
                "steps": steps,
            }
        clean = arg.lower()
        if clean.startswith("step_"):
            clean = clean[5:]
        try:
            sid = int(clean)
        except ValueError:
            raise invalid_params(f"invalid step id: {arg!r}") from None
        res = await self._rpc_archive_get(
            {"thread_id": st.thread_id, "step_ids": [sid], "limit_bytes": 4000}
        )
        entry = (res.get("steps") or [{}])[0]
        if entry.get("missing"):
            raise RpcError(ARCHIVE_STEP_MISSING, f"Archived step {sid} not found")
        content = str(entry.get("content") or "")
        return {
            "kind": "message",
            "output": f"Archived step_{sid} (exit={entry.get('exit_code')}):\n{content}",
            "step": entry,
        }

    async def _cmd_worktree(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        ws = str(
            params.get("workspace_root") or (st.workspace_root if st else self.default_workspace)
        )
        raw = str(params.get("args") or "").strip()
        parts = raw.split() if raw else ["list"]
        sub = parts[0].lower()
        if sub == "list":
            res = await self._rpc_worktree_list({"workspace_root": ws})
            trees = res.get("worktrees") or []
            lines = [f"Git worktrees ({len(trees)}):"]
            for wt in trees:
                lines.append(f" - {wt.get('branch') or '(detached)'} -> {wt.get('path')}")
            return {"kind": "message", "output": "\n".join(lines), **res}
        if sub == "create":
            c_params: dict[str, Any] = {"workspace_root": ws}
            if len(parts) > 1:
                c_params["name"] = parts[1]
            if len(parts) > 2:
                c_params["branch"] = parts[2]
            res = await self._rpc_worktree_create(c_params)
            return {
                "kind": "message",
                "output": f"Created worktree {res['worktree_id']} ({res['branch']}) at {res['path']}.",
                **res,
            }
        if sub == "apply" and len(parts) >= 2:
            res = await self._rpc_worktree_apply({"workspace_root": ws, "worktree_id": parts[1]})
            return {
                "kind": "message",
                "output": f"Inspected worktree {parts[1]} ({res.get('patch_bytes', 0)} patch bytes).",
                **res,
            }
        if sub in ("remove", "rm") and len(parts) >= 2:
            force = "--force" in parts[2:]
            res = await self._rpc_worktree_remove(
                {"workspace_root": ws, "worktree_id": parts[1], "force": force}
            )
            return {"kind": "message", "output": f"Removed worktree {parts[1]}.", **res}
        raise invalid_params(
            "Usage: /worktree <list|create [name] [branch]|apply <id>|remove <id> [--force]>"
        )

    async def _cmd_ports(self, params: dict[str, Any]) -> dict[str, Any]:
        tid = params.get("thread_id")
        if not tid:
            raise invalid_params("thread_id is required for /ports")
        raw = str(params.get("args") or "").strip()
        parts = raw.split() if raw else ["list"]
        sub = parts[0].lower()

        if sub in ("list", "ls"):
            res = await self._rpc_sandbox_port_list({"thread_id": str(tid)})
            ports = res.get("ports") or []
            if not res.get("supports_port_forward") and not ports:
                return {
                    "kind": "message",
                    "output": (
                        f"Sandbox backend {res.get('backend_id')!r} does not support port forwarding."
                    ),
                    **res,
                }
            if not ports:
                return {
                    "kind": "message",
                    "output": (
                        "No active forwarded ports. Use `/ports forward <remote_port> [local_port]` "
                        "to map a sandbox port to 127.0.0.1."
                    ),
                    **res,
                }
            lines = [f"Forwarded ports ({len(ports)}):"]
            for p in ports:
                target = (
                    p.get("local_url")
                    or p.get("preview_url")
                    or (
                        f"{p.get('local_host', '127.0.0.1')}:{p.get('local_port') or p.get('remote_port')}"
                    )
                )
                label_sfx = f" ({p['label']})" if p.get("label") else ""
                lines.append(
                    f" - [{p.get('forward_id')}] :{p.get('remote_port')} -> {target}{label_sfx}"
                )
            return {"kind": "message", "output": "\n".join(lines), **res}

        if sub in ("stop", "rm", "remove", "unforward", "close"):
            if len(parts) < 2:
                raise invalid_params("Usage: /ports stop <forward_id|remote_port>")
            target = parts[1].strip()
            req: dict[str, Any] = {"thread_id": str(tid)}
            if target.isdigit():
                req["remote_port"] = int(target)
            else:
                req["forward_id"] = target
            res = await self._rpc_sandbox_port_unforward(req)
            return {
                "kind": "message",
                "output": (
                    f"Stopped port forward {res['forward_id']}."
                    if res.get("unforwarded")
                    else f"Port forward {res['forward_id']} was not active."
                ),
                **res,
            }

        if sub in ("forward", "add", "open") or sub.isdigit():
            args = parts[1:] if not sub.isdigit() else parts
            if not args or not args[0].isdigit():
                raise invalid_params(
                    "Usage: /ports forward <remote_port> [local_port] [http|https|tcp]"
                )
            req = {"thread_id": str(tid), "remote_port": int(args[0])}
            rest = args[1:]
            if rest and rest[0].isdigit():
                req["local_port"] = int(rest[0])
                rest = rest[1:]
            if rest and rest[0].lower() in ("http", "https", "tcp"):
                req["protocol"] = rest[0].lower()
                rest = rest[1:]
            if rest:
                req["label"] = " ".join(rest)
            res = await self._rpc_sandbox_port_forward(req)
            url = (
                res.get("local_url")
                or res.get("preview_url")
                or f"127.0.0.1:{res.get('local_port')}"
            )
            return {
                "kind": "message",
                "output": f"Forwarded :{res['remote_port']} -> {url} (id: {res['forward_id']})",
                **res,
            }

        raise invalid_params(
            "Usage: /ports [list | forward <remote_port> [local_port] | stop <forward_id|remote_port>]"
        )
