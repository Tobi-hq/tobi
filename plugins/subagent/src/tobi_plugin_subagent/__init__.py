"""Subagent native plugin for Tobi.

Mirrors subagent invocation boundaries as self-contained ``ContextSegment``s: every
subagent run is an isolated goal whose start/end maps to a ``goal_boundary`` and
whose lifecycle maps to ``done``/``abandoned`` statuses. These are surfaced through the
``GoalSignalProvider`` seam so the context engine can compact an entire subagent run
as one clean unit.

Also provides a subagent *profile registry* (named with model/effort/tool
presets) so the harness can launch isolated runs uniformly.

Registered through the documented ``PluginContext`` API:

    async def apply(ctx: PluginContext) -> None:
        ctx.register_goal_signal_provider(provider)
        ctx.register_tool_provider(provider)
        ctx.register_hook(event, middleware)
        ctx.on_close(cleanup)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

__all__ = [
    "SubagentProfile",
    "SubagentRun",
    "SubagentRegistry",
    "SubagentSignalProvider",
    "SubagentToolProvider",
    "SubagentPlugin",
    "DEFAULT_PROFILES",
    "apply",
]

RunStatus = Literal["running", "done", "abandoned"]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class SubagentProfile:
    """A named, isolated subagent configuration preset."""

    name: str
    description: str = ""
    model: str | None = None
    profile: str | None = None
    reasoning_effort: str | None = None
    allowed_tools: list[str] = field(default_factory=list)
    max_steps: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "model": self.model,
            "profile": self.profile,
            "reasoning_effort": self.reasoning_effort,
            "allowed_tools": list(self.allowed_tools),
            "max_steps": self.max_steps,
        }


DEFAULT_PROFILES: dict[str, SubagentProfile] = {
    "default": SubagentProfile(
        name="default", description="General-purpose isolated subagent run."
    ),
    "explore": SubagentProfile(
        name="explore",
        description="Read-only exploration / research subagent.",
        allowed_tools=["read_file", "grep", "glob", "archive", "read_conversation"],
    ),
    "edit": SubagentProfile(
        name="edit",
        description="Scoped editing subagent with write tools.",
        allowed_tools=["read_file", "apply_patch", "grep", "glob", "archive", "read_conversation"],
    ),
}


class SubagentRegistry:
    """Registry of named subagent profiles (register / get / list)."""

    def __init__(self) -> None:
        self._profiles: dict[str, SubagentProfile] = dict(DEFAULT_PROFILES)

    def register(self, profile: SubagentProfile) -> None:
        self._profiles[profile.name] = profile

    def get(self, name: str) -> SubagentProfile:
        if name not in self._profiles:
            raise KeyError(f"unknown subagent profile: {name}")
        return self._profiles[name]

    def names(self) -> list[str]:
        return sorted(self._profiles)

    def list(self) -> list[dict[str, Any]]:
        return [self._profiles[n].to_dict() for n in self.names()]

    def unregister(self, name: str) -> None:
        self._profiles.pop(name, None)


@dataclass
class SubagentRun:
    """An isolated subagent invocation mapped to one self-contained segment."""

    run_id: str
    profile: str
    goal: str = ""
    status: RunStatus = "running"
    start_step: int | None = None
    end_step: int | None = None
    parent_step: int | None = None
    raw_tokens: int = 0
    summary: str | None = None
    result: Any = None

    def to_segment_dict(self) -> dict[str, Any]:
        """Project this run into a ContextSegment-compatible dict.

        Keys match ``tobi_core.types.ContextSegment`` so a ContextEngine can ingest
        it directly (status maps 1:1; start/end default to parent step if the
        subagent did not report explicit ledger steps).
        """
        start = self.start_step if self.start_step is not None else (self.parent_step or 0)
        end = self.end_step if self.end_step is not None else (self.parent_step or start)
        status = {"running": "active", "done": "done", "abandoned": "abandoned"}[self.status]
        return {
            "id": f"subagent:{self.run_id}",
            "start_step": start,
            "end_step": end,
            "goal": self.goal or f"subagent {self.profile}",
            "status": status,
            "summary": self.summary,
            "raw_tokens": self.raw_tokens,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "profile": self.profile,
            "goal": self.goal,
            "status": self.status,
            "start_step": self.start_step,
            "end_step": self.end_step,
            "parent_step": self.parent_step,
            "raw_tokens": self.raw_tokens,
            "summary": self.summary,
            "result": self.result,
        }


class SubagentSignalProvider:
    """``GoalSignalProvider`` emitting one goal boundary per subagent run.

    Emits:
    - ``goal_boundary`` when a run starts (subagent_begin) and when it ends
      (subagent_end), scoped to that run's ledger steps;
    - ``status`` with the mapped ContextSegment status;
    - an embedded ``segment`` dict the engine can compact as a single unit.
    """

    def __init__(self) -> None:
        self._pending: list[dict[str, Any]] = []

    def emit_run(self, run: SubagentRun, *, event: str) -> None:
        seg = run.to_segment_dict()
        self._pending.append(
            {
                "type": "goal_boundary",
                "event": event,  # subagent_begin | subagent_end
                "run_id": run.run_id,
                "profile": run.profile,
                "goal": seg["goal"],
                "steps": [seg["start_step"], seg["end_step"]],
                "ts": _utc_now_iso(),
            }
        )
        self._pending.append(
            {
                "type": "status",
                "run_id": run.run_id,
                "status": seg["status"],
                "segment": seg,
                "ts": _utc_now_iso(),
            }
        )

    def signals(self) -> list[dict[str, Any]]:
        out, self._pending = self._pending, []
        return out


class SubagentPlugin:
    """Owns the registry, active runs, and signal provider for subagent runs."""

    def __init__(self, registry: SubagentRegistry | None = None) -> None:
        self.registry = registry or SubagentRegistry()
        self.provider = SubagentSignalProvider()
        self.runs: dict[str, SubagentRun] = {}
        self.tools = SubagentToolProvider(self)
        self._closed = False

    # -- run lifecycle ------------------------------------------------------
    def begin_run(
        self,
        run_id: str,
        *,
        profile: str = "default",
        goal: str = "",
        parent_step: int | None = None,
    ) -> SubagentRun:
        self.registry.get(profile)  # validate
        run = SubagentRun(run_id=run_id, profile=profile, goal=goal, parent_step=parent_step)
        self.runs[run_id] = run
        self.provider.emit_run(run, event="subagent_begin")
        return run

    def end_run(
        self,
        run_id: str,
        *,
        status: RunStatus = "done",
        end_step: int | None = None,
        raw_tokens: int | None = None,
        summary: str | None = None,
        result: Any = None,
    ) -> SubagentRun:
        run = self.runs[run_id]
        run.status = status
        if end_step is not None:
            run.end_step = end_step
        if raw_tokens is not None:
            run.raw_tokens = raw_tokens
        if summary is not None:
            run.summary = summary
        if result is not None:
            run.result = result
        self.provider.emit_run(run, event="subagent_end")
        return run

    def segments(self) -> list[dict[str, Any]]:
        return [r.to_segment_dict() for r in self.runs.values()]

    async def apply(self, ctx: Any) -> None:
        _register(self, ctx)

    def close(self) -> None:
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed


class SubagentToolProvider:
    """Exposes subagent tools to the ToolRegistry seam (registry + run control)."""

    def __init__(self, plugin: SubagentPlugin) -> None:
        self._plugin = plugin

    def schema(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "subagent.profiles",
                "description": "List available subagent profiles.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "subagent.begin",
                "description": "Start an isolated subagent run (returns run_id).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string"},
                        "profile": {"type": "string"},
                        "goal": {"type": "string"},
                        "parent_step": {"type": "integer"},
                    },
                    "required": ["run_id"],
                },
            },
            {
                "name": "subagent.end",
                "description": "Finish an isolated subagent run.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string"},
                        "status": {"type": "string", "enum": ["done", "abandoned"]},
                        "end_step": {"type": "integer"},
                        "raw_tokens": {"type": "integer"},
                        "summary": {"type": "string"},
                    },
                    "required": ["run_id"],
                },
            },
        ]

    def dispatch(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "subagent.profiles":
            return {"ok": True, "profiles": self._plugin.registry.list()}
        if name == "subagent.begin":
            run = self._plugin.begin_run(
                str(args["run_id"]),
                profile=str(args.get("profile", "default")),
                goal=str(args.get("goal", "")),
                parent_step=args.get("parent_step"),
            )
            return {"ok": True, "run": run.to_dict()}
        if name == "subagent.end":
            run = self._plugin.end_run(
                str(args["run_id"]),
                status=args.get("status", "done"),
                end_step=args.get("end_step"),
                raw_tokens=args.get("raw_tokens"),
                summary=args.get("summary"),
            )
            return {"ok": True, "run": run.to_dict()}
        raise KeyError(f"unknown subagent tool: {name}")


def _register(plugin: SubagentPlugin, ctx: Any) -> None:
    ctx.register_goal_signal_provider(plugin.provider)
    ctx.register_tool_provider(plugin.tools)
    ctx.register_hook("tools/post-execute", _make_post_execute_hook(plugin))
    ctx.on_close(plugin.close)


def _make_post_execute_hook(plugin: SubagentPlugin):
    """Record isolated subagent tool calls into the active run's ledger steps."""

    async def post_execute(thread: Any, turn: Any, tool_name: str, result: Any):
        step_no = getattr(turn, "step", None)
        if step_no is None and isinstance(turn, dict):
            step_no = turn.get("step")
        # Attach the ledger step to whichever run is currently running.
        if step_no is not None:
            for run in plugin.runs.values():
                if run.status == "running":
                    if run.start_step is None:
                        run.start_step = int(step_no)
                    run.end_step = int(step_no)
        return result

    return post_execute


async def apply(ctx: Any, *, registry: SubagentRegistry | None = None) -> SubagentPlugin:
    """Plugin entry point (``tobi.plugins`` ``subagent``)."""
    plugin = SubagentPlugin(registry=registry)
    await plugin.apply(ctx)
    return plugin
