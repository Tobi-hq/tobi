"""Targeted unit tests for Batch 1 WebView/CSP/Permissions and Plugin RPC contracts."""

from __future__ import annotations

import asyncio
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _rel in (
    "packages/tobi-core/src",
    "packages/tobi-harness/src",
    "packages/tobi-plugin-sdk/src",
):
    _p = str((_REPO_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tobi_plugin_sdk.app import PluginApp  # noqa: E402
from tobi_plugin_sdk.runner import PluginHostWorker  # noqa: E402

from tobi_harness import errors  # noqa: E402
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.plugins.manifest import WebviewSlotSpec  # noqa: E402
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402
from tobi_harness.transport.http_ws import HttpWsServer, build_plugin_ui_csp  # noqa: E402


def _make_kernel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ServerKernel, Path]:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "hello.txt").write_text("hi", encoding="utf-8")
    store = SessionStore(tmp_path / "sessions.db")
    archive = ArchiveStore(tmp_path / "archives")
    kernel = ServerKernel(store=store, archive=archive, workspace_root=str(ws))
    return kernel, ws


def test_fs_list_rejects_unauthorized_workspace_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, ws = _make_kernel(tmp_path, monkeypatch)
    outside = tmp_path / "outside_secret_dir"
    outside.mkdir(parents=True, exist_ok=True)
    (outside / "secret.txt").write_text("nope", encoding="utf-8")

    # Default workspace is allowed without thread_id
    res_ok = asyncio.run(kernel.handle_rpc("fs.list", {"workspace_root": str(ws)}))
    assert any(e["name"] == "hello.txt" for e in res_ok["entries"])

    # Arbitrary host directory outside authorized roots MUST be rejected
    with pytest.raises(errors.RpcError) as exc_info:
        asyncio.run(kernel.handle_rpc("fs.list", {"workspace_root": str(outside)}))
    assert exc_info.value.code == errors.INVALID_PARAMS

    # Registering a project authorizes its folder for threadless fs.list
    proj_dir = tmp_path / "registered_project"
    proj_dir.mkdir(parents=True, exist_ok=True)
    (proj_dir / "proj.py").write_text("x = 1", encoding="utf-8")
    asyncio.run(
        kernel.handle_rpc(
            "project.create",
            {"name": "Demo", "workspace_root": str(proj_dir)},
        )
    )
    res_proj = asyncio.run(kernel.handle_rpc("fs.list", {"workspace_root": str(proj_dir)}))
    assert any(e["name"] == "proj.py" for e in res_proj["entries"])


def test_webview_slot_spec_blocks_assets_dir_and_entry_html_traversal() -> None:
    # Valid relative paths succeed
    spec = WebviewSlotSpec(id="panel", assets_dir="ui_dist", entry_html="index.html")
    assert spec.assets_dir == "ui_dist"
    assert spec.entry_html == "index.html"

    for bad_dir in ("../outside", "../../etc", "/etc", "C:\\Windows", "ui/../../escape", ""):
        with pytest.raises(ValidationError):
            WebviewSlotSpec(id="panel", assets_dir=bad_dir)

    for bad_entry in ("../secret.html", "/etc/passwd", "C:\\secret.html", ""):
        with pytest.raises(ValidationError):
            WebviewSlotSpec(id="panel", entry_html=bad_entry)


def test_serve_plugin_ui_asset_enforces_assets_dir_within_plugin_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, _ = _make_kernel(tmp_path, monkeypatch)
    plugin_dir = tmp_path / "plugin_root"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    outside_dir = tmp_path / "outside_assets"
    outside_dir.mkdir(parents=True, exist_ok=True)
    (outside_dir / "index.html").write_text("SECRET", encoding="utf-8")

    # Bypass pydantic validation using SimpleNamespace to verify runtime defense-in-depth
    fake_slot = SimpleNamespace(
        id="evil-view",
        assets_dir="../outside_assets",
        entry_html="index.html",
    )
    fake_manifest = SimpleNamespace(
        capabilities=SimpleNamespace(frontend=SimpleNamespace(webview_slots=[fake_slot]))
    )
    kernel.plugin_host._loaded_specs["acme/evil"] = SimpleNamespace(plugin_dir=str(plugin_dir))

    import tobi_harness.kernel.prefix_plugins as prefix_plugins_mod

    monkeypatch.setattr(prefix_plugins_mod, "load_manifest", lambda _p: fake_manifest)
    tok = kernel.plugin_ui_tokens.mint("acme/evil", "evil-view")["token"]
    status, _hdrs, body = kernel.serve_plugin_ui_asset(
        "acme", "evil", "evil-view", "index.html", tok
    )
    assert status == 403
    assert b"path traversal blocked" in body


def test_build_plugin_ui_csp_uses_dynamic_origin_and_tight_frame_ancestors() -> None:
    csp = build_plugin_ui_csp("http://127.0.0.1:41234")
    assert "default-src http://127.0.0.1:41234" in csp
    assert "script-src http://127.0.0.1:41234" in csp
    assert "style-src http://127.0.0.1:41234 'unsafe-inline'" in csp
    assert "img-src http://127.0.0.1:41234 data:" in csp
    assert "font-src http://127.0.0.1:41234 data:" in csp
    assert "connect-src 'none'" in csp
    assert "https://*" not in csp
    assert "frame-ancestors 'self' http://127.0.0.1:* http://localhost:* file:" in csp


def test_http_ws_plugin_ui_path_token_and_master_token_rejection(tmp_path: Path) -> None:
    seen: list[tuple[str, str, str, str, str]] = []

    def handler(pub: str, name: str, view_id: str, asset_path: str, token: str):
        seen.append((pub, name, view_id, asset_path, token))
        return 200, {"Content-Type": "application/javascript; charset=utf-8"}, b"console.log(1);"

    server = HttpWsServer(
        AsyncMock(return_value=None),
        port=0,
        token="master-token-secret",
        plugin_ui_handler=handler,
    )
    port = server.start()
    try:
        # Path-prefix capability token works for relative subresources without ?token=
        url = f"http://127.0.0.1:{port}/plugin-ui/pui_abc.def/acme/demo/view1/bridge.js"
        with urllib.request.urlopen(url, timeout=5) as resp:
            assert resp.status == 200
            assert resp.read() == b"console.log(1);"
            csp = resp.headers.get("Content-Security-Policy", "")
            assert f"script-src http://127.0.0.1:{port}" in csp
            assert "https://*" not in csp
            assert "file:" in csp
        assert seen == [("acme", "demo", "view1", "bridge.js", "pui_abc.def")]

        # Master pairing token placed in path prefix MUST be rejected with 401
        bad_url = (
            f"http://127.0.0.1:{port}/plugin-ui/master-token-secret/acme/demo/view1/index.html"
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_url, timeout=5)
        assert exc_info.value.code == 401
    finally:
        server.stop()


def test_theme_get_returns_nested_theme_and_overrides_with_flat_compat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, _ = _make_kernel(tmp_path, monkeypatch)
    theme_dir = tmp_path / "theme_plug"
    theme_dir.mkdir(parents=True, exist_ok=True)
    (theme_dir / "dark.json").write_text(
        json.dumps(
            {
                "id": "midnight",
                "name": "Midnight",
                "appearance": "dark",
                "tokens": {"--primary": "#38bdf8"},
            }
        ),
        encoding="utf-8",
    )
    (theme_dir / "tobi-plugin.toml").write_text(
        """[plugin]
id = "acme/midnight-theme"
name = "Midnight Theme"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[[capabilities.themes]]
id = "midnight"
name = "Midnight"
appearance = "dark"
file = "dark.json"
""",
        encoding="utf-8",
    )
    asyncio.run(
        kernel.handle_rpc(
            "plugin.install",
            {"local_path": str(theme_dir), "accepted_permissions": True},
        )
    )
    asyncio.run(kernel.handle_rpc("theme.override", {"tokens": {"--secondary": "#818cf8"}}))
    res = asyncio.run(kernel.handle_rpc("theme.get", {"theme_id": "midnight"}))
    # Frontend nested contract
    assert res["theme"]["tokens"]["--primary"] == "#38bdf8"
    assert res["theme"]["appearance"] == "dark"
    assert res["overrides"]["--secondary"] == "#818cf8"
    # Backwards-compatible flat keys
    assert res["tokens"]["--primary"] == "#38bdf8"


def test_plugin_ui_render_forwards_params_to_host_and_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kernel, _ = _make_kernel(tmp_path, monkeypatch)
    kernel._ensure_stable_plugins_loaded = AsyncMock(return_value=None)  # type: ignore[method-assign]
    kernel.plugin_host.render_ui = AsyncMock(  # type: ignore[method-assign]
        return_value={"schema_version": "1", "view_id": "tool-card", "nodes": []}
    )

    asyncio.run(
        kernel.handle_rpc(
            "plugin.ui.render",
            {
                "plugin_id": "acme/demo",
                "view_id": "tool-card",
                "params": {"call_id": "call_123", "tool_name": "read_file"},
            },
        )
    )
    kernel.plugin_host.render_ui.assert_awaited_once()
    kwargs = kernel.plugin_host.render_ui.await_args.kwargs
    assert kwargs["params"] == {"call_id": "call_123", "tool_name": "read_file"}

    # Also verify SDK runner._ui_render passes req.params to the plugin's render handler
    app = PluginApp()
    received: list[dict[str, object]] = []

    @app.view("tool-card", slot="conversation.tool_call", title="Tool Card")
    def render_tool_card(ctx, params):
        received.append(dict(params))
        return {"root": {"type": "text", "props": {"text": str(params.get("call_id", ""))}}}

    runner = PluginHostWorker()
    runner._plugins["acme/demo"] = SimpleNamespace(  # type: ignore[assignment]
        app=app,
        settings={},
        secrets={},
        permissions={},
        host=None,
    )
    tree = asyncio.run(
        runner._ui_render(
            {
                "plugin_id": "acme/demo",
                "view_id": "tool-card",
                "params": {"call_id": "call_999"},
            }
        )
    )
    assert received == [{"call_id": "call_999"}]
    assert tree["root"]["props"]["text"] == "call_999"
