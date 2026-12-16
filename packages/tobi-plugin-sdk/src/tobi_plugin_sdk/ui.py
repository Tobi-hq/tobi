"""Declarative UI ``PluginUiTree`` v1 closed primitives and builders.

Allows Python plugins to build rich interactive UIs rendered natively in
Tobi Desktop, Remote-Control Web, and ``tobi`` CLI with zero JS/HTML/CSS.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .models import ActivityEvent, PluginUiSlot, SdkModel, SettingsGroup, UiSlot

UI_SCHEMA_VERSION = "1"

CLOSED_UI_NODE_TYPES: frozenset[str] = frozenset(
    {
        # Layout
        "stack",
        "row",
        "card",
        "tabs",
        "divider",
        # Display
        "text",
        "markdown",
        "code_block",
        "diff_view",
        "table",
        "badge",
        "key_value",
        "progress",
        "empty_state",
        # Interactive
        "input",
        "select",
        "toggle",
        "button",
        "action_bar",
    }
)

UiNodeType = Literal[
    "stack",
    "row",
    "card",
    "tabs",
    "divider",
    "text",
    "markdown",
    "code_block",
    "diff_view",
    "table",
    "badge",
    "key_value",
    "progress",
    "empty_state",
    "input",
    "select",
    "toggle",
    "button",
    "action_bar",
]


class UiNode(SdkModel):
    """A single node inside a :class:`PluginUiTree`."""

    type: UiNodeType
    id: str | None = None
    props: dict[str, Any] = Field(default_factory=dict)
    children: list[UiNode] = Field(default_factory=list)


UiNode.model_rebuild()


class PluginUiTree(SdkModel):
    """Root declarative UI tree returned by ``@app.view`` handlers."""

    schema_version: Literal["1"] = UI_SCHEMA_VERSION
    view_id: str = ""
    title: str | None = None
    root: UiNode
    state: dict[str, Any] = Field(default_factory=dict)
    handled: bool = True


class UiEffect(SdkModel):
    """Optional side-effect emitted after a ``ui.action`` interaction."""

    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)


class UiActionResponse(SdkModel):
    """Result returned over ``ui.action`` wire RPC."""

    tree: PluginUiTree | None = None
    effects: list[UiEffect] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Ergonomic node builder helpers (pure Python, zero magic)
# ---------------------------------------------------------------------------


def stack(*children: UiNode, gap: int = 8, id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="stack", id=id, props={"gap": gap, **props}, children=list(children))


def row(
    *children: UiNode, gap: int = 8, align: str = "center", id: str | None = None, **props: Any
) -> UiNode:
    return UiNode(
        type="row",
        id=id,
        props={"gap": gap, "align": align, **props},
        children=list(children),
    )


def card(
    *children: UiNode,
    title: str | None = None,
    subtitle: str | None = None,
    id: str | None = None,
    **props: Any,
) -> UiNode:
    p = {**props}
    if title is not None:
        p["title"] = title
    if subtitle is not None:
        p["subtitle"] = subtitle
    return UiNode(type="card", id=id, props=p, children=list(children))


def tabs(
    items: list[dict[str, Any]], *, active: str | None = None, id: str | None = None, **props: Any
) -> UiNode:
    p = {"tabs": items, **props}
    if active is not None:
        p["active"] = active
    return UiNode(type="tabs", id=id, props=p)


def divider(*, id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="divider", id=id, props=props)


def text(content: str, *, variant: str = "body", id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="text", id=id, props={"text": content, "variant": variant, **props})


def markdown(content: str, *, id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="markdown", id=id, props={"content": content, **props})


def code_block(code: str, *, language: str = "text", id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="code_block", id=id, props={"code": code, "language": language, **props})


def diff_view(
    diff: str, *, filename: str | None = None, id: str | None = None, **props: Any
) -> UiNode:
    p = {"diff": diff, **props}
    if filename is not None:
        p["filename"] = filename
    return UiNode(type="diff_view", id=id, props=p)


def table(
    columns: list[str], rows: list[list[Any]], *, id: str | None = None, **props: Any
) -> UiNode:
    return UiNode(type="table", id=id, props={"columns": columns, "rows": rows, **props})


def badge(label: str, *, tone: str = "neutral", id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="badge", id=id, props={"label": label, "tone": tone, **props})


def key_value(
    items: dict[str, Any] | list[dict[str, Any]], *, id: str | None = None, **props: Any
) -> UiNode:
    norm = (
        [{"key": str(k), "value": v} for k, v in items.items()]
        if isinstance(items, dict)
        else items
    )
    return UiNode(type="key_value", id=id, props={"items": norm, **props})


def progress(
    value: float,
    *,
    max_value: float = 100.0,
    label: str | None = None,
    id: str | None = None,
    **props: Any,
) -> UiNode:
    p: dict[str, Any] = {"value": value, "max": max_value, **props}
    if label is not None:
        p["label"] = label
    return UiNode(type="progress", id=id, props=p)


def empty_state(
    title: str, *, description: str = "", id: str | None = None, **props: Any
) -> UiNode:
    return UiNode(
        type="empty_state",
        id=id,
        props={"title": title, "description": description, **props},
    )


def input_field(
    name: str,
    *,
    label: str = "",
    value: str = "",
    placeholder: str = "",
    id: str | None = None,
    **props: Any,
) -> UiNode:
    return UiNode(
        type="input",
        id=id or name,
        props={
            "name": name,
            "label": label,
            "value": value,
            "placeholder": placeholder,
            **props,
        },
    )


def select(
    name: str,
    options: list[str] | list[dict[str, Any]],
    *,
    label: str = "",
    value: str | None = None,
    id: str | None = None,
    **props: Any,
) -> UiNode:
    norm = [{"label": str(o), "value": o} if not isinstance(o, dict) else o for o in options]
    p: dict[str, Any] = {"name": name, "label": label, "options": norm, **props}
    if value is not None:
        p["value"] = value
    return UiNode(type="select", id=id or name, props=p)


def toggle(
    name: str,
    *,
    label: str = "",
    checked: bool = False,
    id: str | None = None,
    **props: Any,
) -> UiNode:
    return UiNode(
        type="toggle",
        id=id or name,
        props={"name": name, "label": label, "checked": checked, **props},
    )


def button(
    action_id: str,
    label: str,
    *,
    variant: str = "secondary",
    disabled: bool = False,
    id: str | None = None,
    **props: Any,
) -> UiNode:
    return UiNode(
        type="button",
        id=id or action_id,
        props={
            "action_id": action_id,
            "label": label,
            "variant": variant,
            "disabled": disabled,
            **props,
        },
    )


def action_bar(*buttons: UiNode, id: str | None = None, **props: Any) -> UiNode:
    return UiNode(type="action_bar", id=id, props=props, children=list(buttons))


__all__ = [
    "UI_SCHEMA_VERSION",
    "CLOSED_UI_NODE_TYPES",
    "UiSlot",
    "PluginUiSlot",
    "SettingsGroup",
    "ActivityEvent",
    "UiNodeType",
    "UiNode",
    "PluginUiTree",
    "UiEffect",
    "UiActionResponse",
    "stack",
    "row",
    "card",
    "tabs",
    "divider",
    "text",
    "markdown",
    "code_block",
    "diff_view",
    "table",
    "badge",
    "key_value",
    "progress",
    "empty_state",
    "input_field",
    "select",
    "toggle",
    "button",
    "action_bar",
]
