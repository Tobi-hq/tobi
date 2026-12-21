"""Antigravity-style Lazy Context primitives for Tobi Harness.

This module implements pure-Python, token-budgeted on-demand context mechanisms
that preserve KV-prefix stability and the Frozen Toolset invariant:

1. Tool output spill-to-ArchiveStore (head + tail preview + paginated pointer).
2. Rules engine (YAML frontmatter trigger modes, line-boundary truncation, and
   over-budget pointer demotion instead of silent dropping).
3. Skills L1 Index discovery & compact static-prefix index.
4. Eager / Lazy external tool routing + deterministic disk JSON schema spill.
5. Curated read-only context roots for ``read_file`` (never exposing secrets/db).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from pathlib import Path
from typing import Any

from ..paths import tobi_home

# ---------------------------------------------------------------------------
# 1. Tool Output Spill-to-ArchiveStore
# ---------------------------------------------------------------------------

DEFAULT_TOOL_OUTPUT_SPILL_CHARS = 12_000
DEFAULT_SPILL_HEAD_CHARS = 4_000
DEFAULT_SPILL_TAIL_CHARS = 3_000
NEVER_SPILL_TOOLS = frozenset({"archive", "read_conversation", "memory"})


def _snap_head_newline(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if limit >= len(text):
        return text
    cut = text.rfind("\n", 0, limit + 1)
    if cut >= max(1, limit // 2):
        return text[: cut + 1]
    return text[:limit]


def _snap_tail_newline(text: str, start_floor: int, limit: int) -> str:
    if limit <= 0 or start_floor >= len(text):
        return ""
    raw_start = max(start_floor, len(text) - limit)
    if raw_start == start_floor:
        return text[raw_start:]
    nl = text.find("\n", raw_start, min(len(text), raw_start + max(1, limit // 2)))
    if nl != -1 and nl + 1 < len(text):
        return text[nl + 1 :]
    return text[raw_start:]


def spill_tool_output(
    out_text: str,
    *,
    thread_id: str,
    step_num: int,
    tool_name: str,
    max_chars: int = DEFAULT_TOOL_OUTPUT_SPILL_CHARS,
    head_chars: int = DEFAULT_SPILL_HEAD_CHARS,
    tail_chars: int = DEFAULT_SPILL_TAIL_CHARS,
) -> tuple[str, bool]:
    """Return ``(llm_text, was_spilled)`` for a tool execution output.

    Full verbatim output MUST already be stored in ``ArchiveStore`` before
    passing ``llm_text`` to the LLM so the pointer can be paged back via
    ``archive(step_ids=[step_num], offset=...)``.
    """
    if tool_name in NEVER_SPILL_TOOLS or max_chars <= 0 or len(out_text) <= max_chars:
        return out_text, False

    from ..tools.structured_compress import _split_text_groups, _try_compress_json

    total_chars = len(out_text)
    total_bytes = len(out_text.encode("utf-8"))
    total_lines = out_text.count("\n") + 1

    # Structured compression for JSON payloads and multi-group search outputs
    # so trailing groups / array items are never dropped blindly.
    structured_budget = max_chars - 360
    structured_body: str | None = None
    if structured_budget >= 512:
        structured_body = _try_compress_json(out_text, structured_budget)
        if structured_body is None:
            groups = _split_text_groups(out_text)
            if groups:
                from ..tools.structured_compress import _compress_grouped_text

                structured_body = _compress_grouped_text(groups, structured_budget)
    if structured_body is not None and len(structured_body) <= structured_budget:
        omitted_chars = max(0, total_chars - len(structured_body))
        banner = (
            f"\n\n... [structured output spilled to ArchiveStore: tool={tool_name}, "
            f"thread_id={thread_id}, step_id={step_num}, omitted~={omitted_chars} chars / "
            f"total={total_chars} chars ({total_bytes} bytes, {total_lines} lines). "
            f"Call archive(step_ids=[{step_num}], offset=0, limit_bytes=12000) "
            f"to read full raw content] ..."
        )
        candidate = f"{structured_body.rstrip()}{banner}"
        if len(candidate) <= max_chars and len(candidate) < total_chars:
            return candidate, True

    eff_head = min(head_chars, max(256, max_chars // 2))
    eff_tail = min(tail_chars, max(128, max_chars - eff_head))

    head = _snap_head_newline(out_text, eff_head)
    tail = _snap_tail_newline(out_text, len(head), eff_tail)

    next_offset = len(head.encode("utf-8"))
    omitted_chars = max(0, total_chars - len(head) - len(tail))

    banner = (
        f"\n\n... [output spilled to ArchiveStore: tool={tool_name}, thread_id={thread_id}, "
        f"step_id={step_num}, omitted={omitted_chars} chars / total={total_chars} chars "
        f"({total_bytes} bytes, {total_lines} lines). "
        f"Call archive(step_ids=[{step_num}], offset={next_offset}, limit_bytes=12000) "
        f"to read omitted middle content in full] ...\n\n"
    )
    rendered = (
        f"{head.rstrip()}\n{banner.strip()}\n\n{tail.lstrip()}"
        if tail
        else f"{head.rstrip()}\n{banner.strip()}"
    )
    return rendered, True


# ---------------------------------------------------------------------------
# 2. Rules Engine (frontmatter triggers, line truncation, pointer demotion)
# ---------------------------------------------------------------------------

DEFAULT_RULES_TOTAL_BUDGET_BYTES = 32_768
DEFAULT_RULE_FILE_MAX_BYTES = 24_576
MIN_RULE_INLINE_BYTES = 512
_VALID_TRIGGERS = frozenset({"always_on", "model_decision", "glob"})


def _parse_inline_list(raw: str) -> list[str]:
    inner = raw.strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1]
    out: list[str] = []
    for part in inner.split(","):
        cleaned = part.strip().strip("\"'")
        if cleaned:
            out.append(cleaned)
    return out


def parse_rule_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse optional leading YAML frontmatter from a rule markdown file."""
    norm = text.replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        return {"trigger": "always_on", "description": "", "globs": []}, text

    end_idx = norm.find("\n---\n", 4)
    if end_idx == -1:
        # Handle EOF immediately after closing ---
        if norm[4:].rstrip().endswith("\n---"):
            end_idx = len(norm.rstrip()) - 4
        else:
            return {"trigger": "always_on", "description": "", "globs": []}, text

    header_block = norm[4:end_idx]
    body = norm[end_idx + 5 :] if norm[end_idx : end_idx + 5] == "\n---\n" else ""

    meta: dict[str, Any] = {"trigger": "always_on", "description": "", "globs": []}
    current_list_key: str | None = None

    for raw_line in header_block.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key == "globs":
            item = stripped[2:].strip().strip("\"'")
            if item:
                meta["globs"].append(item)
            continue
        current_list_key = None
        if ":" not in raw_line:
            continue
        key, val = raw_line.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if k == "trigger":
            cand = v.strip("\"'").lower()
            meta["trigger"] = cand if cand in _VALID_TRIGGERS else "always_on"
        elif k == "description":
            meta["description"] = v.strip("\"'")
        elif k == "globs":
            if not v:
                current_list_key = "globs"
            else:
                meta["globs"].extend(_parse_inline_list(v))

    return meta, body


def _truncate_utf8_by_lines(text: str, max_bytes: int) -> tuple[str, int, bool]:
    """Truncate ``text`` cleanly on line boundaries with UTF-8 byte length <= ``max_bytes``."""
    raw_bytes = text.encode("utf-8", errors="replace")
    if max_bytes <= 0:
        return "", 0, bool(raw_bytes)
    if len(raw_bytes) <= max_bytes:
        line_count = len(text.splitlines()) or (1 if text else 0)
        return text, line_count, False

    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    used = 0
    for line in lines:
        lb = len(line.encode("utf-8", errors="replace"))
        if used + lb > max_bytes:
            break
        kept.append(line)
        used += lb

    if kept:
        chunk = "".join(kept).rstrip("\r\n")
        return chunk, len(kept), True

    # Single line longer than max_bytes: decode clean UTF-8 prefix.
    sliced = raw_bytes[:max_bytes].decode("utf-8", errors="ignore")
    return sliced, 1, True


def _extract_rule_summary(meta: dict[str, Any], body: str) -> str:
    desc = str(meta.get("description") or "").strip()
    if desc:
        return desc[:160]
    for line in body.splitlines():
        s = line.strip().lstrip("#").strip()
        if s:
            return s[:160]
    return "Workspace/user rule"


def render_rules_section(
    rules_dirs: list[Path],
    *,
    total_budget_bytes: int = DEFAULT_RULES_TOTAL_BUDGET_BYTES,
    max_file_bytes: int = DEFAULT_RULE_FILE_MAX_BYTES,
) -> str:
    """Render inlined ``always_on`` rules + on-demand pointers within budget."""
    seen_paths: set[str] = set()
    candidates: list[Path] = []
    for rdir in rules_dirs:
        if not rdir.is_dir():
            continue
        for rf in sorted(rdir.glob("*.md")):
            if not rf.is_file():
                continue
            key = os.path.normcase(str(rf.resolve(strict=False)))
            if key in seen_paths:
                continue
            seen_paths.add(key)
            candidates.append(rf)

    if not candidates:
        return ""

    inline_blocks: list[str] = []
    on_demand: list[dict[str, Any]] = []
    used_bytes = 0

    for rf in candidates:
        try:
            raw = rf.read_text("utf-8", errors="replace")
        except OSError:
            continue
        meta, body = parse_rule_frontmatter(raw)
        trigger = str(meta.get("trigger") or "always_on")
        abs_path = str(rf.resolve(strict=False))
        summary = _extract_rule_summary(meta, body)

        if trigger in ("model_decision", "glob"):
            on_demand.append(
                {
                    "name": rf.name,
                    "path": abs_path,
                    "trigger": trigger,
                    "globs": list(meta.get("globs") or []),
                    "description": summary,
                }
            )
            continue

        remaining = total_budget_bytes - used_bytes
        if remaining < MIN_RULE_INLINE_BYTES:
            on_demand.append(
                {
                    "name": rf.name,
                    "path": abs_path,
                    "trigger": "budget_demoted",
                    "size_bytes": len(raw.encode("utf-8", errors="replace")),
                    "description": summary,
                }
            )
            continue

        cap = min(max_file_bytes, remaining)
        content_to_emit = (
            body.lstrip("\n") if raw.replace("\r\n", "\n").startswith("---\n") else raw
        )
        chunk, last_line, truncated = _truncate_utf8_by_lines(content_to_emit, cap)
        used_bytes += len(chunk.encode("utf-8", errors="replace"))
        if truncated:
            # Estimate 1-based line offset inside original file when frontmatter existed
            fm_lines = max(0, len(raw.splitlines()) - len(content_to_emit.splitlines()))
            resume_line = fm_lines + last_line + 1
            chunk = (
                f"{chunk}\n\n[truncated at line {fm_lines + last_line}; "
                f'call read_file(path="{abs_path}", start_line={resume_line}) to read remainder]'
            )
        inline_blocks.append(f"# rule: {rf.name}\n{chunk}")

    sections: list[str] = [*inline_blocks]
    if on_demand:
        lines = [
            "# On-Demand Rules (call read_file(path=...) when relevant)",
        ]
        for entry in on_demand:
            trig = entry["trigger"]
            if trig == "glob" and entry.get("globs"):
                globs_str = ", ".join(entry["globs"])
                meta_tag = f"trigger=glob ({globs_str})"
            elif trig == "budget_demoted":
                meta_tag = f"budget_demoted; {entry.get('size_bytes', 0)} bytes"
            else:
                meta_tag = f"trigger={trig}"
            lines.append(
                f"- {entry['name']} [{meta_tag}] (`{entry['path']}`): {entry['description']}"
            )
        sections.append("\n".join(lines))

    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# 3. Skills L1 Index Discovery & Auto-Exposure
# ---------------------------------------------------------------------------


def builtin_skills_dir() -> Path:
    """Return the package-bundled ``builtin_skills/`` directory."""
    return Path(__file__).resolve().parents[1] / "builtin_skills"


def _parse_skill_user_invocable(skill_md: Path) -> bool:
    """Return False only if YAML frontmatter explicitly sets ``user-invocable: false``."""
    try:
        lines = skill_md.read_text("utf-8", errors="replace").splitlines()
    except OSError:
        return True
    if not lines or lines[0].strip() != "---":
        return True
    for line in lines[1:40]:
        s = line.strip()
        if s == "---":
            break
        low = s.lower()
        if low.startswith("user-invocable:") or low.startswith("user_invocable:"):
            val = low.split(":", 1)[1].strip().strip("\"'")
            if val in ("false", "no", "0"):
                return False
            if val in ("true", "yes", "1"):
                return True
    return True


def _extract_skill_desc(skill_md: Path) -> str:
    try:
        text = skill_md.read_text("utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines()[:25]:
        s = line.strip()
        if s.lower().startswith("description:"):
            return s.split(":", 1)[1].strip().strip("\"'")[:160]
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#") and s != "---":
            return s[:160]
    return ""


def discover_skills(
    workspace_root: str,
    *,
    installed_plugins: list[dict[str, Any]] | None = None,
    additional_roots: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Discover project, extra-root, global, and plugin skills with SKILL.md paths."""
    home_tobi = tobi_home()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add_skill(
        skill_md: Path,
        name: str,
        ref: str,
        scope_label: str,
        *,
        plugin_id: str | None = None,
    ) -> None:
        key = os.path.normcase(str(skill_md.resolve(strict=False)))
        if key in seen or not skill_md.is_file():
            return
        seen.add(key)
        abs_path = str(skill_md.resolve(strict=False))
        item: dict[str, Any] = {
            "kind": "skill",
            "ref": ref,
            "label": name,
            "description": _extract_skill_desc(skill_md) or f"{scope_label} skill",
            "icon": "auto_awesome",
            "group": "skills",
            "metadata": {
                "path": abs_path,
                "scope": scope_label,
                "user_invocable": _parse_skill_user_invocable(skill_md),
            },
        }
        if plugin_id:
            item["plugin_id"] = plugin_id
        out.append(item)

    def _scan_dir(base: Path, scope_label: str, *, plugin_id: str | None = None) -> None:
        if not base.is_dir():
            return
        if (base / "SKILL.md").is_file():
            _add_skill(
                base / "SKILL.md",
                base.name,
                f"{plugin_id}:{base.name}" if plugin_id else base.name,
                scope_label,
                plugin_id=plugin_id,
            )
            return
        for sd in sorted(base.iterdir()):
            if sd.is_dir() and (sd / "SKILL.md").is_file():
                _add_skill(
                    sd / "SKILL.md",
                    sd.name,
                    f"{plugin_id}:{sd.name}" if plugin_id else sd.name,
                    scope_label,
                    plugin_id=plugin_id,
                )

    roots: list[tuple[Path, str]] = []
    if workspace_root:
        roots.append((Path(workspace_root), "project"))
    for er in additional_roots or ():
        if str(er or "").strip():
            roots.append((Path(er), "project"))

    for base_root, label in roots:
        _scan_dir(base_root / "skills", label)
        _scan_dir(base_root / ".tobi" / "skills", label)
        _scan_dir(base_root / ".agents" / "skills", label)

    _scan_dir(home_tobi / "skills", "global")
    _scan_dir(Path.home() / ".agents" / "skills", "global")

    if installed_plugins:
        from ..plugins.manifest import load_manifest

        for rec in installed_plugins:
            if not rec.get("enabled", True):
                continue
            pid = str(rec.get("plugin_id") or "")
            inst = Path(str(rec.get("install_path") or ""))
            if not pid or not inst.exists():
                continue
            try:
                manifest = load_manifest(inst)
            except Exception:  # noqa: BLE001
                continue
            skills_cap = getattr(manifest.capabilities, "skills", None)
            if skills_cap is None:
                continue
            for raw_rel in getattr(skills_cap, "paths", []) or []:
                rel_p = (inst / str(raw_rel)).resolve(strict=False)
                try:
                    rel_p.relative_to(inst.resolve(strict=False))
                except ValueError:
                    continue
                if rel_p.is_file() and rel_p.name == "SKILL.md":
                    _add_skill(
                        rel_p,
                        rel_p.parent.name,
                        f"{pid}:{rel_p.parent.name}",
                        f"plugin:{pid}",
                        plugin_id=pid,
                    )
                elif rel_p.is_dir():
                    _scan_dir(rel_p, f"plugin:{pid}", plugin_id=pid)

    _scan_dir(builtin_skills_dir(), "builtin")

    return out


def render_skills_l1_index(
    skills: list[dict[str, Any]],
    *,
    max_skills: int = 60,
    max_bytes: int = 8_192,
) -> str:
    """Render compact L1 skill index (name + SKILL.md path + 1-line description)."""
    if not skills:
        return ""

    from ..prompts import load_prompt

    header = load_prompt("skills_index_header")
    lines = [header]
    used = len(header.encode("utf-8"))
    shown = 0

    for item in skills:
        if shown >= max_skills:
            break
        ref = str(item.get("ref") or item.get("label") or "skill")
        desc = str(item.get("description") or "").strip().replace("\n", " ")
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        path = str(meta.get("path") or "")
        entry = f"- {ref} (`{path}`): {desc}"
        eb = len(entry.encode("utf-8")) + 1
        if used + eb > max_bytes and shown > 0:
            break
        lines.append(entry)
        used += eb
        shown += 1

    if len(skills) > shown:
        lines.append(
            f"... ({len(skills) - shown} more skills omitted; use `@skill` or glob if needed)"
        )
    lines.append("</available_skills>")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 4. Eager / Lazy External Tool Routing + Disk Schema Spill
# ---------------------------------------------------------------------------

DEFAULT_LAZY_TOOLS_THRESHOLD = 6
_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_fs_segment(raw: str) -> str:
    cleaned = _SAFE_SEGMENT_RE.sub("_", (raw or "").strip()).strip("._")
    return cleaned or "external"


def partition_eager_and_lazy_tools(
    specs: list[Any],
    *,
    mode: str = "auto",
    threshold: int = DEFAULT_LAZY_TOOLS_THRESHOLD,
    eager_names: set[str] | None = None,
) -> tuple[list[Any], list[Any]]:
    """Split non-core tool specs into ``(eager_specs, lazy_specs)`` deterministically."""
    norm_mode = str(mode or "auto").strip().lower()
    if norm_mode not in ("auto", "always", "off"):
        norm_mode = "auto"

    forced_eager = eager_names or set()
    eager: list[Any] = []
    lazy: list[Any] = []

    external = [s for s in specs if getattr(s, "source", "core") != "core"]
    spill_all_default = norm_mode == "always" or (
        norm_mode == "auto" and len(external) > max(0, int(threshold))
    )

    for spec in specs:
        src = getattr(spec, "source", "core")
        name = str(getattr(spec, "name", "") or "")
        if src == "core" or norm_mode == "off":
            eager.append(spec)
            continue

        is_forced_eager = name in forced_eager or bool(getattr(spec, "eager", False))
        is_marked_lazy = bool(getattr(spec, "lazy", False))

        if is_forced_eager:
            eager.append(spec)
        elif is_marked_lazy or spill_all_default:
            lazy.append(spec)
        else:
            eager.append(spec)

    return eager, lazy


def write_lazy_tool_schemas(lazy_specs: list[Any], schema_root: Path) -> dict[str, Path]:
    """Persist each lazy tool's full JSON schema to disk for on-demand ``read_file``."""
    out: dict[str, Path] = {}
    if not lazy_specs:
        return out

    for spec in lazy_specs:
        src_dir = schema_root / _safe_fs_segment(str(getattr(spec, "source", "external")))
        src_dir.mkdir(parents=True, exist_ok=True)
        name = str(getattr(spec, "name", "") or "tool")
        dest = (src_dir / f"{_safe_fs_segment(name)}.json").resolve(strict=False)
        payload = {
            "name": name,
            "source": str(getattr(spec, "source", "external")),
            "description": str(getattr(spec, "description", "")),
            "input_schema": dict(getattr(spec, "input_schema", {}) or {}),
        }
        rendered = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        try:
            existing = dest.read_text("utf-8") if dest.is_file() else None
        except OSError:
            existing = None
        if existing != rendered:
            dest.write_text(rendered, encoding="utf-8")
        out[name] = dest
    return out


def render_deferred_tools_catalog(
    eager_external: list[Any],
    lazy_specs: list[Any],
    schema_paths: dict[str, Path],
) -> str:
    """Render a compact static-prefix index of Eager + Lazy external tools."""
    if not lazy_specs:
        return ""

    by_source: dict[str, dict[str, list[Any]]] = {}
    for s in eager_external:
        src = str(getattr(s, "source", "external"))
        by_source.setdefault(src, {"eager": [], "lazy": []})["eager"].append(s)
    for s in lazy_specs:
        src = str(getattr(s, "source", "external"))
        by_source.setdefault(src, {"eager": [], "lazy": []})["lazy"].append(s)

    lines = [
        "# Deferred External Tools (Lazy Schema Index)",
        "To keep the active toolset compact, schemas for deferred tools are stored on disk.",
        "Before calling a deferred tool, call `read_file(path=...)` on its schema JSON file, "
        "then invoke `call_deferred_tool(tool_name=..., arguments={...})`.",
    ]
    for src in sorted(by_source):
        grp = by_source[src]
        lines.append(f"\n## {src}")
        if grp["eager"]:
            names = ", ".join(sorted(str(s.name) for s in grp["eager"]))
            lines.append(f"- Eager (direct): {names}")
        for s in sorted(grp["lazy"], key=lambda item: str(item.name)):
            desc = " ".join(str(getattr(s, "description", "") or "").split())[:120]
            spath = schema_paths.get(str(s.name), "")
            lines.append(f"- Lazy `{s.name}` (`{spath}`): {desc}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 5. Curated Read-Only Context Roots
# ---------------------------------------------------------------------------


def curated_readonly_context_roots(
    workspace_root: str | None = None,
) -> tuple[list[Path], list[Path]]:
    """Return ``(allowed_dirs, allowed_exact_files)`` for read-only lazy context pulls.

    Strictly limits access to rules, skills, installed plugins, tool schemas,
    memory stores, and global AGENTS.md — never granting access to credentials,
    secrets, or DBs.
    """
    from ..plugins.sdk_locate import locate_plugin_sdk_src
    from .memory_store import global_memory_dir, resolve_project_memory_dir

    home_tobi = tobi_home()
    allowed_dirs = [
        home_tobi / "rules",
        home_tobi / "skills",
        home_tobi / "plugins",
        home_tobi / "tool_schemas",
        global_memory_dir(),
        builtin_skills_dir(),
        Path.home() / ".agents" / "skills",
    ]
    with contextlib.suppress(Exception):
        sdk_root = locate_plugin_sdk_src()
        if sdk_root is not None:
            allowed_dirs.append(sdk_root / "tobi_plugin_sdk")
    if workspace_root:
        allowed_dirs.append(resolve_project_memory_dir(workspace_root))
    allowed_files = [
        home_tobi / "AGENTS.md",
    ]
    return allowed_dirs, allowed_files


__all__ = [
    "DEFAULT_LAZY_TOOLS_THRESHOLD",
    "DEFAULT_RULES_TOTAL_BUDGET_BYTES",
    "DEFAULT_RULE_FILE_MAX_BYTES",
    "DEFAULT_SPILL_HEAD_CHARS",
    "DEFAULT_SPILL_TAIL_CHARS",
    "DEFAULT_TOOL_OUTPUT_SPILL_CHARS",
    "MIN_RULE_INLINE_BYTES",
    "NEVER_SPILL_TOOLS",
    "builtin_skills_dir",
    "curated_readonly_context_roots",
    "discover_skills",
    "parse_rule_frontmatter",
    "partition_eager_and_lazy_tools",
    "render_deferred_tools_catalog",
    "render_rules_section",
    "render_skills_l1_index",
    "spill_tool_output",
    "write_lazy_tool_schemas",
]
