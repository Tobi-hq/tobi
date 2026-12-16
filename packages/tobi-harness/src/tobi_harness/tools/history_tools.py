"""Reversible ArchiveStore and cross-conversation read_conversation tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .fs_tools import ToolResult


def archive_tool(
    store: Any,
    workspace_root: str | Path,
    thread_id: str,
    step_ids: list[int],
    *,
    offset: int = 0,
    limit_bytes: int | None = None,
) -> ToolResult:
    """Fetch archived raw step outputs for a thread with optional byte pagination."""
    try:
        steps = store.get_steps(
            thread_id,
            step_ids,
            offset=max(0, int(offset or 0)),
            limit_bytes=limit_bytes,
        )
    except Exception as exc:  # noqa: BLE001
        return ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="archive")
    blocks: list[str] = []
    for s in steps:
        hdr = f"# step {s['step_id']} (exit {s.get('exit_code')})"
        body = str(s.get("content") or "")
        if s.get("truncated") and isinstance(s.get("total_bytes"), int):
            next_off = int(s.get("offset") or 0) + len(body.encode("utf-8"))
            hdr += f" [truncated; total_bytes={s['total_bytes']}, next_offset={next_off}]"
        blocks.append(f"{hdr}\n{body}")
    rendered = "\n\n".join(blocks)
    return ToolResult(ok=True, output=rendered, tool_name="archive")


# ---------------------------------------------------------------------------
# read_conversation (cross-thread read-only on-demand Pull inspector)
# ---------------------------------------------------------------------------


def _parse_conversation_turns(
    events: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Group persisted thread events into ordered turns and folded segment summaries."""
    turns: list[dict[str, Any]] = []
    by_turn_id: dict[str, dict[str, Any]] = {}
    folded: list[dict[str, str]] = []
    seen_folds: set[str] = set()

    def _ensure_turn(tid: str) -> dict[str, Any]:
        if tid and tid in by_turn_id:
            return by_turn_id[tid]
        rec: dict[str, Any] = {
            "index": len(turns) + 1,
            "turn_id": tid or f"turn_{len(turns) + 1}",
            "prompt": "",
            "tool_calls": [],
            "assistant_texts": [],
            "errors": [],
        }
        turns.append(rec)
        if tid:
            by_turn_id[tid] = rec
        return rec

    for ev in events:
        ev_name = str(ev.get("event") or "")
        raw_p = ev.get("payload")
        payload: dict[str, Any] = raw_p if isinstance(raw_p, dict) else {}
        if ev_name == "turn.started":
            tid = str(payload.get("turn_id") or "")
            rec = _ensure_turn(tid)
            rec["prompt"] = str(payload.get("prompt") or "")
        elif ev_name == "item.completed":
            item = payload.get("item") if isinstance(payload.get("item"), dict) else payload
            if not isinstance(item, dict):
                continue
            tid = str(item.get("turn_id") or payload.get("turn_id") or "")
            kind = str(item.get("kind") or "")
            if kind == "folded_segment":
                seg = item.get("segment") if isinstance(item.get("segment"), dict) else {}
                seg_id = str(seg.get("segment_id") or seg.get("id") or f"seg_{len(folded) + 1}")
                summary = str(seg.get("summary") or "")
                goal = str(seg.get("goal") or "")
                if seg_id not in seen_folds and (summary or goal):
                    seen_folds.add(seg_id)
                    folded.append({"id": seg_id, "goal": goal, "summary": summary})
                continue
            rec = (
                by_turn_id.get(tid)
                if tid in by_turn_id
                else (turns[-1] if turns else _ensure_turn(tid))
            )
            if kind == "assistant_message":
                txt = str(item.get("text") or "")
                if txt:
                    rec["assistant_texts"].append(txt)
            elif kind == "tool_call":
                res = item.get("result") if isinstance(item.get("result"), dict) else {}
                raw_args = item.get("arguments") if "arguments" in item else item.get("args")
                args_str = (
                    json.dumps(raw_args, ensure_ascii=False, separators=(",", ":"))
                    if raw_args
                    else ""
                )
                out_str = str(res.get("output") or res.get("error") or item.get("stdout") or "")
                rec["tool_calls"].append(
                    {
                        "name": str(item.get("tool_name") or item.get("name") or "tool"),
                        "args": args_str,
                        "output": out_str,
                        "ok": res.get("ok", True),
                    }
                )
            elif kind == "error":
                err = item.get("error")
                msg = (
                    err.get("message") if isinstance(err, dict) else str(item.get("message") or "")
                )
                if msg:
                    rec["errors"].append(msg)
        elif ev_name == "error":
            tid = str(payload.get("turn_id") or "")
            rec = (
                by_turn_id.get(tid)
                if tid in by_turn_id
                else (turns[-1] if turns else _ensure_turn(tid))
            )
            err = payload.get("error")
            msg = err.get("message") if isinstance(err, dict) else str(payload.get("message") or "")
            if msg:
                rec["errors"].append(msg)
    return turns, folded


def _slice_with_pagination(text: str, *, offset: int, max_chars: int) -> str:
    off = max(0, int(offset or 0))
    cap = max(512, min(32_000, int(max_chars or 12_000)))
    total = len(text)
    if off >= total and total > 0:
        return f"(offset={off} is at/past end of {total} chars)"
    chunk = text[off : off + cap]
    end = off + len(chunk)
    if end < total:
        chunk += f"\n\n[truncated: showing chars {off}..{end} of {total}; pass offset={end} to read more]"
    return chunk


def read_conversation_tool(
    session_store: Any,
    archive_store: Any,
    thread_id: str,
    *,
    action: str = "outline",
    query: str = "",
    start_turn: int | None = None,
    end_turn: int | None = None,
    step_ids: list[int] | None = None,
    offset: int = 0,
    max_chars: int = 12_000,
) -> ToolResult:
    """Read another conversation thread's outline, search hits, or full turns on demand."""
    if session_store is None:
        return ToolResult(
            ok=False, error="session store unavailable", exit_code=2, tool_name="read_conversation"
        )
    tid = str(thread_id or "").strip()
    if not tid:
        return ToolResult(
            ok=False, error="thread_id is required", exit_code=2, tool_name="read_conversation"
        )
    row = session_store.get_thread(tid)
    if row is None:
        return ToolResult(
            ok=False,
            error=f"conversation not found: {tid!r}",
            exit_code=2,
            tool_name="read_conversation",
        )

    act = str(action or "outline").strip().lower()
    if act not in ("outline", "search", "read"):
        return ToolResult(
            ok=False,
            error=f"invalid action {act!r} (expected outline | search | read)",
            exit_code=2,
            tool_name="read_conversation",
        )

    events = session_store.events_since(tid, 0)
    turns, folded = _parse_conversation_turns(events)
    archived_steps: list[int] = []
    if archive_store is not None:
        try:
            archived_steps = list(archive_store.list_steps(tid))
        except Exception:  # noqa: BLE001
            archived_steps = []

    title = str(row.get("title") or tid)
    header = (
        f"# Conversation: {title} ({tid})\n"
        f"Workspace: {row.get('workspace_root', '')} | Model: {row.get('model') or '-'} "
        f"| Turns: {len(turns)} | Archived steps: {archived_steps}"
    )

    if act == "outline":
        parts = [header]
        if folded:
            fold_lines = [
                f"- {f['id']}" + (f" [{f['goal']}]" if f["goal"] else "") + f": {f['summary']}"
                for f in folded
            ]
            parts.append("## Compacted Summaries\n" + "\n".join(fold_lines))
        if turns:
            t_lines: list[str] = []
            for t in turns:
                p_one = " ".join(str(t["prompt"]).split())
                if len(p_one) > 140:
                    p_one = p_one[:137] + "..."
                tool_names = [str(tc["name"]) for tc in t["tool_calls"]]
                asst_chars = sum(len(x) for x in t["assistant_texts"])
                line = f"- Turn {t['index']}: {p_one or '(empty prompt)'}"
                if tool_names:
                    line += f" | tools={tool_names[:8]}"
                if asst_chars:
                    line += f" | reply={asst_chars} chars"
                t_lines.append(line)
            parts.append("## Turn Index\n" + "\n".join(t_lines))
        else:
            parts.append("(no turns recorded yet)")
        return ToolResult(
            ok=True,
            output=_slice_with_pagination("\n\n".join(parts), offset=offset, max_chars=max_chars),
            tool_name="read_conversation",
        )

    if act == "search":
        q = str(query or "").strip()
        if not q:
            return ToolResult(
                ok=False,
                error="query is required for action='search'",
                exit_code=2,
                tool_name="read_conversation",
            )
        q_low = q.lower()
        hits: list[str] = [header, f"## Search hits for {q!r}"]

        def _excerpt(text: str) -> str:
            idx = text.lower().find(q_low)
            if idx < 0:
                return ""
            lo = max(0, idx - 120)
            hi = min(len(text), idx + len(q) + 180)
            snippet = text[lo:hi].replace("\n", " ")
            return ("..." if lo > 0 else "") + snippet + ("..." if hi < len(text) else "")

        for f in folded:
            blob = f"{f['goal']} {f['summary']}"
            ex = _excerpt(blob)
            if ex:
                hits.append(f"- [Compacted {f['id']}] {ex}")
        for t in turns:
            ex_p = _excerpt(str(t["prompt"]))
            if ex_p:
                hits.append(f"- [Turn {t['index']} user] {ex_p}")
            for tc in t["tool_calls"]:
                ex_tc = _excerpt(f"{tc['name']} {tc['args']}\n{tc['output']}")
                if ex_tc:
                    hits.append(f"- [Turn {t['index']} tool:{tc['name']}] {ex_tc}")
            for idx_a, a in enumerate(t["assistant_texts"]):
                ex_a = _excerpt(a)
                if ex_a:
                    hits.append(f"- [Turn {t['index']} assistant#{idx_a + 1}] {ex_a}")
        if archive_store is not None and archived_steps:
            try:
                for step_rec in archive_store.get_steps(tid, archived_steps, limit_bytes=65_536):
                    ex_s = _excerpt(str(step_rec.get("content") or ""))
                    if ex_s:
                        hits.append(f"- [Archive step_{step_rec['step_id']}] {ex_s}")
            except Exception:  # noqa: BLE001
                pass
        if len(hits) == 2:
            hits.append("(no matches found)")
        return ToolResult(
            ok=True,
            output=_slice_with_pagination("\n".join(hits), offset=offset, max_chars=max_chars),
            tool_name="read_conversation",
        )

    # action == "read"
    if step_ids:
        if archive_store is None:
            return ToolResult(
                ok=False,
                error="archive store unavailable",
                exit_code=2,
                tool_name="read_conversation",
            )
        res = archive_tool(archive_store, "", tid, step_ids, offset=offset, limit_bytes=max_chars)
        return ToolResult(
            ok=res.ok,
            output=res.output,
            error=res.error,
            exit_code=res.exit_code,
            tool_name="read_conversation",
        )

    if not turns:
        return ToolResult(
            ok=True, output=f"{header}\n\n(no turns recorded)", tool_name="read_conversation"
        )

    total_turns = len(turns)
    s_t = max(1, int(start_turn)) if start_turn is not None else max(1, total_turns - 3)
    e_t = min(total_turns, int(end_turn)) if end_turn is not None else total_turns
    if s_t > e_t:
        return ToolResult(
            ok=True,
            output=f"{header}\n\n(no turns in requested range {s_t}..{e_t}; total_turns={total_turns})",
            tool_name="read_conversation",
        )

    blocks = [header]
    for t in turns:
        if not (s_t <= t["index"] <= e_t):
            continue
        tb = [f"## Turn {t['index']} ({t['turn_id']})"]
        if t["prompt"]:
            tb.append(f"**User**:\n{t['prompt']}")
        for tc in t["tool_calls"]:
            out_preview = tc["output"]
            if len(out_preview) > 1500:
                out_preview = (
                    out_preview[:1500]
                    + "\n... [output trimmed; use read_conversation(step_ids=[...]) for archived full output]"
                )
            tb.append(
                f"**Tool `{tc['name']}`** args=`{tc['args'][:300]}` ok={tc['ok']}\n{out_preview}"
            )
        for msg in t["assistant_texts"]:
            tb.append(f"**Assistant**:\n{msg}")
        for err_msg in t["errors"]:
            tb.append(f"**Error**: {err_msg}")
        blocks.append("\n\n".join(tb))
    return ToolResult(
        ok=True,
        output=_slice_with_pagination("\n\n".join(blocks), offset=offset, max_chars=max_chars),
        tool_name="read_conversation",
    )
