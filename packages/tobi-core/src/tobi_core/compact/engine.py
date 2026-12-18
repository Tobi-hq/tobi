"""Built-in standard conversation compaction ``ContextEngine``.

Maintains an append-only canonical message ledger, a monotonic ``horizon_step``
that only advances forward, and an immutable rendered cache. When context usage
exceeds the configured threshold (or ``/compact`` is invoked), older unpinned
turns are replaced in the rendered prompt view by a concise summary while the
underlying ledger remains untouched and raw step outputs remain in
``ArchiveStore``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..types import CompactConfig, CompactionPlan, ContextSegment, TokenUsage, TurnMeta

# (messages, max_tokens, timeout_s) -> (summary_text_or_none, usage_meta)
SummarizeFn = Callable[[list[dict[str, Any]], int, float], tuple[str | None, dict[str, Any]]]

_PROMPT_PATH = Path(__file__).with_name("prompt.md")


def load_compact_prompt() -> str:
    """Load the Markdown compaction prompt template bundled beside this module."""
    return _PROMPT_PATH.read_text("utf-8")


def format_compact_prompt(start_step: int, end_step: int, instructions: str | None = None) -> str:
    """Format the compaction prompt for ``[start_step, end_step]`` with optional instructions."""
    tpl = load_compact_prompt()
    inst = (instructions or "").strip()
    instructions_block = f"\n\nAdditional user instructions:\n{inst}" if inst else ""
    return tpl.format(
        start_step=start_step,
        end_step=end_step,
        instructions_block=instructions_block,
    ).strip()


class CompactContextEngine:
    """Traditional single-pass conversation compaction engine."""

    def __init__(
        self,
        config: CompactConfig | None = None,
        cost_model: Any = None,
        *,
        summarize_fn: SummarizeFn | None = None,
    ) -> None:
        self.config = config or CompactConfig()
        self.cost_model = cost_model
        self.summarize_fn = summarize_fn
        self._ledger: list[dict[str, Any]] = []
        self._turn_metas: list[TurnMeta] = []
        self._turn_msg_counts: dict[int, int] = {}
        self._turn_entry_counts: list[int] = []
        self._raw_outputs: dict[int, list[str]] = {}
        self._segments: list[ContextSegment] = []
        self._horizon_step = 0
        self._rendered_cache: list[dict[str, Any]] | None = None
        self._rendered_steps: list[int | None] | None = None
        self._last_meta: TurnMeta | None = None
        self._lock = threading.RLock()
        self.compaction_totals: dict[str, Any] = {
            "compaction_calls": 0,
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "uncached_tokens": 0,
            "cache_write_tokens": 0,
            "completion_tokens": 0,
            "cost_usd": 0.0,
            "cache_saved_usd": 0.0,
        }
        self.last_compaction_result: dict[str, Any] | None = None

    # -- properties -------------------------------------------------------
    @property
    def horizon_step(self) -> int:
        return self._horizon_step

    @property
    def ledger(self) -> list[dict[str, Any]]:
        return self._ledger

    def segments(self) -> list[ContextSegment]:
        with self._lock:
            return list(self._segments)

    # -- ledger -----------------------------------------------------------
    def append_turn(self, turn: dict[str, Any], meta: TurnMeta) -> None:
        """Append messages for a turn to the canonical ledger (never mutated)."""
        with self._lock:
            msgs = turn.get("messages") if isinstance(turn, dict) else None
            if msgs:
                for m in msgs:
                    self._ledger.append(dict(m))
                count = len(msgs)
            elif isinstance(turn, dict):
                self._ledger.append(dict(turn))
                count = 1
            else:
                count = 0
            self._turn_msg_counts[meta.step] = self._turn_msg_counts.get(meta.step, 0) + count
            if isinstance(turn, dict) and isinstance(turn.get("raw_output"), str):
                self._raw_outputs.setdefault(meta.step, []).append(turn["raw_output"])
            self._turn_metas.append(meta)
            self._turn_entry_counts.append(count)
            self._last_meta = meta
            self._rendered_cache = None
            self._rendered_steps = None
            self._resegment()

    def _resegment(self) -> None:
        """Group canonical turn metas into contiguous segments, preserving compacted prefix."""
        if not self._turn_metas:
            self._segments = []
            return
        old = {s.id: s for s in self._segments}
        max_steps = max(1, int(self.config.max_segment_steps))

        # Identify steps whose messages are purely tool-result continuations of a
        # preceding assistant tool_calls step so we never split a tool group across
        # two segments unless the preceding segment was already folded. Also compute
        # CJK-aware per-step token estimates from the canonical ledger.
        pos = 0
        step_tool_only: dict[int, bool] = {}
        step_tokens: dict[int, int] = {}
        for i, m in enumerate(self._turn_metas):
            count = (
                self._turn_entry_counts[i]
                if i < len(self._turn_entry_counts)
                else self._turn_msg_counts.get(m.step, 1)
            )
            end_pos = min(len(self._ledger), pos + count)
            is_tool = end_pos > pos and all(
                self._ledger[k].get("role") == "tool" for k in range(pos, end_pos)
            )
            step_tool_only[m.step] = (
                step_tool_only[m.step] and is_tool if m.step in step_tool_only else is_tool
            )
            step_tokens[m.step] = step_tokens.get(m.step, 0) + sum(
                _estimate_message_tokens(self._ledger[k]) for k in range(pos, end_pos)
            )
            pos = end_pos

        segs: list[ContextSegment] = []
        cur: list[TurnMeta] = [self._turn_metas[0]]
        idx = 1
        for meta in self._turn_metas[1:]:
            prev_id = f"seg_{idx:02d}"
            was_folded = bool(old.get(prev_id) and old[prev_id].folded)
            is_tool_continuation = step_tool_only.get(meta.step, False)
            if (
                not was_folded
                and not is_tool_continuation
                and (
                    meta.has_error != cur[-1].has_error or _boundary(meta) or len(cur) >= max_steps
                )
            ) or (was_folded and meta.step > old[prev_id].end_step):
                segs.append(_make_segment(idx, cur, step_tokens=step_tokens))
                idx += 1
                cur = [meta]
            else:
                cur.append(meta)
        segs.append(_make_segment(idx, cur, step_tokens=step_tokens))

        for s in segs:
            prev = old.get(s.id)
            if prev:
                s.pinned = prev.pinned
                s.summary = prev.summary
                s.folded = prev.folded
                s.summary_tokens = prev.summary_tokens
        self._segments = segs

    # -- render -----------------------------------------------------------
    def render(self) -> list[dict[str, Any]]:
        """Return projected messages. Compacted segments -> concise summary blocks.

        Guarantees tool-call pairing safety: a compaction range never splits an
        ``assistant`` message with ``tool_calls`` from its subsequent ``tool``
        result messages, and no orphaned ``role == "tool"`` message is ever
        emitted without an immediately preceding matching ``assistant``.
        """
        with self._lock:
            if self._rendered_cache is not None:
                return self._rendered_cache
            compacted_ranges = [(s.start_step, s.end_step, s) for s in self._segments if s.folded]
            step_of_msg = self._build_step_index()
            out: list[dict[str, Any]] = []
            out_steps: list[int | None] = []
            i = 0
            emitted: set[str] = set()
            while i < len(self._ledger):
                msg = self._ledger[i]
                step = step_of_msg.get(i)
                seg = _range_containing(compacted_ranges, step)
                if seg is not None:
                    if seg.id not in emitted:
                        summary = (
                            f"[Compacted: {seg.goal or seg.id}] "
                            f"({seg.end_step - seg.start_step + 1} steps) "
                            f"{seg.summary or ''}".strip()
                        )
                        # In-place projection: replace the first message of the range
                        # while preserving a valid non-system, non-tool role and stripping
                        # any orphaned tool_calls / tool_call_id / content_blocks metadata.
                        original = dict(msg)
                        if (
                            original.get("role") not in ("user", "assistant")
                            or _assistant_tool_calls(original) is not None
                        ):
                            original = {"role": "user"}
                        original.pop("tool_calls", None)
                        original.pop("tool_call_id", None)
                        original.pop("content_blocks", None)
                        original.pop("reasoning_content", None)
                        original.pop("name", None)
                        original["content"] = summary
                        original["_compacted_of"] = seg.id
                        out.append(original)
                        out_steps.append(seg.end_step)
                        emitted.add(seg.id)
                    i += 1
                    continue

                # Unfolded assistant with tool_calls: keep its contiguous matching
                # tool results paired together so a fold boundary never splits them,
                # and synthesize missing tool results (e.g. after a hard crash) in
                # the rendered projection without mutating self._ledger.
                expected_calls = _assistant_tool_calls(msg)
                if expected_calls is not None:
                    out.append(msg)
                    out_steps.append(step)
                    expected_ids = {tc_id for tc_id, _ in expected_calls if tc_id}
                    seen_ids: set[str] = set()
                    matched_count = 0
                    k = i + 1
                    while k < len(self._ledger) and self._ledger[k].get("role") == "tool":
                        tmsg = self._ledger[k]
                        tc_id = tmsg.get("tool_call_id")
                        if not expected_ids or not tc_id or tc_id in expected_ids:
                            out.append(tmsg)
                            out_steps.append(step_of_msg.get(k))
                            matched_count += 1
                            if tc_id:
                                seen_ids.add(str(tc_id))
                        k += 1
                    if expected_ids:
                        for tc_id, tc_name in expected_calls:
                            if tc_id and tc_id not in seen_ids:
                                synth: dict[str, Any] = {
                                    "role": "tool",
                                    "tool_call_id": tc_id,
                                    "content": "[Interrupted before tool result was recorded]",
                                }
                                if tc_name:
                                    synth["name"] = tc_name
                                out.append(synth)
                                out_steps.append(step)
                                seen_ids.add(tc_id)
                    elif matched_count < len(expected_calls):
                        for idx_missing in range(matched_count, len(expected_calls)):
                            _, tc_name = expected_calls[idx_missing]
                            synth = {
                                "role": "tool",
                                "tool_call_id": f"call_{idx_missing}",
                                "content": "[Interrupted before tool result was recorded]",
                            }
                            if tc_name:
                                synth["name"] = tc_name
                            out.append(synth)
                            out_steps.append(step)
                    i = k
                    continue

                # Any role == "tool" reaching here has no preceding unfolded matching
                # assistant (e.g. its parent assistant was folded into [Compacted: ...]).
                # Absorb/suppress it rather than emitting an orphaned tool message.
                if msg.get("role") == "tool":
                    i += 1
                    continue

                out.append(msg)
                out_steps.append(step)
                i += 1

            self._rendered_cache = out
            self._rendered_steps = out_steps
            return out

    def rendered_horizon_index(self) -> int | None:
        """Return the index in ``render()`` of the last compacted/horizon message."""
        with self._lock:
            rendered = self.render()
            if not rendered:
                return None
            for idx in range(len(rendered) - 1, -1, -1):
                if rendered[idx].get("_compacted_of"):
                    return idx
            if self._horizon_step <= 0:
                return None
            out_steps = self._rendered_steps or []
            for idx in range(min(len(rendered), len(out_steps)) - 1, -1, -1):
                step = out_steps[idx]
                if step is not None and step <= self._horizon_step:
                    return idx
            return None

    def _build_step_index(self) -> dict[int, int]:
        """Map ledger-message-index -> step number using turn metas."""
        idx: dict[int, int] = {}
        pos = 0
        for i, meta in enumerate(self._turn_metas):
            count = (
                self._turn_entry_counts[i]
                if i < len(self._turn_entry_counts)
                else self._turn_msg_counts.get(meta.step, 1)
            )
            for _ in range(count):
                if pos < len(self._ledger):
                    idx[pos] = meta.step
                    pos += 1
        return idx

    # -- decision & compaction --------------------------------------------
    def on_turn(
        self,
        meta: TurnMeta,
        *,
        observed_prompt_tokens: int | None = None,
        overhead_tokens: int = 0,
    ) -> CompactionPlan | None:
        """Evaluate compaction budget after a turn and commit any resulting fold plan."""
        plan = self.decide(
            observed_prompt_tokens=observed_prompt_tokens,
            overhead_tokens=overhead_tokens,
        )
        if plan.action != "HOLD":
            self.commit_fold(plan)
        return plan

    def decide(
        self,
        *,
        force: bool = False,
        instructions: str | None = None,
        observed_prompt_tokens: int | None = None,
        overhead_tokens: int = 0,
    ) -> CompactionPlan:
        """Return a ``CompactionPlan`` (``HOLD`` or ``COMPACT``) for eligible unpinned segments."""
        with self._lock:
            est_tokens = self._active_tokens() + max(0, int(overhead_tokens or 0))
            obs_tokens = max(0, int(observed_prompt_tokens or 0))
            active_tokens = max(est_tokens, obs_tokens)
            trigger = self.config.context_budget * self.config.compact_trigger_ratio
            if not force and active_tokens < trigger:
                return CompactionPlan(action="HOLD", reason="below_threshold")

            keep_recent = max(0, int(self.config.keep_recent_turns))
            max_step = self._current_step()
            cutoff = max_step - keep_recent

            eligible = [
                s for s in self._segments if not s.folded and not s.pinned and s.end_step <= cutoff
            ]
            if force and not eligible:
                # Manual /compact compacts older unpinned segments even if within keep_recent,
                # leaving the latest segment active when possible.
                unfolded_unpinned = [s for s in self._segments if not s.folded and not s.pinned]
                if len(unfolded_unpinned) > 1:
                    eligible = unfolded_unpinned[:-1]
                else:
                    eligible = unfolded_unpinned

            if not eligible:
                return CompactionPlan(action="HOLD", reason="no_eligible_segments")

            if not force:
                # Hysteresis guard: avoid firing an LLM summary on every single
                # step (which destroys KV cache) when only a tiny segment is
                # eligible to fold.
                eligible_tokens = sum(max(1, s.raw_tokens) for s in eligible)
                hysteresis_gap = max(
                    0.0,
                    self.config.compact_trigger_ratio - self.config.compact_target_low_ratio,
                )
                min_reclaim = int(self.config.context_budget * hysteresis_gap)
                urgent_floor = int(self.config.context_budget * 0.05)
                reclaim_floor = (
                    urgent_floor
                    if active_tokens >= self.config.context_budget * 0.92
                    else min_reclaim
                )
                if reclaim_floor > 0 and eligible_tokens < reclaim_floor:
                    return CompactionPlan(action="HOLD", reason="below_min_reclaim")

            return CompactionPlan(
                action="COMPACT",
                segments=[s.id for s in eligible],
                instructions=instructions,
                reason="manual_compact" if force else "budget_threshold",
            )

    def compact(self, instructions: str | None = None) -> CompactionPlan:
        """Manually trigger compaction and commit it."""
        plan = self.decide(force=True, instructions=instructions)
        if plan.action != "HOLD":
            self.commit_fold(plan)
        return plan

    def _record_compaction_meta(self, meta: dict[str, Any] | None) -> dict[str, Any]:
        self.compaction_totals["compaction_calls"] += 1
        prompt_toks = 0
        cached_toks = 0
        uncached_toks = 0
        cache_write_toks = 0
        completion_toks = 0
        if isinstance(meta, dict):
            prompt_toks = int(meta.get("prompt_tokens") or 0)
            cached_toks = int(meta.get("cached_tokens") or 0)
            cache_write_toks = int(meta.get("cache_write_tokens") or 0)
            if "uncached_tokens" in meta and meta.get("uncached_tokens") is not None:
                uncached_toks = int(meta.get("uncached_tokens") or 0)
            else:
                uncached_toks = max(0, prompt_toks - cached_toks - cache_write_toks)
            completion_toks = int(meta.get("completion_tokens") or 0)
            self.compaction_totals["prompt_tokens"] += prompt_toks
            self.compaction_totals["cached_tokens"] += cached_toks
            self.compaction_totals["uncached_tokens"] = (
                int(self.compaction_totals.get("uncached_tokens", 0)) + uncached_toks
            )
            self.compaction_totals["cache_write_tokens"] = (
                int(self.compaction_totals.get("cache_write_tokens", 0)) + cache_write_toks
            )
            self.compaction_totals["completion_tokens"] += completion_toks

        cost_usd: float | None = None
        cache_saved_usd: float | None = None
        if self.cost_model is not None and (prompt_toks > 0 or completion_toks > 0):
            usage = TokenUsage(
                prompt_tokens=prompt_toks,
                cached_tokens=cached_toks,
                uncached_tokens=uncached_toks,
                cache_write_tokens=cache_write_toks,
                completion_tokens=completion_toks,
            )
            rec_fn = getattr(self.cost_model, "record_llm_call", None)
            if callable(rec_fn):
                rec_fn(time.time())
            turn_cost_fn = getattr(self.cost_model, "turn_cost", None)
            if callable(turn_cost_fn):
                cost_usd = turn_cost_fn(usage)
                if isinstance(cost_usd, (int, float)):
                    self.compaction_totals["cost_usd"] = float(
                        self.compaction_totals.get("cost_usd", 0.0)
                    ) + float(cost_usd)
            savings_fn = getattr(self.cost_model, "savings", None)
            if callable(savings_fn):
                cache_saved_usd = savings_fn(usage)
                if isinstance(cache_saved_usd, (int, float)):
                    self.compaction_totals["cache_saved_usd"] = float(
                        self.compaction_totals.get("cache_saved_usd", 0.0)
                    ) + float(cache_saved_usd)

        return {
            "prompt_tokens": prompt_toks,
            "cached_tokens": cached_toks,
            "uncached_tokens": uncached_toks,
            "cache_write_tokens": cache_write_toks,
            "completion_tokens": completion_toks,
            "cost_usd": cost_usd,
            "cache_saved_usd": cache_saved_usd,
        }

    def commit_fold(self, plan: CompactionPlan) -> dict[str, Any] | None:
        """Commit a CompactionPlan; advance horizon_step monotonically forward only."""
        if plan.action == "HOLD" or not plan.segments:
            return None
        with self._lock:
            seg_by_id = {s.id: s for s in self._segments}
            target_ids = [
                sid for sid in plan.segments if sid in seg_by_id and not seg_by_id[sid].folded
            ]
            if not target_ids:
                return None
            targets_snapshot = [seg_by_id[sid] for sid in target_ids]
            summarize_fn = self.summarize_fn
            summarize_messages: list[dict[str, Any]] | None = None
            if summarize_fn is not None:
                start_step = min(s.start_step for s in targets_snapshot)
                end_step = max(s.end_step for s in targets_snapshot)
                prefix = list(self.render())
                prompt_text = format_compact_prompt(
                    start_step, end_step, instructions=plan.instructions
                )
                summarize_messages = [*prefix, {"role": "user", "content": prompt_text}]

        llm_summary: str | None = None
        summary_meta: dict[str, Any] | None = None
        if summarize_fn is not None and summarize_messages is not None:
            raw, summary_meta = summarize_fn(summarize_messages, 1536, 240.0)
            if isinstance(raw, str) and raw.strip():
                llm_summary = raw.strip()

        with self._lock:
            fold_meta: dict[str, Any] = {
                "prompt_tokens": 0,
                "cached_tokens": 0,
                "uncached_tokens": 0,
                "cache_write_tokens": 0,
                "completion_tokens": 0,
                "cost_usd": None,
                "cache_saved_usd": None,
            }
            if summarize_fn is not None and summarize_messages is not None:
                fold_meta = self._record_compaction_meta(summary_meta)
            seg_by_id = {s.id: s for s in self._segments}
            targets = [
                seg_by_id[sid]
                for sid in target_ids
                if sid in seg_by_id and not seg_by_id[sid].folded
            ]
            if not targets:
                return None

            new_horizon = self._horizon_step
            for idx, seg in enumerate(targets):
                seg.folded = True
                if seg.summary is None:
                    if llm_summary is not None:
                        seg.summary = (
                            llm_summary if idx == 0 else "Included in compacted summary above."
                        )
                    else:
                        seg_turns = [
                            m for m in self._turn_metas if seg.start_step <= m.step <= seg.end_step
                        ]
                        seg.summary = _summarize(seg, seg_turns or self._turn_metas)
                if seg.summary_tokens == 0:
                    seg.summary_tokens = max(1, _estimate_tokens(seg.summary))
                new_horizon = max(new_horizon, seg.end_step)

            self._horizon_step = max(self._horizon_step, new_horizon)
            self._rendered_cache = None
            self._rendered_steps = None
            fold_result: dict[str, Any] = {
                "folded_segments": [s.id for s in targets],
                "horizon_step": self._horizon_step,
                **fold_meta,
            }
            self.last_compaction_result = dict(fold_result)
            return fold_result

    def set_pinned(self, segment_id: str, pinned: bool) -> bool:
        """Pin or unpin a single segment by ID to exclude it from automatic compaction."""
        with self._lock:
            for s in self._segments:
                if s.id == segment_id:
                    s.pinned = pinned
                    self._rendered_cache = None
                    self._rendered_steps = None
                    return True
            return False

    def set_pinned_range(self, start: int, end: int, pinned: bool) -> int:
        """Pin or unpin all segments contained within ``[start, end]`` and return the count."""
        with self._lock:
            n = 0
            for s in self._segments:
                if s.start_step >= start and s.end_step <= end:
                    s.pinned = pinned
                    n += 1
            self._rendered_cache = None
            self._rendered_steps = None
            return n

    def _current_step(self) -> int:
        return self._turn_metas[-1].step if self._turn_metas else 0

    def _active_tokens(self) -> int:
        return sum(_estimate_message_tokens(m) for m in self.render())


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _estimate_tokens(text: str) -> int:
    """Estimate token count for ``text`` (ASCII ~4 chars/tok, non-ASCII/CJK ~1 char/tok)."""
    if not text:
        return 0
    if text.isascii():
        return len(text) // 4
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    return (ascii_chars // 4) + non_ascii


def _estimate_message_tokens(m: dict[str, Any]) -> int:
    total = 0
    c = m.get("content", "")
    if not isinstance(c, list):
        total += _estimate_tokens(str(c))
    else:
        for x in c:
            if not isinstance(x, dict):
                continue
            if x.get("type") == "image":
                total += 1000
            else:
                total += _estimate_tokens(str(x.get("text", "")))
    tool_calls = m.get("tool_calls")
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if isinstance(tc, dict):
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                total += _estimate_tokens(
                    str(fn.get("name") or tc.get("name") or "") + str(fn.get("arguments") or "")
                )
    reasoning = m.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        total += _estimate_tokens(reasoning)
    blocks = m.get("content_blocks")
    if isinstance(blocks, list) and not isinstance(c, list):
        for blk in blocks:
            if isinstance(blk, dict):
                btype = blk.get("type")
                if btype in ("thinking", "text"):
                    total += _estimate_tokens(str(blk.get("thinking") or blk.get("text") or ""))
                elif btype == "tool_use":
                    total += _estimate_tokens(str(blk.get("input") or ""))
    return total


def _assistant_tool_calls(msg: dict[str, Any]) -> list[tuple[str, str]] | None:
    """Return ordered ``(id, name)`` pairs if ``msg`` is an assistant message invoking tools."""
    if msg.get("role") != "assistant":
        return None
    calls: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    tool_calls = msg.get("tool_calls")
    if isinstance(tool_calls, list) and tool_calls:
        for tc in tool_calls:
            if isinstance(tc, dict):
                tc_id = str(tc.get("id") or "")
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                tc_name = str(fn.get("name") or tc.get("name") or "")
                if tc_id:
                    if tc_id in seen_ids:
                        continue
                    seen_ids.add(tc_id)
                calls.append((tc_id, tc_name))
    content_blocks = msg.get("content_blocks")
    if isinstance(content_blocks, list):
        for blk in content_blocks:
            if isinstance(blk, dict) and blk.get("type") == "tool_use":
                blk_id = str(blk.get("id") or "")
                blk_name = str(blk.get("name") or "")
                if blk_id:
                    if blk_id in seen_ids:
                        continue
                    seen_ids.add(blk_id)
                calls.append((blk_id, blk_name))
    return calls if calls else None


def _boundary(a: TurnMeta) -> bool:
    for cmd in a.commands:
        if cmd.strip().startswith(("PLAN:", "GOAL:")):
            return True
    return False


def _make_segment(
    idx: int,
    turns: list[TurnMeta],
    *,
    step_tokens: dict[int, int] | None = None,
) -> ContextSegment:
    start = turns[0].step
    end = turns[-1].step
    has_err = any(t.has_error for t in turns)
    status = "done" if not has_err else "active"
    raw_tokens = sum(max(1, t.raw_chars // 4) for t in turns)
    if step_tokens is not None:
        seen_steps = dict.fromkeys(t.step for t in turns)
        ledger_tokens = sum(step_tokens.get(st, 0) for st in seen_steps)
        raw_tokens = max(raw_tokens, ledger_tokens)
    files: list[str] = []
    for t in turns:
        files.extend(t.file_paths)
    uniq_files = list(dict.fromkeys(files))
    uniq_short = list(
        dict.fromkeys(f.replace("\\", "/").rsplit("/", 1)[-1] or f for f in uniq_files)
    )
    if len(uniq_short) > 3:
        goal = f"work on {', '.join(uniq_short[:3])} (+{len(uniq_short) - 3} more)"
    elif uniq_short:
        goal = f"work on {', '.join(uniq_short)}"
    else:
        goal = f"steps {start}-{end}"
    return ContextSegment(
        id=f"seg_{idx:02d}",
        start_step=start,
        end_step=end,
        goal=goal,
        status=status,  # type: ignore[arg-type]
        raw_tokens=raw_tokens,
    )


def _range_containing(ranges: list[tuple[int, int, ContextSegment]], step: int | None):
    if step is None:
        return None
    for start, end, seg in ranges:
        if start <= step <= end:
            return seg
    return None


def _summarize(seg: ContextSegment, turns: list[TurnMeta]) -> str:
    tools = [t.tool_name for t in turns if t.tool_name]
    files: list[str] = []
    for t in turns:
        files.extend(t.file_paths)
    tool_str = ", ".join(dict.fromkeys(tools)) or "steps"
    file_str = ", ".join(dict.fromkeys(files)) or "no files"
    return (
        f"Compacted {seg.end_step - seg.start_step + 1} steps via {tool_str}; touched {file_str}."
    )
