"""Frozen v1 Golden Conformance WebView Plugin.

Serves a pre-built zero-Node static ``ui_dist/`` bundle over ``/plugin-ui/...``
and handles ``ext.tobi-golden.golden-ui-webview.*`` RPCs sent via the
``window.postMessage`` Tobi UI Bridge v1.
"""

from __future__ import annotations

from typing import Any

from tobi_plugin_sdk import PluginApp, RpcContext

app = PluginApp(
    plugin_id="tobi-golden/golden-ui-webview",
    name="Golden WebView UI v1",
    version="1.0.0",
)


@app.rpc("graph")
async def rpc_graph(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "plugin_id": ctx.plugin_id,
        "thread_id": params.get("thread_id") or ctx.thread_id,
        "nodes": [
            {"id": "kernel", "label": "ServerKernel", "kind": "core"},
            {"id": "host", "label": "tobi-plugin-host", "kind": "sandbox"},
            {"id": "webview", "label": "SandboxedWebview", "kind": "ui"},
        ],
        "edges": [
            {"from": "kernel", "to": "host", "protocol": "plugin_api=1"},
            {"from": "webview", "to": "kernel", "protocol": "postMessage/tobi:rpc"},
        ],
    }


@app.rpc("ping")
async def rpc_ping(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "pong": True,
        "plugin_id": ctx.plugin_id,
        "thread_id": ctx.thread_id,
        "echo": dict(params),
    }
