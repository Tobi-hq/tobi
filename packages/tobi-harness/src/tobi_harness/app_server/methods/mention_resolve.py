"""Unified @ mention resolution (mention.resolve) RPC handler."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...errors import (
    ARCHIVE_STEP_MISSING,
    RpcError,
    invalid_params,
    plugin_not_found,
    plugin_permission_denied,
)
from ...tools.core import resolve_within


class MentionResolveMethodsMixin:
    """RPC handlers for resolving ``@mention`` references into prompt attachments."""

    async def _rpc_mention_resolve(self, params: dict[str, Any]) -> dict[str, Any]:
        kind = str(params.get("kind") or "").strip().lower()
        ref = str(params.get("ref") or "").strip()
        if kind not in self._MENTION_RESOLVE_KINDS:
            raise invalid_params(f"invalid mention kind: {kind!r}")
        if not ref:
            raise invalid_params("ref is required")

        st, tid, ws_root, extra_roots = self._mention_context(params)
        max_bytes = max(1024, min(65_536, int(params.get("max_bytes", 32_768) or 32_768)))
        force_inline = bool(params.get("inline", False))

        def _cap(text: str) -> tuple[str, bool]:
            if len(text) <= max_bytes:
                return text, False
            return text[:max_bytes], True

        if kind == "file":
            if (
                st is not None
                and st.sandbox_session is not None
                and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
            ):
                res = await st.sandbox_session.fs_read(ref, max_bytes=max_bytes, encoding="text")
                if res.get("ok") is False:
                    listed = await st.sandbox_session.fs_list(
                        ref, include_hidden=False, max_depth=2
                    )
                    ents = listed.get("entries") or []
                    if not ents:
                        raise invalid_params(res.get("error") or f"file not found: {ref!r}")
                    preview = [
                        f"- {e.get('rel_path', e.get('name', ''))} ({e.get('kind', 'file')})"
                        for e in ents[: self._MENTION_DIR_PREVIEW_ENTRIES]
                    ]
                    card = "\n".join(
                        [
                            f"Directory pointer: {ref} ({len(ents)} entries)",
                            "Top entries:",
                            *preview,
                            f'On-demand inspection: use glob(path="{ref}", pattern="**/*") or grep(path="{ref}", pattern=...) to explore.',
                        ]
                    )
                    content, trunc = _cap(card)
                    return {
                        "kind": "file",
                        "ref": ref,
                        "label": ref,
                        "content": content,
                        "truncated": trunc,
                        "metadata": {
                            "entry_kind": "dir",
                            "entries": len(ents),
                            "resolution_mode": "pointer",
                        },
                    }
                raw_text = str(res.get("content") or "")
                raw_len = len(raw_text.encode("utf-8"))
                total_lines = int(
                    res.get("total_lines") or raw_text.count("\n") + (1 if raw_text else 0)
                )
                if not force_inline and (
                    raw_len > self._MENTION_FILE_INLINE_BYTES or res.get("truncated")
                ):
                    card = (
                        f"File pointer: {ref} ({raw_len} bytes, {total_lines} lines)\n"
                        f"Not inlined to preserve context budget. Use "
                        f'read_file(path="{ref}", start_line=1, end_line=200) or '
                        f'grep(pattern=..., path="{ref}") to inspect relevant sections on demand.'
                    )
                    return {
                        "kind": "file",
                        "ref": ref,
                        "label": str(res.get("path") or ref),
                        "content": card,
                        "truncated": False,
                        "metadata": {
                            "entry_kind": "file",
                            "size_bytes": raw_len,
                            "total_lines": total_lines,
                            "resolution_mode": "pointer",
                        },
                    }
                content, trunc = _cap(raw_text)
                return {
                    "kind": "file",
                    "ref": ref,
                    "label": str(res.get("path") or ref),
                    "content": content,
                    "truncated": trunc or bool(res.get("truncated", False)),
                    "metadata": {
                        "entry_kind": "file",
                        "size_bytes": raw_len,
                        "total_lines": total_lines,
                        "resolution_mode": "inline",
                    },
                }

            if not ws_root:
                raise invalid_params("thread_id or workspace_root is required for file mention")
            target = resolve_within(ws_root, ref, extra_roots=extra_roots)
            if not target.exists():
                raise invalid_params(f"file not found: {ref!r}")
            if target.is_dir():
                children = [
                    p
                    for p in sorted(
                        target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
                    )
                    if not p.name.startswith(".")
                ]
                preview = [
                    f"- {p.name}/" if p.is_dir() else f"- {p.name}"
                    for p in children[: self._MENTION_DIR_PREVIEW_ENTRIES]
                ]
                card = "\n".join(
                    [
                        f"Directory pointer: {ref} ({len(children)} entries)",
                        *(["Top entries:", *preview] if preview else ["(empty directory)"]),
                        f'On-demand inspection: use glob(path="{ref}", pattern="**/*") or grep(path="{ref}", pattern=...) to explore.',
                    ]
                )
                content, trunc = _cap(card)
                return {
                    "kind": "file",
                    "ref": ref,
                    "label": ref,
                    "content": content,
                    "truncated": trunc,
                    "metadata": {
                        "entry_kind": "dir",
                        "entries": len(children),
                        "resolution_mode": "pointer",
                    },
                }
            raw_bytes = target.read_bytes()
            total_lines = raw_bytes.count(b"\n") + (
                1 if raw_bytes and not raw_bytes.endswith(b"\n") else 0
            )
            if not force_inline and len(raw_bytes) > self._MENTION_FILE_INLINE_BYTES:
                card = (
                    f"File pointer: {ref} ({len(raw_bytes)} bytes, {total_lines} lines)\n"
                    f"Not inlined to preserve context budget. Use "
                    f'read_file(path="{ref}", start_line=1, end_line=200) or '
                    f'grep(pattern=..., path="{ref}") to inspect relevant sections on demand.'
                )
                return {
                    "kind": "file",
                    "ref": ref,
                    "label": ref,
                    "content": card,
                    "truncated": False,
                    "metadata": {
                        "entry_kind": "file",
                        "size_bytes": len(raw_bytes),
                        "total_lines": total_lines,
                        "resolution_mode": "pointer",
                    },
                }
            trunc = len(raw_bytes) > max_bytes
            text = raw_bytes[:max_bytes].decode("utf-8", errors="replace")
            return {
                "kind": "file",
                "ref": ref,
                "label": ref,
                "content": text,
                "truncated": trunc,
                "metadata": {
                    "entry_kind": "file",
                    "size_bytes": len(raw_bytes),
                    "total_lines": total_lines,
                    "resolution_mode": "inline",
                },
            }

        if kind == "rule":
            rules = self._mention_discover_rules(ws_root)
            match = next(
                (
                    r
                    for r in rules
                    if ref in (r["ref"], r["label"], r["metadata"]["path"])
                    or Path(r["metadata"]["path"]).name == ref
                ),
                None,
            )
            if match is None:
                raise invalid_params(f"rule not found: {ref!r}")
            text = Path(match["metadata"]["path"]).read_text("utf-8", errors="replace")
            content, trunc = _cap(text)
            meta = dict(match["metadata"])
            meta["resolution_mode"] = "inline"
            return {
                "kind": "rule",
                "ref": match["ref"],
                "label": match["label"],
                "content": content,
                "truncated": trunc,
                "metadata": meta,
            }

        if kind == "skill":
            skills = self._mention_discover_skills(ws_root)
            match = next(
                (s for s in skills if ref in (s["ref"], s["label"], s["metadata"]["path"])),
                None,
            )
            if match is None:
                raise invalid_params(f"skill not found: {ref!r}")
            skill_path = Path(match["metadata"]["path"])
            skill_dir = skill_path.parent
            siblings: list[str] = []
            try:
                for p in sorted(skill_dir.iterdir(), key=lambda x: x.name.lower()):
                    if p.name.startswith(".") or p.name == skill_path.name:
                        continue
                    siblings.append(p.name + ("/" if p.is_dir() else ""))
                    if len(siblings) >= 20:
                        break
            except OSError:
                siblings = []
            text = skill_path.read_text("utf-8", errors="replace")
            header_lines = [
                f"Skill: {match['label']}",
                f"Path: {skill_path}",
                f"Directory: {skill_dir}",
            ]
            if siblings:
                header_lines.append("Related files: " + ", ".join(siblings))
            header_block = "\n".join(header_lines)
            meta = dict(match["metadata"])
            desc = str(match.get("description") or "").strip()
            if desc and "description" not in meta:
                meta["description"] = desc
            meta["skill_dir"] = str(skill_dir)
            if siblings:
                meta["sibling_files"] = siblings

            text_bytes = len(text.encode("utf-8"))
            if not force_inline and text_bytes > self._MENTION_SKILL_INLINE_BYTES:
                desc = str(match.get("description") or "").strip()
                card_lines = [header_block]
                if desc:
                    card_lines.append(f"Description: {desc}")
                card_lines.append(
                    f'Large skill ({text_bytes} bytes). Read on demand with read_file(path="{skill_path}").'
                )
                meta["resolution_mode"] = "pointer"
                return {
                    "kind": "skill",
                    "ref": match["ref"],
                    "label": match["label"],
                    "content": "\n".join(card_lines),
                    "truncated": False,
                    "metadata": meta,
                }
            meta["resolution_mode"] = "inline"
            content, trunc = _cap(f"{header_block}\n\n{text}")
            return {
                "kind": "skill",
                "ref": match["ref"],
                "label": match["label"],
                "content": content,
                "truncated": trunc,
                "metadata": meta,
            }

        if kind == "conversation":
            from ...tools.core import _parse_conversation_turns

            row = self.store.get_thread(ref)
            if row is None:
                raise invalid_params(f"conversation not found: {ref!r}")
            title = str(row.get("title") or ref)
            events = self.store.events_since(ref, 0)
            turns, folded = _parse_conversation_turns(events)
            try:
                archived_steps = list(self.archive.list_steps(ref))
            except Exception:  # noqa: BLE001
                archived_steps = []

            parts: list[str] = [
                f"# Conversation: {title} ({ref})\n"
                f"Workspace: {row.get('workspace_root', '')} | Model: {row.get('model') or '-'} "
                f"| Turns: {len(turns)} | Archived steps: {archived_steps}"
            ]
            live = self.threads.get(ref)
            seg_summaries: list[str] = []
            if live is not None:
                for seg in live.engine.segments():
                    if getattr(seg, "summary", ""):
                        seg_summaries.append(f"- {seg.id}: {seg.summary}")
            if not seg_summaries:
                for f in folded:
                    seg_summaries.append(f"- {f['id']}: {f['summary']}")
            if seg_summaries:
                parts.append("## Compacted Summaries\n" + "\n".join(seg_summaries[-8:]))

            if turns:
                idx_lines: list[str] = []
                for t in turns[-10:]:
                    p_one = " ".join(str(t["prompt"]).split())
                    if len(p_one) > 140:
                        p_one = p_one[:137] + "..."
                    tool_names = [str(tc["name"]) for tc in t["tool_calls"][:6]]
                    line = f"- Turn {t['index']}: {p_one or '(empty prompt)'}"
                    if tool_names:
                        line += f" | tools={tool_names}"
                    idx_lines.append(line)
                parts.append("## Turn Index\n" + "\n".join(idx_lines))

            parts.append(
                "On-demand inspection: call "
                f'read_conversation(thread_id="{ref}", action="outline"|"search"|"read", ...) '
                "to read full messages, tool outputs, or archived steps."
            )
            content, trunc = _cap("\n\n".join(parts))
            return {
                "kind": "conversation",
                "ref": ref,
                "label": title,
                "content": content,
                "truncated": trunc,
                "metadata": {
                    "thread_id": ref,
                    "workspace_root": row.get("workspace_root", ""),
                    "model": row.get("model"),
                    "segments": len(seg_summaries),
                    "turns": len(turns),
                    "archived_steps": archived_steps,
                    "resolution_mode": "pointer",
                },
            }

        if kind == "archive_step":
            target_tid = tid
            step_token = ref
            if ":" in ref and not target_tid:
                target_tid, step_token = ref.split(":", 1)
            if not target_tid:
                raise invalid_params("thread_id is required for archive_step mention")
            clean_tok = step_token.strip().lower()
            if clean_tok.startswith("step_"):
                clean_tok = clean_tok[5:]
            try:
                step_id = int(clean_tok)
            except ValueError:
                raise invalid_params(f"invalid archive step ref: {ref!r}") from None
            steps = self.archive.get_steps(target_tid, [step_id], limit_bytes=max_bytes)
            entry = steps[0]
            if entry.get("missing"):
                raise RpcError(
                    ARCHIVE_STEP_MISSING,
                    f"Archived step {step_id} missing for thread {target_tid!r}",
                    {"thread_id": target_tid, "step_id": step_id},
                )
            content, trunc = _cap(str(entry.get("content") or ""))
            is_trunc = trunc or bool(entry.get("truncated", False))
            if is_trunc:
                content += (
                    f'\n\n[truncated; use archive(thread_id="{target_tid}", '
                    f"step_ids=[{step_id}], offset={len(content.encode('utf-8'))}) to read more]"
                )
            return {
                "kind": "archive_step",
                "ref": f"step_{step_id}",
                "label": f"Step {step_id}",
                "content": content,
                "truncated": is_trunc,
                "metadata": {
                    "thread_id": target_tid,
                    "step_id": step_id,
                    "commands": entry.get("commands", []),
                    "exit_code": entry.get("exit_code"),
                    "total_bytes": entry.get("total_bytes"),
                    "resolution_mode": "inline",
                },
            }

        if kind == "plugin":
            pid = str(params.get("plugin_id") or ref).strip()
            rec = next(
                (r for r in self.marketplace.list_installed() if r.get("plugin_id") == pid),
                None,
            )
            if rec is None:
                raise plugin_not_found(pid)
            if not rec.get("enabled", True):
                raise plugin_permission_denied(f"Plugin {pid!r} is disabled")
            from ...plugins.manifest import load_manifest

            man = load_manifest(Path(str(rec.get("install_path") or "")))
            be = getattr(man.capabilities, "backend", None)
            lines = [
                f"Plugin: {man.plugin.name} ({man.plugin.id}) v{man.plugin.version}",
                f"Description: {man.plugin.description}",
                f"Capabilities: {', '.join(man.capability_names())}",
            ]
            if be is not None:
                if be.tools:
                    lines.append(f"Tools: {', '.join(be.tools)}")
                if be.commands:
                    lines.append(f"Commands: {', '.join('/' + c for c in be.commands)}")
            prefixes = [
                str(m.prefix)
                for m in (getattr(man.capabilities, "mentions", None) or [])
                if getattr(m, "prefix", "")
            ]
            if prefixes:
                lines.append(f"Mention prefixes: {', '.join('@' + p + ':' for p in prefixes)}")
            content, trunc = _cap("\n".join(lines))
            return {
                "kind": "plugin",
                "ref": pid,
                "label": man.plugin.name or pid,
                "content": content,
                "truncated": trunc,
                "metadata": {
                    "plugin_id": pid,
                    "version": man.plugin.version,
                    "capabilities": man.capability_names(),
                    "mention_prefixes": prefixes,
                },
            }

        # kind == "plugin_item"
        await self._ensure_stable_plugins_loaded()
        providers = list(self.plugin_host.list_mention_providers())
        plugin_id = str(params.get("plugin_id") or "").strip() or None
        prefix = str(params.get("prefix") or "").strip().lstrip("@").lower() or None
        item_id = ref
        if not prefix and ":" in item_id and not plugin_id:
            cand, _, rest_id = item_id.partition(":")
            if any(str(p.get("prefix") or "").lower() == cand.lower() for p in providers):
                prefix = cand.lower()
                item_id = rest_id
        if not plugin_id and prefix:
            match_p = next(
                (p for p in providers if str(p.get("prefix") or "").lower() == prefix),
                None,
            )
            if match_p:
                plugin_id = str(match_p.get("plugin_id") or "")
        if not prefix and plugin_id:
            match_p = next(
                (p for p in providers if str(p.get("plugin_id") or "") == plugin_id),
                None,
            )
            if match_p:
                prefix = str(match_p.get("prefix") or "").lower()
        if not plugin_id or not prefix:
            raise invalid_params(
                "plugin_item mention requires plugin_id and prefix (or registered prefix)"
            )
        res = await self.plugin_host.resolve_mention(
            plugin_id,
            prefix,
            item_id,
            thread_id=tid or "",
            workspace_root=ws_root,
        )
        content, trunc = _cap(str(res.get("text") or res.get("content") or ""))
        return {
            "kind": "plugin_item",
            "ref": str(res.get("id") or item_id),
            "label": str(res.get("label") or item_id),
            "content": content,
            "truncated": trunc or bool(res.get("truncated", False)),
            "metadata": {
                "plugin_id": plugin_id,
                "prefix": prefix,
                **dict(res.get("metadata") or {}),
            },
        }
