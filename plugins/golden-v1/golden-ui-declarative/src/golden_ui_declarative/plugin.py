"""Frozen v1 Golden Conformance Declarative UI Plugin.

Exercises:
  * ``@app.view("counter-panel", slot="inspector_tab")`` returning ``PluginUiTree`` v1
  * Closed primitive builders (``stack``, ``row``, ``card``, ``badge``, ``key_value``,
    ``progress``, ``input_field``, ``select``, ``toggle``, ``button``, ``action_bar``,
    ``text``, ``divider``, ``table``)
  * Interactive ``on_action`` state transitions, ``UiEffect`` emission, and
    reactive ``ctx.host.notify_ui_updated`` push notifications.
"""

from __future__ import annotations

from typing import Any

from tobi_plugin_sdk import (
    PluginApp,
    PluginUiTree,
    UiActionEvent,
    UiActionResponse,
    UiEffect,
    ViewContext,
    action_bar,
    badge,
    button,
    card,
    divider,
    input_field,
    key_value,
    progress,
    row,
    select,
    stack,
    table,
    text,
    toggle,
)

app = PluginApp(
    plugin_id="tobi-golden/golden-ui-declarative",
    name="Golden Declarative UI v1",
    version="1.0.0",
)


@app.view("counter-panel", slot="inspector_tab", title="Golden Counter", icon="sparkles")
class CounterPanelView:
    """Stateful pure-Python interactive counter view."""

    def __init__(self) -> None:
        self._states: dict[str, dict[str, Any]] = {}

    def _get_state(self, thread_id: str | None) -> dict[str, Any]:
        key = thread_id or "__default__"
        if key not in self._states:
            self._states[key] = {
                "count": 0,
                "label": "golden",
                "mode": "standard",
                "verbose": False,
                "history": [],
            }
        return self._states[key]

    def _build_tree(self, ctx: ViewContext, st: dict[str, Any]) -> PluginUiTree:
        count = int(st["count"])
        pct = float(min(100, count * 10))
        history_rows = [[idx + 1, item] for idx, item in enumerate(st["history"][-5:])]

        root = stack(
            row(
                text(f"Counter: {count}", variant="title", id="counter-title"),
                badge(str(st["mode"]), tone="info", id="mode-badge"),
                gap=12,
            ),
            card(
                key_value(
                    {
                        "label": st["label"],
                        "count": count,
                        "verbose": st["verbose"],
                        "thread_id": ctx.thread_id or "global",
                    },
                    id="state-kv",
                ),
                progress(pct, max_value=100.0, label=f"{count}/10 steps", id="step-progress"),
                title="Live State",
                subtitle="Rendered purely in Python via PluginUiTree v1",
            ),
            divider(),
            input_field(
                "label",
                label="Label",
                value=str(st["label"]),
                placeholder="Enter a label",
            ),
            select(
                "mode",
                ["standard", "turbo"],
                label="Mode",
                value=str(st["mode"]),
            ),
            toggle(
                "verbose",
                label="Verbose telemetry",
                checked=bool(st["verbose"]),
            ),
            action_bar(
                button("increment", "Increment", variant="primary"),
                button("save", "Apply Form", variant="secondary"),
                button("push_update", "Push Reactive Update", variant="secondary"),
                button("reset", "Reset", variant="danger"),
            ),
            table(["#", "Event"], history_rows, id="history-table"),
            gap=10,
        )
        return PluginUiTree(
            view_id="counter-panel",
            title="Golden Counter",
            root=root,
            state={
                "count": count,
                "label": st["label"],
                "mode": st["mode"],
                "verbose": st["verbose"],
            },
        )

    async def render(self, ctx: ViewContext) -> PluginUiTree:
        st = self._get_state(ctx.thread_id)
        return self._build_tree(ctx, st)

    async def on_action(self, ctx: ViewContext, action: UiActionEvent) -> UiActionResponse:
        st = self._get_state(ctx.thread_id)
        vals = dict(action.values or {})

        if "label" in vals and vals["label"] is not None:
            st["label"] = str(vals["label"])
        if "mode" in vals and vals["mode"] in ("standard", "turbo"):
            st["mode"] = str(vals["mode"])
        if "verbose" in vals:
            st["verbose"] = bool(vals["verbose"])

        if action.action_id == "increment":
            step = int(vals.get("step", 2 if st["mode"] == "turbo" else 1))
            st["count"] = int(st["count"]) + step
            st["history"].append(f"increment(+{step}) -> {st['count']}")
            msg = f"Incremented to {st['count']}"
        elif action.action_id == "reset":
            st["count"] = 0
            st["history"].append("reset -> 0")
            msg = "Counter reset to 0"
        elif action.action_id == "push_update":
            st["count"] = int(st["count"]) + 1
            st["history"].append(f"push_update -> {st['count']}")
            tree = self._build_tree(ctx, st)
            if ctx.host is not None:
                await ctx.host.notify_ui_updated(
                    "counter-panel",
                    tree,
                    thread_id=ctx.thread_id,
                )
            return UiActionResponse(
                tree=tree,
                effects=[
                    UiEffect(kind="toast", payload={"message": f"Pushed update ({st['count']})"})
                ],
            )
        else:
            st["history"].append(f"{action.action_id}")
            msg = f"Applied {action.action_id}"

        tree = self._build_tree(ctx, st)
        return UiActionResponse(
            tree=tree,
            effects=[UiEffect(kind="toast", payload={"message": msg})],
        )
