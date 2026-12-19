"""Core path confinement, ToolResult, and pure-Python read_file."""

from __future__ import annotations

import hashlib
import io
import itertools
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import path_outside

MAX_READ_BYTES = 2_000_000
DEFAULT_READ_MAX_LINES = 400
_EXOTIC_LINE_SEPS = ("\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


@dataclass
class ToolResult:
    """Uniform tool execution result recorded structurally into ``TurnMeta``."""

    ok: bool
    output: str = ""
    error: str | None = None
    exit_code: int = 0
    tool_name: str = ""
    is_edit: bool = False
    file_paths: list[str] | None = None
    raw_stdout: str = ""
    cards: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the tool outcome for RPC items and structural TurnMeta."""
        out: dict[str, Any] = {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "exit_code": self.exit_code,
            "tool_name": self.tool_name,
            "is_edit": self.is_edit,
            "file_paths": list(self.file_paths or []),
        }
        if self.cards:
            out["cards"] = self.cards
        return out


def _resolve_roots(
    workspace_root: str | Path,
    extra_roots: list[str | Path] | None = None,
) -> list[Path]:
    roots: list[Path] = [Path(workspace_root).resolve()]
    for r in extra_roots or ():
        if str(r or "").strip():
            roots.append(Path(r).resolve())
    return roots


def resolve_within(
    workspace_root: str | Path,
    rel_or_abs: str,
    *,
    extra_roots: list[str | Path] | None = None,
    _roots: list[Path] | None = None,
    extra_allowed_files: list[str | Path] | None = None,
    allow_outside: bool = False,
) -> Path:
    """Resolve a path inside ``workspace_root`` (or ``extra_roots``) or raise ``PATH_OUTSIDE_WORKSPACE``.

    When ``allow_outside=True`` (used under ``danger-full-access``), absolute or
    escaped paths outside the workspace are resolved without raising.
    """
    roots = _roots if _roots is not None else _resolve_roots(workspace_root, extra_roots)
    candidate = Path(rel_or_abs)
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        resolved = Path(os.path.normpath(str(candidate.absolute())))
    if allow_outside:
        return resolved
    for root in roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    if extra_allowed_files:
        for allowed in extra_allowed_files:
            try:
                allowed_res = Path(allowed).resolve(strict=False)
            except OSError:
                allowed_res = Path(os.path.normpath(str(Path(allowed).absolute())))
            if resolved == allowed_res:
                return resolved
    raise path_outside(str(rel_or_abs))


def _rel_with_roots(roots: list[Path], resolved_path: Path) -> str:
    for idx, root in enumerate(roots):
        try:
            rel = resolved_path.relative_to(root).as_posix()
            return rel if idx == 0 else f"[{root.name}]/{rel}"
        except ValueError:
            continue
    return resolved_path.as_posix()


def _rel(
    workspace_root: str | Path,
    p: Path,
    *,
    extra_roots: list[str | Path] | None = None,
) -> str:
    roots = _resolve_roots(workspace_root, extra_roots)
    rp = p.resolve(strict=False)
    return _rel_with_roots(roots, rp)


def _root_prefix_for(roots: list[Path], target: Path) -> tuple[int, str, str]:
    """Return ``(root_idx, root_name, base_prefix)`` for an already-resolved ``target``."""
    for idx, root in enumerate(roots):
        try:
            rel = target.relative_to(root).as_posix()
            prefix = "" if rel in ("", ".") else f"{rel}/"
            return idx, root.name, prefix
        except ValueError:
            continue
    return 0, roots[0].name, ""


def _format_rel(root_idx: int, root_name: str, rel_posix: str) -> str:
    return rel_posix if root_idx == 0 else f"[{root_name}]/{rel_posix}"


# ---------------------------------------------------------------------------
# read_file
# ---------------------------------------------------------------------------


def read_file(
    workspace_root: str | Path,
    path: str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
    max_bytes: int = MAX_READ_BYTES,
    encoding: str = "text",
    extra_roots: list[str | Path] | None = None,
    extra_allowed_files: list[str | Path] | None = None,
    line_numbers: bool = False,
    max_lines: int | None = None,
    allow_outside: bool = False,
) -> ToolResult:
    """Read a workspace-confined file as UTF-8 text (optionally line-numbered) or base64."""
    roots = _resolve_roots(workspace_root, extra_roots)
    target = resolve_within(
        workspace_root,
        path,
        extra_roots=extra_roots,
        _roots=roots,
        extra_allowed_files=extra_allowed_files,
        allow_outside=allow_outside,
    )
    if not target.exists() or not target.is_file():
        return ToolResult(ok=False, error=f"not a file: {path}", exit_code=2, tool_name="read_file")
    eff_max_bytes = max(1, int(max_bytes)) if max_bytes is not None else MAX_READ_BYTES
    try:
        with target.open("rb") as fh:
            raw_plus = fh.read(eff_max_bytes + 1)
    except OSError as exc:
        return ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="read_file")

    truncated_by_bytes = len(raw_plus) > eff_max_bytes
    raw = raw_plus[:eff_max_bytes]

    rel = _rel_with_roots(roots, target)
    if encoding == "binary":
        import base64

        output = base64.b64encode(raw).decode("ascii")
        return ToolResult(
            ok=True,
            output=output,
            tool_name="read_file",
            file_paths=[rel],
        )
    sha = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8", errors="replace")
    # Normalize universal newlines so line-range slicing is platform-stable.
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")

    if not line_numbers and max_lines is None:
        if start_line is not None or end_line is not None:
            s = max(1, start_line or 1)
            if end_line is not None and end_line < s:
                text = ""
            elif not any(sep in text for sep in _EXOTIC_LINE_SEPS):
                text = "".join(itertools.islice(io.StringIO(text, newline="\n"), s - 1, end_line))
            else:
                lines = text.splitlines(keepends=True)
                e = end_line if end_line is not None else len(lines)
                text = "".join(lines[s - 1 : e])
        return ToolResult(
            ok=True,
            output=text,
            tool_name="read_file",
            file_paths=[rel],
            raw_stdout=sha,
        )

    if not any(sep in text for sep in _EXOTIC_LINE_SEPS):
        all_lines = list(io.StringIO(text, newline="\n"))
    else:
        all_lines = text.splitlines(keepends=True)

    total_lines = len(all_lines)
    s = max(1, int(start_line)) if start_line is not None else 1
    e = int(end_line) if end_line is not None else total_lines

    if total_lines == 0 or s > total_lines or e < s:
        selected: list[str] = []
        shown_end = s - 1
        truncated_by_lines = False
    else:
        e_clamped = min(e, total_lines)
        if max_lines is not None and max_lines > 0 and e_clamped > (s + max_lines - 1):
            shown_end = s + max_lines - 1
            truncated_by_lines = True
        else:
            shown_end = e_clamped
            truncated_by_lines = False
        selected = all_lines[s - 1 : shown_end]

    if line_numbers:
        text = "".join(f"{s + idx}: {line}" for idx, line in enumerate(selected))
        if truncated_by_lines or truncated_by_bytes:
            if truncated_by_bytes:
                if selected:
                    footer = (
                        f"[truncated: showing lines {s}-{shown_end} of {total_lines}+ "
                        f"(exceeded max_bytes={eff_max_bytes}); call read_file with "
                        f"start_line={shown_end + 1} (and optional end_line) to read more]"
                    )
                else:
                    footer = (
                        f"[truncated: reached max_bytes={eff_max_bytes} "
                        f"(only {total_lines} line(s) in first {eff_max_bytes} bytes); "
                        "adjust start_line/end_line]"
                    )
            else:
                footer = (
                    f"[truncated: showing lines {s}-{shown_end} of {total_lines}; "
                    f"call read_file with start_line={shown_end + 1} "
                    "(and optional end_line) to read more]"
                )
            sep = "" if (not text or text.endswith("\n")) else "\n"
            text = f"{text}{sep}{footer}"
    else:
        text = "".join(selected)

    return ToolResult(
        ok=True,
        output=text,
        tool_name="read_file",
        file_paths=[rel],
        raw_stdout=sha,
    )
