"""Context inspection, pin, fold, and ephemeral /btw side-channel RPC handlers."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import uuid
from datetime import UTC, datetime
from typing import Any

from ...errors import (
    invalid_params,
    thread_not_found,
)


def _est_tokens(text: str) -> int:
    if not text:
        return 0
    # Match CompactContextEngine's heuristic (~4 chars/token for ASCII, ~1.5 chars for CJK).
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, (other + 3) // 4 + (cjk * 2 + 2) // 3)


def _split_static_prefix_sections(prefix: str) -> tuple[str, str, str]:
    """Partition ``static_prefix`` into ``(system_text, skills_text, deferred_tools_text)``."""
    if not prefix:
        return "", "", ""
    sys_parts: list[str] = []
    skill_parts: list[str] = []
    deferred_parts: list[str] = []
    current_bucket = "system"
    for line in prefix.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("# "):
            low = stripped.lower()
            if "available skills" in low or "skills" in low and "index" in low:
                current_bucket = "skills"
            elif "deferred external tools" in low or "deferred tools" in low:
                current_bucket = "deferred"
            else:
                current_bucket = "system"
        if current_bucket == "skills":
            skill_parts.append(line)
        elif current_bucket == "deferred":
            deferred_parts.append(line)
        else:
            sys_parts.append(line)
    return "".join(sys_parts), "".join(skill_parts), "".join(deferred_parts)


def _compute_context_breakdown(st: Any, telemetry: dict[str, Any]) -> dict[str, Any]:
    """Compute fine-grained token attribution across prefix, tools, skills, and dialogue."""
    budget = int(st.engine.config.context_budget or 0)
    prefix = str(getattr(st, "static_prefix", "") or "")
    sys_text, skills_text, deferred_text = _split_static_prefix_sections(prefix)

    buckets: dict[str, dict[str, int]] = {
        k: {"tokens": 0, "chars": 0, "items": 0}
        for k in (
            "system_prompt",
            "skills",
            "tools",
            "user_messages",
            "tool_calls",
            "tool_results",
            "reasoning",
            "assistant",
            "folded",
        )
    }

    def _add(cat: str, text: str, *, tokens: int | None = None, items: int = 1) -> None:
        if not text and not tokens:
            return
        b = buckets[cat]
        b["chars"] += len(text)
        b["tokens"] += tokens if tokens is not None else _est_tokens(text)
        b["items"] += items

    if sys_text.strip():
        _add("system_prompt", sys_text)
    if skills_text.strip():
        _add("skills", skills_text)
    if deferred_text.strip():
        _add("tools", deferred_text)

    # Tool schemas (frozen toolset)
    tool_stats: dict[str, dict[str, int]] = {}

    def _tstat(name: str) -> dict[str, int]:
        key = name or "unknown"
        entry = tool_stats.get(key)
        if entry is None:
            entry = {"schema_tokens": 0, "call_tokens": 0, "result_tokens": 0, "calls": 0}
            tool_stats[key] = entry
        return entry

    schemas: list[dict[str, Any]] = []
    reg = getattr(st, "registry", None)
    if reg is not None and callable(getattr(reg, "schema", None)):
        try:
            schemas = list(reg.schema() or [])
        except Exception:  # noqa: BLE001
            schemas = []
    for sch in schemas:
        if not isinstance(sch, dict):
            continue
        raw = json.dumps(sch, ensure_ascii=False, separators=(",", ":"))
        toks = _est_tokens(raw)
        _add("tools", raw, tokens=toks)
        _tstat(str(sch.get("name") or ""))["schema_tokens"] += toks

    # Rendered active messages from ContextEngine
    rendered = st.engine.render()
    skill_call_ids: set[str] = set()
    call_id_to_name: dict[str, str] = {}

    for msg in rendered:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        content = msg.get("content")

        if role == "system":
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            if text.lstrip().startswith(("[Folded", "[Context Summary", "## Folded")):
                _add("folded", text)
            else:
                _add("system_prompt", text)
            continue

        if role == "user":
            if isinstance(content, str):
                _add("user_messages", content)
            elif isinstance(content, list):
                text_acc = ""
                img_tokens = 0
                for blk in content:
                    if not isinstance(blk, dict):
                        text_acc += str(blk)
                    elif blk.get("type") == "image":
                        img_tokens += 1000
                    else:
                        text_acc += str(blk.get("text") or "")
                _add(
                    "user_messages",
                    text_acc,
                    tokens=_est_tokens(text_acc) + img_tokens,
                )
            continue

        if role == "assistant":
            # Text answer
            if isinstance(content, str) and content:
                _add("assistant", content)
            elif isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict) and blk.get("type") == "text":
                        _add("assistant", str(blk.get("text") or ""))
            # Reasoning content (OpenAI / DeepSeek)
            rc = msg.get("reasoning_content")
            if isinstance(rc, str) and rc:
                _add("reasoning", rc)
            # Native content_blocks (Anthropic thinking / OpenAI Responses reasoning / tool_use)
            cblocks = msg.get("content_blocks")
            if isinstance(cblocks, list):
                for blk in cblocks:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype in ("thinking", "reasoning"):
                        t_txt = str(blk.get("thinking") or blk.get("text") or "")
                        if not t_txt and isinstance(blk.get("summary"), list):
                            t_txt = " ".join(
                                str(s.get("text") or "")
                                for s in blk["summary"]
                                if isinstance(s, dict)
                            )
                        _add("reasoning", t_txt)
                    elif btype == "redacted_thinking":
                        data = str(blk.get("data") or "")
                        _add("reasoning", data)
            # Tool calls
            tcs = msg.get("tool_calls")
            if isinstance(tcs, list):
                for tc in tcs:
                    if not isinstance(tc, dict):
                        continue
                    tc_id = str(tc.get("id") or "")
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    tname = str(fn.get("name") or tc.get("name") or "")
                    raw_args = fn.get("arguments")
                    args_str = (
                        raw_args
                        if isinstance(raw_args, str)
                        else json.dumps(raw_args or {}, ensure_ascii=False)
                    )
                    call_blob = f"{tname}({args_str})"
                    toks = _est_tokens(call_blob)
                    _add("tool_calls", call_blob, tokens=toks)
                    st_entry = _tstat(tname)
                    st_entry["call_tokens"] += toks
                    st_entry["calls"] += 1
                    if tc_id:
                        call_id_to_name[tc_id] = tname
                        if tname == "read_file" and "skill.md" in args_str.lower():
                            skill_call_ids.add(tc_id)
            continue

        if role == "tool":
            tc_id = str(msg.get("tool_call_id") or "")
            tname = str(msg.get("name") or call_id_to_name.get(tc_id) or "")
            is_skill_read = tc_id in skill_call_ids
            target_cat = "skills" if is_skill_read else "tool_results"
            if isinstance(content, str):
                toks = _est_tokens(content)
                _add(target_cat, content, tokens=toks)
            elif isinstance(content, list):
                text_acc = ""
                img_tokens = 0
                for blk in content:
                    if not isinstance(blk, dict):
                        text_acc += str(blk)
                    elif blk.get("type") == "image":
                        img_tokens += 1000
                    else:
                        text_acc += str(blk.get("text") or "")
                toks = _est_tokens(text_acc) + img_tokens
                _add(target_cat, text_acc, tokens=toks)
            else:
                toks = 0
            if tname and not is_skill_read:
                _tstat(tname)["result_tokens"] += toks

    est_total = sum(v["tokens"] for v in buckets.values())
    reported_prompt = int(telemetry.get("prompt_tokens") or telemetry.get("est_active_tokens") or 0)
    effective_used = max(reported_prompt, est_total) if reported_prompt > 0 else est_total
    free_tokens = max(0, budget - effective_used) if budget > 0 else 0

    categories = [
        {
            "id": cid,
            "tokens": buckets[cid]["tokens"],
            "chars": buckets[cid]["chars"],
            "items": buckets[cid]["items"],
        }
        for cid in (
            "system_prompt",
            "skills",
            "tools",
            "user_messages",
            "tool_calls",
            "tool_results",
            "reasoning",
            "assistant",
            "folded",
        )
    ]

    top_tools = sorted(
        (
            {
                "name": name,
                **vals,
                "total_tokens": vals["schema_tokens"] + vals["call_tokens"] + vals["result_tokens"],
            }
            for name, vals in tool_stats.items()
            if vals["schema_tokens"] + vals["call_tokens"] + vals["result_tokens"] > 0
        ),
        key=lambda x: x["total_tokens"],
        reverse=True,
    )[:12]

    return {
        "context_budget": budget,
        "estimated_total_tokens": est_total,
        "reported_prompt_tokens": reported_prompt,
        "free_tokens": free_tokens,
        "categories": categories,
        "top_tools": top_tools,
    }


class ContextMethodsMixin:
    """RPC handlers for ``context.*`` inspection, pinning, folding, ``/btw``, and ``trace.export``."""

    # ------------------------------------------------------------------
    # §7.3 context.*
    # ------------------------------------------------------------------
    async def _rpc_context_inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        segs = [self._segment_dict(st, s) for s in st.engine.segments()]
        from tobi_core.types import TokenUsage

        tel = self._build_telemetry(st, TokenUsage())
        breakdown = _compute_context_breakdown(st, tel)
        return {
            "thread_id": st.thread_id,
            "context_budget": st.engine.config.context_budget,
            "horizon_step": st.engine.horizon_step,
            "segments": segs,
            "archived_step_ids": self.archive.list_steps(st.thread_id),
            "telemetry": tel,
            "pinned_segment_ids": [s.id for s in st.engine.segments() if s.pinned],
            "breakdown": breakdown,
        }

    async def _rpc_context_btw(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        question = str(params.get("question") or "").strip()
        raw_attachments = params.get("attachments")
        llm_prompt = question
        image_blocks: list[dict[str, Any]] = []
        if raw_attachments is not None:
            if not isinstance(raw_attachments, list):
                raise invalid_params("attachments must be a list of attachment objects")
            if raw_attachments:
                _, att_block, image_blocks = await self._resolve_turn_attachments(
                    st, raw_attachments
                )
                if att_block:
                    llm_prompt = f"{question}\n\n{att_block}" if question else att_block
        if not llm_prompt.strip() and not image_blocks:
            raise invalid_params("question or attachments is required")

        btw_id = str(params.get("btw_id") or "").strip() or f"btw_{uuid.uuid4().hex[:12]}"
        from ...providers import load_config

        try:
            eff_cfg = load_config(workspace_root=st.workspace_root, scope="effective")
        except Exception:  # noqa: BLE001
            eff_cfg = {}
        agent_cfg = eff_cfg.get("agent") if isinstance(eff_cfg.get("agent"), dict) else {}

        raw_btw_cap = agent_cfg.get("btw_max_steps")
        if (
            isinstance(raw_btw_cap, (int, float))
            and not isinstance(raw_btw_cap, bool)
            and int(raw_btw_cap) >= 1
        ):
            btw_max_steps_cap = int(raw_btw_cap)
            default_btw_steps = btw_max_steps_cap
        else:
            btw_max_steps_cap = 16
            default_btw_steps = 8

        raw_temp = params.get("temperature")
        if raw_temp is None:
            raw_temp = agent_cfg.get("temperature")
        if isinstance(raw_temp, (int, float)) and not isinstance(raw_temp, bool):
            btw_temperature = float(raw_temp)
        else:
            btw_temperature = 0.2

        max_tokens = int(params.get("max_tokens") or 4096)
        allow_tools = bool(params.get("allow_tools", False))
        raw_req_steps = params.get("max_steps")
        max_steps = max(
            1,
            min(
                btw_max_steps_cap,
                int(raw_req_steps) if raw_req_steps is not None else default_btw_steps,
            ),
        )
        req_provider = str(params.get("provider") or "").strip() or None
        req_model = str(params.get("model") or "").strip() or None

        sanitized_history: list[dict[str, Any]] = []
        raw_history = params.get("history")
        if isinstance(raw_history, list):
            for entry in raw_history[-40:]:
                if not isinstance(entry, dict):
                    continue
                role = str(entry.get("role") or "").strip()
                if role not in ("user", "assistant", "tool"):
                    continue
                clean_msg: dict[str, Any] = {
                    "role": role,
                    "content": entry.get("content") if entry.get("content") is not None else "",
                }
                for opt_k in (
                    "tool_calls",
                    "tool_call_id",
                    "name",
                    "reasoning_content",
                    "content_blocks",
                ):
                    if opt_k in entry and entry[opt_k] is not None:
                        clean_msg[opt_k] = entry[opt_k]
                sanitized_history.append(clean_msg)

        seq = 0

        def _emit_btw(event: str, payload: dict[str, Any]) -> None:
            nonlocal seq
            seq += 1
            self._emit_global(
                "btw.event",
                {
                    "thread_id": st.thread_id,
                    "btw_id": btw_id,
                    "seq_id": seq,
                    "replay": False,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "event": event,
                    "payload": payload,
                },
            )

        # Ephemeral, KV-warm side-channel: never mutate canonical ledger or horizon_step.
        rendered = st.engine.render()
        from ...providers import ProviderRequest, make_transport, resolve_provider_config
        from ...tools.core import ToolResult

        eff_model = req_model or st.model
        eff_provider = req_provider or st.provider
        eff_protocol = (
            st.provider_protocol if (req_provider is None and req_model is None) else None
        )
        cfg = resolve_provider_config(
            model=eff_model,
            protocol=eff_protocol,
            provider=eff_provider,
            workspace_root=st.workspace_root,
        )

        from ...runtime.agent_loop import build_user_message_content

        user_content = build_user_message_content(llm_prompt, image_blocks)
        ephemeral_turn_msgs: list[dict[str, Any]] = [{"role": "user", "content": user_content}]
        task = asyncio.current_task()
        btw_tasks = getattr(self, "_btw_tasks", None)
        if btw_tasks is not None and task is not None:
            btw_tasks[btw_id] = task

        try:
            if cfg is None:
                answer = f"[btw] {llm_prompt}".strip()
                asst_item_id = f"btw_itm_{uuid.uuid4().hex[:10]}"
                _emit_btw(
                    "item.started",
                    {"turn_id": btw_id, "item_id": asst_item_id, "kind": "assistant_message"},
                )
                _emit_btw(
                    "item.delta",
                    {
                        "turn_id": btw_id,
                        "item_id": asst_item_id,
                        "kind": "assistant_message",
                        "delta": {"text": answer},
                    },
                )
                _emit_btw(
                    "item.completed",
                    {
                        "turn_id": btw_id,
                        "item_id": asst_item_id,
                        "kind": "assistant_message",
                        "status": "completed",
                        "text": answer,
                    },
                )
                _emit_btw("turn.completed", {"turn_id": btw_id, "status": "completed"})
                ephemeral_turn_msgs.append({"role": "assistant", "content": answer})
                return {
                    "btw_id": btw_id,
                    "answer": answer,
                    "usage": {
                        "prompt_tokens": len(json.dumps(rendered)) // 4,
                        "completion_tokens": len(answer) // 4,
                    },
                    "ephemeral": True,
                    "messages": ephemeral_turn_msgs,
                }

            transport = make_transport(cfg)
            tools_schema = st.registry.schema()
            horizon_fn = getattr(st.engine, "rendered_horizon_index", None)
            horizon_msg_idx = horizon_fn() if callable(horizon_fn) else None
            total_prompt_tokens = 0
            total_cached_tokens = 0
            total_completion_tokens = 0
            final_text = ""

            for _step in range(max_steps):
                asst_item_id = f"btw_itm_{uuid.uuid4().hex[:10]}"
                _emit_btw(
                    "item.started",
                    {"turn_id": btw_id, "item_id": asst_item_id, "kind": "assistant_message"},
                )
                streamed_any = False

                def _emit_delta(chunk: str, *, _item_id: str = asst_item_id) -> None:
                    nonlocal streamed_any
                    if not chunk:
                        return
                    streamed_any = True
                    _emit_btw(
                        "item.delta",
                        {
                            "turn_id": btw_id,
                            "item_id": _item_id,
                            "kind": "assistant_message",
                            "delta": {"text": chunk},
                        },
                    )

                req = ProviderRequest(
                    model=cfg.model,
                    system_prompt=st.static_prefix,
                    messages=[*rendered, *sanitized_history, *ephemeral_turn_msgs],
                    tools=tools_schema,
                    max_tokens=max_tokens,
                    temperature=btw_temperature,
                    cache_key=st.thread_id,
                    horizon_msg_idx=horizon_msg_idx,
                    disable_tools=not allow_tools,
                )

                try:
                    stream_fn = getattr(transport, "complete_stream", None)
                    if callable(stream_fn):
                        resp = await stream_fn(req, on_delta=_emit_delta)
                    else:
                        resp = await transport.complete(req)
                except urllib.error.HTTPError as exc:
                    err_detail = ""
                    try:
                        err_detail = exc.read().decode("utf-8", errors="replace").strip()
                    except Exception:  # noqa: BLE001
                        pass
                    msg = f"HTTP {exc.code} {exc.reason}"
                    if err_detail:
                        msg = f"{msg}: {err_detail[:400]}"
                    err_item_id = f"btw_err_{uuid.uuid4().hex[:8]}"
                    _emit_btw(
                        "item.completed",
                        {
                            "turn_id": btw_id,
                            "item_id": err_item_id,
                            "kind": "error",
                            "message": msg,
                        },
                    )
                    _emit_btw("turn.failed", {"turn_id": btw_id, "error": msg})
                    raise RuntimeError(msg) from exc

                total_prompt_tokens += int(resp.prompt_tokens or 0)
                total_cached_tokens += int(resp.cached_tokens or 0)
                total_completion_tokens += int(resp.completion_tokens or 0)
                step_text = (resp.text or resp.reasoning_content or "").strip()
                if step_text and not streamed_any:
                    _emit_delta(step_text)

                completed_payload: dict[str, Any] = {
                    "turn_id": btw_id,
                    "item_id": asst_item_id,
                    "kind": "assistant_message",
                    "status": "completed",
                    "text": resp.text or step_text,
                }
                if resp.reasoning_content:
                    completed_payload["reasoning"] = resp.reasoning_content
                _emit_btw("item.completed", completed_payload)

                asst_msg: dict[str, Any] = {"role": "assistant", "content": resp.text or ""}
                if resp.reasoning_content:
                    asst_msg["reasoning_content"] = resp.reasoning_content
                if resp.content_blocks:
                    asst_msg["content_blocks"] = resp.content_blocks
                if resp.tool_calls:
                    asst_msg["tool_calls"] = [
                        {
                            "id": tc.id or f"call_{i}",
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                            **(
                                {"thoughtSignature": tc.thought_signature}
                                if tc.thought_signature
                                else {}
                            ),
                        }
                        for i, tc in enumerate(resp.tool_calls)
                    ]
                ephemeral_turn_msgs.append(asst_msg)
                final_text = step_text

                if not (resp.tool_calls and allow_tools):
                    break

                for idx, tc in enumerate(resp.tool_calls):
                    tc_item_id = f"btw_tc_{uuid.uuid4().hex[:10]}"
                    _emit_btw(
                        "item.started",
                        {
                            "turn_id": btw_id,
                            "item_id": tc_item_id,
                            "kind": "tool_call",
                            "status": "running",
                            "tool_name": tc.name,
                            "args": tc.arguments,
                        },
                    )
                    if _is_btw_tool_allowed(tc.name):
                        res = await st.registry.dispatch(
                            tc.name, tc.arguments, thread=st, turn=btw_id
                        )
                    else:
                        res = ToolResult(
                            ok=False,
                            error=(
                                "Side question (/btw) is read-only; use read_file, grep, glob, "
                                "or archive to inspect files without modifying the workspace."
                            ),
                            exit_code=126,
                            tool_name=tc.name,
                        )
                    res_dict = res.to_dict() if hasattr(res, "to_dict") else dict(res)
                    _emit_btw(
                        "item.completed",
                        {
                            "turn_id": btw_id,
                            "item_id": tc_item_id,
                            "kind": "tool_call",
                            "status": "completed",
                            "tool_name": tc.name,
                            "args": tc.arguments,
                            "result": res_dict,
                        },
                    )
                    out_text = str(res_dict.get("output") or res_dict.get("error") or "")
                    ephemeral_turn_msgs.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id or f"call_{idx}",
                            "name": tc.name,
                            "content": out_text,
                        }
                    )

            _emit_btw("turn.completed", {"turn_id": btw_id, "status": "completed"})
            return {
                "btw_id": btw_id,
                "answer": final_text,
                "usage": {
                    "prompt_tokens": total_prompt_tokens,
                    "cached_tokens": total_cached_tokens,
                    "completion_tokens": total_completion_tokens,
                },
                "ephemeral": True,
                "messages": ephemeral_turn_msgs,
            }
        except asyncio.CancelledError:
            _emit_btw("turn.completed", {"turn_id": btw_id, "status": "cancelled"})
            raise
        except Exception as exc:
            if not isinstance(exc, RuntimeError):
                err_item_id = f"btw_err_{uuid.uuid4().hex[:8]}"
                _emit_btw(
                    "item.completed",
                    {
                        "turn_id": btw_id,
                        "item_id": err_item_id,
                        "kind": "error",
                        "message": str(exc),
                    },
                )
                _emit_btw("turn.failed", {"turn_id": btw_id, "error": str(exc)})
            raise
        finally:
            if btw_tasks is not None:
                btw_tasks.pop(btw_id, None)

    async def _rpc_context_btw_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        btw_id = str(params.get("btw_id") or "").strip()
        if not btw_id:
            raise invalid_params("btw_id is required")
        btw_tasks = getattr(self, "_btw_tasks", None) or {}
        task = btw_tasks.get(btw_id)
        if task is None or task.done():
            return {"cancelled": False}
        task.cancel()
        return {"cancelled": True}

    async def _rpc_context_pin(self, params: dict[str, Any]) -> dict[str, Any]:
        st = self._require_thread(params["thread_id"])
        pinned = bool(params.get("pinned", True))
        if params.get("segment_id"):
            ok = st.engine.set_pinned(params["segment_id"], pinned)
            count = 1 if ok else 0
        elif params.get("step_range"):
            lo, hi = params["step_range"]
            count = st.engine.set_pinned_range(int(lo), int(hi), pinned)
        else:
            raise invalid_params("segment_id or step_range required")
        seq = self._emit(
            st.thread_id,
            "context.pinned",
            {"thread_id": st.thread_id, "segment_id": params.get("segment_id"), "pinned": pinned},
        )
        return {"pinned": pinned, "count": count, "seq_id": seq}

    async def _rpc_context_fold(self, params: dict[str, Any]) -> dict[str, Any]:
        from tobi_core.types import TokenUsage

        st = self._require_thread(params["thread_id"])
        instructions = params.get("instructions")
        before_tokens = int(st.engine._active_tokens())
        plan = st.engine.decide(
            force=True,
            instructions=str(instructions).strip() if instructions else None,
        )
        compacted = False
        if plan.action != "HOLD" and plan.segments:
            await asyncio.to_thread(st.engine.commit_fold, plan)
            self.store.update_thread(st.thread_id, horizon_step=st.engine.horizon_step)
            compacted = True
        tel = self._build_telemetry(st, TokenUsage(), use_engine_active=compacted)
        after_tokens = int(st.engine._active_tokens())
        saved_tokens = max(0, before_tokens - after_tokens)
        for sid in plan.segments:
            seg = next((s for s in st.engine.segments() if s.id == sid), None)
            if seg:
                self._emit(
                    st.thread_id,
                    "item.completed",
                    {
                        "turn_id": st.active_turn_id,
                        "item_id": f"itm_fold_{sid}",
                        "kind": "folded_segment",
                        "status": "completed",
                        "segment": self._segment_dict(st, seg),
                    },
                )
        if plan.action != "HOLD" and plan.segments:
            self._emit(
                st.thread_id,
                "item.completed",
                {
                    "turn_id": st.active_turn_id,
                    "item_id": f"itm_tel_fold_{uuid.uuid4().hex[:10]}",
                    "kind": "telemetry",
                    "status": "completed",
                    "telemetry": tel,
                },
            )
        return {
            "action": plan.action,
            "reason": plan.reason,
            "segments": plan.segments,
            "horizon_step": st.engine.horizon_step,
            "before_tokens": before_tokens,
            "after_tokens": after_tokens,
            "saved_tokens": saved_tokens,
            "telemetry": tel,
        }

    async def _rpc_trace_export(self, params: dict[str, Any]) -> dict[str, Any]:
        """Export a redacted flight-recorder trace (JSON or Markdown) for a thread."""
        thread_id = str(params.get("thread_id") or "").strip()
        if not thread_id:
            raise invalid_params("thread_id is required")

        thread_row = self.store.get_thread(thread_id)
        if thread_row is None:
            raise thread_not_found(thread_id)

        fmt = str(params.get("format") or "json").strip().lower()
        if fmt == "md":
            fmt = "markdown"
        if fmt not in ("json", "markdown"):
            raise invalid_params(
                f"unsupported trace format: {fmt!r} (expected 'json' or 'markdown')"
            )

        raw_output_path = params.get("output_path")
        resolved_out: str | None = None
        if raw_output_path is not None and str(raw_output_path).strip():
            from ...tools.fs_tools import resolve_within

            ws_root = str(
                thread_row.get("workspace_root") or getattr(self, "workspace_root", "") or ""
            ).strip()
            if not ws_root:
                raise invalid_params("workspace_root unavailable for output_path")
            extra_roots = thread_row.get("additional_roots")
            resolved_path = resolve_within(
                ws_root,
                str(raw_output_path).strip(),
                extra_roots=extra_roots if isinstance(extra_roots, list) else None,
            )
            resolved_out = str(resolved_path)

        raw_preview = params.get("max_step_preview_chars")
        max_preview = 500
        if raw_preview is not None:
            try:
                max_preview = max(64, min(20_000, int(raw_preview)))
            except (TypeError, ValueError) as exc:
                raise invalid_params("max_step_preview_chars must be an integer") from exc

        from ...stores.trace_export import export_session_trace

        rendered = export_session_trace(
            self.store,
            getattr(self, "archive", None),
            thread_id,
            format=fmt,
            max_step_preview_chars=max_preview,
            output_path=resolved_out,
        )

        result: dict[str, Any] = {
            "thread_id": thread_id,
            "format": fmt,
            "content": rendered,
            "bytes": len(rendered.encode("utf-8")),
        }
        if fmt == "json":
            try:
                result["trace"] = json.loads(rendered)
            except ValueError:
                pass
        if resolved_out is not None:
            result["output_path"] = resolved_out
        return result

    # ------------------------------------------------------------------
    # Persistent Agent Memory RPCs (memory.*) — disk-only, KV-safe
    # ------------------------------------------------------------------
    def _memory_workspace_root(self, params: dict[str, Any]) -> str:
        ws = str(params.get("workspace_root") or "").strip()
        if ws:
            return ws
        tid = str(params.get("thread_id") or "").strip()
        if tid:
            st = self.threads.get(tid)
            if st is not None:
                return st.workspace_root
            row = self.store.get_thread(tid)
            if row and row.get("workspace_root"):
                return str(row["workspace_root"])
        return self.default_workspace

    async def _rpc_memory_list(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...runtime.memory_store import (
            global_memory_dir,
            list_memory_files,
            resolve_project_memory_dir,
        )

        ws = self._memory_workspace_root(params)
        scope = str(params.get("scope") or "all").strip().lower()
        if scope not in ("all", "project", "global"):
            raise invalid_params(
                f"invalid scope: {scope!r} (expected 'all', 'project', or 'global')"
            )
        dirs = {
            "project": resolve_project_memory_dir(ws),
            "global": global_memory_dir(),
        }
        scopes = ("project", "global") if scope == "all" else (scope,)
        files_out: list[dict[str, Any]] = []
        for sc in scopes:
            base = dirs[sc]
            for f in list_memory_files(base):
                try:
                    stat = f.stat()
                    raw = f.read_text(encoding="utf-8", errors="replace")
                    line_cnt = len(raw.splitlines())
                    size_b = len(raw.encode("utf-8", errors="replace"))
                    mtime = float(stat.st_mtime)
                except OSError:
                    line_cnt, size_b, mtime = 0, 0, 0.0
                files_out.append(
                    {
                        "scope": sc,
                        "name": f.name,
                        "path": str(f),
                        "lines": line_cnt,
                        "size_bytes": size_b,
                        "updated_at": mtime,
                    }
                )
        return {
            "workspace_root": ws,
            "dirs": {"project": str(dirs["project"]), "global": str(dirs["global"])},
            "files": files_out,
        }

    async def _rpc_memory_read(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...runtime.memory_store import _resolve_memory_target, _resolve_scope_dir

        ws = self._memory_workspace_root(params)
        scope = str(params.get("scope") or "").strip().lower()
        name = str(params.get("name") or "").strip()
        if scope not in ("project", "global"):
            raise invalid_params(f"invalid scope: {scope!r} (expected 'project' or 'global')")
        if not name:
            raise invalid_params("name is required")
        try:
            target = _resolve_memory_target(_resolve_scope_dir(ws, scope), name)
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        if not target.is_file():
            return {
                "scope": scope,
                "name": target.name,
                "path": str(target),
                "content": "",
                "lines": 0,
                "size_bytes": 0,
                "exists": False,
            }
        text = target.read_text(encoding="utf-8", errors="replace")
        return {
            "scope": scope,
            "name": target.name,
            "path": str(target),
            "content": text,
            "lines": len(text.splitlines()),
            "size_bytes": len(text.encode("utf-8", errors="replace")),
            "exists": True,
        }

    async def _rpc_memory_write(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...runtime.memory_store import (
            MEMORY_FILE_MAX_BYTES,
            _atomic_write_text,
            _resolve_memory_target,
            _resolve_scope_dir,
            detect_memory_secret,
        )

        ws = self._memory_workspace_root(params)
        scope = str(params.get("scope") or "").strip().lower()
        name = str(params.get("name") or "").strip()
        content = params.get("content")
        if scope not in ("project", "global"):
            raise invalid_params(f"invalid scope: {scope!r} (expected 'project' or 'global')")
        if not name:
            raise invalid_params("name is required")
        if not isinstance(content, str):
            raise invalid_params("content must be a string")
        secret_hit = detect_memory_secret(content)
        if secret_hit:
            raise invalid_params(
                f"Refused to save memory: detected {secret_hit}; never store credentials in memory"
            )
        final_text = content if (not content or content.endswith("\n")) else f"{content}\n"
        total_bytes = len(final_text.encode("utf-8", errors="replace"))
        if total_bytes > MEMORY_FILE_MAX_BYTES:
            raise invalid_params(
                f"memory file exceeds max size ({total_bytes} > {MEMORY_FILE_MAX_BYTES} B)"
            )
        try:
            target = _resolve_memory_target(_resolve_scope_dir(ws, scope), name)
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        _atomic_write_text(target, final_text)
        return {
            "ok": True,
            "scope": scope,
            "name": target.name,
            "path": str(target),
            "lines": len(final_text.splitlines()),
            "size_bytes": total_bytes,
            "requires_new_thread": True,
        }

    async def _rpc_memory_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        from ...runtime.memory_store import _resolve_memory_target, _resolve_scope_dir

        ws = self._memory_workspace_root(params)
        scope = str(params.get("scope") or "").strip().lower()
        name = str(params.get("name") or "").strip()
        if scope not in ("project", "global"):
            raise invalid_params(f"invalid scope: {scope!r} (expected 'project' or 'global')")
        if not name:
            raise invalid_params("name is required")
        try:
            target = _resolve_memory_target(_resolve_scope_dir(ws, scope), name)
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        deleted = False
        if target.exists() and target.is_file():
            target.unlink()
            deleted = True
        return {
            "ok": True,
            "deleted": deleted,
            "scope": scope,
            "name": target.name,
            "path": str(target),
            "requires_new_thread": True,
        }


_BTW_ALLOWED_TOOLS = frozenset({"read_file", "grep", "glob", "archive", "read_conversation"})
_BTW_BLOCKED_FRAGMENTS = (
    "write",
    "edit",
    "patch",
    "delete",
    "remove",
    "create",
    "exec",
    "run",
    "shell",
    "bash",
    "install",
    "update",
    "set",
)


def _is_btw_tool_allowed(name: str) -> bool:
    low = name.lower().strip()
    if low in _BTW_ALLOWED_TOOLS:
        return True
    if low.startswith(("read_", "get_", "list_", "search_", "find_", "inspect_")):
        return not any(frag in low for frag in _BTW_BLOCKED_FRAGMENTS)
    return False
