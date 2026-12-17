"""Turn submission, live streaming/approval updates, and local agent runner for TobiTuiApp."""

from __future__ import annotations

import asyncio
import datetime
import time
from typing import Any

from textual.containers import VerticalScroll
from textual.widgets import Collapsible, Input, Markdown, Static

from .tui_format import (
    format_tool_call,
    summarize_tool_args,
    summarize_tool_group,
)
from .tui_pickers import (
    ApprovalPanel,
    PlanApprovalPanel,
    QuestionPanel,
)
from .tui_styles import (
    _to_selectable_renderable,
)


class TuiTurnsMixin:
    """Mixin managing turn submission, live event streaming, and working-bar updates."""

    # ------------------------------------------------------------------
    # Turn execution & live event rendering
    # ------------------------------------------------------------------
    async def _start_user_prompt(
        self,
        prompt: str,
        *,
        display_prompt: str | None = None,
        plan_mode: bool | None = None,
    ) -> None:
        if self._working_active or (self._active_turn_task and not self._active_turn_task.done()):
            await self._append_widget(
                Static(
                    "[yellow]A turn is already running (Esc to interrupt).[/yellow]",
                    classes="cmd-output",
                )
            )
            return
        if self.thread_id is None:
            await self._append_widget(Static("[red]No active thread.[/red]", classes="cmd-output"))
            return

        attachments = list(self._pending_attachments)
        if attachments:
            self._pending_attachments.clear()
            self._refresh_chrome()
        shown = (display_prompt or prompt).strip()
        msg_widget = Static(f"> {shown}", classes="user-msg")
        await self._append_widget(msg_widget)
        self._optimistic_prompts.append(shown)
        self._optimistic_widgets.append(msg_widget)
        self._start_working_bar()
        loop = asyncio.get_running_loop()
        turn_done: asyncio.Future[Any] = loop.create_future()
        self._local_turn_done = turn_done
        self._active_turn_task = asyncio.create_task(
            self._run_local_turn(
                prompt,
                turn_done,
                attachments=attachments,
                display_prompt=display_prompt,
                plan_mode=plan_mode,
                optimistic_key=shown,
            )
        )

    async def _run_local_turn(
        self,
        prompt: str,
        turn_done: asyncio.Future[Any],
        *,
        attachments: list[dict[str, Any]] | None = None,
        display_prompt: str | None = None,
        plan_mode: bool | None = None,
        optimistic_key: str | None = None,
    ) -> None:
        key = optimistic_key if optimistic_key is not None else prompt.strip()
        try:
            params: dict[str, Any] = {"thread_id": self.thread_id, "prompt": prompt}
            if display_prompt is not None:
                params["display_prompt"] = display_prompt
            if plan_mode is not None:
                params["plan_mode"] = plan_mode
            if attachments:
                params["attachments"] = attachments
            await self.client.call("turn.start", params)
        except Exception as exc:  # noqa: BLE001
            if self._optimistic_prompts and self._optimistic_prompts[-1] == key:
                self._optimistic_prompts.pop()
                if self._optimistic_widgets:
                    self._optimistic_widgets.pop()
            if self._local_turn_done is turn_done:
                self._local_turn_done = None
            if not turn_done.done():
                turn_done.set_result(None)
            self._stop_working_bar()
            await self._append_widget(Static(f"[red]error: {exc}[/red]", classes="cmd-output"))
            return

        self._turn_last_activity_ts = time.monotonic()
        idle_timeout = getattr(self, "_turn_idle_timeout_s", 300.0)
        try:
            if idle_timeout is None:
                await turn_done
            else:
                while not turn_done.done():
                    if getattr(self, "_pending_approval_id", None) or getattr(
                        self, "_pending_plan_approval", None
                    ):
                        self._turn_last_activity_ts = time.monotonic()
                    elapsed = time.monotonic() - self._turn_last_activity_ts
                    remaining = idle_timeout - elapsed
                    if remaining <= 0:
                        raise TimeoutError("turn idle timeout exceeded")
                    try:
                        await asyncio.wait_for(asyncio.shield(turn_done), timeout=remaining)
                    except TimeoutError:
                        # Re-check whether streamed events arrived while waiting.
                        if (time.monotonic() - self._turn_last_activity_ts) < idle_timeout:
                            continue
                        raise
        except (TimeoutError, asyncio.CancelledError):
            if self._local_turn_done is turn_done:
                self._local_turn_done = None

    async def _cancel_active_turn(self) -> None:
        if self.thread_id:
            try:
                await self.client.call("turn.cancel", {"thread_id": self.thread_id})
            except Exception:  # noqa: BLE001
                pass

    def _start_working_bar(self) -> None:
        self._turn_start_ts = time.monotonic()
        self._working_active = True
        bar = self.query_one("#working-bar", Static)
        bar.update("• Working... (0s · esc to interrupt)")
        self._sync_bottom_strip()
        if self._working_timer is not None:
            self._working_timer.stop()
        self._working_timer = self.set_interval(0.5, self._tick_working_bar)

    def _tick_working_bar(self) -> None:
        elapsed = int(time.monotonic() - self._turn_start_ts)
        bar = self.query_one("#working-bar", Static)
        bar.update(f"• Working... ({elapsed}s · esc to interrupt)")

    def _stop_working_bar(self) -> None:
        if self._working_timer is not None:
            self._working_timer.stop()
            self._working_timer = None
        self._working_active = False
        self.query_one("#working-bar", Static).update("")
        self._sync_bottom_strip()

    async def _ensure_cmd_group(self) -> Collapsible:
        if self._current_cmd_group is None:
            self._current_cmd_entries = []
            self._current_cmd_seen_ids = set()
            self._current_cmd_running = 0
            grp = Collapsible(
                title="Running...",
                collapsed=True,
                collapsed_symbol="▶",
                expanded_symbol="▼",
                classes="cmd-group",
            )
            self._current_cmd_group = grp
            await self._append_widget(grp)
        return self._current_cmd_group

    def _update_cmd_group_title(self) -> None:
        if self._current_cmd_group is None:
            return
        self._current_cmd_group.title = summarize_tool_group(
            self._current_cmd_entries,
            running=self._current_cmd_running,
        )

    async def _flush_and_close_live_streams(self) -> None:
        for iid, stream in list(self._live_streams.items()):
            pending = self._pending_by_item.pop(iid, [])
            try:
                if pending:
                    await stream.write("".join(pending))
                await stream.stop()
            except Exception:  # noqa: BLE001
                pass
        self._live_streams.clear()
        self._live_md.clear()
        for _iid, (grp, body, chunks, _last_t) in list(self._live_reasoning.items()):
            try:
                full_r = "".join(chunks).strip()
                if full_r:
                    body.update(full_r)
                    grp.title = f"Thought · {len(full_r)} chars"
            except Exception:  # noqa: BLE001
                pass
        self._live_reasoning.clear()
        self._pending_by_item.clear()
        self._last_flush.clear()

    async def _consume_live_events(self) -> None:
        while True:
            try:
                envelope = await self.client.next_event()
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                break
            if not isinstance(envelope, dict):
                continue
            if envelope.get("method") != "thread.event":
                continue
            try:
                await self._apply_live_envelope(envelope)
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                pass

    async def _apply_live_envelope(self, envelope: dict[str, Any]) -> None:
        params = envelope.get("params") or {}
        if not isinstance(params, dict):
            return
        ev_tid = params.get("thread_id")
        if ev_tid and self.thread_id and str(ev_tid) != self.thread_id:
            return
        self._turn_last_activity_ts = time.monotonic()
        seq_id = params.get("seq_id")
        if isinstance(seq_id, int) and seq_id > 0:
            if seq_id in self._seen_seqs:
                return
            self._seen_seqs.add(seq_id)

        ev = params.get("event")
        payload = params.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        item_id = str(payload.get("item_id") or "")
        kind = payload.get("kind")

        if ev == "turn.started":
            if not self._working_active:
                self._start_working_bar()
            self._current_turn_id = str(payload.get("turn_id") or "") or None
            self._current_cmd_group = None
            self._current_cmd_entries = []
            self._current_cmd_seen_ids = set()
            self._current_cmd_running = 0
            self._last_telemetry = None
            pt = str(payload.get("display_prompt") or payload.get("prompt") or "").strip()
            if pt:
                if self._current_turn_id:
                    self._turn_history.append((self._current_turn_id, pt))
                if self._optimistic_prompts and self._optimistic_prompts[0].strip() == pt:
                    self._optimistic_prompts.popleft()
                    if self._optimistic_widgets:
                        w = self._optimistic_widgets.popleft()
                        if self._current_turn_id:
                            w._tobi_turn_id = self._current_turn_id
                else:
                    await self._append_widget(Static(f"> {pt}", classes="user-msg"))
            return

        if ev == "thread.renamed":
            new_title = payload.get("title")
            if isinstance(new_title, str):
                self._snapshot["title"] = new_title
                self._refresh_chrome()
            return

        if ev == "thread.configured":
            settings = payload.get("settings")
            if isinstance(settings, dict):
                self._merge_snapshot(settings)
                self._refresh_chrome()
            return

        if ev == "plan.mode_changed":
            pm = bool(payload.get("plan_mode"))
            self._snapshot["plan_mode"] = pm
            self._refresh_chrome()
            self.notify(f"Plan Mode {'ON' if pm else 'OFF'}", timeout=2.0)
            return

        if ev == "plan.updated":
            if "goal" in payload:
                self._plan_goal = str(payload.get("goal") or "")
                self._snapshot["plan_goal"] = self._plan_goal
            if isinstance(payload.get("steps"), list):
                self._plan_steps = list(payload["steps"])
                self._snapshot["plan_steps"] = self._plan_steps
            self._sync_plan_bar()
            return

        if ev == "plan.approval_requested":
            pa = (
                payload.get("plan_approval")
                if isinstance(payload.get("plan_approval"), dict)
                else payload
            )
            ap_id = str((pa or {}).get("approval_id") or "")
            if ap_id and self.thread_id:
                self._pending_plan_approval = dict(pa)
                await self._open_picker(PlanApprovalPanel(pa))
            return

        if ev == "plan.approval_resolved":
            ap_id = str(payload.get("approval_id") or "")
            cur_id = str((self._pending_plan_approval or {}).get("approval_id") or "")
            if ap_id and cur_id == ap_id:
                self._pending_plan_approval = None
                await self._close_picker()
                self.notify(f"Plan {payload.get('decision', 'resolved')}", timeout=2.0)
            return

        if ev == "question.requested":
            q_req = (
                payload.get("question") if isinstance(payload.get("question"), dict) else payload
            )
            qid = str((q_req or {}).get("question_id") or "")
            if qid and self.thread_id:
                self._pending_question = dict(q_req)
                await self._open_picker(QuestionPanel(q_req))
            return

        if ev == "question.resolved":
            qid = str(payload.get("question_id") or "")
            cur_qid = str((self._pending_question or {}).get("question_id") or "")
            if qid and cur_qid == qid:
                self._pending_question = None
                await self._close_picker()
            return

        if ev == "thread.rolled_back":
            await self._flush_and_close_live_streams()
            self._stop_working_bar()
            self._current_cmd_group = None
            self._current_turn_id = None
            self._pending_approval_id = None
            self._pending_plan_approval = None
            self._pending_question = None
            self._plan_goal = ""
            self._plan_steps = []
            self._sync_plan_bar()
            await self._close_picker(refocus=False)
            target_tid = str(payload.get("target_turn_id") or "")
            if target_tid:
                await self._truncate_transcript_from_turn(target_tid)
            restored = str(payload.get("restored_prompt") or "")
            if restored:
                comp = self.query_one("#composer", Input)
                comp.value = restored
                comp.cursor_position = len(restored)
                comp.focus()
            self.notify("Undone to selected turn", timeout=2.5)
            return

        if ev == "item.delta" and kind == "assistant_message":
            delta_obj = payload.get("delta") or {}
            dr = delta_obj.get("reasoning") or ""
            if dr:
                r_entry = self._live_reasoning.get(item_id)
                if r_entry is None:
                    r_body = Static(dr)
                    r_grp = Collapsible(
                        r_body,
                        title="Thinking...",
                        collapsed=True,
                        collapsed_symbol="▶",
                        expanded_symbol="▼",
                        classes="reasoning-chip",
                    )
                    self._live_reasoning[item_id] = (r_grp, r_body, [dr], time.monotonic())
                    await self._append_widget(r_grp)
                else:
                    r_grp, r_body, r_chunks, last_t = r_entry
                    r_chunks.append(dr)
                    now_r = time.monotonic()
                    if now_r - last_t >= 0.08:
                        r_body.update("".join(r_chunks))
                        self._live_reasoning[item_id] = (r_grp, r_body, r_chunks, now_r)
            dt = delta_obj.get("text") or ""
            if dt:
                md_widget = self._live_md.get(item_id)
                if md_widget is None:
                    self._current_cmd_group = None
                    md_widget = Markdown("", classes="assistant-md")
                    self._live_md[item_id] = md_widget
                    await self._append_widget(md_widget)
                    stream = Markdown.get_stream(md_widget)
                    self._live_streams[item_id] = stream
                    self._pending_by_item[item_id] = []
                    self._last_flush[item_id] = time.monotonic()
                    tr = self.query_one("#transcript", VerticalScroll)
                    near_bottom = tr.scroll_y >= max(0.0, tr.max_scroll_y - 2.0)
                    await stream.write(dt)
                    if near_bottom:
                        tr.scroll_end(animate=False)
                else:
                    pending = self._pending_by_item.setdefault(item_id, [])
                    pending.append(dt)
                    now = time.monotonic()
                    if now - self._last_flush.get(item_id, 0.0) >= 0.05:
                        self._last_flush[item_id] = now
                        fragment = "".join(pending)
                        pending.clear()
                        tr = self.query_one("#transcript", VerticalScroll)
                        near_bottom = tr.scroll_y >= max(0.0, tr.max_scroll_y - 2.0)
                        await self._live_streams[item_id].write(fragment)
                        if near_bottom:
                            tr.scroll_end(animate=False)
        elif ev == "item.started" and kind == "tool_call":
            await self._ensure_cmd_group()
            tool_name = str(payload.get("tool_name") or payload.get("name") or "tool")
            tool_args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
            if not item_id or item_id not in self._current_cmd_seen_ids:
                if item_id:
                    self._current_cmd_seen_ids.add(item_id)
                self._current_cmd_entries.append((tool_name, tool_args))
                self._current_cmd_running += 1
            self._update_cmd_group_title()
        elif ev == "item.completed":
            if kind == "assistant_message":
                pending = self._pending_by_item.pop(item_id, [])
                md_widget = self._live_md.pop(item_id, None)
                stream = self._live_streams.pop(item_id, None)
                self._last_flush.pop(item_id, None)
                r_entry = self._live_reasoning.pop(item_id, None)
                full_reasoning = str(payload.get("reasoning") or "").strip()
                if r_entry is not None:
                    r_grp, r_body, r_chunks, _ = r_entry
                    final_r = full_reasoning or "".join(r_chunks).strip()
                    if final_r:
                        r_body.update(final_r)
                        r_grp.title = f"Thought · {len(final_r)} chars"
                elif full_reasoning:
                    r_chip = Collapsible(
                        Static(full_reasoning),
                        title=f"Thought · {len(full_reasoning)} chars",
                        collapsed=True,
                        collapsed_symbol="▶",
                        expanded_symbol="▼",
                        classes="reasoning-chip",
                    )
                    if self._current_turn_id:
                        r_chip._tobi_turn_id = self._current_turn_id
                    if md_widget is not None:
                        await self.query_one("#transcript", VerticalScroll).mount(
                            r_chip, before=md_widget
                        )
                    else:
                        await self._append_widget(r_chip)
                full_text = str(payload.get("text") or "")
                if md_widget is not None:
                    tr = self.query_one("#transcript", VerticalScroll)
                    near_bottom = tr.scroll_y >= max(0.0, tr.max_scroll_y - 2.0)
                    if stream is not None:
                        if pending:
                            await stream.write("".join(pending))
                        await stream.stop()
                    if full_text and full_text != md_widget.source:
                        await md_widget.update(full_text)
                    if near_bottom:
                        tr.scroll_end(animate=False)
                elif full_text.strip():
                    self._current_cmd_group = None
                    await self._append_widget(Markdown(full_text, classes="assistant-md"))
            elif kind == "tool_call":
                grp = await self._ensure_cmd_group()
                tool_name = str(payload.get("tool_name") or payload.get("name") or "tool")
                tool_args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
                if item_id and item_id in self._current_cmd_seen_ids:
                    if self._current_cmd_running > 0:
                        self._current_cmd_running -= 1
                else:
                    if item_id:
                        self._current_cmd_seen_ids.add(item_id)
                    self._current_cmd_entries.append((tool_name, tool_args))
                self._update_cmd_group_title()
                rendered_tc = _to_selectable_renderable(
                    format_tool_call(payload, theme=self.theme, use_rich=True),
                    self._content_width(),
                )
                contents = grp.query_one(Collapsible.Contents)
                tr = self.query_one("#transcript", VerticalScroll)
                near_bottom = not self._is_scrolled_up(tr)
                await contents.mount(Static(rendered_tc))
                if near_bottom:
                    tr.scroll_end(animate=False)
            elif kind == "folded_segment":
                seg = payload.get("segment") or {}
                goal = seg.get("goal") or "segment"
                steps = seg.get("archived_steps") or []
                chip = Collapsible(
                    Static(
                        f"Route: {seg.get('route', '?')} · Steps: {steps}\n\n"
                        f"{seg.get('summary') or '(no summary)'}"
                    ),
                    title=f"Folded: {goal} · {len(steps)} steps archived",
                    collapsed=True,
                    collapsed_symbol="▶",
                    expanded_symbol="▼",
                    classes="fold-chip",
                )
                await self._append_widget(chip)
            elif kind == "telemetry":
                self._last_telemetry = payload
            elif kind == "widget":
                w = payload.get("widget") if isinstance(payload.get("widget"), dict) else {}
                w_title = str(w.get("title") or "Interactive widget")
                w_summary = str(w.get("summary") or "").strip()
                suffix = f" — {w_summary}" if w_summary else ""
                await self._append_widget(
                    Static(f"[cyan][widget][/cyan] {w_title}{suffix}", classes="cmd-output")
                )
            elif kind == "error":
                err = payload.get("error")
                msg = err.get("message") if isinstance(err, dict) else str(payload)
                await self._append_widget(Static(f"[red]!! {msg}[/red]", classes="cmd-output"))
        elif ev == "approval.requested":
            ap = payload.get("approval", payload)
            ap_id = str((ap or {}).get("approval_id") or "")
            if ap_id and self.thread_id:
                self._pending_approval_id = ap_id
                await self._open_picker(ApprovalPanel(ap))
        elif ev == "approval.resolved":
            nested = payload.get("approval") if isinstance(payload.get("approval"), dict) else {}
            ap_id = str(payload.get("approval_id") or (nested or {}).get("approval_id") or "")
            if ap_id and self._pending_approval_id == ap_id:
                self._pending_approval_id = None
                await self._close_picker()
                self.notify("Approval resolved", timeout=2.0)
        elif ev == "error":
            err = payload.get("error")
            msg = err.get("message") if isinstance(err, dict) else str(payload)
            await self._append_widget(Static(f"[red]!! {msg}[/red]", classes="cmd-output"))

        terminal_turn_error = ev == "error" and bool(payload.get("turn_id"))
        if ev in ("turn.completed", "turn.failed", "turn.cancelled") or terminal_turn_error:
            await self._flush_and_close_live_streams()
            if self._last_telemetry is not None:
                tel = self._last_telemetry.get("telemetry", {})
                self._session_totals["prompt_tokens"] += int(tel.get("prompt_tokens", 0) or 0)
                self._session_totals["cached_tokens"] += int(tel.get("cached_tokens", 0) or 0)
                self._session_totals["output_tokens"] += int(tel.get("output_tokens", 0) or 0)
                self._session_totals["kv_hit_rate"] = float(tel.get("kv_hit_rate", 0.0) or 0.0)
                cost = tel.get("cost") or {}
                if isinstance(cost.get("session_cost_usd"), (int, float)):
                    self._session_totals["session_cost_usd"] = cost["session_cost_usd"]
                self._refresh_chrome()

                elapsed = int(time.monotonic() - self._turn_start_ts) if self._working_active else 0
                now_str = datetime.datetime.now().strftime("%H:%M")
                kv_pct = float(tel.get("kv_hit_rate", 0.0) or 0.0) * 100.0
                usd = cost.get("turn_cost_usd")
                usd_s = f"${usd:.4f}" if isinstance(usd, (int, float)) else "n/a"
                await self._append_widget(
                    Static(
                        f"Worked for {elapsed}s · {now_str} · kv {kv_pct:.1f}% · {usd_s}",
                        classes="turn-footer",
                    )
                )
            elif ev == "turn.cancelled":
                await self._append_widget(Static("Turn cancelled.", classes="turn-footer"))
            if self._current_cmd_group is not None and self._current_cmd_running > 0:
                self._current_cmd_running = 0
                self._update_cmd_group_title()
            if (ev in ("turn.cancelled", "turn.failed") or terminal_turn_error) and (
                self._pending_approval_id or self._pending_plan_approval or self._pending_question
            ):
                self._pending_approval_id = None
                self._pending_plan_approval = None
                self._pending_question = None
                await self._close_picker()
            self._last_telemetry = None
            self._stop_working_bar()
            self._current_cmd_group = None
            self._current_turn_id = None
            if self._local_turn_done is not None and not self._local_turn_done.done():
                self._local_turn_done.set_result(None)
            self._local_turn_done = None
            _ = summarize_tool_args
