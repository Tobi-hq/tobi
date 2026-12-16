"""Frozen v1 Golden Conformance Backend Plugin.

Exercises:
  * ``@app.tool`` with schema, settings lookup, and streaming progress chunk
  * ``@app.command`` with alias support and settings lookup
  * ``@app.rpc`` under ``ext.tobi-golden.golden-backend.*``
  * ``[settings]`` configuration updates and ``[secrets]`` allowlisted injection
  * Permission-gated ``ctx.host.read_thread``
"""

from __future__ import annotations

import hashlib
import os
from typing import Any

from tobi_plugin_sdk import (
    CommandContext,
    CommandResult,
    MentionContent,
    MentionContext,
    MentionItem,
    PluginApp,
    RpcContext,
    ToolContext,
    ToolResult,
)

app = PluginApp(
    plugin_id="tobi-golden/golden-backend",
    name="Golden Backend v1",
    version="1.0.0",
)


@app.tool(
    name="golden_echo",
    description="Echo a message with the configured greeting prefix and repeat count.",
    input_schema={
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "Message to echo."},
            "repeat": {"type": "integer", "minimum": 1, "default": 1},
        },
        "required": ["message"],
    },
)
async def golden_echo(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    greeting = str(ctx.get_setting("greeting", "hello"))
    max_repeat = max(1, int(ctx.get_setting("max_repeat", 3)))
    msg = str(args.get("message", ""))
    raw_repeat = int(args.get("repeat", 1))
    count = max(1, min(raw_repeat, max_repeat))
    body = " ".join([msg] * count).strip()
    output = f"{greeting}: {body}" if body else greeting

    if ctx.host is not None:
        await ctx.host.emit_stream_chunk(
            output,
            stream="progress",
            call_id=ctx.call_id or None,
            thread_id=ctx.thread_id or None,
        )

    return ToolResult(
        ok=True,
        output=output,
        data={
            "greeting": greeting,
            "message": msg,
            "repeat": count,
            "plugin_id": ctx.plugin_id,
            "thread_id": ctx.thread_id,
        },
    )


@app.tool(
    name="golden_secret_check",
    description="Verify allowlisted secret presence and host environment scrubbing without leaking values.",
    input_schema={"type": "object", "properties": {}},
)
async def golden_secret_check(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    del args
    token = ctx.get_secret("GOLDEN_API_TOKEN")
    scrubbed_keys = [
        k
        for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GITHUB_TOKEN")
        if k in os.environ
    ]
    digest_prefix = hashlib.sha256(token.encode("utf-8")).hexdigest()[:8] if token else None
    return ToolResult(
        ok=True,
        output="configured" if token else "unconfigured",
        data={
            "configured": token is not None,
            "token_len": len(token) if token else 0,
            "token_sha256_prefix": digest_prefix,
            "host_env_scrubbed": len(scrubbed_keys) == 0,
            "leaked_env_keys": scrubbed_keys,
        },
    )


@app.command(
    name="golden-ping",
    description="Respond with configured greeting and command arguments.",
    aliases=("gping",),
)
async def golden_ping(ctx: CommandContext, args: str | dict[str, Any]) -> CommandResult:
    greeting = str(ctx.get_setting("greeting", "hello"))
    arg_text = args if isinstance(args, str) else str(args or "")
    out = f"{greeting} pong {arg_text}".strip()
    return CommandResult(
        ok=True,
        output=out,
        data={
            "command": ctx.command,
            "args": arg_text,
            "greeting": greeting,
            "thread_id": ctx.thread_id,
        },
    )


@app.rpc("status")
async def rpc_status(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    del params
    return {
        "ok": True,
        "plugin_id": ctx.plugin_id,
        "greeting": str(ctx.get_setting("greeting", "hello")),
        "max_repeat": int(ctx.get_setting("max_repeat", 3)),
        "has_secret": ctx.get_secret("GOLDEN_API_TOKEN") is not None,
        "thread_id": ctx.thread_id,
    }


@app.rpc("echo")
async def rpc_echo(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "echo": dict(params),
        "greeting": str(ctx.get_setting("greeting", "hello")),
        "thread_id": ctx.thread_id,
    }


@app.rpc("thread_info")
async def rpc_thread_info(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    tid = str(params.get("thread_id") or ctx.thread_id or "")
    if not tid or ctx.host is None:
        return {"ok": False, "error": "missing thread_id or host"}
    info = await ctx.host.read_thread(tid)
    return {"ok": True, "thread": info}


@app.mention_provider(
    "golden",
    title="Golden Reference Items",
    description="Search and attach golden reference specs and settings via @golden:.",
    icon="auto_awesome",
)
class GoldenMentionProvider:
    """Reference ``@golden:`` mention provider for search + resolve conformance."""

    _CATALOG: list[dict[str, Any]] = [
        {
            "id": "golden:spec-v1",
            "label": "Golden Plugin API v1 Spec",
            "description": "Stable Tier plugin_api='1' wire contract summary",
            "icon": "description",
            "text": (
                "# Golden Plugin API v1\n"
                "Stable Tier plugins run inside tobi-plugin-host over JSON-RPC 2.0."
            ),
        },
        {
            "id": "golden:greeting-config",
            "label": "Golden Greeting Config",
            "description": "Current configured greeting setting for golden-backend",
            "icon": "tune",
        },
    ]

    async def search(self, ctx: MentionContext, query: str) -> list[MentionItem]:
        q = (query or "").strip().lower()
        results: list[MentionItem] = []
        for entry in self._CATALOG:
            haystack = f"{entry['id']} {entry['label']} {entry['description']}".lower()
            if q and q not in haystack:
                continue
            results.append(
                MentionItem(
                    id=entry["id"],
                    label=entry["label"],
                    description=entry["description"],
                    icon=entry["icon"],
                    kind="plugin_item",
                    prefix="golden",
                    metadata={"plugin_id": ctx.plugin_id},
                )
            )
        return results

    async def resolve(self, ctx: MentionContext, item_id: str) -> MentionContent:
        for entry in self._CATALOG:
            if entry["id"] != item_id:
                continue
            if item_id == "golden:greeting-config":
                greeting = str(ctx.get_setting("greeting", "hello"))
                max_repeat = int(ctx.get_setting("max_repeat", 3))
                body = f"greeting={greeting}, max_repeat={max_repeat}"
            else:
                body = str(entry["text"])
            return MentionContent(
                id=entry["id"],
                label=entry["label"],
                text=body,
                kind="plugin_item",
                truncated=False,
                metadata={"prefix": "golden", "thread_id": ctx.thread_id},
            )
        raise KeyError(f"Unknown golden mention item: {item_id!r}")
