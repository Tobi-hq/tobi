"""Rich + plain-text renderers for Tobi interactive TUI commands and status."""

from __future__ import annotations

import datetime
import importlib.util
import json
import re
from typing import Any

from . import __version__
from .doctor import _normalize as _normalize_doctor
from .doctor import format_doctor

HAS_RICH = importlib.util.find_spec("rich") is not None
box: Any = None
Group: Any = None
Markdown: Any = None
Panel: Any = None
Syntax: Any = None
Table: Any = None
Text: Any = None


def _ensure_rich() -> bool:
    """Lazy-load Rich renderables on first rich-formatted call."""
    global box, Group, Markdown, Panel, Syntax, Table, Text
    if not HAS_RICH:
        return False
    if box is None:
        from rich import box as _box
        from rich.console import Group as _Group
        from rich.markdown import Markdown as _Markdown
        from rich.panel import Panel as _Panel
        from rich.syntax import Syntax as _Syntax
        from rich.table import Table as _Table
        from rich.text import Text as _Text

        box = _box
        Group = _Group
        Markdown = _Markdown
        Panel = _Panel
        Syntax = _Syntax
        Table = _Table
        Text = _Text
    return True


THEMES: dict[str, tuple[str, str]] = {
    "default": ("cyan", "Clean cyan accents (default)"),
    "ocean": ("blue", "Deep blue borders & headers"),
    "amber": ("yellow", "Warm amber high-contrast accents"),
    "mono": ("white", "Minimal monochrome framing"),
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def strip_ansi(text: str) -> str:
    """Remove ANSI CSI escape sequences so terminal previews stay clean."""
    return _ANSI_RE.sub("", text or "")


def summarize_tool_args(tool_name: str, args: dict[str, Any] | None) -> str:
    """Build a compact single-line summary of tool invocation arguments."""
    if not isinstance(args, dict) or not args:
        return ""
    if tool_name == "shell":
        cmd = " ".join(str(args.get("command") or "").split())
        return cmd[:87] + "…" if len(cmd) > 90 else cmd
    if tool_name in ("read_file", "write_file", "edit_file"):
        path = str(args.get("path") or args.get("file_path") or "")
        s, e = args.get("start_line"), args.get("end_line")
        if s is not None or e is not None:
            return f"{path}:{s or 1}-{e or ''}"
        return path
    if tool_name == "grep":
        pat = str(args.get("pattern") or args.get("query") or "")
        path = str(args.get("path") or ".")
        out = f"{pat!r} in {path}"
        return out[:87] + "…" if len(out) > 90 else out
    if tool_name == "glob":
        return str(args.get("pattern") or "")[:90]
    if tool_name == "apply_patch":
        patch = str(args.get("patch") or args.get("diff") or "")
        for line in patch.splitlines():
            if line.startswith(("+++ ", "--- ", "*** Update File:", "*** Add File:")):
                return line[:90]
        return str(args.get("path") or "patch")[:90]
    pairs = [f"{k}={str(v)[:30]}" for k, v in list(args.items())[:3]]
    joined = " ".join(pairs)
    return joined[:87] + "…" if len(joined) > 90 else joined


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return singular if n == 1 else (plural or f"{singular}s")


def _extract_tool_path(args: dict[str, Any] | None) -> str | None:
    if not isinstance(args, dict):
        return None
    raw = args.get("path") or args.get("file_path")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().replace("\\", "/")
    return None


def summarize_tool_group(entries: list[tuple[str, dict[str, Any]]], *, running: int = 0) -> str:
    """Summarize a collapsed tool-call group (e.g. ``Ran 2 commands, edited 1 file``)."""
    commands = 0
    edited_files: set[str] = set()
    anon_edits = 0
    read_files: set[str] = set()
    anon_reads = 0
    searches = 0
    others = 0

    for name, args in entries:
        if name == "shell":
            commands += 1
        elif name in ("apply_patch", "write_file", "edit_file"):
            p = _extract_tool_path(args)
            if p:
                edited_files.add(p)
            else:
                anon_edits += 1
        elif name == "read_file":
            p = _extract_tool_path(args)
            if p:
                read_files.add(p)
            else:
                anon_reads += 1
        elif name in ("grep", "glob"):
            searches += 1
        else:
            others += 1

    edits = len(edited_files) + anon_edits
    reads = len(read_files) + anon_reads

    if running > 0:
        non_zero = sum(1 for c in (commands, edits, reads, searches, others) if c > 0)
        if non_zero == 0:
            return "Running..."
        if non_zero == 1:
            if commands:
                return f"Running {commands} {_plural(commands, 'command')}..."
            if edits:
                return f"Editing {edits} {_plural(edits, 'file')}..."
            if reads:
                return f"Reading {reads} {_plural(reads, 'file')}..."
            if searches:
                return "Searching..." if searches == 1 else f"Searching ({searches})..."
            return f"Calling {others} {_plural(others, 'tool')}..."

    clauses: list[str] = []
    if commands:
        clauses.append(f"ran {commands} {_plural(commands, 'command')}")
    if edits:
        clauses.append(f"edited {edits} {_plural(edits, 'file')}")
    if reads:
        clauses.append(f"read {reads} {_plural(reads, 'file')}")
    if searches:
        clauses.append(f"searched {searches} {_plural(searches, 'time')}")
    if others:
        clauses.append(f"called {others} {_plural(others, 'tool')}")

    if not clauses:
        return "Running..." if running > 0 else "Ran 0 commands"
    joined = ", ".join(clauses)
    summary = joined[0].upper() + joined[1:]
    return f"{summary} (running)..." if running > 0 else summary


def format_tool_call(
    payload: dict[str, Any],
    *,
    theme: str = "default",
    use_rich: bool = False,
) -> Any:
    """Render a compact, ANSI-stripped completed tool_call card."""
    _ = theme
    name = str(payload.get("tool_name") or payload.get("name") or "tool")
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    summary = summarize_tool_args(name, args)
    result = payload.get("result")

    if isinstance(result, dict):
        exit_code = result.get("exit_code")
        ok = bool(result.get("ok", (exit_code or 0) == 0))
        raw_text = str(result.get("output") or result.get("error") or "")
    else:
        exit_code = None
        ok = True
        raw_text = str(result or "")

    clean = strip_ansi(raw_text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in clean.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()

    max_lines = 5 if ok else 10
    preview = lines[:max_lines]
    hidden = max(0, len(lines) - max_lines)

    if ok:
        meta = f"({len(lines)} lines)" if lines else "(empty)"
    else:
        meta = f"(exit={exit_code})" if exit_code is not None else "(error)"

    if use_rich and _ensure_rich():
        head = Text()
        head.append("✓ " if ok else "✗ ", style="bold green" if ok else "bold red")
        head.append(name, style="bold cyan" if ok else "bold red")
        if summary:
            head.append(f"  {summary}")
        head.append(f"  {meta}", style="dim")
        parts: list[Any] = [head]
        for ln in preview:
            row = Text("  │ ", style="dim")
            row.append(ln[:140], style="dim" if ok else "red")
            parts.append(row)
        if hidden > 0:
            parts.append(Text(f"  │ … (+{hidden} more lines)", style="dim italic"))
        return Group(*parts)

    mark = "✓" if ok else "✗"
    header = f"{mark} {name}" + (f"  {summary}" if summary else "") + f"  {meta}"
    out_lines = [header, *(f"  | {ln[:140]}" for ln in preview)]
    if hidden > 0:
        out_lines.append(f"  | … (+{hidden} more lines)")
    return "\n".join(out_lines)


_CATEGORY_LABELS: tuple[tuple[str, str], ...] = (
    ("session", "Session"),
    ("context", "Context"),
    ("model", "Model & Policy"),
    ("mode", "Mode"),
    ("settings", "Settings"),
    ("extensions", "Extensions"),
    ("inspection", "Inspection"),
    ("diagnostics", "Diagnostics"),
    ("worktree", "Worktree"),
)


def _norm_slash(name: str) -> str:
    clean = str(name or "").strip().lstrip("/")
    return f"/{clean}" if clean else "/"


def _fmt_ts(ts: Any) -> str:
    if isinstance(ts, (int, float)) and ts > 0:
        try:
            dt = datetime.datetime.fromtimestamp(float(ts))
            return dt.strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):
            return str(ts)
    return str(ts or "-")


def _fmt_usd(val: Any) -> str:
    if isinstance(val, (int, float)):
        return f"${val:.4f}"
    return "n/a"


def _theme_border(theme: str) -> str:
    return THEMES.get((theme or "default").lower(), THEMES["default"])[0]


def format_man_page(
    command: str,
    markdown_text: str,
    *,
    theme: str = "default",
    use_rich: bool = False,
) -> Any:
    """Format a standalone ``man/*.md`` command manual page."""
    if use_rich and _ensure_rich():
        return Panel(
            Markdown(markdown_text),
            title=f"[bold]MAN · {command}[/bold]",
            border_style=_theme_border(theme),
            box=box.ROUNDED,
            padding=(0, 1),
        )
    return markdown_text.rstrip()


def format_banner(
    snapshot: dict[str, Any],
    provider_configured: bool,
    *,
    theme: str = "default",
    use_rich: bool = False,
) -> Any:
    """Format the startup session card."""
    tid = snapshot.get("thread_id") or "(none)"
    provider = snapshot.get("provider") or "auto"
    model = str(snapshot.get("model") or "").strip() or "<unconfigured>"
    profile = snapshot.get("profile") or "frontier-cloud"
    sandbox = snapshot.get("sandbox_policy") or "workspace-write"
    approval = snapshot.get("approval_policy") or "on-request"
    ws = snapshot.get("workspace_root") or "."

    status_note = (
        f"Provider ready ({provider} · {model})"
        if provider_configured
        else "No API key configured (offline Echo fallback). Run /connect to set up a provider."
    )
    hints = "/ for commands (Tab to complete) · /help · /connect · /status · /exit"

    if use_rich and _ensure_rich():
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="bold cyan", no_wrap=True)
        grid.add_column()
        grid.add_row("Thread", str(tid))
        grid.add_row("Workspace", str(ws))
        grid.add_row("Model", f"{provider} / {model}  ({profile})")
        grid.add_row("Security", f"sandbox={sandbox}  ·  approval={approval}")
        note_style = "green" if provider_configured else "yellow"
        body = Group(
            grid,
            Text(),
            Text(status_note, style=note_style),
            Text(hints, style="dim"),
        )
        return Panel(
            body,
            title=f"[bold]Tobi v{__version__}[/bold]",
            border_style=_theme_border(theme),
            box=box.ROUNDED,
            padding=(0, 1),
        )

    lines = [
        f"=== Tobi v{__version__} ===",
        f"  Thread:    {tid}",
        f"  Workspace: {ws}",
        f"  Model:     {provider} / {model} ({profile})",
        f"  Security:  sandbox={sandbox} · approval={approval}",
        f"  Status:    {status_note}",
        f"  Hints:     {hints}",
    ]
    return "\n".join(lines)


def _format_cmd_label(cmd: dict[str, Any]) -> str:
    name = _norm_slash(str(cmd.get("name", "")))
    aliases = [
        _norm_slash(str(a))
        for a in (cmd.get("aliases") or [])
        if str(a).strip() and _norm_slash(str(a)) != name
    ]
    if aliases:
        return f"{name} ({', '.join(aliases)})"
    return name


def format_help(
    help_obj: dict[str, Any],
    *,
    theme: str = "default",
    use_rich: bool = False,
) -> Any:
    """Format merged client + server slash commands with consistent leading '/'."""
    client_cmds = [dict(c) for c in (help_obj.get("client") or []) if isinstance(c, dict)]
    server_cmds = [dict(c) for c in (help_obj.get("server") or []) if isinstance(c, dict)]

    # Group server commands by category preserving stable order.
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for cmd in server_cmds:
        cat = str(cmd.get("category") or "other").lower()
        by_cat.setdefault(cat, []).append(cmd)

    sections: list[tuple[str, list[dict[str, Any]]]] = []
    if client_cmds:
        sections.append(("Client (local)", client_cmds))
    seen_cats: set[str] = set()
    for cat_key, label in _CATEGORY_LABELS:
        if cat_key in by_cat:
            sections.append((label, by_cat[cat_key]))
            seen_cats.add(cat_key)
    for cat_key, cmds in by_cat.items():
        if cat_key not in seen_cats:
            sections.append((cat_key.title(), cmds))

    if use_rich and _ensure_rich():
        table = Table(
            title="Slash Commands",
            box=box.SIMPLE_HEAD,
            border_style=_theme_border(theme),
            show_lines=False,
            padding=(0, 1),
        )
        table.add_column("Section", style="dim", no_wrap=True)
        table.add_column("Command", style="bold cyan", no_wrap=True)
        table.add_column("Description")
        for idx, (sec_label, cmds) in enumerate(sections):
            for j, c in enumerate(cmds):
                table.add_row(
                    sec_label if j == 0 else "",
                    _format_cmd_label(c),
                    str(c.get("description") or ""),
                )
            if idx < len(sections) - 1:
                table.add_section()
        return table

    all_rows: list[tuple[str, str, str]] = []
    for sec_label, cmds in sections:
        for c in cmds:
            all_rows.append((sec_label, _format_cmd_label(c), str(c.get("description") or "")))
    width = max((len(r[1]) for r in all_rows), default=12) + 2
    out_lines: list[str] = []
    current_sec = None
    for sec_label, label, desc in all_rows:
        if sec_label != current_sec:
            if out_lines:
                out_lines.append("")
            out_lines.append(f"{sec_label}:")
            current_sec = sec_label
        out_lines.append(f"  {label:<{width}} {desc}")
    return "\n".join(out_lines)


def _format_status_kv(output_str: str, *, theme: str, use_rich: bool) -> Any:
    pairs: list[tuple[str, str]] = []
    for tok in output_str.split():
        if "=" in tok:
            k, _, v = tok.partition("=")
            pairs.append((k, v))
    if not pairs:
        return output_str
    if use_rich and _ensure_rich():
        tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 1))
        tbl.add_column(style="bold cyan", no_wrap=True)
        tbl.add_column()
        for k, v in pairs:
            tbl.add_row(k, v)
        return Panel(tbl, title="Thread Status", border_style=_theme_border(theme), box=box.ROUNDED)
    width = max(len(k) for k, _ in pairs) + 1
    return "\n".join(["Thread Status:", *(f"  {k:<{width}} {v}" for k, v in pairs)])


def _compact_goal(goal: str, max_len: int = 64) -> str:
    clean = " ".join(str(goal or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip(", ") + "…"


def _usage_bar(active: int, budget: int, width: int = 20) -> str:
    if budget <= 0:
        return f"[{'░' * width}]"
    ratio = max(0.0, min(1.0, active / budget))
    filled = round(ratio * width)
    return f"[{'█' * filled}{'░' * (width - filled)}]"


def _fmt_context_compact(data: dict[str, Any], *, theme: str, use_rich: bool) -> Any:
    tel = data.get("telemetry") or {}
    segments = data.get("segments") or []
    model = tel.get("model") or "-"
    profile = tel.get("profile") or "-"
    prompt_t = int(tel.get("prompt_tokens", 0) or 0)
    cached_t = int(tel.get("cached_tokens", 0) or 0)
    kv_pct = float(tel.get("kv_hit_rate", 0.0) or 0.0) * 100.0
    budget = int(data.get("context_budget") or tel.get("context_budget") or 0)
    active = int(tel.get("est_active_tokens", 0) or 0)
    pct = (active / budget * 100.0) if budget > 0 else 0.0
    bar = _usage_bar(active, budget)
    horizon = data.get("horizon_step", tel.get("horizon_step", 0))
    archived_cnt = len(data.get("archived_step_ids") or [])
    pinned_cnt = len(data.get("pinned_segment_ids") or [])

    shown_segs = segments[-6:]
    omitted = max(0, len(segments) - len(shown_segs))

    if use_rich and _ensure_rich():
        tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 1))
        tbl.add_column(style="bold cyan", no_wrap=True)
        tbl.add_column()
        tbl.add_row("Model", f"{model}  ({profile})")
        tbl.add_row("Window", f"{bar}  {active:,} / {budget:,} ({pct:.1f}%)")
        kv_desc = (
            f"hit={kv_pct:.1f}%  cached={cached_t:,}  prompt={prompt_t:,}"
            if prompt_t > 0
            else "not yet measured"
        )
        tbl.add_row("KV Cache", kv_desc)
        tbl.add_row(
            "Compaction",
            f"horizon={horizon}  segments={len(segments)}  pinned={pinned_cnt}  archived={archived_cnt}",
        )
        renderables: list[Any] = [tbl]
        if shown_segs:
            seg_tbl = Table(box=box.SIMPLE_HEAD, padding=(0, 1))
            seg_tbl.add_column("ID", style="cyan", no_wrap=True)
            seg_tbl.add_column("Steps", no_wrap=True)
            seg_tbl.add_column("State", no_wrap=True)
            seg_tbl.add_column("Goal")
            for s in shown_segs:
                pin = " [pin]" if s.get("pinned") else ""
                state = "compacted" if s.get("folded") else (s.get("route") or "active")
                seg_tbl.add_row(
                    str(s.get("segment_id", "?")),
                    f"{s.get('start_step', '?')}..{s.get('end_step', '?')}",
                    f"{state}{pin}",
                    _compact_goal(str(s.get("goal", "")), 64),
                )
            renderables.append(seg_tbl)
            if omitted:
                renderables.append(Text(f"  … (+{omitted} earlier segments)", style="dim"))
        return Panel(
            Group(*renderables), title="Context", border_style=_theme_border(theme), box=box.ROUNDED
        )

    lines = [
        "Context:",
        f"  Model:      {model} ({profile})",
        f"  Window:     {bar} {active:,} / {budget:,} ({pct:.1f}%)",
        (
            f"  KV Cache:   hit={kv_pct:.1f}% cached={cached_t:,} prompt={prompt_t:,}"
            if prompt_t > 0
            else "  KV Cache:   not yet measured"
        ),
        f"  Compaction: horizon={horizon} segments={len(segments)} pinned={pinned_cnt} archived={archived_cnt}",
    ]
    if shown_segs:
        lines.append("  Segments:")
        if omitted:
            lines.append(f"    … (+{omitted} earlier segments)")
        for s in shown_segs:
            pin = " [pin]" if s.get("pinned") else ""
            state = "compacted" if s.get("folded") else (s.get("route") or "active")
            lines.append(
                f"    - {s.get('segment_id')}: {s.get('start_step')}..{s.get('end_step')} "
                f"{state}{pin} | {_compact_goal(str(s.get('goal', '')), 64)}"
            )
    return "\n".join(lines)


def _format_context_or_cost(
    cmd_name: str, data: dict[str, Any], *, theme: str, use_rich: bool
) -> Any:
    if cmd_name == "/context":
        return _fmt_context_compact(data, theme=theme, use_rich=use_rich)
    tel = data.get("telemetry") or {}
    cost = tel.get("cost") or {}
    ttl = tel.get("cache_ttl") or {}
    compact = tel.get("compaction_totals") or {}
    segments = data.get("segments") or []

    model = tel.get("model") or "-"
    profile = tel.get("profile") or "-"
    billing = cost.get("billing_mode") or "-"
    pricing_src = cost.get("pricing_source") or "-"
    prompt_t = int(tel.get("prompt_tokens", 0) or 0)
    cached_t = int(tel.get("cached_tokens", 0) or 0)
    uncached_t = int(tel.get("uncached_tokens", 0) or 0)
    cache_w_t = int(tel.get("cache_write_tokens", 0) or 0)
    output_t = int(tel.get("output_tokens", 0) or 0)
    kv_pct = float(tel.get("kv_hit_rate", 0.0) or 0.0) * 100.0

    budget = int(data.get("context_budget") or tel.get("context_budget") or 0)
    active = int(tel.get("est_active_tokens", 0) or 0)
    horizon = data.get("horizon_step", tel.get("horizon_step", 0))
    archived_cnt = len(data.get("archived_step_ids") or [])
    pinned_cnt = len(data.get("pinned_segment_ids") or [])

    ttl_rem = float(ttl.get("seconds_remaining", 0.0) or 0.0)
    ttl_str = "expired" if ttl.get("ttl_expired") else f"{ttl_rem:.0f}s left"

    compact_calls = int(compact.get("compaction_calls", 0) or 0)
    compact_toks = int(compact.get("prompt_tokens", 0) or 0) + int(
        compact.get("completion_tokens", 0) or 0
    )

    if use_rich and _ensure_rich():
        tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 1))
        tbl.add_column(style="bold cyan", no_wrap=True)
        tbl.add_column()
        tbl.add_row("Thread", str(data.get("thread_id") or "-"))
        tbl.add_row(
            "Model / Profile", f"{model}  ({profile}, billing={billing}, src={pricing_src})"
        )
        tbl.add_row(
            "Main Tokens",
            f"prompt={prompt_t:,}  cached={cached_t:,} ({kv_pct:.1f}%)  "
            f"uncached={uncached_t:,}  write={cache_w_t:,}  out={output_t:,}",
        )
        if compact_calls or compact_toks:
            tbl.add_row(
                "Compaction",
                f"calls={compact_calls}  tokens={compact_toks:,}",
            )
        tbl.add_row(
            "Cost / Savings",
            f"turn={_fmt_usd(cost.get('turn_cost_usd'))}  "
            f"session={_fmt_usd(cost.get('session_cost_usd'))}  "
            f"saved={_fmt_usd(cost.get('cache_saved_usd'))}  (cache TTL: {ttl_str})",
        )
        tbl.add_row(
            "Context Window",
            f"active={active:,}/{budget:,}  horizon_step={horizon}  "
            f"segments={len(segments)}  pinned={pinned_cnt}  archived_steps={archived_cnt}",
        )
        renderables: list[Any] = [tbl]
        if segments and cmd_name == "/context":
            seg_tbl = Table(title="Context Segments", box=box.SIMPLE_HEAD, padding=(0, 1))
            seg_tbl.add_column("ID", style="cyan", no_wrap=True)
            seg_tbl.add_column("Steps", no_wrap=True)
            seg_tbl.add_column("State", no_wrap=True)
            seg_tbl.add_column("Goal")
            for s in segments:
                pin = " [pin]" if s.get("pinned") else ""
                state = "compacted" if s.get("folded") else (s.get("route") or "active")
                seg_tbl.add_row(
                    str(s.get("segment_id", "?")),
                    f"{s.get('start_step', '?')}..{s.get('end_step', '?')}",
                    f"{state}{pin}",
                    str(s.get("goal", "")),
                )
            renderables.append(seg_tbl)
        title = (
            "Cost & Token Telemetry"
            if cmd_name in ("/cost", "/usage", "/stats")
            else "Context & Compaction"
        )
        return Panel(
            Group(*renderables), title=title, border_style=_theme_border(theme), box=box.ROUNDED
        )

    lines = [
        f"{'Cost & Telemetry' if cmd_name in ('/cost', '/usage', '/stats') else 'Context & Compaction'}:",
        f"  Thread:   {data.get('thread_id') or '-'}",
        f"  Model:    {model} ({profile}, {billing}, pricing={pricing_src})",
        f"  Tokens:   prompt={prompt_t} cached={cached_t} ({kv_pct:.1f}%) uncached={uncached_t} out={output_t}",
        f"  Compact:  calls={compact_calls} tokens={compact_toks}",
        f"  Cost:     turn={_fmt_usd(cost.get('turn_cost_usd'))} session={_fmt_usd(cost.get('session_cost_usd'))} saved={_fmt_usd(cost.get('cache_saved_usd'))} ({ttl_str})",
        f"  Context:  active={active}/{budget} horizon={horizon} segments={len(segments)} pinned={pinned_cnt} archived={archived_cnt}",
    ]
    if segments and cmd_name == "/context":
        lines.append("  Segments:")
        for s in segments:
            pin = " [pinned]" if s.get("pinned") else ""
            state = "compacted" if s.get("folded") else (s.get("route") or "active")
            lines.append(
                f"    - {s.get('segment_id')}: steps {s.get('start_step')}..{s.get('end_step')} "
                f"state={state}{pin} | {s.get('goal')}"
            )
    return "\n".join(lines)


def _format_threads_list(threads: list[dict[str, Any]], *, theme: str, use_rich: bool) -> Any:
    if not threads:
        return "No saved threads found in this workspace."
    if use_rich and _ensure_rich():
        tbl = Table(title="Saved Threads (resume with /resume <thread_id>)", box=box.SIMPLE_HEAD)
        tbl.add_column("#", style="dim", justify="right")
        tbl.add_column("Thread ID", style="bold cyan", no_wrap=True)
        tbl.add_column("Title")
        tbl.add_column("Updated", style="dim", no_wrap=True)
        tbl.add_column("Workspace", style="dim")
        for i, t in enumerate(threads, start=1):
            tid = str(t.get("thread_id") or t.get("threadId") or "?")
            title = str(t.get("title") or "(untitled)")
            upd = _fmt_ts(t.get("updated_at"))
            ws = str(t.get("workspace_root") or "")
            tbl.add_row(str(i), tid, title, upd, ws)
        return tbl

    lines = ["Saved Threads (use `/resume <thread_id>`):"]
    for i, t in enumerate(threads, start=1):
        tid = t.get("thread_id") or t.get("threadId") or "?"
        title = t.get("title") or "(untitled)"
        upd = _fmt_ts(t.get("updated_at"))
        ws = t.get("workspace_root") or ""
        lines.append(f"  {i:>2}. {tid}  {title:<22}  {upd}  {ws}")
    return "\n".join(lines)


def _format_kv_panel(
    title: str, pairs: list[tuple[str, str]], *, theme: str, use_rich: bool
) -> Any:
    if use_rich and _ensure_rich():
        tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 1))
        tbl.add_column(style="bold cyan", no_wrap=True)
        tbl.add_column()
        for k, v in pairs:
            tbl.add_row(k, v)
        return Panel(tbl, title=title, border_style=_theme_border(theme), box=box.ROUNDED)
    width = max((len(k) for k, _ in pairs), default=8) + 1
    return "\n".join([f"{title}:", *(f"  {k:<{width}} {v}" for k, v in pairs)])


def _format_list_table(
    title: str,
    headers: list[str],
    rows: list[list[str]],
    empty_msg: str,
    *,
    theme: str,
    use_rich: bool,
) -> Any:
    if not rows:
        return empty_msg
    if use_rich and _ensure_rich():
        tbl = Table(title=title, box=box.SIMPLE_HEAD, border_style=_theme_border(theme))
        for idx, h in enumerate(headers):
            tbl.add_column(h, style="bold cyan" if idx == 0 else None)
        for row in rows:
            tbl.add_row(*row)
        return tbl
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    lines = [
        f"{title}:",
        "  " + "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)),
    ]
    for r in rows:
        lines.append("  " + "  ".join(r[i].ljust(widths[i]) for i in range(len(headers))))
    return "\n".join(lines)


def format_command_result(
    cmd_name: str,
    result: Any,
    *,
    theme: str = "default",
    use_rich: bool = False,
) -> Any:
    """Format any slash-command RPC output for clean CLI/TUI display."""
    if not isinstance(result, dict):
        if isinstance(result, list):
            return json.dumps(result, indent=2, ensure_ascii=False, default=str)
        return str(result)

    # /help <command> man page
    if "command" in result and "markdown" in result:
        return format_man_page(
            str(result["command"]),
            str(result["markdown"]),
            theme=theme,
            use_rich=use_rich,
        )

    # Server /help merged dictionary
    if "client" in result and "server" in result:
        return format_help(result, theme=theme, use_rich=use_rich)

    # Unwrap {kind: "message"|"prompt"|"provider_wizard", output: "..."} cleanly
    kind = result.get("kind")
    if isinstance(result.get("output"), str) and kind in (
        "message",
        "prompt",
        "provider_wizard",
        None,
    ):
        text = result["output"]
        if cmd_name == "/status":
            return _format_status_kv(text, theme=theme, use_rich=use_rich)
        return text

    # /mcp
    if "servers" in result and isinstance(result["servers"], list):
        rows = [
            [
                str(s.get("name") or s.get("id") or "?"),
                str(s.get("status") or ("enabled" if s.get("enabled", True) else "disabled")),
                str(s.get("command") or s.get("url") or "-"),
                str(len(s.get("tools") or [])) if isinstance(s.get("tools"), list) else "-",
            ]
            for s in result["servers"]
            if isinstance(s, dict)
        ]
        return _format_list_table(
            "MCP Servers",
            ["Name", "Status", "Endpoint / Command", "Tools"],
            rows,
            "No MCP servers configured. Add one in ~/.tobi/config.toml or via `tobi mcp add`.",
            theme=theme,
            use_rich=use_rich,
        )

    # /plugins /plugin
    if "plugins" in result and isinstance(result["plugins"], list):
        rows = [
            [
                str(p.get("name") or p.get("id") or "?"),
                str(p.get("status") or ("ok" if p.get("ok", True) else "error")),
                str(p.get("version") or "-"),
                str(p.get("summary") or p.get("description") or "-"),
            ]
            for p in result["plugins"]
            if isinstance(p, dict)
        ]
        return _format_list_table(
            "Native Plugins",
            ["Name", "Status", "Version", "Details"],
            rows,
            "No native Python plugins loaded.",
            theme=theme,
            use_rich=use_rich,
        )

    # /hooks
    if kind == "items" and isinstance(result.get("items"), list):
        items = result["items"]
        rows = [
            [
                str(it.get("hook") or it.get("event") or "?"),
                str(it.get("plugin") or it.get("name") or "-"),
                str(it.get("priority") or "-"),
            ]
            for it in items
            if isinstance(it, dict)
        ]
        return _format_list_table(
            "Registered Hooks",
            ["Hook", "Plugin / Handler", "Priority"],
            rows,
            "No middleware hooks registered.",
            theme=theme,
            use_rich=use_rich,
        )

    # /worktree
    if "worktrees" in result and isinstance(result["worktrees"], list):
        rows = [
            [
                str(w.get("branch") or ("(bare)" if w.get("bare") else "-")),
                str(w.get("path") or "?"),
            ]
            for w in result["worktrees"]
            if isinstance(w, dict)
        ]
        return _format_list_table(
            "Git Worktrees",
            ["Branch", "Path"],
            rows,
            "No Git worktrees found.",
            theme=theme,
            use_rich=use_rich,
        )

    # /remote-control
    if "attach_command" in result and "url" in result:
        raw_url = str(result.get("url") or "")
        is_active = bool(
            result.get("active")
            if "active" in result
            else (raw_url and "<port>" not in raw_url and result.get("pairing_token_masked"))
        )
        if is_active:
            pairs = [
                ("Status", "Active (HTTP / WebSocket server running)"),
                ("URL", raw_url or "-"),
                ("Pairing Token", str(result.get("pairing_token_masked") or "-")),
                ("Attach Command", str(result.get("attach_command") or "-")),
            ]
        else:
            pairs = [
                ("Status", "Inactive (in-process mode — no remote HTTP/WS server running)"),
                ("Start Server", "tobi serve --port 8765"),
                ("Attach Later", str(result.get("attach_command") or "tobi attach <thread_id>")),
            ]
        return _format_kv_panel("Remote Control", pairs, theme=theme, use_rich=use_rich)

    # /config
    if "config" in result and isinstance(result["config"], dict):
        cfg = result["config"]
        if not cfg:
            return f"Configuration ({result.get('scope', 'effective')}): empty."
        from tobi_harness.providers.store import dumps_toml

        toml_txt = dumps_toml(cfg).rstrip()
        if use_rich and _ensure_rich():
            return Syntax(toml_txt, "toml", line_numbers=False)
        return toml_txt
    if "key" in result and ("value" in result or "requires_new_thread" in result):
        suffix = " (applies on new thread)" if result.get("requires_new_thread") else ""
        return f"{result['key']} = {result.get('value')!r}{suffix}"

    # /pin /unpin
    if "pinned" in result and "count" in result:
        verb = "Pinned" if result.get("pinned") else "Unpinned"
        return f"{verb} {result['count']} segment(s)."

    # /compact /fold
    if "action" in result and "horizon_step" in result:
        segs = result.get("segments") or []
        return (
            f"Context compaction: action={result['action']} · "
            f"segments={len(segs)} · horizon_step={result['horizon_step']}"
        )

    # /archive
    if "steps" in result and isinstance(result["steps"], list):
        steps = result["steps"]
        if not steps:
            return "No archived steps found."
        blocks = []
        for s in steps:
            if isinstance(s, dict):
                blocks.append(f"--- step {s.get('step_id', '?')} ---\n{s.get('content', '')}")
        return "\n".join(blocks)

    # /fork, /rename, /rewind
    if "parent_thread_id" in result and "thread_id" in result:
        return f"Forked thread {result['thread_id']} from {result['parent_thread_id']} (horizon_step={result.get('horizon_step', 0)})."
    if "rolled_back" in result and "target_turn_id" in result:
        return f"Rolled back to turn {result['target_turn_id']} (restore_workspace={result.get('restore_workspace', False)})."
    if cmd_name == "/rename" and "title" in result and "thread_id" in result:
        return f"Renamed thread {result['thread_id']} to {result['title']!r}."

    # /cost, /usage, /stats, /context
    if "telemetry" in result or "context_budget" in result:
        return _format_context_or_cost(cmd_name, result, theme=theme, use_rich=use_rich)

    # /resume listing
    if "threads" in result and isinstance(result["threads"], list):
        return _format_threads_list(result["threads"], theme=theme, use_rich=use_rich)

    # /resume <id> thread snapshot
    if cmd_name == "/resume" and "thread_id" in result and "frozen_toolset_digest" in result:
        return (
            f"Resumed thread {result['thread_id']} "
            f"(model={result.get('model')}, horizon_step={result.get('horizon_step', 0)}, "
            f"sandbox={result.get('sandbox_policy')})"
        )

    # /clear /new /reset
    if cmd_name in ("/clear", "/new", "/reset") and "thread_id" in result:
        return (
            f"Started fresh thread {result['thread_id']} "
            f"(provider={result.get('provider') or 'auto'}, model={result.get('model') or '-'})"
        )

    # /doctor
    if "checks" in result and isinstance(result["checks"], list):
        return format_doctor(_normalize_doctor(result, backend=result.get("backend", "rpc")))

    # /diff
    if "diff" in result and isinstance(result["diff"], str):
        diff = result["diff"]
        if not diff.strip():
            return "Working tree is clean."
        if use_rich and _ensure_rich():
            return Syntax(diff, "diff", line_numbers=False)
        return diff

    # /btw
    if "answer" in result:
        u = result.get("usage") or {}
        footer = f"[btw · cached={u.get('cached_tokens', 0)}/{u.get('prompt_tokens', 0)}]"
        return f"{result['answer']}\n{footer}"

    # /model /effort /fast /permissions /sandbox (thread.configure)
    if "mid_turn_blocked" in result and "thread_id" in result:
        return (
            f"Updated thread {result['thread_id']}: "
            f"provider={result.get('provider') or 'auto'} "
            f"model={result.get('model')} profile={result.get('profile')} "
            f"sandbox={result.get('sandbox_policy')} approval={result.get('approval_policy')}"
        )

    return json.dumps(result, indent=2, ensure_ascii=False, default=str)


__all__ = [
    "HAS_RICH",
    "THEMES",
    "format_banner",
    "format_command_result",
    "format_help",
    "format_man_page",
    "format_tool_call",
    "strip_ansi",
    "summarize_tool_args",
    "summarize_tool_group",
]
