"""Slash-command and @mention completion handlers for TobiTuiApp."""

from __future__ import annotations

from typing import Any

from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from . import commands as command_mod
from .tui_pickers import (
    render_theme_diff_preview,
)


class TuiCompletionsMixin:
    """Mixin providing slash-command and ``@mention`` autocomplete for ``TobiTuiApp``."""

    # ------------------------------------------------------------------
    # Input, completions (including Backspace / Space), and shortcuts
    # ------------------------------------------------------------------
    def _is_theme_arg_mode(self, raw_val: str) -> bool:
        return raw_val.lstrip().lower().startswith("/theme ")

    def _restore_preview_theme(self) -> None:
        if self._preview_saved_theme is not None:
            self.theme = self._preview_saved_theme
            self._preview_saved_theme = None

    def _hide_completions(self, *, restore_theme: bool = True) -> None:
        self._mention_mode = False
        self.query_one("#completions-box", Horizontal).styles.display = "none"
        self.query_one("#cmd-completions", OptionList).styles.display = "none"
        self.query_one("#cmd-theme-preview", Static).styles.display = "none"
        if restore_theme:
            self._restore_preview_theme()

    @staticmethod
    def _extract_mention_query(text: str) -> tuple[int, str] | None:
        if not text or text.lstrip().startswith("/"):
            return None
        # Inspect trailing token starting with '@' at index 0 or preceded by whitespace.
        idx = len(text)
        while idx > 0 and not text[idx - 1].isspace():
            idx -= 1
        token = text[idx:]
        if not token.startswith("@"):
            return None
        return idx, token[1:]

    @staticmethod
    def _mention_badge(kind: str) -> str:
        return {
            "conversation": "conv",
            "file": "file",
            "rule": "rule",
            "skill": "skill",
            "archive_step": "step",
            "plugin": "plugin",
            "plugin_item": "ext",
        }.get(kind, kind or "item")

    async def _refresh_mention_completions(self, at_pos: int, query: str, seq: int) -> None:
        _ = at_pos
        params: dict[str, Any] = {"scope": "all", "query": query, "limit": 12}
        if self.thread_id:
            params["thread_id"] = self.thread_id
        if self.workspace_root:
            params["workspace_root"] = self.workspace_root
        try:
            res = await self.client.call("mention.search", params)
        except Exception:  # noqa: BLE001
            return
        if seq != self._mention_search_seq:
            return
        comp = self.query_one("#composer", Input)
        if self._extract_mention_query(comp.value) is None:
            return

        raw_items: list[dict[str, Any]] = []
        if isinstance(res, dict):
            if isinstance(res.get("items"), list) and res["items"]:
                raw_items = [x for x in res["items"] if isinstance(x, dict)]
            else:
                groups = res.get("groups") if isinstance(res.get("groups"), dict) else {}
                for gk in ("conversations", "files", "rules", "skills", "archive", "plugins"):
                    for x in groups.get(gk) or []:
                        if isinstance(x, dict):
                            raw_items.append(x)

        raw_items = raw_items[:12]
        box_row = self.query_one("#completions-box", Horizontal)
        menu = self.query_one("#cmd-completions", OptionList)
        preview = self.query_one("#cmd-theme-preview", Static)
        menu.clear_options()
        self._mention_items.clear()

        if not raw_items:
            self._hide_completions(restore_theme=True)
            return

        options: list[Option] = []
        for idx, item in enumerate(raw_items):
            opt_id = f"mention:{idx}"
            self._mention_items[opt_id] = item
            kind = str(item.get("kind") or "")
            badge = self._mention_badge(kind)
            label = str(item.get("label") or item.get("ref") or "")
            desc = str(item.get("description") or "")
            if len(desc) > 48:
                desc = desc[:45] + "..."
            options.append(Option(f"[{badge}] {label:<22} [dim]{desc}[/dim]", id=opt_id))
        menu.add_options(options)
        self._mention_mode = True
        preview.styles.display = "none"
        self._restore_preview_theme()
        box_row.styles.display = "block"
        menu.styles.display = "block"
        menu.highlighted = 0

    def _apply_mention_option(self, opt_id: str) -> bool:
        item = self._mention_items.get(opt_id)
        if not item:
            return False
        comp = self.query_one("#composer", Input)
        parsed = self._extract_mention_query(comp.value)
        kind = str(item.get("kind") or "")
        ref = str(item.get("ref") or item.get("id") or "")
        label = str(item.get("label") or ref)
        if kind and ref:
            att: dict[str, Any] = {"kind": kind, "ref": ref, "label": label}
            if item.get("plugin_id"):
                att["plugin_id"] = str(item["plugin_id"])
            if item.get("prefix"):
                att["prefix"] = str(item["prefix"])
            if not any(
                a.get("kind") == kind and a.get("ref") == ref for a in self._pending_attachments
            ):
                self._pending_attachments.append(att)

        token_text = ref if kind in ("file", "rule", "archive_step") else label
        if parsed is not None:
            at_pos, _ = parsed
            comp.value = f"{comp.value[:at_pos]}@{token_text} "
        else:
            comp.value = f"{comp.value} @{token_text} "
        comp.cursor_position = len(comp.value)
        self._hide_completions(restore_theme=True)
        self._refresh_chrome()
        comp.focus()
        return True

    def _preview_theme(self, theme_name: str) -> None:
        theme_obj = self.available_themes.get(theme_name)
        if theme_obj is None:
            return
        if self._preview_saved_theme is None:
            self._preview_saved_theme = self.theme
        self.theme = theme_name
        self.query_one("#cmd-theme-preview", Static).update(render_theme_diff_preview(theme_obj))

    async def _commit_theme(self, theme_name: str) -> None:
        self._preview_saved_theme = None
        self.theme = theme_name
        self._hide_completions(restore_theme=False)
        try:
            await self.client.call(
                "config.set", {"key": "theme", "value": theme_name, "scope": "user"}
            )
        except Exception:  # noqa: BLE001
            pass
        self.notify(f"Theme: {theme_name}", timeout=2.0)

    async def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "composer":
            return
        if event.value:
            await self._dismiss_non_approval_picker()
        box_row = self.query_one("#completions-box", Horizontal)
        menu = self.query_one("#cmd-completions", OptionList)
        preview = self.query_one("#cmd-theme-preview", Static)
        _, candidates = self._completer.get_completion_candidates(event.value)
        if candidates and event.value.lstrip().startswith("/"):
            self._mention_mode = False
            theme_mode = self._is_theme_arg_mode(event.value)
            shown = candidates
            cur = self._preview_saved_theme or self.theme
            menu.clear_options()
            if theme_mode:
                menu.add_options(
                    [Option(f"{txt} (current)" if txt == cur else txt, id=txt) for txt, _ in shown]
                )
            else:
                menu.add_options(
                    [Option(f"{txt:<16} [dim]{meta}[/dim]", id=txt) for txt, meta in shown]
                )
            box_row.styles.display = "block"
            menu.styles.display = "block"
            if theme_mode:
                preview.styles.display = "block"
                ids = [txt for txt, _ in shown]
                hi = ids.index(cur) if cur in ids else 0
                menu.highlighted = hi
                self._preview_theme(ids[hi])
            else:
                menu.highlighted = 0
                preview.styles.display = "none"
                self._restore_preview_theme()
        else:
            mention = self._extract_mention_query(event.value)
            if mention is not None:
                at_pos, m_query = mention
                self._mention_search_seq += 1
                seq = self._mention_search_seq
                await self._refresh_mention_completions(at_pos, m_query, seq)
            else:
                self._hide_completions(restore_theme=True)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id != "cmd-completions" or not event.option or not event.option.id:
            return
        comp = self.query_one("#composer", Input)
        if self._is_theme_arg_mode(comp.value):
            self._preview_theme(str(event.option.id))

    def _apply_completion(self, option_text: str) -> None:
        if option_text.startswith("mention:") and self._apply_mention_option(option_text):
            return
        comp = self.query_one("#composer", Input)
        val = comp.value
        stripped = val.lstrip()
        if " " not in stripped:
            comp.value = f"{option_text} "
        else:
            head, _, _ = stripped.partition(" ")
            comp.value = f"{head} {option_text}"
        comp.cursor_position = len(comp.value)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "composer":
            return
        await self._dismiss_non_approval_picker()
        menu = self.query_one("#cmd-completions", OptionList)
        raw = event.value.strip()
        menu_visible = str(menu.styles.display) == "block"
        if menu_visible and self._is_theme_arg_mode(event.value):
            opt = menu.highlighted_option
            if opt is not None and opt.id and str(opt.id) in self.available_themes:
                chosen = str(opt.id)
                event.input.value = ""
                await self._commit_theme(chosen)
                return
        if menu_visible and self._mention_mode:
            opt = menu.highlighted_option
            if opt is not None and opt.id and self._apply_mention_option(str(opt.id)):
                return
        if menu_visible and raw.startswith("/") and " " not in raw:
            if not command_mod.is_known(raw.lower()):
                opt = menu.highlighted_option
                if opt is not None and opt.id:
                    self._apply_completion(str(opt.id))
                    return
        keep_theme = raw.lower().startswith("/theme ")
        self._hide_completions(restore_theme=not keep_theme)
        event.input.value = ""
        if not raw:
            return
        self._history.append(raw)
        self._history_idx = -1

        if raw == "?":
            await self._show_shortcuts()
            return
        if raw.startswith("/"):
            await self._handle_slash_command(raw)
            return
        await self._start_user_prompt(raw)

    async def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "cmd-completions" or not event.option.id:
            return
        comp = self.query_one("#composer", Input)
        if self._is_theme_arg_mode(comp.value) and str(event.option.id) in self.available_themes:
            chosen = str(event.option.id)
            comp.value = ""
            await self._commit_theme(chosen)
            comp.focus()
            return
        self._apply_completion(str(event.option.id))
        comp.focus()

    def on_key(self, event: Any) -> None:
        # Let active pickers handle their own keys first.
        slot = self.query_one("#picker-slot", Vertical)
        if str(slot.styles.display) == "block":
            return

        comp = self.query_one("#composer", Input)
        menu = self.query_one("#cmd-completions", OptionList)
        menu_visible = str(menu.styles.display) == "block"

        if event.key == "escape":
            if menu_visible:
                event.stop()
                self._hide_completions(restore_theme=True)
                return
            if self._working_active or (
                self._active_turn_task and not self._active_turn_task.done()
            ):
                event.stop()
                self.run_worker(self._cancel_active_turn(), exclusive=False)
                return
            if not comp.value and self._pending_attachments:
                event.stop()
                self._pending_attachments.clear()
                self._refresh_chrome()
                self.notify("Cleared @ attachments", timeout=1.5)
                return
            tr = self.query_one("#transcript", VerticalScroll)
            if self._is_scrolled_up(tr):
                event.stop()
                tr.scroll_end(animate=False)
                self._sync_back_to_bottom()
                return

        if not comp.has_focus:
            return

        if menu_visible:
            if event.key == "down":
                event.stop()
                menu.action_cursor_down()
            elif event.key == "up":
                event.stop()
                menu.action_cursor_up()
            elif event.key == "tab":
                event.stop()
                event.prevent_default()
                opt = menu.highlighted_option
                if opt is not None and opt.id:
                    self._apply_completion(str(opt.id))
                comp.focus()
        else:
            if event.key == "up" and self._history:
                event.stop()
                if self._history_idx == -1:
                    self._history_idx = len(self._history) - 1
                else:
                    self._history_idx = max(0, self._history_idx - 1)
                comp.value = self._history[self._history_idx]
                comp.cursor_position = len(comp.value)
            elif event.key == "down" and self._history and self._history_idx != -1:
                event.stop()
                if self._history_idx >= len(self._history) - 1:
                    self._history_idx = -1
                    comp.value = ""
                else:
                    self._history_idx += 1
                    comp.value = self._history[self._history_idx]
                    comp.cursor_position = len(comp.value)
