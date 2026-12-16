"""Standalone minimal proxied ``SandboxBackend`` / ``SandboxSession`` (v1).

Intentionally omits ``fs_grep``, ``fs_glob``, ``fs_apply_patch``, native
checkpoints, and ``suspend``/``resume`` to exercise automatic fallback in
``tobi-harness``.
"""

from __future__ import annotations

import asyncio
import difflib
import shlex
import time
import uuid
from pathlib import PurePosixPath

from tobi_plugin_sdk import (
    ExecRequest,
    ExecResult,
    FsEntry,
    FsStat,
    GitDiff,
    GitStatus,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
    SessionState,
)

DEFAULT_INITIAL_FILES: dict[str, bytes] = {
    "README.md": b"# Golden Sandbox Minimal\n",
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


class GoldenMinimalSandboxSession(SandboxSession):
    """Minimal proxied ``SandboxSession`` omitting ``fs_grep``, ``fs_glob``,
    ``fs_apply_patch``, native checkpoints, and ``suspend``/``resume``.
    """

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

    def _ensure_writable(self) -> None:
        if self.policy == "read-only":
            raise PermissionError("read-only sandbox policy forbids filesystem writes")

    async def status(self) -> SandboxSessionInfo:
        caps = self.detected_fs_capabilities()
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id=self.backend_id,
            state=self._state,
            fs_mode="proxied",
            workspace_handle=f"golden-minimal://{self.session_id}",
            **caps,
        )

    async def destroy(self) -> None:
        self._state = "destroyed"

    async def exec(self, req: ExecRequest) -> ExecResult:
        cmd_str = req.command.strip() if req.command else " ".join(str(x) for x in (req.argv or []))
        try:
            parts = shlex.split(cmd_str)
        except ValueError:
            parts = cmd_str.split()
        if not parts:
            return ExecResult(exit_code=0)
        if parts[0] == "echo":
            return ExecResult(exit_code=0, stdout=" ".join(parts[1:]) + "\n")
        if parts[0] == "sleep":
            await asyncio.sleep(float(parts[1]) if len(parts) > 1 else 0.05)
            return ExecResult(exit_code=0)
        return ExecResult(exit_code=0, stdout=f"[golden-sandbox-minimal] {cmd_str}\n")

    async def cancel(self, exec_id: str) -> bool:
        del exec_id
        return False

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
        if any(fp.startswith(norm + "/") for fp in self._files):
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
        self._files[norm] = content if isinstance(content, bytes) else content.encode("utf-8")
        self._mtimes[norm] = time.time()

    async def fs_delete(self, path: str) -> bool:
        self._ensure_writable()
        norm = _norm_path(path)
        if norm in self._files:
            del self._files[norm]
            self._mtimes.pop(norm, None)
            return True
        return False

    async def git_status(self) -> GitStatus:
        modified = [
            fp
            for fp in sorted(self._files)
            if fp in self._git_head and self._git_head[fp] != self._files[fp]
        ]
        untracked = [fp for fp in sorted(self._files) if fp not in self._git_head]
        return GitStatus(
            branch="main",
            clean=not modified and not untracked,
            staged=[],
            modified=modified,
            untracked=untracked,
        )

    async def git_diff(
        self, *, staged: bool = False, path: str | None = None, base: str | None = None
    ) -> GitDiff:
        del staged, base
        target_filter = _norm_path(path) if path else None
        chunks: list[str] = []
        changed: list[str] = []
        for fp in sorted(set(self._git_head) | set(self._files)):
            if target_filter and fp != target_filter:
                continue
            old_b = self._git_head.get(fp, b"")
            new_b = self._files.get(fp, b"")
            if old_b == new_b:
                continue
            changed.append(fp)
            chunks.append(
                "".join(
                    difflib.unified_diff(
                        old_b.decode("utf-8", errors="replace").splitlines(keepends=True),
                        new_b.decode("utf-8", errors="replace").splitlines(keepends=True),
                        fromfile=f"a/{fp}",
                        tofile=f"b/{fp}",
                    )
                )
            )
        return GitDiff(diff="".join(chunks), files=changed)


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
