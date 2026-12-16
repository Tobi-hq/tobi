"""Per-thread Swarm Message Board with ``@mention`` parsing and subagent wakeup."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any

_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([a-zA-Z0-9][a-zA-Z0-9_-]{0,31})")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def extract_mentions(
    text: str,
    *,
    allowed_handles: set[str] | None = None,
) -> list[str]:
    """Extract unique lowercase ``@handle`` mentions while ignoring code spans and emails."""
    scrubbed = _FENCED_CODE_RE.sub(" ", text or "")
    scrubbed = _INLINE_CODE_RE.sub(" ", scrubbed)
    seen: set[str] = set()
    mentions: list[str] = []
    for match in _MENTION_RE.finditer(scrubbed):
        handle = match.group(1).lower()
        if allowed_handles is not None and handle not in allowed_handles:
            continue
        if handle not in seen:
            seen.add(handle)
            mentions.append(handle)
    return mentions


class SwarmBoard:
    """Shared persistent message board scoped to a parent coordinator thread."""

    def __init__(
        self,
        *,
        kernel: Any,
        on_message: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> None:
        self.kernel = kernel
        self._on_message = on_message

    def post(
        self,
        parent_thread_id: str,
        sender: str,
        text: str,
        *,
        sender_thread_id: str | None = None,
        auto_wake: bool = True,
        allow_all_wake: bool | None = None,
    ) -> dict[str, Any]:
        """Persist a board message, emit ``swarm.message``, and wake mentioned workers."""
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("board message text must not be empty")
        clean_sender = str(sender or "user").strip() or "user"
        sub_mgr = getattr(self.kernel, "subagent_manager", None)
        allowed_handles: set[str] | None = None
        if sub_mgr is not None and hasattr(sub_mgr, "list_run_states"):
            try:
                runs = sub_mgr.list_run_states(parent_thread_id, include_finished=True)
            except Exception:  # noqa: BLE001
                runs = []
            if runs:
                allowed_handles = {"coordinator", "user", "all"} | {
                    (r.name or "").strip().lower() for r in runs if (r.name or "").strip()
                }
        mentions = extract_mentions(clean_text, allowed_handles=allowed_handles)
        eff_allow_all = (
            bool(allow_all_wake)
            if allow_all_wake is not None
            else clean_sender.lower() in {"coordinator", "user"}
        )

        msg = self.kernel.store.append_swarm_message(
            parent_thread_id,
            clean_sender,
            clean_text,
            sender_thread_id=sender_thread_id,
            mentions=mentions,
        )

        # Persist and fan out thread event only if the parent thread exists.
        has_thread = (
            parent_thread_id in getattr(self.kernel, "threads", {})
            or self.kernel.store.get_thread(parent_thread_id) is not None
        )
        if has_thread and hasattr(self.kernel, "_emit"):
            self.kernel._emit(
                parent_thread_id,
                "swarm.message",
                {"thread_id": parent_thread_id, "message": msg},
            )
        if hasattr(self.kernel, "_emit_global"):
            self.kernel._emit_global(
                "swarm.message",
                {"thread_id": parent_thread_id, "message": msg},
            )
        if self._on_message is not None:
            try:
                res = self._on_message(parent_thread_id, msg)
                if asyncio.iscoroutine(res):
                    asyncio.create_task(res)
            except Exception:  # noqa: BLE001
                pass

        if auto_wake and mentions and hasattr(self.kernel, "subagent_manager"):
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                loop.create_task(
                    self.kernel.subagent_manager.deliver_board_wakeup(
                        parent_thread_id,
                        msg,
                        mentions,
                        allow_all_wake=eff_allow_all,
                    )
                )

        return msg

    def read(
        self,
        parent_thread_id: str,
        *,
        since_seq: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Return board messages after ``since_seq`` along with current ``head_seq``."""
        messages = self.kernel.store.list_swarm_messages(
            parent_thread_id,
            since_seq=max(0, int(since_seq)),
            limit=max(1, int(limit)),
        )
        head_seq = self.kernel.store.swarm_head_seq(parent_thread_id)
        return {
            "thread_id": parent_thread_id,
            "head_seq": head_seq,
            "messages": messages,
        }

    def status(
        self,
        parent_thread_id: str,
        *,
        message_limit: int = 50,
    ) -> dict[str, Any]:
        """Return current roster members plus recent Swarm Board messages."""
        sub_mgr = getattr(self.kernel, "subagent_manager", None)
        members = (
            sub_mgr.list_runs(thread_id=parent_thread_id, include_finished=True)
            if sub_mgr is not None
            else []
        )
        board = self.read(parent_thread_id, since_seq=0, limit=message_limit)
        return {
            "thread_id": parent_thread_id,
            "head_seq": board["head_seq"],
            "members": members,
            "messages": board["messages"],
        }


__all__ = ["SwarmBoard", "extract_mentions"]
