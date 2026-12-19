"""Turn execution, attachments, approvals, checkpoints, and telemetry."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from tobi_core.types import (
    TokenUsage,
    TurnMeta,
)

from ..errors import (
    TURN_ALREADY_RUNNING,
    RpcError,
    invalid_params,
    thread_not_found,
)
from ..paths import tobi_home
from ..tools.registry import ToolRegistry
from .approval_rules import (
    PermissionsConfig,
    classify_command_risk,
    command_matches_prefix,
    extract_command_prefix,
    normalize_approval_policy,
)
from .state import ThreadState, _iso_now, _uid

_logger = logging.getLogger(__name__)

_IMAGE_MIME_TO_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_MAX_IMAGES_PER_TURN = 6
_MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024
_MAX_UPLOAD_FILES_PER_TURN = 10
_INLINE_UPLOAD_TEXT_BYTES = 16 * 1024
_MAX_PREVIEW_DATA_URL_CHARS = 120_000
_SAFE_IMG_REF_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_DATA_URL_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", flags=re.DOTALL)
_UPLOAD_DATA_URL_RE = re.compile(
    r"^data:([^;,]+)?(?:;[^;,=]+=[^;,]+)*;base64,(.*)$",
    flags=re.DOTALL | re.IGNORECASE,
)
_PLAN_STATUS_ALIASES: dict[str, str] = {
    "pending": "pending",
    "todo": "pending",
    "not_started": "pending",
    "queued": "pending",
    "open": "pending",
    "in_progress": "in_progress",
    "in-progress": "in_progress",
    "inprogress": "in_progress",
    "running": "in_progress",
    "active": "in_progress",
    "doing": "in_progress",
    "working": "in_progress",
    "done": "done",
    "completed": "done",
    "complete": "done",
    "finished": "done",
    "passed": "done",
    "success": "done",
    "abandoned": "abandoned",
    "skipped": "abandoned",
    "skip": "abandoned",
    "cancelled": "abandoned",
    "canceled": "abandoned",
    "dropped": "abandoned",
}


def _parse_image_attachment(item: dict[str, Any]) -> tuple[str, str, bytes]:
    """Validate and decode an image attachment into ``(mime_type, clean_b64, raw_bytes)``."""
    raw_content = item.get("content")
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    if not isinstance(raw_content, str) or not raw_content.strip():
        raw_content = meta.get("data_url")
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise invalid_params("image attachment requires base64 content or data URL")

    raw_str = raw_content.strip()
    mime = str(meta.get("mime_type") or "").strip().lower()
    b64_part = raw_str
    m = _DATA_URL_RE.match(raw_str)
    if m:
        mime = m.group(1).lower()
        b64_part = m.group(2)
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in _IMAGE_MIME_TO_EXT:
        raise invalid_params(f"unsupported image mime type: {mime or 'unknown'}")

    compact_b64 = "".join(b64_part.split())
    # Rough pre-decode cap before allocating decoded bytes
    if len(compact_b64) > (_MAX_IMAGE_BYTES * 4 // 3) + 64:
        raise invalid_params(
            f"image exceeds maximum size of {_MAX_IMAGE_BYTES // (1024 * 1024)} MB"
        )
    try:
        decoded = base64.b64decode(compact_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise invalid_params(f"invalid image base64 payload: {exc}") from exc
    if not decoded:
        raise invalid_params("image attachment is empty")
    if len(decoded) > _MAX_IMAGE_BYTES:
        raise invalid_params(
            f"image exceeds maximum size of {_MAX_IMAGE_BYTES // (1024 * 1024)} MB"
        )
    clean_b64 = base64.b64encode(decoded).decode("ascii")
    return mime, clean_b64, decoded


def _parse_uploaded_file_attachment(item: dict[str, Any]) -> tuple[str, bytes]:
    """Validate and decode an uploaded file attachment into ``(mime_type, raw_bytes)``."""
    raw_content = item.get("content")
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    if not isinstance(raw_content, str):
        raw_content = meta.get("data_url")
    if not isinstance(raw_content, str):
        raise invalid_params("uploaded file attachment requires base64 content or data URL")

    raw_str = raw_content.strip()
    mime = str(meta.get("mime_type") or "").strip().lower()
    b64_part = raw_str
    m = _UPLOAD_DATA_URL_RE.match(raw_str)
    if m:
        if m.group(1):
            mime = m.group(1).strip().lower()
        b64_part = m.group(2)
    if not mime:
        mime = "application/octet-stream"

    compact_b64 = "".join(b64_part.split())
    if len(compact_b64) > (_MAX_UPLOAD_FILE_BYTES * 4 // 3) + 64:
        raise invalid_params(
            f"file exceeds maximum size of {_MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} MB"
        )
    try:
        decoded = base64.b64decode(compact_b64, validate=True) if compact_b64 else b""
    except (binascii.Error, ValueError) as exc:
        raise invalid_params(f"invalid uploaded file base64 payload: {exc}") from exc
    if len(decoded) > _MAX_UPLOAD_FILE_BYTES:
        raise invalid_params(
            f"file exceeds maximum size of {_MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} MB"
        )
    return mime, decoded


_UNSAFE_THREAD_ALLOW_CATEGORIES: frozenset[str] = frozenset(
    {
        "destructive_git",
        "destructive_fs",
        "outside_workspace",
        "privilege_escalation",
        "inline_eval",
        "subshell",
        "policy_deny",
        "policy_ask",
        "redirection",
    }
)


class KernelTurnsMixin:
    """Turn lifecycle, attachment resolution, approval gating, checkpoints, and telemetry."""

    def _cancelling_thread_counts(self) -> dict[str, int]:
        counts = getattr(self, "_cancelling_threads", None)
        if not isinstance(counts, dict):
            counts = {}
            self._cancelling_threads = counts
        return counts

    def _is_thread_cancelling(self, thread_id: str) -> bool:
        return self._cancelling_thread_counts().get(thread_id, 0) > 0

    def _enter_thread_cancel(self, thread_id: str) -> None:
        counts = self._cancelling_thread_counts()
        counts[thread_id] = counts.get(thread_id, 0) + 1

    def _exit_thread_cancel(self, thread_id: str) -> None:
        counts = self._cancelling_thread_counts()
        rem = counts.get(thread_id, 0) - 1
        if rem <= 0:
            counts.pop(thread_id, None)
        else:
            counts[thread_id] = rem

    async def _rpc_turn_start(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if self._is_thread_cancelling(st.thread_id):
            raise RpcError(
                TURN_ALREADY_RUNNING, "A turn is currently being cancelled on this thread"
            )
        if st.active_turn_id is not None:
            raise RpcError(TURN_ALREADY_RUNNING, "A turn is already running on this thread")
        prompt = params.get("prompt", "")
        if not isinstance(prompt, str):
            from ..errors import invalid_params

            raise invalid_params("prompt must be a string")
        raw_display = params.get("display_prompt")
        visible_prompt = raw_display if isinstance(raw_display, str) else prompt
        has_pm = "plan_mode" in params and params["plan_mode"] is not None
        has_gm = "goal_mode" in params and params["goal_mode"] is not None
        mode_updates: dict[str, bool] = {}
        if has_pm and bool(params["plan_mode"]):
            if not st.plan_mode or st.goal_mode:
                st.plan_mode = True
                st.goal_mode = False
                mode_updates = {"plan_mode": True, "goal_mode": False}
        elif has_gm and bool(params["goal_mode"]):
            if not st.goal_mode or st.plan_mode:
                st.goal_mode = True
                st.plan_mode = False
                mode_updates = {"goal_mode": True, "plan_mode": False}
        else:
            if has_pm and st.plan_mode:
                st.plan_mode = False
                mode_updates["plan_mode"] = False
            if has_gm and st.goal_mode:
                st.goal_mode = False
                mode_updates["goal_mode"] = False
        if mode_updates:
            self.store.update_thread(st.thread_id, **mode_updates)
            self._emit(
                st.thread_id,
                "thread.configured",
                {"thread_id": st.thread_id, "settings": mode_updates},
            )
        raw_attachments = params.get("attachments")
        resolved_attachments: list[dict[str, Any]] = []
        image_blocks: list[dict[str, Any]] = []
        llm_prompt = prompt
        if raw_attachments is not None:
            if not isinstance(raw_attachments, list):
                raise invalid_params("attachments must be a list of attachment objects")
            if raw_attachments:
                (
                    resolved_attachments,
                    att_block,
                    image_blocks,
                ) = await self._resolve_turn_attachments(st, raw_attachments)
                if att_block:
                    llm_prompt = f"{prompt}\n\n{att_block}" if prompt else att_block
        if not visible_prompt.strip() and not resolved_attachments:
            raise invalid_params("prompt or attachments is required")
        # Ensure persisted remote/container sandbox sessions are reconnected before
        # running any turn (never silently fall back to host local-os).
        if st.sandbox_backend != "local-os" and st.sandbox_session is None:
            await self._ensure_thread_sandbox_session(st)
        return await self._launch_turn(
            st,
            visible_prompt=visible_prompt,
            llm_prompt=llm_prompt,
            resolved_attachments=resolved_attachments,
            image_blocks=image_blocks,
        )

    def _schedule_auto_title(
        self,
        st: ThreadState,
        placeholder_title: str,
        prompt_text: str,
    ) -> None:
        """Schedule background LLM title generation without blocking or touching KV cache."""
        if (
            st.subagent_run_id
            or st.run_id
            or getattr(st, "non_interactive", False)
            or not prompt_text.strip()
        ):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        title_tasks = getattr(self, "_title_tasks", None)
        if not isinstance(title_tasks, dict):
            title_tasks = {}
            self._title_tasks = title_tasks
        prev = title_tasks.pop(st.thread_id, None)
        if prev is not None and not prev.done():
            prev.cancel()

        async def _worker() -> None:
            from .title_generator import generate_thread_title

            cur_task = asyncio.current_task()
            try:
                generated = await generate_thread_title(self, st, prompt_text)
                if (
                    generated
                    and self.threads.get(st.thread_id) is st
                    and st.title == placeholder_title
                    and generated != placeholder_title
                ):
                    st.title = generated
                    self.store.update_thread(st.thread_id, title=generated)
                    self._emit(
                        st.thread_id,
                        "thread.renamed",
                        {"thread_id": st.thread_id, "title": generated},
                    )
                    self._emit_global(
                        "thread.updated",
                        {"thread_id": st.thread_id, "title": generated},
                    )
            except asyncio.CancelledError:
                return
            except Exception:  # noqa: BLE001
                return
            finally:
                if title_tasks.get(st.thread_id) is cur_task:
                    title_tasks.pop(st.thread_id, None)

        title_tasks[st.thread_id] = loop.create_task(_worker())

    async def _launch_turn(
        self,
        st: ThreadState,
        *,
        visible_prompt: str,
        llm_prompt: str,
        resolved_attachments: list[dict[str, Any]] | None = None,
        image_blocks: list[dict[str, Any]] | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        """Persist turn start, emit ``turn.started``, and launch ``_run_turn``."""
        if self._is_thread_cancelling(st.thread_id):
            raise RpcError(
                TURN_ALREADY_RUNNING, "A turn is currently being cancelled on this thread"
            )
        if st.active_turn_id is not None:
            raise RpcError(TURN_ALREADY_RUNNING, "A turn is already running on this thread")
        resolved_attachments = resolved_attachments or []
        image_blocks = image_blocks or []
        if st.plan_mode:
            plan_reminder = (
                "\n\n<system_reminder>\n"
                "Plan Mode is ACTIVE (read-only). You MUST NOT modify repository files or run mutating commands.\n"
                "Inspect the codebase with read-only tools, optionally track steps with `update_plan`, "
                "and submit your finished Markdown plan via `exit_plan_mode(title, plan, summary)` for user approval.\n"
                "</system_reminder>"
            )
            llm_prompt = f"{llm_prompt}{plan_reminder}"
        elif st.goal_mode:
            from ..prompts import load_prompt

            goal_reminder = f"\n\n<system_reminder>\n{load_prompt('goal_mode')}\n</system_reminder>"
            llm_prompt = f"{llm_prompt}{goal_reminder}"
        if getattr(st, "pending_runtime_identity_note", None):
            llm_prompt = (
                f"{llm_prompt}\n\n<system_reminder>\n"
                f"{st.pending_runtime_identity_note}\n</system_reminder>"
            )
            st.pending_runtime_identity_note = None
        if not st.title and visible_prompt.strip() and source != "subagent_wakeup":
            clean_title = " ".join(visible_prompt.strip().split())
            auto_title = clean_title[:57] + "…" if len(clean_title) > 60 else clean_title
            st.title = auto_title
            self.store.update_thread(st.thread_id, title=auto_title)
            self._emit(
                st.thread_id, "thread.renamed", {"thread_id": st.thread_id, "title": auto_title}
            )
            self._emit_global("thread.updated", {"thread_id": st.thread_id, "title": auto_title})
            self._schedule_auto_title(st, auto_title, visible_prompt)
        turn_id = _uid("turn")
        if (
            st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        ):
            try:
                checkpoint = await st.sandbox_session.checkpoint_create(turn_id)
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).warning(
                    "Best-effort proxied sandbox checkpoint_create failed for %s: %s",
                    st.thread_id,
                    exc,
                )
                checkpoint = ""
        else:
            checkpoint = await asyncio.to_thread(self._capture_checkpoint, st, turn_id)
        if self._is_thread_cancelling(st.thread_id):
            raise RpcError(
                TURN_ALREADY_RUNNING, "A turn is currently being cancelled on this thread"
            )
        if st.active_turn_id is not None:
            raise RpcError(TURN_ALREADY_RUNNING, "A turn is already running on this thread")
        st.turn_index += 1
        step = st.turn_index
        self.store.create_turn(
            {
                "turn_id": turn_id,
                "thread_id": st.thread_id,
                "status": "running",
                "checkpoint_ref": checkpoint,
                "prompt": visible_prompt,
                "seq_start": self.store.head_seq(st.thread_id) + 1,
            }
        )
        st.active_turn_id = turn_id
        started_payload: dict[str, Any] = {
            "turn_id": turn_id,
            "prompt": visible_prompt,
            "step": step,
            "checkpoint_ref": checkpoint,
        }
        if source:
            started_payload["source"] = source
        if resolved_attachments:
            started_payload["attachments"] = resolved_attachments
        self._emit(st.thread_id, "turn.started", started_payload)
        if st.subagent_run_id and hasattr(self, "subagent_manager"):
            self.subagent_manager.on_child_turn_started(st, turn_id)
        # Run the turn in the background; callers may stream events or poll.
        st.active_task = asyncio.create_task(
            self._run_turn(
                st,
                turn_id,
                visible_prompt,
                step,
                llm_prompt=llm_prompt,
                attachments=resolved_attachments or None,
                image_blocks=image_blocks or None,
            )
        )
        # Give the turn a moment to begin (so item.started lands before return).
        await asyncio.sleep(0)
        res_out: dict[str, Any] = {
            "turn_id": turn_id,
            "thread_id": st.thread_id,
            "status": "running",
            "checkpoint_ref": checkpoint,
            "seq_id": self.store.head_seq(st.thread_id),
        }
        if resolved_attachments:
            res_out["attachments"] = resolved_attachments
        return res_out

    def _enqueue_subagent_notice(self, parent_thread_id: str, notice: dict[str, Any]) -> None:
        """Queue a finished background subagent notice and schedule parent wakeup if idle."""
        parent = self.threads.get(parent_thread_id)
        if parent is None or parent.subagent_run_id:
            return
        run_id = notice.get("run_id")
        if run_id and any(n.get("run_id") == run_id for n in parent.pending_subagent_notices):
            return
        parent.pending_subagent_notices.append(notice)
        self._schedule_subagent_wakeup(parent_thread_id)

    def _schedule_subagent_wakeup(self, thread_id: str) -> None:
        st = self.threads.get(thread_id)
        if (
            st is None
            or st.active_turn_id is not None
            or self._is_thread_cancelling(thread_id)
            or not st.pending_subagent_notices
            or st._subagent_wakeup_scheduled
        ):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        st._subagent_wakeup_scheduled = True

        def _kick() -> None:
            task = loop.create_task(self._drain_subagent_notices(thread_id))

            def _on_done(t: asyncio.Task[Any]) -> None:
                if t.cancelled():
                    return
                exc = t.exception()
                if exc is not None:
                    _logger.warning(
                        "Unhandled error in subagent wakeup drain for thread %s: %s",
                        thread_id,
                        exc,
                        exc_info=exc,
                    )

            task.add_done_callback(_on_done)

        loop.call_soon(_kick)

    async def _drain_subagent_notices(self, thread_id: str) -> None:
        st = self.threads.get(thread_id)
        if st is None:
            return
        st._subagent_wakeup_scheduled = False
        if (
            st.active_turn_id is not None
            or self._is_thread_cancelling(thread_id)
            or not st.pending_subagent_notices
        ):
            return
        notices = list(st.pending_subagent_notices)
        st.pending_subagent_notices.clear()

        if len(notices) == 1:
            n = notices[0]
            label = f"@{n.get('name') or 'subagent'}"
            model_s = f" ({n['model']})" if n.get("model") else ""
            prefix = (
                "[Subagent Failed]" if n.get("status") != "completed" else "[Subagent Completed]"
            )
            visible_prompt = f"{prefix} {label}{model_s}"
        else:
            labels = ", ".join(f"@{n.get('name') or 'subagent'}" for n in notices)
            visible_prompt = f"[Subagents Finished] {labels}"

        still_running = 0
        if hasattr(self, "subagent_manager"):
            still_running = sum(
                1
                for r in self.subagent_manager.list_run_states(thread_id, include_finished=False)
                if r.status == "running"
            )

        sections: list[str] = []
        for n in notices:
            handle = f"@{n.get('name') or 'subagent'}"
            prov = n.get("provider") or ""
            mod = n.get("model") or ""
            model_line = f"{prov} / {mod}" if prov and mod else (mod or prov or "default")
            header = (
                f"### {handle} (`{n.get('run_id')}`)\n"
                f"- status: `{n.get('status')}` ({n.get('elapsed_s')}s)\n"
                f"- role/profile: {n.get('role')} / {n.get('profile')}\n"
                f"- model: {model_line}\n"
                f"- child_thread_id: `{n.get('child_thread_id')}`"
            )
            if n.get("error"):
                body = f"Error: {n['error']}"
            else:
                body = str(n.get("output") or "(no text output)")
            sections.append(f"{header}\n\n{body}")

        llm_prompt = (
            "<subagent_notifications>\n"
            + "\n\n---\n\n".join(sections)
            + f"\n\nStill running subagents on this thread: {still_running}.\n"
            "Review the subagent result(s) above. Synthesize and reply clearly to the user "
            "(or launch follow-up subagent work if needed).\n"
            "</subagent_notifications>"
        )
        try:
            await self._launch_turn(
                st,
                visible_prompt=visible_prompt,
                llm_prompt=llm_prompt,
                source="subagent_wakeup",
            )
        except asyncio.CancelledError:
            existing_ids = {
                n.get("run_id") for n in st.pending_subagent_notices if n.get("run_id") is not None
            }
            requeue = [
                n for n in notices if n.get("run_id") is None or n.get("run_id") not in existing_ids
            ]
            st.pending_subagent_notices[:0] = requeue
            raise
        except Exception as exc:  # noqa: BLE001
            existing_ids = {
                n.get("run_id") for n in st.pending_subagent_notices if n.get("run_id") is not None
            }
            requeue = [
                n for n in notices if n.get("run_id") is None or n.get("run_id") not in existing_ids
            ]
            st.pending_subagent_notices[:0] = requeue
            _logger.warning(
                "Failed to launch subagent wakeup turn for thread %s; re-queued %d notice(s): %s",
                thread_id,
                len(requeue),
                exc,
                exc_info=True,
            )

    async def _rpc_turn_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        if isinstance(st.active_turn_id, str) and st.active_turn_id.startswith("__"):
            raise RpcError(
                TURN_ALREADY_RUNNING,
                "Cannot cancel while a thread lifecycle operation is in progress",
            )
        self._enter_thread_cancel(st.thread_id)
        try:
            turn_id = params.get("turn_id") or st.active_turn_id
            if not turn_id:
                row = self.store.get_thread(st.thread_id)
                if row:
                    turn_id = row.get("active_turn_id")
            cancelling_task = st.active_task
            if cancelling_task and not cancelling_task.done():
                cancelling_task.cancel()
                try:
                    await cancelling_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            sub_run = (
                self.subagent_manager.get_run(st.subagent_run_id)
                if st.subagent_run_id and hasattr(self, "subagent_manager")
                else None
            )
            if (
                sub_run is not None
                and sub_run._task is not None
                and not sub_run._task.done()
                and sub_run._task is not cancelling_task
            ):
                sub_run._task.cancel()
                try:
                    await sub_run._task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            await st.sandbox.cleanup()
            if st.sandbox_session is not None and st.sandbox_session is not st.sandbox:
                await st.sandbox_session.cleanup()
            await self.task_manager.cleanup_thread(st.thread_id, include_daemons=False)
            await self.subagent_manager.cleanup_thread(st.thread_id)
            for pf in list(st.pending_plan_futures.values()):
                if not pf.done():
                    pf.cancel()
            st.pending_plan_futures.clear()
            st.pending_plan_approval = None
            for qf in list(st.pending_question_futures.values()):
                if not qf.done():
                    qf.cancel()
            st.pending_question_futures.clear()
            st.pending_question = None
            for df in list(st.pending_decisions.values()):
                if not df.done():
                    df.cancel()
            st.pending_decisions.clear()
            st.pending_subagent_notices.clear()
            st._subagent_wakeup_scheduled = False
            st.plan_steps = []
            st.plan_goal = ""
            if turn_id:
                self.store.finish_turn(turn_id, "cancelled")
                if hasattr(self.store, "cancel_pending_approvals_for_turn"):
                    self.store.cancel_pending_approvals_for_turn(
                        st.thread_id, turn_id, client_id="turn_cancel"
                    )
            if turn_id is None or st.active_turn_id == turn_id:
                st.active_turn_id = None
            if cancelling_task is None or st.active_task is cancelling_task:
                st.active_task = None
            seq = self._emit(
                st.thread_id, "turn.cancelled", {"turn_id": turn_id, "thread_id": st.thread_id}
            )
            if st.subagent_run_id and hasattr(self, "subagent_manager"):
                run = self.subagent_manager.get_run(st.subagent_run_id)
                if run is not None and run.status == "running":
                    self.subagent_manager.on_child_turn_finished(
                        st, turn_id or "", status="cancelled"
                    )
            self._emit_global("thread.updated", {"thread_id": st.thread_id})
            return {"cancelled": True, "turn_id": turn_id, "seq_id": seq}
        finally:
            self._exit_thread_cancel(st.thread_id)

    async def _resolve_turn_attachments(
        self, st: ThreadState, raw_attachments: list[Any]
    ) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]]]:
        """Resolve structured ``turn.start`` mention & image attachments without
        mutating the thread's static prefix or frozen toolset.
        """
        from xml.sax.saxutils import quoteattr

        summaries: list[dict[str, Any]] = []
        blocks: list[str] = []
        image_blocks: list[dict[str, Any]] = []
        uploaded_count = 0
        max_att_chars = 32_768
        for item in raw_attachments:
            if not isinstance(item, dict):
                raise invalid_params("each attachment must be a JSON object")
            kind = str(item.get("kind") or "").strip()
            ref = str(item.get("ref") or "").strip()
            if not kind or not ref:
                raise invalid_params("attachment requires non-empty kind and ref")
            plugin_id = item.get("plugin_id")
            prefix = item.get("prefix")
            label = str(item.get("label") or ref)

            if kind == "image":
                if len(image_blocks) >= _MAX_IMAGES_PER_TURN:
                    raise invalid_params(
                        f"at most {_MAX_IMAGES_PER_TURN} image attachments allowed per turn"
                    )
                mime, clean_b64, raw_bytes = _parse_image_attachment(item)
                ext = _IMAGE_MIME_TO_EXT[mime]
                safe_stem = _SAFE_IMG_REF_RE.sub("_", ref).strip("._")[:48] or "image"
                att_dir = tobi_home() / "sessions" / st.thread_id / "attachments"
                att_dir.mkdir(parents=True, exist_ok=True)
                dest = att_dir / f"{safe_stem}_{len(image_blocks) + 1}.{ext}"
                dest.write_bytes(raw_bytes)

                raw_meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
                preview = raw_meta.get("preview_data_url")
                summary_meta: dict[str, Any] = {
                    "mime_type": mime,
                    "size_bytes": len(raw_bytes),
                    "path": str(dest),
                }
                if (
                    isinstance(preview, str)
                    and preview.startswith("data:image/")
                    and len(preview) <= _MAX_PREVIEW_DATA_URL_CHARS
                ):
                    summary_meta["preview_data_url"] = preview

                summaries.append(
                    {
                        "kind": "image",
                        "ref": ref,
                        "label": label,
                        "truncated": False,
                        "metadata": summary_meta,
                    }
                )
                image_blocks.append(
                    {
                        "type": "image",
                        "mime_type": mime,
                        "base64": clean_b64,
                        "label": label,
                        "path": str(dest),
                    }
                )
                continue

            raw_meta_obj = item.get("metadata")
            if kind == "file" and isinstance(raw_meta_obj, dict) and raw_meta_obj.get("upload_b64"):
                if uploaded_count >= _MAX_UPLOAD_FILES_PER_TURN:
                    raise invalid_params(
                        f"at most {_MAX_UPLOAD_FILES_PER_TURN} uploaded file attachments allowed per turn"
                    )
                uploaded_count += 1
                mime, raw_bytes = _parse_uploaded_file_attachment(item)
                raw_name = Path(ref).name or "file"
                stem_raw, dot, ext_raw = raw_name.rpartition(".")
                if not dot:
                    stem_raw, ext_raw = raw_name, ""
                safe_stem = _SAFE_IMG_REF_RE.sub("_", stem_raw).strip("._")[:48] or "file"
                safe_ext = _SAFE_IMG_REF_RE.sub("", ext_raw)[:16]
                ext_suffix = f".{safe_ext}" if safe_ext else ""
                att_dir = tobi_home() / "sessions" / st.thread_id / "attachments"
                att_dir.mkdir(parents=True, exist_ok=True)
                dest = att_dir / f"{safe_stem}{ext_suffix}"
                if dest.exists():
                    suffix_idx = uploaded_count
                    while True:
                        candidate = att_dir / f"{safe_stem}_{suffix_idx}{ext_suffix}"
                        if not candidate.exists():
                            dest = candidate
                            break
                        suffix_idx += 1
                dest.write_bytes(raw_bytes)

                inlined_text: str | None = None
                if len(raw_bytes) <= _INLINE_UPLOAD_TEXT_BYTES and b"\x00" not in raw_bytes:
                    try:
                        inlined_text = raw_bytes.decode("utf-8")
                    except UnicodeDecodeError:
                        inlined_text = None

                if inlined_text is not None:
                    res_mode = "inline"
                    content = f"Staged path: {dest}\n\n{inlined_text}"
                    if len(content) > max_att_chars:
                        content = content[:max_att_chars]
                        truncated = True
                    else:
                        truncated = False
                else:
                    res_mode = "pointer"
                    content = (
                        f"Uploaded file: {label} ({mime}, {len(raw_bytes)} bytes)\n"
                        f"Staged path: {dest}\n"
                        "Inspect this staged file on demand with read_file or shell tools."
                    )
                    truncated = False

                up_meta: dict[str, Any] = {
                    "mime_type": mime,
                    "size_bytes": len(raw_bytes),
                    "path": str(dest),
                    "uploaded": True,
                    "resolution_mode": res_mode,
                }
                if isinstance(raw_meta_obj.get("source_path"), str) and raw_meta_obj["source_path"]:
                    up_meta["source_path"] = raw_meta_obj["source_path"]

                summaries.append(
                    {
                        "kind": "file",
                        "ref": ref,
                        "label": label,
                        "truncated": truncated,
                        "metadata": up_meta,
                    }
                )
                up_attrs = [
                    'kind="file"',
                    f"ref={quoteattr(ref)}",
                    f"label={quoteattr(label)}",
                    f"mode={quoteattr(res_mode)}",
                ]
                blocks.append(f"<attachment {' '.join(up_attrs)}>\n{content}\n</attachment>")
                continue

            raw_content = item.get("content")
            truncated = bool(item.get("truncated", False))
            metadata = dict(item.get("metadata") or {})
            if raw_content is None:
                resolved = await self._rpc_mention_resolve(
                    {
                        "kind": kind,
                        "ref": ref,
                        "plugin_id": plugin_id,
                        "prefix": prefix,
                        "thread_id": st.thread_id,
                        "workspace_root": st.workspace_root,
                    }
                )
                label = str(resolved.get("label") or label)
                content = str(resolved.get("content") or "")
                truncated = bool(resolved.get("truncated", False))
                metadata = dict(resolved.get("metadata") or metadata)
            else:
                content = str(raw_content)
                if len(content) > max_att_chars:
                    content = content[:max_att_chars]
                    truncated = True

            summary: dict[str, Any] = {
                "kind": kind,
                "ref": ref,
                "label": label,
                "truncated": truncated,
            }
            if plugin_id:
                summary["plugin_id"] = str(plugin_id)
            if prefix:
                summary["prefix"] = str(prefix)
            if metadata:
                summary["metadata"] = metadata
            summaries.append(summary)

            attrs = [
                f"kind={quoteattr(kind)}",
                f"ref={quoteattr(ref)}",
                f"label={quoteattr(label)}",
            ]
            res_mode = metadata.get("resolution_mode") if isinstance(metadata, dict) else None
            if res_mode in ("inline", "pointer"):
                attrs.append(f"mode={quoteattr(str(res_mode))}")
            if plugin_id:
                attrs.append(f"plugin_id={quoteattr(str(plugin_id))}")
            if prefix:
                attrs.append(f"prefix={quoteattr(str(prefix))}")
            blocks.append(f"<attachment {' '.join(attrs)}>\n{content}\n</attachment>")

        att_block = (
            "<attached_context>\n" + "\n".join(blocks) + "\n</attached_context>" if blocks else ""
        )
        return summaries, att_block, image_blocks

    # =====================================================================
    # The turn execution loop (structural; pluggable agent_runner)
    # =====================================================================
    async def _run_turn(
        self,
        st: ThreadState,
        turn_id: str,
        prompt: str,
        step: int,
        *,
        llm_prompt: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        image_blocks: list[dict[str, Any]] | None = None,
    ) -> None:
        effective_prompt = llm_prompt if llm_prompt is not None else prompt
        done_payload: dict[str, Any] = {"turn_id": turn_id, "step": step, "prompt": prompt}
        if attachments:
            done_payload["attachments"] = attachments
        turn_final_status = "completed"
        turn_final_error: str | None = None
        try:
            if self.agent_runner is None:
                from ..runtime import AgentLoop

                resolved = await self.resolve_provider_and_transport(
                    model=st.model,
                    protocol=st.provider_protocol,
                    provider=st.provider,
                    workspace_root=st.workspace_root,
                    thread_id=st.thread_id,
                    cache_key=st.thread_id,
                )
                if resolved is not None:
                    cfg, transport = resolved
                    loop = AgentLoop(kernel=self, transport=transport, model=cfg.model)
                    await loop.run_turn(
                        st,
                        turn_id,
                        effective_prompt,
                        step,
                        image_blocks=image_blocks,
                    )
                    self.store.finish_turn(turn_id, "completed", self.store.head_seq(st.thread_id))
                    self._emit(st.thread_id, "turn.completed", done_payload)
                    self._emit_global("thread.updated", {"thread_id": st.thread_id})
                    return
            t0 = time.perf_counter()
            items = await self._produce_turn_items(st, turn_id, effective_prompt)
            elapsed_s = max(time.perf_counter() - t0, 0.001)
            await self._apply_items(st, turn_id, items, step, effective_prompt, elapsed_s=elapsed_s)
            self.store.finish_turn(turn_id, "completed", self.store.head_seq(st.thread_id))
            self._emit(st.thread_id, "turn.completed", done_payload)
            self._emit_global("thread.updated", {"thread_id": st.thread_id})
        except asyncio.CancelledError:
            turn_final_status = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001
            turn_final_status = "failed"
            turn_final_error = f"{type(exc).__name__}: {exc}"
            self.store.finish_turn(turn_id, "failed")
            self._emit(
                st.thread_id,
                "error",
                {
                    "turn_id": turn_id,
                    "kind": "error",
                    "status": "completed",
                    "error": {"type": type(exc).__name__, "message": str(exc)},
                },
            )
            self._emit_global("thread.updated", {"thread_id": st.thread_id})
        finally:
            if st.active_turn_id == turn_id:
                st.active_turn_id = None
            if st.active_task is asyncio.current_task():
                st.active_task = None
            if st.subagent_run_id and hasattr(self, "subagent_manager"):
                self.subagent_manager.on_child_turn_finished(
                    st, turn_id, status=turn_final_status, error=turn_final_error
                )
            elif turn_final_status == "completed" and st.pending_subagent_notices:
                self._schedule_subagent_wakeup(st.thread_id)

    async def _produce_turn_items(
        self, st: ThreadState, turn_id: str, prompt: str
    ) -> dict[str, Any]:
        """Produce the turn's Items.

        A custom ``agent_runner`` (registered by the CLI/ACP layer or tests) may
        supply the structured turn. Its contract::

            result = await agent_runner(thread=st, turn_id=..., prompt=...,
                                        rendered=..., tools=registry.schema())
            -> {"assistant_text": str,
                "tool_calls": [{"name","args","result":{ok,output,error,exit_code,...}}],
                "usage": {...}, "fold_plan": optional}

        Without a runner, a deterministic no-LLM fallback echoes the prompt as an
        assistant message, exercising the full event/cost/telemetry pipeline.
        """
        registry: ToolRegistry = st.registry
        rendered = st.engine.render()
        # llm/before-request waterfall: plugins may annotate/transform the frozen
        # message prefix (e.g. provider cache_control breakpoints) before dispatch.
        request = {"messages": rendered, "tools": registry.schema(), "thread_id": st.thread_id}
        request = await self.hook_registry.run("llm/before-request", request)
        rendered = request.get("messages", rendered)
        if self.agent_runner is not None:
            result = await self.agent_runner(
                thread=st,
                turn_id=turn_id,
                prompt=prompt,
                rendered=rendered,
                tools=registry.schema(),
                registry=registry,
                kernel=self,
            )
            if asyncio.iscoroutine(result):
                result = await result
            result = result or {}
            # llm/after-response waterfall: observation/mutation of the raw
            # provider response before items/telemetry are derived from it.
            result = await self.hook_registry.run("llm/after-response", result)
            return result
        # Fallback: echo assistant text.
        return {
            "assistant_text": f"Echo: {prompt}",
            "tool_calls": [],
            "usage": {
                "prompt_tokens": max(1, len(prompt) // 4),
                "cached_tokens": 0,
                "uncached_tokens": max(1, len(prompt) // 4),
                "cache_write_tokens": 0,
                "completion_tokens": max(1, len(prompt) // 8),
            },
        }

    async def _apply_items(
        self,
        st: ThreadState,
        turn_id: str,
        result: dict[str, Any],
        step: int,
        prompt: str,
        *,
        elapsed_s: float | None = None,
    ) -> None:
        tool_metas: list[TurnMeta] = []
        assistant_text = result.get("assistant_text", "")
        file_paths: list[str] = []

        # 1. assistant_message item (started -> delta -> completed)
        item_id = _uid("itm")
        self._emit(
            st.thread_id,
            "item.started",
            {"turn_id": turn_id, "item_id": item_id, "kind": "assistant_message"},
        )
        if assistant_text:
            self._emit(
                st.thread_id,
                "item.delta",
                {
                    "turn_id": turn_id,
                    "item_id": item_id,
                    "kind": "assistant_message",
                    "delta": {"text": assistant_text},
                },
            )
        self._emit(
            st.thread_id,
            "item.completed",
            {
                "turn_id": turn_id,
                "item_id": item_id,
                "kind": "assistant_message",
                "status": "completed",
                "text": assistant_text,
            },
        )

        # 2. tool_call items (structural TurnMeta from execution)
        for tc in result.get("tool_calls", []):
            name = tc.get("name", "?")
            args = tc.get("args", {}) or {}
            tcid = _uid("itm")
            self._emit(
                st.thread_id,
                "item.started",
                {
                    "turn_id": turn_id,
                    "item_id": tcid,
                    "kind": "tool_call",
                    "status": "running",
                    "tool_name": name,
                    "args": args,
                },
            )
            res = tc.get("result")
            if res is None:
                res = await self._execute_tool(st, turn_id, name, args)
                res = res.to_dict()
            self._emit(
                st.thread_id,
                "item.completed",
                {
                    "turn_id": turn_id,
                    "item_id": tcid,
                    "kind": "tool_call",
                    "status": "completed",
                    "tool_name": name,
                    "args": args,
                    "result": res,
                },
            )
            ok = bool(res.get("ok", res.get("exit_code", 0) == 0))
            exit_code = int(res.get("exit_code", 0) or 0)
            fpaths = list(res.get("file_paths") or [])
            file_paths.extend(fpaths)
            meta = TurnMeta(
                step=step + len(tool_metas) + 1,
                tool_indices=[len(tool_metas)],
                commands=[json.dumps(args)[:200]],
                returncodes=[exit_code],
                raw_chars=len(str(res.get("output", ""))),
                has_error=not ok,
                is_edit=bool(res.get("is_edit")),
                file_paths=fpaths,
                tool_name=name,
                ok=ok,
            )
            tool_metas.append(meta)
            raw = str(res.get("output", ""))
            self.archive.archive_step(st.thread_id, meta, raw)

        # 3. Feed the ContextEngine + fold decisions
        base_step = step
        if not tool_metas:
            tool_metas.append(
                TurnMeta(
                    step=base_step,
                    raw_chars=len(assistant_text),
                    tool_name=None,
                    ok=True,
                )
            )
        for meta in tool_metas:
            st.engine.append_turn({"messages": [{"role": "user", "content": prompt}]}, meta)
        plan = st.engine.on_turn(tool_metas[-1])
        if plan is not None and plan.action != "HOLD":
            for sid in plan.segments:
                seg = next((s for s in st.engine.segments() if s.id == sid), None)
                if seg is None:
                    continue
                self._emit(
                    st.thread_id,
                    "item.completed",
                    {
                        "turn_id": turn_id,
                        "item_id": _uid("itm_fold"),
                        "kind": "folded_segment",
                        "status": "completed",
                        "segment": self._segment_dict(st, seg),
                    },
                )

        # 4. Telemetry (honest pricing)
        usage = TokenUsage(
            **{
                k: int(result.get("usage", {}).get(k, 0))
                for k in (
                    "prompt_tokens",
                    "cached_tokens",
                    "uncached_tokens",
                    "cache_write_tokens",
                    "completion_tokens",
                )
            }
        )
        output_tps = (
            round(usage.completion_tokens / max(elapsed_s, 0.001), 1)
            if elapsed_s is not None and usage.completion_tokens > 0
            else None
        )
        generation_ms = max(1, round(elapsed_s * 1000)) if elapsed_s is not None else None
        tel = self._build_telemetry(
            st,
            usage,
            record_llm_call=True,
            output_tps=output_tps,
            generation_ms=generation_ms,
        )
        self._emit(
            st.thread_id,
            "item.completed",
            {
                "turn_id": turn_id,
                "item_id": _uid("itm_tel"),
                "kind": "telemetry",
                "status": "completed",
                "telemetry": tel,
            },
        )
        self.store.update_thread(st.thread_id, horizon_step=st.engine.horizon_step)

    async def _execute_tool(
        self,
        st: ThreadState,
        turn_id: str,
        name: str,
        args: dict[str, Any],
    ) -> Any:
        if getattr(st, "plan_mode", False):
            plan_ok, plan_reason = self._plan_mode_allows_tool(name, args)
            if not plan_ok:
                from ..tools.core import ToolResult

                return ToolResult(
                    ok=False,
                    output=f"[Security / Plan Mode Blocked] {plan_reason}",
                    error=plan_reason,
                    exit_code=126,
                    tool_name=name,
                )
        # Sandbox hard-block gate — short-circuit before prompting the user so we
        # never show an approval modal for a command/mutation the sandbox will
        # hard-block anyway (eliminates approval/sandbox split-brain).
        sbx_blocked, sbx_reason = self._sandbox_blocks_tool(st, name, args)
        if sbx_blocked:
            from ..tools.core import ToolResult

            return ToolResult(
                ok=False,
                output=(
                    f"[Security / Sandbox Blocked] `{name}` blocked by sandbox policy "
                    f"({st.sandbox_policy}): {sbx_reason}. Do NOT retry the same blocked "
                    "action; adjust your approach or ask the user to relax the sandbox policy."
                ),
                error=sbx_reason,
                exit_code=126,
                tool_name=name,
            )
        # Agent Plugins 1.1 PreToolUse hook gate (runs after hard security blocks,
        # before discretionary user approval).
        hook_allow = False
        hook_runner = getattr(self, "agent_hook_runner", None)
        if hook_runner is not None and hook_runner.has_handlers("PreToolUse"):
            spec_getter = getattr(st.registry, "get", None)
            tool_spec = spec_getter(name) if callable(spec_getter) else None
            tool_source = str(getattr(tool_spec, "source", "") or "")
            tool_use_id = str(getattr(st, "_active_tool_use_id", "") or f"{turn_id}:{name}")
            hook_dec = await hook_runner.run_pre_tool_use(
                session_id=st.thread_id,
                cwd=st.workspace_root,
                tool_use_id=tool_use_id,
                tool_name=name,
                tool_input=dict(args or {}),
                tool_source=tool_source,
            )
            if hook_dec.decision == "deny":
                from ..tools.core import ToolResult

                deny_reason = hook_dec.reason or "blocked by plugin hook"
                return ToolResult(
                    ok=False,
                    output=f"[Plugin Hook Blocked] `{name}` denied: {deny_reason}",
                    error=deny_reason,
                    exit_code=126,
                    tool_name=name,
                )
            if hook_dec.decision == "allow":
                hook_allow = True
        # Approval gate (approval_policy aware) — structural decision.
        need_approval, reason = self._needs_approval(st, name, args)
        if need_approval and not hook_allow:
            decision = await self._request_approval(st, turn_id, name, args, reason)
            if decision == "deny":
                from ..tools.core import ToolResult

                reason_hint = reason or "approval required"
                return ToolResult(
                    ok=False,
                    output=(
                        f"[Security / Approval Denied] The user denied executing `{name}` "
                        f"(reason: {reason_hint}). Do NOT repeat the exact same denied action; "
                        "choose another approach or ask the user how to proceed."
                    ),
                    error="denied by user",
                    exit_code=126,
                    tool_name=name,
                )
            if decision == "allow_thread":
                self._record_thread_allow(st, name, args)
        return await st.registry.dispatch(name, args, thread=st, turn=turn_id)

    @staticmethod
    def _assess_shell_command(st: ThreadState, cmd: str) -> Any:
        os_enforced = False
        sandbox_status_fn = getattr(st.sandbox, "sandbox_status", None)
        if callable(sandbox_status_fn):
            os_enforced = bool(getattr(sandbox_status_fn(), "enforced", False))
        return classify_command_risk(
            cmd,
            policy=st.sandbox_policy,
            workspace_root=st.workspace_root,
            os_enforced=os_enforced,
        )

    def _sandbox_blocks_tool(
        self, st: ThreadState, name: str, args: dict[str, Any]
    ) -> tuple[bool, str]:
        """Return ``(True, reason)`` when the tool call is hard-blocked by sandbox/deny rules."""
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            assessment = self._assess_shell_command(st, cmd)
            if assessment.blocked_in_sandbox or assessment.permission_override == "deny":
                return True, assessment.reason or "command blocked by sandbox policy"
            allowed, reason = st.sandbox.command_allowed(cmd)
            if not allowed:
                return True, reason or "command blocked by sandbox policy"
            sess = getattr(st, "sandbox_session", None)
            if sess is not None and sess is not st.sandbox:
                sess_allowed_fn = getattr(sess, "command_allowed", None)
                if callable(sess_allowed_fn):
                    s_allowed, s_reason = sess_allowed_fn(cmd)
                    if not s_allowed:
                        return True, s_reason or "command blocked by sandbox session"
            return False, ""
        if name == "apply_patch" and st.sandbox_policy == "read-only":
            return True, "read-only sandbox blocks apply_patch"
        if name == "memory":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("write", "delete") and st.sandbox_policy == "read-only":
                return True, f"read-only sandbox blocks memory(action={act!r})"
        return False, ""

    def _record_thread_allow(self, st: ThreadState, name: str, args: dict[str, Any]) -> None:
        """Record a thread-scoped allowance without opening arbitrary shell bypasses."""
        if normalize_approval_policy(st.approval_policy) == "always-ask":
            return
        if name != "shell":
            st.allow_thread_tools.add(name)
            return
        cmd = str((args or {}).get("command") or "")
        assessment = self._assess_shell_command(st, cmd)
        prefix_tokens = extract_command_prefix(cmd)
        if (
            prefix_tokens
            and not assessment.blocked_in_sandbox
            and not assessment.has_structural_invariant
            and assessment.permission_override not in ("deny", "ask")
            and assessment.category not in _UNSAFE_THREAD_ALLOW_CATEGORIES
        ):
            st.allow_thread_tools.add(f"shell:{' '.join(prefix_tokens)}")

    @staticmethod
    def _matches_thread_shell_allow(st: ThreadState, cmd: str) -> bool:
        """Match a single safe/mutating shell command against thread-scoped shell prefixes."""
        for entry in st.allow_thread_tools:
            if entry.startswith("shell:"):
                prefix_str = entry[len("shell:") :].strip()
                if prefix_str and command_matches_prefix(cmd, prefix_str.split()):
                    return True
        return False

    @staticmethod
    def _plan_mode_allows_tool(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name == "apply_patch":
            return (
                False,
                "Plan Mode is active (read-only): `apply_patch` is blocked until you submit a plan "
                "via `exit_plan_mode` and the user approves it.",
            )
        if name == "memory":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("write", "delete"):
                return (
                    False,
                    f"Plan Mode is active (read-only): `memory(action={act!r})` is blocked until "
                    "you submit a plan via `exit_plan_mode` and the user approves it.",
                )
            return True, ""
        if name == "subagent":
            act = str((args or {}).get("action") or "").strip().lower()
            prof = str((args or {}).get("profile") or "explore").strip().lower()
            if act == "spawn" and prof not in ("explore",):
                return (
                    False,
                    f"Plan Mode is active (read-only): subagent profile {prof!r} is blocked; "
                    "use profile='explore' for read-only research or exit_plan_mode first.",
                )
            return True, ""
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            assessment = classify_command_risk(
                cmd,
                policy="workspace-write",
                workspace_root=None,
                os_enforced=False,
                permissions_config=PermissionsConfig(),
            )
            if assessment.blocked_in_plan_mode:
                return (
                    False,
                    f"Plan Mode is active (read-only): {assessment.reason} "
                    "(blocked until the plan is approved via `exit_plan_mode`).",
                )
        return True, ""

    def _needs_approval(self, st: ThreadState, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        policy = normalize_approval_policy(st.approval_policy)
        if policy == "never":
            return False, ""
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            assessment = self._assess_shell_command(st, cmd)
            # Enforce sandbox blocks & explicit [permissions] deny/ask before saved
            # allow_prefix rules or thread-scoped allowances so allowlists never
            # bypass read-only or policy gates.
            if assessment.blocked_in_sandbox:
                return True, assessment.reason
            if assessment.permission_override in ("deny", "ask"):
                return True, assessment.reason
            allowed, reason = st.sandbox.command_allowed(cmd)
            if not allowed:
                return True, reason
            if assessment.permission_override == "allow":
                return False, ""
            if hasattr(self, "approval_rules") and self.approval_rules.matches(
                name, args, workspace_root=st.workspace_root
            ):
                return False, ""
            if policy == "always-ask":
                return True, "always-ask policy requires approval for every tool"
            if (
                not assessment.has_structural_invariant
                and assessment.category not in _UNSAFE_THREAD_ALLOW_CATEGORIES
                and self._matches_thread_shell_allow(st, cmd)
            ):
                return False, ""
            if assessment.requires_approval:
                return True, assessment.reason
            return False, ""
        if policy != "always-ask" and name in st.allow_thread_tools:
            return False, ""
        if hasattr(self, "approval_rules") and self.approval_rules.matches(
            name, args, workspace_root=st.workspace_root
        ):
            return False, ""
        if policy == "always-ask":
            return True, "always-ask policy requires approval for every tool"
        # Under on-request, gate read-only edits and persistent memory mutations.
        if name in {"apply_patch"} and st.sandbox_policy == "read-only":
            return True, "read-only sandbox blocks edits"
        if name == "memory":
            act = str((args or {}).get("action") or "").strip().lower()
            if act in ("write", "delete"):
                if st.sandbox_policy == "read-only":
                    return True, f"read-only sandbox blocks memory(action={act!r})"
                return True, f"memory(action={act!r}) mutates persistent memory files"
        return False, ""

    @staticmethod
    def _format_approval_preview(args: dict[str, Any] | Any) -> str:
        if isinstance(args, dict):
            cmd = args.get("command")
            if isinstance(cmd, str) and cmd.strip():
                return " ".join(cmd.strip().splitlines())[:300]
            for key in ("path", "file_path", "target", "url"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()[:300]
            pairs: list[str] = []
            for k, v in args.items():
                vs = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                pairs.append(f"{k}={vs}")
            if pairs:
                return " ".join(pairs)[:240]
            return ""
        return str(args)[:240]

    async def _request_approval(
        self, st: ThreadState, turn_id: str, name: str, args: dict[str, Any], reason: str
    ) -> str:
        preview = self._format_approval_preview(args)
        llm_fields: dict[str, Any] = {}
        if (
            getattr(st, "llm_auto_approve", False)
            and normalize_approval_policy(st.approval_policy) == "on-request"
        ):
            from .llm_approver import evaluate_llm_approval

            verdict = await evaluate_llm_approval(
                st,
                name=name,
                args=args,
                reason=reason,
                command_preview=preview,
                approver_override=getattr(self, "_llm_approver_override", None),
                kernel=self,
            )
            if verdict is not None:
                if verdict.decision == "allow":
                    self._emit(
                        st.thread_id,
                        "approval.auto_approved",
                        {
                            "thread_id": st.thread_id,
                            "turn_id": turn_id,
                            "step": st.turn_index,
                            "tool_name": name,
                            "command_preview": preview,
                            "llm_summary": verdict.summary,
                            "llm_risk_reason": verdict.risk_reason,
                            "llm_model": verdict.model,
                        },
                    )
                    return "allow_once"
                llm_fields = {
                    "llm_verdict": verdict.decision,
                    "llm_summary": verdict.summary,
                    "llm_risk_reason": verdict.risk_reason,
                    "llm_model": verdict.model,
                }

        approval_id = _uid("apr")
        suggested_prefix: str | None = None
        if name == "shell":
            cmd = str((args or {}).get("command") or "")
            allowed_sbx, _ = st.sandbox.command_allowed(cmd)
            if allowed_sbx:
                prefix_tokens = extract_command_prefix(cmd)
                if prefix_tokens:
                    suggested_prefix = " ".join(prefix_tokens)
        approval = self.store.create_approval(
            {
                "approval_id": approval_id,
                "thread_id": st.thread_id,
                "turn_id": turn_id,
                "step": st.turn_index,
                "tool_name": name,
                "reason": reason,
                "command_preview": preview,
                "suggested_prefix": suggested_prefix,
                "affected_paths": [],
                **llm_fields,
                "created_at": _iso_now(),
            }
        )
        self._emit(
            st.thread_id,
            "approval.requested",
            {"approval": approval, "thread_id": st.thread_id},
        )
        if st.parent_thread_id:
            if hasattr(self, "subagent_manager"):
                self.subagent_manager.sync_pending_approvals(st.thread_id)
            self._emit_global(
                "approval.updated",
                {
                    "thread_id": st.thread_id,
                    "parent_thread_id": st.parent_thread_id,
                    "approval_id": approval_id,
                    "status": "pending",
                },
            )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        st.pending_decisions[approval_id] = fut
        try:
            if st.run_id and self.automations is not None:

                async def _wait_for_decision() -> str:
                    return await fut

                decision = await self.automations.handle_unattended_approval(
                    st.run_id, _wait_for_decision
                )
            else:
                decision = await fut
        finally:
            st.pending_decisions.pop(approval_id, None)
            if st.parent_thread_id and hasattr(self, "subagent_manager"):
                self.subagent_manager.sync_pending_approvals(st.thread_id)
        return decision

    # =====================================================================
    # approval.resolve (first-writer-wins CAS)
    # =====================================================================
    async def _rpc_approval_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        thread_id = params["thread_id"]
        st = self._require_thread(thread_id)
        approval_id = params["approval_id"]
        decision = params.get("decision", "deny")
        if decision not in ("allow_once", "allow_thread", "allow_prefix", "deny"):
            from ..errors import invalid_params

            raise invalid_params(f"invalid decision: {decision}")

        ap = self.store.get_approval(approval_id)
        if ap is None:
            from ..errors import invalid_params

            raise invalid_params(f"unknown approval_id: {approval_id}")
        if ap.get("thread_id") != thread_id:
            from ..errors import invalid_params

            raise invalid_params(f"approval {approval_id} does not belong to thread {thread_id}")

        rule_tokens: list[str] | None = None
        rule_tool = "shell"
        if decision == "allow_prefix":
            from ..errors import invalid_params

            rule_tool = str(ap.get("tool_name") or "shell")
            if rule_tool != "shell":
                raise invalid_params("allow_prefix is only supported for shell commands")
            raw_prefix = params.get("prefix") or ap.get("suggested_prefix")
            if isinstance(raw_prefix, list):
                raw_cmd = " ".join(str(x) for x in raw_prefix)
            else:
                raw_cmd = str(raw_prefix or "")
            rule_tokens = extract_command_prefix(raw_cmd)
            if not rule_tokens:
                raise invalid_params("no safe command prefix available for allow_prefix")

        cas = self.store.resolve_approval(approval_id, decision, params.get("client_id"))
        created_rule: dict[str, Any] | None = None
        if cas["accepted"]:
            resolved_payload: dict[str, Any] = {
                "approval_id": approval_id,
                "thread_id": thread_id,
                "decision": decision,
                "resolved_by_client_id": params.get("client_id"),
            }
            if decision == "allow_prefix" and rule_tokens:
                created_rule = self.approval_rules.add_rule(
                    rule_tool, rule_tokens, workspace_root=st.workspace_root
                )
                resolved_payload["prefix"] = created_rule["prefix_display"]
                resolved_payload["rule_id"] = created_rule["rule_id"]
                cas = {
                    **cas,
                    "prefix": created_rule["prefix_display"],
                    "rule_id": created_rule["rule_id"],
                }
            self._emit(thread_id, "approval.resolved", resolved_payload)
            if st.parent_thread_id:
                if hasattr(self, "subagent_manager"):
                    self.subagent_manager.sync_pending_approvals(thread_id)
                self._emit_global(
                    "approval.updated",
                    {
                        "thread_id": thread_id,
                        "parent_thread_id": st.parent_thread_id,
                        "approval_id": approval_id,
                        "status": "resolved",
                        "decision": decision,
                    },
                )
            fut = st.pending_decisions.get(approval_id)
            if fut and not fut.done():
                fut.set_result(decision)
        return cas

    async def _rpc_approval_rules_list(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = params.get("workspace_root")
        return {"rules": self.approval_rules.list_rules(workspace_root=ws)}

    async def _rpc_approval_rules_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        rule_id = str(params.get("rule_id") or "").strip()
        if not rule_id:
            from ..errors import invalid_params

            raise invalid_params("rule_id is required")
        return {"deleted": self.approval_rules.delete_rule(rule_id)}

    async def _rpc_approval_rules_clear(self, params: dict[str, Any]) -> dict[str, Any]:
        ws = params.get("workspace_root")
        return {"cleared": self.approval_rules.clear_rules(workspace_root=ws)}

    # =====================================================================
    # Plan Mode lifecycle (enter / update / exit + user plan.resolve)
    # =====================================================================
    async def _plan_enter(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        reason: str,
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        was_active = bool(st.plan_mode)
        st.plan_mode = True
        st.goal_mode = False
        if st.thread_id in self.threads:
            self.store.update_thread(st.thread_id, plan_mode=True, goal_mode=False)
            self._emit(
                st.thread_id,
                "thread.configured",
                {
                    "thread_id": st.thread_id,
                    "settings": {"plan_mode": True, "goal_mode": False},
                },
            )
            self._emit(
                st.thread_id,
                "plan.mode_changed",
                {
                    "thread_id": st.thread_id,
                    "turn_id": turn_id,
                    "plan_mode": True,
                    "reason": reason,
                    "source": "model",
                },
            )
        return {
            "ok": True,
            "plan_mode": True,
            "already_active": was_active,
            "reason": reason,
            "instructions": (
                "Plan Mode is now ACTIVE (read-only). Inspect files safely, optionally track steps "
                "with `update_plan`, and submit your final Markdown plan with `exit_plan_mode` for user approval."
            ),
        }

    async def _plan_update(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        goal: str,
        steps: list[dict[str, Any]],
    ) -> dict[str, Any]:
        st = thread if thread is not None else self._require_thread(thread_id)
        norm_steps: list[dict[str, Any]] = []
        warnings: list[str] = []
        for idx, raw in enumerate(steps or [], 1):
            if not isinstance(raw, dict):
                continue
            raw_status = str(raw.get("status") or "pending").strip().lower()
            status = _PLAN_STATUS_ALIASES.get(raw_status)
            if status is None:
                status = "pending"
                warnings.append(
                    f"Step {idx} status {raw.get('status')!r} is not in "
                    "['pending', 'in_progress', 'done', 'abandoned']; defaulted to 'pending'."
                )
            item: dict[str, Any] = {
                "index": idx,
                "title": str(raw.get("title") or f"Step {idx}"),
                "status": status,
            }
            if raw.get("detail"):
                item["detail"] = str(raw["detail"])
            norm_steps.append(item)
        if goal:
            st.plan_goal = goal
        st.plan_steps = norm_steps
        if st.thread_id in self.threads:
            self._emit(
                st.thread_id,
                "plan.updated",
                {
                    "thread_id": st.thread_id,
                    "turn_id": turn_id,
                    "goal": st.plan_goal,
                    "steps": norm_steps,
                },
            )
        out: dict[str, Any] = {"ok": True, "goal": st.plan_goal, "steps": norm_steps}
        if warnings:
            out["warnings"] = warnings
        return out

    async def _plan_exit(
        self,
        *,
        thread: ThreadState | None,
        thread_id: str,
        turn_id: str,
        title: str,
        plan: str,
        summary: str = "",
    ) -> dict[str, Any]:
        from ..paths import tobi_home

        st = thread if thread is not None else self._require_thread(thread_id)
        plan_dir = tobi_home() / "sessions" / st.thread_id
        plan_dir.mkdir(parents=True, exist_ok=True)
        plan_path = plan_dir / "plan.md"
        header = f"# {title}\n\n" if title and not plan.lstrip().startswith("# ") else ""
        plan_path.write_text(f"{header}{plan.rstrip()}\n", encoding="utf-8")
        st.plan_file_path = str(plan_path)

        # If thread is running unattended (e.g. automation or headless subagent without UI),
        # fall back to auto-approve unless user interactive session is attached.
        if (
            getattr(st, "non_interactive", False)
            or st.run_id
            or st.subagent_run_id
            or st.thread_id not in self.threads
        ):
            st.plan_mode = False
            if st.thread_id in self.threads:
                self.store.update_thread(st.thread_id, plan_mode=False)
            return {
                "ok": True,
                "decision": "approve",
                "plan_mode": False,
                "plan_file": str(plan_path),
                "message": "Plan saved and approved. Plan Mode is now OFF.",
            }

        approval_id = _uid("plan")
        payload: dict[str, Any] = {
            "approval_id": approval_id,
            "thread_id": st.thread_id,
            "turn_id": turn_id,
            "title": title or "Implementation Plan",
            "summary": summary,
            "plan": plan,
            "plan_file": str(plan_path),
            "created_at": _iso_now(),
        }
        st.pending_plan_approval = payload
        self._emit(
            st.thread_id,
            "plan.approval_requested",
            {"thread_id": st.thread_id, "plan_approval": payload},
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        st.pending_plan_futures[approval_id] = fut
        try:
            res = await fut
        finally:
            st.pending_plan_futures.pop(approval_id, None)
            if (
                st.pending_plan_approval
                and st.pending_plan_approval.get("approval_id") == approval_id
            ):
                st.pending_plan_approval = None

        decision = str(res.get("decision") or "reject")
        feedback = str(res.get("feedback") or "").strip()
        if decision == "approve":
            st.plan_mode = False
            self.store.update_thread(st.thread_id, plan_mode=False)
            self._emit(
                st.thread_id,
                "thread.configured",
                {"thread_id": st.thread_id, "settings": {"plan_mode": False}},
            )
            return {
                "ok": True,
                "decision": "approve",
                "plan_mode": False,
                "plan_file": str(plan_path),
                "message": "Plan approved by user. Plan Mode is now OFF; proceed with implementation.",
            }
        if decision == "revise":
            mode_changed = (not st.plan_mode) or bool(st.goal_mode)
            st.plan_mode = True
            st.goal_mode = False
            if mode_changed and st.thread_id in self.threads:
                self.store.update_thread(st.thread_id, plan_mode=True, goal_mode=False)
                self._emit(
                    st.thread_id,
                    "thread.configured",
                    {
                        "thread_id": st.thread_id,
                        "settings": {"plan_mode": True, "goal_mode": False},
                    },
                )
            return {
                "ok": False,
                "decision": "revise",
                "plan_mode": True,
                "feedback": feedback,
                "plan_file": str(plan_path),
                "message": (
                    f"User requested revisions to the plan: {feedback or '(no feedback text)'}. "
                    "Remain in Plan Mode (read-only), update your plan, and call `exit_plan_mode` again."
                ),
            }
        st.plan_mode = False
        st.plan_steps = []
        st.plan_goal = ""
        self.store.update_thread(st.thread_id, plan_mode=False)
        self._emit(
            st.thread_id,
            "thread.configured",
            {"thread_id": st.thread_id, "settings": {"plan_mode": False}},
        )
        return {
            "ok": False,
            "decision": "reject",
            "plan_mode": False,
            "feedback": feedback,
            "plan_file": str(plan_path),
            "message": "User cancelled the plan. Plan Mode is now OFF. Do not edit files; ask the user how to proceed.",
        }

    async def _rpc_plan_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        from ..errors import invalid_params

        thread_id = str(params["thread_id"])
        st = self._require_thread(thread_id)
        approval_id = str(params["approval_id"])
        decision = str(params.get("decision") or "approve").strip().lower()
        if decision not in ("approve", "revise", "reject"):
            raise invalid_params(f"invalid plan decision: {decision!r}")
        feedback = str(params.get("feedback") or "").strip()

        fut = st.pending_plan_futures.get(approval_id)
        accepted = False
        if fut is not None and not fut.done():
            fut.set_result({"decision": decision, "feedback": feedback})
            accepted = True
        if st.pending_plan_approval and st.pending_plan_approval.get("approval_id") == approval_id:
            st.pending_plan_approval = None
        if accepted:
            self._emit(
                thread_id,
                "plan.approval_resolved",
                {
                    "thread_id": thread_id,
                    "approval_id": approval_id,
                    "decision": decision,
                    "feedback": feedback or None,
                },
            )
        return {"accepted": accepted, "approval_id": approval_id, "decision": decision}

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

    # =====================================================================
    # Builders
    # =====================================================================
    def _build_telemetry(
        self,
        st: ThreadState,
        usage: TokenUsage,
        *,
        record_llm_call: bool = False,
        output_tps: float | None = None,
        generation_ms: int | None = None,
        ttft_ms: int | None = None,
        use_engine_active: bool = False,
    ) -> dict[str, Any]:
        cost_model = st.cost_model
        now = time.time()
        # Only a real LLM turn refreshes the cache-TTL timer and accumulates
        # turn/session USD spend. Read-only snapshot callers (/cost, /context,
        # context.inspect) must NOT reset the TTL clock or double-count spend.
        if record_llm_call:
            cost_model.record_llm_call(now)
            turn_cost = cost_model.turn_cost(usage)
            cost_model.savings(usage)
            st.last_usage = usage
            st.last_turn_cost_usd = turn_cost
            st.last_output_tps = output_tps
            st.last_generation_ms = generation_ms
            st.last_ttft_ms = ttft_ms
            st.automation_total_tokens += usage.prompt_tokens + usage.completion_tokens
            st.automation_llm_turns += 1
            if st.run_id and self.automations is not None:
                viol_status, viol_reason = self.automations.check_run_guardrails(
                    st.run_id,
                    cost_usd=None
                    if cost_model.pricing_source == "estimated_ratio"
                    else cost_model.session_cost_usd,
                    pricing_source=cost_model.pricing_source,
                    total_tokens=st.automation_total_tokens,
                    turns_used=st.automation_llm_turns,
                )
                if viol_status is not None and st.automation_guardrail_status is None:
                    st.automation_guardrail_status = viol_status
                    st.automation_guardrail_reason = viol_reason
        else:
            if (
                usage.prompt_tokens == 0
                and usage.completion_tokens == 0
                and usage.cached_tokens == 0
            ):
                usage = st.last_usage
            turn_cost = (
                None
                if cost_model.pricing_source == "estimated_ratio"
                else (st.last_turn_cost_usd if st.last_turn_cost_usd is not None else 0.0)
            )
            if output_tps is None:
                output_tps = st.last_output_tps
            if generation_ms is None:
                generation_ms = st.last_generation_ms
            if ttft_ms is None:
                ttft_ms = st.last_ttft_ms
        rates = cost_model.rates()
        prompt = usage.prompt_tokens or 1
        kv = usage.cached_tokens / prompt if usage.prompt_tokens else 0.0
        est_active = (
            st.engine._active_tokens()
            if use_engine_active
            else (usage.prompt_tokens or st.engine._active_tokens())
        )
        cliff = cost_model.long_context_cliff(est_active)
        is_estimated = cost_model.pricing_source == "estimated_ratio"
        cost_dict = {
            "pricing_source": cost_model.pricing_source,
            "billing_mode": cost_model.billing_mode,
            "turn_cost_usd": None if is_estimated else turn_cost,
            "session_cost_usd": None if is_estimated else cost_model.session_cost_usd,
            "cache_saved_usd": None if is_estimated else cost_model.cache_saved_usd,
            "long_context_cliff": cliff.model_dump() if hasattr(cliff, "model_dump") else cliff,
        }
        ttl_dict = {
            "cache_ttl_s": rates.cache_ttl_s,
            "seconds_remaining": cost_model.seconds_remaining(now),
            "ttl_expired": cost_model.ttl_expired(now),
        }
        ct = st.engine.compaction_totals
        compaction_totals_dict = {
            "compaction_calls": int(ct.get("compaction_calls", 0)),
            "prompt_tokens": int(ct.get("prompt_tokens", 0)),
            "cached_tokens": int(ct.get("cached_tokens", 0)),
            "completion_tokens": int(ct.get("completion_tokens", 0)),
        }
        return {
            "source": "main",
            "model": st.model,
            "profile": st.profile_name,
            "prompt_tokens": usage.prompt_tokens,
            "cached_tokens": usage.cached_tokens,
            "uncached_tokens": usage.uncached_tokens,
            "cache_write_tokens": usage.cache_write_tokens,
            "output_tokens": usage.completion_tokens,
            "output_tps": output_tps,
            "generation_ms": generation_ms,
            "ttft_ms": ttft_ms,
            "kv_hit_rate": round(kv, 4),
            "horizon_step": st.engine.horizon_step,
            "est_active_tokens": est_active,
            "context_budget": st.engine.config.context_budget,
            "cost": cost_dict,
            "cache_ttl": ttl_dict,
            "compaction_totals": compaction_totals_dict,
        }

    def _segment_dict(self, st: ThreadState, seg: Any) -> dict[str, Any]:
        archive = getattr(self, "archive", None)
        archived_steps = [
            step
            for step in range(seg.start_step, seg.end_step + 1)
            if archive is not None and archive.has_step(st.thread_id, step)
        ]
        return {
            "segment_id": seg.id,
            "goal": seg.goal,
            "status": seg.status,
            "folded": bool(getattr(seg, "folded", False)),
            "summary": seg.summary,
            "start_step": seg.start_step,
            "end_step": seg.end_step,
            "archived_steps": archived_steps,
            "pinned": seg.pinned,
            "raw_tokens": seg.raw_tokens,
            "summary_tokens": seg.summary_tokens,
        }

    def _thread_snapshot(self, st: ThreadState) -> dict[str, Any]:
        subagent_meta = None
        if st.parent_thread_id and hasattr(self, "subagent_manager"):
            subagent_meta = self.subagent_manager.get_meta_for_child_thread(st.thread_id)
        return {
            "thread_id": st.thread_id,
            "parent_thread_id": st.parent_thread_id,
            "subagent_meta": subagent_meta,
            "workspace_root": st.workspace_root,
            "project_id": st.project_id,
            "additional_roots": list(st.additional_roots),
            "title": st.title,
            "provider": st.provider,
            "model": st.model,
            "provider_protocol": st.provider_protocol,
            "profile": st.profile_name,
            "billing_mode": st.billing_mode,
            "sandbox_backend": st.sandbox_backend,
            "sandbox_policy": st.sandbox_policy,
            "approval_policy": st.approval_policy,
            "frozen_toolset_digest": st.frozen_toolset_digest,
            "horizon_step": st.engine.horizon_step,
            "head_seq": self.store.head_seq(st.thread_id),
            "active_turn_id": st.active_turn_id,
            "pending_approvals": self.store.list_pending_approvals(st.thread_id),
            "plan_mode": st.plan_mode,
            "goal_mode": bool(getattr(st, "goal_mode", False)),
            "llm_auto_approve": bool(getattr(st, "llm_auto_approve", False)),
            "reasoning_effort": st.reasoning_effort,
            "plan_goal": st.plan_goal,
            "plan_steps": list(st.plan_steps),
            "pending_plan_approval": st.pending_plan_approval,
            "pending_question": st.pending_question,
        }

    def _meta_from_turn_row(self, t: dict[str, Any]) -> TurnMeta:
        return TurnMeta(step=int(t.get("seq_start", 0) or 0), raw_chars=len(t.get("prompt") or ""))

    def _require_thread(self, thread_id: str) -> ThreadState:
        st = self.threads.get(thread_id)
        if st is None:
            # Rehydrate from disk after a server restart so `tobi -c` / `tobi -r`
            # (and remote clients) can resume persisted threads.
            row = self.store.get_thread(thread_id)
            if row is None:
                raise thread_not_found(thread_id)
            st = self._rehydrate_thread(row)
            self.threads[thread_id] = st
        return st

    def _rehydrate_thread(self, row: dict[str, Any]) -> ThreadState:
        """Rebuild an in-memory ThreadState from a persisted thread row.

        The canonical event log in SQLite is the source of truth; we reconstruct
        the ledger/segments by replaying turn events into a fresh ContextEngine so
        ``horizon_step`` and rendered prefix stay consistent with the persisted
        history (FKV-prefix stability preserved: we replay, never rewrite).
        """
        proj_id = row.get("project_id")
        ro_roots: list[str] = []
        if proj_id:
            proj = self.store.get_project(proj_id)
            if proj is not None:
                ro_roots = [f["path"] for f in (proj.get("folders") or []) if f.get("readonly")]
        parent_tid = row.get("parent_thread_id")
        subagent_run_id: str | None = None
        allow_subagent_tool = True
        allowed_tools: list[str] | None = None
        extra_core_tools: list[Any] | None = None
        if parent_tid and hasattr(self, "subagent_manager"):
            run_row = self.store.get_subagent_run_by_child_thread(row["thread_id"])
            if run_row is not None:
                subagent_run_id = str(run_row["run_id"])
                allow_subagent_tool = False
                allowed_tools = list(run_row.get("allowed_tools") or [])
                handle = str(run_row.get("name") or run_row.get("role") or "subagent")
                extra_core_tools = self.subagent_manager.build_board_tools(
                    parent_thread_id=str(parent_tid),
                    sender_name=handle,
                    child_thread_id=row["thread_id"],
                )
        try:
            events = self.store.events_since(row["thread_id"], 0)
        except Exception:  # noqa: BLE001
            events = []

        sb_backend = str(row.get("sandbox_backend") or "").strip() or "local-os"
        sb_config = (
            row.get("sandbox_config") if isinstance(row.get("sandbox_config"), dict) else None
        )
        if sb_backend == "local-os":
            # Backfill legacy persisted threads created before sandbox_backend column existed.
            inferred_sb: str | None = None
            for ev in events:
                if ev.get("event") in ("thread.created", "thread.reloaded"):
                    pl = ev.get("payload") or {}
                    cand = str(pl.get("sandbox_backend") or "").strip()
                    if cand and cand != "local-os":
                        inferred_sb = cand
                        break
            if inferred_sb is None:
                import re

                prefix_txt = str(row.get("static_prefix") or "")
                m_sb = re.search(
                    r"(?:Sandbox backend|sandbox_backend)\s*[:=]\s*`?([a-zA-Z0-9._-]+)`?",
                    prefix_txt,
                )
                if m_sb and m_sb.group(1) != "local-os":
                    inferred_sb = m_sb.group(1)
            if inferred_sb:
                sb_backend = inferred_sb
                try:
                    self.store.update_thread(
                        row["thread_id"],
                        sandbox_backend=sb_backend,
                        updated_at=row.get("updated_at"),
                    )
                except Exception:  # noqa: BLE001
                    pass

        st = self._new_thread_state(
            thread_id=row["thread_id"],
            workspace_root=row.get("workspace_root") or self.default_workspace,
            title=row.get("title"),
            provider=row.get("provider"),
            model=row.get("model"),
            provider_protocol=row.get("provider_protocol"),
            profile_name=row.get("profile"),
            billing_mode=row.get("billing_mode"),
            sandbox_policy=row.get("sandbox_policy"),
            approval_policy=normalize_approval_policy(row.get("approval_policy")),
            frozen_toolset_digest=row.get("frozen_toolset_digest"),
            static_prefix=row.get("static_prefix"),
            project_id=proj_id,
            additional_roots=list(row.get("additional_roots") or []),
            readonly_roots=ro_roots,
            parent_thread_id=parent_tid,
            subagent_run_id=subagent_run_id,
            sandbox_backend=sb_backend,
            sandbox_config=sb_config,
            extra_core_tools=extra_core_tools,
            allow_subagent_tool=allow_subagent_tool,
            allowed_tools=allowed_tools,
            reasoning_effort=row.get("reasoning_effort"),
            plan_mode=bool(row.get("plan_mode", False)),
            goal_mode=bool(row.get("goal_mode", False)),
            llm_auto_approve=bool(row.get("llm_auto_approve", False)),
        )
        # Replay persisted turn.started events (which carry prompt & step) or
        # fall back to store.list_turns() to rebuild the fold ledger, and
        # restore the persisted monotonic horizon_step.
        turns = self.store.list_turns(st.thread_id)
        if not st.title:
            for tr in turns:
                p = tr.get("prompt")
                if isinstance(p, str) and p.strip():
                    clean = " ".join(p.strip().split())
                    st.title = clean[:57] + "…" if len(clean) > 60 else clean
                    break
        st.turn_index = self._replay_events_into_engine(st.engine, events, turns)
        persisted_horizon = int(row.get("horizon_step") or 0)
        if persisted_horizon > st.engine.horizon_step:
            st.engine._horizon_step = persisted_horizon
            st.engine._rendered_cache = None
            st.engine._rendered_steps = None
        return st

    # =====================================================================
    # Git checkpoint (best-effort; tolerate non-git dirs)
    # =====================================================================
    # Git checkpoints (works in standard repos and Git worktrees)
    # =====================================================================
    def _capture_checkpoint(self, st: ThreadState, turn_id: str) -> str:
        """Snapshot the full working tree (staged + unstaged + untracked).

        Delegates to ``create_git_checkpoint`` which resolves ``--git-dir``
        (handling worktree ``.git`` files) and writes via a throwaway
        ``GIT_INDEX_FILE`` without mutating the user's real index or HEAD.
        """
        from ..sandbox.local_session import create_git_checkpoint

        return create_git_checkpoint(st.workspace_root, st.thread_id, turn_id)
