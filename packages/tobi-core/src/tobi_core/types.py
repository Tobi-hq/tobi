"""Core structural types shared across the Tobi harness.

These pydantic v2 models are the canonical contracts passed over the
``tobi-app-server`` JSON-RPC boundary and shared with native plugins. They are
intentionally free of any I/O so they can be imported everywhere (core, harness,
and CLI).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Context status, compaction actions & policies
# ---------------------------------------------------------------------------

SegmentStatus = Literal["done", "active", "abandoned"]
CompactionAction = Literal["HOLD", "COMPACT"]

BillingMode = Literal["pay_as_you_go", "subscription", "self_hosted"]
PricingSource = Literal[
    "user_override", "gateway_live", "remote_cache", "bundled", "estimated_ratio"
]
ProfileName = Literal["frontier-cloud", "midtier-fast", "local-vllm"]
ProviderProtocol = Literal["openai_responses", "anthropic_messages", "openai_chat", "gemini"]

SandboxPolicy = Literal["read-only", "workspace-write", "danger-full-access"]
ApprovalPolicy = Literal["always-ask", "on-request", "never"]


# ---------------------------------------------------------------------------
# TurnMeta — structural, never regex-parsed from shell output
# ---------------------------------------------------------------------------


class TurnMeta(BaseModel):
    """Structural metadata about a single turn, recorded from tool execution.

    ``tool_name`` and ``ok`` are authoritative: they come from the ToolRegistry
    execution outcome, not from brittle bash-command regexes.
    """

    step: int
    assistant_idx: int = 0
    tool_indices: list[int] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    returncodes: list[int] = Field(default_factory=list)
    raw_chars: int = 0
    has_error: bool = False
    is_edit: bool = False
    file_paths: list[str] = Field(default_factory=list)
    archived: bool = False
    tool_name: str | None = None
    ok: bool = True


# ---------------------------------------------------------------------------
# ContextSegment — a contiguous run of steps in the conversation ledger
# ---------------------------------------------------------------------------


class ContextSegment(BaseModel):
    id: str
    start_step: int
    end_step: int
    goal: str = ""
    status: SegmentStatus = "active"
    summary: str | None = None
    folded: bool = False
    pinned: bool = False
    raw_tokens: int = 0
    summary_tokens: int = 0


# ---------------------------------------------------------------------------
# CompactionPlan — the decision emitted by CompactContextEngine
# ---------------------------------------------------------------------------


class CompactionPlan(BaseModel):
    action: CompactionAction = "HOLD"
    segments: list[str] = Field(default_factory=list)
    instructions: str | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# CompactConfig — context compaction knobs
# ---------------------------------------------------------------------------


class CompactConfig(BaseModel):
    context_budget: int = 200_000
    compact_trigger_ratio: float = 0.72
    compact_target_low_ratio: float = 0.55
    keep_recent_turns: int = 3
    max_segment_steps: int = 8


# ---------------------------------------------------------------------------
# Cost model rates & telemetry
# ---------------------------------------------------------------------------


class CloudCostRates(BaseModel):
    p_cached: float = 0.30  # $/MTok KV cache read
    p_uncached: float = 3.00  # $/MTok uncached prefill
    p_cache_write: float = 3.75  # $/MTok cache creation
    p_output: float = 15.00  # $/MTok generated output
    cache_ttl_s: float = 300.0
    long_context_threshold: int | None = None
    long_context_multiplier: float = 1.0
    billing_mode: BillingMode = "pay_as_you_go"


class LongContextCliff(BaseModel):
    threshold: int
    multiplier: float
    tokens_to_cliff: int


class CostBreakdown(BaseModel):
    pricing_source: PricingSource
    billing_mode: BillingMode
    turn_cost_usd: float | None = None
    session_cost_usd: float | None = None
    cache_saved_usd: float | None = None
    long_context_cliff: LongContextCliff | None = None


class CacheTtlState(BaseModel):
    cache_ttl_s: float
    seconds_remaining: float
    ttl_expired: bool


class CompactionTotals(BaseModel):
    compaction_calls: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0


class Telemetry(BaseModel):
    source: Literal["main", "compact"] = "main"
    model: str = ""
    profile: ProfileName = "frontier-cloud"
    prompt_tokens: int = 0
    cached_tokens: int = 0
    uncached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    kv_hit_rate: float = 0.0
    horizon_step: int = 0
    est_active_tokens: int = 0
    context_budget: int = 200_000
    cost: CostBreakdown
    cache_ttl: CacheTtlState
    compaction_totals: CompactionTotals = Field(default_factory=CompactionTotals)


class TokenUsage(BaseModel):
    """Authoritative server-reported token usage from ``llm/after-response``."""

    prompt_tokens: int = 0
    cached_tokens: int = 0
    uncached_tokens: int = 0
    cache_write_tokens: int = 0
    completion_tokens: int = 0


# ---------------------------------------------------------------------------
# Sandbox Backend / Session contracts (docs/PLUGINS.md §5)
# ---------------------------------------------------------------------------

SandboxKind = Literal["local_os", "local_container", "remote_cloud"]
SandboxFsMode = Literal["host_shared", "proxied"]
SandboxSessionState = Literal["ready", "starting", "suspended", "error", "destroyed"]
PortProtocol = Literal["http", "https", "tcp"]
PortForwardState = Literal["active", "starting", "stopped", "error"]
FileSyncDirection = Literal["bidirectional", "upload", "download"]
FileSyncState = Literal["idle", "syncing", "watching", "paused", "error", "stopped"]
FileSyncConflictPolicy = Literal["newer", "local", "remote"]
FileSyncEngine = Literal["native", "core_fallback"]


class FileSyncChange(BaseModel):
    """Single file mutation recorded during sandbox workspace synchronization."""

    model_config = ConfigDict(extra="ignore")

    path: str
    action: Literal["uploaded", "downloaded", "deleted_local", "deleted_remote"]
    size: int = 0
    ts: float | None = None


class FileSyncStatus(BaseModel):
    """Runtime status of workspace synchronization for a ``SandboxSession``."""

    model_config = ConfigDict(extra="ignore")

    sync_id: str = ""
    session_id: str = ""
    thread_id: str = ""
    backend_id: str = ""
    engine: FileSyncEngine = "core_fallback"
    state: FileSyncState = "idle"
    direction: FileSyncDirection = "bidirectional"
    conflict: FileSyncConflictPolicy = "newer"
    watch: bool = False
    delete: bool = False
    interval_ms: int = 1000
    concurrency: int = 8
    local_path: str = ""
    remote_path: str = "."
    ignore: list[str] = Field(default_factory=list)
    files_uploaded: int = 0
    files_downloaded: int = 0
    files_deleted: int = 0
    last_sync_at: float | None = None
    last_error: str | None = None
    recent_changes: list[FileSyncChange] = Field(default_factory=list)


class PortForwardInfo(BaseModel):
    """Forwarded or published port descriptor for a ``SandboxSession``."""

    model_config = ConfigDict(extra="ignore")

    forward_id: str
    remote_port: int
    local_host: str = "127.0.0.1"
    local_port: int | None = None
    protocol: PortProtocol = "http"
    local_url: str | None = None
    preview_url: str | None = None
    label: str = ""
    state: PortForwardState = "active"
    error: str | None = None


class SandboxCapabilities(BaseModel):
    """Declared enforcement and filesystem proxy capabilities of a SandboxBackend."""

    model_config = ConfigDict(extra="ignore")

    supported_policies: list[SandboxPolicy] = Field(default_factory=lambda: ["workspace-write"])
    supports_network_isolation: bool = False
    supports_ro_git: bool = False
    supports_native_checkpoint: bool = False
    supports_suspend_resume: bool = False
    supports_port_forward: bool = False
    supports_file_sync: bool = False
    supports_pty: bool = False
    supports_targets: bool = False
    supports_apply_patch: bool = False
    supports_grep: bool = False
    supports_glob: bool = False
    supports_streaming_exec: bool = True
    supports_env_build: bool = False
    supports_snapshots: bool = False
    supports_fork: bool = False
    supports_artifact_relay: bool = False
    persistent_root: str = "/data"


class SandboxBackendInfo(BaseModel):
    """Descriptor returned by ``sandbox.backend.list`` and ``SandboxBackend.info``."""

    model_config = ConfigDict(extra="ignore")

    backend_id: str
    name: str = ""
    description: str = ""
    kind: SandboxKind = "local_os"
    fs_mode: SandboxFsMode = "host_shared"
    plugin_id: str | None = None
    supported_policies: list[SandboxPolicy] = Field(default_factory=lambda: ["workspace-write"])
    supports_network_isolation: bool = False
    supports_ro_git: bool = False
    supports_native_checkpoint: bool = False
    supports_suspend_resume: bool = False
    supports_port_forward: bool = False
    supports_file_sync: bool = False
    supports_pty: bool = False
    supports_targets: bool = False
    supports_env_build: bool = False
    supports_snapshots: bool = False
    supports_fork: bool = False
    supports_artifact_relay: bool = False
    persistent_root: str = "/data"
    configured: bool = True
    capabilities: SandboxCapabilities = Field(default_factory=SandboxCapabilities)


class SandboxSessionStatus(BaseModel):
    """Runtime status of a ``SandboxSession`` bound to a ``Thread``."""

    model_config = ConfigDict(extra="ignore")

    session_id: str
    backend_id: str
    thread_id: str = ""
    state: SandboxSessionState = "ready"
    kind: SandboxKind = "local_os"
    fs_mode: SandboxFsMode = "host_shared"
    workspace_root: str = ""
    workspace_handle: str | None = None
    policy: SandboxPolicy = "workspace-write"
    supports_port_forward: bool = False
    supports_file_sync: bool = False
    supports_pty: bool = False
    health: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


# ---------------------------------------------------------------------------
# Declarative Frontend UI v1 contracts (docs/PLUGINS.md §6)
# ---------------------------------------------------------------------------

PluginUiSlot = str

PluginUiNodeType = Literal[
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
]


class PluginUiNode(BaseModel):
    """Recursive node in a ``PluginUiTree`` using closed v1 primitives."""

    model_config = ConfigDict(extra="ignore")

    type: PluginUiNodeType
    id: str | None = None
    props: dict[str, Any] = Field(default_factory=dict)
    children: list[PluginUiNode] = Field(default_factory=list)


PluginUiNode.model_rebuild()


class PluginUiTree(BaseModel):
    """Declarative UI view payload (``schema_version = "1"``)."""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1"
    plugin_id: str = ""
    view_id: str = ""
    slot: PluginUiSlot = "inspector_tab"
    title: str | None = None
    root: PluginUiNode | None = None
    nodes: list[PluginUiNode] = Field(default_factory=list)
    state: dict[str, Any] = Field(default_factory=dict)
    handled: bool = True


class PluginUiItem(BaseModel):
    """Inline ``Item.kind = "plugin_ui"`` payload for thread stream cards."""

    model_config = ConfigDict(extra="ignore")

    kind: Literal["plugin_ui"] = "plugin_ui"
    plugin_id: str
    view_id: str
    slot: PluginUiSlot = "thread_item"
    title: str | None = None
    tree: PluginUiTree | None = None
    webview_url: str | None = None
    thread_id: str | None = None
    turn_id: str | None = None
    item_id: str | None = None
