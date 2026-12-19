"""Shared Pydantic v2 DTOs and context objects for ``tobi-plugin-sdk``.

All models inherit :class:`SdkModel` with ``ConfigDict(extra="ignore")`` so
additive wire-protocol fields never break older or newer peers within
``plugin_api = "1"``.
"""

from __future__ import annotations

import re as _re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

PLUGIN_API_VERSION = "1"
SDK_VERSION = "1.0.0"

PluginTier = Literal["stable", "kernel"]
SandboxKind = Literal["local_os", "local_container", "remote_cloud"]
SandboxFsMode = Literal["host_shared", "proxied"]
SandboxPolicy = Literal["read-only", "workspace-write", "danger-full-access"]

ThemeAppearance = Literal["light", "dark"]
SettingsGroup = Literal["plugins", "appearance", "sandbox"]
SlotMode = Literal["list", "keyed", "single", "chain"]

CANONICAL_SLOTS: frozenset[str] = frozenset(
    {
        "workbench.left_rail",
        "workbench.right_rail",
        "workbench.side_panel",
        "workbench.header.actions",
        "workbench.overlay",
        "workbench.companion_window",
        "conversation.header",
        "conversation.composer.above",
        "conversation.composer.actions",
        "conversation.item",
        "conversation.tool_call",
        "inspector.tabs",
        "settings.sections",
        "settings.section",
        "status_bar.left",
        "status_bar.right",
    }
)

SLOT_ALIASES: dict[str, str] = {
    "left_rail_view": "workbench.left_rail",
    "side_panel": "workbench.side_panel",
    "inspector_tab": "inspector.tabs",
    "thread_item": "conversation.item",
    "status_hud": "status_bar.right",
    "settings_panel": "settings.sections",
    "settings_section": "settings.section",
    "composer_companion": "conversation.composer.above",
    "floating_widget": "workbench.overlay",
    "companion_window": "workbench.companion_window",
}

PROTECTED_CORE_SLOTS: frozenset[str] = frozenset(
    {
        "core.approval_modal",
        "core.permission_dialog",
        "core.secrets_input",
        "core.auth_prompt",
    }
)

_EXT_SLOT_RE = _re.compile(r"^ext\.[a-z0-9-]+\.[a-z0-9-]+\.[a-z0-9_.-]+$")


def is_protected_core_slot(slot: str) -> bool:
    clean = (slot or "").strip().lower()
    return clean == "core" or clean.startswith("core.") or clean in PROTECTED_CORE_SLOTS


def normalize_slot_path(slot: str) -> str:
    """Normalize a short alias or canonical dotted slot path.

    Rejects Protected Core Slots (``core.*``) and unrecognized slot names.
    """
    clean = (slot or "").strip()
    if not clean:
        raise ValueError("UI slot must be a non-empty string")
    if is_protected_core_slot(clean):
        raise ValueError(
            f"Slot {clean!r} is a Protected Core Slot and cannot be targeted by plugins"
        )
    canonical = SLOT_ALIASES.get(clean, clean)
    if canonical in CANONICAL_SLOTS or _EXT_SLOT_RE.match(canonical):
        return canonical
    raise ValueError(f"Unknown UI slot: {slot!r}")


def _validate_slot(value: str) -> str:
    normalize_slot_path(value)
    return value.strip()


UiSlot = Annotated[str, AfterValidator(_validate_slot)]
PluginUiSlot = UiSlot


class SdkModel(BaseModel):
    """Base model enforcing forward-compatible ``extra='ignore'`` parsing."""

    model_config = ConfigDict(extra="ignore")


class ToolResultCardAction(SdkModel):
    """Declarative action triggered when a user clicks a ``ToolResult`` card."""

    type: Literal["open_side_panel"] = "open_side_panel"
    plugin_id: str = ""
    view_id: str = ""
    params: dict[str, Any] = Field(default_factory=dict)


class ToolResultCard(SdkModel):
    """Pure-data file or result card attached to a ``ToolResult`` in the chat stream."""

    kind: str = "file_card"
    title: str
    subtitle: str = ""
    path: str = ""
    icon: str = ""
    badge: str = ""
    action: ToolResultCardAction | dict[str, Any] | None = None


class ToolResult(SdkModel):
    """Result returned by a ``@app.tool`` handler."""

    ok: bool = True
    output: str = ""
    error: str | None = None
    exit_code: int = 0
    is_edit: bool = False
    file_paths: list[str] = Field(default_factory=list)
    data: dict[str, Any] | None = None
    cards: list[ToolResultCard | dict[str, Any]] = Field(default_factory=list)


class CommandResult(SdkModel):
    """Result returned by a ``@app.command`` slash command handler."""

    ok: bool = True
    output: str = ""
    error: str | None = None
    data: dict[str, Any] | None = None


class ToolDefinition(SdkModel):
    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )


class CommandDefinition(SdkModel):
    name: str
    description: str = ""
    args_schema: dict[str, Any] | None = None
    aliases: list[str] = Field(default_factory=list)


class RpcDefinition(SdkModel):
    method: str
    full_method: str = ""


class ViewDefinition(SdkModel):
    view_id: str
    slot: UiSlot = "inspector_tab"
    title: str | None = None
    icon: str | None = None
    has_action_handler: bool = False
    default_pinned: bool = False
    settings_group: SettingsGroup = "plugins"
    slot_mode: SlotMode = "list"
    slot_key: str | None = None
    order: int = 100


class TriggerDefinition(SdkModel):
    event_type: str
    title: str = ""
    description: str = ""
    payload_schema: dict[str, Any] = Field(default_factory=dict)


class SinkDefinition(SdkModel):
    sink_id: str
    title: str = ""
    description: str = ""
    config_schema: dict[str, Any] = Field(default_factory=dict)


class RunDeliveryPayload(SdkModel):
    """Run summary payload delivered to plugin ``@app.sink`` handlers."""

    run_id: str = ""
    automation_id: str = ""
    automation_name: str = ""
    thread_id: str = ""
    status: str = ""
    summary: str = ""
    diff_add: int = 0
    diff_del: int = 0
    cost_usd: float | None = None
    pricing_source: str | None = None
    worktree_branch: str | None = None
    error_message: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class SinkResult(SdkModel):
    """Result returned by a ``@app.sink`` delivery handler."""

    ok: bool = True
    message: str = ""
    error: str | None = None
    data: dict[str, Any] | None = None


class MentionDefinition(SdkModel):
    prefix: str
    title: str = ""
    description: str = ""
    icon: str = "alternate_email"
    has_resolver: bool = False


class MentionItem(SdkModel):
    id: str
    label: str
    description: str = ""
    icon: str = "description"
    kind: str = "plugin_item"
    prefix: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class MentionContent(SdkModel):
    id: str
    label: str
    text: str
    kind: str = "plugin_item"
    truncated: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ActivityEvent(SdkModel):
    """Sanitized activity pulse pushed over ``tobi:activity`` (no prompts/paths/secrets)."""

    agent_state: Literal[
        "idle",
        "thinking",
        "running_tool",
        "awaiting_approval",
        "folding",
        "completed",
        "error",
    ] = "idle"
    tool_kind: Literal["read", "edit", "shell", "search", "other"] | None = None
    kv_hit_rate: float | None = None
    ttl_expired: bool = False


class UiActionEvent(SdkModel):
    """Payload dispatched to a view's ``on_action`` handler."""

    plugin_id: str = ""
    view_id: str = ""
    action_id: str
    values: dict[str, Any] = Field(default_factory=dict)
    thread_id: str | None = None


class _CallContext(BaseModel):
    """Base execution context passed to plugin handlers."""

    model_config = ConfigDict(extra="ignore", arbitrary_types_allowed=True)

    plugin_id: str = ""
    thread_id: str = ""
    workspace_root: str = ""
    settings: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    permissions: dict[str, Any] = Field(default_factory=dict)
    host: Any = Field(default=None, exclude=True)

    def get_setting(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, default)

    def get_secret(self, key: str, default: str | None = None) -> str | None:
        return self.secrets.get(key, default)


class ToolContext(_CallContext):
    tool_name: str = ""
    turn_id: str = ""
    call_id: str = ""


class CommandContext(_CallContext):
    command: str = ""
    args: str = ""
    parsed_args: dict[str, Any] = Field(default_factory=dict)


class RpcContext(_CallContext):
    method: str = ""


class SinkContext(_CallContext):
    sink_id: str = ""
    config: dict[str, Any] = Field(default_factory=dict)


LIFECYCLE_EVENTS: frozenset[str] = frozenset(
    {
        "turn.started",
        "turn.completed",
        "turn.error",
        "approval.requested",
        "question.requested",
        "tool.after",
    }
)

LifecycleEventName = Literal[
    "turn.started",
    "turn.completed",
    "turn.error",
    "approval.requested",
    "question.requested",
    "tool.after",
    "*",
]


class EventContext(_CallContext):
    """Context passed to ``@app.on_event(...)`` read-only lifecycle listeners."""

    event: str = ""
    turn_id: str = ""


class MentionContext(_CallContext):
    prefix: str = ""


class ViewContext(BaseModel):
    """Context passed to ``@app.view`` render and action handlers."""

    model_config = ConfigDict(extra="ignore", arbitrary_types_allowed=True)

    plugin_id: str = ""
    view_id: str = ""
    slot: str = "inspector_tab"
    thread_id: str | None = None
    workspace_root: str = ""
    settings: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    permissions: dict[str, Any] = Field(default_factory=dict)
    host: Any = Field(default=None, exclude=True)

    def get_setting(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, default)

    def get_secret(self, key: str, default: str | None = None) -> str | None:
        return self.secrets.get(key, default)


__all__ = [
    "PLUGIN_API_VERSION",
    "SDK_VERSION",
    "PluginTier",
    "SandboxKind",
    "SandboxFsMode",
    "SandboxPolicy",
    "ThemeAppearance",
    "SettingsGroup",
    "SlotMode",
    "CANONICAL_SLOTS",
    "SLOT_ALIASES",
    "PROTECTED_CORE_SLOTS",
    "is_protected_core_slot",
    "normalize_slot_path",
    "UiSlot",
    "PluginUiSlot",
    "SdkModel",
    "ToolResult",
    "CommandResult",
    "ToolDefinition",
    "CommandDefinition",
    "RpcDefinition",
    "ViewDefinition",
    "TriggerDefinition",
    "SinkDefinition",
    "MentionDefinition",
    "MentionItem",
    "MentionContent",
    "RunDeliveryPayload",
    "SinkResult",
    "ActivityEvent",
    "UiActionEvent",
    "ToolContext",
    "CommandContext",
    "RpcContext",
    "SinkContext",
    "MentionContext",
    "ViewContext",
]
