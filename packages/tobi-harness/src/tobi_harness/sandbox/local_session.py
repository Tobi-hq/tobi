"""Local OS Sandbox session and backend."""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import hashlib
import inspect
import os
import shutil
import subprocess
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from tobi_core.seams import SandboxBackend as SandboxBackendProto
from tobi_core.seams import SandboxSession as SandboxSessionProto
from tobi_core.types import (
    SandboxBackendInfo,
    SandboxCapabilities,
    SandboxFsMode,
    SandboxPolicy,
    SandboxSessionState,
    SandboxSessionStatus,
)

from .. import errors as _errors
from ..errors import CHECKPOINT_NOT_FOUND, INVALID_PARAMS, RpcError
from ..tools.core import (
    MAX_GREP_MATCHES,
    MAX_READ_BYTES,
    resolve_within,
)
from ..tools.core import (
    apply_patch as core_apply_patch,
)
from ..tools.core import (
    glob as core_glob,
)
from ..tools.core import (
    grep as core_grep,
)
from .launcher import SandboxLauncher
from .os_sandbox import OsSandboxStatus, detect_os_sandbox
from .subproc import run_sync

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)
PLUGIN_HOST_UNAVAILABLE = getattr(_errors, "PLUGIN_HOST_UNAVAILABLE", -32013)
SANDBOX_BACKEND_NOT_FOUND = getattr(_errors, "SANDBOX_BACKEND_NOT_FOUND", -32014)


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _glob_match(rel_path: str, pattern: str) -> bool:
    """Match a POSIX relative path against a glob pattern supporting ``**``."""
    norm_path = rel_path.lstrip("./")
    norm_pat = pattern.lstrip("./")
    if fnmatch.fnmatch(norm_path, norm_pat):
        return True
    try:
        if PurePosixPath(norm_path).match(norm_pat):
            return True
    except ValueError:
        pass
    if "**/" in norm_pat:
        tail = norm_pat.split("**/", 1)[1]
        if fnmatch.fnmatch(norm_path, tail) or fnmatch.fnmatch(PurePosixPath(norm_path).name, tail):
            return True
    return False


# ---------------------------------------------------------------------------
# Local OS Sandbox (host_shared)
# ---------------------------------------------------------------------------


_CHECKOUT_BATCH_SIZE = 100


def _run_git_cmd(
    root: str,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str] | None:
    """Run a Git command safely via ``subproc.run_sync``."""
    try:
        return run_sync(
            ["git", "-C", root, *args],
            cwd=root,
            env=env,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def resolve_git_dir(root: str | Path) -> Path | None:
    """Resolve the real Git directory for standard repos and Git worktrees.

    In a Git worktree, ``<root>/.git`` is a file pointing to
    ``<common-git-dir>/worktrees/<name>`` rather than a directory, so callers
    must resolve via ``git rev-parse --git-dir`` before placing temporary index
    files inside it.
    """
    root_path = Path(root)
    if not (root_path / ".git").exists():
        return None
    res = _run_git_cmd(str(root_path), ["rev-parse", "--git-dir"], timeout=5.0)
    if res is None or res.returncode != 0:
        return None
    raw = res.stdout.strip()
    if not raw:
        return None
    git_dir = Path(raw)
    if not git_dir.is_absolute():
        git_dir = (root_path / git_dir).resolve()
    return git_dir if git_dir.is_dir() else None


def _write_worktree_tree(root: str, git_dir: Path, *, tag: str) -> str:
    """Snapshot staged + unstaged + untracked files via a throwaway ``GIT_INDEX_FILE``."""
    temp_idx = git_dir / f"tobi-{tag}-{uuid.uuid4().hex[:10]}.index"
    real_index = git_dir / "index"
    seeded = False
    try:
        if real_index.is_file():
            try:
                # Seed from the real index so Git reuses its stat cache instead of
                # re-hashing every tracked file on each turn, while copy2 preserves
                # the original index mtime so Git's racy-git check stays intact.
                shutil.copy2(real_index, temp_idx)
                seeded = True
            except OSError:
                seeded = False
        env = {**os.environ, "GIT_INDEX_FILE": str(temp_idx)}
        add = _run_git_cmd(root, ["add", "-A"], env=env, timeout=30.0)
        if seeded and (add is None or add.returncode != 0):
            try:
                temp_idx.unlink(missing_ok=True)
            except OSError:
                pass
            add = _run_git_cmd(root, ["add", "-A"], env=env, timeout=30.0)
        if add is None or add.returncode != 0:
            return ""
        wt = _run_git_cmd(root, ["write-tree"], env=env, timeout=10.0)
        if wt is None or wt.returncode != 0:
            return ""
        return wt.stdout.strip()
    finally:
        try:
            temp_idx.unlink(missing_ok=True)
        except OSError:
            pass


def create_git_checkpoint(root: str, thread_id: str, turn_id: str) -> str:
    """Capture a lightweight Git tree ref of the full working tree without touching HEAD/index."""
    git_dir = resolve_git_dir(root)
    if git_dir is None:
        return ""
    tree = _write_worktree_tree(root, git_dir, tag=f"ckpt-{turn_id}")
    if not tree:
        return ""
    ref = f"refs/tobi/checkpoints/{thread_id}/{turn_id}"
    upd = _run_git_cmd(root, ["update-ref", ref, tree], timeout=10.0)
    if upd is None or upd.returncode != 0:
        return ""
    return ref


def diff_git_checkpoint(root: str, checkpoint_ref: str) -> tuple[str | None, list[dict[str, str]]]:
    """Compare a checkpoint ref's tree against the current full working tree."""
    if not checkpoint_ref:
        return None, []
    git_dir = resolve_git_dir(root)
    if git_dir is None:
        return None, []
    rev = _run_git_cmd(root, ["rev-parse", "--verify", f"{checkpoint_ref}^{{tree}}"], timeout=10.0)
    if rev is None or rev.returncode != 0:
        return None, []
    ckpt_tree = rev.stdout.strip()
    if not ckpt_tree:
        return None, []

    cur_tree = _write_worktree_tree(root, git_dir, tag="diff")
    if not cur_tree or cur_tree == ckpt_tree:
        return ckpt_tree, []

    dt = _run_git_cmd(
        root,
        ["diff-tree", "-r", "--name-status", "--no-renames", "-z", ckpt_tree, cur_tree],
        timeout=15.0,
    )
    if dt is None or dt.returncode != 0:
        return ckpt_tree, []
    parts = dt.stdout.split("\0")
    changed: list[dict[str, str]] = []
    i = 0
    while i + 1 < len(parts):
        st_code = parts[i].strip()
        fpath = parts[i + 1]
        i += 2
        if st_code and fpath:
            changed.append({"status": st_code[:1], "path": fpath})
    return ckpt_tree, changed


def restore_git_checkpoint(
    root: str,
    checkpoint_ref: str,
    *,
    allowed_remove_paths: set[str] | None = None,
) -> bool:
    """Restore changed files from ``checkpoint_ref`` without clobbering the user's real Git index.

    Uses a throwaway ``GIT_INDEX_FILE`` populated via ``git read-tree <ckpt_tree>``
    and restores only modified/deleted/type-changed paths via ``git checkout-index -f``.
    Pre-existing staged, unstaged, and untracked files keep their exact Git index
    states. When ``allowed_remove_paths`` is provided, only newly added files in
    that set are deleted so unrelated user untracked files remain untouched.
    """
    git_dir = resolve_git_dir(root)
    if not checkpoint_ref or git_dir is None:
        raise RpcError(CHECKPOINT_NOT_FOUND, "no checkpoint ref or not a git repo")

    ckpt_tree, changed = diff_git_checkpoint(root, checkpoint_ref)
    if ckpt_tree is None:
        raise RpcError(CHECKPOINT_NOT_FOUND, f"checkpoint ref not found: {checkpoint_ref}")
    if not changed:
        return True

    ws_root = Path(root).resolve()
    restore_paths = [
        str(item["path"]) for item in changed if item.get("status") != "A" and item.get("path")
    ]
    typechange_paths = {
        str(item["path"]) for item in changed if item.get("status") == "T" and item.get("path")
    }

    if restore_paths:
        temp_idx = git_dir / f"tobi-restore-{uuid.uuid4().hex[:10]}.index"
        env = {**os.environ, "GIT_INDEX_FILE": str(temp_idx)}
        try:
            rt = _run_git_cmd(root, ["read-tree", ckpt_tree], env=env, timeout=20.0)
            if rt is None or rt.returncode != 0:
                raise RpcError(
                    CHECKPOINT_NOT_FOUND,
                    f"git read-tree failed: {(rt.stderr if rt else 'git spawn failed')[:200]}",
                )
            for rel in typechange_paths:
                try:
                    target = (ws_root / rel).resolve()
                    if target.is_relative_to(ws_root) and target != ws_root:
                        if target.is_symlink() or target.is_file():
                            target.unlink()
                        elif target.is_dir():
                            shutil.rmtree(target)
                except OSError:
                    pass
            for start in range(0, len(restore_paths), _CHECKOUT_BATCH_SIZE):
                batch = restore_paths[start : start + _CHECKOUT_BATCH_SIZE]
                co = _run_git_cmd(
                    root,
                    ["checkout-index", "-f", "--", *batch],
                    env=env,
                    timeout=20.0,
                )
                if co is None or co.returncode != 0:
                    raise RpcError(
                        CHECKPOINT_NOT_FOUND,
                        f"git checkout-index failed: "
                        f"{(co.stderr if co else 'git spawn failed')[:200]}",
                    )
        finally:
            try:
                temp_idx.unlink(missing_ok=True)
            except OSError:
                pass

    norm_allowed = (
        {p.replace("\\", "/").lstrip("./") for p in allowed_remove_paths}
        if allowed_remove_paths is not None
        else None
    )
    for item in changed:
        if item.get("status") != "A":
            continue
        rel = str(item.get("path") or "").replace("\\", "/").lstrip("./")
        if not rel or rel.startswith(".tobi/") or rel == ".tobi":
            continue
        if norm_allowed is not None and rel not in norm_allowed:
            continue
        try:
            p = (ws_root / rel).resolve()
            if p.is_relative_to(ws_root) and (p.is_file() or p.is_symlink()):
                p.unlink()
                parent = p.parent
                while parent != ws_root and parent.is_dir():
                    try:
                        next(parent.iterdir())
                        break
                    except StopIteration:
                        parent.rmdir()
                        parent = parent.parent
        except OSError:
            pass
    return True


class LocalOsSandboxSession(SandboxSessionProto):
    """``host_shared`` sandbox session backed by local OS tools & Git checkpoints."""

    def __init__(
        self,
        *,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy = "workspace-write",
        backend_id: str = "local-os",
        session_id: str | None = None,
        user_shell_pref: str | None = None,
        isolate_network: bool = False,
    ) -> None:
        self.session_id = session_id or _uid("sbx")
        self.backend_id = backend_id
        self.thread_id = thread_id
        self.workspace_root = str(Path(workspace_root).resolve())
        self.policy: SandboxPolicy = policy
        self.fs_mode: SandboxFsMode = "host_shared"
        self.kind = "local_os"
        self._state: SandboxSessionState = "ready"
        self._launcher = SandboxLauncher(
            workspace_root=self.workspace_root,
            policy=policy,
            user_shell_pref=user_shell_pref,
            isolate_network=isolate_network,
        )

    # -- backward-compatible SandboxLauncher helpers ----------------------
    def sandbox_status(self) -> OsSandboxStatus:
        return self._launcher.sandbox_status()

    @property
    def os_enforced(self) -> bool:
        return self._launcher.os_enforced

    def command_allowed(self, command: str) -> tuple[bool, str]:
        return self._launcher.command_allowed(command)

    async def run(
        self,
        argv: list[str] | str,
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        command: str | None = None,
        env: dict[str, str] | None = None,
        on_chunk: Any = None,
    ) -> dict[str, Any]:
        return await self._launcher.run(
            argv,
            cwd=cwd,
            timeout=timeout,
            command=command,
            env=env,
            on_chunk=on_chunk,
        )

    # -- lifecycle --------------------------------------------------------
    async def status(self) -> SandboxSessionStatus:
        enf = self._launcher.sandbox_status().to_dict()
        return SandboxSessionStatus(
            session_id=self.session_id,
            backend_id=self.backend_id,
            thread_id=self.thread_id,
            state=self._state,
            kind="local_os",
            fs_mode=self.fs_mode,
            workspace_root=self.workspace_root,
            policy=self.policy,
            health={
                "active_procs": len(self._launcher._procs),
                "sandbox_enforcement": enf,
                "os_enforced": enf["enforced"],
                "isolation_level": enf["isolation_level"],
                "sandbox_backend": enf["backend"],
            },
        )

    async def suspend(self) -> SandboxSessionStatus:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
            {"backend_id": self.backend_id},
        )

    async def resume(self) -> SandboxSessionStatus:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support suspend/resume",
            {"backend_id": self.backend_id},
        )

    async def destroy(self) -> None:
        await self._launcher.cleanup()
        self._state = "destroyed"

    async def health(self) -> dict[str, Any]:
        enf = self._launcher.sandbox_status().to_dict()
        return {
            "ok": self._state == "ready",
            "state": self._state,
            "active_procs": len(self._launcher._procs),
            "sandbox_enforcement": enf,
            "os_enforced": enf["enforced"],
            "isolation_level": enf["isolation_level"],
            "sandbox_backend": enf["backend"],
        }

    # -- execution --------------------------------------------------------
    async def exec(
        self,
        command: str | list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_s: float | None = None,
        stream: bool = False,
        on_chunk: Any = None,
        exec_id: str | None = None,
    ) -> dict[str, Any]:
        if self._state == "destroyed":
            raise RpcError(INVALID_PARAMS, "Sandbox session has been destroyed")

        live_cb = None
        if stream and on_chunk is not None:

            async def _forward_chunk(stream_name: str, text_chunk: str) -> None:
                out = on_chunk(
                    {
                        "exec_id": exec_id,
                        "stream": stream_name,
                        "chunk": text_chunk,
                    }
                )
                if inspect.isawaitable(out):
                    await out

            live_cb = _forward_chunk

        return await self._launcher.run(
            command,
            cwd=cwd,
            timeout=timeout_s,
            env=env,
            on_chunk=live_cb,
        )

    async def cancel(self, exec_id: str | None = None) -> bool:
        await self._launcher.cleanup()
        return True

    async def cleanup(self) -> None:
        await self._launcher.cleanup()

    # -- filesystem (host_shared pure Python) -----------------------------
    def _ensure_writable(self) -> None:
        if self.policy == "read-only":
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                "read-only sandbox policy forbids filesystem writes",
                {"policy": self.policy},
            )

    async def fs_list(
        self, path: str = ".", *, include_hidden: bool = False, max_depth: int = 4
    ) -> dict[str, Any]:
        target = resolve_within(self.workspace_root, path)
        if not target.exists():
            return {"path": path, "entries": []}
        root = Path(self.workspace_root).resolve()
        if target == root:
            base_rel = ""
        else:
            try:
                base_rel = target.relative_to(root).as_posix()
            except ValueError:
                base_rel = target.as_posix()
        entries: list[dict[str, Any]] = []

        def _walk(cur_dir: str, rel_prefix: str, depth: int) -> None:
            try:
                with os.scandir(cur_dir) as it:
                    raw_entries = list(it)
            except OSError:
                return
            dirs: list[os.DirEntry[str]] = []
            files: list[os.DirEntry[str]] = []
            for ent in raw_entries:
                name = ent.name
                if not include_hidden and name.startswith("."):
                    continue
                try:
                    if ent.is_dir(follow_symlinks=False):
                        dirs.append(ent)
                    else:
                        files.append(ent)
                except OSError:
                    continue
            dirs.sort(key=lambda e: e.name)
            files.sort(key=lambda e: e.name)

            for d in dirs:
                rel_p = f"{rel_prefix}/{d.name}" if rel_prefix else d.name
                try:
                    mtime = d.stat(follow_symlinks=False).st_mtime
                except OSError:
                    mtime = 0.0
                entries.append(
                    {
                        "name": d.name,
                        "rel_path": rel_p,
                        "kind": "dir",
                        "size_bytes": 0,
                        "mtime": mtime,
                    }
                )
            for f in files:
                rel_p = f"{rel_prefix}/{f.name}" if rel_prefix else f.name
                try:
                    st = f.stat(follow_symlinks=False)
                    size, mtime = st.st_size, st.st_mtime
                except OSError:
                    size, mtime = 0, 0.0
                entries.append(
                    {
                        "name": f.name,
                        "rel_path": rel_p,
                        "kind": "file",
                        "size_bytes": size,
                        "mtime": mtime,
                    }
                )
            if depth < max_depth:
                for d in dirs:
                    rel_p = f"{rel_prefix}/{d.name}" if rel_prefix else d.name
                    _walk(d.path, rel_p, depth + 1)

        _walk(str(target), base_rel, 0)
        return {"path": path, "entries": entries}

    def _entry(self, root: Path, p: Path, kind: str) -> dict[str, Any]:
        try:
            st = p.stat()
            size = st.st_size if kind == "file" else 0
            mtime = st.st_mtime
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

    async def fs_stat(self, path: str) -> dict[str, Any]:
        target = resolve_within(self.workspace_root, path)
        if not target.exists():
            return {"path": path, "exists": False, "kind": None, "size_bytes": 0, "mtime": 0.0}
        kind = "dir" if target.is_dir() else "file"
        try:
            st = target.stat()
            size = st.st_size if kind == "file" else 0
            mtime = st.st_mtime
        except OSError:
            size, mtime = 0, 0.0
        return {
            "path": path,
            "exists": True,
            "kind": kind,
            "size_bytes": size,
            "mtime": mtime,
        }

    async def fs_read(
        self,
        path: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        max_bytes: int = MAX_READ_BYTES,
        encoding: str = "text",
    ) -> dict[str, Any]:
        target = resolve_within(self.workspace_root, path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "path": path, "error": f"not a file: {path}"}
        data = target.read_bytes()
        truncated = len(data) > max_bytes
        data = data[:max_bytes]
        if encoding == "binary":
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
            "ok": True,
            "path": path,
            "content": content,
            "total_lines": total_lines,
            "truncated": truncated,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    async def fs_write(
        self, path: str, content: str | bytes, *, encoding: str = "text"
    ) -> dict[str, Any]:
        self._ensure_writable()
        target = resolve_within(self.workspace_root, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            raw = content
        elif encoding == "binary":
            raw = base64.b64decode(content.encode("ascii"))
        else:
            raw = content.encode("utf-8")
        target.write_bytes(raw)
        rel = target.relative_to(Path(self.workspace_root).resolve()).as_posix()
        return {"ok": True, "path": rel, "bytes_written": len(raw)}

    async def fs_delete(self, path: str) -> dict[str, Any]:
        self._ensure_writable()
        target = resolve_within(self.workspace_root, path)
        if not target.exists():
            return {"ok": False, "path": path, "deleted": False, "error": f"not found: {path}"}
        if target.is_dir():
            return {
                "ok": False,
                "path": path,
                "deleted": False,
                "error": f"cannot delete directory via fs_delete: {path}",
            }
        target.unlink()
        rel = target.relative_to(Path(self.workspace_root).resolve()).as_posix()
        return {"ok": True, "path": rel, "deleted": True}

    async def fs_apply_patch(
        self, path: str, patch: str, *, encoding: str = "text"
    ) -> dict[str, Any]:
        self._ensure_writable()
        return core_apply_patch(self.workspace_root, path, patch, encoding=encoding).to_dict()

    async def fs_grep(
        self,
        pattern: str,
        *,
        path: str = ".",
        include: str | None = None,
        ignore_case: bool = False,
        max_matches: int = MAX_GREP_MATCHES,
        regex: bool = True,
    ) -> dict[str, Any]:
        return core_grep(
            self.workspace_root,
            pattern,
            path=path,
            include=include,
            ignore_case=ignore_case,
            max_matches=max_matches,
            regex=regex,
        ).to_dict()

    async def fs_glob(
        self, pattern: str, *, path: str = ".", max_results: int = 1000
    ) -> dict[str, Any]:
        return core_glob(self.workspace_root, pattern, path=path, max_results=max_results).to_dict()

    # -- git & checkpoints ------------------------------------------------
    def _run_git(
        self, args: list[str], *, env: dict[str, str] | None = None, timeout: float = 20.0
    ) -> subprocess.CompletedProcess[str] | None:
        try:
            return run_sync(
                ["git", "-C", self.workspace_root, *args],
                cwd=self.workspace_root,
                env=env,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    def _git_stdout(self, args: list[str]) -> str:
        proc = self._run_git(args)
        if proc is None or proc.returncode != 0:
            return ""
        return proc.stdout

    async def git_status(self) -> dict[str, Any]:
        if not (Path(self.workspace_root) / ".git").exists():
            return {
                "git": False,
                "branch": None,
                "head_sha": None,
                "staged": [],
                "unstaged": [],
                "untracked": [],
                "checkpoints": [],
            }
        porcelain = self._git_stdout(["status", "--porcelain=v2", "--branch", "-z"])
        branch: str | None = None
        head: str | None = None
        staged: list[str] = []
        unstaged: list[str] = []
        untracked: list[str] = []
        tokens = porcelain.split("\0")
        i = 0
        n_tok = len(tokens)
        while i < n_tok:
            tok = tokens[i]
            i += 1
            if not tok:
                continue
            if tok.startswith("# branch.oid "):
                oid = tok[13:].strip()
                head = None if (not oid or oid == "(initial)") else oid
            elif tok.startswith("# branch.head "):
                bname = tok[14:].strip()
                branch = "HEAD" if bname == "(detached)" else (bname or None)
            elif tok.startswith("? "):
                untracked.append(tok[2:])
            elif tok.startswith("1 "):
                parts = tok.split(" ", 8)
                if len(parts) >= 9:
                    xy, p = parts[1], parts[8]
                    if xy[0] != ".":
                        staged.append(p)
                    if xy[1] != ".":
                        unstaged.append(p)
            elif tok.startswith("2 "):
                parts = tok.split(" ", 9)
                if len(parts) >= 10:
                    xy, p = parts[1], parts[9]
                    if xy[0] != ".":
                        staged.append(p)
                    if xy[1] != ".":
                        unstaged.append(p)
                if i < n_tok:
                    i += 1  # skip origPath token emitted after NUL for renames/copies
            elif tok.startswith("u "):
                parts = tok.split(" ", 10)
                if len(parts) >= 11:
                    xy, p = parts[1], parts[10]
                    if xy[0] != ".":
                        staged.append(p)
                    if xy[1] != ".":
                        unstaged.append(p)
        ckpt_out = self._git_stdout(
            ["for-each-ref", "--format=%(refname)", "refs/tobi/checkpoints/"]
        )
        checkpoints = [ln for ln in ckpt_out.splitlines() if ln.strip()]
        return {
            "git": True,
            "branch": branch,
            "head_sha": head,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked,
            "checkpoints": checkpoints,
        }

    async def git_diff(
        self,
        *,
        staged: bool = False,
        base_ref: str | None = None,
        target_ref: str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        if not (Path(self.workspace_root) / ".git").exists():
            return {"diff": "", "stats": {}, "git": False}
        args = ["diff", "--no-color"]
        if staged:
            args.append("--staged")
        if base_ref and target_ref:
            args = ["diff", "--no-color", f"{base_ref}..{target_ref}"]
        if path:
            resolve_within(self.workspace_root, path)
            args += ["--", path]
        diff = self._git_stdout(args)
        truncated = len(diff) > 500_000
        if truncated:
            diff = diff[:500_000]
        stat = self._git_stdout(["diff", "--stat"])
        return {
            "diff": diff,
            "stats": {"summary": stat},
            "truncated": truncated,
            "git": True,
        }

    async def checkpoint_create(self, turn_id: str) -> str:
        """Create a non-destructive Git checkpoint ref off the event loop."""
        return await asyncio.to_thread(
            create_git_checkpoint, self.workspace_root, self.thread_id, turn_id
        )

    async def checkpoint_restore(
        self,
        checkpoint_id: str,
        *,
        allowed_remove_paths: set[str] | None = None,
    ) -> bool:
        """Restore modified/added files from ``checkpoint_id`` without mutating ``.git/index``."""
        return await asyncio.to_thread(
            restore_git_checkpoint,
            self.workspace_root,
            checkpoint_id,
            allowed_remove_paths=allowed_remove_paths,
        )

    async def port_list(self) -> list[dict[str, Any]]:
        return []

    async def port_forward(
        self,
        *,
        remote_port: int,
        local_port: int | None = None,
        protocol: str = "http",
        label: str = "",
        public_preview: bool = False,
    ) -> dict[str, Any]:
        del remote_port, local_port, protocol, label, public_preview
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support port forwarding",
            {"backend_id": self.backend_id},
        )

    async def port_unforward(self, forward_id: str) -> bool:
        del forward_id
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} does not support port forwarding",
            {"backend_id": self.backend_id},
        )

    async def sync_status(self) -> dict[str, Any]:
        from tobi_core.types import FileSyncStatus

        return FileSyncStatus(
            session_id=self.session_id,
            thread_id=self.thread_id,
            backend_id=self.backend_id,
            engine="native",
            state="idle",
            local_path=self.workspace_root,
        ).model_dump()

    async def sync_start(self, **_: Any) -> dict[str, Any]:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} shares the host workspace directly (no file sync needed)",
            {"backend_id": self.backend_id},
        )

    async def sync_stop(self, sync_id: str | None = None) -> bool:
        del sync_id
        return False

    async def sync_now(self, *_: Any, **__: Any) -> dict[str, Any]:
        raise RpcError(
            INVALID_PARAMS,
            f"Sandbox backend {self.backend_id!r} shares the host workspace directly (no file sync needed)",
            {"backend_id": self.backend_id},
        )


class LocalOsSandboxBackend(SandboxBackendProto):
    """Built-in ``local_os`` (``host_shared``) sandbox backend."""

    def __init__(
        self,
        *,
        backend_id: str = "local-os",
        name: str = "Local OS Sandbox",
        description: str = "Host-shared local OS execution with pure-Python tools and Git checkpoints.",
        user_shell_pref: str | None = None,
    ) -> None:
        self.backend_id = backend_id
        self.user_shell_pref = user_shell_pref
        os_status = detect_os_sandbox(policy="workspace-write")
        supports_net = os_status.enforced and os_status.backend in ("bwrap", "sandbox-exec")
        supports_ro_git = os_status.enforced and os_status.ro_git
        caps = SandboxCapabilities(
            supported_policies=["read-only", "workspace-write", "danger-full-access"],
            supports_network_isolation=supports_net,
            supports_ro_git=supports_ro_git,
            supports_native_checkpoint=False,
            supports_suspend_resume=False,
            supports_port_forward=False,
            supports_apply_patch=True,
            supports_grep=True,
            supports_glob=True,
            supports_streaming_exec=True,
        )
        self.info = SandboxBackendInfo(
            backend_id=backend_id,
            name=name,
            description=description,
            kind="local_os",
            fs_mode="host_shared",
            plugin_id=None,
            supported_policies=list(caps.supported_policies),
            supports_network_isolation=supports_net,
            supports_ro_git=supports_ro_git,
            supports_native_checkpoint=False,
            supports_suspend_resume=False,
            supports_port_forward=False,
            configured=True,
            capabilities=caps,
        )

    async def create_session(
        self,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy,
        config: dict[str, Any] | None = None,
    ) -> LocalOsSandboxSession:
        shell_pref = (config or {}).get("shell_pref") or self.user_shell_pref
        return LocalOsSandboxSession(
            thread_id=thread_id,
            workspace_root=workspace_root,
            policy=policy,
            backend_id=self.backend_id,
            user_shell_pref=shell_pref,
        )
