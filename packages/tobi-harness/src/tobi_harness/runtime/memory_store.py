"""Persistent per-repository and global Agent Memory storage & ``memory`` tool."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from ..paths import tobi_home
from ..prompts import render_memory_prompt
from ..tools.fs_tools import ToolResult

MEMORY_INDEX_MAX_LINES = 200
MEMORY_INDEX_MAX_BYTES = 25 * 1024
MEMORY_FILE_MAX_BYTES = 64 * 1024

_VALID_MEMORY_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_VALID_SCOPES = frozenset({"project", "global"})

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"), "private key block"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b"), "Anthropic API key"),
    (re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"), "API key (sk-...)"),
    (re.compile(r"\boc_sk_[A-Za-z0-9_-]{12,}\b"), "OpenCode API key"),
    (
        re.compile(
            r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
        ),
        "GitHub token",
    ),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b"), "Google API key"),
    (re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{15,}\b"), "Slack token"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{24,}"), "Bearer token"),
)


def resolve_git_common_root(workspace_root: str | Path) -> Path:
    """Resolve the shared Git repository root (or workspace root if not in Git)."""
    start = Path(workspace_root).resolve(strict=False)
    candidates = (start, *start.parents) if not start.is_file() else tuple(start.parents)
    for cur in candidates:
        git_entry = cur / ".git"
        if git_entry.is_dir():
            return cur
        if git_entry.is_file():
            try:
                raw = git_entry.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                return cur
            if raw.lower().startswith("gitdir:"):
                raw_dir = raw.split(":", 1)[1].strip()
                gitdir = Path(raw_dir)
                if not gitdir.is_absolute():
                    gitdir = cur / gitdir
                gitdir = gitdir.resolve(strict=False)
                commondir_file = gitdir / "commondir"
                if commondir_file.is_file():
                    try:
                        c_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        c_raw = ""
                    if c_raw:
                        c_path = Path(c_raw)
                        if not c_path.is_absolute():
                            c_path = gitdir / c_path
                        c_path = c_path.resolve(strict=False)
                        return c_path.parent if c_path.name == ".git" else c_path
                if gitdir.parent.name == "worktrees":
                    return gitdir.parent.parent.parent
            return cur
    return start


def resolve_project_memory_dir(workspace_root: str | Path) -> Path:
    """Return ``~/.tobi/projects/<repo-slug>/memory`` shared across Git worktrees."""
    canonical = resolve_git_common_root(workspace_root)
    raw_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", canonical.name).strip(".-")[:40]
    slug_name = raw_name or "workspace"
    digest = hashlib.sha256(os.path.normcase(str(canonical)).encode("utf-8")).hexdigest()[:12]
    return tobi_home() / "projects" / f"{slug_name}-{digest}" / "memory"


def global_memory_dir() -> Path:
    """Return the cross-project global memory directory ``~/.tobi/memory``."""
    return tobi_home() / "memory"


def detect_memory_secret(text: str) -> str | None:
    """Return a secret category label if ``text`` appears to contain credentials."""
    for pattern, label in _SECRET_PATTERNS:
        if pattern.search(text):
            return label
    return None


def list_memory_files(directory: Path) -> list[Path]:
    """List regular ``*.md`` files directly inside ``directory`` without following escapes."""
    if not directory.is_dir():
        return []
    resolved_dir = os.path.normcase(str(directory.resolve(strict=False)))
    files: list[Path] = []
    for item in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        if item.suffix.lower() != ".md" or item.is_symlink() or not item.is_file():
            continue
        if os.path.normcase(str(item.resolve(strict=False).parent)) != resolved_dir:
            continue
        files.append(item)
    return files


def read_bounded_memory_index(
    path: Path,
    *,
    max_lines: int = MEMORY_INDEX_MAX_LINES,
    max_bytes: int = MEMORY_INDEX_MAX_BYTES,
) -> tuple[str, bool, int]:
    """Read up to ``max_lines`` and ``max_bytes`` of a memory index file."""
    if not path.is_file():
        return "", False, 0
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", False, 0
    lines = raw.splitlines()
    total_lines = len(lines)
    if not lines:
        return "", False, 0

    kept: list[str] = []
    used_bytes = 0
    truncated = False
    for line in lines:
        if len(kept) >= max_lines:
            truncated = True
            break
        line_bytes = len((line + "\n").encode("utf-8", errors="replace"))
        if used_bytes + line_bytes > max_bytes:
            if not kept:
                # Single oversized first line: keep clean UTF-8 prefix.
                trimmed = line.encode("utf-8", errors="replace")[:max_bytes].decode(
                    "utf-8", errors="ignore"
                )
                kept.append(trimmed)
            truncated = True
            break
        kept.append(line)
        used_bytes += line_bytes

    rendered = "\n".join(kept).strip()
    return rendered, truncated, total_lines


def _format_index_block(
    title: str,
    index_path: Path,
    *,
    extra_topics: list[Path] | None = None,
) -> str | None:
    content, truncated, total_lines = read_bounded_memory_index(index_path)
    topic_names = [
        p.name for p in (extra_topics or []) if p.name.lower() not in ("memory.md", "index.md")
    ]
    if not content and not topic_names:
        return None
    lines = [f"# {title}"]
    if content:
        lines.append(content)
    if truncated:
        lines.append(
            f"\n> Truncated `{index_path}` at {MEMORY_INDEX_MAX_LINES} lines / "
            f"{MEMORY_INDEX_MAX_BYTES // 1024} KB (total {total_lines} lines). "
            'Use `memory(action="read", ...)` or `read_file` for details.'
        )
    if topic_names:
        lines.append("\nAvailable topic files (read on demand): " + ", ".join(topic_names))
    return "\n".join(lines)


def render_memory_prefix_section(workspace_root: str) -> str:
    """Render static-prefix memory guidance plus bounded project/global indexes."""
    proj_dir = resolve_project_memory_dir(workspace_root)
    glob_dir = global_memory_dir()
    sections: list[str] = [
        render_memory_prompt(
            project_memory_dir=str(proj_dir),
            global_memory_dir=str(glob_dir),
        )
    ]

    proj_topics = list_memory_files(proj_dir)
    proj_block = _format_index_block(
        "Project Memory Index",
        proj_dir / "MEMORY.md",
        extra_topics=proj_topics,
    )
    if proj_block:
        sections.append(proj_block)

    legacy_index = Path(workspace_root) / ".tobi" / "memory" / "INDEX.md"
    legacy_block = _format_index_block("Workspace Memory Index (.tobi)", legacy_index)
    if legacy_block:
        sections.append(legacy_block)

    glob_topics = list_memory_files(glob_dir)
    glob_block = _format_index_block(
        "Global Memory",
        glob_dir / "MEMORY.md",
        extra_topics=glob_topics,
    )
    if glob_block:
        sections.append(glob_block)

    return "\n\n".join(s for s in sections if s)


def _resolve_scope_dir(workspace_root: str | Path, scope: str) -> Path:
    if scope == "project":
        return resolve_project_memory_dir(workspace_root)
    if scope == "global":
        return global_memory_dir()
    raise ValueError(f"invalid scope {scope!r}; expected 'project' or 'global'")


def _resolve_memory_target(base_dir: Path, name: str) -> Path:
    raw = str(name or "").strip()
    if not raw or raw in (".", "..") or "/" in raw or "\\" in raw:
        raise ValueError(f"invalid memory filename: {name!r}")
    if not raw.lower().endswith(".md"):
        raw = f"{raw}.md"
    if not _VALID_MEMORY_NAME_RE.match(raw):
        raise ValueError(f"invalid memory filename: {name!r}")
    target = base_dir / raw
    if target.is_symlink():
        raise ValueError(f"symlinks are not permitted in memory storage: {raw!r}")
    resolved_dir = os.path.normcase(str(base_dir.resolve(strict=False)))
    resolved_parent = os.path.normcase(str(target.resolve(strict=False).parent))
    if resolved_parent != resolved_dir:
        raise ValueError(f"path escapes memory directory: {name!r}")
    return target


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def execute_memory_tool(
    workspace_root: str | Path,
    *,
    action: str,
    scope: str = "project",
    name: str = "",
    content: str = "",
    append: bool = False,
) -> ToolResult:
    """Execute ``memory`` tool operations (``list`` | ``read`` | ``write`` | ``delete``)."""
    act = str(action or "").strip().lower()
    norm_scope = str(scope or "project").strip().lower()

    if act == "list":
        scopes = ("project", "global") if norm_scope == "all" else (norm_scope,)
        lines: list[str] = []
        for sc in scopes:
            if sc not in _VALID_SCOPES:
                return ToolResult(
                    ok=False,
                    error=f"invalid scope: {scope!r} (expected project, global, or all)",
                    exit_code=2,
                    tool_name="memory",
                )
            base_dir = _resolve_scope_dir(workspace_root, sc)
            files = list_memory_files(base_dir)
            lines.append(f"[{sc}] {base_dir}")
            if not files:
                lines.append("  (empty)")
            for f in files:
                try:
                    raw = f.read_text(encoding="utf-8", errors="replace")
                    line_cnt = len(raw.splitlines())
                    size_b = len(raw.encode("utf-8", errors="replace"))
                except OSError:
                    line_cnt, size_b = 0, 0
                lines.append(f"  - {f.name} ({line_cnt} lines, {size_b} B): {f}")
        return ToolResult(ok=True, output="\n".join(lines), tool_name="memory")

    if norm_scope not in _VALID_SCOPES:
        return ToolResult(
            ok=False,
            error=f"invalid scope: {scope!r} (expected 'project' or 'global')",
            exit_code=2,
            tool_name="memory",
        )

    try:
        base_dir = _resolve_scope_dir(workspace_root, norm_scope)
        target = _resolve_memory_target(base_dir, name)
    except ValueError as exc:
        return ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="memory")

    if act == "read":
        if not target.is_file():
            return ToolResult(
                ok=False,
                error=f"memory file not found: {target.name} in {norm_scope} ({target})",
                exit_code=2,
                tool_name="memory",
            )
        text = target.read_text(encoding="utf-8", errors="replace")
        numbered = "\n".join(f"{idx}: {line}" for idx, line in enumerate(text.splitlines(), 1))
        return ToolResult(
            ok=True,
            output=f"# {target} ({norm_scope})\n{numbered}" if numbered else f"# {target} (empty)",
            tool_name="memory",
        )

    if act == "write":
        if not isinstance(content, str) or not content.strip():
            return ToolResult(
                ok=False,
                error="content must be a non-empty string",
                exit_code=2,
                tool_name="memory",
            )
        secret_hit = detect_memory_secret(content)
        if secret_hit:
            return ToolResult(
                ok=False,
                error=(
                    f"refused to write memory: detected {secret_hit}; "
                    "never store credentials or tokens in memory files"
                ),
                exit_code=2,
                tool_name="memory",
            )
        final_text = content
        if append and target.is_file():
            existing = target.read_text(encoding="utf-8", errors="replace")
            if existing and not existing.endswith("\n"):
                existing += "\n"
            final_text = existing + content
        if not final_text.endswith("\n"):
            final_text += "\n"
        combined_secret = detect_memory_secret(final_text)
        if combined_secret:
            return ToolResult(
                ok=False,
                error=f"refused to write memory: detected {combined_secret}",
                exit_code=2,
                tool_name="memory",
            )
        total_bytes = len(final_text.encode("utf-8", errors="replace"))
        if total_bytes > MEMORY_FILE_MAX_BYTES:
            return ToolResult(
                ok=False,
                error=(
                    f"memory file exceeds max size ({total_bytes} > {MEMORY_FILE_MAX_BYTES} B); "
                    "keep MEMORY.md as a compact index and split details into topic files"
                ),
                exit_code=2,
                tool_name="memory",
            )
        _atomic_write_text(target, final_text)
        line_cnt = len(final_text.splitlines())
        msg = (
            f"Saved {norm_scope} memory `{target.name}` ({line_cnt} lines, {total_bytes} B) "
            f"to {target} (disk-only; takes effect in future threads)."
        )
        if target.name.lower() == "memory.md" and (
            line_cnt > MEMORY_INDEX_MAX_LINES or total_bytes > MEMORY_INDEX_MAX_BYTES
        ):
            msg += (
                f" Warning: MEMORY.md exceeds the {MEMORY_INDEX_MAX_LINES}-line / "
                f"{MEMORY_INDEX_MAX_BYTES // 1024} KB startup budget; move details into topic files."
            )
        return ToolResult(ok=True, output=msg, tool_name="memory", is_edit=False)

    if act == "delete":
        if not target.exists():
            return ToolResult(
                ok=False,
                error=f"memory file not found: {target.name} in {norm_scope}",
                exit_code=2,
                tool_name="memory",
            )
        target.unlink()
        return ToolResult(
            ok=True,
            output=f"Deleted {norm_scope} memory `{target.name}` ({target}).",
            tool_name="memory",
            is_edit=False,
        )

    return ToolResult(
        ok=False,
        error=f"unsupported action: {action!r} (expected list, read, write, or delete)",
        exit_code=2,
        tool_name="memory",
    )


def memory_scope_dirs(workspace_root: str | Path) -> dict[str, Any]:
    """Return resolved ``project`` and ``global`` memory directories for inspection."""
    return {
        "project": resolve_project_memory_dir(workspace_root),
        "global": global_memory_dir(),
    }


__all__ = [
    "MEMORY_FILE_MAX_BYTES",
    "MEMORY_INDEX_MAX_BYTES",
    "MEMORY_INDEX_MAX_LINES",
    "detect_memory_secret",
    "execute_memory_tool",
    "global_memory_dir",
    "list_memory_files",
    "memory_scope_dirs",
    "read_bounded_memory_index",
    "render_memory_prefix_section",
    "resolve_git_common_root",
    "resolve_project_memory_dir",
]
