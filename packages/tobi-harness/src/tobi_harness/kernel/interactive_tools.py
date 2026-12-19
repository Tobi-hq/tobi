"""Interactive user question prompts and Intelligent UI inline widget emission."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from .state import ThreadState, _iso_now, _uid


class KernelInteractiveToolsMixin:
    """Handlers for ``ask_user_question`` / ``question.resolve`` and ``render_widget``."""

    # =====================================================================
    # Interactive user questions (ask_user_question tool + question.resolve)
    # =====================================================================
    async def _ask_user_question(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        title: str = "",
        questions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        if not isinstance(questions, list) or not questions:
            return {"ok": False, "error": "questions must be a non-empty list of 1-4 questions"}
        if len(questions) > 4:
            return {
                "ok": False,
                "error": "at most 4 questions are allowed per ask_user_question call",
            }

        norm_questions: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, raw_q in enumerate(questions, 1):
            if not isinstance(raw_q, dict):
                return {"ok": False, "error": f"question {idx} must be an object"}
            q_text = str(raw_q.get("question") or "").strip()
            if not q_text:
                return {"ok": False, "error": f"question {idx} text is required"}
            raw_id = str(raw_q.get("id") or f"q{idx}").strip() or f"q{idx}"
            qid_item = raw_id
            suffix = 2
            while qid_item in seen_ids:
                qid_item = f"{raw_id}_{suffix}"
                suffix += 1
            seen_ids.add(qid_item)

            raw_opts = raw_q.get("options")
            norm_opts: list[dict[str, Any]] = []
            if raw_opts is not None:
                if not isinstance(raw_opts, list):
                    return {"ok": False, "error": f"question {idx} options must be a list"}
                for raw_opt in raw_opts[:6]:
                    if not isinstance(raw_opt, dict):
                        continue
                    label = str(raw_opt.get("label") or "").strip()
                    if not label:
                        continue
                    opt_dict: dict[str, Any] = {"label": label}
                    desc = str(raw_opt.get("description") or "").strip()
                    if desc:
                        opt_dict["description"] = desc
                    norm_opts.append(opt_dict)

            multi_select = bool(raw_q.get("multi_select", False))
            allow_other_raw = raw_q.get("allow_other")
            allow_other = (
                True if (allow_other_raw is None or not norm_opts) else bool(allow_other_raw)
            )

            q_item: dict[str, Any] = {
                "id": qid_item,
                "question": q_text,
                "options": norm_opts,
                "multi_select": multi_select,
                "allow_other": allow_other,
            }
            header = str(raw_q.get("header") or "").strip()
            if header:
                q_item["header"] = header
            norm_questions.append(q_item)

        if (
            getattr(st, "non_interactive", False)
            or st.run_id
            or st.subagent_run_id
            or st.thread_id not in self.threads
        ):
            return {
                "ok": False,
                "interactive": False,
                "cancelled": True,
                "reason": "non_interactive_session",
                "message": (
                    "Interactive user prompting is unavailable in headless, automation, or subagent sessions. "
                    "Proceed with a sensible default and state your assumptions."
                ),
            }

        question_id = _uid("qst")
        payload: dict[str, Any] = {
            "question_id": question_id,
            "thread_id": st.thread_id,
            "turn_id": turn_id,
            "title": str(title or "").strip(),
            "questions": norm_questions,
            "created_at": _iso_now(),
        }
        st.pending_question = payload
        self._emit(
            st.thread_id,
            "question.requested",
            {"thread_id": st.thread_id, "question": payload},
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        st.pending_question_futures[question_id] = fut
        try:
            res = await fut
        finally:
            st.pending_question_futures.pop(question_id, None)
            if st.pending_question and st.pending_question.get("question_id") == question_id:
                st.pending_question = None

        if res.get("cancelled"):
            return {
                "ok": False,
                "cancelled": True,
                "question_id": question_id,
                "message": (
                    "User dismissed or skipped the question prompt. "
                    "Continue using your best judgment or ask briefly in plain text."
                ),
            }

        answers = res.get("answers") or []
        summary: dict[str, Any] = {}
        for ans in answers:
            if not isinstance(ans, dict):
                continue
            aid = str(ans.get("id") or "")
            if not aid:
                continue
            selected = [str(s) for s in (ans.get("selected") or []) if str(s).strip()]
            other = str(ans.get("other_text") or "").strip()
            if selected and other:
                summary[aid] = [*selected, f"Other: {other}"]
            elif selected:
                summary[aid] = selected[0] if len(selected) == 1 else selected
            elif other:
                summary[aid] = other
        return {
            "ok": True,
            "cancelled": False,
            "question_id": question_id,
            "answers": answers,
            "summary": summary,
        }

    async def _rpc_question_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        from ..errors import invalid_params

        thread_id = str(params.get("thread_id") or "").strip()
        question_id = str(params.get("question_id") or "").strip()
        if not thread_id or not question_id:
            raise invalid_params("thread_id and question_id are required")

        st = self._require_thread(thread_id)
        cancelled = bool(params.get("cancelled", False))
        client_id = str(params.get("client_id") or "").strip() or None
        raw_answers = params.get("answers")

        q_defs = (
            st.pending_question.get("questions", [])
            if st.pending_question and st.pending_question.get("question_id") == question_id
            else []
        )
        q_by_id = {str(q.get("id") or ""): q for q in q_defs if isinstance(q, dict) and q.get("id")}

        norm_answers: list[dict[str, Any]] = []
        if not cancelled:
            if isinstance(raw_answers, dict):
                for k, v in raw_answers.items():
                    qid_item = str(k)
                    q_meta = q_by_id.get(qid_item, {})
                    if isinstance(v, list):
                        selected = [str(x).strip() for x in v if str(x).strip()]
                        other_text = None
                    elif isinstance(v, dict):
                        selected = [
                            str(x).strip() for x in (v.get("selected") or []) if str(x).strip()
                        ]
                        ot = str(v.get("other_text") or "").strip()
                        other_text = ot or None
                    else:
                        selected = [str(v).strip()] if str(v or "").strip() else []
                        other_text = None
                    item: dict[str, Any] = {
                        "id": qid_item,
                        "selected": selected,
                    }
                    if q_meta.get("question"):
                        item["question"] = str(q_meta["question"])
                    if other_text:
                        item["other_text"] = other_text
                    norm_answers.append(item)
            elif isinstance(raw_answers, list):
                for entry in raw_answers:
                    if not isinstance(entry, dict):
                        continue
                    qid_item = str(entry.get("id") or "").strip()
                    if not qid_item:
                        continue
                    q_meta = q_by_id.get(qid_item, {})
                    raw_sel = entry.get("selected")
                    if isinstance(raw_sel, list):
                        selected = [str(x).strip() for x in raw_sel if str(x).strip()]
                    elif isinstance(raw_sel, str) and raw_sel.strip():
                        selected = [raw_sel.strip()]
                    else:
                        selected = []
                    ot = str(entry.get("other_text") or "").strip()
                    item = {
                        "id": qid_item,
                        "selected": selected,
                    }
                    q_label = str(entry.get("question") or q_meta.get("question") or "").strip()
                    if q_label:
                        item["question"] = q_label
                    if ot:
                        item["other_text"] = ot
                    norm_answers.append(item)

        fut = st.pending_question_futures.get(question_id)
        accepted = False
        if fut is not None and not fut.done():
            fut.set_result({"cancelled": cancelled, "answers": norm_answers})
            accepted = True
        if st.pending_question and st.pending_question.get("question_id") == question_id:
            st.pending_question = None
        if accepted:
            self._emit(
                thread_id,
                "question.resolved",
                {
                    "thread_id": thread_id,
                    "question_id": question_id,
                    "answers": norm_answers,
                    "cancelled": cancelled,
                    "resolved_by": client_id,
                },
            )
        return {"accepted": accepted, "question_id": question_id, "cancelled": cancelled}

    # =====================================================================
    # Intelligent UI inline widget emission (render_widget tool)
    # =====================================================================
    async def _render_widget(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        title: str,
        html: str = "",
        spec: dict[str, Any] | None = None,
        summary: str = "",
        height: int | None = None,
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        clean_title = str(title or "").strip()[:120]
        if not clean_title:
            return {"ok": False, "error": "widget title is required"}
        clean_html = str(html or "").strip()
        has_spec = (
            isinstance(spec, dict) and isinstance(spec.get("body"), list) and len(spec["body"]) > 0
        )
        if not has_spec and not clean_html:
            return {
                "ok": False,
                "error": "either widget spec (with non-empty body) or html is required",
            }

        if has_spec:
            try:
                spec_bytes = json.dumps(spec, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                return {"ok": False, "error": f"widget spec is not JSON-serializable: {exc}"}
            if len(spec_bytes) > 128 * 1024:
                return {"ok": False, "error": "widget spec exceeds 128 KiB limit"}
            mode = "native"
        else:
            if len(clean_html.encode("utf-8")) > 256 * 1024:
                return {"ok": False, "error": "widget html exceeds 256 KiB limit"}
            mode = "html"

        clean_summary = str(summary or "").strip()[:400]
        norm_height: int | None = None
        if height is not None and not isinstance(height, bool):
            try:
                norm_height = max(80, min(900, int(height)))
            except (TypeError, ValueError):
                norm_height = None

        import re

        has_external = bool(
            clean_html
            and re.search(
                r"<(?:script|link|img)\b[^>]*\b(?:src|href)\s*=\s*['\"]https?://",
                clean_html,
                re.IGNORECASE,
            )
        )
        item_id = _uid("itm_wgt")
        widget_id = _uid("wgt")
        widget_payload: dict[str, Any] = {
            "widget_id": widget_id,
            "title": clean_title,
            "mode": mode,
            "html": clean_html,
            "summary": clean_summary,
            "height": norm_height,
        }
        if has_spec:
            widget_payload["spec"] = spec
        self._emit(
            st.thread_id,
            "item.completed",
            {
                "turn_id": turn_id,
                "item_id": item_id,
                "kind": "widget",
                "status": "completed",
                "widget": widget_payload,
            },
        )
        res: dict[str, Any] = {
            "ok": True,
            "rendered": True,
            "mode": mode,
            "widget_id": widget_id,
            "item_id": item_id,
            "title": clean_title,
        }
        if has_external:
            res["warning"] = (
                "External HTTP(S) script/stylesheet/image URLs are blocked by Tobi's offline "
                "sandbox CSP (default-src 'none'; connect-src 'none'). Use inline CSS/SVG/JS only."
            )
        return res
