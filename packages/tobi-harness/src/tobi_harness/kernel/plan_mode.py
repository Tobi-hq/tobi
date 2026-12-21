"""Plan Mode lifecycle (enter / update / exit + plan.resolve RPC)."""

from __future__ import annotations

import asyncio
from typing import Any

from .state import ThreadState, _iso_now, _uid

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


class KernelPlanModeMixin:
    """Interactive Plan Mode state transitions and approval gate."""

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
        prev_all_terminal = bool(st.plan_steps) and all(
            str(s.get("status") or "") in ("done", "abandoned")
            for s in st.plan_steps
            if isinstance(s, dict)
        )
        if goal:
            st.plan_goal = goal
        elif not norm_steps or prev_all_terminal:
            st.plan_goal = ""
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
