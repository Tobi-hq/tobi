"""Error taxonomy shared by the kernel, transports, and RPC router.

Standard JSON-RPC 2.0 codes (``-32700`` .. ``-32603``) live alongside Tobi's own
``-32001`` .. ``-32019`` range (see ``docs/PROTOCOL.md`` §8, ``docs/PLUGINS.md`` §8.5,
and ``docs/AUTOMATIONS.md`` §6).
"""

from __future__ import annotations

from typing import Any

# -- Standard JSON-RPC 2.0 ---------------------------------------------------
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# -- Tobi-specific -----------------------------------------------------------
UNAUTHORIZED = -32001
THREAD_NOT_FOUND = -32002
TURN_ALREADY_RUNNING = -32003
PATH_OUTSIDE_WORKSPACE = -32004
TOOLSET_FROZEN = -32005
SANDBOX_SWITCH_FORBIDDEN = -32006
CHECKPOINT_NOT_FOUND = -32007
ARCHIVE_STEP_MISSING = -32008
PLUGIN_NOT_FOUND = -32009
PLUGIN_API_INCOMPATIBLE = -32010
PLUGIN_DEPENDENCY_CONFLICT = -32011
PLUGIN_PERMISSION_DENIED = -32012
PLUGIN_HOST_UNAVAILABLE = -32013
SANDBOX_BACKEND_NOT_FOUND = -32014
AUTOMATION_NOT_FOUND = -32015
AUTOMATION_UNTRUSTED = -32016
AUTOMATION_ALREADY_RUNNING = -32017
AUTOMATION_BUDGET_EXCEEDED = -32018
AUTOMATION_RUN_NOT_FOUND = -32019
SANDBOX_ENV_UNTRUSTED = -32031
SANDBOX_ENV_BUILD_FAILED = -32032
SANDBOX_CAPABILITY_UNSUPPORTED = -32033
SANDBOX_RUNTIME_UNAVAILABLE = -32034

ERROR_NAMES: dict[int, str] = {
    PARSE_ERROR: "PARSE_ERROR",
    INVALID_REQUEST: "INVALID_REQUEST",
    METHOD_NOT_FOUND: "METHOD_NOT_FOUND",
    INVALID_PARAMS: "INVALID_PARAMS",
    INTERNAL_ERROR: "INTERNAL_ERROR",
    UNAUTHORIZED: "UNAUTHORIZED",
    THREAD_NOT_FOUND: "THREAD_NOT_FOUND",
    TURN_ALREADY_RUNNING: "TURN_ALREADY_RUNNING",
    PATH_OUTSIDE_WORKSPACE: "PATH_OUTSIDE_WORKSPACE",
    TOOLSET_FROZEN: "TOOLSET_FROZEN",
    SANDBOX_SWITCH_FORBIDDEN: "SANDBOX_SWITCH_FORBIDDEN",
    CHECKPOINT_NOT_FOUND: "CHECKPOINT_NOT_FOUND",
    ARCHIVE_STEP_MISSING: "ARCHIVE_STEP_MISSING",
    PLUGIN_NOT_FOUND: "PLUGIN_NOT_FOUND",
    PLUGIN_API_INCOMPATIBLE: "PLUGIN_API_INCOMPATIBLE",
    PLUGIN_DEPENDENCY_CONFLICT: "PLUGIN_DEPENDENCY_CONFLICT",
    PLUGIN_PERMISSION_DENIED: "PLUGIN_PERMISSION_DENIED",
    PLUGIN_HOST_UNAVAILABLE: "PLUGIN_HOST_UNAVAILABLE",
    SANDBOX_BACKEND_NOT_FOUND: "SANDBOX_BACKEND_NOT_FOUND",
    AUTOMATION_NOT_FOUND: "AUTOMATION_NOT_FOUND",
    AUTOMATION_UNTRUSTED: "AUTOMATION_UNTRUSTED",
    AUTOMATION_ALREADY_RUNNING: "AUTOMATION_ALREADY_RUNNING",
    AUTOMATION_BUDGET_EXCEEDED: "AUTOMATION_BUDGET_EXCEEDED",
    AUTOMATION_RUN_NOT_FOUND: "AUTOMATION_RUN_NOT_FOUND",
    SANDBOX_ENV_UNTRUSTED: "SANDBOX_ENV_UNTRUSTED",
    SANDBOX_ENV_BUILD_FAILED: "SANDBOX_ENV_BUILD_FAILED",
    SANDBOX_CAPABILITY_UNSUPPORTED: "SANDBOX_CAPABILITY_UNSUPPORTED",
    SANDBOX_RUNTIME_UNAVAILABLE: "SANDBOX_RUNTIME_UNAVAILABLE",
}

SECURITY_RPC_CODES: frozenset[int] = frozenset(
    {
        UNAUTHORIZED,
        PATH_OUTSIDE_WORKSPACE,
        TOOLSET_FROZEN,
        SANDBOX_SWITCH_FORBIDDEN,
        PLUGIN_PERMISSION_DENIED,
    }
)


class RpcError(Exception):
    """An error that maps cleanly onto a JSON-RPC 2.0 error object."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self) -> dict[str, Any]:
        err: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return err

    def __repr__(self) -> str:  # pragma: no cover - debugging convenience
        return f"RpcError(code={self.code}, message={self.message!r})"


# Convenience constructors ---------------------------------------------------
def thread_not_found(thread_id: str) -> RpcError:
    """Build a ``THREAD_NOT_FOUND`` RPC error."""
    return RpcError(THREAD_NOT_FOUND, f"Unknown thread_id: {thread_id!r}", {"thread_id": thread_id})


def path_outside(path: str) -> RpcError:
    """Build a ``PATH_OUTSIDE_WORKSPACE`` RPC error."""
    return RpcError(
        PATH_OUTSIDE_WORKSPACE,
        f"Path escapes workspace_root: {path!r}",
        {"path": path},
    )


def toolset_frozen(thread_id: str) -> RpcError:
    """Build a ``TOOLSET_FROZEN`` RPC error."""
    return RpcError(
        TOOLSET_FROZEN,
        "Toolset is frozen for an active thread",
        {"thread_id": thread_id},
    )


def invalid_params(message: str, data: Any = None) -> RpcError:
    """Build a JSON-RPC ``INVALID_PARAMS`` error."""
    return RpcError(INVALID_PARAMS, message, data)


def method_not_found(method: str) -> RpcError:
    """Build a JSON-RPC ``METHOD_NOT_FOUND`` error."""
    return RpcError(METHOD_NOT_FOUND, f"Method not found: {method!r}", {"method": method})


def plugin_not_found(plugin_id: str, data: Any = None) -> RpcError:
    """Build a ``PLUGIN_NOT_FOUND`` RPC error."""
    payload = {"plugin_id": plugin_id}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(PLUGIN_NOT_FOUND, f"Plugin not found: {plugin_id!r}", payload)


def plugin_api_incompatible(message: str, data: Any = None) -> RpcError:
    """Build a ``PLUGIN_API_INCOMPATIBLE`` RPC error."""
    return RpcError(PLUGIN_API_INCOMPATIBLE, message, data)


def plugin_dependency_conflict(message: str, data: Any = None) -> RpcError:
    """Build a ``PLUGIN_DEPENDENCY_CONFLICT`` RPC error."""
    return RpcError(PLUGIN_DEPENDENCY_CONFLICT, message, data)


def plugin_permission_denied(message: str, data: Any = None) -> RpcError:
    """Build a ``PLUGIN_PERMISSION_DENIED`` RPC error."""
    return RpcError(PLUGIN_PERMISSION_DENIED, message, data)


def plugin_host_unavailable(
    message: str = "tobi-plugin-host is unavailable", data: Any = None
) -> RpcError:
    """Build a ``PLUGIN_HOST_UNAVAILABLE`` RPC error."""
    return RpcError(PLUGIN_HOST_UNAVAILABLE, message, data)


def sandbox_backend_not_found(backend_id: str, data: Any = None) -> RpcError:
    """Build a ``SANDBOX_BACKEND_NOT_FOUND`` RPC error."""
    payload = {"backend_id": backend_id}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        SANDBOX_BACKEND_NOT_FOUND,
        f"Sandbox backend not found or unavailable: {backend_id!r}",
        payload,
    )


def automation_not_found(automation_id: str, data: Any = None) -> RpcError:
    """Build an ``AUTOMATION_NOT_FOUND`` RPC error."""
    payload = {"automation_id": automation_id}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        AUTOMATION_NOT_FOUND,
        f"Automation not found: {automation_id!r}",
        payload,
    )


def automation_untrusted(automation_id: str, data: Any = None) -> RpcError:
    """Build an ``AUTOMATION_UNTRUSTED`` RPC error."""
    payload = {"automation_id": automation_id}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        AUTOMATION_UNTRUSTED,
        f"Automation {automation_id!r} is untrusted; pin its SHA-256 hash first",
        payload,
    )


def automation_already_running(automation_id: str, data: Any = None) -> RpcError:
    """Build an ``AUTOMATION_ALREADY_RUNNING`` RPC error."""
    payload = {"automation_id": automation_id}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        AUTOMATION_ALREADY_RUNNING,
        f"Automation {automation_id!r} already has an active run",
        payload,
    )


def automation_budget_exceeded(message: str, data: Any = None) -> RpcError:
    """Build an ``AUTOMATION_BUDGET_EXCEEDED`` RPC error."""
    return RpcError(AUTOMATION_BUDGET_EXCEEDED, message, data)


def automation_run_not_found(run_id: str, data: Any = None) -> RpcError:
    """Build an ``AUTOMATION_RUN_NOT_FOUND`` RPC error."""
    payload = {"run_id": run_id}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        AUTOMATION_RUN_NOT_FOUND,
        f"Automation run not found: {run_id!r}",
        payload,
    )


def sandbox_env_untrusted(
    workspace_root: str,
    sha256: str | None = None,
    recorded: str | None = None,
    data: Any = None,
) -> RpcError:
    """Build a ``SANDBOX_ENV_UNTRUSTED`` RPC error (docs/ENVIRONMENT.md §5.3)."""
    payload: dict[str, Any] = {"workspace_root": workspace_root}
    if sha256 is not None:
        payload["sha256"] = sha256
    if recorded is not None:
        payload["recorded_sha256"] = recorded
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        SANDBOX_ENV_UNTRUSTED,
        "`.tobi/env.yaml` is untrusted or its SHA-256 has changed; pin it via sandbox.env.trust",
        payload,
    )


def sandbox_env_build_failed(
    message: str,
    *,
    logs: str | None = None,
    env_hash: str | None = None,
    data: Any = None,
) -> RpcError:
    """Build a ``SANDBOX_ENV_BUILD_FAILED`` RPC error with build logs attached."""
    payload: dict[str, Any] = {}
    if logs is not None:
        payload["logs"] = logs
    if env_hash is not None:
        payload["env_hash"] = env_hash
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(SANDBOX_ENV_BUILD_FAILED, message, payload or None)


def sandbox_capability_unsupported(
    backend_id: str,
    capability: str,
    data: Any = None,
) -> RpcError:
    """Build a ``SANDBOX_CAPABILITY_UNSUPPORTED`` RPC error."""
    payload: dict[str, Any] = {"backend_id": backend_id, "capability": capability}
    if isinstance(data, dict):
        payload.update(data)
    return RpcError(
        SANDBOX_CAPABILITY_UNSUPPORTED,
        f"Sandbox backend {backend_id!r} does not declare capability {capability!r}",
        payload,
    )


def sandbox_runtime_unavailable(message: str, data: Any = None) -> RpcError:
    """Build a ``SANDBOX_RUNTIME_UNAVAILABLE`` RPC error."""
    return RpcError(SANDBOX_RUNTIME_UNAVAILABLE, message, data)
