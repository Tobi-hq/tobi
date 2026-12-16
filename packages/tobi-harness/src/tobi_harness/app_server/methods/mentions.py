"""Unified @ mention discovery and mention.search RPC handlers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ...errors import (
    invalid_params,
)
from ...paths import tobi_home


class MentionSearchMethodsMixin:
    """RPC handlers for searching ``@mention`` targets across workspace and plugins."""

    # ------------------------------------------------------------------
    # Unified @ Mention System (mention.search / mention.resolve)
    # ------------------------------------------------------------------
    _MENTION_SCOPES = frozenset(
        {
            "all",
            "files",
            "rules",
            "conversations",
            "skills",
            "archive",
            "plugins",
            "plugin_provider",
        }
    )
    _MENTION_RESOLVE_KINDS = frozenset(
        {
            "file",
            "rule",
            "conversation",
            "skill",
            "archive_step",
            "plugin",
            "plugin_item",
        }
    )
    _MENTION_FILE_INLINE_BYTES = 4096
    _MENTION_SKILL_INLINE_BYTES = 8192
    _MENTION_DIR_PREVIEW_ENTRIES = 30

    def _mention_context(self, params: dict[str, Any]) -> tuple[Any, str | None, str, list[str]]:
        tid_raw = params.get("thread_id")
        if tid_raw:
            st = self._require_thread(str(tid_raw))
            return st, st.thread_id, st.workspace_root, list(st.additional_roots)
        ws_root = str(params.get("workspace_root") or self.default_workspace or "").strip()
        return None, None, ws_root, []

    def _mention_discover_rules(self, ws_root: str) -> list[dict[str, Any]]:
        home_tobi = tobi_home()
        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _add_rule(path: Path, ref: str, label: str, scope_label: str) -> None:
            key = os.path.normcase(str(path.resolve(strict=False)))
            if key in seen or not path.is_file():
                return
            seen.add(key)
            out.append(
                {
                    "kind": "rule",
                    "ref": ref,
                    "label": label,
                    "description": f"{scope_label} rule",
                    "icon": "gavel",
                    "group": "rules",
                    "metadata": {"path": str(path), "scope": scope_label},
                }
            )

        if ws_root:
            ws_path = Path(ws_root)
            _add_rule(ws_path / "AGENTS.md", "AGENTS.md", "AGENTS.md", "project")
            local_rules = ws_path / ".tobi" / "rules"
            if local_rules.is_dir():
                for rf in sorted(local_rules.glob("*.md")):
                    _add_rule(rf, f".tobi/rules/{rf.name}", rf.name, "project")
        _add_rule(home_tobi / "AGENTS.md", "global:AGENTS.md", "Global AGENTS.md", "global")
        global_rules = home_tobi / "rules"
        if global_rules.is_dir():
            for rf in sorted(global_rules.glob("*.md")):
                _add_rule(rf, f"global:rules/{rf.name}", f"{rf.name} (global)", "global")
        return out

    def _mention_discover_skills(self, ws_root: str) -> list[dict[str, Any]]:
        from ...runtime.lazy_context import discover_skills

        return discover_skills(ws_root, installed_plugins=self.marketplace.list_installed())

    async def _mention_discover_files(
        self,
        st: Any,
        ws_root: str,
        extra_roots: list[str],
        query: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        if not ws_root and st is None:
            return []
        q_lower = query.lower()
        items: list[dict[str, Any]] = []
        if (
            st is not None
            and st.sandbox_session is not None
            and getattr(st.sandbox_session, "fs_mode", "host_shared") == "proxied"
        ):
            res = await st.sandbox_session.fs_list(".", include_hidden=False, max_depth=6)
            for ent in res.get("entries") or []:
                rel_path = str(ent.get("rel_path") or ent.get("name") or "")
                if not rel_path:
                    continue
                if q_lower and q_lower not in rel_path.lower():
                    continue
                kind = str(ent.get("kind") or "file")
                items.append(
                    {
                        "kind": "file",
                        "ref": rel_path,
                        "label": rel_path,
                        "description": "folder" if kind == "dir" else "file",
                        "icon": "folder" if kind == "dir" else "description",
                        "group": "files",
                        "metadata": {
                            "entry_kind": kind,
                            "size_bytes": int(ent.get("size_bytes") or 0),
                        },
                    }
                )
            return items[:limit]

        if not ws_root:
            return []
        roots = [Path(ws_root).resolve()]
        for er in extra_roots:
            if str(er or "").strip():
                roots.append(Path(er).resolve())
        skip_dirs = {
            ".git",
            "node_modules",
            "__pycache__",
            ".venv",
            "venv",
            "target",
            "dist",
            "build",
            ".pytest_work",
            ".tobi",
        }
        scored: list[tuple[int, dict[str, Any]]] = []
        max_scan = 2000
        scanned = 0
        for root in roots:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                cur = Path(dirpath)
                dirnames[:] = sorted(
                    d for d in dirnames if not d.startswith(".") and d not in skip_dirs
                )
                for d in dirnames:
                    p = cur / d
                    rel_path = p.relative_to(root).as_posix()
                    scanned += 1
                    if not q_lower or q_lower in rel_path.lower():
                        score = 0 if not q_lower else (0 if d.lower().startswith(q_lower) else 1)
                        scored.append(
                            (
                                score,
                                {
                                    "kind": "file",
                                    "ref": rel_path,
                                    "label": rel_path,
                                    "description": "folder",
                                    "icon": "folder",
                                    "group": "files",
                                    "metadata": {"entry_kind": "dir", "size_bytes": 0},
                                },
                            )
                        )
                    if scanned >= max_scan:
                        break
                for f in sorted(filenames):
                    if f.startswith("."):
                        continue
                    p = cur / f
                    rel_path = p.relative_to(root).as_posix()
                    scanned += 1
                    if not q_lower or q_lower in rel_path.lower():
                        try:
                            size = p.stat().st_size
                        except OSError:
                            size = 0
                        score = (
                            0
                            if not q_lower
                            else (
                                0
                                if f.lower().startswith(q_lower)
                                else (1 if q_lower in f.lower() else 2)
                            )
                        )
                        scored.append(
                            (
                                score,
                                {
                                    "kind": "file",
                                    "ref": rel_path,
                                    "label": rel_path,
                                    "description": "file",
                                    "icon": "description",
                                    "group": "files",
                                    "metadata": {"entry_kind": "file", "size_bytes": size},
                                },
                            )
                        )
                    if scanned >= max_scan:
                        break
                if scanned >= max_scan:
                    break
        scored.sort(key=lambda pair: (pair[0], pair[1]["label"].lower()))
        return [it for _, it in scored[:limit]]

    def _mention_thread_snippet(self, tid: str) -> str:
        live = self.threads.get(tid)
        if live is not None:
            segs = live.engine.segments()
            for s in reversed(segs):
                if getattr(s, "summary", ""):
                    return str(s.summary).strip().replace("\n", " ")[:140]
        for ev in reversed(self.store.events_since(tid, 0)):
            kind = ev.get("event")
            payload = ev.get("payload") or {}
            if kind == "item.completed":
                ik = payload.get("kind")
                if ik == "folded_segment":
                    seg = payload.get("segment") or {}
                    if seg.get("summary"):
                        return str(seg["summary"]).strip().replace("\n", " ")[:140]
                elif ik == "assistant_message" and payload.get("text"):
                    return str(payload["text"]).strip().replace("\n", " ")[:140]
        return ""

    def _mention_discover_conversations(self, query: str, limit: int) -> list[dict[str, Any]]:
        q_lower = query.lower()
        rows = self.store.list_threads(limit=max(limit * 2, 30))
        items: list[dict[str, Any]] = []
        for row in rows:
            tid = str(row.get("thread_id") or "")
            if not tid:
                continue
            title = str(row.get("title") or tid)
            ws = str(row.get("workspace_root") or "")
            snippet = self._mention_thread_snippet(tid)
            if q_lower and q_lower not in f"{tid} {title} {ws} {snippet}".lower():
                continue
            items.append(
                {
                    "kind": "conversation",
                    "ref": tid,
                    "label": title,
                    "description": snippet or Path(ws).name or tid,
                    "icon": "forum",
                    "group": "conversations",
                    "metadata": {
                        "thread_id": tid,
                        "workspace_root": ws,
                        "updated_at": row.get("updated_at"),
                        "model": row.get("model"),
                    },
                }
            )
            if len(items) >= limit:
                break
        return items

    def _mention_discover_archive(
        self, thread_id: str | None, query: str, limit: int
    ) -> list[dict[str, Any]]:
        if not thread_id:
            return []
        steps = self.archive.list_steps(thread_id)
        if not steps:
            return []
        entries = self.archive.get_steps(thread_id, steps[-max(limit * 2, 20) :], limit_bytes=160)
        q_lower = query.lower()
        items: list[dict[str, Any]] = []
        for ent in reversed(entries):
            sid = int(ent.get("step_id") or 0)
            ref = f"step_{sid}"
            cmds = [str(c) for c in (ent.get("commands") or [])]
            preview = str(ent.get("content") or "").strip().replace("\n", " ")[:120]
            desc = (cmds[0] if cmds else preview) or f"archived step {sid}"
            if q_lower and q_lower not in f"{ref} step {sid} {desc}".lower():
                continue
            items.append(
                {
                    "kind": "archive_step",
                    "ref": ref,
                    "label": f"Step {sid}",
                    "description": desc,
                    "icon": "inventory_2",
                    "group": "archive",
                    "metadata": {
                        "thread_id": thread_id,
                        "step_id": sid,
                        "commands": cmds,
                        "exit_code": ent.get("exit_code"),
                    },
                }
            )
            if len(items) >= limit:
                break
        return items

    def _mention_discover_plugins(
        self, query: str, limit: int
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        from ...plugins.manifest import load_manifest

        providers = list(self.plugin_host.list_mention_providers())
        prefixes_by_pid: dict[str, list[str]] = {}
        for prov in providers:
            pid = str(prov.get("plugin_id") or "")
            pfx = str(prov.get("prefix") or "")
            if pid and pfx:
                prefixes_by_pid.setdefault(pid, []).append(pfx)

        q_lower = query.lower()
        installed_records = self.marketplace.list_installed()
        installed_map = {str(r.get("plugin_id") or ""): r for r in installed_records}

        plugin_items: list[dict[str, Any]] = []
        for rec in installed_records:
            if not rec.get("enabled", True):
                continue
            pid = str(rec.get("plugin_id") or "")
            if not pid:
                continue
            name = str(rec.get("name") or pid)
            desc = str(rec.get("description") or "")
            caps: list[str] = []
            inst_path = str(rec.get("install_path") or "")
            manifest_prefixes: list[str] = []
            if inst_path and Path(inst_path).exists():
                try:
                    man = load_manifest(Path(inst_path))
                    name = man.plugin.name or name
                    desc = man.plugin.description or desc
                    caps = man.capability_names()
                    manifest_prefixes = [
                        str(m.prefix)
                        for m in (getattr(man.capabilities, "mentions", None) or [])
                        if getattr(m, "prefix", "")
                    ]
                except Exception:  # noqa: BLE001
                    pass
            all_prefixes = sorted(set(prefixes_by_pid.get(pid, [])) | set(manifest_prefixes))
            if q_lower:
                hay = f"{pid} {name} {desc} {' '.join(all_prefixes)}".lower()
                if q_lower not in hay:
                    continue
            plugin_items.append(
                {
                    "kind": "plugin",
                    "ref": pid,
                    "label": name,
                    "description": desc,
                    "icon": "extension",
                    "group": "plugins",
                    "plugin_id": pid,
                    "prefix": all_prefixes[0] if all_prefixes else None,
                    "metadata": {
                        "version": rec.get("version"),
                        "capabilities": caps,
                        "mention_prefixes": all_prefixes,
                    },
                }
            )
            if len(plugin_items) >= limit:
                break

        mkt_hints: list[dict[str, Any]] = []
        try:
            mkt = self.marketplace.search(query=query or None, capability="mentions", limit=limit)
            for mp in mkt.get("plugins") or []:
                pid = str(mp.get("id") or "")
                inst_rec = installed_map.get(pid)
                if inst_rec and inst_rec.get("enabled", True):
                    continue
                if (
                    q_lower
                    and q_lower not in f"{pid} {mp.get('name', '')} {mp.get('summary', '')}".lower()
                ):
                    continue
                mkt_hints.append(
                    {
                        "plugin_id": pid,
                        "name": str(mp.get("name") or pid),
                        "description": str(mp.get("summary") or ""),
                        "capabilities": list(mp.get("capabilities") or []),
                        "mention_prefixes": [],
                        "installed": bool(inst_rec),
                        "enabled": bool(inst_rec.get("enabled")) if inst_rec else False,
                        "source": mp.get("source"),
                    }
                )
        except Exception:  # noqa: BLE001
            pass

        return plugin_items, providers, mkt_hints

    async def _rpc_mention_search(self, params: dict[str, Any]) -> dict[str, Any]:
        st, tid, ws_root, extra_roots = self._mention_context(params)
        scope = str(params.get("scope") or "all").strip().lower()
        if scope not in self._MENTION_SCOPES:
            raise invalid_params(f"invalid mention search scope: {scope!r}")
        explicit_prefix = str(params.get("prefix") or "").strip().lstrip("@").lower()
        explicit_plugin_id = str(params.get("plugin_id") or "").strip() or None
        query = str(params.get("query") or "").strip()
        limit = max(1, min(100, int(params.get("limit", 25) or 25)))

        await self._ensure_stable_plugins_loaded()
        providers = list(self.plugin_host.list_mention_providers())

        matched_prefix: str | None = explicit_prefix or None
        sub_query = query
        if scope == "all" and not matched_prefix and query:
            q_strip = query.lstrip("@")
            if ":" in q_strip:
                cand_pfx, _, rest_q = q_strip.partition(":")
                cand_clean = cand_pfx.strip().lower()
                if any(str(p.get("prefix") or "").lower() == cand_clean for p in providers):
                    matched_prefix = cand_clean
                    sub_query = rest_q.strip()
        elif scope == "plugin_provider" and matched_prefix:
            q_strip = query.lstrip("@")
            if q_strip.lower().startswith(f"{matched_prefix}:"):
                sub_query = q_strip.split(":", 1)[1].strip()

        if scope == "plugin_provider" or matched_prefix is not None:
            provider_items: list[dict[str, Any]] = []
            for prov in providers:
                pid = str(prov.get("plugin_id") or "")
                pfx = str(prov.get("prefix") or "").lower()
                if matched_prefix and pfx != matched_prefix:
                    continue
                if explicit_plugin_id and pid != explicit_plugin_id:
                    continue
                raw_items = await self.plugin_host.search_mentions(
                    pid,
                    pfx,
                    sub_query,
                    limit=limit,
                    thread_id=tid or "",
                    workspace_root=ws_root,
                )
                for raw in raw_items:
                    item_id = str(raw.get("id") or raw.get("ref") or "")
                    if not item_id:
                        continue
                    provider_items.append(
                        {
                            "kind": str(raw.get("kind") or "plugin_item"),
                            "ref": item_id,
                            "id": item_id,
                            "label": str(raw.get("label") or item_id),
                            "description": str(raw.get("description") or ""),
                            "icon": str(raw.get("icon") or prov.get("icon") or "extension"),
                            "group": "plugin_provider",
                            "plugin_id": pid,
                            "prefix": pfx,
                            "metadata": dict(raw.get("metadata") or {}),
                        }
                    )
            return {
                "scope": "plugin_provider",
                "query": sub_query,
                "prefix": matched_prefix,
                "items": provider_items[:limit],
                "groups": {"plugin_provider": provider_items[:limit]},
                "providers": providers,
                "marketplace_hints": [],
            }

        groups: dict[str, list[dict[str, Any]]] = {}
        flat: list[dict[str, Any]] = []
        q_lower = query.lower()

        if scope in ("all", "files"):
            files = await self._mention_discover_files(st, ws_root, extra_roots, query, limit)
            groups["files"] = files
            flat.extend(files)
        if scope in ("all", "rules"):
            rules = [
                r
                for r in self._mention_discover_rules(ws_root)
                if not q_lower or q_lower in f"{r['ref']} {r['label']} {r['description']}".lower()
            ][:limit]
            groups["rules"] = rules
            flat.extend(rules)
        if scope in ("all", "conversations"):
            convs = self._mention_discover_conversations(query, limit)
            groups["conversations"] = convs
            flat.extend(convs)
        if scope in ("all", "skills"):
            skills = [
                s
                for s in self._mention_discover_skills(ws_root)
                if not q_lower or q_lower in f"{s['ref']} {s['label']} {s['description']}".lower()
            ][:limit]
            groups["skills"] = skills
            flat.extend(skills)
        if scope in ("all", "archive"):
            arch = self._mention_discover_archive(tid, query, limit)
            groups["archive"] = arch
            flat.extend(arch)

        mkt_hints: list[dict[str, Any]] = []
        if scope in ("all", "plugins"):
            plugs, _, mkt_hints = self._mention_discover_plugins(query, limit)
            groups["plugins"] = plugs
            flat.extend(plugs)

        return {
            "scope": scope,
            "query": query,
            "prefix": None,
            "items": flat[: limit * 3 if scope == "all" else limit],
            "groups": groups,
            "providers": providers,
            "marketplace_hints": mkt_hints,
        }
