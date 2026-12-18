"""Pure-Python apply_patch with unified diff and search/replace fallback."""

from __future__ import annotations

import difflib
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .fs_tools import ToolResult, _rel_with_roots, _resolve_roots, resolve_within

_HUNK_HDR_RE = re.compile(r"^@@ -(\d+)(,\d+)? \+(\d+)(,\d+)? @@")
_SR_START_RE = re.compile(r"^(<{7,})(?:\s*SEARCH)?\s*$")
_HUNK_LINE_WINDOW = 15
_CLOSEST_MIN_RATIO = 0.25


@dataclass
class PatchHunk:
    """Single search/replace or unified-diff hunk with an optional 1-based start hint."""

    old: str
    new: str
    old_start: int | None = None


def _parse_unified_diff(patch: str) -> tuple[list[PatchHunk], bool]:
    """Parse unified diff hunks (supporting both existing-file edits and new files)."""
    lines = patch.replace("\r\n", "\n").splitlines()
    has_unified_markers = any(ln.startswith(("@@ ", "--- ", "+++ ", "diff --git ")) for ln in lines)
    if not has_unified_markers:
        return [], False

    hunks: list[PatchHunk] = []
    old_lines: list[str] = []
    new_lines: list[str] = []
    cur_old_start: int | None = None
    in_hunk = False
    no_trailing_nl = False

    def _flush() -> None:
        nonlocal old_lines, new_lines, cur_old_start
        if old_lines or new_lines:
            hunks.append(
                PatchHunk(
                    "\n".join(old_lines),
                    "\n".join(new_lines),
                    old_start=cur_old_start,
                )
            )
        old_lines = []
        new_lines = []
        cur_old_start = None

    for i, ln in enumerate(lines):
        if ln.startswith("@@"):
            _flush()
            m = _HUNK_HDR_RE.match(ln)
            cur_old_start = int(m.group(1)) if m else None
            in_hunk = True
            continue
        if ln.startswith(
            (
                "diff --git ",
                "index ",
                "new file mode ",
                "deleted file mode ",
                "old mode ",
                "new mode ",
                "--- ",
                "+++ ",
            )
        ):
            if in_hunk and ln.startswith(("diff --git ", "--- ")):
                _flush()
                in_hunk = False
            continue
        if ln.startswith("\\ No newline at end of file"):
            no_trailing_nl = True
            continue
        if ln.startswith("+"):
            in_hunk = True
            new_lines.append(ln[1:])
        elif ln.startswith("-"):
            in_hunk = True
            old_lines.append(ln[1:])
        elif ln.startswith(" "):
            in_hunk = True
            txt = ln[1:]
            old_lines.append(txt)
            new_lines.append(txt)
        elif not ln and in_hunk:
            # Handle blank context lines where a generator omitted the leading space.
            if i + 1 < len(lines) and not lines[i + 1].startswith(("@@", "--- ", "diff --git ")):
                old_lines.append("")
                new_lines.append("")
    _flush()
    return hunks, no_trailing_nl


def _choose_sr_separator(
    body: list[str],
    sep_indices: list[int],
    original: str | None,
) -> int:
    """Pick the true ``=======`` separator when SEARCH/REPLACE content also contains ``=======``."""
    if len(sep_indices) == 1 or original is None:
        return sep_indices[0]
    exact_unique: list[int] = []
    exact_any: list[int] = []
    for pos in sep_indices:
        candidate_old = "\n".join(body[:pos])
        if not candidate_old:
            continue
        count = original.count(candidate_old)
        if count == 1:
            exact_unique.append(pos)
        elif count > 1:
            exact_any.append(pos)
    if exact_unique:
        return exact_unique[-1]
    if exact_any:
        return exact_any[-1]
    return sep_indices[0]


def _parse_search_replace_blocks(
    lines: list[str],
    original: str | None = None,
) -> list[PatchHunk]:
    """Parse top-level ``<<<<<<< SEARCH / ======= / >>>>>>> REPLACE`` blocks.

    Matches column-0 markers only (never indented content lines), supports
    extended fence lengths (>= 7 chars), and disambiguates literal ``=======``
    lines inside the SEARCH section against ``original`` when available.
    """
    hunks: list[PatchHunk] = []
    i = 0
    n = len(lines)
    while i < n:
        m = _SR_START_RE.match(lines[i])
        if not m:
            i += 1
            continue
        fence_len = len(m.group(1))
        sep_marker = "=" * fence_len
        end_re = re.compile(rf"^>{{{fence_len}}}(?!>)(?:\s*REPLACE)?\s*$")
        i += 1
        body_start = i
        end_idx = -1
        while i < n:
            if end_re.match(lines[i]):
                end_idx = i
                break
            i += 1
        body = lines[body_start : end_idx if end_idx >= 0 else n]
        sep_indices = [idx for idx, ln in enumerate(body) if ln.rstrip() == sep_marker]
        if sep_indices:
            sep = _choose_sr_separator(body, sep_indices, original)
            hunks.append(PatchHunk("\n".join(body[:sep]), "\n".join(body[sep + 1 :])))
        else:
            hunks.append(PatchHunk("\n".join(body), ""))
        i = (end_idx + 1) if end_idx >= 0 else n
    return hunks


def _parse_simple_patch(
    patch: str,
    *,
    original: str | None = None,
) -> tuple[str | None, list[PatchHunk], bool]:
    """Parse ``<<<<<<< SEARCH / ======= / >>>>>>> REPLACE`` blocks or unified diffs."""
    hunks: list[PatchHunk] = []
    file_path: str | None = None
    no_trailing_nl = False
    lines = patch.replace("\r\n", "\n").splitlines()
    for ln in lines:
        if ln.startswith("+++ "):
            tgt = ln[4:].strip()
            if tgt.startswith("b/"):
                tgt = tgt[2:]
            file_path = tgt.split("\t")[0]
            break

    first_nonempty = next((ln for ln in lines if ln.strip()), "")
    starts_like_unified = first_nonempty.startswith(("diff --git ", "--- ", "+++ ", "@@ "))
    has_unified = any(ln.startswith("@@") for ln in lines) or (
        any(ln.startswith("--- ") for ln in lines) and any(ln.startswith("+++ ") for ln in lines)
    )
    has_sr = any(_SR_START_RE.match(ln) for ln in lines)

    if starts_like_unified and has_unified:
        hunks, no_trailing_nl = _parse_unified_diff(patch)
    elif has_sr:
        hunks = _parse_search_replace_blocks(lines, original=original)
    elif has_unified:
        hunks, no_trailing_nl = _parse_unified_diff(patch)
    return file_path, hunks, no_trailing_nl


def _unified_diff_fast(
    original: str,
    new_text: str,
    rel: str,
) -> str:
    orig_lines = original.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    n_orig = len(orig_lines)
    n_new = len(new_lines)
    if n_orig <= 2000 or n_new <= 2000:
        return "".join(
            difflib.unified_diff(
                orig_lines,
                new_lines,
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
            )
        )
    min_len = min(n_orig, n_new)
    pref = 0
    while pref < min_len and orig_lines[pref] == new_lines[pref]:
        pref += 1
    suff = 0
    max_suff = min_len - pref
    while suff < max_suff and orig_lines[n_orig - 1 - suff] == new_lines[n_new - 1 - suff]:
        suff += 1
    ctx_lo = max(0, pref - 3)
    trim_tail = max(0, suff - 3)
    diff_gen = difflib.unified_diff(
        orig_lines[ctx_lo : n_orig - trim_tail],
        new_lines[ctx_lo : n_new - trim_tail],
        fromfile=f"a/{rel}",
        tofile=f"b/{rel}",
    )
    if ctx_lo == 0:
        return "".join(diff_gen)
    out: list[str] = []
    for ln in diff_gen:
        if ln.startswith("@@ "):
            m = _HUNK_HDR_RE.match(ln)
            if m:
                old_s = int(m.group(1)) + ctx_lo
                new_s = int(m.group(3)) + ctx_lo
                old_c = m.group(2) or ""
                new_c = m.group(4) or ""
                ln = f"@@ -{old_s}{old_c} +{new_s}{new_c} @@{ln[m.end() :]}"
        out.append(ln)
    return "".join(out)


def _find_all_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """Return ``[(char_offset, line_no_1based), ...]`` for every match of ``needle`` in ``text``."""
    if not needle:
        return []
    matches: list[tuple[int, int]] = []
    start = 0
    while True:
        pos = text.find(needle, start)
        if pos == -1:
            break
        line_no = text.count("\n", 0, pos) + 1
        matches.append((pos, line_no))
        start = pos + 1
    return matches


def _preview_text(text: str, *, max_lines: int = 4, max_chars: int = 200) -> str:
    lines = text.splitlines()
    if not lines:
        return repr(text)
    head = "\n".join(f"  {ln}" for ln in lines[:max_lines])
    if len(lines) > max_lines:
        head += f"\n  ... ({len(lines) - max_lines} more line(s))"
    if len(head) > max_chars:
        head = head[:max_chars] + "..."
    return head


def _find_closest_region(
    text: str,
    needle: str,
    *,
    hint_line: int | None = None,
    max_lines_preview: int = 8,
) -> tuple[int, int, float, str] | None:
    """Locate the line window in ``text`` most similar to ``needle`` for mismatch diagnostics."""
    file_lines = text.splitlines()
    needle_lines = needle.splitlines()
    if not file_lines or not needle_lines:
        return None

    win = len(needle_lines)
    cmp_win = min(win, 20)
    needle_sample = "\n".join(needle_lines[:cmp_win])[:1200]
    if not needle_sample:
        return None

    if len(file_lines) <= cmp_win:
        candidate_starts: list[int] | range = [0]
        eff_cmp_win = len(file_lines)
    else:
        eff_cmp_win = cmp_win
        num_windows = len(file_lines) - eff_cmp_win + 1
        if num_windows <= 2000:
            candidate_starts = range(num_windows)
        else:
            picked: set[int] = set()
            if hint_line is not None and hint_line >= 1:
                lo = max(0, hint_line - 1 - 200)
                hi = min(num_windows, hint_line - 1 + 200)
                picked.update(range(lo, hi))
            anchors = {ln.strip() for ln in needle_lines[:5] if len(ln.strip()) >= 4}
            if anchors:
                for idx, fln in enumerate(file_lines):
                    if fln.strip() in anchors:
                        start_i = min(idx, num_windows - 1)
                        picked.add(start_i)
                        if len(picked) >= 1500:
                            break
            stride = max(1, num_windows // 500)
            picked.update(range(0, num_windows, stride))
            candidate_starts = sorted(picked)

    sm = difflib.SequenceMatcher(None, "", needle_sample)
    best_ratio = 0.0
    best_idx = -1
    for i in candidate_starts:
        cand = "\n".join(file_lines[i : i + eff_cmp_win])[:1200]
        sm.set_seq1(cand)
        if sm.real_quick_ratio() <= best_ratio:
            continue
        if sm.quick_ratio() <= best_ratio:
            continue
        ratio = sm.ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_idx = i

    if best_idx < 0 or best_ratio < _CLOSEST_MIN_RATIO:
        return None

    c_start = best_idx + 1
    c_end = min(len(file_lines), best_idx + win)
    region_lines = file_lines[best_idx:c_end]
    shown = region_lines[:max_lines_preview]
    snippet_parts = [f"  {c_start + off}: {ln}" for off, ln in enumerate(shown)]
    if len(region_lines) > max_lines_preview:
        snippet_parts.append(f"  ... ({len(region_lines) - max_lines_preview} more line(s))")
    return c_start, c_end, best_ratio, "\n".join(snippet_parts)


def _select_hunk_match(
    matches: list[tuple[int, int]],
    old_start: int | None,
    prior_edits: list[tuple[int, int]],
) -> tuple[int, int] | None:
    """Resolve a unique ``(char_offset, line_no)`` or return ``None`` if ambiguous."""
    if len(matches) == 1:
        return matches[0]
    if not matches or old_start is None or old_start < 1:
        return None
    drift = sum(delta for orig_ln, delta in prior_edits if orig_ln < old_start)
    expected_line = max(1, old_start + drift)
    nearby = [
        (off, ln, abs(ln - expected_line))
        for off, ln in matches
        if abs(ln - expected_line) <= _HUNK_LINE_WINDOW
    ]
    if not nearby:
        return None
    min_dist = min(dist for _, _, dist in nearby)
    best = [(off, ln) for off, ln, dist in nearby if dist == min_dist]
    if len(best) == 1:
        return best[0]
    return None


def apply_patch(
    workspace_root: str | Path,
    path: str,
    patch: str,
    *,
    encoding: str = "text",
    extra_roots: list[str | Path] | None = None,
    readonly_roots: list[str | Path] | None = None,
    expected_sha256: str | None = None,
    allow_outside: bool = False,
) -> ToolResult:
    """Atomically apply SEARCH/REPLACE or unified-diff hunks (or create a new file).

    All hunks are validated and applied in memory before writing; mismatches,
    ambiguous matches, or stale ``expected_sha256`` fingerprints abort cleanly
    without modifying the file on disk.
    """
    roots = _resolve_roots(workspace_root, extra_roots)
    target = resolve_within(
        workspace_root,
        path,
        extra_roots=extra_roots,
        _roots=roots,
        allow_outside=allow_outside,
    )
    rel = _rel_with_roots(roots, target)
    for ro in readonly_roots or ():
        if not str(ro or "").strip():
            continue
        try:
            target.relative_to(Path(ro).resolve())
            return ToolResult(
                ok=False,
                error=f"read-only project folder: {path}",
                exit_code=1,
                tool_name="apply_patch",
                is_edit=True,
                file_paths=[rel],
            )
        except ValueError:
            continue
    existed = target.exists()
    original = ""
    if existed:
        raw_bytes = target.read_bytes()
        if expected_sha256 is not None:
            current_sha = hashlib.sha256(raw_bytes).hexdigest()
            if current_sha != expected_sha256:
                return ToolResult(
                    ok=False,
                    error=(
                        f"File {rel} changed on disk since last read (stale sha256); "
                        "call read_file again before patching."
                    ),
                    exit_code=1,
                    tool_name="apply_patch",
                    is_edit=True,
                    file_paths=[rel],
                )
        original = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")

    _fp, hunks, no_trailing_nl = _parse_simple_patch(patch, original=original)
    new_text = original
    applied = 0
    prior_edits: list[tuple[int, int]] = []

    def _fail(msg: str) -> ToolResult:
        return ToolResult(
            ok=False,
            error=msg,
            exit_code=1,
            tool_name="apply_patch",
            is_edit=True,
            file_paths=[rel],
        )

    for idx, h in enumerate(hunks, start=1):
        if h.old == "":
            if new_text == "":
                new_text = h.new + (
                    "\n" if h.new and not h.new.endswith("\n") and not no_trailing_nl else ""
                )
                prior_edits.append((1, new_text.count("\n")))
                applied += 1
                continue
            return _fail(
                f"hunk #{idx} of {len(hunks)} has empty search block for non-empty file {rel}; "
                "include surrounding context to anchor the insertion"
            )

        matches = _find_all_occurrences(new_text, h.old)
        if not matches:
            hint_line = None
            if h.old_start is not None and h.old_start >= 1:
                drift = sum(delta for orig_ln, delta in prior_edits if orig_ln < h.old_start)
                hint_line = max(1, h.old_start + drift)
            closest = _find_closest_region(new_text, h.old, hint_line=hint_line)
            parts = [
                f"hunk #{idx} of {len(hunks)} failed to match current content of {rel}",
                f"expected:\n{_preview_text(h.old)}",
            ]
            if closest is not None:
                c_start, c_end, c_ratio, c_snippet = closest
                pct = int(round(c_ratio * 100))
                parts.append(
                    f"closest region in file (lines {c_start}-{c_end}, ~{pct}% match):\n{c_snippet}"
                )
            elif not new_text:
                parts.append("file is currently empty; re-read or verify target path")
            else:
                total_lines = len(new_text.splitlines())
                parts.append(
                    f"no close match found in {rel} ({total_lines} line(s)); "
                    "re-read the file before retrying"
                )
            return _fail("\n".join(parts))

        chosen = _select_hunk_match(matches, h.old_start, prior_edits)
        if chosen is None:
            match_lines = ", ".join(str(ln) for _, ln in matches)
            hint_note = (
                f" (hunk header line {h.old_start} did not uniquely disambiguate within "
                f"±{_HUNK_LINE_WINDOW} lines)"
                if h.old_start is not None
                else ""
            )
            return _fail(
                f"hunk #{idx} of {len(hunks)} is ambiguous in {rel}: matched {len(matches)} "
                f"occurrences at lines {match_lines}{hint_note}; provide more surrounding "
                "context to uniquely identify the target region"
            )

        chosen_offset, chosen_line = chosen
        new_text = new_text[:chosen_offset] + h.new + new_text[chosen_offset + len(h.old) :]
        line_delta = h.new.count("\n") - h.old.count("\n")
        orig_anchor = h.old_start if h.old_start is not None else chosen_line
        prior_edits.append((orig_anchor, line_delta))
        applied += 1

    if not hunks:
        if not existed:
            # Creating a brand-new file: treat entire patch as raw file content.
            new_text = patch
        else:
            return _fail(
                "unrecognized patch format: provide SEARCH/REPLACE blocks "
                "or unified diff hunks (@@ ... @@)"
            )

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(new_text, encoding="utf-8")
    new_sha = hashlib.sha256(target.read_bytes()).hexdigest()
    diff = _unified_diff_fast(original, new_text, rel)
    return ToolResult(
        ok=True,
        output=diff or f"patched {rel} ({applied} hunk(s))",
        tool_name="apply_patch",
        is_edit=True,
        file_paths=[rel],
        raw_stdout=new_sha,
    )
