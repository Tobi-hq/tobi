"""Thread creation, rehydration, fork, reload, rename, and configuration."""

from __future__ import annotations

import dataclasses
import inspect
import os
from pathlib import Path
from typing import Any

from tobi_core.compact.engine import CompactContextEngine
from tobi_core.cost import CloudApiCostModel
from tobi_core.profiles import get_profile
from tobi_core.types import (
    ApprovalPolicy,
    BillingMode,
    CompactConfig,
    ProfileName,
    ProviderProtocol,
    SandboxPolicy,
)

from ..errors import (
    SANDBOX_SWITCH_FORBIDDEN,
    RpcError,
    invalid_params,
    thread_not_found,
)
from ..sandbox.launcher import SandboxLauncher
from ..sandbox.session import LocalOsSandboxSession
from ..tools.registry import ToolRegistry, ToolSpec
from .approval_rules import normalize_approval_policy
from .state import _MUTATING_SANDBOX_SWITCH, ThreadState, _iso_now, _uid

_SANDBOX_POLICY_RANK: dict[str, int] = {
    "read-only": 0,
    "workspace-write": 1,
    "danger-full-access": 2,
}
_APPROVAL_POLICY_RANK: dict[str, int] = {
    "always-ask": 0,
    "on-request": 1,
    "never": 2,
}


def _is_sandbox_policy_tightened(old_policy: str, new_policy: str) -> bool:
    return _SANDBOX_POLICY_RANK.get(new_policy, 1) < _SANDBOX_POLICY_RANK.get(old_policy, 1)


def _is_approval_policy_tightened(old_policy: str, new_policy: str) -> bool:
    old_norm = normalize_approval_policy(old_policy)
    new_norm = normalize_approval_policy(new_policy)
    return _APPROVAL_POLICY_RANK.get(new_norm, 1) < _APPROVAL_POLICY_RANK.get(old_norm, 1)


def _load_workspace_config(workspace_root: str | None) -> dict[str, Any]:
    try:
        from ..providers.store import load_config

        cfg = load_config(workspace_root=workspace_root)
    except Exception:  # noqa: BLE001
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _cfg_get_dotted(toml_cfg: dict[str, Any], dotted_key: str, default: Any = None) -> Any:
    """Read a setting from either flat dotted keys or nested TOML tables."""
    if dotted_key in toml_cfg:
        return toml_cfg[dotted_key]
    cur: Any = toml_cfg
    for part in dotted_key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _resolve_shell_pref(toml_cfg: dict[str, Any]) -> str | None:
    shell_tbl = toml_cfg.get("shell")
    if not isinstance(shell_tbl, dict):
        return None
    raw = shell_tbl.get("preferred")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _resolve_tools_kwargs(toml_cfg: dict[str, Any]) -> dict[str, Any]:
    tools_tbl = toml_cfg.get("tools")
    if not isinstance(tools_tbl, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(tools_tbl.get("require_read_before_edit"), bool):
        out["require_read_before_edit"] = tools_tbl["require_read_before_edit"]
    if isinstance(tools_tbl.get("allow_plugin_management"), bool):
        out["allow_plugin_tool"] = tools_tbl["allow_plugin_management"]
    if isinstance(tools_tbl.get("allow_context_management"), bool):
        out["allow_context_tool"] = tools_tbl["allow_context_management"]
    for int_key in ("read_max_lines", "max_read_bytes"):
        raw = tools_tbl.get(int_key)
        if not isinstance(raw, bool) and raw is not None:
            try:
                val = int(raw)
                if val > 0:
                    out[int_key] = val
            except (TypeError, ValueError):
                pass
    raw_timeout = tools_tbl.get("shell_timeout_s")
    if not isinstance(raw_timeout, bool) and raw_timeout is not None:
        try:
            fval = float(raw_timeout)
            if fval > 0:
                out["shell_timeout_s"] = fval
        except (TypeError, ValueError):
            pass
    return out


def _resolve_workspace_sandbox_defaults(
    workspace_root: str,
) -> tuple[str | None, dict[str, Any]]:
    """Resolve optional project/user ``[sandbox]`` defaults from ``config.toml``.

    Supports::

        [sandbox]
        backend = "instabox"
        [sandbox.config]
        machine_id = "my-box"
    """
    from ..providers import load_config

    try:
        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        return None, {}
    sb_tbl = cfg.get("sandbox")
    if not isinstance(sb_tbl, dict):
        return None, {}
    raw_backend = sb_tbl.get("backend")
    backend = (
        str(raw_backend).strip() if isinstance(raw_backend, str) and raw_backend.strip() else None
    )
    raw_cfg = sb_tbl.get("config")
    sb_cfg = dict(raw_cfg) if isinstance(raw_cfg, dict) else {}
    # Also support per-backend sub-tables: [sandbox.backends.<backend_id>]
    backends_tbl = sb_tbl.get("backends")
    if backend and isinstance(backends_tbl, dict):
        per_backend = backends_tbl.get(backend)
        if isinstance(per_backend, dict):
            sb_cfg = {**sb_cfg, **per_backend}
    return backend, sb_cfg


def _apply_profile_overrides(prof: Any, overrides: dict[str, Any]) -> tuple[Any, bool]:
    """Safely apply ``[profiles.<name>]`` overrides via ``dataclasses.replace``."""
    if not overrides or not dataclasses.is_dataclass(prof):
        return prof, False
    valid_fields = {f.name for f in dataclasses.fields(prof)}
    updates: dict[str, Any] = {}
    has_ctx_override = False

    if "context_window" in overrides and "context_window" in valid_fields:
        raw = overrides["context_window"]
        if not isinstance(raw, bool) and raw is not None:
            try:
                cw = int(raw)
                if cw > 0:
                    updates["context_window"] = cw
                    has_ctx_override = True
            except (TypeError, ValueError):
                pass

    if "compact_trigger_ratio" in overrides and "compact_trigger_ratio" in valid_fields:
        raw = overrides["compact_trigger_ratio"]
        if not isinstance(raw, bool) and raw is not None:
            try:
                ratio = float(raw)
                if 0.0 < ratio <= 1.0:
                    updates["compact_trigger_ratio"] = ratio
            except (TypeError, ValueError):
                pass

    if "max_cache_breakpoints" in overrides and "max_cache_breakpoints" in valid_fields:
        raw = overrides["max_cache_breakpoints"]
        if not isinstance(raw, bool) and raw is not None:
            try:
                bp = int(raw)
                if bp >= 0:
                    updates["max_cache_breakpoints"] = bp
            except (TypeError, ValueError):
                pass

    if "prefill" in overrides and "prefill" in valid_fields:
        raw = overrides["prefill"]
        if isinstance(raw, str):
            updates["prefill"] = raw

    for bool_key in ("supports_prefill", "supports_cache_control", "supports_structured_output"):
        if bool_key in overrides and bool_key in valid_fields:
            raw = overrides[bool_key]
            if isinstance(raw, bool):
                updates[bool_key] = raw

    if not updates:
        return prof, False
    return dataclasses.replace(prof, **updates), has_ctx_override


def _apply_compaction_overrides(cfg: CompactConfig, overrides: dict[str, Any]) -> None:
    if not isinstance(overrides, dict):
        return
    for ratio_key in ("compact_trigger_ratio", "compact_target_low_ratio"):
        raw = overrides.get(ratio_key)
        if not isinstance(raw, bool) and raw is not None:
            try:
                val = float(raw)
                if 0.0 < val <= 1.0:
                    setattr(cfg, ratio_key, val)
            except (TypeError, ValueError):
                pass

    raw_keep = overrides.get("keep_recent_turns")
    if not isinstance(raw_keep, bool) and raw_keep is not None:
        try:
            kval = int(raw_keep)
            if kval >= 0:
                cfg.keep_recent_turns = kval
        except (TypeError, ValueError):
            pass

    raw_seg = overrides.get("max_segment_steps")
    if not isinstance(raw_seg, bool) and raw_seg is not None:
        try:
            sval = int(raw_seg)
            if sval >= 1:
                cfg.max_segment_steps = sval
        except (TypeError, ValueError):
            pass

    raw_budget = overrides.get("context_budget")
    if not isinstance(raw_budget, bool) and raw_budget is not None:
        try:
            bval = int(raw_budget)
            if bval > 0:
                cfg.context_budget = bval
        except (TypeError, ValueError):
            pass


class KernelThreadsMixin:
    """Mixin implementing thread creation, listing, attachment, configuration, and state setup."""

    async def _rpc_thread_create(self, params: dict[str, Any]) -> dict[str, Any]:
        from ..providers import resolve_thread_defaults

        bare = bool(params.get("bare", False))
        if not bare:
            if not self.plugin_scopes and not self.plugin_manager.initialized:
                await self.plugin_manager.load_all()
                self.plugin_scopes = list(self.plugin_manager.scopes)
            await self._ensure_stable_plugins_loaded()

        project_id: str | None = params.get("project_id")
        raw_ws = params.get("workspace_root")
        additional_roots: list[str] = []
        readonly_roots: list[str] = []

        proj = self.store.get_project(project_id) if project_id else None
        if proj is not None:
            if not raw_ws and proj.get("primary_root"):
                raw_ws = proj["primary_root"]
        elif project_id is None and raw_ws:
            matched_proj = self.store.find_project_by_folder(str(raw_ws))
            if matched_proj is not None:
                project_id = matched_proj["project_id"]

        workspace_root = str(Path(raw_ws or self.default_workspace).resolve())
        Path(workspace_root).mkdir(parents=True, exist_ok=True)
        ws_norm = os.path.normcase(workspace_root)

        seen_extra: set[str] = {ws_norm}
        for r in params.get("additional_roots") or []:
            rp = str(Path(str(r)).resolve())
            rk = os.path.normcase(rp)
            if rk not in seen_extra:
                seen_extra.add(rk)
                additional_roots.append(rp)
        if proj is not None:
            for f in proj.get("folders") or []:
                fp = str(Path(str(f.get("path") or "")).resolve())
                fk = os.path.normcase(fp)
                if fk and fk != ws_norm:
                    if fk not in seen_extra:
                        seen_extra.add(fk)
                        additional_roots.append(fp)
                    if f.get("readonly") and fp not in readonly_roots:
                        readonly_roots.append(fp)
        defaults = resolve_thread_defaults(
            provider=params.get("provider"),
            model=params.get("model"),
            provider_protocol=params.get("provider_protocol"),
            profile=params.get("profile"),
            billing_mode=params.get("billing_mode"),
            workspace_root=workspace_root,
        )
        provider: str | None = defaults["provider"]
        model: str = defaults["model"]
        provider_protocol: ProviderProtocol = defaults["provider_protocol"]
        profile_name: ProfileName = defaults["profile"]
        billing_mode: BillingMode = defaults["billing_mode"]
        raw_param_model = str(params.get("model") or "").strip()
        if provider is None and "/" in raw_param_model:
            p_prefix, p_rest = raw_param_model.split("/", 1)
            if self.plugin_host.get_provider_meta(p_prefix) is not None:
                provider = p_prefix
                model = p_rest
        if provider:
            pmeta = self.plugin_host.get_provider_meta(provider)
            if pmeta is not None:
                if not raw_param_model and pmeta.get("default_model"):
                    model = str(pmeta["default_model"])
                if not params.get("provider_protocol"):
                    p_proto = (
                        pmeta.get("protocol_id")
                        if pmeta.get("mode") == "custom_transport" and pmeta.get("protocol_id")
                        else pmeta.get("protocol")
                    )
                    if p_proto:
                        provider_protocol = p_proto  # type: ignore[assignment]
                if not params.get("profile") and pmeta.get("profile"):
                    profile_name = str(pmeta["profile"])  # type: ignore[assignment]
                if not params.get("billing_mode") and pmeta.get("billing_mode"):
                    billing_mode = str(pmeta["billing_mode"])  # type: ignore[assignment]
        sandbox_policy: SandboxPolicy = params.get("sandbox_policy") or "workspace-write"
        approval_policy: ApprovalPolicy = normalize_approval_policy(
            params.get("approval_policy") or "on-request"
        )
        ws_sb_backend, ws_sb_config = _resolve_workspace_sandbox_defaults(workspace_root)
        raw_sb_backend = params.get("sandbox_backend")
        sandbox_backend: str = (
            str(raw_sb_backend).strip()
            if isinstance(raw_sb_backend, str) and raw_sb_backend.strip()
            else (ws_sb_backend or "local-os")
        )
        raw_sb_config = params.get("sandbox_config")
        if isinstance(raw_sb_config, dict):
            sandbox_config: dict[str, Any] | None = {**ws_sb_config, **raw_sb_config}
        elif ws_sb_config:
            sandbox_config = dict(ws_sb_config)
        else:
            sandbox_config = None
        raw_effort = params.get("reasoning_effort")
        reasoning_effort: str | None = None
        if isinstance(raw_effort, str) and raw_effort.strip():
            eff_norm = raw_effort.strip().lower()
            if eff_norm in ("low", "medium", "high", "max"):
                reasoning_effort = eff_norm
        plan_mode = bool(params.get("plan_mode", False))
        goal_mode = bool(params.get("goal_mode", False))
        if plan_mode:
            goal_mode = False
        non_interactive = bool(params.get("non_interactive", False))
        toml_cfg = _load_workspace_config(workspace_root)
        from ..tools.registry import _normalize_intelligent_ui_mode

        intelligent_ui_mode = _normalize_intelligent_ui_mode(
            params.get(
                "intelligent_ui_mode", _cfg_get_dotted(toml_cfg, "ui.intelligent_ui", "auto")
            )
        )
        inline_glossary_raw = (
            params["inline_glossary"]
            if params.get("inline_glossary") is not None
            else _cfg_get_dotted(toml_cfg, "ui.inline_glossary", True)
        )
        inline_glossary = (
            inline_glossary_raw
            if isinstance(inline_glossary_raw, bool)
            else str(inline_glossary_raw).strip().lower() not in ("false", "0", "off", "no")
        )
        ptc_raw = (
            params["ptc_enabled"]
            if params.get("ptc_enabled") is not None
            else _cfg_get_dotted(toml_cfg, "tools.ptc_enabled", True)
        )
        ptc_enabled = (
            ptc_raw
            if isinstance(ptc_raw, bool)
            else str(ptc_raw).strip().lower() not in ("false", "0", "off", "no")
        )
        if params.get("llm_auto_approve") is not None:
            llm_auto_approve = bool(params.get("llm_auto_approve"))
        else:
            llm_auto_approve = bool(toml_cfg.get("security.llm_auto_approve", False))
        thread_id = _uid("thr")

        shell_pref = _resolve_shell_pref(toml_cfg)
        tools_kwargs = _resolve_tools_kwargs(toml_cfg)
        eff_sandbox_config = dict(sandbox_config) if isinstance(sandbox_config, dict) else None
        if sandbox_backend == "local-os" and shell_pref:
            if eff_sandbox_config is None:
                eff_sandbox_config = {"shell_pref": shell_pref}
            else:
                eff_sandbox_config.setdefault("shell_pref", shell_pref)

        sandbox_session = await self.sandbox_registry.create_session(
            sandbox_backend,
            thread_id,
            workspace_root,
            policy=sandbox_policy,
            config=eff_sandbox_config,
            require_network_isolation=bool(params.get("require_network_isolation", False)),
            require_ro_git=bool(params.get("require_ro_git", False)),
            allow_degraded=bool(params.get("allow_degraded", False)),
        )

        plugin_tools = (
            ()
            if bare
            else (
                *self._collect_plugin_tool_specs(),
                *self._collect_stable_plugin_tool_specs(
                    thread_id=thread_id, workspace_root=workspace_root
                ),
            )
        )
        registry = ToolRegistry(
            workspace_root,
            archive_store=self.archive,
            additional_roots=additional_roots,
            readonly_roots=readonly_roots,
            session_store=self.store,
            marketplace=self.marketplace,
            plan_handler=self,
            intelligent_ui_mode=intelligent_ui_mode,
            ptc_enabled=ptc_enabled,
            **tools_kwargs,
        )
        deferred_catalog = self._populate_registry_with_lazy_tools(
            registry,
            list((*self.extra_tools, *plugin_tools)),
            workspace_root=workspace_root,
            bare=bare,
            write_schemas=not bare,
        )
        static_prefix = self._build_static_prefix(
            workspace_root,
            bare=bare,
            append=params.get("append_system_prompt"),
            sandbox_policy=sandbox_policy,
            approval_policy=approval_policy,
            profile_name=profile_name,
            model=model,
            provider=provider,
            reasoning_effort=reasoning_effort,
            additional_roots=additional_roots,
            deferred_tools_section=deferred_catalog,
            sandbox_session=sandbox_session,
            sandbox_backend=sandbox_backend,
            inline_glossary=inline_glossary,
            ptc_enabled=ptc_enabled,
        )
        digest = registry.freeze()

        self.store.create_thread(
            {
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "title": params.get("title"),
                "provider": provider,
                "model": model,
                "provider_protocol": provider_protocol,
                "profile": profile_name,
                "billing_mode": billing_mode,
                "sandbox_backend": sandbox_backend,
                "sandbox_config": sandbox_config,
                "sandbox_policy": sandbox_policy,
                "approval_policy": approval_policy,
                "frozen_toolset_digest": digest,
                "static_prefix": static_prefix,
                "horizon_step": 0,
                "head_seq": 0,
                "automation_id": params.get("automation_id"),
                "run_id": params.get("run_id"),
                "project_id": project_id,
                "additional_roots": additional_roots,
                "reasoning_effort": reasoning_effort,
                "plan_mode": plan_mode,
                "goal_mode": goal_mode,
                "llm_auto_approve": llm_auto_approve,
            }
        )
        self.threads[thread_id] = self._new_thread_state(
            thread_id=thread_id,
            workspace_root=workspace_root,
            title=params.get("title"),
            provider=provider,
            model=model,
            provider_protocol=provider_protocol,
            profile_name=profile_name,
            billing_mode=billing_mode,
            sandbox_policy=sandbox_policy,
            approval_policy=approval_policy,
            frozen_toolset_digest=digest,
            static_prefix=static_prefix,
            project_id=project_id,
            additional_roots=additional_roots,
            readonly_roots=readonly_roots,
            sandbox_backend=sandbox_backend,
            sandbox_config=sandbox_config,
            sandbox_session=sandbox_session,
            extra_plugin_tools=list(plugin_tools),
            bare=bare,
            append_system_prompt=params.get("append_system_prompt"),
            automation_id=params.get("automation_id"),
            run_id=params.get("run_id"),
            reasoning_effort=reasoning_effort,
            plan_mode=plan_mode,
            goal_mode=goal_mode,
            llm_auto_approve=llm_auto_approve,
            non_interactive=non_interactive,
            intelligent_ui_mode=intelligent_ui_mode,
            ptc_enabled=ptc_enabled,
            compaction_overrides=(
                params.get("compaction") if isinstance(params.get("compaction"), dict) else None
            ),
        )
        self.archive.write_meta(
            thread_id,
            {
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "project_id": project_id,
                "additional_roots": additional_roots,
                "sandbox_backend": sandbox_backend,
                "frozen_toolset_digest": digest,
                "created_at": _iso_now(),
            },
        )
        self._emit(
            thread_id, "thread.created", {"thread_id": thread_id, "title": params.get("title")}
        )
        self._emit_global(
            "thread.created",
            {
                "thread_id": thread_id,
                "workspace_root": workspace_root,
                "title": params.get("title"),
                "model": model,
                "provider": provider,
            },
        )
        return {
            "thread_id": thread_id,
            "head_seq": self.store.head_seq(thread_id),
            "frozen_toolset_digest": digest,
            "workspace_root": workspace_root,
            "project_id": project_id,
            "additional_roots": additional_roots,
            "provider": provider,
            "model": model,
            "provider_protocol": provider_protocol,
            "sandbox_backend": sandbox_backend,
            "sandbox_policy": sandbox_policy,
            "approval_policy": approval_policy,
            "reasoning_effort": reasoning_effort,
            "plan_mode": plan_mode,
            "goal_mode": goal_mode,
            "llm_auto_approve": llm_auto_approve,
        }

    def _config_for(
        self,
        profile_name: ProfileName,
        *,
        model: str | None = None,
        provider: str | None = None,
        workspace_root: str | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> CompactConfig:
        cfg = self.compact_config.model_copy(deep=True)
        toml_cfg = _load_workspace_config(workspace_root)
        profiles_tbl = (
            toml_cfg.get("profiles") if isinstance(toml_cfg.get("profiles"), dict) else {}
        )
        prof_overrides = (
            profiles_tbl.get(profile_name)
            if isinstance(profiles_tbl.get(profile_name), dict)
            else {}
        )
        prof, has_prof_ctx_override = _apply_profile_overrides(
            get_profile(profile_name), prof_overrides
        )
        if hasattr(prof, "compact_trigger_ratio"):
            cfg.compact_trigger_ratio = prof.compact_trigger_ratio
        prof_window = getattr(prof, "context_window", None) or cfg.context_budget
        if has_prof_ctx_override:
            cfg.context_budget = int(prof_window)
        elif model:
            from ..providers import resolve_model_context_window

            cfg.context_budget = resolve_model_context_window(
                model,
                provider=provider,
                workspace_root=workspace_root,
                fallback=int(prof_window),
            )
        elif prof_window:
            cfg.context_budget = int(prof_window)

        comp_tbl = toml_cfg.get("compaction")
        if isinstance(comp_tbl, dict):
            _apply_compaction_overrides(cfg, comp_tbl)
        if isinstance(overrides, dict):
            _apply_compaction_overrides(cfg, overrides)
        return cfg

    def _new_thread_state(
        self,
        *,
        thread_id: str,
        workspace_root: str,
        title: str | None,
        model: str,
        provider_protocol: ProviderProtocol,
        profile_name: ProfileName,
        billing_mode: BillingMode,
        sandbox_policy: SandboxPolicy,
        approval_policy: ApprovalPolicy,
        frozen_toolset_digest: str,
        static_prefix: str,
        provider: str | None = None,
        project_id: str | None = None,
        additional_roots: list[str] | None = None,
        readonly_roots: list[str] | None = None,
        parent_thread_id: str | None = None,
        subagent_run_id: str | None = None,
        sandbox_backend: str = "local-os",
        sandbox_config: dict[str, Any] | None = None,
        sandbox_session: Any = None,
        extra_plugin_tools: list[ToolSpec] | None = None,
        extra_core_tools: list[ToolSpec] | None = None,
        allow_subagent_tool: bool = True,
        allowed_tools: set[str] | list[str] | None = None,
        write_schemas: bool | None = None,
        bare: bool = False,
        append_system_prompt: str | None = None,
        automation_id: str | None = None,
        run_id: str | None = None,
        reasoning_effort: str | None = None,
        plan_mode: bool = False,
        goal_mode: bool = False,
        llm_auto_approve: bool = False,
        non_interactive: bool = False,
        intelligent_ui_mode: str | None = None,
        ptc_enabled: bool | None = None,
        compaction_overrides: dict[str, Any] | None = None,
    ) -> ThreadState:
        """Construct a ThreadState with a fresh (frozen) tool registry and engine.

        Shared by ``thread.create`` and restart rehydration so the two paths can
        never drift apart in how they bind digests, profiles, and cost models.
        """
        extra_roots = list(additional_roots or ())
        ro_roots = list(readonly_roots or ())
        toml_cfg = _load_workspace_config(workspace_root)
        shell_pref = _resolve_shell_pref(toml_cfg)
        tools_kwargs = _resolve_tools_kwargs(toml_cfg)
        from ..tools.registry import _normalize_intelligent_ui_mode

        eff_intelligent_ui_mode = _normalize_intelligent_ui_mode(
            intelligent_ui_mode
            if intelligent_ui_mode is not None
            else _cfg_get_dotted(toml_cfg, "ui.intelligent_ui", "auto")
        )
        raw_ptc_eff = (
            ptc_enabled
            if ptc_enabled is not None
            else _cfg_get_dotted(toml_cfg, "tools.ptc_enabled", True)
        )
        eff_ptc_enabled = (
            raw_ptc_eff
            if isinstance(raw_ptc_eff, bool)
            else str(raw_ptc_eff).strip().lower() not in ("false", "0", "off", "no")
        )
        sandbox = SandboxLauncher(
            workspace_root=workspace_root,
            policy=sandbox_policy,
            user_shell_pref=shell_pref,
        )
        if sandbox_session is None and sandbox_backend == "local-os":
            sandbox_session = LocalOsSandboxSession(
                thread_id=thread_id,
                workspace_root=workspace_root,
                policy=sandbox_policy,
                backend_id=sandbox_backend,
                user_shell_pref=shell_pref,
            )
        if hasattr(sandbox_session, "set_sync_update_callback"):
            sandbox_session.set_sync_update_callback(
                lambda st_dict, tid=thread_id: self._on_sandbox_sync_updated(
                    {
                        "thread_id": tid,
                        "session_id": st_dict.get("session_id", ""),
                        "status": st_dict,
                    }
                )
            )
        if sandbox_backend != "local-os":
            # Never fall back to host SandboxLauncher for a non-local sandbox thread;
            # rehydrated remote/container threads bind their session via
            # ``_ensure_thread_sandbox_session`` before executing any tool.
            reg_sandbox: Any = sandbox_session
        else:
            reg_sandbox = (
                sandbox_session
                if (
                    sandbox_session is not None
                    and getattr(sandbox_session, "fs_mode", "host_shared") == "proxied"
                )
                else sandbox
            )
        registry = ToolRegistry(
            workspace_root,
            archive_store=self.archive,
            sandbox=reg_sandbox,
            additional_roots=extra_roots,
            readonly_roots=ro_roots,
            task_manager=self.task_manager,
            subagent_manager=self.subagent_manager,
            thread_id=thread_id,
            allow_subagent_tool=allow_subagent_tool,
            session_store=self.store,
            marketplace=self.marketplace,
            plan_handler=self,
            intelligent_ui_mode=eff_intelligent_ui_mode,
            ptc_enabled=eff_ptc_enabled,
            **tools_kwargs,
        )
        # Share the kernel's hook registry so plugin middlewares (registered via
        # PluginScope) actually fire on tools/pre-execute during dispatch.
        registry.hook.registry = self.hook_registry
        for spec in extra_core_tools or ():
            registry.register(spec)
        if extra_plugin_tools is not None:
            plugin_specs = list(extra_plugin_tools)
        elif allowed_tools is not None:
            plugin_specs = []
        else:
            plugin_specs = [
                *self._collect_plugin_tool_specs(),
                *self._collect_stable_plugin_tool_specs(
                    thread_id=thread_id, workspace_root=workspace_root
                ),
            ]
        eff_write_schemas = (
            (not bare and not subagent_run_id) if write_schemas is None else bool(write_schemas)
        )
        self._populate_registry_with_lazy_tools(
            registry,
            list((*self.extra_tools, *plugin_specs)),
            workspace_root=workspace_root,
            bare=bare,
            write_schemas=eff_write_schemas,
        )
        self._apply_proxied_core_tools(registry, sandbox_session)
        if allowed_tools is not None:
            allow_set = {str(t) for t in allowed_tools}
            if not allow_subagent_tool:
                allow_set.discard("subagent")
            for tname in list(registry._tools):
                if tname not in allow_set:
                    registry._tools.pop(tname, None)
            for tname in list(registry._deferred_tools):
                if tname not in allow_set:
                    registry._deferred_tools.pop(tname, None)
        if not allow_subagent_tool:
            registry._tools.pop("subagent", None)
        digest = registry.freeze()
        if frozen_toolset_digest:
            # Preserve the persisted digest so the frozen toolset identity is
            # stable across restarts (KV-prefix / tool-schema stability).
            digest = frozen_toolset_digest
            registry._digest = frozen_toolset_digest
        cost_model = CloudApiCostModel(
            resolver=self.pricing_resolver, model=model, billing_mode=billing_mode
        )
        from ..providers import make_transport, resolve_provider_config
        from ..providers.plugin_bridge import DeferredPluginTransport
        from ..providers.store import _VALID_PROTOCOLS
        from ..runtime import make_summarize_fn

        prov_cfg = resolve_provider_config(
            model=model,
            protocol=provider_protocol,
            provider=provider,
            workspace_root=workspace_root,
        )
        plugin_mgr = getattr(self, "provider_plugins", None)
        is_plugin_owned = bool(
            plugin_mgr is not None
            and prov_cfg is not None
            and (
                prov_cfg.protocol not in _VALID_PROTOCOLS
                or (
                    prov_cfg.provider
                    and self.plugin_host.get_provider_meta(prov_cfg.provider) is not None
                )
            )
        )
        if is_plugin_owned and plugin_mgr is not None:
            summarize_fn = make_summarize_fn(
                transport=DeferredPluginTransport(
                    plugin_mgr,
                    model=model,
                    protocol=provider_protocol,
                    provider=provider,
                    workspace_root=workspace_root,
                    thread_id=thread_id,
                ),
                model=(prov_cfg.model if prov_cfg is not None else model),
                system_prompt=static_prefix,
                tools=registry.schema(),
                cache_key=thread_id,
            )
        elif prov_cfg is not None:
            summarize_fn = make_summarize_fn(
                transport=make_transport(prov_cfg),
                model=prov_cfg.model,
                system_prompt=static_prefix,
                tools=registry.schema(),
                cache_key=thread_id,
            )
        elif plugin_mgr is not None and plugin_mgr.has_configured_provider_plugins(workspace_root):
            summarize_fn = make_summarize_fn(
                transport=DeferredPluginTransport(
                    plugin_mgr,
                    model=model,
                    protocol=provider_protocol,
                    provider=provider,
                    workspace_root=workspace_root,
                    thread_id=thread_id,
                ),
                model=model,
                system_prompt=static_prefix,
                tools=registry.schema(),
                cache_key=thread_id,
            )
        else:
            summarize_fn = None
        engine = CompactContextEngine(
            config=self._config_for(
                profile_name,
                model=model,
                provider=provider,
                workspace_root=workspace_root,
                overrides=compaction_overrides,
            ),
            cost_model=cost_model,
            summarize_fn=summarize_fn,
        )
        return ThreadState(
            thread_id=thread_id,
            workspace_root=workspace_root,
            title=title,
            provider=provider,
            model=model,
            provider_protocol=provider_protocol,
            profile_name=profile_name,
            billing_mode=billing_mode,
            sandbox_policy=sandbox_policy,
            approval_policy=approval_policy,
            frozen_toolset_digest=digest,
            static_prefix=static_prefix,
            registry=registry,
            engine=engine,
            cost_model=cost_model,
            sandbox=sandbox,
            sandbox_backend=sandbox_backend,
            sandbox_config=dict(sandbox_config) if isinstance(sandbox_config, dict) else None,
            sandbox_session=sandbox_session,
            plugin_generation=(self.plugin_manager._generation, self._stable_generation),
            bare=bare,
            append_system_prompt=append_system_prompt,
            project_id=project_id,
            additional_roots=extra_roots,
            readonly_roots=ro_roots,
            parent_thread_id=parent_thread_id,
            subagent_run_id=subagent_run_id,
            automation_id=automation_id,
            run_id=run_id,
            reasoning_effort=reasoning_effort,
            plan_mode=plan_mode,
            goal_mode=goal_mode,
            llm_auto_approve=llm_auto_approve,
            non_interactive=non_interactive,
        )

    async def _rpc_thread_list(self, params: dict[str, Any]) -> dict[str, Any]:
        threads = self.store.list_threads(
            workspace_root=params.get("workspace_root"),
            limit=int(params.get("limit", 50)),
            offset=int(params.get("cursor", 0) or 0),
        )
        return {
            "threads": [
                {
                    "thread_id": t["thread_id"],
                    "title": t["title"],
                    "workspace": t["workspace_root"],
                    "workspace_root": t["workspace_root"],
                    "project_id": t.get("project_id"),
                    "additional_roots": t.get("additional_roots", []),
                    "updated_at": t["updated_at"],
                    "active_turn_id": t["active_turn_id"],
                    "sandbox_backend": t.get("sandbox_backend") or "local-os",
                }
                for t in threads
            ]
        }

    async def _rpc_thread_get(self, params: dict[str, Any]) -> dict[str, Any]:
        """Return a read-only metadata summary for a single thread (no secrets or ledger body)."""
        thread_id = str(params.get("thread_id") or "").strip()
        if not thread_id:
            raise invalid_params("thread_id is required")
        row = self.store.get_thread(thread_id)
        if row is not None:
            return {
                "thread_id": row["thread_id"],
                "title": row.get("title"),
                "workspace": row.get("workspace_root"),
                "workspace_root": row.get("workspace_root"),
                "project_id": row.get("project_id"),
                "additional_roots": row.get("additional_roots", []),
                "updated_at": row.get("updated_at"),
                "active_turn_id": row.get("active_turn_id"),
                "sandbox_backend": row.get("sandbox_backend") or "local-os",
            }
        st = self.threads.get(thread_id)
        if st is None:
            raise thread_not_found(thread_id)
        return {
            "thread_id": st.thread_id,
            "title": st.title,
            "workspace": st.workspace_root,
            "workspace_root": st.workspace_root,
            "project_id": st.project_id,
            "additional_roots": list(st.additional_roots),
            "updated_at": _iso_now(),
            "active_turn_id": st.active_turn_id,
            "sandbox_backend": st.sandbox_backend or "local-os",
        }

    async def _ensure_thread_sandbox_session(
        self,
        st: ThreadState,
        *,
        allow_error: bool = False,
    ) -> Any:
        """Reconnect a persisted non-local sandbox session after server restart.

        Never silently falls back to host ``local-os`` execution: if the remote/container
        backend is unavailable, raises an error unless ``allow_error=True`` (used during
        read-only ``thread.attach`` so users can still inspect conversation history).
        """
        if st.sandbox_backend == "local-os" or st.sandbox_session is not None:
            return st.sandbox_session

        import asyncio

        locks: dict[str, asyncio.Lock] = getattr(self, "_sandbox_reconnect_locks", None)  # type: ignore[assignment]
        if not isinstance(locks, dict):
            locks = {}
            self._sandbox_reconnect_locks = locks
        lock = locks.setdefault(st.thread_id, asyncio.Lock())
        async with lock:
            if st.sandbox_session is not None:
                return st.sandbox_session
            try:
                await self._ensure_stable_plugins_loaded()
                session = await self.sandbox_registry.create_session(
                    st.sandbox_backend,
                    st.thread_id,
                    st.workspace_root,
                    policy=st.sandbox_policy,
                    config=dict(st.sandbox_config) if isinstance(st.sandbox_config, dict) else None,
                    allow_degraded=False,
                )
            except Exception:  # noqa: BLE001
                if allow_error:
                    return None
                raise
            if hasattr(session, "set_sync_update_callback"):
                session.set_sync_update_callback(
                    lambda st_dict, tid=st.thread_id: self._on_sandbox_sync_updated(
                        {
                            "thread_id": tid,
                            "session_id": st_dict.get("session_id", ""),
                            "status": st_dict,
                        }
                    )
                )
            st.sandbox_session = session
            st.registry.sandbox = session
            self._apply_proxied_core_tools(st.registry, session)
            return session

    async def _rpc_thread_attach(self, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params["thread_id"]
        st = self._require_thread(thread_id)
        if st.sandbox_backend != "local-os" and st.sandbox_session is None:
            await self._ensure_thread_sandbox_session(st, allow_error=True)
        since_seq = params.get("since_seq")
        replay = []
        if since_seq is not None:
            replay = self.store.events_since(thread_id, int(since_seq))
        snapshot = self._thread_snapshot(st)
        snapshot["replay_events"] = replay
        return snapshot

    async def _rpc_thread_detach(self, params: dict[str, Any]) -> dict[str, Any]:
        # Detach is client-transport specific; at the kernel level this is a no-op
        # acknowledgement (the transport drops its subscription handle).
        self._require_thread(params["thread_id"])
        return {"detached": True, "thread_id": params["thread_id"]}

    def _derive_thread_title(self, parent: ThreadState, turns: list[dict[str, Any]]) -> str:
        if isinstance(parent.title, str) and parent.title.strip():
            return parent.title.strip()
        for t in turns:
            p = t.get("prompt")
            if isinstance(p, str) and p.strip():
                clean = " ".join(p.strip().split())
                return clean[:57] + "…" if len(clean) > 60 else clean
        return "thread"

    async def _rpc_thread_rename(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        title = params.get("title") or params.get("name") or ""
        self.store.update_thread(st.thread_id, title=title)
        st.title = title
        self._emit(st.thread_id, "thread.renamed", {"thread_id": st.thread_id, "title": title})
        self._emit_global("thread.updated", {"thread_id": st.thread_id, "title": title})
        return {"thread_id": st.thread_id, "title": title}

    async def _rpc_thread_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        """Permanently delete a thread, cancelling live work and destroying its sandbox."""
        import asyncio

        from ..errors import invalid_params

        thread_id = str(params.get("thread_id") or "").strip()
        if not thread_id:
            raise invalid_params("thread_id is required")

        st = self.threads.pop(thread_id, None)
        sandbox_destroyed = False
        if st is not None:
            if st.active_task is not None and not st.active_task.done():
                st.active_task.cancel()
                try:
                    await st.active_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            st.active_turn_id = None
            st.active_task = None
            for task_map_name in ("_title_tasks", "_btw_tasks"):
                task_map = getattr(self, task_map_name, None)
                if isinstance(task_map, dict):
                    bg_task = task_map.pop(thread_id, None)
                    if bg_task is not None and not bg_task.done():
                        bg_task.cancel()
            for fut_map_name in (
                "pending_decisions",
                "pending_plan_futures",
                "pending_question_futures",
                "pending_secret_prompt_futures",
            ):
                fut_map = getattr(st, fut_map_name, None)
                if isinstance(fut_map, dict):
                    for fut in list(fut_map.values()):
                        if not fut.done():
                            fut.cancel()
                    fut_map.clear()
            if hasattr(self, "task_manager"):
                try:
                    await self.task_manager.cleanup_thread(thread_id, include_daemons=True)
                except Exception:  # noqa: BLE001
                    pass
            if hasattr(self, "subagent_manager"):
                try:
                    await self.subagent_manager.cleanup_thread(thread_id)
                except Exception:  # noqa: BLE001
                    pass
            if st.sandbox_session is not None and hasattr(st.sandbox_session, "destroy"):
                try:
                    await st.sandbox_session.destroy()
                    sandbox_destroyed = True
                except Exception:  # noqa: BLE001
                    pass

        deleted_db = self.store.delete_thread(thread_id)
        self._emit_global("thread.deleted", {"thread_id": thread_id})
        return {
            "ok": True,
            "deleted": bool(st is not None or deleted_db),
            "thread_id": thread_id,
            "sandbox_destroyed": sandbox_destroyed,
        }

    async def _rpc_thread_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        active = st.active_turn_id is not None
        if "sandbox_backend" in params and params["sandbox_backend"] != st.sandbox_backend:
            raise RpcError(
                SANDBOX_SWITCH_FORBIDDEN,
                "sandbox_backend is frozen at thread start and cannot be switched",
            )
        if "sandbox_config" in params and params["sandbox_config"] is not None:
            raise RpcError(
                SANDBOX_SWITCH_FORBIDDEN,
                "sandbox_config is frozen at thread start and cannot be changed",
            )
        if active and ("sandbox_policy" in params or "approval_policy" in params):
            raise RpcError(SANDBOX_SWITCH_FORBIDDEN, _MUTATING_SANDBOX_SWITCH)
        if params.get("sandbox_policy") and params["sandbox_policy"] != st.sandbox_policy:
            if active:
                raise RpcError(SANDBOX_SWITCH_FORBIDDEN, _MUTATING_SANDBOX_SWITCH)
            old_sandbox_policy = st.sandbox_policy
            new_sandbox_policy = params["sandbox_policy"]
            self.sandbox_registry.validate_policy(st.sandbox_backend, new_sandbox_policy)
            if st.sandbox_session is not None:
                set_policy_fn = getattr(st.sandbox_session, "set_policy", None)
                if callable(set_policy_fn):
                    res = set_policy_fn(new_sandbox_policy)
                    if inspect.isawaitable(res):
                        await res
                else:
                    st.sandbox_session.policy = new_sandbox_policy
                    if hasattr(st.sandbox_session, "_launcher"):
                        st.sandbox_session._launcher.policy = new_sandbox_policy
                    if hasattr(st.sandbox_session, "_fs_helper"):
                        st.sandbox_session._fs_helper.policy = new_sandbox_policy
            st.sandbox_policy = new_sandbox_policy
            st.sandbox.policy = new_sandbox_policy
            if _is_sandbox_policy_tightened(old_sandbox_policy, new_sandbox_policy):
                st.allow_thread_tools.clear()
            self.store.update_thread(st.thread_id, sandbox_policy=st.sandbox_policy)
        prev_identity = (st.provider, st.model, st.reasoning_effort)
        rebind_provider = False
        provider_changed = False
        model_changed = False
        explicit_protocol = bool(params.get("provider_protocol"))
        if "provider" in params and params["provider"]:
            from ..providers import PROVIDER_PRESETS, load_config

            prov_name = str(params["provider"]).strip()
            cfg = load_config(workspace_root=st.workspace_root)
            provs = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
            entry = provs.get(prov_name) if isinstance(provs.get(prov_name), dict) else {}
            preset = PROVIDER_PRESETS.get(prov_name)
            plugin_host = getattr(self, "plugin_host", None)
            pmeta = plugin_host.get_provider_meta(prov_name) if plugin_host is not None else None
            st.provider = prov_name
            self.store.update_thread(st.thread_id, provider=st.provider)
            if not explicit_protocol:
                p_proto = None
                if isinstance(pmeta, dict):
                    p_proto = (
                        pmeta.get("protocol_id")
                        if pmeta.get("mode") == "custom_transport" and pmeta.get("protocol_id")
                        else pmeta.get("protocol")
                    )
                new_proto = (
                    entry.get("protocol") or p_proto or (preset.protocol if preset else None)
                )
                if new_proto:
                    st.provider_protocol = new_proto  # type: ignore[assignment]
                    self.store.update_thread(st.thread_id, provider_protocol=st.provider_protocol)
            if not params.get("model"):
                new_model = (
                    entry.get("default_model")
                    or (pmeta.get("default_model") if isinstance(pmeta, dict) else None)
                    or (preset.default_model if preset else None)
                )
                if new_model:
                    st.model = str(new_model)
                    st.cost_model.set_model(st.model)
                    self.store.update_thread(st.thread_id, model=st.model)
            if not params.get("billing_mode"):
                new_billing = (
                    entry.get("billing_mode")
                    or (pmeta.get("billing_mode") if isinstance(pmeta, dict) else None)
                    or (preset.billing_mode if preset else None)
                )
                if new_billing:
                    st.billing_mode = str(new_billing)  # type: ignore[assignment]
                    st.cost_model.billing_mode = st.billing_mode
                    st.cost_model.set_model(st.model)
                    self.store.update_thread(st.thread_id, billing_mode=st.billing_mode)
            if not params.get("profile"):
                new_profile = (
                    entry.get("profile")
                    or (pmeta.get("profile") if isinstance(pmeta, dict) else None)
                    or (preset.profile if preset else None)
                )
                if not new_profile:
                    api_base_str = str(entry.get("api_base") or "")
                    is_local_prov = (
                        prov_name.lower() in ("local-vllm", "ollama", "vllm", "sglang", "lmstudio")
                        or st.billing_mode == "self_hosted"
                        or api_base_str.startswith(
                            ("http://127.0.0.1", "http://localhost", "http://0.0.0.0")
                        )
                    )
                    new_profile = (
                        "local-vllm" if is_local_prov else (cfg.get("profile") or "frontier-cloud")
                    )
                if new_profile in ("frontier-cloud", "midtier-fast", "local-vllm"):
                    st.profile_name = new_profile  # type: ignore[assignment]
                    self.store.update_thread(st.thread_id, profile=st.profile_name)
            provider_changed = True
            rebind_provider = True
        if "model" in params and params["model"]:
            st.model = params["model"]
            st.cost_model.set_model(st.model)
            self.store.update_thread(st.thread_id, model=st.model)
            model_changed = True
            rebind_provider = True
        if (model_changed or provider_changed) and not explicit_protocol:
            from ..providers import resolve_thread_defaults

            plugin_host = getattr(self, "plugin_host", None)
            pmeta_cur = (
                plugin_host.get_provider_meta(st.provider)
                if (plugin_host is not None and st.provider)
                else None
            )
            resolved_proto: Any = None
            if isinstance(pmeta_cur, dict):
                resolved_proto = (
                    pmeta_cur.get("protocol_id")
                    if pmeta_cur.get("mode") == "custom_transport" and pmeta_cur.get("protocol_id")
                    else pmeta_cur.get("protocol")
                )
            if not resolved_proto:
                resolved_defaults = resolve_thread_defaults(
                    provider=st.provider,
                    model=st.model,
                    provider_protocol=None,
                    workspace_root=st.workspace_root,
                )
                resolved_proto = resolved_defaults.get("provider_protocol")
            if resolved_proto and resolved_proto != st.provider_protocol:
                st.provider_protocol = resolved_proto
                self.store.update_thread(st.thread_id, provider_protocol=st.provider_protocol)
        if "profile" in params and params["profile"]:
            prof_val = str(params["profile"]).strip()
            if prof_val not in ("frontier-cloud", "midtier-fast", "local-vllm"):
                from ..errors import invalid_params

                raise invalid_params(f"unknown profile: {prof_val!r}")
            st.profile_name = prof_val  # type: ignore[assignment]
            self.store.update_thread(st.thread_id, profile=st.profile_name)
        if "provider_protocol" in params and params["provider_protocol"]:
            st.provider_protocol = params["provider_protocol"]
            self.store.update_thread(st.thread_id, provider_protocol=st.provider_protocol)
            rebind_provider = True
        if "billing_mode" in params and params["billing_mode"]:
            st.billing_mode = params["billing_mode"]
            st.cost_model.billing_mode = st.billing_mode
            st.cost_model.set_model(st.model)
            self.store.update_thread(st.thread_id, billing_mode=st.billing_mode)
        if "approval_policy" in params and params["approval_policy"]:
            old_approval_policy = st.approval_policy
            new_approval_policy = normalize_approval_policy(params["approval_policy"])
            st.approval_policy = new_approval_policy
            if _is_approval_policy_tightened(old_approval_policy, new_approval_policy):
                st.allow_thread_tools.clear()
            self.store.update_thread(st.thread_id, approval_policy=st.approval_policy)
        raw_effort = (
            params.get("reasoning_effort") if "reasoning_effort" in params else params.get("effort")
        )
        if raw_effort is not None:
            eff = str(raw_effort).strip().lower()
            if eff not in ("low", "medium", "high", "max", "default"):
                from ..errors import invalid_params

                raise invalid_params(f"invalid reasoning_effort: {eff!r}")
            st.reasoning_effort = None if eff == "default" else eff
            self.store.update_thread(st.thread_id, reasoning_effort=st.reasoning_effort)
        emitted_settings: dict[str, Any] = {k: v for k, v in params.items() if k != "thread_id"}
        has_pm = "plan_mode" in params and params["plan_mode"] is not None
        has_gm = "goal_mode" in params and params["goal_mode"] is not None
        if has_pm and bool(params["plan_mode"]):
            st.plan_mode = True
            st.goal_mode = False
            self.store.update_thread(st.thread_id, plan_mode=True, goal_mode=False)
            emitted_settings["plan_mode"] = True
            emitted_settings["goal_mode"] = False
        elif has_gm and bool(params["goal_mode"]):
            st.goal_mode = True
            st.plan_mode = False
            self.store.update_thread(st.thread_id, goal_mode=True, plan_mode=False)
            emitted_settings["goal_mode"] = True
            emitted_settings["plan_mode"] = False
        else:
            mode_updates: dict[str, bool] = {}
            if has_pm:
                st.plan_mode = False
                mode_updates["plan_mode"] = False
                emitted_settings["plan_mode"] = False
            if has_gm:
                st.goal_mode = False
                mode_updates["goal_mode"] = False
                emitted_settings["goal_mode"] = False
            if mode_updates:
                self.store.update_thread(st.thread_id, **mode_updates)
        if not st.plan_mode and (st.pending_plan_futures or st.pending_plan_approval):
            reason = (
                "Switched to Goal Mode."
                if st.goal_mode
                else "Plan Mode disabled via thread configuration."
            )
            resolved_ids: set[str] = set()
            for approval_id, fut in list(st.pending_plan_futures.items()):
                if not fut.done():
                    fut.set_result({"decision": "reject", "feedback": reason})
                resolved_ids.add(approval_id)
            st.pending_plan_futures.clear()
            if st.pending_plan_approval:
                pending_id = str(st.pending_plan_approval.get("approval_id") or "")
                if pending_id:
                    resolved_ids.add(pending_id)
                st.pending_plan_approval = None
            for approval_id in resolved_ids:
                self._emit(
                    st.thread_id,
                    "plan.approval_resolved",
                    {
                        "thread_id": st.thread_id,
                        "approval_id": approval_id,
                        "decision": "reject",
                        "feedback": reason,
                    },
                )
        if "llm_auto_approve" in params and params["llm_auto_approve"] is not None:
            st.llm_auto_approve = bool(params["llm_auto_approve"])
            self.store.update_thread(st.thread_id, llm_auto_approve=st.llm_auto_approve)
        if (st.provider, st.model, st.reasoning_effort) != prev_identity:
            ident = (
                f"{st.provider} / {st.model}"
                if (st.provider and st.model)
                else (st.model or st.provider or "unknown")
            )
            eff = st.reasoning_effort or "default"
            st.pending_runtime_identity_note = (
                "Runtime model configuration updated mid-thread "
                "(frozen system prefix unchanged for KV-cache stability): "
                f"active model is now `{ident}`, reasoning effort is `{eff}`."
            )
        if rebind_provider or "profile" in params or isinstance(params.get("compaction"), dict):
            new_cfg = self._config_for(
                st.profile_name,
                model=st.model,
                provider=st.provider,
                workspace_root=st.workspace_root,
                overrides=(
                    params.get("compaction") if isinstance(params.get("compaction"), dict) else None
                ),
            )
            st.engine.config.context_budget = new_cfg.context_budget
            st.engine.config.compact_trigger_ratio = new_cfg.compact_trigger_ratio
            st.engine.config.compact_target_low_ratio = new_cfg.compact_target_low_ratio
            st.engine.config.keep_recent_turns = new_cfg.keep_recent_turns
            st.engine.config.max_segment_steps = new_cfg.max_segment_steps
        if rebind_provider:
            from ..runtime import make_summarize_fn

            resolved = await self.resolve_provider_and_transport(
                model=st.model,
                protocol=st.provider_protocol,
                provider=st.provider,
                workspace_root=st.workspace_root,
                thread_id=st.thread_id,
                cache_key=st.thread_id,
            )
            st.engine.summarize_fn = (
                make_summarize_fn(
                    transport=resolved[1],
                    model=resolved[0].model,
                    system_prompt=st.static_prefix,
                    tools=st.registry.schema(),
                    cache_key=st.thread_id,
                )
                if resolved is not None
                else None
            )
        self._emit(
            st.thread_id,
            "thread.configured",
            {
                "thread_id": st.thread_id,
                "settings": emitted_settings,
            },
        )
        if rebind_provider or "profile" in params or isinstance(params.get("compaction"), dict):
            from tobi_core.types import TokenUsage

            tel = self._build_telemetry(st, TokenUsage())
            self._emit(
                st.thread_id,
                "item.completed",
                {
                    "turn_id": st.active_turn_id,
                    "item_id": _uid("itm_tel"),
                    "kind": "telemetry",
                    "status": "completed",
                    "telemetry": tel,
                },
            )
        return {
            "thread_id": st.thread_id,
            "provider": st.provider,
            "model": st.model,
            "provider_protocol": st.provider_protocol,
            "profile": st.profile_name,
            "sandbox_policy": st.sandbox_policy,
            "approval_policy": st.approval_policy,
            "reasoning_effort": st.reasoning_effort,
            "plan_mode": st.plan_mode,
            "goal_mode": st.goal_mode,
            "llm_auto_approve": st.llm_auto_approve,
            "mid_turn_blocked": False,
        }
