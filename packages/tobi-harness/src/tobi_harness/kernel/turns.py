"""Core turn execution loop, cancellation, auto-title, and subagent wakeup."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

from tobi_core.types import TokenUsage, TurnMeta

from ..errors import TURN_ALREADY_RUNNING, RpcError
from ..tools.registry import ToolRegistry
from .state import ThreadState, _uid

_logger = logging.getLogger(__name__)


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
        if visible_prompt.strip() and source != "subagent_wakeup":
            clean_title = " ".join(visible_prompt.strip().split())
            if not st.title:
                auto_title = clean_title[:57] + "…" if len(clean_title) > 60 else clean_title
                st.title = auto_title
                self.store.update_thread(st.thread_id, title=auto_title)
                self._emit(
                    st.thread_id, "thread.renamed", {"thread_id": st.thread_id, "title": auto_title}
                )
                self._emit_global(
                    "thread.updated", {"thread_id": st.thread_id, "title": auto_title}
                )
                st._auto_title_scheduled = True  # type: ignore[attr-defined]
                self._schedule_auto_title(st, auto_title, visible_prompt)
            elif not getattr(st, "_auto_title_scheduled", False) and not self.store.list_turns(
                st.thread_id
            ):
                # Older clients may pre-populate thread.create(title=...) with a truncated
                # snippet of the first prompt or the workspace folder name; still upgrade it.
                cur_base = st.title.rstrip("…. ").strip()
                ws_name = Path(st.workspace_root).name if st.workspace_root else ""
                if (cur_base and clean_title.startswith(cur_base)) or (
                    ws_name and st.title == ws_name
                ):
                    st._auto_title_scheduled = True  # type: ignore[attr-defined]
                    self._schedule_auto_title(st, st.title, visible_prompt)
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
            for sf in list(st.pending_secret_prompt_futures.values()):
                if not sf.done():
                    sf.cancel()
            st.pending_secret_prompt_futures.clear()
            st.pending_secret_prompt = None
            st.pending_thread_reload = None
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
        turn_t0 = time.perf_counter()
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
                    done_payload["duration_ms"] = max(
                        1, round((time.perf_counter() - turn_t0) * 1000)
                    )
                    self.store.finish_turn(turn_id, "completed", self.store.head_seq(st.thread_id))
                    self._emit(st.thread_id, "turn.completed", done_payload)
                    self._emit_global("thread.updated", {"thread_id": st.thread_id})
                    return
            t0 = time.perf_counter()
            items = await self._produce_turn_items(st, turn_id, effective_prompt)
            elapsed_s = max(time.perf_counter() - t0, 0.001)
            await self._apply_items(st, turn_id, items, step, effective_prompt, elapsed_s=elapsed_s)
            done_payload["duration_ms"] = max(1, round((time.perf_counter() - turn_t0) * 1000))
            self.store.finish_turn(turn_id, "completed", self.store.head_seq(st.thread_id))
            self._emit(st.thread_id, "turn.completed", done_payload)
            self._emit_global("thread.updated", {"thread_id": st.thread_id})
        except asyncio.CancelledError:
            turn_final_status = "cancelled"
            raise
        except Exception as exc:  # noqa: BLE001
            turn_final_status = "failed"
            turn_final_error = f"{type(exc).__name__}: {exc}"
            # Retain the user's prompt in the context engine ledger so a follow-up
            # turn (e.g. "continue" or "?") after a transient timeout/network error
            # does not lose the user's request.
            existing_turns = getattr(st.engine, "_turns", ())
            if effective_prompt and not any(
                getattr(t, "step", None) == step for t in existing_turns
            ):
                try:
                    st.engine.append_turn(
                        {
                            "messages": [
                                {"role": "user", "content": effective_prompt},
                                {
                                    "role": "assistant",
                                    "content": (
                                        f"[Previous turn failed before completion: {turn_final_error}]"
                                    ),
                                },
                            ]
                        },
                        TurnMeta(step=step, raw_chars=len(effective_prompt), ok=False),
                    )
                except Exception:  # noqa: BLE001
                    pass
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
            elif turn_final_status == "completed" and st.pending_thread_reload:
                reload_req = st.pending_thread_reload
                st.pending_thread_reload = None
                asyncio.create_task(self._execute_deferred_thread_reload(st.thread_id, reload_req))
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
