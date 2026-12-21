"""Approval gating, shell risk assessment, and approval rule RPCs."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from .approval_rules import (
    PermissionsConfig,
    classify_command_risk,
    command_matches_prefix,
    extract_command_prefix,
    normalize_approval_policy,
)
from .state import ThreadState, _iso_now, _uid

_UNSAFE_THREAD_ALLOW_CATEGORIES: frozenset[str] = frozenset(
    {
        "destructive_git",
        "destructive_fs",
        "outside_workspace",
        "privilege_escalation",
        "inline_eval",
        "subshell",
        "policy_deny",
        "policy_ask",
        "redirection",
    }
)


class KernelApprovalsMixin:
    """Sandbox/Plan-Mode checks, PendingApproval lifecycle, and approval rule RPCs."""

    @staticmethod
    def _assess_shell_command(st: ThreadState, cmd: str) -> Any:
        os_enforced = False
        sandbox_status_fn = getattr(st.sandbox, "sandbox_status", None)
        if callable(sandbox_status_fn):
            os_enforced = bool(getattr(sandbox_status_fn(), "enforced", False))
        return classify_command_risk(
            cmd,
            policy=st.sandbox_policy,
            workspace_root=st.workspace_root,
            os_enforced=os_enforced,
        )

    def _sandbox_blocks_tool(
        self, st: ThreadState, name: str, args: dict[str, Any]
    ) -> tuple[bool, str]:
        """Return ``(True, reason)`` when the tool call is hard-blocked by sandbox/deny rules."""
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            assessment = self._assess_shell_command(st, cmd)
            if assessment.blocked_in_sandbox or assessment.permission_override == "deny":
                return True, assessment.reason or "command blocked by sandbox policy"
            allowed, reason = st.sandbox.command_allowed(cmd)
            if not allowed:
                return True, reason or "command blocked by sandbox policy"
            sess = getattr(st, "sandbox_session", None)
            if sess is not None and sess is not st.sandbox:
                sess_allowed_fn = getattr(sess, "command_allowed", None)
                if callable(sess_allowed_fn):
                    s_allowed, s_reason = sess_allowed_fn(cmd)
                    if not s_allowed:
                        return True, s_reason or "command blocked by sandbox session"
            return False, ""
        if name == "apply_patch" and st.sandbox_policy == "read-only":
            return True, "read-only sandbox blocks apply_patch"
        if name == "memory":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("write", "delete") and st.sandbox_policy == "read-only":
                return True, f"read-only sandbox blocks memory(action={act!r})"
        if name == "project_tool":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("save", "delete") and st.sandbox_policy == "read-only":
                return True, f"read-only sandbox blocks project_tool(action={act!r})"
        return False, ""

    def _record_thread_allow(self, st: ThreadState, name: str, args: dict[str, Any]) -> None:
        """Record a thread-scoped allowance without opening arbitrary shell bypasses."""
        if normalize_approval_policy(st.approval_policy) == "always-ask":
            return
        if name == "project_tool":
            # Never grant blanket thread-wide bypass for project_tool (protects SHA-256 trust pinning).
            return
        if name != "shell":
            st.allow_thread_tools.add(name)
            return
        cmd = str((args or {}).get("command") or "")
        assessment = self._assess_shell_command(st, cmd)
        prefix_tokens = extract_command_prefix(cmd)
        if (
            prefix_tokens
            and not assessment.blocked_in_sandbox
            and not assessment.has_structural_invariant
            and assessment.permission_override not in ("deny", "ask")
            and assessment.category not in _UNSAFE_THREAD_ALLOW_CATEGORIES
        ):
            st.allow_thread_tools.add(f"shell:{' '.join(prefix_tokens)}")

    @staticmethod
    def _matches_thread_shell_allow(st: ThreadState, cmd: str) -> bool:
        """Match a single safe/mutating shell command against thread-scoped shell prefixes."""
        for entry in st.allow_thread_tools:
            if entry.startswith("shell:"):
                prefix_str = entry[len("shell:") :].strip()
                if prefix_str and command_matches_prefix(cmd, prefix_str.split()):
                    return True
        return False

    @staticmethod
    def _plan_mode_allows_tool(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name == "apply_patch":
            return (
                False,
                "Plan Mode is active (read-only): `apply_patch` is blocked until you submit a plan "
                "via `exit_plan_mode` and the user approves it.",
            )
        if name == "memory":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("write", "delete"):
                return (
                    False,
                    f"Plan Mode is active (read-only): `memory(action={act!r})` is blocked until "
                    "you submit a plan via `exit_plan_mode` and the user approves it.",
                )
            return True, ""
        if name == "subagent":
            act = str((args or {}).get("action") or "").strip().lower()
            prof = str((args or {}).get("profile") or "explore").strip().lower()
            if act == "spawn" and prof not in ("explore",):
                return (
                    False,
                    f"Plan Mode is active (read-only): subagent profile {prof!r} is blocked; "
                    "use profile='explore' for read-only research or exit_plan_mode first.",
                )
            return True, ""
        if name == "plugin":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("list", "inspect", "secrets_status"):
                return True, ""
            return (
                False,
                f"Plan Mode is active (read-only): `plugin(action={act!r})` is blocked until "
                "you submit a plan via `exit_plan_mode` and the user approves it.",
            )
        if name == "project_tool":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("save", "delete"):
                return (
                    False,
                    f"Plan Mode is active (read-only): `project_tool(action={act!r})` is blocked "
                    "until you submit a plan via `exit_plan_mode` and the user approves it.",
                )
            return True, ""
        if name == "context":
            return True, ""
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            assessment = classify_command_risk(
                cmd,
                policy="workspace-write",
                workspace_root=None,
                os_enforced=False,
                permissions_config=PermissionsConfig(),
            )
            if assessment.blocked_in_plan_mode:
                return (
                    False,
                    f"Plan Mode is active (read-only): {assessment.reason} "
                    "(blocked until the plan is approved via `exit_plan_mode`).",
                )
        return True, ""

    def _needs_approval(self, st: ThreadState, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        policy = normalize_approval_policy(st.approval_policy)
        if policy == "never":
            return False, ""
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            assessment = self._assess_shell_command(st, cmd)
            # Enforce sandbox blocks & explicit [permissions] deny/ask before saved
            # allow_prefix rules or thread-scoped allowances so allowlists never
            # bypass read-only or policy gates.
            if assessment.blocked_in_sandbox:
                return True, assessment.reason
            if assessment.permission_override in ("deny", "ask"):
                return True, assessment.reason
            allowed, reason = st.sandbox.command_allowed(cmd)
            if not allowed:
                return True, reason
            if assessment.permission_override == "allow":
                return False, ""
            if hasattr(self, "approval_rules") and self.approval_rules.matches(
                name, args, workspace_root=st.workspace_root
            ):
                return False, ""
            if policy == "always-ask":
                return True, "always-ask policy requires approval for every tool"
            if (
                not assessment.has_structural_invariant
                and assessment.category not in _UNSAFE_THREAD_ALLOW_CATEGORIES
                and self._matches_thread_shell_allow(st, cmd)
            ):
                return False, ""
            if assessment.requires_approval:
                return True, assessment.reason
            return False, ""
        if policy != "always-ask" and name in st.allow_thread_tools:
            return False, ""
        if hasattr(self, "approval_rules") and self.approval_rules.matches(
            name, args, workspace_root=st.workspace_root
        ):
            return False, ""
        if policy == "always-ask":
            return True, "always-ask policy requires approval for every tool"
        # Under on-request, gate read-only edits and persistent memory mutations.
        if name in {"apply_patch"} and st.sandbox_policy == "read-only":
            return True, "read-only sandbox blocks edits"
        if name == "memory":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("write", "delete"):
                if st.sandbox_policy == "read-only":
                    return True, f"read-only sandbox blocks memory(action={act!r})"
                return True, f"memory(action={act!r}) mutates persistent memory files"
        if name == "plugin":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in (
                "install",
                "uninstall",
                "enable",
                "disable",
                "configure",
                "reload",
                "reload_thread",
            ):
                return True, f"plugin(action={act!r}) modifies plugins or reloads the thread"
        if name == "automation":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in (
                "create",
                "update",
                "enable",
                "disable",
                "delete",
                "run_now",
                "cancel_run",
            ):
                if st.sandbox_policy == "read-only":
                    return True, f"read-only sandbox blocks automation(action={act!r})"
                return (
                    True,
                    f"automation(action={act!r}) modifies or triggers background automations",
                )
        if name == "project_tool":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("save", "delete"):
                if st.sandbox_policy == "read-only":
                    return True, f"read-only sandbox blocks project_tool(action={act!r})"
                return (
                    True,
                    f"project_tool(action={act!r}) writes or removes executable scripts in .tobi/tools/",
                )
            if act == "run":
                from ..tools.project_tools import get_project_tool

                tname = str((args or {}).get("name") or "").strip()
                spec = get_project_tool(st.workspace_root, tname) if tname else None
                if spec is not None and not spec.trusted:
                    return (
                        True,
                        f"Untrusted project tool .tobi/tools/{spec.name}.py "
                        f"(sha256={spec.sha256[:12]}) requires approval before first execution",
                    )
        return False, ""

    @staticmethod
    def _format_approval_preview(args: dict[str, Any] | Any) -> str:
        if isinstance(args, dict):
            cmd = args.get("command")
            if isinstance(cmd, str) and cmd.strip():
                return " ".join(cmd.strip().splitlines())[:300]
            for key in ("path", "file_path", "target", "url"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()[:300]
            pairs: list[str] = []
            for k, v in args.items():
                vs = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                pairs.append(f"{k}={vs}")
            if pairs:
                return " ".join(pairs)[:240]
            return ""
        return str(args)[:240]

    async def _request_approval(
        self, st: ThreadState, turn_id: str, name: str, args: dict[str, Any], reason: str
    ) -> str:
        preview = self._format_approval_preview(args)
        pre_approval_pt_key: str | None = None
        pre_approval_pt_sha: str | None = None
        if name == "project_tool" and isinstance(args, dict):
            import hashlib

            act = str(args.get("action") or "").strip().lower()
            tname = str(args.get("name") or "").strip()
            if act == "save" and tname:
                raw_code = str(args.get("code") or "")
                pre_approval_pt_key = f"save:{tname}"
                pre_approval_pt_sha = hashlib.sha256(raw_code.encode("utf-8")).hexdigest()
                preview = f"project_tool save {tname}\n---\n{raw_code[:1200]}"
            elif act == "run" and tname:
                from ..tools.project_tools import get_project_tool

                spec = get_project_tool(st.workspace_root, tname)
                if spec is not None:
                    pre_approval_pt_key = f"run:{tname}"
                    pre_approval_pt_sha = spec.sha256
                    try:
                        src_preview = spec.path.read_text(encoding="utf-8", errors="replace")[:1200]
                    except OSError:
                        src_preview = ""
                    preview = (
                        f"project_tool run {spec.name} (sha256={spec.sha256[:12]})\n"
                        f"---\n{src_preview}"
                    )
        llm_fields: dict[str, Any] = {}
        if (
            getattr(st, "llm_auto_approve", False)
            and normalize_approval_policy(st.approval_policy) == "on-request"
        ):
            from .llm_approver import evaluate_llm_approval

            verdict = await evaluate_llm_approval(
                st,
                name=name,
                args=args,
                reason=reason,
                command_preview=preview,
                approver_override=getattr(self, "_llm_approver_override", None),
                kernel=self,
            )
            if verdict is not None:
                if verdict.decision == "allow":
                    self._emit(
                        st.thread_id,
                        "approval.auto_approved",
                        {
                            "thread_id": st.thread_id,
                            "turn_id": turn_id,
                            "step": st.turn_index,
                            "tool_name": name,
                            "command_preview": preview,
                            "llm_summary": verdict.summary,
                            "llm_risk_reason": verdict.risk_reason,
                            "llm_model": verdict.model,
                        },
                    )
                    return "allow_once"
                llm_fields = {
                    "llm_verdict": verdict.decision,
                    "llm_summary": verdict.summary,
                    "llm_risk_reason": verdict.risk_reason,
                    "llm_model": verdict.model,
                }

        approval_id = _uid("apr")
        suggested_prefix: str | None = None
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            allowed_sbx, _ = st.sandbox.command_allowed(cmd)
            if allowed_sbx:
                prefix_tokens = extract_command_prefix(cmd)
                if prefix_tokens:
                    suggested_prefix = " ".join(prefix_tokens)
        approval = self.store.create_approval(
            {
                "approval_id": approval_id,
                "thread_id": st.thread_id,
                "turn_id": turn_id,
                "step": st.turn_index,
                "tool_name": name,
                "reason": reason,
                "command_preview": preview,
                "suggested_prefix": suggested_prefix,
                "affected_paths": [],
                **llm_fields,
                "created_at": _iso_now(),
            }
        )
        self._emit(
            st.thread_id,
            "approval.requested",
            {"approval": approval, "thread_id": st.thread_id},
        )
        if st.parent_thread_id:
            if hasattr(self, "subagent_manager"):
                self.subagent_manager.sync_pending_approvals(st.thread_id)
            self._emit_global(
                "approval.updated",
                {
                    "thread_id": st.thread_id,
                    "parent_thread_id": st.parent_thread_id,
                    "approval_id": approval_id,
                    "status": "pending",
                },
            )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        st.pending_decisions[approval_id] = fut
        active_clocks = list(getattr(st, "_active_ptc_clocks", ()) or ())
        for clk in active_clocks:
            clk.pause()
        try:
            if st.run_id and self.automations is not None:

                async def _wait_for_decision() -> str:
                    return await fut

                decision = await self.automations.handle_unattended_approval(
                    st.run_id, _wait_for_decision
                )
            else:
                decision = await fut
        finally:
            for clk in active_clocks:
                clk.resume()
            st.pending_decisions.pop(approval_id, None)
            if st.parent_thread_id and hasattr(self, "subagent_manager"):
                self.subagent_manager.sync_pending_approvals(st.thread_id)
        if (
            name == "project_tool"
            and decision in ("allow_once", "allow_thread", "allow_prefix")
            and pre_approval_pt_key
            and pre_approval_pt_sha
        ):
            approved_map = getattr(st, "_human_approved_project_tools", None)
            if not isinstance(approved_map, dict):
                approved_map = {}
                st._human_approved_project_tools = approved_map  # type: ignore[attr-defined]
            approved_map[pre_approval_pt_key] = pre_approval_pt_sha
        return decision

    # =====================================================================
    # approval.resolve (first-writer-wins CAS)
    # =====================================================================
    async def _rpc_approval_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params["thread_id"]
        st = self._require_thread(thread_id)
        approval_id = params["approval_id"]
        decision = params.get("decision", "deny")
        if decision not in ("allow_once", "allow_thread", "allow_prefix", "deny"):
            from ..errors import invalid_params

            raise invalid_params(f"invalid decision: {decision}")

        ap = self.store.get_approval(approval_id)
        if ap is None:
            from ..errors import invalid_params

            raise invalid_params(f"unknown approval_id: {approval_id}")
        if ap.get("thread_id") != thread_id:
            from ..errors import invalid_params

            raise invalid_params(f"approval {approval_id} does not belong to thread {thread_id}")

        rule_tokens: list[str] | None = None
        rule_tool = "shell"
        if decision == "allow_prefix":
            from ..errors import invalid_params

            rule_tool = str(ap.get("tool_name") or "shell")
            if rule_tool != "shell":
                raise invalid_params("allow_prefix is only supported for shell commands")
            raw_prefix = params.get("prefix") or ap.get("suggested_prefix")
            if isinstance(raw_prefix, list):
                raw_cmd = " ".join(str(x) for x in raw_prefix)
            else:
                raw_cmd = str(raw_prefix or "")
            rule_tokens = extract_command_prefix(raw_cmd)
            if not rule_tokens:
                raise invalid_params("no safe command prefix available for allow_prefix")

        cas = self.store.resolve_approval(approval_id, decision, params.get("client_id"))
        created_rule: dict[str, Any] | None = None
        if cas["accepted"]:
            resolved_payload: dict[str, Any] = {
                "approval_id": approval_id,
                "thread_id": thread_id,
                "decision": decision,
                "resolved_by_client_id": params.get("client_id"),
            }
            if decision == "allow_prefix" and rule_tokens:
                created_rule = self.approval_rules.add_rule(
                    rule_tool, rule_tokens, workspace_root=st.workspace_root
                )
                resolved_payload["prefix"] = created_rule["prefix_display"]
                resolved_payload["rule_id"] = created_rule["rule_id"]
                cas = {
                    **cas,
                    "prefix": created_rule["prefix_display"],
                    "rule_id": created_rule["rule_id"],
                }
            self._emit(thread_id, "approval.resolved", resolved_payload)
            if st.parent_thread_id:
                if hasattr(self, "subagent_manager"):
                    self.subagent_manager.sync_pending_approvals(thread_id)
                self._emit_global(
                    "approval.updated",
                    {
                        "thread_id": thread_id,
                        "parent_thread_id": st.parent_thread_id,
                        "approval_id": approval_id,
                        "status": "resolved",
                        "decision": decision,
                    },
                )
            fut = st.pending_decisions.get(approval_id)
            if fut and not fut.done():
                fut.set_result(decision)
        return cas

    async def _rpc_approval_rules_list(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = params.get("workspace_root")
        return {"rules": self.approval_rules.list_rules(workspace_root=ws)}

    async def _rpc_approval_rules_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        rule_id = str(params.get("rule_id") or "").strip()
        if not rule_id:
            from ..errors import invalid_params

            raise invalid_params("rule_id is required")
        return {"deleted": self.approval_rules.delete_rule(rule_id)}

    async def _rpc_approval_rules_clear(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = params.get("workspace_root")
        return {"cleared": self.approval_rules.clear_rules(workspace_root=ws)}
