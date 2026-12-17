"""Codex-style inline interactive Textual picker panels for Tobi TUI."""

from __future__ import annotations

import datetime
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widgets import Button, Checkbox, Input, Markdown, OptionList, Static
from textual.widgets.option_list import Option

_DIFF_SNIPPET = (
    ("31 ", " ", "fn summarize(users: &[User]) -> String {", "normal"),
    ("32 ", "-", "  let n = users.iter().filter(|u| u.ok);", "del"),
    ("32 ", "+", "  let n = users.iter().filter(|u| u.ok).count();", "add"),
    ("33 ", " ", "  let names: Vec<_> = users.map(User::name);", "normal"),
    ("34 ", "-", '  format!("{} active: {:?}", n, names)', "del"),
    ("34 ", "+", '  format!("{n} active: {}", names.join(", "))', "add"),
    ("35 ", "+", "    .trim().to_string()", "add"),
    ("36 ", " ", "}", "normal"),
)

_PERMISSION_TIERS: tuple[tuple[str, str, str, str], ...] = (
    (
        "ask",
        "1. Ask for approval",
        "workspace-write",
        "on-request",
    ),
    (
        "auto",
        "2. Approve for me (Sandbox Auto)",
        "workspace-write",
        "never",
    ),
    (
        "full",
        "3. Full Access (Danger)",
        "danger-full-access",
        "never",
    ),
    (
        "read_only",
        "4. Read Only",
        "read-only",
        "always-ask",
    ),
)

_PERMISSION_DESCS: dict[str, str] = {
    "ask": "Read & edit workspace files; ask before network or risky shell commands.",
    "auto": "Auto-approve workspace edits and safe commands inside the sandbox.",
    "full": "Unrestricted file/shell access without prompts (use with caution).",
    "read_only": "Read workspace files; require approval for edits or shell commands.",
}


class ThemeSelected(Message):
    """Message emitted when a user selects a TUI theme from the theme picker."""

    def __init__(self, theme_name: str) -> None:
        self.theme_name = theme_name
        super().__init__()


class ModelSelected(Message):
    """Message emitted when a user selects a model from the model picker."""

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        super().__init__()


class ThreadSelected(Message):
    """Message emitted when a user selects a thread to resume."""

    def __init__(self, thread_id: str) -> None:
        self.thread_id = thread_id
        super().__init__()


class PermissionsSelected(Message):
    """Message emitted when a user chooses a sandbox/approval security tier."""

    def __init__(self, sandbox_policy: str, approval_policy: str) -> None:
        self.sandbox_policy = sandbox_policy
        self.approval_policy = approval_policy
        super().__init__()


class ApprovalDecided(Message):
    """Message emitted when a user approves or denies a pending tool approval."""

    def __init__(self, approval_id: str, decision: str) -> None:
        self.approval_id = approval_id
        self.decision = decision
        super().__init__()


class PlanApprovalDecided(Message):
    """Message emitted when a user approves, revises, or rejects an implementation plan."""

    def __init__(self, approval_id: str, decision: str, feedback: str = "") -> None:
        self.approval_id = approval_id
        self.decision = decision
        self.feedback = feedback
        super().__init__()


class QuestionSubmitted(Message):
    """Message emitted when a user submits or cancels an interactive question prompt."""

    def __init__(
        self, question_id: str, answers: list[dict[str, Any]], *, cancelled: bool = False
    ) -> None:
        self.question_id = question_id
        self.answers = answers
        self.cancelled = cancelled
        super().__init__()


class UndoTurnConfirmed(Message):
    """Message emitted when a user confirms rolling back to a previous turn."""

    def __init__(self, target_turn_id: str, restore_workspace: bool) -> None:
        self.target_turn_id = target_turn_id
        self.restore_workspace = restore_workspace
        super().__init__()


class PickerCancelled(Message):
    """Message emitted when a user dismisses an inline picker without selecting."""

    pass


def _to_rich_color(val: Any, fallback: str | None) -> str | None:
    if not isinstance(val, str) or not val:
        return fallback
    low = val.strip().lower()
    if low in ("ansi_default", "transparent", "auto"):
        return fallback
    if low.startswith("ansi_"):
        return low[5:]
    return val


def _render_diff_preview(theme_obj: Any) -> Text:
    is_dark = bool(getattr(theme_obj, "dark", True))
    fg = _to_rich_color(getattr(theme_obj, "foreground", None), "white" if is_dark else "black")
    fg = fg or ("white" if is_dark else "black")
    ok_col = _to_rich_color(getattr(theme_obj, "success", None), "green") or "green"
    err_col = _to_rich_color(getattr(theme_obj, "error", None), "red") or "red"
    primary = _to_rich_color(getattr(theme_obj, "primary", None), "cyan") or "cyan"
    add_bg = "#193524" if is_dark else "#d4f8db"
    del_bg = "#3b1d24" if is_dark else "#ffdce0"

    txt = Text()
    txt.append(f"Theme: {getattr(theme_obj, 'name', 'default')}\n\n", style=f"bold {primary}")
    width = 48
    for ln, sign, code, kind in _DIFF_SNIPPET:
        pad = " " * max(1, width - len(ln) - len(sign) - 1 - len(code))
        if kind == "add":
            txt.append(f"{ln}", style=f"dim {fg} on {add_bg}")
            txt.append(f"{sign} ", style=f"bold {ok_col} on {add_bg}")
            txt.append(f"{code}{pad}\n", style=f"{fg} on {add_bg}")
        elif kind == "del":
            txt.append(f"{ln}", style=f"dim {fg} on {del_bg}")
            txt.append(f"{sign} ", style=f"bold {err_col} on {del_bg}")
            txt.append(f"{code}{pad}\n", style=f"{fg} on {del_bg}")
        else:
            txt.append(f"{ln}", style=f"dim {fg}")
            txt.append(f"{sign} {code}\n", style=fg)
    txt.append("\n↑/↓ preview · enter apply · esc cancel", style="dim")
    return txt


def render_theme_diff_preview(theme_obj: Any) -> Text:
    """Render a Codex-style syntax diff preview ``Text`` for a Textual theme."""
    return _render_diff_preview(theme_obj)


_PICKER_MAX_VISIBLE = 80


class ThemePickerPanel(Vertical):
    """Split-pane theme picker with live syntax diff preview (Codex-style)."""

    def __init__(self, available_themes: list[str], current_theme: str) -> None:
        super().__init__(id="picker-panel", classes="picker-panel")
        self._themes = sorted(available_themes)
        self._initial_theme = current_theme
        self._theme_entries: list[tuple[str, str, str]] = [
            (n, n.lower(), f"{n} (current)" if n == current_theme else n) for n in self._themes
        ]
        self._filtered = list(self._themes)

    def compose(self) -> ComposeResult:
        with Horizontal(id="theme-split"):
            with Vertical(id="theme-left"):
                yield Static(
                    "[bold]Select Syntax Theme[/bold]\n[dim]Move ↑/↓ to live preview[/dim]",
                    classes="picker-header",
                )
                yield Input(placeholder="Type to filter themes...", id="theme-filter")
                yield OptionList(*self._make_options(self._theme_entries), id="theme-options")
                yield Static("[dim]enter select · esc back[/dim]", classes="picker-hint")
            yield Static("", id="theme-preview")

    def _make_options(self, entries: list[tuple[str, str, str]]) -> list[Option]:
        return [Option(label, id=name) for name, _, label in entries[:_PICKER_MAX_VISIBLE]]

    def on_mount(self) -> None:
        ol = self.query_one("#theme-options", OptionList)
        visible = self._filtered[:_PICKER_MAX_VISIBLE]
        if self._initial_theme in visible:
            ol.highlighted = visible.index(self._initial_theme)
        self._update_preview(self._initial_theme)
        self.query_one("#theme-filter", Input).focus()

    def _update_preview(self, theme_name: str) -> None:
        t_obj = self.app.get_theme(theme_name) or self.app.get_theme(self._initial_theme)
        if t_obj is not None:
            self.query_one("#theme-preview", Static).update(_render_diff_preview(t_obj))

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "theme-filter":
            return
        q = event.value.strip().lower()
        matched = [e for e in self._theme_entries if not q or q in e[1]]
        self._filtered = [e[0] for e in matched]
        ol = self.query_one("#theme-options", OptionList)
        ol.clear_options()
        ol.add_options(self._make_options(matched))
        if self._filtered:
            ol.highlighted = 0
            self.app.theme = self._filtered[0]
            self._update_preview(self._filtered[0])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "theme-filter":
            return
        ol = self.query_one("#theme-options", OptionList)
        opt = ol.highlighted_option
        if opt is not None and opt.id:
            self.post_message(ThemeSelected(str(opt.id)))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "theme-options" or not event.option.id:
            return
        name = str(event.option.id)
        if name in self._themes:
            self.app.theme = name
            self._update_preview(name)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "theme-options" or not event.option.id:
            return
        self.post_message(ThemeSelected(str(event.option.id)))

    def on_key(self, event: Any) -> None:
        ol = self.query_one("#theme-options", OptionList)
        if event.key == "escape":
            event.stop()
            self.app.theme = self._initial_theme
            self.post_message(PickerCancelled())
        elif event.key == "down":
            event.stop()
            ol.action_cursor_down()
        elif event.key == "up":
            event.stop()
            ol.action_cursor_up()


class ModelPickerPanel(Vertical):
    """Inline model selector populated from ``provider.models`` + current defaults."""

    def __init__(self, models: list[dict[str, Any]], current_model: str) -> None:
        super().__init__(id="picker-panel", classes="picker-panel")
        self._models = models
        self._current = current_model
        # Precompute (raw_dict, id, lower_id, label_suffix) once so keystrokes
        # avoid repeated str/lower/context-window formatting over large catalogs.
        entries: list[tuple[dict[str, Any], str, str, str]] = []
        for m in models:
            mid = str(m.get("id") or "")
            if not mid:
                continue
            cur = " (current)" if mid == current_model else ""
            ctx = m.get("context_window")
            meta = f"  [{ctx // 1000}k]" if isinstance(ctx, int) and ctx > 0 else ""
            entries.append((m, mid, mid.lower(), f"{mid}{cur}{meta}"))
        self._entries = entries
        self._filtered_entries = list(entries)
        self._filtered = [e[0] for e in entries]

    def _hint_text(self, total: int) -> str:
        if total > _PICKER_MAX_VISIBLE:
            return (
                f"[dim]showing top {_PICKER_MAX_VISIBLE} of {total:,} — "
                "type to narrow · enter select · esc back[/dim]"
            )
        return "[dim]enter select · esc back[/dim]"

    def compose(self) -> ComposeResult:
        yield Static(
            "[bold]Select Model[/bold]  [dim](type to filter or enter custom ID)[/dim]",
            classes="picker-header",
        )
        yield Input(placeholder="Filter or type model ID...", id="model-filter")
        yield OptionList(*self._make_options(self._filtered_entries), id="model-options")
        yield Static(
            self._hint_text(len(self._filtered_entries)), id="model-hint", classes="picker-hint"
        )

    def _make_options(self, entries: list[tuple[dict[str, Any], str, str, str]]) -> list[Option]:
        return [
            Option(f"{idx}. {label}", id=mid)
            for idx, (_, mid, _, label) in enumerate(entries[:_PICKER_MAX_VISIBLE], start=1)
        ]

    def on_mount(self) -> None:
        ol = self.query_one("#model-options", OptionList)
        visible_ids = [e[1] for e in self._filtered_entries[:_PICKER_MAX_VISIBLE]]
        if self._current in visible_ids:
            ol.highlighted = visible_ids.index(self._current)
        elif visible_ids:
            ol.highlighted = 0
        self.query_one("#model-filter", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "model-filter":
            return
        q = event.value.strip().lower()
        matched = [e for e in self._entries if not q or q in e[2]]
        self._filtered_entries = matched
        self._filtered = [e[0] for e in matched]
        ol = self.query_one("#model-options", OptionList)
        ol.clear_options()
        ol.add_options(self._make_options(matched))
        if matched:
            ol.highlighted = 0
        self.query_one("#model-hint", Static).update(self._hint_text(len(matched)))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "model-filter":
            return
        ol = self.query_one("#model-options", OptionList)
        opt = ol.highlighted_option
        if opt is not None and opt.id:
            self.post_message(ModelSelected(str(opt.id)))
            return
        typed = event.value.strip()
        if typed:
            self.post_message(ModelSelected(typed))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "model-options" or not event.option.id:
            return
        self.post_message(ModelSelected(str(event.option.id)))

    def on_key(self, event: Any) -> None:
        ol = self.query_one("#model-options", OptionList)
        if event.key == "escape":
            event.stop()
            self.post_message(PickerCancelled())
        elif event.key == "down":
            event.stop()
            ol.action_cursor_down()
        elif event.key == "up":
            event.stop()
            ol.action_cursor_up()


class PermissionsPickerPanel(Vertical):
    """Codex-style sandbox + approval policy tier picker."""

    def __init__(self, current_sandbox: str, current_approval: str) -> None:
        super().__init__(id="picker-panel", classes="picker-panel")
        self._current = (current_sandbox, current_approval)

    def compose(self) -> ComposeResult:
        yield Static("[bold]Update Model Permissions[/bold]", classes="picker-header")
        opts: list[Option] = []
        for key, title, sbx, apr in _PERMISSION_TIERS:
            cur = " (current)" if (sbx, apr) == self._current else ""
            desc = _PERMISSION_DESCS[key]
            opts.append(Option(f"{title}{cur}  —  [dim]{desc}[/dim]", id=f"{sbx}|{apr}"))
        yield OptionList(*opts, id="perm-options")
        yield Static("[dim]enter select · esc back[/dim]", classes="picker-hint")

    def on_mount(self) -> None:
        ol = self.query_one("#perm-options", OptionList)
        for idx, (_, _, sbx, apr) in enumerate(_PERMISSION_TIERS):
            if (sbx, apr) == self._current:
                ol.highlighted = idx
                break
        ol.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "perm-options" or not event.option.id:
            return
        sbx, _, apr = str(event.option.id).partition("|")
        self.post_message(PermissionsSelected(sbx, apr))

    def on_key(self, event: Any) -> None:
        if event.key == "escape":
            event.stop()
            self.post_message(PickerCancelled())


class ApprovalPanel(Vertical):
    """Interactive approval prompt for ``approval.requested`` events."""

    def __init__(self, approval: dict[str, Any]) -> None:
        super().__init__(id="picker-panel", classes="picker-panel approval-panel")
        self._ap = approval
        self._ap_id = str(approval.get("approval_id") or "")
        self._suggested_prefix = str(approval.get("suggested_prefix") or "").strip()

    def compose(self) -> ComposeResult:
        tool = self._ap.get("tool_name") or "tool"
        reason = self._ap.get("reason") or "requires confirmation"
        preview = self._ap.get("command_preview") or ""
        yield Static(
            f"[bold yellow]Approval Required:[/bold yellow] {tool}\n"
            f"[dim]{reason}[/dim]" + (f"\n[cyan]{preview}[/cyan]" if preview else ""),
            classes="picker-header",
        )
        with Horizontal(id="approval-buttons"):
            yield Button("Allow once (y)", id="apr-once", variant="success")
            yield Button("Allow thread (a)", id="apr-thread", variant="primary")
            if self._suggested_prefix:
                yield Button(
                    f"Always '{self._suggested_prefix}' (p)",
                    id="apr-prefix",
                    variant="default",
                )
            yield Button("Deny (n)", id="apr-deny", variant="error")

    def on_mount(self) -> None:
        self.query_one("#apr-once", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        mapping = {
            "apr-once": "allow_once",
            "apr-thread": "allow_thread",
            "apr-prefix": "allow_prefix",
            "apr-deny": "deny",
        }
        decision = mapping.get(event.button.id or "")
        if decision:
            self.post_message(ApprovalDecided(self._ap_id, decision))

    def on_key(self, event: Any) -> None:
        if event.key == "y":
            event.stop()
            self.post_message(ApprovalDecided(self._ap_id, "allow_once"))
        elif event.key == "a":
            event.stop()
            self.post_message(ApprovalDecided(self._ap_id, "allow_thread"))
        elif event.key == "p" and self._suggested_prefix:
            event.stop()
            self.post_message(ApprovalDecided(self._ap_id, "allow_prefix"))
        elif event.key in ("n", "escape"):
            event.stop()
            self.post_message(ApprovalDecided(self._ap_id, "deny"))


def _fmt_updated_ts(raw: Any) -> str:
    if isinstance(raw, (int, float)) and raw > 0:
        return datetime.datetime.fromtimestamp(float(raw)).strftime("%Y-%m-%d %H:%M")
    return str(raw or "-")[:16]


class ResumePickerPanel(Vertical):
    """Inline interactive thread selector opened by ``/resume`` (Enter or click)."""

    def __init__(self, threads: list[dict[str, Any]], current_thread_id: str | None) -> None:
        super().__init__(id="picker-panel", classes="picker-panel")
        self._threads = list(threads)
        self._current = current_thread_id
        # Precompute (thread_dict, tid, search_haystack, idx_str, body_markup) once
        # so filtering avoids per-keystroke timestamp formatting and lowercasing.
        entries: list[tuple[dict[str, Any], str, str, str, str]] = []
        for idx, t in enumerate(self._threads, start=1):
            tid = str(t.get("thread_id") or t.get("threadId") or "")
            if not tid:
                continue
            raw_title = str(t.get("title") or "")
            title = (raw_title or "(empty)").replace("\n", " ")
            if len(title) > 44:
                title = title[:43] + "…"
            cur = " (current)" if tid == current_thread_id else ""
            short_id = tid[:16]
            upd = _fmt_updated_ts(t.get("updated_at"))
            haystack = f"{raw_title.lower()}\x00{tid.lower()}"
            body = f"{title}{cur}  [dim]{short_id} · {upd}[/dim]"
            entries.append((t, tid, haystack, str(idx), body))
        self._entries = entries
        self._filtered_entries = list(entries)
        self._filtered = [e[0] for e in entries]

    def _hint_text(self, total: int) -> str:
        if total > _PICKER_MAX_VISIBLE:
            return (
                f"[dim]showing top {_PICKER_MAX_VISIBLE} of {total:,} — "
                "type to narrow · enter resume · esc back[/dim]"
            )
        return "[dim]enter resume · esc back[/dim]"

    def compose(self) -> ComposeResult:
        yield Static(
            "[bold]Resume Thread[/bold]  [dim](type to filter, ↑/↓ + enter or click to resume)[/dim]",
            classes="picker-header",
        )
        yield Input(placeholder="Filter by title or thread ID...", id="resume-filter")
        yield OptionList(*self._make_options(self._filtered_entries), id="resume-options")
        yield Static(
            self._hint_text(len(self._filtered_entries)), id="resume-hint", classes="picker-hint"
        )

    def _make_options(
        self, entries: list[tuple[dict[str, Any], str, str, str, str]]
    ) -> list[Option]:
        return [
            Option(f"{idx}. {body}", id=tid)
            for idx, (_, tid, _, _, body) in enumerate(entries[:_PICKER_MAX_VISIBLE], start=1)
        ]

    def on_mount(self) -> None:
        ol = self.query_one("#resume-options", OptionList)
        visible_ids = [e[1] for e in self._filtered_entries[:_PICKER_MAX_VISIBLE]]
        if self._current and self._current in visible_ids:
            ol.highlighted = visible_ids.index(self._current)
        elif visible_ids:
            ol.highlighted = 0
        self.query_one("#resume-filter", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "resume-filter":
            return
        q = event.value.strip().lower()
        if not q:
            matched = list(self._entries)
        else:
            matched = [e for e in self._entries if q in e[2] or q == e[3]]
        self._filtered_entries = matched
        self._filtered = [e[0] for e in matched]
        ol = self.query_one("#resume-options", OptionList)
        ol.clear_options()
        ol.add_options(self._make_options(matched))
        if matched:
            ol.highlighted = 0
        self.query_one("#resume-hint", Static).update(self._hint_text(len(matched)))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "resume-filter":
            return
        ol = self.query_one("#resume-options", OptionList)
        opt = ol.highlighted_option
        if opt is not None and opt.id:
            self.post_message(ThreadSelected(str(opt.id)))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "resume-options" or not event.option.id:
            return
        self.post_message(ThreadSelected(str(event.option.id)))

    def on_key(self, event: Any) -> None:
        ol = self.query_one("#resume-options", OptionList)
        if event.key == "escape":
            event.stop()
            self.post_message(PickerCancelled())
        elif event.key == "down":
            event.stop()
            ol.action_cursor_down()
        elif event.key == "up":
            event.stop()
            ol.action_cursor_up()


def _fmt_window_short(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n // 1_000}k"
    return str(n)


def _bar_left(active: int, budget: int, width: int = 20) -> tuple[str, float]:
    if budget <= 0:
        return f"[{'░' * width}]", 100.0
    used_ratio = max(0.0, min(1.0, active / budget))
    left_pct = max(0.0, (1.0 - used_ratio) * 100.0)
    # Filled portion represents remaining context capacity like Codex's "100% left" bar
    filled = round((1.0 - used_ratio) * width)
    return f"[{'█' * filled}{'░' * (width - filled)}]", left_pct


def _fmt_usd_opt(val: Any) -> str:
    if isinstance(val, (int, float)):
        return f"${val:.4f}"
    return "n/a"


class SessionStatusPanel(Vertical):
    """Codex-style tabbed bottom drawer for ``/status``, ``/context``, and ``/cost``."""

    _TABS: tuple[tuple[str, str], ...] = (
        ("overview", "Overview"),
        ("context", "Context"),
        ("cost", "Cost"),
    )

    def __init__(
        self,
        inspect_data: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        version: str = "0.1.0",
        initial_tab: str = "overview",
    ) -> None:
        super().__init__(id="picker-panel", classes="picker-panel drawer-panel")
        self._data = dict(inspect_data or {})
        self._snapshot = dict(snapshot or {})
        self._version = version
        valid_ids = {k for k, _ in self._TABS}
        self._tab = initial_tab if initial_tab in valid_ids else "overview"

    def compose(self) -> ComposeResult:
        with Horizontal(id="drawer-header"):
            yield Static("[bold cyan]>_[/bold cyan] [bold]Session status[/bold]", id="drawer-title")
            yield Static(f"[dim]v{self._version}[/dim]", id="drawer-version")
        with Horizontal(id="status-tabs"):
            for tid, label in self._TABS:
                cls = "status-tab -active" if tid == self._tab else "status-tab"
                yield Button(label, id=f"tab-{tid}", classes=cls)
        with VerticalScroll(id="drawer-scroll"):
            yield Static("", id="drawer-body")
        yield Static(
            "[dim]←/→ tabs · ↑/↓ scroll · c copy all · esc close[/dim]",
            classes="picker-hint",
        )

    def on_mount(self) -> None:
        self._render_active_tab()
        self.query_one("#drawer-scroll", VerticalScroll).focus()

    def _switch_tab(self, tab_id: str) -> None:
        if tab_id == self._tab:
            return
        self._tab = tab_id
        for tid, _ in self._TABS:
            btn = self.query_one(f"#tab-{tid}", Button)
            if tid == tab_id:
                btn.add_class("-active")
            else:
                btn.remove_class("-active")
        self._render_active_tab()
        self.query_one("#drawer-scroll", VerticalScroll).scroll_to(y=0, animate=False)

    def _tab_text_and_plain(self) -> tuple[Text, str]:
        data = self._data
        tel = data.get("telemetry") or {}
        cost = tel.get("cost") or {}
        ttl = tel.get("cache_ttl") or {}
        compact = tel.get("compaction_totals") or {}
        segments = data.get("segments") or []

        model = str(tel.get("model") or self._snapshot.get("model") or "-")
        provider = str(self._snapshot.get("provider") or "auto")
        profile = str(tel.get("profile") or self._snapshot.get("profile") or "-")
        sandbox = str(self._snapshot.get("sandbox_policy") or "workspace-write")
        approval = str(self._snapshot.get("approval_policy") or "on-request")
        tid = str(data.get("thread_id") or self._snapshot.get("thread_id") or "-")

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
        billing = cost.get("billing_mode") or "-"
        pricing_src = cost.get("pricing_source") or "-"
        compact_calls = int(compact.get("compaction_calls", 0) or 0)
        compact_toks = int(compact.get("prompt_tokens", 0) or 0) + int(
            compact.get("completion_tokens", 0) or 0
        )

        txt = Text()

        def _kv(label: str, value: str, *, val_style: str = "") -> None:
            txt.append(f"{label:<16} ", style="dim")
            txt.append(value + "\n", style=val_style)

        if self._tab == "overview":
            total_tok = prompt_t + output_t
            bar, left_pct = _bar_left(active, budget)
            _kv("Provider/Model:", f"{provider}/{model}  ({profile})", val_style="bold")
            _kv(
                "Token usage:",
                f"{total_tok:,} total  ({prompt_t:,} input · {cached_t:,} cached · {output_t:,} output)",
            )
            _kv(
                "Context window:",
                f"{bar}  {left_pct:.1f}% left  ({active:,} used / {_fmt_window_short(budget)} = {budget:,})",
            )
            _kv(
                "Session cost:",
                f"{_fmt_usd_opt(cost.get('session_cost_usd'))}  "
                f"(saved {_fmt_usd_opt(cost.get('cache_saved_usd'))} · kv {kv_pct:.1f}% · cache TTL: {ttl_str})",
            )
            _kv("Permissions:", f"sandbox={sandbox} · approval={approval}")
            _kv("Thread:", tid, val_style="cyan")
        elif self._tab == "context":
            used_pct = (active / budget * 100.0) if budget > 0 else 0.0
            ratio = max(0.0, min(1.0, active / budget)) if budget > 0 else 0.0
            filled = round(ratio * 20)
            used_bar = f"[{'█' * filled}{'░' * (20 - filled)}]"
            _kv("Model:", f"{model}  ({profile})", val_style="bold")
            _kv("Window:", f"{used_bar}  {active:,} / {budget:,} ({used_pct:.1f}% used)")
            _kv(
                "KV Cache:",
                f"hit={kv_pct:.1f}%  cached={cached_t:,}  prompt={prompt_t:,}"
                if prompt_t > 0
                else "not yet measured",
            )
            _kv(
                "Compaction:",
                f"horizon={horizon}  segments={len(segments)}  pinned={pinned_cnt}  archived={archived_cnt}",
            )
            if segments:
                txt.append("\nContext Segments\n", style="bold cyan")
                for s in segments[-10:]:
                    sid = str(s.get("segment_id", "?"))
                    rng = f"{s.get('start_step', '?')}..{s.get('end_step', '?')}"
                    pin = " [pin]" if s.get("pinned") else ""
                    state = (
                        f"{'compacted' if s.get('folded') else (s.get('route') or 'active')}{pin}"
                    )
                    goal = " ".join(str(s.get("goal", "")).split())
                    if len(goal) > 64:
                        goal = goal[:63].rstrip(", ") + "…"
                    txt.append(f"  {sid:<7}", style="cyan")
                    txt.append(f" {rng:<7} {state:<10} ", style="dim")
                    txt.append(f"{goal}\n")
                if len(segments) > 10:
                    txt.append(f"  … (+{len(segments) - 10} earlier segments)\n", style="dim")
        else:  # cost
            _kv(
                "Model / Profile:",
                f"{model}  ({profile}, billing={billing}, src={pricing_src})",
                val_style="bold",
            )
            _kv(
                "Main Tokens:",
                f"prompt={prompt_t:,}  cached={cached_t:,} ({kv_pct:.1f}%)  "
                f"uncached={uncached_t:,}  write={cache_w_t:,}  out={output_t:,}",
            )
            if compact_calls or compact_toks:
                _kv(
                    "Compaction:",
                    f"calls={compact_calls}  tokens={compact_toks:,}",
                )
            _kv(
                "Cost / Savings:",
                f"turn={_fmt_usd_opt(cost.get('turn_cost_usd'))}  "
                f"session={_fmt_usd_opt(cost.get('session_cost_usd'))}  "
                f"saved={_fmt_usd_opt(cost.get('cache_saved_usd'))}  (cache TTL: {ttl_str})",
            )
            _kv(
                "Context Window:",
                f"active={active:,}/{budget:,}  horizon={horizon}  segments={len(segments)}  pinned={pinned_cnt}  archived={archived_cnt}",
            )
            _kv("Thread:", tid, val_style="cyan")

        return txt, txt.plain.rstrip()

    def _render_active_tab(self) -> None:
        txt, _ = self._tab_text_and_plain()
        self.query_one("#drawer-body", Static).update(txt)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("tab-"):
            self._switch_tab(bid[4:])
            self.query_one("#drawer-scroll", VerticalScroll).focus()

    def on_key(self, event: Any) -> None:
        scroll = self.query_one("#drawer-scroll", VerticalScroll)
        tab_ids = [k for k, _ in self._TABS]
        idx = tab_ids.index(self._tab)
        if event.key in ("escape", "q"):
            event.stop()
            self.post_message(PickerCancelled())
        elif event.key in ("left", "h"):
            event.stop()
            self._switch_tab(tab_ids[(idx - 1) % len(tab_ids)])
        elif event.key in ("right", "l", "tab"):
            event.stop()
            self._switch_tab(tab_ids[(idx + 1) % len(tab_ids)])
        elif event.key in ("1", "2", "3"):
            event.stop()
            self._switch_tab(tab_ids[int(event.key) - 1])
        elif event.key in ("down", "j"):
            event.stop()
            scroll.scroll_down(animate=False)
        elif event.key in ("up", "k"):
            event.stop()
            scroll.scroll_up(animate=False)
        elif event.key == "pagedown":
            event.stop()
            scroll.scroll_page_down(animate=False)
        elif event.key == "pageup":
            event.stop()
            scroll.scroll_page_up(animate=False)
        elif event.key == "c":
            event.stop()
            _, plain = self._tab_text_and_plain()
            self.app.copy_to_clipboard(plain)
            self.app.notify("Copied status to clipboard", timeout=1.5)


class InspectorDrawerPanel(Vertical):
    """Ephemeral scrollable bottom drawer for ``/help``, ``/doctor``, ``?``, etc."""

    def __init__(
        self,
        title: str,
        body: Any,
        *,
        copy_text: str = "",
        subtitle: str = "",
        is_markdown: bool = False,
    ) -> None:
        super().__init__(id="picker-panel", classes="picker-panel drawer-panel")
        self._title = title
        self._body = body
        self._copy_text = copy_text or (str(body) if isinstance(body, str) else "")
        self._subtitle = subtitle
        self._is_markdown = is_markdown

    def compose(self) -> ComposeResult:
        with Horizontal(id="drawer-header"):
            yield Static(f"[bold cyan]>_[/bold cyan] [bold]{self._title}[/bold]", id="drawer-title")
            yield Static(
                f"[dim]{self._subtitle}[/dim]" if self._subtitle else "", id="drawer-version"
            )
        with VerticalScroll(id="drawer-scroll"):
            if self._is_markdown:
                yield Markdown(str(self._body), id="drawer-md")
            else:
                yield Static(self._body, id="drawer-body")
        yield Static("[dim]↑/↓ scroll · c copy all · esc close[/dim]", classes="picker-hint")

    def on_mount(self) -> None:
        self.query_one("#drawer-scroll", VerticalScroll).focus()

    def on_key(self, event: Any) -> None:
        scroll = self.query_one("#drawer-scroll", VerticalScroll)
        if event.key in ("escape", "q"):
            event.stop()
            self.post_message(PickerCancelled())
        elif event.key in ("down", "j"):
            event.stop()
            scroll.scroll_down(animate=False)
        elif event.key in ("up", "k"):
            event.stop()
            scroll.scroll_up(animate=False)
        elif event.key == "pagedown":
            event.stop()
            scroll.scroll_page_down(animate=False)
        elif event.key == "pageup":
            event.stop()
            scroll.scroll_page_up(animate=False)
        elif event.key == "c":
            event.stop()
            if self._copy_text:
                self.app.copy_to_clipboard(self._copy_text)
                self.app.notify("Copied output to clipboard", timeout=1.5)


class QuestionPanel(Vertical):
    """Interactive prompt panel for ``question.requested`` events."""

    def __init__(self, question_payload: dict[str, Any]) -> None:
        super().__init__(id="picker-panel", classes="picker-panel question-panel")
        self._payload = question_payload
        self._qid = str(question_payload.get("question_id") or "")
        self._questions: list[dict[str, Any]] = [
            q for q in (question_payload.get("questions") or []) if isinstance(q, dict)
        ]
        self._selected: dict[str, list[str]] = {}
        self._other: dict[str, str] = {}

    def compose(self) -> ComposeResult:
        title = str(self._payload.get("title") or "Questions for you").strip()
        yield Static(f"[bold cyan]{title}[/bold cyan]", classes="picker-header")
        with VerticalScroll(id="drawer-scroll"):
            for idx, q in enumerate(self._questions, 1):
                qid = str(q.get("id") or f"q{idx}")
                q_text = str(q.get("question") or "").strip()
                opts = q.get("options") if isinstance(q.get("options"), list) else []
                multi = bool(q.get("multi_select", False))
                mode_tag = " (multi-select)" if multi and opts else ""
                yield Static(f"[bold]{idx}. {q_text}[/bold][dim]{mode_tag}[/dim]")
                for oidx, opt in enumerate(opts):
                    if not isinstance(opt, dict):
                        continue
                    lbl = str(opt.get("label") or "").strip()
                    desc = str(opt.get("description") or "").strip()
                    cb_lbl = f"{lbl} — {desc}" if desc else lbl
                    yield Checkbox(cb_lbl, id=f"qcb-{idx}-{oidx}", name=f"{qid}::{lbl}")
                if q.get("allow_other", True) or not opts:
                    yield Input(
                        placeholder="Other / custom answer...",
                        id=f"qother-{idx}",
                        name=qid,
                    )
        with Horizontal(id="approval-buttons"):
            yield Button("Submit", id="q-submit", variant="success")
            yield Button("Skip", id="q-cancel", variant="error")

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        raw_name = str(event.checkbox.name or "")
        if "::" not in raw_name:
            return
        qid, lbl = raw_name.split("::", 1)
        q_meta = next(
            (q for i, q in enumerate(self._questions, 1) if str(q.get("id") or f"q{i}") == qid),
            {},
        )
        multi = bool(q_meta.get("multi_select", False))
        cur = list(self._selected.get(qid, []))
        if event.value:
            if not multi:
                for cb in self.query(Checkbox):
                    cname = str(cb.name or "")
                    if cb is not event.checkbox and cname.startswith(f"{qid}::") and cb.value:
                        cb.value = False
                cur = [lbl]
            elif lbl not in cur:
                cur.append(lbl)
        else:
            cur = [x for x in cur if x != lbl]
        self._selected[qid] = cur

    def on_input_changed(self, event: Input.Changed) -> None:
        if (event.input.id or "").startswith("qother-") and event.input.name:
            self._other[str(event.input.name)] = event.value

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "q-cancel":
            self.post_message(QuestionSubmitted(self._qid, [], cancelled=True))
            return
        if event.button.id == "q-submit":
            answers: list[dict[str, Any]] = []
            for idx, q in enumerate(self._questions, 1):
                qid = str(q.get("id") or f"q{idx}")
                q_text = str(q.get("question") or "").strip()
                entry: dict[str, Any] = {
                    "id": qid,
                    "question": q_text,
                    "selected": list(self._selected.get(qid, [])),
                }
                ot = str(self._other.get(qid) or "").strip()
                if ot:
                    entry["other_text"] = ot
                answers.append(entry)
            self.post_message(QuestionSubmitted(self._qid, answers, cancelled=False))

    def on_key(self, event: Any) -> None:
        if event.key == "escape":
            event.stop()
            self.post_message(QuestionSubmitted(self._qid, [], cancelled=True))


class PlanApprovalPanel(Vertical):
    """Interactive plan review prompt for ``plan.approval_requested`` events."""

    def __init__(self, plan_approval: dict[str, Any]) -> None:
        super().__init__(id="picker-panel", classes="picker-panel plan-approval-panel")
        self._pa = plan_approval
        self._ap_id = str(plan_approval.get("approval_id") or "")

    def compose(self) -> ComposeResult:
        title = str(self._pa.get("title") or "Implementation Plan")
        summary = str(self._pa.get("summary") or "").strip()
        plan_text = str(self._pa.get("plan") or "")
        hdr = f"[bold yellow]Plan Ready for Review:[/bold yellow] {title}"
        if summary:
            hdr += f"\n[dim]{summary}[/dim]"
        yield Static(hdr, classes="picker-header")
        with VerticalScroll(id="drawer-scroll"):
            yield Markdown(plan_text, id="drawer-md")
        yield Input(
            placeholder="Optional revision feedback (Enter to request revisions)...",
            id="plan-feedback",
        )
        with Horizontal(id="approval-buttons"):
            yield Button("Approve & Execute (y)", id="plan-approve", variant="success")
            yield Button("Revise (r)", id="plan-revise", variant="primary")
            yield Button("Reject (n)", id="plan-reject", variant="error")

    def on_mount(self) -> None:
        self.query_one("#plan-approve", Button).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "plan-feedback":
            event.stop()
            fb = event.value.strip()
            self.post_message(PlanApprovalDecided(self._ap_id, "revise", fb))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        fb = self.query_one("#plan-feedback", Input).value.strip()
        if bid == "plan-approve":
            self.post_message(PlanApprovalDecided(self._ap_id, "approve"))
        elif bid == "plan-revise":
            self.post_message(PlanApprovalDecided(self._ap_id, "revise", fb))
        elif bid == "plan-reject":
            self.post_message(PlanApprovalDecided(self._ap_id, "reject", fb))

    def on_key(self, event: Any) -> None:
        fb_input = self.query_one("#plan-feedback", Input)
        if fb_input.has_focus:
            if event.key == "escape":
                event.stop()
                self.query_one("#plan-approve", Button).focus()
            return
        if event.key == "y":
            event.stop()
            self.post_message(PlanApprovalDecided(self._ap_id, "approve"))
        elif event.key == "r":
            event.stop()
            fb = fb_input.value.strip()
            if fb:
                self.post_message(PlanApprovalDecided(self._ap_id, "revise", fb))
            else:
                fb_input.focus()
        elif event.key in ("n", "escape"):
            event.stop()
            self.post_message(PlanApprovalDecided(self._ap_id, "reject", fb_input.value.strip()))


class UndoTurnPanel(Vertical):
    """Interactive undo-to-turn confirmation modal backed by ``turn.rollback_preview``."""

    def __init__(self, client: Any, thread_id: str, turns: list[tuple[str, str]]) -> None:
        super().__init__(id="picker-panel", classes="picker-panel undo-panel")
        self._client = client
        self._thread_id = thread_id
        # Show newest turn first so default selection undoes the most recent turn.
        self._turns: list[tuple[str, str]] = list(reversed(turns))
        self._selected_tid: str = self._turns[0][0] if self._turns else ""
        self._has_checkpoint: bool = True

    def compose(self) -> ComposeResult:
        yield Static("[bold red]Confirm Undo (Revert to Turn)[/bold red]", classes="picker-header")
        if len(self._turns) > 1:
            opts = [
                Option(
                    f"{i + 1}. {pt[:72] + ('…' if len(pt) > 72 else '')}  [dim]({tid[:12]})[/dim]",
                    id=tid,
                )
                for i, (tid, pt) in enumerate(self._turns)
            ]
            yield OptionList(*opts, id="undo-turns")
        elif self._turns:
            tid, pt = self._turns[0]
            yield Static(f"Turn: {pt[:80]} ({tid[:12]})", id="undo-single-turn")
        yield Static("Checking workspace changes...", id="undo-preview")
        yield Checkbox("Restore file changes", value=True, id="undo-restore-cb")
        with Horizontal(id="approval-buttons"):
            yield Button("Confirm Undo (Enter)", id="undo-confirm", variant="error")
            yield Button("Cancel (Esc)", id="undo-cancel")

    def on_mount(self) -> None:
        if len(self._turns) > 1:
            ol = self.query_one("#undo-turns", OptionList)
            ol.highlighted = 0
            ol.focus()
        else:
            self.query_one("#undo-confirm", Button).focus()
        if self._selected_tid:
            self.run_worker(self._load_preview(self._selected_tid), exclusive=True)

    async def _load_preview(self, target_tid: str) -> None:
        prev_widget = self.query_one("#undo-preview", Static)
        cb = self.query_one("#undo-restore-cb", Checkbox)
        prev_widget.update("Checking workspace changes...")
        try:
            res = await self._client.call(
                "turn.rollback_preview",
                {"thread_id": self._thread_id, "target_turn_id": target_tid},
            )
        except Exception as exc:  # noqa: BLE001
            prev_widget.update(f"[yellow]Preview unavailable: {exc}[/yellow]")
            return
        if target_tid != self._selected_tid or not self.is_mounted:
            return
        has_ckpt = bool((res or {}).get("has_checkpoint"))
        has_changes = bool((res or {}).get("has_file_changes"))
        changed = (res or {}).get("changed_files") or []
        self._has_checkpoint = has_ckpt
        cb.disabled = not has_ckpt
        cb.value = has_ckpt
        if not has_ckpt:
            prev_widget.update("No Git checkpoint for this turn (conversation rewind only).")
        elif not has_changes:
            prev_widget.update("This undo action will not make any code changes.")
        else:
            lines = [f"Workspace files affected ({len(changed)}):"]
            for item in changed[:8]:
                if isinstance(item, dict):
                    lines.append(f"  [{item.get('status', 'M')}] {item.get('path', '')}")
            if len(changed) > 8:
                lines.append(f"  ...and {len(changed) - 8} more")
            prev_widget.update("\n".join(lines))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id == "undo-turns" and event.option and event.option.id:
            tid = str(event.option.id)
            if tid != self._selected_tid:
                self._selected_tid = tid
                self.run_worker(self._load_preview(tid), exclusive=True)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "undo-turns" and event.option and event.option.id:
            self._selected_tid = str(event.option.id)
            self._confirm()

    def _confirm(self) -> None:
        if not self._selected_tid:
            self.post_message(PickerCancelled())
            return
        cb = self.query_one("#undo-restore-cb", Checkbox)
        restore = bool(cb.value and not cb.disabled)
        self.post_message(UndoTurnConfirmed(self._selected_tid, restore))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "undo-confirm":
            self._confirm()
        elif event.button.id == "undo-cancel":
            self.post_message(PickerCancelled())

    def on_key(self, event: Any) -> None:
        if event.key == "escape":
            event.stop()
            self.post_message(PickerCancelled())


__all__ = [
    "ApprovalDecided",
    "ApprovalPanel",
    "InspectorDrawerPanel",
    "ModelPickerPanel",
    "ModelSelected",
    "PermissionsPickerPanel",
    "PermissionsSelected",
    "PickerCancelled",
    "PlanApprovalDecided",
    "PlanApprovalPanel",
    "QuestionPanel",
    "QuestionSubmitted",
    "ResumePickerPanel",
    "SessionStatusPanel",
    "ThemePickerPanel",
    "ThemeSelected",
    "ThreadSelected",
    "UndoTurnConfirmed",
    "UndoTurnPanel",
    "render_theme_diff_preview",
]
