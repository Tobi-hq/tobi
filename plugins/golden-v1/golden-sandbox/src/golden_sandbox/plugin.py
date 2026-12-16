"""Frozen v1 Golden Conformance Proxied Sandbox Plugin.

Provides:
  * :class:`GoldenSandboxBackend` / :class:`GoldenSandboxSession` — full-featured
    ``proxied`` sandbox implementing ``exec``, ``cancel``, base + batch ``fs_*``
    (``apply_patch``, ``grep``, ``glob``), ``git_status``/``git_diff``, native
    ``checkpoint_create``/``checkpoint_restore``, and ``suspend``/``resume``.
  * :class:`GoldenMinimalSandboxBackend` / :class:`GoldenMinimalSandboxSession` —
    minimal ``proxied`` variant intentionally omitting ``fs_grep``, ``fs_glob``,
    ``fs_apply_patch``, native checkpoints, and ``suspend``/``resume`` to verify
    graceful automatic fallback in ``tobi-harness``.
"""

from __future__ import annotations

import asyncio
import difflib
import fnmatch
import re
import shlex
import time
import uuid
from pathlib import PurePosixPath

from tobi_plugin_sdk import (
    CheckpointRef,
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    GrepMatch,
    PatchResult,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
    SessionState,
)

DEFAULT_INITIAL_FILES: dict[str, bytes] = {
    "README.md": b"# Golden Sandbox\nIsolated proxied workspace.\n",
    "src/app.py": b"def greet(name: str) -> str:\n    return f'hello {name}'\n",
}


def _norm_path(path: str) -> str:
    clean = path.replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.strip("/")
    parts: list[str] = []
    for part in clean.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise PermissionError(f"Path escapes sandbox root: {path!r}")
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def _glob_match(rel_path: str, pattern: str) -> bool:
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


def _parse_multi_file_unified_diff(patch: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Parse standard unified diff text into ``[(rel_path, [(old, new), ...])]``."""
    lines = patch.replace("\r\n", "\n").splitlines()
    file_patches: list[tuple[str, list[tuple[str, str]]]] = []
    current_path: str | None = None
    hunks: list[tuple[str, str]] = []
    old_lines: list[str] = []
    new_lines: list[str] = []
    in_hunk = False

    def _flush_hunk() -> None:
        nonlocal old_lines, new_lines
        if old_lines or new_lines:
            hunks.append(("\n".join(old_lines), "\n".join(new_lines)))
        old_lines = []
        new_lines = []

    def _flush_file() -> None:
        nonlocal current_path, hunks, in_hunk
        _flush_hunk()
        if current_path is not None:
            file_patches.append((current_path, hunks))
        current_path = None
        hunks = []
        in_hunk = False

    for ln in lines:
        if ln.startswith("diff --git "):
            _flush_file()
            parts = ln.split()
            if len(parts) >= 4:
                current_path = _norm_path(parts[3].removeprefix("b/"))
            continue
        if ln.startswith("--- "):
            if in_hunk:
                _flush_file()
            raw = ln[4:].strip()
            if raw != "/dev/null" and current_path is None:
                current_path = _norm_path(raw.removeprefix("a/"))
            continue
        if ln.startswith("+++ "):
            raw = ln[4:].strip()
            if raw != "/dev/null":
                current_path = _norm_path(raw.removeprefix("b/"))
            continue
        if ln.startswith("@@"):
            _flush_hunk()
            in_hunk = True
            continue
        if ln.startswith("\\ No newline"):
            continue
        if in_hunk:
            if ln.startswith("+"):
                new_lines.append(ln[1:])
            elif ln.startswith("-"):
                old_lines.append(ln[1:])
            elif ln.startswith(" "):
                old_lines.append(ln[1:])
                new_lines.append(ln[1:])
            else:
                old_lines.append(ln)
                new_lines.append(ln)

    _flush_file()
    return file_patches


class _BaseGoldenSandboxSession(SandboxSession):
    """Shared in-memory proxied sandbox runtime (isolated from host workspace)."""

    def __init__(
        self,
        *,
        session_id: str,
        backend_id: str,
        req: SessionCreateRequest,
    ) -> None:
        self.session_id = session_id
        self.backend_id = backend_id
        self.fs_mode = "proxied"
        self.thread_id = req.thread_id
        self.policy = req.policy
        self.config = dict(req.config)
        self._state: SessionState = "ready"
        self._now = time.time()

        seed = req.config.get("initial_files")
        raw_files = seed if isinstance(seed, dict) else DEFAULT_INITIAL_FILES
        self._files: dict[str, bytes] = {}
        self._mtimes: dict[str, float] = {}
        for k, v in raw_files.items():
            norm = _norm_path(str(k))
            if not norm:
                continue
            data = v if isinstance(v, bytes) else str(v).encode("utf-8")
            self._files[norm] = data
            self._mtimes[norm] = self._now

        self._git_head: dict[str, bytes] = dict(self._files)
        self._checkpoints: dict[str, dict[str, bytes]] = {}
        self._running_execs: dict[str, asyncio.Task[ExecResult]] = {}

    def _ensure_writable(self) -> None:
        if self.policy == "read-only":
            raise PermissionError("read-only sandbox policy forbids filesystem writes")

    def _ensure_ready(self) -> None:
        if self._state == "destroyed":
            raise RuntimeError(f"Sandbox session {self.session_id!r} has been destroyed")
        if self._state == "suspended":
            raise RuntimeError(f"Sandbox session {self.session_id!r} is suspended")

    # -- Lifecycle -----------------------------------------------------------

    async def status(self) -> SandboxSessionInfo:
        caps = self.detected_fs_capabilities()
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id=self.backend_id,
            state=self._state,
            fs_mode="proxied",
            workspace_handle=f"golden://{self.session_id}",
            metrics={"file_count": len(self._files), "checkpoint_count": len(self._checkpoints)},
            **caps,
        )

    async def destroy(self) -> None:
        for task in list(self._running_execs.values()):
            task.cancel()
        self._running_execs.clear()
        self._state = "destroyed"

    # -- Execution -----------------------------------------------------------

    async def exec(self, req: ExecRequest) -> ExecResult:
        self._ensure_ready()
        exec_id = req.exec_id or f"exec_{uuid.uuid4().hex[:12]}"
        started = time.monotonic()

        async def _run() -> ExecResult:
            if req.command:
                cmd_str = req.command.strip()
                try:
                    parts = shlex.split(cmd_str)
                except ValueError:
                    parts = cmd_str.split()
            elif req.argv:
                parts = [str(x) for x in req.argv]
                cmd_str = " ".join(parts)
            else:
                return ExecResult(exit_code=2, stderr="empty exec request")

            if len(parts) >= 3 and parts[0] in ("sh", "bash") and parts[1] == "-c":
                try:
                    parts = shlex.split(parts[2])
                except ValueError:
                    parts = parts[2].split()

            if not parts:
                return ExecResult(exit_code=0)

            prog = parts[0]
            args = parts[1:]

            if prog in ("rm", "mkdir", "touch", "mv", "cp") and self.policy == "read-only":
                return ExecResult(
                    exit_code=1,
                    stderr=f"read-only policy blocked {prog}",
                    blocked=True,
                )

            if prog == "echo":
                out = " ".join(args) + "\n"
                rc = 0
                err = ""
            elif prog == "pwd":
                out = f"{req.cwd or '/workspace'}\n"
                rc = 0
                err = ""
            elif prog == "true":
                out, err, rc = "", "", 0
            elif prog == "false":
                out, err, rc = "", "", 1
            elif prog == "exit":
                rc = int(args[0]) if args else 0
                out, err = "", ""
            elif prog == "env":
                out = "".join(f"{k}={v}\n" for k, v in sorted(req.env.items()))
                rc, err = 0, ""
            elif prog == "ls":
                target = args[0] if args else "."
                entries = await self.fs_list(target)
                out = "\n".join(e.path for e in entries) + ("\n" if entries else "")
                rc, err = 0, ""
            elif prog == "cat":
                if not args:
                    out, err, rc = "", "cat: missing file operand\n", 1
                else:
                    norm = _norm_path(args[0])
                    if norm not in self._files:
                        out, err, rc = "", f"cat: {args[0]}: No such file\n", 1
                    else:
                        out = self._files[norm].decode("utf-8", errors="replace")
                        err, rc = "", 0
            elif prog == "sleep":
                secs = float(args[0]) if args else 0.1
                await asyncio.sleep(secs)
                out, err, rc = "", "", 0
            else:
                out = f"[golden-sandbox] {cmd_str}\n"
                err, rc = "", 0

            if req.stream and self.host is not None and out:
                await self.host.emit_stream_chunk(
                    out,
                    stream="stdout",
                    exec_id=exec_id,
                    thread_id=self.thread_id,
                )

            return ExecResult(
                exit_code=rc,
                stdout=out,
                stderr=err,
                duration_s=round(time.monotonic() - started, 6),
            )

        task = asyncio.create_task(_run())
        self._running_execs[exec_id] = task
        try:
            if req.timeout_s is not None:
                return await asyncio.wait_for(task, timeout=req.timeout_s)
            return await task
        except TimeoutError:
            task.cancel()
            return ExecResult(
                exit_code=124,
                stderr=f"command timed out after {req.timeout_s}s",
                timed_out=True,
                duration_s=round(time.monotonic() - started, 6),
            )
        except asyncio.CancelledError:
            return ExecResult(
                exit_code=130,
                stderr="execution cancelled",
                duration_s=round(time.monotonic() - started, 6),
            )
        finally:
            self._running_execs.pop(exec_id, None)

    async def cancel(self, exec_id: str) -> bool:
        task = self._running_execs.get(exec_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    # -- Base filesystem proxy primitives ------------------------------------

    async def fs_list(self, path: str = ".") -> list[FsEntry]:
        prefix = _norm_path(path)
        dirs_seen: set[str] = set()
        entries: list[FsEntry] = []

        for fp in sorted(self._files):
            if prefix and fp != prefix and not fp.startswith(prefix + "/"):
                continue
            rel_parts = fp.split("/")
            start_idx = len(prefix.split("/")) if prefix else 0
            for idx in range(start_idx + 1, len(rel_parts)):
                dpath = "/".join(rel_parts[:idx])
                if dpath not in dirs_seen:
                    dirs_seen.add(dpath)
                    entries.append(
                        FsEntry(
                            name=PurePosixPath(dpath).name,
                            path=dpath,
                            is_dir=True,
                            is_file=False,
                            size=0,
                            mtime=self._now,
                        )
                    )
            entries.append(
                FsEntry(
                    name=PurePosixPath(fp).name,
                    path=fp,
                    is_dir=False,
                    is_file=True,
                    size=len(self._files[fp]),
                    mtime=self._mtimes.get(fp, self._now),
                )
            )
        entries.sort(key=lambda e: (not e.is_dir, e.path))
        return entries

    async def fs_stat(self, path: str) -> FsStat:
        norm = _norm_path(path)
        if not norm:
            return FsStat(
                path=".", exists=True, is_dir=True, is_file=False, size=0, mtime=self._now
            )
        if norm in self._files:
            return FsStat(
                path=norm,
                exists=True,
                is_dir=False,
                is_file=True,
                size=len(self._files[norm]),
                mtime=self._mtimes.get(norm, self._now),
            )
        is_dir = any(fp.startswith(norm + "/") for fp in self._files)
        if is_dir:
            return FsStat(
                path=norm, exists=True, is_dir=True, is_file=False, size=0, mtime=self._now
            )
        return FsStat(path=norm, exists=False, is_dir=False, is_file=False, size=0, mtime=None)

    async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
        norm = _norm_path(path)
        if norm not in self._files:
            raise FileNotFoundError(f"Sandbox file not found: {path!r}")
        raw = self._files[norm]
        return raw if binary else raw.decode("utf-8", errors="replace")

    async def fs_write(self, path: str, content: bytes | str) -> None:
        self._ensure_writable()
        norm = _norm_path(path)
        if not norm:
            raise ValueError("Cannot write to sandbox root directory")
        raw = content if isinstance(content, bytes) else content.encode("utf-8")
        self._files[norm] = raw
        self._mtimes[norm] = time.time()

    async def fs_delete(self, path: str) -> bool:
        self._ensure_writable()
        norm = _norm_path(path)
        if norm in self._files:
            del self._files[norm]
            self._mtimes.pop(norm, None)
            return True
        return False

    # -- Git inspection ------------------------------------------------------

    async def git_status(self) -> GitStatus:
        modified: list[str] = []
        untracked: list[str] = []
        for fp in sorted(self._files):
            if fp not in self._git_head:
                untracked.append(fp)
            elif self._git_head[fp] != self._files[fp]:
                modified.append(fp)
        deleted = [fp for fp in sorted(self._git_head) if fp not in self._files]
        for fp in deleted:
            if fp not in modified:
                modified.append(fp)
        clean = not modified and not untracked
        return GitStatus(
            branch="main",
            clean=clean,
            staged=[],
            modified=sorted(modified),
            untracked=untracked,
            raw="clean" if clean else f"M:{len(modified)} ??:{len(untracked)}",
        )

    async def git_diff(
        self, *, staged: bool = False, path: str | None = None, base: str | None = None
    ) -> GitDiff:
        del base
        if staged:
            return GitDiff(diff="", files=[])
        target_filter = _norm_path(path) if path else None
        all_paths = sorted(set(self._git_head) | set(self._files))
        chunks: list[str] = []
        changed_files: list[str] = []
        for fp in all_paths:
            if target_filter and fp != target_filter and not fp.startswith(target_filter + "/"):
                continue
            old_bytes = self._git_head.get(fp, b"")
            new_bytes = self._files.get(fp, b"")
            if old_bytes == new_bytes:
                continue
            changed_files.append(fp)
            old_lines = old_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
            new_lines = new_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
            diff_text = "".join(
                difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile=f"a/{fp}",
                    tofile=f"b/{fp}",
                )
            )
            chunks.append(diff_text)
        return GitDiff(diff="".join(chunks), files=changed_files)


class GoldenSandboxSession(_BaseGoldenSandboxSession):
    """Full v1 proxied ``SandboxSession`` with single-RTT fs, checkpoints, and suspend/resume."""

    async def suspend(self) -> SandboxSessionInfo:
        if self._state == "destroyed":
            raise RuntimeError("Cannot suspend destroyed session")
        self._state = "suspended"
        return await self.status()

    async def resume(self) -> SandboxSessionInfo:
        if self._state == "destroyed":
            raise RuntimeError("Cannot resume destroyed session")
        self._state = "ready"
        return await self.status()

    async def fs_apply_patch(self, patch: str) -> PatchResult:
        self._ensure_writable()
        parsed = _parse_multi_file_unified_diff(patch)
        if not parsed:
            return PatchResult(ok=False, error="No unified diff file headers/hunks found")

        applied: list[str] = []
        diffs: list[str] = []
        for rel_path, hunks in parsed:
            old_text = (
                self._files.get(rel_path, b"")
                .decode("utf-8", errors="replace")
                .replace("\r\n", "\n")
            )
            new_text = old_text
            for old_block, new_block in hunks:
                if old_block:
                    if old_block not in new_text:
                        return PatchResult(
                            ok=False,
                            applied_files=applied,
                            error=f"Hunk did not match {rel_path}",
                        )
                    new_text = new_text.replace(old_block, new_block, 1)
                else:
                    new_text = new_block + (
                        "\n" if new_block and not new_block.endswith("\n") else ""
                    )
            self._files[rel_path] = new_text.encode("utf-8")
            self._mtimes[rel_path] = time.time()
            applied.append(rel_path)
            diffs.append(
                "".join(
                    difflib.unified_diff(
                        old_text.splitlines(keepends=True),
                        new_text.splitlines(keepends=True),
                        fromfile=f"a/{rel_path}",
                        tofile=f"b/{rel_path}",
                    )
                )
            )
        return PatchResult(ok=True, applied_files=applied, output="".join(diffs))

    async def fs_grep(
        self,
        pattern: str,
        path: str = ".",
        *,
        regex: bool = True,
        max_matches: int = 500,
    ) -> list[GrepMatch]:
        prefix = _norm_path(path)
        rx = re.compile(pattern if regex else re.escape(pattern))
        matches: list[GrepMatch] = []
        for fp in sorted(self._files):
            if prefix and fp != prefix and not fp.startswith(prefix + "/"):
                continue
            text = self._files[fp].decode("utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    matches.append(GrepMatch(path=fp, line=lineno, text=line))
                    if len(matches) >= max_matches:
                        return matches
        return matches

    async def fs_glob(self, pattern: str, path: str = ".") -> list[str]:
        prefix = _norm_path(path)
        out: list[str] = []
        for fp in sorted(self._files):
            if prefix and fp != prefix and not fp.startswith(prefix + "/"):
                continue
            rel = fp[len(prefix) + 1 :] if prefix and fp.startswith(prefix + "/") else fp
            if _glob_match(rel, pattern):
                out.append(fp)
        return out

    async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
        ckpt_id = f"ckpt_{turn_id}_{len(self._checkpoints) + 1}"
        self._checkpoints[ckpt_id] = dict(self._files)
        return CheckpointRef(
            checkpoint_id=ckpt_id,
            turn_id=turn_id,
            strategy="native",
            created_at=time.time(),
            metadata={"file_count": len(self._files)},
        )

    async def checkpoint_restore(self, checkpoint_id: str) -> bool:
        snap = self._checkpoints.get(checkpoint_id)
        if snap is None:
            return False
        self._files = dict(snap)
        now = time.time()
        self._mtimes = {fp: now for fp in self._files}
        return True


class GoldenMinimalSandboxSession(_BaseGoldenSandboxSession):
    """Minimal proxied ``SandboxSession`` omitting ``fs_grep``, ``fs_glob``,
    ``fs_apply_patch``, native checkpoints, and ``suspend``/``resume``.
    """


class GoldenSandboxBackend(SandboxBackend):
    backend_id = "golden-sandbox"
    kind = "remote_cloud"
    fs_mode = "proxied"
    supported_policies = ["read-only", "workspace-write", "danger-full-access"]
    supports_network_isolation = True
    supports_ro_git = True
    supports_native_checkpoint = True
    supports_suspend_resume = True
    supports_grep = True
    supports_glob = True
    supports_apply_patch = True

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        sid = f"gsbx_{uuid.uuid4().hex[:12]}"
        return GoldenSandboxSession(
            session_id=sid,
            backend_id=self.backend_id,
            req=req,
        )


class GoldenMinimalSandboxBackend(SandboxBackend):
    backend_id = "golden-sandbox-minimal"
    kind = "remote_cloud"
    fs_mode = "proxied"
    supported_policies = ["read-only", "workspace-write"]
    supports_network_isolation = False
    supports_ro_git = False
    supports_native_checkpoint = False
    supports_suspend_resume = False
    supports_grep = False
    supports_glob = False
    supports_apply_patch = False

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        sid = f"gsbxmin_{uuid.uuid4().hex[:12]}"
        return GoldenMinimalSandboxSession(
            session_id=sid,
            backend_id=self.backend_id,
            req=req,
        )
