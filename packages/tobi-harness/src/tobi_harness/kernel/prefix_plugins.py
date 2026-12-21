"""Static prefix builder, plugin tool/UI/theme/sandbox sync, and asset serving."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..errors import (
    method_not_found,
    plugin_not_found,
)
from ..plugins import (
    PluginLoadSpec,
    load_manifest,
)
from ..runtime.lazy_context import (
    DEFAULT_LAZY_TOOLS_THRESHOLD,
    discover_skills,
    partition_eager_and_lazy_tools,
    render_deferred_tools_catalog,
    render_rules_section,
    render_skills_l1_index,
    write_lazy_tool_schemas,
)
from ..tools.core import ToolResult
from ..tools.registry import ToolRegistry, ToolSpec
from ..transport.http_ws import guess_plugin_asset_mime


class KernelPrefixPluginsMixin:
    """Mixin building static KV-stable prefixes, lazy tool catalogs, and plugin bridges."""

    def _build_static_prefix(
        self,
        workspace_root: str,
        *,
        bare: bool,
        append: str | None,
        sandbox_policy: str = "workspace-write",
        approval_policy: str = "on-request",
        profile_name: str = "frontier-cloud",
        model: str | None = None,
        provider: str | None = None,
        reasoning_effort: str | None = None,
        additional_roots: list[str] | None = None,
        deferred_tools_section: str | None = None,
        sandbox_session: Any = None,
        sandbox_backend: str | None = None,
        inline_glossary: bool = True,
        ptc_enabled: bool = True,
    ) -> str:
        if bare:
            return append or ""
        from ..paths import tobi_home
        from ..prompts import render_base_system_prompt
        from ..sandbox.shell_resolver import resolve_shell

        shell_spec = resolve_shell()
        shell_kind = (
            f"{shell_spec.kind} ({shell_spec.executable})"
            if shell_spec
            else "none detected (pure-Python core tools only)"
        )
        eff_sb_backend = (
            str(getattr(sandbox_session, "backend_id", "") or "").strip()
            or str(sandbox_backend or "").strip()
            or "local-os"
        )
        eff_sb_kind = str(getattr(sandbox_session, "kind", "") or "").strip() or (
            "local_os" if eff_sb_backend == "local-os" else "sandbox"
        )
        eff_sb_fs_mode = str(getattr(sandbox_session, "fs_mode", "") or "").strip() or "host_shared"
        eff_sb_workspace = getattr(sandbox_session, "workspace_handle", None)
        parts: list[str] = [
            render_base_system_prompt(
                workspace_root=workspace_root,
                shell_kind=shell_kind,
                sandbox_policy=sandbox_policy,
                approval_policy=approval_policy,
                profile_name=profile_name,
                model=model,
                provider=provider,
                reasoning_effort=reasoning_effort,
                sandbox_backend=eff_sb_backend,
                sandbox_kind=eff_sb_kind,
                sandbox_fs_mode=eff_sb_fs_mode,
                sandbox_workspace=str(eff_sb_workspace) if eff_sb_workspace else None,
                inline_glossary=inline_glossary,
                ptc_enabled=ptc_enabled,
            )
        ]
        home_tobi = tobi_home()
        root = Path(workspace_root)
        extra_paths = [Path(r) for r in (additional_roots or ()) if str(r or "").strip()]
        if extra_paths:
            parts.append(
                "# Additional project folders\n" + "\n".join(f"- {p}" for p in extra_paths)
            )

        doc_candidates: list[tuple[str, Path]] = [
            ("Global AGENTS.md", home_tobi / "AGENTS.md"),
            ("AGENTS.md", root / "AGENTS.md"),
        ]
        for ep in extra_paths:
            doc_candidates.append((f"AGENTS.md ({ep.name})", ep / "AGENTS.md"))

        for label, path in doc_candidates:
            if path.exists():
                try:
                    parts.append(f"# {label}\n" + path.read_text("utf-8", errors="replace"))
                except OSError:
                    pass
        rules_dirs = [
            root / ".tobi" / "rules",
            *(ep / ".tobi" / "rules" for ep in extra_paths),
            home_tobi / "rules",
        ]
        rules_section = render_rules_section(rules_dirs)
        if rules_section:
            parts.append(rules_section)

        skills_l1 = render_skills_l1_index(
            discover_skills(
                workspace_root,
                installed_plugins=self.marketplace.list_installed(),
                additional_roots=[str(p) for p in extra_paths],
            )
        )
        if skills_l1:
            parts.append(skills_l1)

        if deferred_tools_section:
            parts.append(deferred_tools_section)

        from ..runtime.memory_store import render_memory_prefix_section

        memory_section = render_memory_prefix_section(workspace_root)
        if memory_section:
            parts.append(memory_section)
        if eff_sb_fs_mode != "proxied":
            from ..tools.project_tools import render_project_tools_index

            project_tools_idx = render_project_tools_index(workspace_root)
            if project_tools_idx:
                parts.append(project_tools_idx)
        if append:
            parts.append(append)
        return "\n\n".join(parts)

    def _resolve_lazy_tools_config(self, workspace_root: str) -> tuple[str, int]:
        from ..providers import load_config

        try:
            cfg = load_config(workspace_root=workspace_root)
        except Exception:  # noqa: BLE001
            cfg = {}
        ctx_cfg = cfg.get("context") if isinstance(cfg.get("context"), dict) else {}
        mode = str(ctx_cfg.get("lazy_tools_mode") or "auto").strip().lower()
        raw_thresh = ctx_cfg.get("lazy_tools_threshold", DEFAULT_LAZY_TOOLS_THRESHOLD)
        try:
            threshold = max(0, int(raw_thresh))
        except (TypeError, ValueError):
            threshold = DEFAULT_LAZY_TOOLS_THRESHOLD
        return mode, threshold

    def _populate_registry_with_lazy_tools(
        self,
        registry: ToolRegistry,
        specs: list[ToolSpec],
        *,
        workspace_root: str,
        bare: bool,
        write_schemas: bool = True,
    ) -> str:
        """Partition external tools into Eager vs Lazy, register them, and return prefix catalog."""
        if not specs:
            return ""
        if bare:
            for spec in specs:
                registry.register(spec)
            return ""
        from ..paths import tobi_home

        mode, threshold = self._resolve_lazy_tools_config(workspace_root)
        eager_specs, lazy_specs = partition_eager_and_lazy_tools(
            specs,
            mode=mode,
            threshold=threshold,
        )
        for spec in eager_specs:
            registry.register(spec)
        if not lazy_specs:
            return ""
        registry.register_deferred_tools(lazy_specs)
        schema_root = tobi_home() / "tool_schemas"
        if write_schemas:
            schema_paths = write_lazy_tool_schemas(lazy_specs, schema_root)
        else:
            schema_paths = {s.name: (schema_root / s.source / f"{s.name}.json") for s in lazy_specs}
        return render_deferred_tools_catalog(eager_specs, lazy_specs, schema_paths)

    def _collect_plugin_tool_specs(self) -> list[ToolSpec]:
        import inspect

        specs: list[ToolSpec] = []
        for scope in self.plugin_scopes:
            for tp in getattr(scope, "tool_providers", []):
                impl = getattr(tp, "impl", tp)
                items = None
                if callable(getattr(impl, "specs", None)):
                    items = impl.specs()
                elif callable(getattr(impl, "tools", None)):
                    items = impl.tools()
                if items:
                    for item in items:
                        if isinstance(item, ToolSpec):
                            specs.append(item)
                    continue
                schema_fn = getattr(impl, "schema", None)
                dispatch_fn = getattr(impl, "dispatch", None)
                if callable(schema_fn) and callable(dispatch_fn):
                    raw_schemas = schema_fn() or []
                    for entry in raw_schemas:
                        if not isinstance(entry, dict):
                            continue
                        tname = str(entry.get("name") or "").strip()
                        if not tname:
                            continue

                        async def _plugin_dispatch(
                            *,
                            _fn: Any = dispatch_fn,
                            _tool_name: str = tname,
                            **kwargs: Any,
                        ) -> ToolResult:
                            res = _fn(_tool_name, kwargs)
                            if inspect.isawaitable(res):
                                res = await res
                            if isinstance(res, ToolResult):
                                return res
                            if isinstance(res, dict):
                                ok = bool(res.get("ok", True))
                                out = json.dumps(res, ensure_ascii=False)
                                err = str(res.get("error") or "") if not ok else ""
                                return ToolResult(
                                    ok=ok, output=out, error=err, tool_name=_tool_name
                                )
                            return ToolResult(ok=True, output=str(res), tool_name=_tool_name)

                        specs.append(
                            ToolSpec(
                                name=tname,
                                description=str(entry.get("description") or ""),
                                input_schema=dict(
                                    entry.get("input_schema")
                                    or {"type": "object", "properties": {}}
                                ),
                                handler=_plugin_dispatch,
                                source="plugin",
                                concurrency_safe=bool(
                                    entry.get("concurrency_safe") or entry.get("read_only")
                                ),
                            )
                        )
        return specs

    # =====================================================================
    # Stable-tier plugin host integration & proxied sandbox helpers
    # =====================================================================
    def _on_plugin_stream_chunk(self, payload: dict[str, Any]) -> None:
        tid = payload.get("thread_id")
        if tid and tid in self.threads:
            self._emit(
                str(tid),
                "item.delta",
                {
                    "turn_id": payload.get("turn_id"),
                    "item_id": payload.get("call_id") or payload.get("exec_id") or "stream",
                    "kind": "tool_call",
                    "delta": {
                        "stream": payload.get("stream", "stdout"),
                        "chunk": payload.get("chunk", ""),
                    },
                },
            )

    def _on_plugin_ui_updated(self, payload: dict[str, Any]) -> None:
        tid = payload.get("thread_id")
        if tid and tid in self.threads:
            self._emit(str(tid), "plugin.ui.updated", dict(payload))

    def _on_plugin_log(self, payload: dict[str, Any]) -> None:
        return None

    def _on_plugin_thread_read(self, plugin_id: str, thread_id: str) -> dict[str, Any]:
        spec = self.plugin_host._loaded_specs.get(plugin_id)
        if spec is not None and not bool((spec.permissions or {}).get("rpc_read_thread", False)):
            from ..errors import plugin_permission_denied

            raise plugin_permission_denied(f"Plugin {plugin_id!r} lacks rpc_read_thread permission")
        st = self._require_thread(thread_id)
        return self._thread_snapshot(st)

    def _on_plugin_host_crash(self, returncode: int | None) -> None:
        return None

    async def _on_plugin_trigger_event(self, payload: dict[str, Any]) -> None:
        await self.automations.on_plugin_trigger_event(dict(payload or {}))

    def _on_sandbox_sync_updated(self, payload: dict[str, Any]) -> None:
        data = dict(payload or {})
        tid = str(data.get("thread_id") or "").strip()
        session_id = str(data.get("session_id") or "").strip()
        if not tid and session_id:
            for candidate in getattr(self, "threads", {}).values():
                sbx = getattr(candidate, "sandbox_session", None)
                if getattr(sbx, "session_id", None) == session_id:
                    tid = candidate.thread_id
                    break
        status_obj = data.get("status") if isinstance(data.get("status"), dict) else data
        event_payload: dict[str, Any] = {
            "thread_id": tid,
            "session_id": session_id or str(status_obj.get("session_id") or ""),
            "status": status_obj,
        }
        if tid and tid in getattr(self, "threads", {}):
            self._emit(tid, "sandbox.sync.updated", event_payload)
        self._emit_global("sandbox.sync.updated", event_payload)

    def _on_sandbox_pty_output(self, payload: dict[str, Any]) -> None:
        data = dict(payload or {})
        pty_id = str(data.get("pty_id") or "").strip()
        chunk = data.get("data")
        if not pty_id or not isinstance(chunk, str):
            return
        term_id = f"sbxpty_{pty_id}"
        self._emit_global("terminal.output", {"terminal_id": term_id, "data": chunk})

    def _on_sandbox_pty_exit(self, payload: dict[str, Any]) -> None:
        data = dict(payload or {})
        pty_id = str(data.get("pty_id") or "").strip()
        if not pty_id:
            return
        term_id = f"sbxpty_{pty_id}"
        self._proxied_terminals.pop(term_id, None)
        exit_code = int(data.get("exit_code") or 0)
        self._emit_global("terminal.exit", {"terminal_id": term_id, "exit_code": exit_code})

    def _sync_slots(self) -> None:
        installed_manifests: list[Any] = []
        seen: set[str] = set()
        for rec in self.marketplace.list_installed():
            pid = str(rec.get("plugin_id") or "")
            if not pid or not rec.get("enabled", True):
                continue
            inst_path = Path(str(rec.get("install_path") or ""))
            try:
                manifest = load_manifest(inst_path)
            except Exception:  # noqa: BLE001
                continue
            installed_manifests.append(manifest)
            seen.add(pid)
        for pid, spec in self.plugin_host._loaded_specs.items():
            if pid in seen:
                continue
            try:
                manifest = load_manifest(spec.plugin_dir)
            except Exception:  # noqa: BLE001
                continue
            installed_manifests.append(manifest)
            seen.add(pid)
        self.slot_registry.sync_from_plugins(
            installed_manifests,
            supervisor_views=self.plugin_host.list_views(),
        )

    def _sync_themes(self) -> list[dict[str, Any]]:
        entries: list[tuple[Any, str | Path]] = []
        seen: set[str] = set()
        for rec in self.marketplace.list_installed():
            pid = str(rec.get("plugin_id") or "")
            if not pid or not rec.get("enabled", True):
                continue
            inst_path = Path(str(rec.get("install_path") or ""))
            try:
                manifest = load_manifest(inst_path)
            except Exception:  # noqa: BLE001
                continue
            if manifest.capabilities.themes:
                entries.append((manifest, inst_path))
                seen.add(pid)
        for pid, spec in self.plugin_host._loaded_specs.items():
            if pid in seen:
                continue
            try:
                manifest = load_manifest(spec.plugin_dir)
            except Exception:  # noqa: BLE001
                continue
            if manifest.capabilities.themes:
                entries.append((manifest, spec.plugin_dir))
                seen.add(pid)
        return self.theme_registry.sync_from_installed(
            entries,
            user_themes_dir=getattr(self, "user_themes_dir", None),
        )

    def _build_stable_specs(
        self,
    ) -> tuple[list[PluginLoadSpec], dict[str, bool], list[dict[str, str]]]:
        specs: list[PluginLoadSpec] = []
        configured_map: dict[str, bool] = {}
        errors: list[dict[str, str]] = []
        for rec in self.marketplace.list_installed():
            pid = str(rec.get("plugin_id") or "")
            if not pid or not rec.get("enabled", True):
                continue
            if rec.get("tier", "stable") != "stable":
                continue
            inst_path = Path(str(rec.get("install_path") or ""))
            try:
                manifest = load_manifest(inst_path)
            except Exception as exc:  # noqa: BLE001
                errors.append({"plugin_id": pid, "error": str(exc)})
                continue
            # Pure-data plugins (themes, webview-only, skills-only) need no Python worker.
            has_python_worker = (
                manifest.capabilities.backend is not None
                or manifest.capabilities.sandbox is not None
                or bool(manifest.capabilities.providers)
            )
            if not has_python_worker:
                continue
            settings = self.marketplace.get_plugin_settings(pid, manifest=manifest)
            secrets = self.secret_store.get_allowlisted_secrets(pid, list(manifest.secrets.keys()))
            all_required_present = all(
                bool(secrets.get(k))
                for k, sspec in manifest.secrets.items()
                if getattr(sspec, "required", False)
            )
            configured_map[pid] = all_required_present
            specs.append(
                PluginLoadSpec.from_manifest(
                    manifest,
                    inst_path,
                    settings=settings,
                    secrets=secrets,
                )
            )
        return specs, configured_map, errors

    def _sync_sandbox_registry(self, configured_map: dict[str, bool] | None = None) -> None:
        if configured_map is None:
            _, configured_map, _ = self._build_stable_specs()
        self.sandbox_registry.sync_from_supervisor(self.plugin_host, configured_map=configured_map)

    def _collect_enabled_plugin_manifests(self) -> list[tuple[Any, Path]]:
        entries: list[tuple[Any, Path]] = []
        for rec in self.marketplace.list_installed():
            pid = str(rec.get("plugin_id") or "")
            if not pid or not rec.get("enabled", True):
                continue
            inst_path = Path(str(rec.get("install_path") or ""))
            try:
                manifest = load_manifest(inst_path)
            except Exception:  # noqa: BLE001
                continue
            entries.append((manifest, inst_path))
        return entries

    async def _sync_agent_plugin_extensions(self) -> list[dict[str, str]]:
        entries = self._collect_enabled_plugin_manifests()
        if hasattr(self, "agent_hook_runner"):
            self.agent_hook_runner.sync_from_plugins(entries)
        mcp_errors: list[dict[str, str]] = []
        if hasattr(self, "plugin_mcp"):
            mcp_errors = await self.plugin_mcp.sync_from_plugins(entries)
        self._agent_plugins_synced = True
        return mcp_errors

    async def _sync_stable_plugins(self, *, force_reload: bool = False) -> dict[str, Any]:
        self._sync_themes()
        ext_errors = await self._sync_agent_plugin_extensions()
        specs, configured_map, spec_errors = self._build_stable_specs()
        spec_errors = [*spec_errors, *ext_errors]
        if not specs:
            if self.plugin_host.is_running and force_reload:
                await self.plugin_host.stop()
                self._stable_generation += 1
            self._sync_sandbox_registry(configured_map)
            self._sync_slots()
            self._stable_load_errors = spec_errors
            return {
                "generation": self._stable_generation,
                "loaded": [],
                "errors": spec_errors,
                "requires_new_thread": True,
            }

        if self.plugin_host.is_running:
            if force_reload:
                res = await self.plugin_host.reload(specs)
                self._stable_generation += 1
            else:
                loaded: list[dict[str, Any]] = []
                errs = list(spec_errors)
                for sp in specs:
                    if sp.plugin_id not in self.plugin_host._loaded_specs:
                        try:
                            loaded.append(await self.plugin_host.load_plugin(sp))
                        except Exception as exc:  # noqa: BLE001
                            errs.append({"plugin_id": sp.plugin_id, "error": str(exc)})
                res = {
                    "generation": self._stable_generation,
                    "loaded": loaded,
                    "errors": errs,
                    "requires_new_thread": True,
                }
        else:
            await self.plugin_host.start()
            loaded = []
            errs = list(spec_errors)
            for sp in specs:
                try:
                    loaded.append(await self.plugin_host.load_plugin(sp))
                except Exception as exc:  # noqa: BLE001
                    errs.append({"plugin_id": sp.plugin_id, "error": str(exc)})
            self._stable_generation += 1
            res = {
                "generation": self._stable_generation,
                "loaded": loaded,
                "errors": errs,
                "requires_new_thread": True,
            }

        if spec_errors and "errors" in res:
            existing_errs = list(res.get("errors") or [])
            for err in spec_errors:
                if err not in existing_errs:
                    existing_errs.append(err)
            res["errors"] = existing_errs
        self._stable_load_errors = list(res.get("errors") or [])
        self._sync_sandbox_registry(configured_map)
        self._sync_slots()
        return res

    async def _ensure_stable_plugins_loaded(self) -> None:
        if self.plugin_host.is_running and getattr(self, "_agent_plugins_synced", False):
            self._sync_sandbox_registry()
            return
        installed = [
            r
            for r in self.marketplace.list_installed()
            if r.get("enabled", True) and r.get("tier", "stable") == "stable"
        ]
        if installed:
            await self._sync_stable_plugins(force_reload=False)
        else:
            await self._sync_agent_plugin_extensions()

    def _collect_stable_plugin_tool_specs(
        self, *, thread_id: str, workspace_root: str
    ) -> list[ToolSpec]:
        specs: list[ToolSpec] = []
        if hasattr(self, "plugin_mcp"):
            specs.extend(self.plugin_mcp.collect_tool_specs())
        if not self.plugin_host.is_running:
            return specs
        for td in self.plugin_host.list_tools():
            pid = str(td.get("plugin_id") or "")
            tname = str(td.get("name") or "")
            if not pid or not tname:
                continue
            desc = str(td.get("description") or f"Plugin tool {tname}")
            schema = td.get("input_schema") or {
                "type": "object",
                "properties": {},
            }

            def _make_handler(
                _pid: str = pid,
                _tname: str = tname,
                _tid: str = thread_id,
                _ws: str = workspace_root,
            ) -> Callable[..., Any]:
                async def _handler(**kwargs: Any) -> ToolResult:
                    res = await self.plugin_host.invoke_tool(
                        _pid,
                        _tname,
                        kwargs,
                        thread_id=_tid,
                        workspace_root=_ws,
                    )
                    raw_cards = res.get("cards")
                    clean_cards = (
                        [c for c in raw_cards if isinstance(c, dict)]
                        if isinstance(raw_cards, list)
                        else None
                    )
                    return ToolResult(
                        ok=bool(res.get("ok", True)),
                        output=str(res.get("output") or ""),
                        error=res.get("error"),
                        exit_code=int(res.get("exit_code", 0 if res.get("ok", True) else 1)),
                        tool_name=_tname,
                        is_edit=bool(res.get("is_edit", False)),
                        file_paths=list(res.get("file_paths") or []),
                        cards=clean_cards or None,
                    )

                return _handler

            specs.append(
                ToolSpec(
                    name=tname,
                    description=desc,
                    input_schema=schema,
                    handler=_make_handler(),
                    source=f"plugin:{pid}",
                    concurrency_safe=bool(td.get("concurrency_safe") or td.get("read_only")),
                )
            )
        return specs

    def _apply_proxied_core_tools(self, registry: ToolRegistry, sandbox_session: Any) -> None:
        """Override core file tools on ``registry`` to route via a proxied SandboxSession."""
        if (
            sandbox_session is None
            or getattr(sandbox_session, "fs_mode", "host_shared") != "proxied"
        ):
            return

        _IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")

        async def _p_view_image(path: str, *, _tool_name: str = "view_image") -> ToolResult:
            import base64

            from ..tools.core import build_image_tool_result

            res = await sandbox_session.fs_read(path, encoding="binary")
            ok = bool(res.get("ok", True))
            if not ok:
                return ToolResult(
                    ok=False,
                    output="",
                    error=str(res.get("error") or f"failed to read image: {path}"),
                    exit_code=2,
                    tool_name=_tool_name,
                )
            raw_b64 = str(res.get("content") or "").strip()
            try:
                raw_bytes = base64.b64decode(raw_b64, validate=True)
            except Exception as exc:  # noqa: BLE001
                return ToolResult(
                    ok=False,
                    output="",
                    error=f"failed to decode remote image {path}: {exc}",
                    exit_code=2,
                    tool_name=_tool_name,
                )
            return build_image_tool_result(
                raw_bytes,
                display_path=str(res.get("path") or path),
                tool_name=_tool_name,
            )

        async def _p_read_file(
            path: str,
            start_line: int | None = None,
            end_line: int | None = None,
            encoding: str = "text",
        ) -> ToolResult:
            if (
                encoding == "text"
                and start_line is None
                and end_line is None
                and str(path or "").lower().endswith(_IMAGE_EXTS)
            ):
                img_res = await _p_view_image(path, _tool_name="read_file")
                if img_res.ok:
                    return img_res
            res = await sandbox_session.fs_read(
                path,
                start_line=start_line,
                end_line=end_line,
                encoding=encoding,
            )
            ok = bool(res.get("ok", True))
            return ToolResult(
                ok=ok,
                output=str(res.get("content") or ""),
                error=res.get("error"),
                exit_code=0 if ok else 2,
                tool_name="read_file",
                file_paths=[str(res.get("path") or path)] if ok else [],
                raw_stdout=str(res.get("sha256") or ""),
            )

        async def _p_apply_patch(path: str, patch: str) -> ToolResult:
            res = await sandbox_session.fs_apply_patch(path, patch)
            ok = bool(res.get("ok", True))
            return ToolResult(
                ok=ok,
                output=str(res.get("output") or ""),
                error=res.get("error"),
                exit_code=int(res.get("exit_code", 0 if ok else 1)),
                tool_name="apply_patch",
                is_edit=True,
                file_paths=list(res.get("file_paths") or [path]),
            )

        async def _p_grep(
            pattern: str,
            path: str = ".",
            include: str | None = None,
            ignore_case: bool = False,
        ) -> ToolResult:
            res = await sandbox_session.fs_grep(
                pattern,
                path=path,
                include=include,
                ignore_case=ignore_case,
            )
            ok = bool(res.get("ok", True))
            return ToolResult(
                ok=ok,
                output=str(res.get("output") or ""),
                error=res.get("error"),
                exit_code=int(res.get("exit_code", 0 if ok else 2)),
                tool_name="grep",
                file_paths=list(res.get("file_paths") or []),
                raw_stdout=str(res.get("raw_stdout") or ""),
            )

        async def _p_glob(pattern: str, path: str = ".") -> ToolResult:
            res = await sandbox_session.fs_glob(pattern, path=path)
            ok = bool(res.get("ok", True))
            return ToolResult(
                ok=ok,
                output=str(res.get("output") or ""),
                error=res.get("error"),
                exit_code=int(res.get("exit_code", 0 if ok else 2)),
                tool_name="glob",
                file_paths=list(res.get("file_paths") or []),
                raw_stdout=str(res.get("raw_stdout") or ""),
            )

        overrides = {
            "read_file": _p_read_file,
            "view_image": _p_view_image,
            "apply_patch": _p_apply_patch,
            "grep": _p_grep,
            "glob": _p_glob,
        }
        for name, handler in overrides.items():
            existing = registry._tools.get(name)
            if existing is not None:
                if getattr(registry, "_frozen", False):
                    existing.handler = handler
                else:
                    registry.register(
                        ToolSpec(
                            name=existing.name,
                            description=existing.description,
                            input_schema=existing.input_schema,
                            handler=handler,
                            source=existing.source,
                            concurrency_safe=existing.concurrency_safe,
                            concurrency_check=existing.concurrency_check,
                        )
                    )

    async def _dispatch_ext_rpc(self, method: str, params: dict[str, Any]) -> Any:
        await self._ensure_stable_plugins_loaded()
        pid = self.plugin_host.resolve_rpc_plugin(method)
        if not pid:
            # Check if an installed plugin matches the ext.<publisher>.<name> prefix
            parts = method.split(".")
            if len(parts) >= 4:
                candidate_pid = f"{parts[1]}/{parts[2]}"
                for rec in self.marketplace.list_installed():
                    if rec.get("plugin_id") == candidate_pid and not rec.get("enabled", True):
                        raise plugin_not_found(candidate_pid)
            raise method_not_found(method)
        return await self.plugin_host.invoke_rpc(
            method,
            params,
            plugin_id=pid,
            thread_id=str(params.get("thread_id") or ""),
        )

    def serve_plugin_ui_asset(
        self,
        publisher: str,
        name: str,
        view_id: str,
        asset_path: str,
        token: str,
    ) -> tuple[int, dict[str, str], bytes]:
        """Validate a capability token and serve a confined static UI asset for a plugin view."""
        plugin_id = f"{publisher}/{name}"
        claims = self.plugin_ui_tokens.verify(token, plugin_id=plugin_id, view_id=view_id)
        if claims is None:
            return (
                401,
                {"Content-Type": "application/json"},
                json.dumps({"error": "invalid or expired plugin ui capability token"}).encode(
                    "utf-8"
                ),
            )

        plugin_dir: Path | None = None
        manifest = None
        loaded_spec = self.plugin_host._loaded_specs.get(plugin_id)
        if loaded_spec is not None:
            plugin_dir = Path(loaded_spec.plugin_dir)
            try:
                manifest = load_manifest(plugin_dir)
            except Exception:  # noqa: BLE001
                manifest = None
        if manifest is None:
            try:
                rec = next(
                    (
                        r
                        for r in self.marketplace.list_installed()
                        if r.get("plugin_id") == plugin_id
                    ),
                    None,
                )
                if rec is not None and rec.get("enabled", True):
                    plugin_dir = Path(str(rec["install_path"]))
                    manifest = load_manifest(plugin_dir)
            except Exception:  # noqa: BLE001
                manifest = None

        if manifest is None or plugin_dir is None or manifest.capabilities.frontend is None:
            return (
                404,
                {"Content-Type": "application/json"},
                json.dumps({"error": f"plugin view not found: {plugin_id}/{view_id}"}).encode(
                    "utf-8"
                ),
            )

        slot_spec = next(
            (wv for wv in manifest.capabilities.frontend.webview_slots if wv.id == view_id),
            None,
        )
        if slot_spec is None:
            return (
                404,
                {"Content-Type": "application/json"},
                json.dumps({"error": f"webview slot not found: {view_id}"}).encode("utf-8"),
            )

        resolved_plugin_dir = plugin_dir.resolve()
        assets_dir = (resolved_plugin_dir / slot_spec.assets_dir).resolve()
        if not assets_dir.is_relative_to(resolved_plugin_dir):
            return (
                403,
                {"Content-Type": "application/json"},
                json.dumps({"error": "path traversal blocked"}).encode("utf-8"),
            )
        if not assets_dir.is_dir():
            return (
                404,
                {"Content-Type": "application/json"},
                json.dumps({"error": "assets directory missing"}).encode("utf-8"),
            )
        rel_asset = asset_path or slot_spec.entry_html or "index.html"
        target = (assets_dir / rel_asset).resolve()
        if not target.is_relative_to(assets_dir):
            return (
                403,
                {"Content-Type": "application/json"},
                json.dumps({"error": "path traversal blocked"}).encode("utf-8"),
            )
        if not target.is_file():
            return (
                404,
                {"Content-Type": "application/json"},
                json.dumps({"error": f"asset not found: {rel_asset}"}).encode("utf-8"),
            )
        return (
            200,
            {"Content-Type": guess_plugin_asset_mime(target.name)},
            target.read_bytes(),
        )
