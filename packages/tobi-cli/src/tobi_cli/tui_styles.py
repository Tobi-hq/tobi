"""Shared Textual CSS, IME-safe Input, and terminal formatting helpers for ``TobiTuiApp``."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.text import Text
from textual.geometry import Offset
from textual.widgets import Input

_TCSS = """
Screen {
    layout: vertical;
    background: $background;
}

#header-bar {
    height: auto;
    padding: 0 2;
    background: $surface-darken-1;
    color: $text;
    border-bottom: solid $surface-lighten-1;
}

#transcript {
    width: 100%;
    height: 1fr;
    padding: 0 0 0 2;
    scrollbar-gutter: stable;
    scrollbar-size-vertical: 1;
}

.user-msg {
    background: $surface;
    color: $text;
    padding: 0 1;
    margin: 1 1 0 0;
}

.assistant-md {
    margin: 1 1 0 0;
    padding: 0 1;
}

.cmd-output {
    margin: 1 1 0 0;
    padding: 0 1;
    border-left: thick $primary;
}

.turn-footer {
    color: $text-muted;
    margin: 0 1 1 1;
}

Collapsible.cmd-group {
    margin: 1 1 0 0;
    padding: 0;
    border: none;
    background: transparent;
}

Collapsible.cmd-group > CollapsibleTitle {
    color: $primary;
    padding: 0 1;
}

Collapsible.cmd-group > CollapsibleTitle:hover {
    background: $surface-lighten-1;
    color: $text;
}

Collapsible.cmd-group > CollapsibleTitle:focus {
    background: $surface-lighten-1;
    color: $text;
    text-style: bold;
}

Collapsible.cmd-group > Contents {
    padding: 0 2;
}

Collapsible.fold-chip {
    margin: 1 1 0 0;
    padding: 0;
    border: none;
    background: $surface-darken-1;
}

Collapsible.fold-chip > CollapsibleTitle {
    color: $accent;
    padding: 0 1;
}

Collapsible.fold-chip > CollapsibleTitle:hover,
Collapsible.fold-chip > CollapsibleTitle:focus {
    background: $surface-lighten-1;
    color: $text;
    text-style: bold;
}

Collapsible.reasoning-chip {
    margin: 1 1 0 0;
    padding: 0;
    border: none;
    background: transparent;
}

Collapsible.reasoning-chip > CollapsibleTitle {
    color: $text-muted;
    padding: 0 1;
}

Collapsible.reasoning-chip > CollapsibleTitle:hover,
Collapsible.reasoning-chip > CollapsibleTitle:focus {
    background: $surface-lighten-1;
    color: $text;
}

Collapsible.reasoning-chip > Contents {
    padding: 0 2;
    color: $text-muted;
}

#plan-bar {
    display: none;
    height: 1;
    width: 100%;
    padding: 0 2;
    color: $warning;
    background: $surface-darken-1;
}

#plan-feedback {
    margin: 1 0;
    height: 3;
}

#undo-preview {
    margin: 0 0 1 0;
    color: $text-muted;
}

#undo-turns {
    max-height: 6;
    margin: 0 0 1 0;
}

#bottom-strip {
    display: none;
    height: 1;
    width: 100%;
    padding: 0 2;
}

#working-bar {
    width: 1fr;
    height: 1;
    color: $accent;
}

#back-to-bottom {
    display: none;
    height: 1;
    min-width: 12;
    width: auto;
    padding: 0 2;
    margin: 0;
    border: none;
    background: $surface-lighten-1;
    color: $primary;
    text-style: bold;
}

#back-to-bottom:hover,
#back-to-bottom:focus {
    background: $primary;
    color: $background;
}

#bottom-spacer {
    display: none;
    width: 1fr;
    height: 1;
}

OptionList > .option-list--option-highlighted,
OptionList:focus > .option-list--option-highlighted,
OptionList > .option-list--option-hover-highlighted {
    background: $primary;
    color: auto;
    text-style: bold;
}

OptionList > .option-list--option-hover {
    background: $primary 25%;
    color: auto;
}

#completions-box {
    display: none;
    height: auto;
    max-height: 15;
    margin: 0 2;
    border: round $primary;
    background: $surface;
}

#cmd-completions {
    display: none;
    width: 1fr;
    max-height: 13;
    padding: 0 1;
    border: none;
    background: transparent;
    scrollbar-size-vertical: 1;
}

#cmd-theme-preview {
    display: none;
    width: 1fr;
    border-left: solid $surface-lighten-1;
    padding: 0 2;
}

#picker-slot {
    display: none;
    height: auto;
    max-height: 22;
    margin: 0 2;
    padding: 1 2;
    border: round $primary;
    background: $surface;
}

#drawer-header {
    height: 1;
    width: 100%;
    margin-bottom: 1;
}

#drawer-title {
    width: 1fr;
}

#drawer-version {
    width: auto;
}

#status-tabs {
    height: 1;
    width: 100%;
    margin-bottom: 1;
}

.status-tab {
    height: 1;
    min-width: 10;
    width: auto;
    padding: 0 2;
    margin: 0 1 0 0;
    border: none;
    background: transparent;
    color: $text-muted;
}

.status-tab:hover {
    background: $surface-lighten-1;
    color: $text;
}

.status-tab.-active {
    background: $primary-darken-1;
    color: $text;
    text-style: bold;
}

#drawer-scroll {
    height: auto;
    max-height: 14;
    scrollbar-size-vertical: 1;
}

#drawer-scroll:focus {
    border: none;
}

#drawer-body, #drawer-md {
    margin: 0;
    padding: 0;
}

#theme-split {
    height: 14;
}

#theme-left {
    width: 1fr;
    padding-right: 1;
}

#theme-preview {
    width: 1fr;
    border-left: solid $surface-lighten-1;
    padding-left: 2;
}

#theme-options, #model-options, #perm-options, #resume-options {
    height: 1fr;
    max-height: 10;
}

.picker-header {
    margin-bottom: 1;
}

.picker-hint {
    margin-top: 1;
}

#approval-buttons {
    height: auto;
    margin-top: 1;
}

#approval-buttons Button {
    margin-right: 1;
}

#ops-panel {
    height: auto;
}

#ops-tabs {
    height: 1;
    width: 100%;
    margin-bottom: 1;
}

.ops-tab-active {
    background: $primary-darken-1;
    color: $text;
    text-style: bold;
}

#ops-list {
    height: auto;
    max-height: 7;
    margin-bottom: 1;
}

#ops-detail {
    height: auto;
    max-height: 8;
    border: solid $surface-lighten-1;
    padding: 0 1;
    background: $background;
    scrollbar-size-vertical: 1;
}

#ops-actions {
    height: auto;
    margin-top: 1;
}

#ops-actions Button {
    margin-right: 1;
    height: 1;
    min-width: 8;
    padding: 0 2;
    border: none;
}

#ops-stdin-row {
    display: none;
    height: 1;
    margin-top: 1;
    background: $background;
}

#ops-stdin-input {
    width: 1fr;
    height: 1;
    border: none;
    padding: 0;
    background: transparent;
}

#ops-stdin-send {
    height: 1;
    min-width: 8;
    border: none;
    padding: 0 2;
}

#composer-row {
    height: auto;
    margin: 0 2;
    padding: 0 1;
    background: $surface;
    border: tall $surface-lighten-1;
}

#composer-prompt {
    width: 2;
    height: 1;
    color: $primary;
}

#composer {
    width: 1fr;
    height: 1;
    padding: 0;
    border: none;
    background: transparent;
}

#composer:focus {
    border: none;
}

#status-footer {
    height: 2;
    padding: 0 2;
    color: $text-muted;
}
"""


def _short_ws(workspace_root: str | None) -> str:
    if not workspace_root:
        return "."
    try:
        home = Path.home()
        p = Path(workspace_root).resolve()
        rel = p.relative_to(home)
        return f"~/{rel.as_posix()}"
    except Exception:  # noqa: BLE001
        return str(workspace_root)


_SELECTABLE_CONSOLE_CACHE: dict[int, Console] = {}


def _get_selectable_console(width: int) -> Console:
    w = max(40, width)
    console = _SELECTABLE_CONSOLE_CACHE.get(w)
    if console is None:
        console = Console(
            width=w,
            force_terminal=True,
            color_system="truecolor",
            soft_wrap=True,
        )
        if len(_SELECTABLE_CONSOLE_CACHE) >= 16:
            _SELECTABLE_CONSOLE_CACHE.clear()
        _SELECTABLE_CONSOLE_CACHE[w] = console
    return console


def _to_selectable_renderable(obj: Any, width: int = 88, *, unwrap_panel: bool = False) -> Any:
    """Convert complex Rich renderables (Table/Panel/Group/Syntax) to ``Text``.

    Textual's ``Static.get_selection()`` only extracts text from ``str``,
    ``rich.text.Text``, or ``Content``. Rendering Tables/Panels into an
    ANSI-colored ``rich.text.Text`` preserves colors, borders, and alignment
    while enabling native Textual mouse drag selection and Ctrl+C copy.
    """
    if unwrap_panel:
        try:
            from rich.panel import Panel

            while isinstance(obj, Panel):
                obj = obj.renderable
        except ImportError:
            pass
    if isinstance(obj, (str, Text)):
        return obj
    try:
        console = _get_selectable_console(width)
        with console.capture() as cap:
            console.print(obj, end="")
        rendered = cap.get().rstrip("\n")
        return Text.from_ansi(rendered) if rendered else ""
    except Exception:  # noqa: BLE001
        return str(obj)


_WIN32_INPUT_RESET = "\x1b[?9001l\x1b[>4;0m"


def reset_windows_input_mode(driver: Any | None = None) -> None:
    """Disable ConPTY Win32 Input Mode (DECSET 9001) on Windows Terminals.

    Prior apps in the same terminal tab (or ConPTY hosts) can leave ``?9001h``
    active, causing Windows Terminal to emit ``CSI Vk;Sc;Uc;Kd;Cs;Rc _``
    records that Textual inserts verbatim into ``Input``.
    """
    if sys.platform != "win32":
        return
    if driver is not None and hasattr(driver, "write"):
        try:
            driver.write(_WIN32_INPUT_RESET)
            if hasattr(driver, "flush"):
                driver.flush()
            return
        except Exception:  # noqa: BLE001
            pass
    try:
        if sys.stdout.isatty():
            sys.stdout.write(_WIN32_INPUT_RESET)
            sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass


def format_disconnect_summary(thread_id: str | None, totals: dict[str, int]) -> str:
    """Format Codex-style reconnect hint and cumulative token usage on exit."""
    lines = ["Disconnected from this thread."]
    if thread_id:
        lines.append("To reconnect, run:")
        lines.append(f"  tobi -r {thread_id}")
    inp = int(totals.get("prompt_tokens", 0) or 0)
    cached = int(totals.get("cached_tokens", 0) or 0)
    out = int(totals.get("output_tokens", 0) or 0)
    total = inp + out
    if total > 0:
        lines.append(
            f"Token usage so far: total={total:,} input={inp:,} (+ {cached:,} cached) output={out:,}"
        )
    return "\n".join(lines)


class _ImeSafeInput(Input):
    """Input widget with exact CJK/IME cursor placement and clean focused prompt.

    Textual's stock ``Input.cursor_screen_offset`` adds ``+1`` when the cursor
    is at the end, and leaves placeholder text rendered under the OS IME
    pre-edit overlay (e.g. Windows Terminal showing ``Ani'hsk...``). We compute
    exact cell coordinates and hide the placeholder whenever focused.
    """

    def __init__(self, *args: Any, idle_placeholder: str = "", **kwargs: Any) -> None:
        self._idle_placeholder = idle_placeholder
        kwargs.setdefault("placeholder", idle_placeholder)
        super().__init__(*args, **kwargs)

    @property
    def cursor_screen_offset(self) -> Offset:
        x, y, _width, _height = self.content_region
        scroll_x, _ = self.scroll_offset
        return Offset(x + self._position_to_cell(self.cursor_position) - scroll_x, y)

    def _sync_ime_cursor(self) -> None:
        if self.has_focus and self.is_mounted:
            self.app.cursor_position = self.cursor_screen_offset

    def on_mount(self) -> None:
        super().on_mount()
        if self.has_focus:
            self.placeholder = ""
            self.call_after_refresh(self._sync_ime_cursor)

    def on_focus(self) -> None:
        self.placeholder = ""
        self.call_after_refresh(self._sync_ime_cursor)

    def on_blur(self) -> None:
        self.placeholder = self._idle_placeholder


__all__ = [
    "_ImeSafeInput",
    "_TCSS",
    "_get_selectable_console",
    "_short_ws",
    "_to_selectable_renderable",
    "format_disconnect_summary",
    "reset_windows_input_mode",
]
