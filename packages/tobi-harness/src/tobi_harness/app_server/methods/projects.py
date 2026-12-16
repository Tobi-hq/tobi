"""Worktree and project CRUD + context budget RPC handlers."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from ...errors import (
    invalid_params,
)
from ...paths import tobi_home


class ProjectWorktreeMethodsMixin:
    """RPC handlers for ``project.*`` and isolated Git ``worktree.*`` lifecycle."""

    # -- worktree ---------------------------------------------------------
    async def _rpc_worktree_list(self, params: dict[str, Any]) -> dict[str, Any]:
        root = params.get("workspace_root") or self.default_workspace
        if not (Path(root) / ".git").exists():
            return {"worktrees": []}
        out = self._git(root, ["worktree", "list", "--porcelain"])
        trees: list[dict[str, Any]] = []
        cur: dict[str, Any] = {}
        for line in out.splitlines():
            if line.startswith("worktree "):
                if cur:
                    trees.append(cur)
                cur = {"path": line[9:].strip()}
            elif line.startswith("branch "):
                cur["branch"] = line[7:].strip()
            elif line.strip() == "bare":
                cur["bare"] = True
        if cur:
            trees.append(cur)
        return {"worktrees": trees}

    async def _rpc_worktree_create(self, params: dict[str, Any]) -> dict[str, Any]:
        root = params["workspace_root"]
        if not (Path(root) / ".git").exists():
            raise invalid_params("Workspace is not a Git repository; cannot create a git worktree.")
        name = params.get("name") or f"wt_{int(time.time())}"
        branch = params.get("branch") or f"tobi/{name}"
        path = Path(root) / ".tobi" / "worktrees" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        from ...sandbox.subproc import run_sync

        rc = run_sync(
            ["git", "-C", root, "worktree", "add", "-b", branch, str(path)],
            cwd=root,
            timeout=60,
        )
        if rc.returncode != 0:
            raise invalid_params(f"git worktree add failed: {rc.stderr[:300]}")
        return {"worktree_id": name, "path": str(path), "branch": branch}

    async def _rpc_worktree_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...sandbox.subproc import run_sync

        wid = params["worktree_id"]
        root = str(params.get("workspace_root") or self.default_workspace)
        path = Path(root) / ".tobi" / "worktrees" / wid
        if not path.exists():
            raise invalid_params(f"unknown worktree_id: {wid}")
        patch = self._git(str(path), ["diff", "HEAD"])
        if not patch.strip():
            # Also check committed divergence relative to root HEAD
            wt_head = self._git(str(path), ["rev-parse", "HEAD"]).strip()
            root_head = self._git(root, ["rev-parse", "HEAD"]).strip()
            if wt_head and root_head and wt_head != root_head:
                patch = self._git(root, ["diff", f"{root_head}...{wt_head}"])
        if not patch.strip():
            return {
                "applied": False,
                "worktree_id": wid,
                "patch_bytes": 0,
                "message": "No changes in worktree to apply.",
            }
        patch_file = Path(root) / ".tobi" / f"wt-apply-{wid}-{uuid.uuid4().hex[:8]}.patch"
        patch_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            patch_file.write_text(patch, encoding="utf-8")
            chk = run_sync(
                ["git", "-C", root, "apply", "--check", str(patch_file)],
                cwd=root,
                timeout=30,
            )
            if chk.returncode != 0:
                raise invalid_params(
                    f"git apply --check failed for worktree {wid}: {chk.stderr[:300]}"
                )
            if params.get("dry_run"):
                return {
                    "applied": False,
                    "dry_run": True,
                    "clean": True,
                    "worktree_id": wid,
                    "patch_bytes": len(patch),
                }
            app = run_sync(
                ["git", "-C", root, "apply", str(patch_file)],
                cwd=root,
                timeout=30,
            )
            if app.returncode != 0:
                raise invalid_params(f"git apply failed for worktree {wid}: {app.stderr[:300]}")
        finally:
            try:
                patch_file.unlink()
            except OSError:
                pass
        return {"applied": True, "worktree_id": wid, "patch_bytes": len(patch)}

    async def _rpc_worktree_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        wid = params["worktree_id"]
        root = params.get("workspace_root") or self.default_workspace
        path = Path(root) / ".tobi" / "worktrees" / wid
        args = ["worktree", "remove", str(path)]
        if params.get("force"):
            args.append("--force")
        from ...sandbox.subproc import run_sync

        run_sync(["git", "-C", root, *args], cwd=root, timeout=60)
        run_sync(["git", "-C", root, "worktree", "prune"], cwd=root, timeout=30)
        return {"removed": True, "worktree_id": wid}

    # ------------------------------------------------------------------
    # §7.5 logical multi-root projects & context budget
    # ------------------------------------------------------------------
    async def _rpc_project_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"projects": self.store.list_projects()}

    async def _rpc_project_create(self, params: dict[str, Any]) -> dict[str, Any]:

        raw_folders = params.get("folders")
        if not isinstance(raw_folders, list) or not raw_folders:
            ws = params.get("workspace_root")
            if ws:
                raw_folders = [{"path": str(ws), "is_primary": True, "readonly": False}]
            else:
                raise invalid_params("folders or workspace_root is required")
        name = str(params.get("name") or "").strip()
        project_id = str(params.get("project_id") or f"prj_{uuid.uuid4().hex[:10]}")
        adopt = params.get("adopt_workspace_roots")
        adopt_list = [str(p) for p in adopt] if isinstance(adopt, list) else None
        proj = self.store.create_project(
            project_id, name, raw_folders, adopt_workspace_roots=adopt_list
        )
        return {"project": proj}

    async def _rpc_project_update(self, params: dict[str, Any]) -> dict[str, Any]:
        project_id = params.get("project_id")
        if not project_id or not isinstance(project_id, str):
            raise invalid_params("project_id is required")
        name = params.get("name") if "name" in params else None
        folders = params.get("folders") if "folders" in params else None
        if folders is not None and not isinstance(folders, list):
            raise invalid_params("folders must be a list")
        primary_path = params.get("primary_path")
        adopt = params.get("adopt_workspace_roots")
        adopt_list = [str(p) for p in adopt] if isinstance(adopt, list) else None
        proj = self.store.update_project(
            project_id,
            name=str(name) if name is not None else None,
            folders=folders,
            primary_path=str(primary_path) if primary_path else None,
            adopt_workspace_roots=adopt_list,
        )
        if proj is None:
            raise invalid_params(f"project not found: {project_id}")
        return {"project": proj}

    async def _rpc_project_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        project_id = params.get("project_id")
        if not project_id or not isinstance(project_id, str):
            raise invalid_params("project_id is required")
        deleted = self.store.delete_project(project_id)
        return {"deleted": deleted}

    async def _rpc_project_context_budget(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...providers import load_config

        folder_paths: list[Path] = []
        seen_folders: set[str] = set()

        def _add_folder(p_str: str) -> None:
            raw = (p_str or "").strip()
            if not raw:
                return
            try:
                resolved = Path(raw).resolve()
            except OSError:
                resolved = Path(raw)
            key = os.path.normcase(str(resolved))
            if key not in seen_folders:
                seen_folders.add(key)
                folder_paths.append(resolved)

        pid = params.get("project_id")
        if isinstance(pid, str) and pid:
            proj = self.store.get_project(pid)
            if proj:
                for f in proj.get("folders") or []:
                    _add_folder(str(f.get("path") or ""))

        raw_folders = params.get("folders")
        if isinstance(raw_folders, list):
            for item in raw_folders:
                if isinstance(item, str):
                    _add_folder(item)
                elif isinstance(item, dict):
                    _add_folder(str(item.get("path") or ""))

        ws_param = params.get("workspace_root")
        if isinstance(ws_param, str) and ws_param.strip():
            _add_folder(ws_param)

        def _est_tokens(text: str) -> int:
            b = len(text.encode("utf-8", errors="replace"))
            return max(1, b // 4) if b > 0 else 0

        home_tobi = tobi_home()
        rules_items: list[dict[str, Any]] = []
        skills_items: list[dict[str, Any]] = []
        mcp_items: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        def _scan_rule_file(path: Path, name: str, scope_label: str) -> None:
            key = os.path.normcase(str(path.resolve(strict=False)))
            if key in seen_paths or not path.is_file():
                return
            seen_paths.add(key)
            try:
                txt = path.read_text("utf-8", errors="replace")
            except OSError:
                return
            rules_items.append(
                {"name": name, "scope": scope_label, "path": str(path), "tokens": _est_tokens(txt)}
            )

        _scan_rule_file(home_tobi / "AGENTS.md", "Global AGENTS.md", "global")
        global_rules_dir = home_tobi / "rules"
        if global_rules_dir.is_dir():
            for rf in sorted(global_rules_dir.glob("*.md")):
                _scan_rule_file(rf, rf.name, "global")

        for fp in folder_paths:
            folder_label = fp.name or str(fp)
            _scan_rule_file(fp / "AGENTS.md", f"AGENTS.md ({folder_label})", "project")
            local_rules = fp / ".tobi" / "rules"
            if local_rules.is_dir():
                for rf in sorted(local_rules.glob("*.md")):
                    _scan_rule_file(rf, f"{rf.name} ({folder_label})", "project")

        seen_skills: set[str] = set()

        def _scan_skills_dir(base: Path, scope_label: str) -> None:
            if not base.is_dir():
                return
            for sd in sorted(base.iterdir()):
                if not sd.is_dir():
                    continue
                skill_md = sd / "SKILL.md"
                if not skill_md.is_file():
                    continue
                k = os.path.normcase(str(skill_md.resolve(strict=False)))
                if k in seen_skills:
                    continue
                seen_skills.add(k)
                try:
                    txt = skill_md.read_text("utf-8", errors="replace")
                except OSError:
                    continue
                skills_items.append(
                    {
                        "name": sd.name,
                        "scope": scope_label,
                        "path": str(skill_md),
                        "tokens": _est_tokens(txt),
                    }
                )

        _scan_skills_dir(home_tobi / "skills", "global")
        _scan_skills_dir(Path.home() / ".agents" / "skills", "global")
        for fp in folder_paths:
            _scan_skills_dir(fp / "skills", "project")
            _scan_skills_dir(fp / ".tobi" / "skills", "project")
            _scan_skills_dir(fp / ".agents" / "skills", "project")

        primary_ws = str(folder_paths[0]) if folder_paths else self.default_workspace
        cfg = load_config(workspace_root=primary_ws, scope="effective")
        cfg_mcp = cfg.get("mcp")
        seen_mcp: set[str] = set()
        if isinstance(cfg_mcp, dict):
            for sname, sconf in sorted(cfg_mcp.items()):
                seen_mcp.add(str(sname))
                payload = json.dumps({str(sname): sconf}, ensure_ascii=False)
                mcp_items.append(
                    {
                        "name": str(sname),
                        "scope": "config",
                        "path": str(primary_ws),
                        "tokens": max(20, _est_tokens(payload)),
                    }
                )
        for srv in getattr(self, "mcp_servers", []) or []:
            sname = str(srv.get("name") or srv.get("id") or "mcp")
            if sname in seen_mcp:
                continue
            seen_mcp.add(sname)
            payload = json.dumps(srv, ensure_ascii=False)
            mcp_items.append(
                {
                    "name": sname,
                    "scope": "runtime",
                    "path": str(srv.get("command") or srv.get("url") or ""),
                    "tokens": max(20, _est_tokens(payload)),
                }
            )
        if hasattr(self, "_collect_plugin_tool_specs"):
            for spec in self._collect_plugin_tool_specs():
                sname = getattr(spec, "name", "tool")
                schema_txt = json.dumps(
                    {
                        "name": sname,
                        "description": getattr(spec, "description", ""),
                        "input_schema": getattr(spec, "input_schema", {}),
                    },
                    ensure_ascii=False,
                )
                mcp_items.append(
                    {
                        "name": f"plugin:{sname}",
                        "scope": "plugin",
                        "path": str(getattr(spec, "source", "plugin") or "plugin"),
                        "tokens": _est_tokens(schema_txt),
                    }
                )

        rules_tokens = sum(i["tokens"] for i in rules_items)
        skills_tokens = sum(i["tokens"] for i in skills_items)
        mcp_tokens = sum(i["tokens"] for i in mcp_items)
        return {
            "rules_budget": 20_000,
            "rules_tokens": rules_tokens,
            "rules": rules_items,
            "extensions_budget": 20_000,
            "extensions_tokens": skills_tokens + mcp_tokens,
            "skills_tokens": skills_tokens,
            "skills": skills_items,
            "mcp_tokens": mcp_tokens,
            "mcp": mcp_items,
        }
