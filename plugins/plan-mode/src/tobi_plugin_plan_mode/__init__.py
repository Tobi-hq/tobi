"""Plan Mode native plugin for Tobi.

Maintains a structured, ordered task checklist (plan steps) and emits
deterministic ``GoalSignalProvider`` signals — goal boundaries and
``done`` / ``active`` / ``abandoned`` transitions — *without* spending extra
segmentation LLM calls.

The signal shapes emitted here follow the ``GoalSignalProvider`` seam
(``packages/tobi-core/src/tobi_core/seams.py``): ``signals() -> list[dict]``
where each dict may carry a goal boundary marker and per-step status hints that
the ``ContextEngine`` folds into ``ContextSegment`` (status/boundary) decisions.

The plugin registers through the documented ``PluginContext`` API:

    async def apply(ctx: PluginContext) -> None:
        ctx.register_goal_signal_provider(provider)
        ctx.register_tool_provider(provider)
        ctx.register_hook(event, middleware)
        ctx.on_close(cleanup)

If ``tobi_harness.plugins.scope`` is importable it is imported for typing only;
this module is otherwise duck-typed against that documented surface so it works
before the harness package ships.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

__all__ = [
    "PlanStep",
    "PlanState",
    "PlanModeProvider",
    "PlanModeToolProvider",
    "PlanModePlugin",
    "apply",
]

StepStatus = Literal["pending", "active", "done", "abandoned"]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class PlanStep:
    """A single structured task step in a Plan Mode checklist."""

    index: int
    title: str
    status: StepStatus = "pending"
    detail: str = ""
    # Ledger step numbers (TurnMeta.step) this plan step covers.
    steps: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "steps": list(self.steps),
        }


@dataclass
class PlanState:
    """Ordered checklist plus the derived goal-boundary bookkeeping."""

    goal: str = ""
    steps: list[PlanStep] = field(default_factory=list)
    closed: bool = False

    # -- mutation helpers ---------------------------------------------------
    def add_step(self, title: str, *, detail: str = "") -> PlanStep:
        step = PlanStep(index=len(self.steps) + 1, title=title, detail=detail)
        self.steps.append(step)
        return step

    def set_status(self, index: int, status: StepStatus) -> PlanStep:
        step = self._get(index)
        if status == "active":
            # Only one active step at a time; demote any other active step to
            # pending so transitions stay deterministic.
            for other in self.steps:
                if other is not step and other.status == "active":
                    other.status = "pending"
        step.status = status
        return step

    def attach_steps(self, index: int, steps: list[int]) -> PlanStep:
        step = self._get(index)
        for s in steps:
            if s not in step.steps:
                step.steps.append(s)
        return step

    def current(self) -> PlanStep | None:
        for step in self.steps:
            if step.status == "active":
                return step
        return None

    def next_pending(self) -> PlanStep | None:
        for step in self.steps:
            if step.status == "pending":
                return step
        return None

    def is_complete(self) -> bool:
        return bool(self.steps) and all(s.status in ("done", "abandoned") for s in self.steps)

    def _get(self, index: int) -> PlanStep:
        if not (1 <= index <= len(self.steps)):
            raise IndexError(f"plan step index out of range: {index}")
        return self.steps[index - 1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "closed": self.closed,
            "complete": self.is_complete(),
            "steps": [s.to_dict() for s in self.steps],
        }


class PlanModeProvider:
    """``GoalSignalProvider`` that turns plan steps into goal signals.

    Emits, per call to :meth:`signals`:

    - a ``goal_boundary`` signal when a new goal starts (first plan step) or
      when a step flips to ``active`` (a new sub-goal boundary), carrying the
      covered ledger steps so the engine can segment deterministically;
    - ``status`` hints mapping plan-step states to ContextSegment statuses
      (``done`` / ``active`` / ``abandoned``) deterministically.

    Signals are drained (returned once) to keep emission monotonic and avoid
    re-emitting the same boundary on every turn.
    """

    def __init__(self, state: PlanState) -> None:
        self._state = state
        self._pending: list[dict[str, Any]] = []

    # -- producer side (called by the plugin/tools) -------------------------
    def notify_boundary(self, *, reason: str, steps: list[int] | None = None) -> None:
        self._pending.append(
            {
                "type": "goal_boundary",
                "reason": reason,
                "goal": self._state.goal,
                "steps": list(steps or []),
                "ts": _utc_now_iso(),
            }
        )

    def notify_status(self, index: int, status: StepStatus, *, steps: list[int]) -> None:
        step = self._state.steps[index - 1] if 0 < index <= len(self._state.steps) else None
        self._pending.append(
            {
                "type": "status",
                "index": index,
                "title": step.title if step else "",
                "status": status,
                "steps": list(steps),
                "ts": _utc_now_iso(),
            }
        )

    # -- GoalSignalProvider protocol ---------------------------------------
    def signals(self) -> list[dict[str, Any]]:
        out, self._pending = self._pending, []
        return out

    # -- introspection ------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        return self._state.to_dict()


class PlanModeToolProvider:
    """Exposes plan-management tools to the ToolRegistry seam.

    Tools: ``plan.set`` (define the ordered checklist), ``plan.step`` (set a
    step's status), ``plan.status`` (inspect). All are pure (no I/O) and emit
    provider signals as a side effect.
    """

    def __init__(self, state: PlanState, provider: PlanModeProvider) -> None:
        self._state = state
        self._provider = provider

    def schema(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "plan.set",
                "description": "Define/replace the ordered Plan Mode checklist.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "goal": {"type": "string"},
                        "steps": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["steps"],
                },
            },
            {
                "name": "plan.step",
                "description": "Set the status of a plan step (pending/active/done/abandoned).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer"},
                        "status": {
                            "type": "string",
                            "enum": ["pending", "active", "done", "abandoned"],
                        },
                        "steps": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["index", "status"],
                },
            },
            {
                "name": "plan.status",
                "description": "Return the current Plan Mode checklist.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def dispatch(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "plan.set":
            return self._set(args)
        if name == "plan.step":
            return self._step(args)
        if name == "plan.status":
            return {"ok": True, "plan": self._state.to_dict()}
        raise KeyError(f"unknown plan-mode tool: {name}")

    # -- tool implementations ----------------------------------------------
    def _set(self, args: dict[str, Any]) -> dict[str, Any]:
        titles = list(args.get("steps") or [])
        self._state.goal = str(args.get("goal", self._state.goal))
        self._state.steps = [PlanStep(index=i + 1, title=str(t)) for i, t in enumerate(titles)]
        self._state.closed = False
        self._provider.notify_boundary(reason="plan_defined")
        return {"ok": True, "plan": self._state.to_dict()}

    def _step(self, args: dict[str, Any]) -> dict[str, Any]:
        index = int(args["index"])
        status: StepStatus = args["status"]  # type: ignore[assignment]
        steps = [int(s) for s in (args.get("steps") or [])]
        if steps:
            self._state.attach_steps(index, steps)
        step = self._state.set_status(index, status)
        if status == "active":
            self._provider.notify_boundary(reason=f"step_active:{index}", steps=step.steps)
        self._provider.notify_status(index, status, steps=list(step.steps))
        if self._state.is_complete():
            self._state.closed = True
        return {"ok": True, "step": step.to_dict(), "plan": self._state.to_dict()}


class PlanModePlugin:
    """Bundles state, provider, and tools; wires them into a ``PluginContext``."""

    def __init__(self, goal: str = "") -> None:
        self.state = PlanState(goal=goal)
        self.provider = PlanModeProvider(self.state)
        self.tools = PlanModeToolProvider(self.state, self.provider)
        self._closed = False

    async def apply(self, ctx: Any) -> None:
        """Register everything through the documented ``PluginContext`` API."""
        _register(self, ctx)

    def close(self) -> None:
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed


def _register(plugin: PlanModePlugin, ctx: Any) -> None:
    """Wire a plugin into a ctx exposing the documented registration API.

    Kept dependency-free / duck-typed so it works against the real
    ``tobi_harness.plugins.scope.PluginContext`` once available, and against the
    minimal fake contexts used in tests.
    """
    ctx.register_goal_signal_provider(plugin.provider)
    ctx.register_tool_provider(plugin.tools)
    ctx.register_hook("tools/pre-execute", _make_pre_execute_hook(plugin))
    ctx.on_close(plugin.close)


def _make_pre_execute_hook(plugin: PlanModePlugin):
    """Return a middleware that attaches ledger steps to the active plan step."""

    async def pre_execute(thread: Any, turn: Any, tool_name: str, args: dict[str, Any]):
        step_no = getattr(turn, "step", None)
        if step_no is None and isinstance(turn, dict):
            step_no = turn.get("step")
        current = plugin.state.current()
        if (
            current is not None
            and step_no is not None
            and tool_name
            not in {
                "plan.set",
                "plan.step",
                "plan.status",
            }
        ):
            plugin.state.attach_steps(current.index, [int(step_no)])
        # Never blocks; returning None lets the waterfall continue.
        return None

    return pre_execute


async def apply(ctx: Any, *, goal: str = "") -> PlanModePlugin:
    """Plugin entry point (``tobi.plugins`` ``plan-mode``).

    Creates a fresh plugin instance, registers it via ``ctx`` and returns it so
    callers/tests can introspect the state. Returns are optional for real
    ``PluginScope`` loaders, which ignore the result.
    """
    plugin = PlanModePlugin(goal=goal)
    await plugin.apply(ctx)
    return plugin
