"""Tests for read-only thread metadata RPC (`thread.get` / `thread.list`) and SDK keybinding decl."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from unittest import TestCase

from tobi_plugin_sdk import KeybindingDecl, parse_manifest_dict

from tobi_harness.errors import RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class TestThreadReadMetadataAndSdkKeybindings(TestCase):
    def test_thread_get_and_list_return_readonly_metadata_without_secrets(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_str:
                tmp = Path(tmp_str)
                store = SessionStore(tmp / "sessions.sqlite")
                kernel = ServerKernel(
                    store=store,
                    archive=ArchiveStore(tmp / "archive"),
                    workspace_root=str(tmp),
                )
                try:
                    created = await kernel.handle_rpc(
                        "thread.create",
                        {"workspace_root": str(tmp), "title": "DeepSeek Compat"},
                    )
                    tid = created["thread_id"]

                    listed = await kernel.handle_rpc("thread.list", {"limit": 10})
                    assert len(listed["threads"]) >= 1
                    row = next(t for t in listed["threads"] if t["thread_id"] == tid)
                    assert row["title"] == "DeepSeek Compat"
                    assert row["workspace"] == row["workspace_root"]
                    assert "static_prefix" not in row
                    assert "sandbox_config" not in row

                    detail = await kernel.handle_rpc("thread.get", {"thread_id": tid})
                    assert detail["thread_id"] == tid
                    assert detail["title"] == "DeepSeek Compat"
                    assert detail["workspace"] == detail["workspace_root"]
                    assert "updated_at" in detail
                    assert "static_prefix" not in detail
                    assert "sandbox_config" not in detail

                    with self.assertRaises(RpcError):
                        await kernel.handle_rpc("thread.get", {"thread_id": "thr_missing"})
                finally:
                    await kernel.aclose()
                    store.close()

        asyncio.run(_run())

    def test_sdk_keybinding_decl_is_additive_in_plugin_api_v1(self) -> None:
        manifest = parse_manifest_dict(
            {
                "plugin": {
                    "id": "acme/compat",
                    "name": "Compat Layer",
                    "version": "0.1.0",
                    "tier": "stable",
                    "plugin_api": "1",
                },
                "capabilities": {
                    "frontend": {
                        "webview_slots": [
                            {
                                "id": "side",
                                "slot": "workbench.side_panel",
                                "title": "Compat",
                                "assets_dir": "ui_dist",
                            }
                        ],
                        "keybindings": [
                            {
                                "id": "toggle-panel",
                                "accelerator": "Ctrl+Shift+L",
                                "label": "Toggle Compat Panel",
                                "scope": "global",
                            }
                        ],
                    }
                },
                "permissions": {"rpc_read_thread": True},
            }
        )
        assert manifest.plugin.plugin_api == "1"
        assert manifest.permissions.rpc_read_thread is True
        assert manifest.capabilities.frontend is not None
        assert len(manifest.capabilities.frontend.keybindings) == 1
        kb = manifest.capabilities.frontend.keybindings[0]
        assert isinstance(kb, KeybindingDecl)
        assert kb.id == "toggle-panel"
        assert kb.accelerator == "Ctrl+Shift+L"

    def test_tool_result_cards_serialization_in_sdk_and_harness(self) -> None:
        from tobi_plugin_sdk import ToolResult as SdkToolResult
        from tobi_plugin_sdk import ToolResultCard, ToolResultCardAction

        from tobi_harness.tools.fs_tools import ToolResult as HarnessToolResult

        sdk_res = SdkToolResult(
            ok=True,
            output="exported",
            cards=[
                ToolResultCard(
                    kind="file_card",
                    title="report.xlsx",
                    subtitle="6.8 KB",
                    path="demo/report.xlsx",
                    action=ToolResultCardAction(
                        type="open_side_panel",
                        plugin_id="tobi-official/dsh-compat",
                        view_id="sidebar",
                        params={"tab": "dsh-univer-office", "contentId": "u-1"},
                    ),
                )
            ],
        )
        dumped = sdk_res.model_dump()
        assert len(dumped["cards"]) == 1
        assert dumped["cards"][0]["action"]["params"]["contentId"] == "u-1"

        harness_res = HarnessToolResult(
            ok=True,
            output="exported",
            tool_name="univer_export",
            cards=dumped["cards"],
        ).to_dict()
        assert harness_res["cards"] == dumped["cards"]
