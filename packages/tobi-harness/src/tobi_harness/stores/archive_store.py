"""File-backed ``ArchiveStore`` at ``~/.tobi/sessions/<id>/steps/step_<N>.txt``.

Raw tool observations are persisted here *before* compaction summarizes or drops a
segment, so ``archive.get`` / click-to-expand can restore exact bytes without
inflating the live LLM prompt. Append-only, reversible, never mutates ledger.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
from ast import literal_eval
from pathlib import Path
from typing import Any

from tobi_core.seams import ArchiveStore as ArchiveStoreProto
from tobi_core.types import TurnMeta

from ..paths import safe_session_dirname, session_dir, steps_dir


class ArchiveStore(ArchiveStoreProto):
    """Append-only step archive storing raw tool observations on disk."""

    def __init__(self, home: Path | None = None) -> None:
        self._home = home
        self._known_dirs: set[str] = set()

    def _steps_path(self, thread_id: str) -> Path:
        return (
            steps_dir(thread_id)
            if self._home is None
            else (self._home / "sessions" / safe_session_dirname(thread_id) / "steps")
        )

    def _steps_dir(self, thread_id: str) -> Path:
        d = self._steps_path(thread_id)
        key = str(d)
        if key not in self._known_dirs:
            d.mkdir(parents=True, exist_ok=True)
            self._known_dirs.add(key)
        return d

    def _session_path(self, thread_id: str) -> Path:
        return (
            session_dir(thread_id)
            if self._home is None
            else (self._home / "sessions" / safe_session_dirname(thread_id))
        )

    def _session_dir(self, thread_id: str) -> Path:
        d = self._session_path(thread_id)
        key = str(d)
        if key not in self._known_dirs:
            d.mkdir(parents=True, exist_ok=True)
            self._known_dirs.add(key)
        return d

    # -- write -------------------------------------------------------------
    def archive_step(self, thread_id: str, meta: TurnMeta, raw: str) -> str:
        """Persist the raw observation for ``meta.step``; returns the file path."""
        d = self._steps_dir(thread_id)
        path = d / f"step_{meta.step}.txt"
        header = (
            f"# step {meta.step}\n"
            f"# tool_name: {meta.tool_name or ''}\n"
            f"# ok: {meta.ok}\n"
            f"# commands: {meta.commands}\n"
            f"# returncodes: {meta.returncodes}\n"
            f"# exit_code: {meta.returncodes[-1] if meta.returncodes else 0}\n"
            f"# file_paths: {meta.file_paths}\n"
            f"# raw_chars: {meta.raw_chars}\n"
            "---\n"
        )
        content = header + (raw or "")
        try:
            _atomic_write_text(path, content)
        except FileNotFoundError:
            d.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, content)
        return str(path)

    # -- read --------------------------------------------------------------
    def get_steps(
        self,
        thread_id: str,
        step_ids: list[int],
        *,
        offset: int = 0,
        limit_bytes: int | None = None,
    ) -> list[dict[str, Any]]:
        """Read archived observations for ``step_ids`` with optional byte offset/limit."""
        d = self._steps_path(thread_id)
        out: list[dict[str, Any]] = []
        for sid in step_ids:
            path = d / f"step_{sid}.txt"
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except FileNotFoundError:
                out.append(
                    {
                        "step_id": int(sid),
                        "commands": [],
                        "exit_code": None,
                        "content": None,
                        "truncated": False,
                        "missing": True,
                    }
                )
                continue
            commands: list[str] = []
            exit_code: int | None = None
            body = text
            if text.startswith("# step"):
                parts = text.split("\n---\n", 1)
                head = parts[0]
                body = parts[1] if len(parts) > 1 else ""
                for line in head.splitlines():
                    if line.startswith("# commands:"):
                        commands = _parse_list(line[len("# commands:") :].strip())
                    elif line.startswith("# exit_code:"):
                        try:
                            exit_code = int(line.split(":", 1)[1].strip())
                        except ValueError:
                            exit_code = None
            if offset:
                body = body[offset:]
            truncated = False
            if limit_bytes is not None and len(body) > limit_bytes:
                body = body[:limit_bytes]
                truncated = True
            out.append(
                {
                    "step_id": int(sid),
                    "commands": commands,
                    "exit_code": exit_code,
                    "content": body,
                    "truncated": truncated,
                }
            )
        return out

    def has_step(self, thread_id: str, step_id: int) -> bool:
        """Return True if an archive file exists for ``step_id``."""
        return (self._steps_path(thread_id) / f"step_{step_id}.txt").exists()

    def list_steps(self, thread_id: str) -> list[int]:
        """Return sorted integer step IDs archived for ``thread_id``."""
        d = self._steps_path(thread_id)
        steps: list[int] = []
        try:
            with os.scandir(d) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("step_") and name.endswith(".txt"):
                        try:
                            steps.append(int(name[5:-4]))
                        except ValueError:
                            continue
        except FileNotFoundError:
            return []
        return sorted(steps)

    def write_meta(self, thread_id: str, data: dict[str, Any]) -> None:
        """Write thread-level session metadata JSON atomically."""
        d = self._session_dir(thread_id)
        path = d / "meta.json"
        content = json.dumps(data, indent=2)
        try:
            _atomic_write_text(path, content)
        except FileNotFoundError:
            d.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(path, content)

    def read_meta(self, thread_id: str) -> dict[str, Any]:
        """Read thread-level session metadata JSON, or ``{}`` if missing/corrupt."""
        p = self._session_path(thread_id) / "meta.json"
        try:
            with open(p, encoding="utf-8") as fh:
                return json.loads(fh.read())
        except (OSError, ValueError):
            return {}

    def copy_steps(
        self, src_thread_id: str, dst_thread_id: str, *, max_step: int | None = None
    ) -> int:
        """Copy archived step files from ``src_thread_id`` to ``dst_thread_id``."""
        src_dir = self._steps_path(src_thread_id)
        if not src_dir.exists():
            return 0
        dst_dir: Path | None = None
        copied = 0
        for p in sorted(src_dir.glob("step_*.txt")):
            try:
                step = int(p.stem.split("_", 1)[1])
            except (IndexError, ValueError):
                continue
            if max_step is not None and step > max_step:
                continue
            if dst_dir is None:
                dst_dir = self._steps_dir(dst_thread_id)
            shutil.copy2(p, dst_dir / p.name)
            copied += 1
        return copied


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text to ``path`` via a sibling temp file + ``os.replace``."""
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    fd_closed = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd_closed = True
            fh.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        if not fd_closed:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _parse_list(s: str) -> list[str]:
    """Parse a step-header list serialized as JSON or legacy Python repr."""
    s = s.strip()
    if not s or s == "[]":
        return []
    if s.startswith("[") and s.endswith("]"):
        try:
            val = json.loads(s)
            if isinstance(val, list):
                return [str(x) for x in val]
        except ValueError:
            pass
        inner = s[1:-1].strip()
        if (
            inner.startswith("'")
            and inner.endswith("'")
            and inner.count("'") == 2
            and "\\" not in inner
        ):
            return [inner[1:-1]]
        try:
            val = literal_eval(s)
            if isinstance(val, list):
                return [str(x) for x in val]
        except (SyntaxError, ValueError):
            pass
        s = inner
    else:
        try:
            val = literal_eval("[" + s + "]")
            if isinstance(val, list):
                return [str(x) for x in val]
        except (SyntaxError, ValueError):
            pass
    return [p.strip().strip("'\"") for p in s.split(",") if p.strip()]


__all__ = ["ArchiveStore"]
