"""Workspace filesystem, git, archive, rollback, and terminal RPC handlers."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any

from ...errors import (
    CHECKPOINT_NOT_FOUND,
    PLUGIN_PERMISSION_DENIED,
    TURN_ALREADY_RUNNING,
    RpcError,
    invalid_params,
)
from ...paths import tobi_home
from ...runtime.lazy_context import curated_readonly_context_roots
from ...tools.core import resolve_within


class WorkspaceMethodsMixin:
    """JSON-RPC handlers for workspace filesystem, Git status/diff, archive, rollback, and PTY."""

    def _authorized_workspace_roots(self) -> list[Path]:
        """Collect resolved workspace roots authorized for threadless ``fs.list`` calls."""
        roots: list[Path] = []
        seen: set[str] = set()

        def _add(raw: Any) -> None:
            text = str(raw or "").strip()
            if not text:
                return
            try:
                resolved = Path(text).resolve()
            except OSError:
                return
            key = str(resolved)
            if key not in seen:
                seen.add(key)
                roots.append(resolved)

        _add(getattr(self, "default_workspace", ""))
        threads = getattr(self, "threads", None)
        if isinstance(threads, dict):
            for st in threads.values():
                _add(getattr(st, "workspace_root", ""))
                for extra in getattr(st, "additional_roots", ()) or ():
                    _add(extra)
        store = getattr(self, "store", None)
        if store is not None and hasattr(store, "list_projects"):
            try:
                for proj in store.list_projects() or []:
                    if not isinstance(proj, dict):
                        continue
                    _add(proj.get("primary_path"))
                    _add(proj.get("workspace_root"))
                    for folder in proj.get("folders") or []:
                        if isinstance(folder, dict):
                            _add(folder.get("path"))
                        elif isinstance(folder, str):
                            _add(folder)
            except Exception:  # noqa: BLE001
                pass
        return roots

    # ------------------------------------------------------------------
    # §6 fs.*
    # ------------------------------------------------------------------
    async def _rpc_fs_list(self, params: dict[str, Any]) -> dict[str, Any]:
        rel = params.get("path") or "."
        include_hidden = bool(params.get("include_hidden", False))
        max_depth = int(params.get("max_depth", 4))
        raw_max_entries = params.get("max_entries")
        max_entries = (
            int(raw_max_entries)
            if isinstance(raw_max_entries, int)
            and not isinstance(raw_max_entries, bool)
            and raw_max_entries > 0
            else None
        )
        tid = params.get("thread_id")
        if tid:
            st = self._require_thread(str(tid))
            if (
                getattr(st, "sandbox_backend", "local-os") != "local-os"
                and getattr(st, "sandbox_session", None) is None
            ):
                await self._ensure_thread_sandbox_session(st)
            if (
                st.sandbox_session is not None
                and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
            ):
                res = await st.sandbox_session.fs_list(
                    rel, include_hidden=include_hidden, max_depth=max_depth
                )
                if max_entries and isinstance(res.get("entries"), list):
                    res = {**res, "entries": res["entries"][:max_entries]}
                return res
            ws_root = st.workspace_root
            extra_roots = list(st.additional_roots)
        else:
            authorized_roots = self._authorized_workspace_roots()
            requested_raw = str(params.get("workspace_root") or "").strip()
            if requested_raw:
                try:
                    requested_path = Path(requested_raw).resolve()
                except OSError as exc:
                    raise invalid_params(f"invalid workspace_root: {exc}") from exc
                if not any(requested_path.is_relative_to(ar) for ar in authorized_roots):
                    raise invalid_params("workspace_root is outside authorized workspace roots")
                ws_root = str(requested_path)
            else:
                ws_root = str(self.default_workspace or "").strip()
                if not ws_root:
                    raise invalid_params("thread_id or workspace_root is required")
            extra_roots = []

        target = resolve_within(ws_root, rel, extra_roots=extra_roots)
        candidate_roots = [
            Path(ws_root).resolve(),
            *(Path(r).resolve() for r in extra_roots if str(r or "").strip()),
        ]
        root = candidate_roots[0]
        for cr in candidate_roots:
            try:
                target.relative_to(cr)
                root = cr
                break
            except ValueError:
                continue
        entries: list[dict[str, Any]] = []
        if not target.exists():
            return {"path": rel, "entries": []}
        skip_vendor = {"node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build"}
        base_depth = len(target.relative_to(root).parts) if target != root else 0
        for dirpath, dirnames, filenames in os.walk(target):
            cur = Path(dirpath)
            depth = len(cur.relative_to(root).parts) - base_depth
            if depth >= max_depth:
                dirnames[:] = []
            if not include_hidden:
                dirnames[:] = [
                    d for d in dirnames if not d.startswith(".") and d not in skip_vendor
                ]
            for d in sorted(dirnames):
                p = cur / d
                entries.append(self._entry(root, p, "dir"))
                if max_entries is not None and len(entries) >= max_entries:
                    return {"path": rel, "entries": entries}
            for f in sorted(filenames):
                if not include_hidden and f.startswith("."):
                    continue
                p = cur / f
                entries.append(self._entry(root, p, "file"))
                if max_entries is not None and len(entries) >= max_entries:
                    return {"path": rel, "entries": entries}
        return {"path": rel, "entries": entries}

    def _entry(self, root: Path, p: Path, kind: str) -> dict[str, Any]:
        try:
            stat = p.stat()
            size = stat.st_size if kind == "file" else 0
            mtime = stat.st_mtime
        except OSError:
            size, mtime = 0, 0.0
        try:
            rel_path = p.relative_to(root).as_posix()
        except ValueError:
            rel_path = p.as_posix()
        return {
            "name": p.name,
            "rel_path": rel_path,
            "kind": kind,
            "size_bytes": size,
            "mtime": mtime,
        }

    async def _rpc_fs_read(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if (
            getattr(st, "sandbox_backend", "local-os") != "local-os"
            and getattr(st, "sandbox_session", None) is None
        ):
            await self._ensure_thread_sandbox_session(st)
        max_bytes = int(params.get("max_bytes", 2_000_000))
        start_line = params.get("start_line")
        end_line = params.get("end_line")
        encoding = params.get("encoding") or "text"
        ro_dirs, ro_files = curated_readonly_context_roots(st.workspace_root)
        ro_dirs = [*ro_dirs, tobi_home() / "sessions" / st.thread_id / "attachments"]
        target: Path | None = None
        if (
            st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        ):
            res = await st.sandbox_session.fs_read(
                params["path"],
                start_line=start_line,
                end_line=end_line,
                max_bytes=max_bytes,
                encoding=encoding,
            )
            if res.get("ok") is False:
                if ro_dirs:
                    try:
                        target = resolve_within(
                            ro_dirs[0],
                            params["path"],
                            extra_roots=ro_dirs[1:],
                            extra_allowed_files=ro_files,
                        )
                    except RpcError:
                        target = None
                if target is None:
                    raise invalid_params(res.get("error") or f"not a file: {params['path']}")
            else:
                return {
                    "path": res.get("path") or params["path"],
                    "content": res.get("content", ""),
                    "total_lines": int(res.get("total_lines", 0)),
                    "truncated": bool(res.get("truncated", False)),
                    "sha256": str(res.get("sha256") or ""),
                }
        if target is None:
            target = resolve_within(
                st.workspace_root,
                params["path"],
                extra_roots=[*st.additional_roots, *ro_dirs],
                extra_allowed_files=ro_files,
            )
        if not target.exists() or not target.is_file():
            raise invalid_params(f"not a file: {params['path']}")
        data = target.read_bytes()
        truncated = len(data) > max_bytes
        data = data[:max_bytes]
        if encoding == "binary":
            import base64

            content = base64.b64encode(data).decode("ascii")
            total_lines = 0
        else:
            text = data.decode("utf-8", errors="replace")
            lines = text.splitlines(keepends=True)
            total_lines = len(lines)
            if start_line is not None or end_line is not None:
                s = max(1, int(start_line or 1))
                e = int(end_line) if end_line is not None else total_lines
                text = "".join(lines[s - 1 : e])
            content = text
        return {
            "path": params["path"],
            "content": content,
            "total_lines": total_lines,
            "truncated": truncated,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    # ------------------------------------------------------------------
    # §6 git.*
    # ------------------------------------------------------------------
    async def _rpc_git_status(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if (
            getattr(st, "sandbox_backend", "local-os") != "local-os"
            and getattr(st, "sandbox_session", None) is None
        ):
            await self._ensure_thread_sandbox_session(st)
        if (
            st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        ):
            return await st.sandbox_session.git_status()
        root = st.workspace_root
        if not (Path(root) / ".git").exists():
            return {
                "git": False,
                "branch": None,
                "head_sha": None,
                "staged": [],
                "unstaged": [],
                "untracked": [],
                "checkpoints": [],
            }
        branch = self._git(root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        head = self._git(root, ["rev-parse", "HEAD"]).strip()
        porcelain = self._git(root, ["status", "--porcelain"])
        staged, unstaged, untracked = [], [], []
        for line in porcelain.splitlines():
            if not line.strip():
                continue
            code, path = line[:2], line[3:].strip()
            if code == "??":
                untracked.append(path)
            else:
                if code[0] not in (" ", "?"):
                    staged.append(path)
                if code[1] not in (" ", "?"):
                    unstaged.append(path)
        return {
            "git": True,
            "branch": branch,
            "head_sha": head,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked,
            "checkpoints": self._list_checkpoints(root),
        }

    def _detect_base_branch(self, root: str, current_branch: str) -> str | None:
        """Return the best upstream/default comparison ref for branch-scoped diffs."""
        upstream = self._git(
            root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"]
        ).strip()
        candidates: list[str] = []
        if upstream:
            candidates.append(upstream)
        for ref in ("origin/main", "origin/master", "main", "master"):
            if ref not in candidates and ref != current_branch:
                candidates.append(ref)
        for ref in candidates:
            if self._git(root, ["rev-parse", "--verify", "--quiet", ref]).strip():
                return ref
        return None

    def _collect_edited_paths(
        self, thread_id: str, root: str, *, turn_id: str | None = None
    ) -> list[str]:
        """Collect workspace-relative paths modified by edit tools in a thread or single turn."""
        edit_tools = {"apply_patch", "write_file", "edit_file", "create_file", "edit", "write"}
        events = self.store.events_since(thread_id, 0)
        root_path = Path(root).resolve()
        paths: list[str] = []
        seen: set[str] = set()

        def _add_path(raw: Any) -> None:
            if not isinstance(raw, str) or not raw.strip():
                return
            cleaned = raw.strip().replace("\\", "/")
            try:
                resolved = Path(cleaned)
                if resolved.is_absolute():
                    cleaned = resolved.resolve().relative_to(root_path).as_posix()
                else:
                    cleaned = cleaned.lstrip("./")
            except ValueError:
                return
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                paths.append(cleaned)

        for ev in events:
            if ev.get("event") != "item.completed":
                continue
            payload = ev.get("payload")
            if not isinstance(payload, dict) or payload.get("kind") != "tool_call":
                continue
            if turn_id and str(payload.get("turn_id") or "") != turn_id:
                continue
            tname = str(payload.get("tool_name") or "").lower()
            res = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            args = payload.get("args") or payload.get("arguments") or {}
            is_edit = bool(res.get("is_edit")) or tname in edit_tools
            if not is_edit:
                continue
            for fp in res.get("file_paths") or ():
                _add_path(fp)
            if isinstance(args, dict):
                for key in ("path", "file_path", "filepath", "file", "target"):
                    _add_path(args.get(key))
        return paths

    def _find_turn_checkpoint_range(
        self, thread_id: str, turn_id: str
    ) -> tuple[str | None, str | None]:
        """Return ``(start_checkpoint_ref, next_turn_checkpoint_ref)`` for ``turn_id``."""
        turns = self.store.list_turns(thread_id) if hasattr(self.store, "list_turns") else []
        for idx, t in enumerate(turns):
            if str(t.get("turn_id") or "") == turn_id:
                start_ref = str(t.get("checkpoint_ref") or "").strip() or None
                end_ref: str | None = None
                for nxt in turns[idx + 1 :]:
                    cand = str(nxt.get("checkpoint_ref") or "").strip()
                    if cand:
                        end_ref = cand
                        break
                return start_ref, end_ref
        turn = self.store.get_turn(turn_id) if hasattr(self.store, "get_turn") else None
        if turn and turn.get("thread_id") == thread_id:
            return str(turn.get("checkpoint_ref") or "").strip() or None, None
        return None, None

    async def _rpc_git_diff(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if (
            getattr(st, "sandbox_backend", "local-os") != "local-os"
            and getattr(st, "sandbox_session", None) is None
        ):
            await self._ensure_thread_sandbox_session(st)
        if (
            st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        ):
            return await st.sandbox_session.git_diff(
                staged=bool(params.get("staged")),
                base_ref=params.get("base_ref"),
                target_ref=params.get("target_ref"),
                path=params.get("path"),
            )
        root = st.workspace_root
        if not (Path(root) / ".git").exists():
            return {"diff": "", "stats": {}, "truncated": False, "git": False}

        scope = str(params.get("scope") or "uncommitted").strip().lower()
        ignore_ws = bool(params.get("ignore_whitespace", False))
        branch = self._git(root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip() or None
        has_head = bool(self._git(root, ["rev-parse", "--verify", "--quiet", "HEAD"]).strip())
        base_branch = self._detect_base_branch(root, branch or "")

        path_filters: list[str] = []
        if params.get("path"):
            resolve_within(root, params["path"])
            path_filters.append(str(params["path"]))
        if isinstance(params.get("paths"), list):
            for raw_p in params["paths"]:
                if isinstance(raw_p, str) and raw_p.strip():
                    resolve_within(root, raw_p.strip())
                    if raw_p.strip() not in path_filters:
                        path_filters.append(raw_p.strip())

        args = ["diff", "--no-color"]
        if ignore_ws:
            args.append("-w")

        if params.get("base_ref") and params.get("target_ref"):
            args.append(f"{params['base_ref']}..{params['target_ref']}")
        elif params.get("staged"):
            args.append("--staged")
        elif scope == "branch":
            if base_branch:
                mb = (
                    self._git(root, ["merge-base", base_branch, "HEAD"]).strip() if has_head else ""
                )
                args.append(mb or base_branch)
            elif has_head:
                args.append("HEAD")
        elif scope == "agent_edits":
            agent_paths = path_filters or self._collect_edited_paths(st.thread_id, root)
            if not agent_paths:
                return {
                    "diff": "",
                    "stats": {"summary": ""},
                    "truncated": False,
                    "git": True,
                    "scope": scope,
                    "branch": branch,
                    "base_branch": base_branch,
                }
            if has_head:
                args.append("HEAD")
            path_filters = agent_paths
        elif scope == "turn":
            turn_id = str(params.get("turn_id") or "").strip()
            turn_paths = path_filters or (
                self._collect_edited_paths(st.thread_id, root, turn_id=turn_id) if turn_id else []
            )
            start_ref, end_ref = (
                self._find_turn_checkpoint_range(st.thread_id, turn_id) if turn_id else (None, None)
            )
            if (
                start_ref
                and self._git(root, ["rev-parse", "--verify", "--quiet", start_ref]).strip()
            ):
                if (
                    end_ref
                    and self._git(root, ["rev-parse", "--verify", "--quiet", end_ref]).strip()
                ):
                    args.extend([start_ref, end_ref])
                else:
                    args.append(start_ref)
            elif has_head:
                args.append("HEAD")
            if turn_paths:
                path_filters = turn_paths
            elif not start_ref:
                return {
                    "diff": "",
                    "stats": {"summary": ""},
                    "truncated": False,
                    "git": True,
                    "scope": scope,
                    "branch": branch,
                    "base_branch": base_branch,
                }
        else:
            # Default "uncommitted": staged index + working tree changes vs HEAD.
            if has_head:
                args.append("HEAD")

        if path_filters:
            args.append("--")
            args.extend(path_filters)

        diff = self._git(root, args)
        truncated = len(diff) > 500_000
        if truncated:
            diff = diff[:500_000]
        stat = self._git(root, ["diff", "--stat"])
        return {
            "diff": diff,
            "stats": {"summary": stat},
            "truncated": truncated,
            "git": True,
            "scope": scope,
            "branch": branch,
            "base_branch": base_branch,
        }

    async def _rpc_git_commit(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...sandbox.subproc import run_sync

        st = self._require_thread(params["thread_id"])
        message = str(params.get("message") or "").strip()
        if not message:
            raise invalid_params("commit message is required")
        root = st.workspace_root
        if not (Path(root) / ".git").exists():
            return {"ok": False, "error": "Not a git repository"}

        raw_paths = params.get("paths")
        stage_all = bool(params.get("stage_all", True))

        def _do_commit() -> dict[str, Any]:
            try:
                if isinstance(raw_paths, list) and raw_paths:
                    safe_paths: list[str] = []
                    for rp in raw_paths:
                        if isinstance(rp, str) and rp.strip():
                            resolve_within(root, rp.strip())
                            safe_paths.append(rp.strip())
                    if safe_paths:
                        run_sync(
                            ["git", "-C", root, "add", "--", *safe_paths], cwd=root, timeout=30
                        )
                elif stage_all:
                    run_sync(["git", "-C", root, "add", "-A"], cwd=root, timeout=30)
                proc = run_sync(
                    ["git", "-C", root, "commit", "-m", message],
                    cwd=root,
                    timeout=30,
                )
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "git commit failed").strip()
                    return {"ok": False, "error": err}
                sha = self._git(root, ["rev-parse", "--short", "HEAD"]).strip()
                return {
                    "ok": True,
                    "commit_sha": sha,
                    "summary": (proc.stdout or "").strip(),
                }
            except (OSError, subprocess.SubprocessError) as exc:
                return {"ok": False, "error": str(exc)}

        return await asyncio.to_thread(_do_commit)

    # ------------------------------------------------------------------
    # §6 archive.get
    # ------------------------------------------------------------------
    async def _rpc_archive_get(self, params: dict[str, Any]) -> dict[str, Any]:
        self._require_thread(params["thread_id"])
        thread_id = params["thread_id"]
        step_ids = list(params.get("step_ids") or [])
        steps = self.archive.get_steps(
            thread_id,
            step_ids,
            offset=int(params.get("offset", 0)),
            limit_bytes=params.get("limit_bytes"),
        )
        return {"steps": steps}

    # ------------------------------------------------------------------
    # §6 turn.rollback_preview & turn.rollback
    # ------------------------------------------------------------------
    def _diff_checkpoint_worktree(
        self, root: str, checkpoint_ref: str
    ) -> tuple[str | None, list[dict[str, str]]]:
        """Compare a checkpoint ref's tree against the current full working tree."""
        from ...sandbox.local_session import diff_git_checkpoint

        return diff_git_checkpoint(root, checkpoint_ref)

    def _collect_turn_added_path_filter(
        self, thread_id: str, target_turn: dict[str, Any]
    ) -> set[str] | None:
        """Return tracked file paths for pure file-tool turns so unrelated untracked files survive.

        Returns ``None`` (remove all newly added paths relative to the checkpoint)
        when an opaque command (such as ``shell``) ran during the rolled-back turns
        or when no tool events were recorded (e.g., manual/synthetic checkpoints).
        """
        seq_start = max(0, int(target_turn.get("seq_start") or 0) - 1)
        events = self.store.events_since(thread_id, seq_start)
        read_only_tools = {
            "read_file",
            "grep",
            "glob",
            "archive",
            "read_conversation",
            "search_marketplace",
            "update_plan",
            "enter_plan_mode",
            "exit_plan_mode",
            "ask_user_question",
        }
        tracked_edit_tools = {"apply_patch", "write_file", "edit_file"}

        tracked_paths: set[str] = set()
        saw_tool_call = False
        saw_opaque_mutator = False

        for ev in events:
            if ev.get("event") != "item.completed":
                continue
            payload = ev.get("payload")
            if not isinstance(payload, dict) or payload.get("kind") != "tool_call":
                continue
            saw_tool_call = True
            tname = str(payload.get("tool_name") or "")
            res = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            args = payload.get("args") or payload.get("arguments") or {}
            for fp in res.get("file_paths") or ():
                if isinstance(fp, str) and fp.strip():
                    tracked_paths.add(fp.strip().replace("\\", "/").lstrip("./"))
            if tname in tracked_edit_tools and isinstance(args, dict):
                raw_path = args.get("path")
                if isinstance(raw_path, str) and raw_path.strip():
                    tracked_paths.add(raw_path.strip().replace("\\", "/").lstrip("./"))
            if tname not in read_only_tools and tname not in tracked_edit_tools:
                saw_opaque_mutator = True

        if saw_tool_call and not saw_opaque_mutator:
            return tracked_paths
        return None

    def _get_rollback_lock(self, thread_id: str) -> asyncio.Lock:
        locks = getattr(self, "_rollback_locks", None)
        if not isinstance(locks, dict):
            locks = {}
            self._rollback_locks = locks
        lock = locks.get(thread_id)
        if lock is None:
            lock = asyncio.Lock()
            locks[thread_id] = lock
        return lock

    async def _rpc_turn_rollback_preview(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        target_turn = params["target_turn_id"]
        turn = self.store.get_turn(target_turn)
        if turn is None:
            raise RpcError(CHECKPOINT_NOT_FOUND, f"unknown turn: {target_turn}")
        if turn.get("thread_id") != st.thread_id:
            raise invalid_params(
                f"turn {target_turn} does not belong to thread {st.thread_id}",
                {"thread_id": st.thread_id, "target_turn_id": target_turn},
            )
        checkpoint = str(turn.get("checkpoint_ref") or "")
        prompt_text = str(turn.get("prompt") or "")
        if (
            st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        ):
            return {
                "target_turn_id": target_turn,
                "has_checkpoint": bool(checkpoint),
                "has_file_changes": bool(checkpoint),
                "changed_files": [],
                "prompt": prompt_text,
            }
        ckpt_tree, changed = await asyncio.to_thread(
            self._diff_checkpoint_worktree, st.workspace_root, checkpoint
        )
        return {
            "target_turn_id": target_turn,
            "has_checkpoint": ckpt_tree is not None,
            "has_file_changes": len(changed) > 0,
            "changed_files": changed,
            "prompt": prompt_text,
        }

    async def _rpc_turn_rollback(self, params: dict[str, Any]) -> dict[str, Any]:
        from tobi_core.compact.engine import CompactContextEngine

        st = self._require_thread(params["thread_id"])
        if (
            getattr(st, "sandbox_backend", "local-os") != "local-os"
            and getattr(st, "sandbox_session", None) is None
        ):
            await self._ensure_thread_sandbox_session(st)
        target_turn = params["target_turn_id"]
        turn = self.store.get_turn(target_turn)
        if turn is None:
            raise RpcError(CHECKPOINT_NOT_FOUND, f"unknown turn: {target_turn}")
        if turn.get("thread_id") != st.thread_id:
            raise invalid_params(
                f"turn {target_turn} does not belong to thread {st.thread_id}",
                {"thread_id": st.thread_id, "target_turn_id": target_turn},
            )

        rollback_lock = self._get_rollback_lock(st.thread_id)
        async with rollback_lock:
            turn = self.store.get_turn(target_turn)
            if turn is None or turn.get("thread_id") != st.thread_id:
                raise RpcError(CHECKPOINT_NOT_FOUND, f"unknown turn: {target_turn}")
            if turn.get("status") == "rolled_back":
                raise RpcError(CHECKPOINT_NOT_FOUND, f"turn already rolled back: {target_turn}")

            is_cancelling = getattr(self, "_is_thread_cancelling", None)
            if callable(is_cancelling) and is_cancelling(st.thread_id):
                raise RpcError(
                    TURN_ALREADY_RUNNING,
                    "Cannot rollback thread while turn cancellation cleanup is in progress",
                )

            if st.active_turn_id is not None:
                if str(st.active_turn_id).startswith("__"):
                    raise RpcError(
                        TURN_ALREADY_RUNNING,
                        "Cannot rollback thread while another lifecycle operation is in progress",
                    )
                await self._rpc_turn_cancel({"thread_id": st.thread_id})

            if st.active_turn_id is not None or (
                callable(is_cancelling) and is_cancelling(st.thread_id)
            ):
                raise RpcError(
                    TURN_ALREADY_RUNNING,
                    "A turn started or is cancelling concurrently while preparing rollback",
                )

            rollback_sentinel = f"__rollback__:{target_turn}"
            st.active_turn_id = rollback_sentinel
            try:
                checkpoint = str(turn.get("checkpoint_ref") or "")
                prompt_text = str(turn.get("prompt") or "")
                restore = bool(params.get("restore_workspace", False))
                if restore:
                    if (
                        st.sandbox_session is not None
                        and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
                    ):
                        if not checkpoint:
                            raise RpcError(CHECKPOINT_NOT_FOUND, "no checkpoint ref")
                        restored = await st.sandbox_session.checkpoint_restore(checkpoint)
                        if not restored:
                            raise RpcError(
                                CHECKPOINT_NOT_FOUND,
                                f"checkpoint restore failed: {checkpoint}",
                            )
                    else:
                        from ...sandbox.local_session import restore_git_checkpoint

                        allowed_remove = self._collect_turn_added_path_filter(st.thread_id, turn)
                        await asyncio.to_thread(
                            restore_git_checkpoint,
                            st.workspace_root,
                            checkpoint,
                            allowed_remove_paths=allowed_remove,
                        )

                # Mark rolled-back turns in SQLite so fork/reload never resurrect them.
                self.store.mark_turns_rolled_back(st.thread_id, target_turn)

                seq = self._emit(
                    st.thread_id,
                    "thread.rolled_back",
                    {
                        "thread_id": st.thread_id,
                        "target_turn_id": target_turn,
                        "restore_workspace": restore,
                        "restored_prompt": prompt_text,
                    },
                )
                # Rewind in-memory LLM ContextEngine ledger from append-only events so future turns
                # never see the rolled-back messages/tool results, while preserving monotonic
                # horizon_step, committed folded prefix blocks, and ArchiveStore step numbering.
                prev_engine = st.engine
                prev_horizon = prev_engine.horizon_step
                prev_turn_index = st.turn_index
                prev_compaction_totals = dict(prev_engine.compaction_totals)
                prev_folded = {
                    (s.start_step, s.end_step): s.model_copy(deep=True)
                    for s in prev_engine.segments()
                    if s.folded
                }

                fresh_engine = CompactContextEngine(
                    config=prev_engine.config,
                    cost_model=st.cost_model,
                    summarize_fn=prev_engine.summarize_fn,
                )
                events = self.store.events_since(st.thread_id, 0)
                turns = self.store.list_turns(st.thread_id)
                replayed_max_step = self._replay_events_into_engine(fresh_engine, events, turns)

                if prev_folded:
                    for seg in fresh_engine._segments:
                        prev_seg = prev_folded.get((seg.start_step, seg.end_step))
                        if prev_seg is not None:
                            seg.folded = True
                            seg.summary = prev_seg.summary
                            seg.summary_tokens = prev_seg.summary_tokens
                            seg.pinned = prev_seg.pinned
                fresh_engine.compaction_totals = prev_compaction_totals
                fresh_engine._horizon_step = max(prev_horizon, fresh_engine.horizon_step)
                fresh_engine._rendered_cache = None
                fresh_engine._rendered_steps = None

                st.turn_index = max(prev_turn_index, replayed_max_step)
                st.engine = fresh_engine

                for pf in list(st.pending_plan_futures.values()):
                    if not pf.done():
                        pf.cancel()
                st.pending_plan_futures.clear()
                st.pending_plan_approval = None
                for qf in list(st.pending_question_futures.values()):
                    if not qf.done():
                        qf.cancel()
                st.pending_question_futures.clear()
                st.pending_question = None
                for sf in list(st.pending_secret_prompt_futures.values()):
                    if not sf.done():
                        sf.cancel()
                st.pending_secret_prompt_futures.clear()
                st.pending_secret_prompt = None
                st.pending_thread_reload = None
                st.plan_steps = []
                st.plan_goal = ""
                self.store.update_thread(st.thread_id, horizon_step=st.engine.horizon_step)
                return {
                    "rolled_back": True,
                    "target_turn_id": target_turn,
                    "restore_workspace": restore,
                    "restored_prompt": prompt_text,
                    "seq_id": seq,
                }
            finally:
                if st.active_turn_id == rollback_sentinel:
                    st.active_turn_id = None

    # ------------------------------------------------------------------
    # §7.5 terminal.* (Interactive ConPTY / POSIX PTY sessions)
    # ------------------------------------------------------------------
    async def _rpc_terminal_create(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...sandbox.pty_terminal import list_interactive_shells

        cwd = str(params.get("cwd") or "").strip()
        tid = params.get("thread_id")
        st = self._require_thread(str(tid)) if tid else None
        if st is not None:
            if st.sandbox_policy == "read-only":
                raise RpcError(
                    PLUGIN_PERMISSION_DENIED,
                    "terminal.create is disabled when thread sandbox_policy is 'read-only'",
                    {"thread_id": st.thread_id, "sandbox_policy": st.sandbox_policy},
                )
            if not cwd:
                cwd = st.workspace_root
            allowed_roots = [
                Path(st.workspace_root).resolve(),
                *(Path(r).resolve() for r in (st.additional_roots or ()) if str(r or "").strip()),
            ]
            try:
                requested_path = Path(cwd).resolve()
            except OSError as exc:
                raise invalid_params(f"invalid cwd: {exc}") from exc
            if not any(requested_path.is_relative_to(ar) for ar in allowed_roots):
                raise invalid_params("cwd is outside authorized workspace roots")
            cwd = str(requested_path)
        else:
            authorized_roots = self._authorized_workspace_roots()
            if cwd:
                try:
                    requested_path = Path(cwd).resolve()
                except OSError as exc:
                    raise invalid_params(f"invalid cwd: {exc}") from exc
                if not any(requested_path.is_relative_to(ar) for ar in authorized_roots):
                    raise invalid_params("cwd is outside authorized workspace roots")
                cwd = str(requested_path)
            else:
                cwd = str(self.default_workspace or "").strip()
                if not cwd:
                    raise invalid_params("thread_id or cwd is required")

        cols = int(params.get("cols") or 80)
        rows = int(params.get("rows") or 24)
        requested_shell = params.get("shell")
        requested_str = str(requested_shell).strip() if isinstance(requested_shell, str) else None

        # Route interactive terminal to proxied cloud sandbox PTY when supported.
        if tid:
            try:
                st = self._require_thread(str(tid))
            except Exception:  # noqa: BLE001
                st = None
            if (
                st is not None
                and getattr(st, "sandbox_backend", "local-os") != "local-os"
                and getattr(st, "sandbox_session", None) is None
            ):
                await self._ensure_thread_sandbox_session(st)
            sb_session = getattr(st, "sandbox_session", None) if st is not None else None
            if sb_session is not None and getattr(sb_session, "supports_pty", False):
                pty_info = await sb_session.pty_open(
                    cols=cols,
                    rows=rows,
                    cwd=getattr(sb_session, "workspace_handle", None) or None,
                    shell=requested_str or None,
                    env={"TERM": "xterm-256color", "COLORTERM": "truecolor"},
                )
                pty_id = str(pty_info.get("pty_id") or "")
                if pty_id:
                    term_id = f"sbxpty_{pty_id}"
                    self._proxied_terminals[term_id] = {
                        "terminal_id": term_id,
                        "pty_id": pty_id,
                        "session": sb_session,
                        "session_id": getattr(sb_session, "session_id", ""),
                        "thread_id": str(tid),
                        "sandbox_backend": getattr(sb_session, "backend_id", "sandbox"),
                        "shell": str(
                            pty_info.get("shell") or getattr(sb_session, "backend_id", "sandbox")
                        ),
                        "cwd": str(
                            pty_info.get("cwd")
                            or getattr(sb_session, "workspace_handle", None)
                            or ""
                        ),
                        "cols": int(pty_info.get("cols") or cols),
                        "rows": int(pty_info.get("rows") or rows),
                    }
                    return {
                        "terminal_id": term_id,
                        "shell": self._proxied_terminals[term_id]["shell"],
                        "cwd": self._proxied_terminals[term_id]["cwd"],
                        "cols": self._proxied_terminals[term_id]["cols"],
                        "rows": self._proxied_terminals[term_id]["rows"],
                        "sandbox_backend": self._proxied_terminals[term_id]["sandbox_backend"],
                        "available_shells": list_interactive_shells(),
                    }

        user_pref: str | None = None
        custom_path: str | None = None
        if not requested_str:
            cfg = self._read_config("effective")
            raw_pref = cfg.get("shell.preferred")
            raw_custom = cfg.get("shell.custom")
            shell_tbl = cfg.get("shell")
            if isinstance(shell_tbl, dict):
                raw_pref = raw_pref or shell_tbl.get("preferred")
                raw_custom = raw_custom or shell_tbl.get("custom")
            user_pref = str(raw_pref).strip() if isinstance(raw_pref, str) else None
            custom_path = str(raw_custom).strip() if isinstance(raw_custom, str) else None

        try:
            info = self.terminals.create(
                cwd=cwd,
                cols=cols,
                rows=rows,
                requested_shell=requested_str or None,
                user_pref=user_pref,
                custom_path=custom_path,
            )
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        info["available_shells"] = list_interactive_shells()
        return info

    async def _rpc_terminal_write(self, params: dict[str, Any]) -> dict[str, Any]:
        term_id = str(params.get("terminal_id") or "").strip()
        data = params.get("data")
        if not term_id or not isinstance(data, str):
            raise invalid_params("terminal_id and data (string) are required")
        proxied = self._proxied_terminals.get(term_id)
        if proxied is not None:
            await proxied["session"].pty_write(proxied["pty_id"], data)
            return {"ok": True}
        try:
            self.terminals.write(term_id, data)
        except KeyError as exc:
            raise invalid_params(str(exc)) from exc
        return {"ok": True}

    async def _rpc_terminal_resize(self, params: dict[str, Any]) -> dict[str, Any]:
        term_id = str(params.get("terminal_id") or "").strip()
        if not term_id:
            raise invalid_params("terminal_id is required")
        cols = int(params.get("cols") or 80)
        rows = int(params.get("rows") or 24)
        proxied = self._proxied_terminals.get(term_id)
        if proxied is not None:
            await proxied["session"].pty_resize(proxied["pty_id"], cols, rows)
            proxied["cols"] = cols
            proxied["rows"] = rows
            return {"ok": True}
        try:
            self.terminals.resize(term_id, cols, rows)
        except KeyError as exc:
            raise invalid_params(str(exc)) from exc
        return {"ok": True}

    async def _rpc_terminal_close(self, params: dict[str, Any]) -> dict[str, Any]:
        term_id = str(params.get("terminal_id") or "").strip()
        if not term_id:
            raise invalid_params("terminal_id is required")
        proxied = self._proxied_terminals.pop(term_id, None)
        if proxied is not None:
            try:
                await proxied["session"].pty_close(proxied["pty_id"])
            except Exception:  # noqa: BLE001
                pass
            return {"ok": True}
        self.terminals.close(term_id)
        return {"ok": True}

    async def _rpc_terminal_list(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...sandbox.pty_terminal import list_interactive_shells

        proxied_list = [
            {
                "terminal_id": entry["terminal_id"],
                "shell": entry["shell"],
                "cwd": entry["cwd"],
                "cols": entry["cols"],
                "rows": entry["rows"],
                "sandbox_backend": entry["sandbox_backend"],
            }
            for entry in self._proxied_terminals.values()
        ]
        return {
            "terminals": [*self.terminals.list_sessions(), *proxied_list],
            "available_shells": list_interactive_shells(),
        }

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _git(self, root: str, args: list[str]) -> str:
        from ...sandbox.subproc import run_sync

        try:
            out = run_sync(["git", "-C", root, *args], cwd=root, timeout=30)
            return out.stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def _list_checkpoints(self, root: str) -> list[str]:
        out = self._git(root, ["for-each-ref", "--format=%(refname)", "refs/tobi/checkpoints/"])
        return [line for line in out.splitlines() if line.strip()]
