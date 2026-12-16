"""Black-Eared Kite (黑耳鸢) Companion Pet & Hierarchical Slot Example.

Demonstrates:
  * ``conversation.composer.above`` WebView runway reacting to sanitized ``tobi:activity``
  * ``workbench.side_panel`` pure-Python Declarative UI control panel
  * ``conversation.tool_call`` keyed custom tool card (``slot_mode="keyed"``,
    ``slot_key="golden_echo"``)
  * ``ext.tobi-golden.golden-pet-tobi-kite.*`` RPCs for interactive pet feeding
"""

from __future__ import annotations

from typing import Any

from tobi_plugin_sdk import (
    PluginApp,
    PluginUiTree,
    RpcContext,
    UiActionEvent,
    UiActionResponse,
    UiEffect,
    ViewContext,
    action_bar,
    badge,
    button,
    card,
    divider,
    key_value,
    row,
    select,
    stack,
    text,
    toggle,
)

app = PluginApp(
    plugin_id="tobi-golden/golden-pet-tobi-kite",
    name="Golden Pet: Tobi Kite (黑耳鸢)",
    version="1.0.0",
)

_PET_STATE: dict[str, Any] = {
    "mood": "soaring",
    "treats_given": 0,
    "chirps": 0,
}


@app.rpc("state")
async def rpc_state(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    del params
    return {
        "ok": True,
        "plugin_id": ctx.plugin_id,
        "mood": _PET_STATE["mood"],
        "treats_given": _PET_STATE["treats_given"],
        "chirps": _PET_STATE["chirps"],
        "perch_mode": str(ctx.get_setting("perch_mode", "soar")),
        "show_telemetry_badge": bool(ctx.get_setting("show_telemetry_badge", True)),
    }


@app.rpc("feed")
async def rpc_feed(ctx: RpcContext, params: dict[str, Any]) -> dict[str, Any]:
    del params
    _PET_STATE["treats_given"] = int(_PET_STATE["treats_given"]) + 1
    _PET_STATE["mood"] = "happy"
    return {
        "ok": True,
        "plugin_id": ctx.plugin_id,
        "mood": _PET_STATE["mood"],
        "treats_given": _PET_STATE["treats_given"],
        "message": f"Tobi Kite happily caught treat #{_PET_STATE['treats_given']}!",
    }


@app.view(
    "kite-controls",
    slot="workbench.side_panel",
    slot_mode="list",
    order=60,
    default_pinned=False,
    title="Tobi Kite Companion",
    icon="pets",
)
class KiteControlsView:
    """Right-edge side panel for inspecting and interacting with the Black-Eared Kite."""

    def _build_tree(self, ctx: ViewContext) -> PluginUiTree:
        perch = str(ctx.get_setting("perch_mode", "soar"))
        show_kv = bool(ctx.get_setting("show_telemetry_badge", True))
        root = stack(
            row(
                text("Black-Eared Kite (黑耳鸢)", variant="title", id="kite-heading"),
                badge(str(_PET_STATE["mood"]), tone="info", id="kite-mood-badge"),
                gap=10,
            ),
            card(
                key_value(
                    {
                        "mood": _PET_STATE["mood"],
                        "treats_given": _PET_STATE["treats_given"],
                        "chirps": _PET_STATE["chirps"],
                        "perch_mode": perch,
                        "show_telemetry_badge": show_kv,
                    },
                    id="kite-stats",
                ),
                title="Companion Status",
                subtitle="Reacts automatically to sanitized tobi:activity pulses.",
            ),
            divider(),
            select("perch_mode", ["soar", "perch", "compact"], label="Posture", value=perch),
            toggle("show_telemetry_badge", label="Show KV hit badge", checked=show_kv),
            action_bar(
                button("feed", "Give Treat", variant="primary"),
                button("soar", "Soar", variant="secondary"),
                button("nap", "Rest / Perch", variant="secondary"),
            ),
            gap=10,
        )
        return PluginUiTree(
            view_id="kite-controls",
            title="Tobi Kite Companion",
            root=root,
            state={
                "mood": _PET_STATE["mood"],
                "treats_given": _PET_STATE["treats_given"],
                "perch_mode": perch,
                "show_telemetry_badge": show_kv,
            },
        )

    async def render(self, ctx: ViewContext) -> PluginUiTree:
        return self._build_tree(ctx)

    async def on_action(self, ctx: ViewContext, action: UiActionEvent) -> UiActionResponse:
        if action.action_id == "feed":
            _PET_STATE["treats_given"] = int(_PET_STATE["treats_given"]) + 1
            _PET_STATE["mood"] = "happy"
            msg = f"Fed Black-Eared Kite (treats={_PET_STATE['treats_given']})"
        elif action.action_id == "nap":
            _PET_STATE["mood"] = "napping"
            msg = "Black-Eared Kite is resting on the perch."
        elif action.action_id == "soar":
            _PET_STATE["mood"] = "soaring"
            msg = "Black-Eared Kite is soaring!"
        else:
            msg = f"Updated kite action: {action.action_id}"

        tree = self._build_tree(ctx)
        return UiActionResponse(
            tree=tree,
            effects=[UiEffect(kind="toast", payload={"message": msg})],
        )


@app.view(
    "golden-echo-tool-card",
    slot="conversation.tool_call",
    slot_mode="keyed",
    slot_key="golden_echo",
    order=50,
    title="Golden Echo Tool Card",
)
class GoldenEchoToolCardView:
    """Keyed custom tool_call renderer matched when ``tool_name == 'golden_echo'``."""

    async def render(self, ctx: ViewContext) -> PluginUiTree:
        return PluginUiTree(
            view_id="golden-echo-tool-card",
            title="Golden Echo Tool Card",
            handled=True,
            root=card(
                row(
                    badge("golden_echo", tone="info"),
                    text("Black-Eared Kite relayed golden_echo output"),
                    gap=8,
                ),
                key_value(
                    {
                        "slot": "conversation.tool_call",
                        "slot_mode": "keyed",
                        "slot_key": "golden_echo",
                        "thread_id": ctx.thread_id or "global",
                    }
                ),
                button("chirp", "Chirp", variant="secondary"),
                title="Golden Echo (Kite Custom Card)",
            ),
            state={"slot_key": "golden_echo", "chirps": _PET_STATE["chirps"]},
        )

    async def on_action(self, ctx: ViewContext, action: UiActionEvent) -> UiActionResponse:
        if action.action_id == "chirp":
            _PET_STATE["chirps"] = int(_PET_STATE["chirps"]) + 1
        tree = await self.render(ctx)
        return UiActionResponse(
            tree=tree,
            effects=[
                UiEffect(
                    kind="toast",
                    payload={"message": f"Kite chirped! (total={_PET_STATE['chirps']})"},
                )
            ],
        )
