"""Pure-Python grep and glob workspace search tools with .gitignore, caps, and rg fast-path."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..sandbox import subproc
from .fs_tools import (
    ToolResult,
    _format_rel,
    _resolve_roots,
    _root_prefix_for,
    resolve_within,
)

MAX_GREP_MATCHES = 500
MAX_GREP_FILES = 5_000
MAX_GREP_OUTPUT_BYTES = 256_000
MAX_GREP_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_GLOB_RESULTS = 1000
MAX_GLOB_FILES = 20_000
MAX_GLOB_OUTPUT_BYTES = 256_000

_BINARY_SNIFF_BYTES = 8192
_RG_TIMEOUT_S = 15.0
_EXOTIC_LINE_SEPS = ("\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
_DEFAULT_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".pytest_work",
        "dist",
        "dist-electron",
        "build",
        ".mypy_cache",
        ".ruff_cache",
    }
)

# Cache for `rg --no-require-git` capability keyed by resolved rg executable path.
_RG_NO_REQUIRE_GIT_CACHE: dict[str, bool] = {}


@dataclass
class SearchToolResult(ToolResult):
    """``ToolResult`` subclass carrying deterministic search & truncation metadata."""

    truncated: bool = False
    truncation_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the search result including truncation flags and metadata."""
        data = super().to_dict()
        data["truncated"] = self.truncated
        if self.truncation_reason is not None:
            data["truncation_reason"] = self.truncation_reason
        if self.metadata:
            data["metadata"] = dict(self.metadata)
        return data


# ---------------------------------------------------------------------------
# Pure-Python .gitignore parser & scoped matcher
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _GitIgnoreRule:
    base_dir: str  # POSIX relative path from root, "" for root
    negated: bool
    dir_only: bool
    anchored: bool
    regex: re.Pattern[str]

    def matches(self, rel_posix: str, is_dir: bool) -> bool:
        if self.dir_only and not is_dir:
            return False
        if self.base_dir:
            prefix = self.base_dir + "/"
            if not rel_posix.startswith(prefix):
                return False
            sub = rel_posix[len(prefix) :]
        else:
            sub = rel_posix
        if not sub:
            return False
        if self.anchored:
            return self.regex.match(sub) is not None
        # Unanchored pattern matches basename of the path (or any segment via regex)
        basename = sub.rsplit("/", 1)[-1]
        return self.regex.match(basename) is not None


def _strip_unescaped_trailing_spaces(line: str) -> str:
    end = len(line)
    while end > 0 and line[end - 1] == " ":
        # Count preceding backslashes
        bs = 0
        idx = end - 2
        while idx >= 0 and line[idx] == "\\":
            bs += 1
            idx -= 1
        if bs % 2 == 1:
            break
        end -= 1
    return line[:end]


def _gitignore_pattern_to_regex(pattern: str) -> str:
    """Convert a normalized gitignore pattern (no leading/trailing '/') to a regex."""
    out: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "\\":
            if i + 1 < n:
                out.append(re.escape(pattern[i + 1]))
                i += 2
            else:
                out.append(re.escape(ch))
                i += 1
        elif ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                # Handle ** globstar
                prev_is_slash = i == 0 or pattern[i - 1] == "/"
                after = i + 2
                next_is_slash = after < n and pattern[after] == "/"
                if prev_is_slash and next_is_slash:
                    # "**/" matches zero or more directories
                    out.append("(?:[^/]+/)*")
                    i = after + 1
                elif prev_is_slash and after == n:
                    # trailing "/**" or bare "**"
                    out.append(".*")
                    i = after
                else:
                    out.append(".*")
                    i = after
            else:
                out.append("[^/]*")
                i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                if pattern[j] == "\\" and j + 1 < n:
                    j += 2
                else:
                    j += 1
            if j >= n:
                out.append(r"\[")
                i += 1
            else:
                inner = pattern[i + 1 : j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                out.append(f"[{inner}]")
                i = j + 1
        else:
            out.append(re.escape(ch))
            i += 1
    out.append("$")
    return "".join(out)


def _parse_gitignore_lines(lines: list[str], base_dir: str) -> list[_GitIgnoreRule]:
    rules: list[_GitIgnoreRule] = []
    rx_flags = re.IGNORECASE if os.name == "nt" else 0
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            continue
        if line.startswith("#"):
            continue
        line = _strip_unescaped_trailing_spaces(line)
        if not line:
            continue
        negated = False
        if line.startswith("!"):
            negated = True
            line = line[1:]
        elif line.startswith(r"\#") or line.startswith(r"\!"):
            line = line[1:]
        if not line:
            continue
        dir_only = False
        if line.endswith("/") and not line.endswith(r"\/"):
            dir_only = True
            line = line.rstrip("/")
        if not line:
            continue
        anchored = False
        if line.startswith("/"):
            anchored = True
            line = line.lstrip("/")
        elif "/" in line:
            anchored = True
        if not line:
            continue
        try:
            rx = re.compile(_gitignore_pattern_to_regex(line), rx_flags)
        except re.error:
            continue
        rules.append(
            _GitIgnoreRule(
                base_dir=base_dir,
                negated=negated,
                dir_only=dir_only,
                anchored=anchored,
                regex=rx,
            )
        )
    return rules


def _load_gitignore_file(file_path: Path, base_dir: str) -> list[_GitIgnoreRule]:
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _parse_gitignore_lines(text.splitlines(), base_dir)


class _GitIgnoreMatcher:
    """Hierarchical gitignore matcher supporting root and nested ``.gitignore`` files."""

    def __init__(self, rules: tuple[_GitIgnoreRule, ...] = ()) -> None:
        self._rules = rules

    def extend(self, extra_rules: list[_GitIgnoreRule]) -> _GitIgnoreMatcher:
        if not extra_rules:
            return self
        return _GitIgnoreMatcher(self._rules + tuple(extra_rules))

    def is_ignored(self, rel_posix: str, *, is_dir: bool) -> bool:
        ignored = False
        for rule in self._rules:
            if rule.matches(rel_posix, is_dir):
                ignored = not rule.negated
        return ignored

    def __bool__(self) -> bool:
        return bool(self._rules)


def _load_ancestor_gitignore(
    root: Path,
    target_dir: Path,
    *,
    explicit_target: bool = False,
) -> _GitIgnoreMatcher:
    """Load ``.git/info/exclude`` and ancestor ``.gitignore`` files down to ``target_dir``."""
    rules: list[_GitIgnoreRule] = []
    exclude_file = root / ".git" / "info" / "exclude"
    if exclude_file.is_file():
        rules.extend(_load_gitignore_file(exclude_file, ""))

    try:
        rel_parts = target_dir.relative_to(root).parts
    except ValueError:
        rel_parts = ()

    cur = root
    matcher = _GitIgnoreMatcher(tuple(rules))
    # Load root .gitignore first
    root_gi = root / ".gitignore"
    if root_gi.is_file():
        matcher = matcher.extend(_load_gitignore_file(root_gi, ""))

    # Walk down ancestor dirs strictly above target_dir
    for idx, part in enumerate(rel_parts):
        rel_so_far = "/".join(rel_parts[: idx + 1])
        if explicit_target and matcher.is_ignored(rel_so_far, is_dir=True):
            # User explicitly targeted an ignored directory: drop ancestor rules
            # that blocked it, while still honoring nested .gitignore inside target_dir.
            matcher = _GitIgnoreMatcher()
        cur = cur / part
        if idx < len(rel_parts) - 1:
            gi = cur / ".gitignore"
            if gi.is_file():
                matcher = matcher.extend(_load_gitignore_file(gi, rel_so_far))

    return matcher


# ---------------------------------------------------------------------------
# Shared target / skip helpers
# ---------------------------------------------------------------------------


def _search_targets(
    workspace_root: str | Path,
    path: str,
    extra_roots: list[str | Path] | None,
    *,
    allow_outside: bool = False,
) -> tuple[list[Path], list[tuple[Path, int, str, str]]]:
    roots = _resolve_roots(workspace_root, extra_roots)
    target = resolve_within(
        workspace_root,
        path,
        extra_roots=extra_roots,
        _roots=roots,
        allow_outside=allow_outside,
    )
    r_idx, r_name, prefix = _root_prefix_for(roots, target)
    targets: list[tuple[Path, int, str, str]] = [(target, r_idx, r_name, prefix)]
    seen = {target}
    if path in (".", "") and len(roots) > 1:
        for idx in range(1, len(roots)):
            rp = roots[idx]
            if rp not in seen and rp.exists():
                seen.add(rp)
                targets.append((rp, idx, rp.name, ""))
    return roots, targets


def _load_search_config(workspace_root: str | Path) -> dict[str, Any]:
    """Load optional ``[tools.search]`` overrides from user/workspace ``config.toml``."""
    try:
        from ..providers.store import load_config

        cfg = load_config(workspace_root=str(workspace_root), scope="effective")
    except Exception:  # noqa: BLE001
        return {}
    tools_tbl = cfg.get("tools")
    if not isinstance(tools_tbl, dict):
        return {}
    search_tbl = tools_tbl.get("search")
    return dict(search_tbl) if isinstance(search_tbl, dict) else {}


def _cfg_int(cfg: dict[str, Any], key: str, default: int) -> int:
    raw = cfg.get(key)
    if isinstance(raw, bool) or raw is None:
        return default
    try:
        val = int(raw)
        return val if val > 0 else default
    except (TypeError, ValueError):
        return default


def _cfg_float(cfg: dict[str, Any], key: str, default: float) -> float:
    raw = cfg.get(key)
    if isinstance(raw, bool) or raw is None:
        return default
    try:
        val = float(raw)
        return val if val > 0 else default
    except (TypeError, ValueError):
        return default


def _cfg_extra_skip_dirs(cfg: dict[str, Any]) -> frozenset[str]:
    raw = cfg.get("extra_skip_dirs")
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    return frozenset(str(x).strip().strip("/\\") for x in raw if isinstance(x, str) and x.strip())


def _explicit_skip_overrides(
    path: str, base_skip_dirs: frozenset[str] = _DEFAULT_SKIP_DIRS
) -> frozenset[str]:
    if not path or path in (".", "./"):
        return frozenset()
    parts = [p for p in path.replace("\\", "/").split("/") if p and p != "."]
    return frozenset(p for p in parts if p in base_skip_dirs)


def _format_truncation_footer(meta: dict[str, Any]) -> str:
    reason = meta.get("truncation_reason") or "cap_reached"
    parts = [f"reason={reason}"]
    if "matches" in meta:
        parts.append(f"matches={meta['matches']}")
    if "results" in meta:
        parts.append(f"results={meta['results']}")
    if "files_scanned" in meta:
        parts.append(f"files_scanned={meta['files_scanned']}")
    if meta.get("skipped_binary"):
        parts.append(f"skipped_binary={meta['skipped_binary']}")
    if meta.get("skipped_oversized"):
        parts.append(f"skipped_oversized={meta['skipped_oversized']}")
    return f"[truncated: {'; '.join(parts)}]"


# ---------------------------------------------------------------------------
# Ripgrep fast-path (via tobi_harness.sandbox.subproc)
# ---------------------------------------------------------------------------


def _rg_supports_no_require_git(rg_bin: str) -> bool:
    cached = _RG_NO_REQUIRE_GIT_CACHE.get(rg_bin)
    if cached is not None:
        return cached
    try:
        proc = subproc.run_sync([rg_bin, "--help"], timeout=5.0, text=True)
        supported = "--no-require-git" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        supported = False
    _RG_NO_REQUIRE_GIT_CACHE[rg_bin] = supported
    return supported


def _try_rg_grep(
    rg_bin: str,
    roots: list[Path],
    targets: list[tuple[Path, int, str, str]],
    pattern: str,
    *,
    path: str,
    include: str | None,
    ignore_case: bool,
    max_matches: int,
    max_files: int,
    max_output_bytes: int,
    max_file_bytes: int,
    rg_timeout_s: float = _RG_TIMEOUT_S,
    regex: bool,
    skip_dirs: frozenset[str],
) -> SearchToolResult | None:
    """Attempt ripgrep fast-path. Returns ``None`` to fall back to pure Python."""
    # For single-file or explicit-skip-override targets, pure Python handles
    # ancestor/override semantics cleanly and instantaneously.
    if len(targets) != 1:
        return None
    sr, r_idx, r_name, base_prefix = targets[0]
    if not sr.is_dir():
        return None
    root = roots[r_idx]
    explicit_target = path not in (".", "", "./")
    if explicit_target:
        # If target itself is gitignored by an ancestor, pure Python handles override cleanly.
        anc_only = _load_ancestor_gitignore(root, sr, explicit_target=False)
        rel_sr = base_prefix.rstrip("/")
        if rel_sr and anc_only.is_ignored(rel_sr, is_dir=True):
            return None

    has_git_dir = (root / ".git").exists()
    supports_no_req_git = _rg_supports_no_require_git(rg_bin)
    if not has_git_dir and not supports_no_req_git:
        # Without .git and without --no-require-git, rg ignores .gitignore files;
        # fall back to pure Python so .gitignore rules are strictly honored.
        return None

    argv: list[str] = [
        rg_bin,
        "--line-number",
        "--with-filename",
        "--no-heading",
        "--color=never",
        "--no-messages",
        "--sort=path",
        "--max-filesize",
        str(max_file_bytes),
        "--max-count",
        str(max_matches + 1),
    ]
    if supports_no_req_git:
        argv.append("--no-require-git")
    if ignore_case:
        argv.append("-i")
    if not regex:
        argv.append("-F")
    if include:
        argv.extend(["--glob", include])
    for d in sorted(skip_dirs):
        argv.extend(["--glob", f"!{d}/**", "--glob", f"!**/{d}/**"])
    argv.extend(["-e", pattern, "."])

    try:
        proc = subproc.run_sync(argv, cwd=str(sr), timeout=rg_timeout_s, text=True)
    except (OSError, subprocess.SubprocessError):
        return None

    # rg exit codes: 0 = matches, 1 = no matches, 2 = error (e.g. PCRE syntax) -> fallback
    if proc.returncode not in (0, 1):
        return None

    matches: list[dict[str, Any]] = []
    matched_files: set[str] = set()
    rendered_lines: list[str] = []
    output_bytes = 0
    truncated = False
    truncation_reason: str | None = None

    raw_out = proc.stdout or ""
    for raw_line in raw_out.splitlines():
        if not raw_line:
            continue
        # Parse `<rel_path>:<line_no>:<text>` (handle Windows paths normalized to POSIX)
        # Note: rg invoked with `.` emits `./path:line:text` or `path:line:text`.
        first_colon = raw_line.find(":")
        if first_colon <= 0:
            continue
        second_colon = raw_line.find(":", first_colon + 1)
        if second_colon <= first_colon:
            continue
        file_part = raw_line[:first_colon].replace("\\", "/")
        if file_part.startswith("./"):
            file_part = file_part[2:]
        line_part = raw_line[first_colon + 1 : second_colon]
        try:
            lineno = int(line_part)
        except ValueError:
            continue
        text_part = raw_line[second_colon + 1 :][:400]
        rel_disp = _format_rel(r_idx, r_name, f"{base_prefix}{file_part}")

        if rel_disp not in matched_files and len(matched_files) >= max_files:
            truncated = True
            truncation_reason = "max_files"
            break
        if len(matches) >= max_matches:
            truncated = True
            truncation_reason = "max_matches"
            break

        formatted = f"{rel_disp}:{lineno}: {text_part}"
        line_bytes = len(formatted.encode("utf-8")) + (1 if rendered_lines else 0)
        if rendered_lines and output_bytes + line_bytes > max_output_bytes:
            truncated = True
            truncation_reason = "max_output_bytes"
            break
        if not rendered_lines and line_bytes > max_output_bytes:
            formatted = formatted.encode("utf-8")[:max_output_bytes].decode(
                "utf-8", errors="ignore"
            )
            rendered_lines.append(formatted)
            output_bytes = len(formatted.encode("utf-8"))
            matches.append({"file": rel_disp, "line": lineno, "text": text_part})
            matched_files.add(rel_disp)
            truncated = True
            truncation_reason = "max_output_bytes"
            break

        rendered_lines.append(formatted)
        output_bytes += line_bytes
        matches.append({"file": rel_disp, "line": lineno, "text": text_part})
        matched_files.add(rel_disp)

    meta: dict[str, Any] = {
        "backend": "rg",
        "truncated": truncated,
        "truncation_reason": truncation_reason,
        "matches": len(matches),
        "matched_files": len(matched_files),
        "output_bytes": output_bytes,
        "caps": {
            "max_matches": max_matches,
            "max_files": max_files,
            "max_output_bytes": max_output_bytes,
            "max_file_bytes": max_file_bytes,
        },
    }
    rendered = "\n".join(rendered_lines)
    if truncated:
        footer = _format_truncation_footer(meta)
        rendered = f"{rendered}\n{footer}" if rendered else footer

    return SearchToolResult(
        ok=True,
        output=rendered,
        tool_name="grep",
        file_paths=sorted(matched_files),
        raw_stdout=str(len(matches)),
        truncated=truncated,
        truncation_reason=truncation_reason,
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# grep
# ---------------------------------------------------------------------------


def grep(
    workspace_root: str | Path,
    pattern: str,
    *,
    path: str = ".",
    include: str | None = None,
    ignore_case: bool = False,
    max_matches: int | None = None,
    max_files: int | None = None,
    max_output_bytes: int | None = None,
    max_file_bytes: int | None = None,
    rg_timeout_s: float | None = None,
    regex: bool = True,
    extra_roots: list[str | Path] | None = None,
    use_rg: bool | None = None,
    allow_outside: bool = False,
) -> ToolResult:
    """Search workspace files via ``rg`` (when available) or pure-Python ``.gitignore`` walk."""
    roots, targets = _search_targets(workspace_root, path, extra_roots, allow_outside=allow_outside)
    search_cfg = _load_search_config(workspace_root)
    eff_max_matches = max(
        1,
        int(max_matches)
        if max_matches is not None
        else _cfg_int(search_cfg, "max_matches", MAX_GREP_MATCHES),
    )
    eff_max_files = max(
        1,
        int(max_files)
        if max_files is not None
        else _cfg_int(search_cfg, "max_files", MAX_GREP_FILES),
    )
    eff_max_output_bytes = max(
        64,
        int(max_output_bytes)
        if max_output_bytes is not None
        else _cfg_int(search_cfg, "max_output_bytes", MAX_GREP_OUTPUT_BYTES),
    )
    eff_max_file_bytes = max(
        1,
        int(max_file_bytes)
        if max_file_bytes is not None
        else _cfg_int(search_cfg, "max_file_bytes", MAX_GREP_FILE_BYTES),
    )
    eff_rg_timeout_s = max(
        0.5,
        float(rg_timeout_s)
        if rg_timeout_s is not None
        else _cfg_float(search_cfg, "rg_timeout_s", _RG_TIMEOUT_S),
    )
    max_matches = eff_max_matches
    max_files = eff_max_files
    max_output_bytes = eff_max_output_bytes
    max_file_bytes = eff_max_file_bytes

    flags = re.IGNORECASE if ignore_case else 0
    try:
        rx = re.compile(pattern if regex else re.escape(pattern), flags)
    except re.error as exc:
        return SearchToolResult(ok=False, error=f"bad regex: {exc}", exit_code=2, tool_name="grep")

    base_skip_dirs = _DEFAULT_SKIP_DIRS | _cfg_extra_skip_dirs(search_cfg)
    explicit_overrides = _explicit_skip_overrides(path, base_skip_dirs)
    skip_dirs = base_skip_dirs - explicit_overrides

    # Try ripgrep fast-path when available (and not explicitly disabled or requiring exact
    # scanned-file cap below default).
    want_rg = (use_rg is not False) and (max_files >= MAX_GREP_FILES or use_rg is True)
    if want_rg:
        rg_bin = shutil.which("rg")
        if rg_bin:
            rg_res = _try_rg_grep(
                rg_bin,
                roots,
                targets,
                pattern,
                path=path,
                include=include,
                ignore_case=ignore_case,
                max_matches=max_matches,
                max_files=max_files,
                max_output_bytes=max_output_bytes,
                max_file_bytes=max_file_bytes,
                rg_timeout_s=eff_rg_timeout_s,
                regex=regex,
                skip_dirs=skip_dirs,
            )
            if rg_res is not None:
                return rg_res

    inc_rx: re.Pattern[str] | None = None
    if include:
        inc_rx = re.compile(fnmatch.translate(os.path.normcase(include)))
    normcase = os.path.normcase

    use_whole_prefilter = (not regex) or (
        "^" not in pattern and "$" not in pattern and "\\A" not in pattern and "\\Z" not in pattern
    )

    matches: list[dict[str, Any]] = []
    rendered_lines: list[str] = []
    output_bytes = 0
    files_scanned = 0
    skipped_binary = 0
    skipped_oversized = 0
    skipped_ignored = 0
    truncated = False
    truncation_reason: str | None = None
    rx_search = rx.search

    def _record_match(rel_display: str, lineno: int, line_text: str) -> bool:
        """Append a match; return True if any cap is hit and scanning must stop."""
        nonlocal output_bytes, truncated, truncation_reason
        if len(matches) >= max_matches:
            truncated = True
            truncation_reason = "max_matches"
            return True
        clipped = line_text[:400]
        formatted = f"{rel_display}:{lineno}: {clipped}"
        line_bytes = len(formatted.encode("utf-8")) + (1 if rendered_lines else 0)
        if rendered_lines and output_bytes + line_bytes > max_output_bytes:
            truncated = True
            truncation_reason = "max_output_bytes"
            return True
        if not rendered_lines and line_bytes > max_output_bytes:
            formatted = formatted.encode("utf-8")[:max_output_bytes].decode(
                "utf-8", errors="ignore"
            )
            rendered_lines.append(formatted)
            output_bytes = len(formatted.encode("utf-8"))
            matches.append({"file": rel_display, "line": lineno, "text": clipped})
            truncated = True
            truncation_reason = "max_output_bytes"
            return True
        rendered_lines.append(formatted)
        output_bytes += line_bytes
        matches.append({"file": rel_display, "line": lineno, "text": clipped})
        return False

    def _scan_file(fs_path: str | Path, rel_display: str, file_size: int | None = None) -> bool:
        nonlocal files_scanned, skipped_binary, skipped_oversized, truncated, truncation_reason
        if files_scanned >= max_files:
            truncated = True
            truncation_reason = "max_files"
            return True
        try:
            if file_size is None:
                file_size = os.stat(fs_path).st_size
            if file_size > max_file_bytes:
                skipped_oversized += 1
                return False
            files_scanned += 1
            with open(fs_path, "rb") as fh:
                head = fh.read(_BINARY_SNIFF_BYTES)
                if b"\x00" in head:
                    skipped_binary += 1
                    return False
                if len(head) < _BINARY_SNIFF_BYTES:
                    raw = head
                else:
                    remaining = max(0, max_file_bytes - len(head))
                    tail = fh.read(remaining + 1)
                    if len(tail) > remaining:
                        skipped_oversized += 1
                        return False
                    raw = head + tail
            text = raw.decode("utf-8", errors="replace")
            if use_whole_prefilter and not rx_search(text):
                return False
            for lineno, line in enumerate(text.splitlines(), 1):
                if rx_search(line):
                    if _record_match(rel_display, lineno, line):
                        return True
        except OSError:
            return False
        return False

    explicit_target = path not in (".", "", "./")
    for sr, r_idx, r_name, base_prefix in targets:
        if sr.is_file():
            rel_disp = _format_rel(r_idx, r_name, base_prefix.rstrip("/"))
            if _scan_file(sr, rel_disp):
                break
            continue
        if not sr.is_dir():
            continue

        root = roots[r_idx]
        init_matcher = _load_ancestor_gitignore(root, sr, explicit_target=explicit_target)
        # stack elements: (dir_path_str, rel_prefix_with_trailing_slash_or_empty, matcher)
        stack: list[tuple[str, str, _GitIgnoreMatcher]] = [(str(sr), base_prefix, init_matcher)]
        done = False
        while stack and not done:
            cur_dir, rel_prefix, matcher = stack.pop()
            # Load nested .gitignore for this directory (root .gitignore already loaded for root)
            rel_dir = rel_prefix.rstrip("/")
            if rel_dir or cur_dir != str(root):
                gi_path = Path(cur_dir) / ".gitignore"
                if gi_path.is_file():
                    matcher = matcher.extend(_load_gitignore_file(gi_path, rel_dir))

            try:
                with os.scandir(cur_dir) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                continue

            subdirs: list[tuple[str, str, _GitIgnoreMatcher]] = []
            for ent in entries:
                name = ent.name
                try:
                    is_symlink = ent.is_symlink()
                    is_dir = ent.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                rel_posix = f"{rel_prefix}{name}"
                if is_dir:
                    if name in skip_dirs:
                        continue
                    if matcher and matcher.is_ignored(rel_posix, is_dir=True):
                        skipped_ignored += 1
                        continue
                    subdirs.append((ent.path, f"{rel_posix}/", matcher))
                else:
                    if is_symlink and not allow_outside:
                        continue
                    if matcher and matcher.is_ignored(rel_posix, is_dir=False):
                        skipped_ignored += 1
                        continue
                    if inc_rx is not None and not inc_rx.match(normcase(name)):
                        continue
                    try:
                        st = ent.stat(follow_symlinks=False)
                        sz: int | None = st.st_size
                    except OSError:
                        sz = None
                    rel_disp = _format_rel(r_idx, r_name, rel_posix)
                    if _scan_file(ent.path, rel_disp, sz):
                        done = True
                        break
            if not done and subdirs:
                for sd in reversed(subdirs):
                    stack.append(sd)
        if truncated:
            break

    file_paths = sorted({m["file"] for m in matches})
    meta: dict[str, Any] = {
        "backend": "python",
        "truncated": truncated,
        "truncation_reason": truncation_reason,
        "matches": len(matches),
        "matched_files": len(file_paths),
        "files_scanned": files_scanned,
        "skipped_binary": skipped_binary,
        "skipped_oversized": skipped_oversized,
        "skipped_ignored": skipped_ignored,
        "output_bytes": output_bytes,
        "caps": {
            "max_matches": max_matches,
            "max_files": max_files,
            "max_output_bytes": max_output_bytes,
            "max_file_bytes": max_file_bytes,
        },
    }
    rendered = "\n".join(rendered_lines)
    if truncated:
        footer = _format_truncation_footer(meta)
        rendered = f"{rendered}\n{footer}" if rendered else footer

    return SearchToolResult(
        ok=True,
        output=rendered,
        tool_name="grep",
        file_paths=file_paths,
        raw_stdout=str(len(matches)),
        truncated=truncated,
        truncation_reason=truncation_reason,
        metadata=meta,
    )


# ---------------------------------------------------------------------------
# glob
# ---------------------------------------------------------------------------


def _glob_segment_to_regex(seg: str) -> str:
    out: list[str] = []
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and seg[j] in ("!", "^"):
                j += 1
            if j < n and seg[j] == "]":
                j += 1
            while j < n and seg[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
                i += 1
            else:
                inner = seg[i + 1 : j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                out.append(f"[{inner}]")
                i = j + 1
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


def _compile_glob_spec(
    pattern: str,
    *,
    base_skip_dirs: frozenset[str] = _DEFAULT_SKIP_DIRS,
) -> tuple[list[str], re.Pattern[str], bool, int | None, frozenset[str]]:
    norm = pattern.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    raw_parts = [p for p in norm.split("/") if p and p != "."]
    prefix_parts: list[str] = []
    idx = 0
    while idx < len(raw_parts):
        seg = raw_parts[idx]
        if seg == "**" or any(c in seg for c in ("*", "?", "[")):
            break
        prefix_parts.append(seg)
        idx += 1
    rem_parts = raw_parts[idx:]
    explicit_allowed = frozenset(p for p in raw_parts if p in base_skip_dirs)

    if not rem_parts:
        rx_flags = re.IGNORECASE if os.name == "nt" else 0
        return prefix_parts, re.compile(r"^$", rx_flags), False, 0, explicit_allowed

    collapsed: list[str] = []
    for seg in rem_parts:
        if seg == "**" and collapsed and collapsed[-1] == "**":
            continue
        collapsed.append(seg)

    has_globstar = "**" in collapsed
    max_depth: int | None = None if has_globstar else (len(collapsed) - 1)

    regex_parts: list[str] = ["^"]
    n_seg = len(collapsed)
    for i, seg in enumerate(collapsed):
        if seg == "**":
            if i < n_seg - 1:
                regex_parts.append("(?:[^/]+/)*")
            else:
                regex_parts.append(".*")
        else:
            regex_parts.append(_glob_segment_to_regex(seg))
            if i < n_seg - 1:
                regex_parts.append("/")
    regex_parts.append("$")
    rx_flags = re.IGNORECASE if os.name == "nt" else 0
    return (
        prefix_parts,
        re.compile("".join(regex_parts), rx_flags),
        has_globstar,
        max_depth,
        explicit_allowed,
    )


def glob(
    workspace_root: str | Path,
    pattern: str,
    *,
    path: str = ".",
    max_results: int | None = None,
    max_files: int | None = None,
    max_output_bytes: int | None = None,
    extra_roots: list[str | Path] | None = None,
    allow_outside: bool = False,
) -> ToolResult:
    """List workspace-confined files matching ``pattern`` while honoring ``.gitignore`` and caps."""
    roots, targets = _search_targets(workspace_root, path, extra_roots, allow_outside=allow_outside)
    search_cfg = _load_search_config(workspace_root)
    max_results = max(
        1,
        int(max_results)
        if max_results is not None
        else _cfg_int(search_cfg, "max_results", MAX_GLOB_RESULTS),
    )
    max_files = max(
        1,
        int(max_files)
        if max_files is not None
        else _cfg_int(search_cfg, "max_files", MAX_GLOB_FILES),
    )
    max_output_bytes = max(
        64,
        int(max_output_bytes)
        if max_output_bytes is not None
        else _cfg_int(search_cfg, "max_output_bytes", MAX_GLOB_OUTPUT_BYTES),
    )

    base_skip_dirs = _DEFAULT_SKIP_DIRS | _cfg_extra_skip_dirs(search_cfg)
    prefix_parts, rx, has_globstar, max_depth, explicit_allowed = _compile_glob_spec(
        pattern, base_skip_dirs=base_skip_dirs
    )
    explicit_path_overrides = _explicit_skip_overrides(path, base_skip_dirs)
    skip_dirs = base_skip_dirs - explicit_allowed - explicit_path_overrides
    lit_prefix = "/".join(prefix_parts)
    explicit_target = path not in (".", "", "./") or bool(prefix_parts)

    out: list[str] = []
    output_bytes = 0
    files_scanned = 0
    skipped_ignored = 0
    truncated = False
    truncation_reason: str | None = None

    def _add_result(item: str) -> bool:
        nonlocal output_bytes, truncated, truncation_reason
        if len(out) >= max_results:
            truncated = True
            truncation_reason = "max_results"
            return True
        item_bytes = len(item.encode("utf-8")) + (1 if out else 0)
        if out and output_bytes + item_bytes > max_output_bytes:
            truncated = True
            truncation_reason = "max_output_bytes"
            return True
        out.append(item)
        output_bytes += item_bytes
        return False

    for sr, r_idx, r_name, base_prefix in targets:
        start_dir = sr.joinpath(*prefix_parts) if prefix_parts else sr
        if not start_dir.exists():
            continue
        start_prefix = f"{base_prefix}{lit_prefix}/" if lit_prefix else base_prefix

        if not prefix_parts and rx.pattern != "^$" and not start_dir.is_dir():
            continue
        if rx.pattern == "^$":
            if start_dir.exists():
                rel_s = f"{base_prefix}{lit_prefix}" if lit_prefix else base_prefix.rstrip("/")
                if rel_s:
                    if _add_result(_format_rel(r_idx, r_name, rel_s)):
                        break
            continue

        if not start_dir.is_dir():
            continue

        root = roots[r_idx]
        init_matcher = _load_ancestor_gitignore(root, start_dir, explicit_target=explicit_target)
        stack: list[tuple[str, str, int, _GitIgnoreMatcher]] = [
            (str(start_dir), "", 0, init_matcher)
        ]
        done = False
        while stack and not done:
            cur_dir, rel_sub, depth, matcher = stack.pop()
            rel_dir_from_root = (
                f"{start_prefix}{rel_sub}".rstrip("/") if rel_sub else start_prefix.rstrip("/")
            )
            if rel_dir_from_root or cur_dir != str(root):
                gi_path = Path(cur_dir) / ".gitignore"
                if gi_path.is_file():
                    matcher = matcher.extend(_load_gitignore_file(gi_path, rel_dir_from_root))

            try:
                with os.scandir(cur_dir) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                continue

            subdirs: list[tuple[str, str, int, _GitIgnoreMatcher]] = []
            for ent in entries:
                if files_scanned >= max_files:
                    truncated = True
                    truncation_reason = "max_files"
                    done = True
                    break
                files_scanned += 1
                name = ent.name
                rel_local = f"{rel_sub}/{name}" if rel_sub else name
                rel_from_root = f"{start_prefix}{rel_local}"
                try:
                    is_dir = ent.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    if name in skip_dirs:
                        continue
                    if matcher and matcher.is_ignored(rel_from_root, is_dir=True):
                        skipped_ignored += 1
                        continue
                    if rx.match(rel_local):
                        if _add_result(_format_rel(r_idx, r_name, rel_from_root)):
                            done = True
                            break
                    if has_globstar or (max_depth is not None and depth < max_depth):
                        subdirs.append((ent.path, rel_local, depth + 1, matcher))
                else:
                    if matcher and matcher.is_ignored(rel_from_root, is_dir=False):
                        skipped_ignored += 1
                        continue
                    if rx.match(rel_local):
                        if _add_result(_format_rel(r_idx, r_name, rel_from_root)):
                            done = True
                            break
            if not done and subdirs:
                for sd in reversed(subdirs):
                    stack.append(sd)
        if truncated:
            break

    out.sort()
    meta: dict[str, Any] = {
        "backend": "python",
        "truncated": truncated,
        "truncation_reason": truncation_reason,
        "results": len(out),
        "files_scanned": files_scanned,
        "skipped_ignored": skipped_ignored,
        "output_bytes": output_bytes,
        "caps": {
            "max_results": max_results,
            "max_files": max_files,
            "max_output_bytes": max_output_bytes,
        },
    }
    rendered = "\n".join(out)
    if truncated:
        footer = _format_truncation_footer(meta)
        rendered = f"{rendered}\n{footer}" if rendered else footer

    return SearchToolResult(
        ok=True,
        output=rendered,
        tool_name="glob",
        file_paths=out,
        raw_stdout=str(len(out)),
        truncated=truncated,
        truncation_reason=truncation_reason,
        metadata=meta,
    )
