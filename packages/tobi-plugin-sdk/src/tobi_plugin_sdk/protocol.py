"""Plugin Wire Protocol v1 JSON-RPC 2.0 constants, envelopes, and DTOs.

Shared by ``tobi-plugin-sdk`` (runner) and ``tobi-app-server`` (supervisor).
All models use ``ConfigDict(extra="ignore")`` for strict additive forward
compatibility within ``plugin_api = "1"``.
"""

from __future__ import annotations

import itertools
import json
from typing import Any

from pydantic import Field

from .models import PLUGIN_API_VERSION, SdkModel

# -- Standard JSON-RPC 2.0 & Tobi Extension Error Codes ----------------------

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

PLUGIN_NOT_FOUND = -32009
PLUGIN_API_INCOMPATIBLE = -32010
PLUGIN_DEPENDENCY_CONFLICT = -32011
PLUGIN_PERMISSION_DENIED = -32012
PLUGIN_HOST_UNAVAILABLE = -32013
SANDBOX_BACKEND_NOT_FOUND = -32014
PROVIDER_NOT_FOUND = -32015

_id_counter = itertools.count(1)


def next_id() -> int:
    """Return the next monotonically increasing JSON-RPC envelope ID."""
    return next(_id_counter)


def make_request(
    method: str, params: dict[str, Any] | None = None, id: Any = None
) -> dict[str, Any]:
    """Construct a JSON-RPC 2.0 request envelope."""
    env: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        env["params"] = params
    env["id"] = next_id() if id is None else id
    return env


def make_notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Construct a JSON-RPC 2.0 notification envelope (no ``id``)."""
    env: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        env["params"] = params
    return env


def make_success(id: Any, result: Any) -> dict[str, Any]:
    """Construct a JSON-RPC 2.0 success response envelope."""
    return {"jsonrpc": "2.0", "id": id, "result": result}


def make_error(id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    """Construct a JSON-RPC 2.0 error response envelope."""
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": id, "error": err}


def parse_envelope(line: str) -> dict[str, Any]:
    """Parse and validate a single NDJSON JSON-RPC 2.0 line."""
    env = json.loads(line)
    if not isinstance(env, dict) or env.get("jsonrpc") != "2.0":
        raise ValueError("Not a JSON-RPC 2.0 envelope")
    return env


def dumps_envelope(env: dict[str, Any]) -> str:
    """Serialize a JSON-RPC envelope as compact single-line NDJSON."""
    return json.dumps(env, ensure_ascii=False, separators=(",", ":"))


class ProtocolError(Exception):
    """Structured JSON-RPC error raised inside the plugin host worker."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


# -- Wire DTOs (all ConfigDict(extra="ignore")) -----------------------------


class InitializeParams(SdkModel):
    plugin_api: str = PLUGIN_API_VERSION
    server_version: str = "0.1.0"
    capabilities: list[str] = Field(default_factory=list)


class InitializeResult(SdkModel):
    plugin_api: str = PLUGIN_API_VERSION
    sdk_version: str = "1.0.0"
    pid: int = 0
    capabilities: list[str] = Field(default_factory=list)


class LoadPluginParams(SdkModel):
    plugin_id: str
    plugin_dir: str
    entry: str = ""
    sandbox_entry: str = ""
    settings: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    permissions: dict[str, Any] = Field(default_factory=dict)
    manifest: dict[str, Any] = Field(default_factory=dict)


class UnloadPluginParams(SdkModel):
    plugin_id: str


class ConfigurePluginParams(SdkModel):
    plugin_id: str
    settings: dict[str, Any] = Field(default_factory=dict)


class ToolInvokeParams(SdkModel):
    plugin_id: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    thread_id: str = ""
    turn_id: str = ""
    call_id: str = ""
    workspace_root: str = ""


class CommandInvokeParams(SdkModel):
    plugin_id: str
    command: str
    args: str = ""
    parsed_args: dict[str, Any] = Field(default_factory=dict)
    thread_id: str = ""
    workspace_root: str = ""


class RpcInvokeParams(SdkModel):
    plugin_id: str = ""
    method: str
    params: dict[str, Any] = Field(default_factory=dict)
    thread_id: str = ""


class SandboxCreateParams(SdkModel):
    backend_id: str
    thread_id: str
    workspace_root: str = ""
    policy: str = "workspace-write"
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxSessionIdParams(SdkModel):
    session_id: str


class SandboxExecStartParams(SdkModel):
    session_id: str
    exec_id: str = ""
    command: str | None = None
    argv: list[str] | None = None
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    timeout_s: float | None = 120.0
    stream: bool = False


class SandboxExecCancelParams(SdkModel):
    session_id: str
    exec_id: str


class SandboxFsParams(SdkModel):
    session_id: str
    path: str = "."
    binary: bool = False
    content: str = ""
    patch: str = ""
    pattern: str = ""
    regex: bool = True
    max_matches: int = 500


class SandboxGitDiffParams(SdkModel):
    session_id: str
    staged: bool = False
    path: str | None = None
    base: str | None = None


class SandboxCheckpointCreateParams(SdkModel):
    session_id: str
    turn_id: str


class SandboxCheckpointRestoreParams(SdkModel):
    session_id: str
    checkpoint_id: str


class SandboxPortForwardParams(SdkModel):
    session_id: str
    remote_port: int
    local_port: int | None = None
    protocol: str = "http"
    label: str = ""
    public_preview: bool = False


class SandboxPortUnforwardParams(SdkModel):
    session_id: str
    forward_id: str


class SandboxSyncStartParams(SdkModel):
    session_id: str
    local_path: str = ""
    remote_path: str = "."
    direction: str = "bidirectional"
    watch: bool = True
    ignore: list[str] = Field(default_factory=list)
    delete: bool = False
    interval_ms: int = 1000
    conflict: str = "newer"


class SandboxSyncStopParams(SdkModel):
    session_id: str
    sync_id: str | None = None


class SandboxSyncNowParams(SdkModel):
    session_id: str
    sync_id: str | None = None
    direction: str | None = None


class SandboxPtyOpenParams(SdkModel):
    session_id: str
    cols: int = 80
    rows: int = 24
    cwd: str | None = None
    shell: str | None = None
    env: dict[str, str] = Field(default_factory=dict)


class SandboxPtyWriteParams(SdkModel):
    session_id: str
    pty_id: str
    data: str


class SandboxPtyResizeParams(SdkModel):
    session_id: str
    pty_id: str
    cols: int
    rows: int


class SandboxPtyCloseParams(SdkModel):
    session_id: str
    pty_id: str


class SandboxBackendTargetsParams(SdkModel):
    backend_id: str
    workspace_root: str | None = None


class SandboxEnvBuildParams(SdkModel):
    backend_id: str = ""
    workspace_root: str
    env_hash: str = ""
    contract: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    force: bool = False
    request_id: str = ""


class SandboxEnvGcParams(SdkModel):
    backend_id: str = ""
    workspace_root: str | None = None
    env_hash: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    prune_orphans: bool = True


class SandboxSnapshotListParams(SdkModel):
    backend_id: str
    workspace_root: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxSnapshotSaveParams(SdkModel):
    backend_id: str = ""
    session_id: str | None = None
    thread_id: str = ""
    workspace_root: str = ""
    name: str
    include_tier2: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxSnapshotDeleteParams(SdkModel):
    backend_id: str = ""
    snapshot_id: str
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxForkParams(SdkModel):
    backend_id: str
    source_thread_id: str | None = None
    snapshot_id: str | None = None
    count: int = 1
    workspace_mode: str = "worktree"
    relay_artifacts: bool = False
    workspace_root: str = ""
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxArtifactExportParams(SdkModel):
    backend_id: str = ""
    session_id: str | None = None
    thread_id: str = ""
    workspace_root: str = ""
    paths: list[str] | None = None
    destination: str = "host"
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxArtifactImportParams(SdkModel):
    backend_id: str = ""
    session_id: str | None = None
    thread_id: str = ""
    workspace_root: str = ""
    relay_id: str
    paths: list[str] | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxPackagesListParams(SdkModel):
    backend_id: str = ""
    workspace_root: str
    config: dict[str, Any] = Field(default_factory=dict)


class SandboxPackagesMutateParams(SdkModel):
    backend_id: str = ""
    workspace_root: str
    manager: str
    action: str
    packages: list[str] = Field(default_factory=list)
    dev: bool = False
    config: dict[str, Any] = Field(default_factory=dict)


class UiRenderParams(SdkModel):
    plugin_id: str
    view_id: str
    thread_id: str | None = None
    workspace_root: str = ""
    params: dict[str, Any] = Field(default_factory=dict)


class UiActionParams(SdkModel):
    plugin_id: str
    view_id: str
    action_id: str
    values: dict[str, Any] = Field(default_factory=dict)
    thread_id: str | None = None
    workspace_root: str = ""


class SinkDeliverParams(SdkModel):
    plugin_id: str
    sink_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    thread_id: str = ""
    workspace_root: str = ""


class TriggerEventParams(SdkModel):
    plugin_id: str = ""
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    dedup_key: str | None = None
    workspace_root: str | None = None


class MentionSearchParams(SdkModel):
    plugin_id: str
    prefix: str
    query: str = ""
    limit: int = 20
    thread_id: str = ""
    workspace_root: str = ""


class MentionResolveParams(SdkModel):
    plugin_id: str
    prefix: str
    item_id: str
    thread_id: str = ""
    workspace_root: str = ""


class ProviderAuthStartParams(SdkModel):
    provider_id: str
    mode: str = "oauth_pkce"
    callback_url: str | None = None
    settings: dict[str, Any] | None = None


class ProviderAuthCompleteParams(SdkModel):
    provider_id: str
    mode: str = "oauth_pkce"
    code: str | None = None
    state: str | None = None
    redirect_url: str | None = None
    callback_url: str | None = None
    flow_state: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] | None = None


class ProviderAuthPollParams(SdkModel):
    provider_id: str
    flow_state: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] | None = None


class ProviderAuthRefreshParams(SdkModel):
    provider_id: str
    tokens: dict[str, Any]
    settings: dict[str, Any] | None = None


class ProviderAuthRevokeParams(SdkModel):
    provider_id: str
    tokens: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None


class ProviderAuthStatusParams(SdkModel):
    provider_id: str
    settings: dict[str, Any] | None = None


class ProviderResolveParams(SdkModel):
    provider_id: str
    model: str
    tokens: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    thread_id: str = ""
    cache_key: str | None = None


class ProviderModelsParams(SdkModel):
    provider_id: str = ""
    protocol_id: str = ""
    tokens: dict[str, Any] | None = None
    api_base: str = ""
    api_key: str = ""
    settings: dict[str, Any] | None = None


class ProviderQuotaParams(SdkModel):
    provider_id: str
    tokens: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    response_headers: dict[str, str] = Field(default_factory=dict)


class ProviderStreamParams(SdkModel):
    request_id: str
    provider_id: str = ""
    protocol_id: str = ""
    model: str
    messages: list[dict[str, Any]] = Field(default_factory=list)
    system_prompt: str = ""
    tools: list[dict[str, Any]] = Field(default_factory=list)
    max_tokens: int = 8192
    temperature: float = 0.2
    timeout_s: float = 180.0
    cache_key: str | None = None
    effort: str | None = None
    disable_tools: bool = False
    api_base: str = ""
    api_key: str = ""
    tokens: dict[str, Any] | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] | None = None
    stream: bool = True


__all__ = [
    "PARSE_ERROR",
    "INVALID_REQUEST",
    "METHOD_NOT_FOUND",
    "INVALID_PARAMS",
    "INTERNAL_ERROR",
    "PLUGIN_NOT_FOUND",
    "PLUGIN_API_INCOMPATIBLE",
    "PLUGIN_DEPENDENCY_CONFLICT",
    "PLUGIN_PERMISSION_DENIED",
    "PLUGIN_HOST_UNAVAILABLE",
    "SANDBOX_BACKEND_NOT_FOUND",
    "PROVIDER_NOT_FOUND",
    "next_id",
    "make_request",
    "make_notification",
    "make_success",
    "make_error",
    "parse_envelope",
    "dumps_envelope",
    "ProtocolError",
    "InitializeParams",
    "InitializeResult",
    "LoadPluginParams",
    "UnloadPluginParams",
    "ConfigurePluginParams",
    "ToolInvokeParams",
    "CommandInvokeParams",
    "RpcInvokeParams",
    "SandboxCreateParams",
    "SandboxSessionIdParams",
    "SandboxExecStartParams",
    "SandboxExecCancelParams",
    "SandboxFsParams",
    "SandboxGitDiffParams",
    "SandboxCheckpointCreateParams",
    "SandboxCheckpointRestoreParams",
    "SandboxEnvBuildParams",
    "SandboxEnvGcParams",
    "SandboxSnapshotListParams",
    "SandboxSnapshotSaveParams",
    "SandboxSnapshotDeleteParams",
    "SandboxForkParams",
    "SandboxArtifactExportParams",
    "SandboxArtifactImportParams",
    "SandboxPackagesListParams",
    "SandboxPackagesMutateParams",
    "UiRenderParams",
    "UiActionParams",
    "SinkDeliverParams",
    "TriggerEventParams",
    "MentionSearchParams",
    "MentionResolveParams",
    "ProviderAuthStartParams",
    "ProviderAuthCompleteParams",
    "ProviderAuthPollParams",
    "ProviderAuthRefreshParams",
    "ProviderAuthRevokeParams",
    "ProviderAuthStatusParams",
    "ProviderResolveParams",
    "ProviderModelsParams",
    "ProviderQuotaParams",
    "ProviderStreamParams",
]
