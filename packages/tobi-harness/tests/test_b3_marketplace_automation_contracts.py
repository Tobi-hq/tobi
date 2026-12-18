"""Targeted regression tests for Batch 3 marketplace & automation RPC payloads (P2-2, P3-1)."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

from tobi_harness.automations.engine import AutomationEngine
from tobi_harness.automations.models import AutomationDefinition, ExecutionSpec, TriggerSpec
from tobi_harness.plugins.marketplace import MarketplaceManager
from tobi_harness.stores.session_store import SessionStore


def test_marketplace_search_and_detail_emit_source_alias_and_versions_list() -> None:
    """P2-2: search() and detail() emit both source and source_alias; detail returns list[str] versions."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        mgr = MarketplaceManager(home_dir=root)

        # Seed a cached marketplace index for alias 'official'
        cache_dir = mgr.marketplaces_dir / "official"
        cache_dir.mkdir(parents=True, exist_ok=True)
        index_data = {
            "schema_version": "1",
            "plugins": [
                {
                    "id": "acme/widget",
                    "name": "Acme Widget",
                    "publisher": "acme",
                    "summary": "Demo widget plugin",
                    "license": "Apache-2.0",
                    "trust_tier": "official",
                    "capabilities": ["frontend"],
                    "latest": "1.1.0",
                    "versions": {
                        "1.0.0": {
                            "plugin_api": "1",
                            "tier": "stable",
                            "permissions": {},
                            "source": {
                                "kind": "git",
                                "url": "https://example.invalid/widget.git",
                                "commit": "a" * 40,
                            },
                        },
                        "1.1.0": {
                            "plugin_api": "1",
                            "tier": "stable",
                            "permissions": {"fs_read": True},
                            "source": {
                                "kind": "git",
                                "url": "https://example.invalid/widget.git",
                                "commit": "b" * 40,
                            },
                        },
                    },
                }
            ],
        }
        (cache_dir / "index.json").write_text(json.dumps(index_data), encoding="utf-8")
        mgr.source_add(
            "official",
            "https://example.invalid/official.git",
            branch="main",
            sync=False,
        )

        search_res = mgr.search(query="widget")
        assert len(search_res["plugins"]) == 1
        entry = search_res["plugins"][0]
        assert entry["source"] == "official"
        assert entry["source_alias"] == "official"

        detail_res = mgr.detail("acme/widget", source="official")
        assert detail_res["source"] == "official"
        assert detail_res["source_alias"] == "official"
        assert detail_res["versions"] == ["1.0.0", "1.1.0"]
        assert detail_res["version_info"]["tier"] == "stable"


def test_automation_run_completed_emits_automation_name() -> None:
    """P3-1: automation.run.completed notification includes automation_name on success and failure."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        store = SessionStore(root / "sessions.db")
        emitted: list[tuple[str, dict[str, Any]]] = []
        try:
            engine = AutomationEngine(
                store=store,
                workspace_root=str(root),
                emit_event=lambda method, payload: emitted.append((method, payload)),
            )

            async def _run_cases() -> None:
                # 1) Normal read-only completion
                defn_ok = AutomationDefinition(
                    id="auto-nightly",
                    name="Nightly Summary",
                    prompt="Summarize changes",
                    trigger=TriggerSpec(kind="manual"),
                    execution=ExecutionSpec(sandbox_policy="read-only"),
                )
                engine.create(str(root), defn_ok.model_dump())
                await engine.trigger_run(defn_ok.id, wait=True)

                # 2) Mutating with required worktree in a non-git dir -> early failed completion
                defn_fail = AutomationDefinition(
                    id="auto-needs-git",
                    name="Needs Git Worktree",
                    prompt="Edit files",
                    trigger=TriggerSpec(kind="manual"),
                    execution=ExecutionSpec(
                        sandbox_policy="workspace-write",
                        worktree_isolation="required",
                    ),
                )
                engine.create(str(root), defn_fail.model_dump())
                await engine.trigger_run(defn_fail.id, wait=True)

            asyncio.run(_run_cases())
        finally:
            store.close()

        completed = [payload for method, payload in emitted if method == "automation.run.completed"]
        assert len(completed) == 2
        by_id = {c["automation_id"]: c for c in completed}
        assert by_id["auto-nightly"]["automation_name"] == "Nightly Summary"
        assert by_id["auto-nightly"]["status"] == "clean"
        assert by_id["auto-needs-git"]["automation_name"] == "Needs Git Worktree"
        assert by_id["auto-needs-git"]["status"] == "failed"
