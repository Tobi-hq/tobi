"""Structured output compressor for wide-inside / narrow-outside tool delivery.

Compresses large JSON payloads and multi-group text/search outputs while
preserving head & tail elements of arrays/objects/strings, collapsing deep
nesting, and keeping high-signal identifiers (paths, URLs, IDs, errors).
Full verbatim outputs are always preserved in ``ArchiveStore`` so the model
can page back any omitted section via ``archive(step_ids=...)``.
"""

from __future__ import annotations

import json
import re
from typing import Any

PTC_INNER_MAX_BYTES = 8 * 1024 * 1024  # 8 MiB wide-inside cap per child tool call
PTC_OUTER_MAX_BYTES = 64 * 1024  # 64 KiB narrow-outside cap for PTC return payload

_PRIORITY_KEYS = frozenset(
    {
        "id",
        "tool",
        "tool_name",
        "name",
        "path",
        "file",
        "file_path",
        "filepath",
        "url",
        "uri",
        "href",
        "status",
        "ok",
        "error",
        "message",
        "exit_code",
        "returncode",
        "line",
        "lines",
        "count",
        "total",
        "step_id",
        "sha256",
        "summary",
    }
)

_HIGH_SIGNAL_RE = re.compile(
    r"(?:https?://[^\s<>\"'`]+|(?:[A-Za-z]:)?(?:[\w.-]+[/\\])+[\w.-]+\.\w+(?::\d+)?)"
)
# Only match unindented explicit section banners (`=== ... ===`), never Python/YAML
# comments (`# ...`), bracketed logs (`[INFO]`), or unified diff headers (`--- a/...`).
_GROUP_HEADER_RE = re.compile(r"^={3,}[^\n]{0,140}$")
_FILE_PREFIX_RE = re.compile(r"^([^\s:][^:\n]{1,180}?):\d+:")


def _compress_string(value: str, max_len: int) -> str:
    if len(value) <= max_len:
        return value
    if max_len < 64:
        return value[:max_len]
    marker_reserve = 28
    avail = max(16, max_len - marker_reserve)
    head_len = max(8, int(avail * 0.6))
    tail_len = max(8, avail - head_len)
    omitted = max(0, len(value) - head_len - tail_len)
    out = f"{value[:head_len]} ...[+{omitted} chars]... {value[-tail_len:]}"
    return out if len(out) <= max_len else value[:max_len]


def _compress_json_value(
    value: Any,
    *,
    depth: int,
    max_depth: int,
    max_list_items: int,
    max_dict_keys: int,
    max_str_len: int,
) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _compress_string(value, max_str_len)
    if isinstance(value, list):
        n = len(value)
        if depth >= max_depth:
            return f"[array len={n}]"
        if n <= max_list_items:
            return [
                _compress_json_value(
                    item,
                    depth=depth + 1,
                    max_depth=max_depth,
                    max_list_items=max_list_items,
                    max_dict_keys=max_dict_keys,
                    max_str_len=max_str_len,
                )
                for item in value
            ]
        head_n = max(1, (max_list_items + 1) // 2)
        tail_n = max(1, max_list_items - head_n)
        omitted = n - head_n - tail_n
        head_items = [
            _compress_json_value(
                item,
                depth=depth + 1,
                max_depth=max_depth,
                max_list_items=max_list_items,
                max_dict_keys=max_dict_keys,
                max_str_len=max_str_len,
            )
            for item in value[:head_n]
        ]
        tail_items = [
            _compress_json_value(
                item,
                depth=depth + 1,
                max_depth=max_depth,
                max_list_items=max_list_items,
                max_dict_keys=max_dict_keys,
                max_str_len=max_str_len,
            )
            for item in value[-tail_n:]
        ]
        return [*head_items, {"__omitted_items__": omitted, "__total__": n}, *tail_items]

    if isinstance(value, dict):
        keys = list(value.keys())
        n = len(keys)
        if depth >= max_depth:
            sample = ", ".join(str(k) for k in keys[:5])
            suffix = ", ..." if n > 5 else ""
            return f"[object keys={n}: {sample}{suffix}]"
        if n <= max_dict_keys:
            selected = keys
            omitted = 0
        else:
            priority = [k for k in keys if str(k).lower() in _PRIORITY_KEYS][:max_dict_keys]
            rest = [k for k in keys if k not in priority]
            budget = max(0, max_dict_keys - len(priority))
            if budget == 0:
                selected = priority
            elif len(rest) <= budget:
                selected = [*priority, *rest]
            else:
                head_k = max(1, (budget + 1) // 2)
                tail_k = max(0, budget - head_k)
                selected = [*priority, *rest[:head_k], *(rest[-tail_k:] if tail_k > 0 else [])]
            omitted = max(0, n - len(selected))
        out: dict[str, Any] = {}
        for k in selected:
            out[str(k)] = _compress_json_value(
                value[k],
                depth=depth + 1,
                max_depth=max_depth,
                max_list_items=max_list_items,
                max_dict_keys=max_dict_keys,
                max_str_len=max_str_len,
            )
        if omitted > 0:
            out["__omitted_keys__"] = omitted
        return out

    return _compress_string(str(value), max_str_len)


def _try_compress_json(text: str, max_chars: int) -> str | None:
    stripped = text.lstrip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, (dict, list)):
        return None

    profiles = (
        (5, 12, 24, 600),
        (4, 8, 16, 320),
        (3, 4, 10, 180),
        (2, 2, 6, 100),
        (1, 2, 4, 64),
    )
    for max_depth, max_list, max_keys, max_str in profiles:
        compacted = _compress_json_value(
            parsed,
            depth=0,
            max_depth=max_depth,
            max_list_items=max_list,
            max_dict_keys=max_keys,
            max_str_len=max_str,
        )
        rendered = json.dumps(compacted, ensure_ascii=False, indent=2)
        if len(rendered) <= max_chars:
            return rendered
    return None


def _split_text_groups(text: str) -> list[tuple[str, list[str]]]:
    """Split multi-file grep or sectioned text into ``[(label, lines), ...]``."""
    lines = text.splitlines()
    if len(lines) < 12:
        return []

    # 1. File-prefixed search output (`path/to/file.py:42:...`)
    file_groups: list[tuple[str, list[str]]] = []
    cur_label: str | None = None
    cur_lines: list[str] = []
    matched_lines = 0
    for ln in lines:
        m = _FILE_PREFIX_RE.match(ln)
        if m:
            matched_lines += 1
            lbl = m.group(1)
            if lbl != cur_label:
                if cur_label is not None and cur_lines:
                    file_groups.append((cur_label, cur_lines))
                cur_label = lbl
                cur_lines = [ln]
            else:
                cur_lines.append(ln)
        elif cur_label is not None:
            cur_lines.append(ln)
    if cur_label is not None and cur_lines:
        file_groups.append((cur_label, cur_lines))
    if len(file_groups) >= 3 and matched_lines >= len(lines) * 0.5:
        return file_groups

    # 2. Explicit unindented `=== ... ===` section banners only.
    sec_groups: list[tuple[str, list[str]]] = []
    sec_label = ""
    sec_lines: list[str] = []
    for ln in lines:
        if _GROUP_HEADER_RE.match(ln):
            if sec_lines:
                sec_groups.append((sec_label or "header", sec_lines))
            sec_label = ln.strip()
            sec_lines = [ln]
        else:
            sec_lines.append(ln)
    if sec_lines:
        sec_groups.append((sec_label or "section", sec_lines))
    if len(sec_groups) >= 3:
        return sec_groups

    return []


def _compress_grouped_text(groups: list[tuple[str, list[str]]], max_chars: int) -> str | None:
    if max_chars < 600:
        return None
    n = len(groups)
    max_shown = min(n, max(2, min(10, (max_chars - 240) // 260)))
    head_g = (max_shown + 1) // 2
    tail_g = max_shown - head_g
    if n <= max_shown:
        shown_indices = list(range(n))
        omitted_groups: list[tuple[str, list[str]]] = []
    else:
        shown_indices = [*range(head_g), *range(n - tail_g, n)]
        omitted_groups = groups[head_g : n - tail_g]

    overhead = 220 if omitted_groups else 40
    per_group_budget = max(
        120, (max_chars - overhead - len(shown_indices) * 2) // max(1, len(shown_indices))
    )
    parts: list[str] = []
    for pos, gi in enumerate(shown_indices):
        if omitted_groups and pos == head_g:
            omitted_labels = [lbl[:60] for lbl, _ in omitted_groups[:6]]
            extra = f", ... (+{len(omitted_groups) - 6} more)" if len(omitted_groups) > 6 else ""
            parts.append(
                f"... [omitted {len(omitted_groups)} middle groups: "
                f"{', '.join(omitted_labels)}{extra}] ..."
            )
        label, glines = groups[gi]
        block = "\n".join(glines)
        if len(block) <= per_group_budget:
            parts.append(block)
        elif len(glines) <= 2:
            parts.append(_compress_string(block, per_group_budget))
        else:
            line_cap = max(48, min(180, (per_group_budget - 60) // 4))
            head_l = glines[: min(2, len(glines) - 1)]
            tail_l = glines[-1:]
            omitted_l = max(0, len(glines) - len(head_l) - len(tail_l))
            lines_out = [_compress_string(x, line_cap) for x in head_l]
            if omitted_l > 0:
                lines_out.append(f"  ... [+{omitted_l} lines in {label[:60]}] ...")
            lines_out.extend(_compress_string(x, line_cap) for x in tail_l)
            snippet = "\n".join(lines_out)
            parts.append(_compress_string(snippet, per_group_budget))
    rendered = "\n\n".join(parts)
    return rendered if len(rendered) <= max_chars else None


def compress_structured_output(
    text: str,
    *,
    max_chars: int = 12_000,
) -> tuple[str, bool]:
    """Compress ``text`` structurally when it exceeds ``max_chars``.

    Returns ``(rendered, was_compressed)``. Never drops trailing groups or
    trailing array items blindly; falls back to line-snapped head+tail for
    unstructured blobs while surfacing key paths/URLs if omitted.
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text, False

    json_compacted = _try_compress_json(text, max_chars)
    if json_compacted is not None:
        if len(json_compacted) <= max_chars:
            return json_compacted, True
        return _compress_string(json_compacted, max_chars), True

    groups = _split_text_groups(text)
    if groups:
        grouped = _compress_grouped_text(groups, max_chars)
        if grouped is not None:
            return grouped, True

    # Flat text fallback: keep head + tail on newline boundaries and surface
    # a few unique high-signal refs (paths/URLs) from the omitted middle.
    if max_chars < 160:
        return _compress_string(text, max_chars), True
    reserve = min(240, max_chars // 3)
    body_budget = max(64, max_chars - reserve)
    head_lim = max(32, int(body_budget * 0.6))
    tail_lim = max(24, body_budget - head_lim)
    cut_h = text.rfind("\n", 0, head_lim + 1)
    head = text[: cut_h + 1] if cut_h >= head_lim // 2 else text[:head_lim]
    raw_t = max(len(head), len(text) - tail_lim)
    cut_t = text.find("\n", raw_t, min(len(text), raw_t + max(1, tail_lim // 2)))
    tail = text[cut_t + 1 :] if cut_t != -1 and cut_t + 1 < len(text) else text[raw_t:]

    middle = text[len(head) : len(text) - len(tail)] if tail else text[len(head) :]
    refs: list[str] = []
    if middle and reserve >= 160:
        seen: set[str] = set()
        for m in _HIGH_SIGNAL_RE.finditer(middle):
            tok = m.group(0)[:64]
            if tok not in seen:
                seen.add(tok)
                refs.append(tok)
                if len(refs) >= 4:
                    break
    ref_note = f"\n[refs: {', '.join(refs)}]"[:160] if refs else ""
    omitted_chars = max(0, len(text) - len(head) - len(tail))
    mid_marker = f"\n... [omitted {omitted_chars} chars]{ref_note} ...\n"
    rendered = (
        f"{head.rstrip()}{mid_marker}{tail.lstrip()}" if tail else f"{head.rstrip()}{mid_marker}"
    )
    if len(rendered) > max_chars:
        rendered = _compress_string(text, max_chars)
    return rendered, True
