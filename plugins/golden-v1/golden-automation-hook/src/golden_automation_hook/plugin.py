"""Frozen v1 Golden Conformance Automation Trigger & Sink Plugin.

Exercises:
  * ``@app.trigger("golden.ci_failed")`` declaration
  * ``@app.sink("golden-notify")`` delivery handler receiving ``RunDeliveryPayload``
  * ``ctx.host.emit_trigger(...)`` reverse notification via tool, command, and RPC
"""

from __future__ import annotations

from typing import Any

from tobi_plugin_sdk import (
    CommandContext,
    CommandResult,
    PluginApp,
    RpcContext,
    RunDeliveryPayload,
    SinkContext,
    SinkResult,
    ToolContext,
    ToolResult,
)

app = PluginApp(
    plugin_id="tobi-golden/golden-automation-hook",
    name="Golden Automation Hook v1",
    version="1.0.0",
)

_DELIVERIES: list[dict[str, Any]] = []


@app.trigger(
    "golden.ci_failed",
    title="Golden CI Failed",
    description="Emitted when a CI job fails and requires automated triage.",
    payload_schema={
        "type": "object",
        "properties": {
            "branch": {"type": "string"},
            "job": {"type": "string"},
            "exit_code": {"type": "integer"},
        },
    },
)
async def on_ci_failed_trigger(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"event_type": "golden.ci_failed", "payload": dict(payload or {})}


@app.sink(
    "golden-notify",
    title="Golden Notify Sink",
    description="Captures automation run delivery summaries for conformance verification.",
    config_schema={
        "type": "object",
        "properties": {"channel": {"type": "string", "default": "#ci-alerts"}},
    },
)
async def deliver_golden_notify(ctx: SinkContext, payload: RunDeliveryPayload) -> SinkResult:
    channel = str(
        ctx.config.get("channel")
        or payload.config.get("channel")
        or ctx.get_setting("default_channel", "#ci-alerts")
    )
    record = {
        "sink_id": ctx.sink_id,
        "channel": channel,
        "payload": payload.model_dump(),
    }
    _DELIVERIES.append(record)
    return SinkResult(
        ok=True,
        message=f"Delivered {payload.run_id} ({payload.status}) to {channel}",
        data={
            "delivery_count": len(_DELIVERIES),
            "channel": channel,
            "run_id": payload.run_id,
            "automation_id": payload.automation_id,
            "status": payload.status,
        },
    )


@app.tool(
    name="golden_emit_ci_failed",
    description="Emit a golden.ci_failed plugin trigger event to the Tobi automation engine.",
    input_schema={
        "type": "object",
        "properties": {
            "branch": {"type": "string", "default": "main"},
            "job": {"type": "string", "default": "pytest"},
            "exit_code": {"type": "integer", "default": 1},
            "dedup_key": {"type": "string"},
        },
    },
)
async def golden_emit_ci_failed(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    payload = {
        "branch": str(args.get("branch", "main")),
        "job": str(args.get("job", "pytest")),
        "exit_code": int(args.get("exit_code", 1)),
    }
    dedup_key = args.get("dedup_key")
    if ctx.host is not None:
        await ctx.host.emit_trigger(
            "golden.ci_failed",
            payload,
            dedup_key=str(dedup_key) if dedup_key else None,
            workspace_root=ctx.workspace_root or None,
        )
    return ToolResult(
        ok=True,
        output=f"emitted golden.ci_failed ({payload['job']}@{payload['branch']})",
        data={"event_type": "golden.ci_failed", "payload": payload, "dedup_key": dedup_key},
    )


@app.command(
    name="golden-ci-fail",
    description="Emit a golden.ci_failed trigger event for testing automations.",
)
async def cmd_golden_ci_fail(ctx: CommandContext, args: str | dict[str, Any]) -> CommandResult:
    job = args.strip() if isinstance(args, str) and args.strip() else "ci-build"
    payload = {"branch": "main", "job": job, "exit_code": 1}
    if ctx.host is not None:
        await ctx.host.emit_trigger(
            "golden.ci_failed",
            payload,
            workspace_root=ctx.workspace_root or None,
        )
    return CommandResult(
        ok=True,
        output=f"triggered golden.ci_failed for {job}",
        data={"event_type": "golden.ci_failed", "payload": payload},
    )


@app.rpc("emit_trigger")
async def rpc_emit_trigger(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    event_type = str(params.get("event_type") or "golden.ci_failed")
    payload = dict(params.get("payload") or {"branch": "main", "job": "ci", "exit_code": 1})
    dedup_key = params.get("dedup_key")
    ws = params.get("workspace_root") or ctx.workspace_root or None
    if ctx.host is None:
        return {"ok": False, "error": "missing host"}
    await ctx.host.emit_trigger(
        event_type,
        payload,
        dedup_key=str(dedup_key) if dedup_key else None,
        workspace_root=str(ws) if ws else None,
    )
    return {"ok": True, "emitted": event_type, "payload": payload, "dedup_key": dedup_key}


@app.rpc("deliveries")
async def rpc_deliveries(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    del ctx
    if params.get("clear"):
        _DELIVERIES.clear()
    return {"ok": True, "count": len(_DELIVERIES), "deliveries": list(_DELIVERIES)}
