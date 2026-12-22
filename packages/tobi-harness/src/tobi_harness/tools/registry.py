"""``ToolRegistry`` with frozen schemas + canonical-JSON SHA-256 digest.

Once a thread starts, its toolset is frozen: ``freeze()`` computes a
``frozen_toolset_digest`` = sha256 of the canonical JSON of the ordered tool
schema array. Any attempt to mutate a frozen registry raises ``TOOLSET_FROZEN``
so the KV-prefix invariant survives mid-thread MCP/plugin installs.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import inspect
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tobi_core.seams import ToolRegistry as ToolRegistryProto

from ..errors import SECURITY_RPC_CODES, TOOLSET_FROZEN, RpcError
from ..hooks import HookBlock, HookWaterfall
from . import core
from .fs_tools import DEFAULT_READ_MAX_LINES

DEFAULT_SHELL_TIMEOUT_S = 60.0

_OS_SANDBOX_DENY_MARKERS = (
    "operation not permitted",
    "permission denied",
    "read-only file system",
    "access is denied",
)


def _rpc_error_to_tool_result(exc: RpcError, tool_name: str) -> core.ToolResult:
    """Normalize an ``RpcError`` raised by a tool handler into a ``ToolResult``."""
    if exc.code in SECURITY_RPC_CODES:
        return core.ToolResult(
            ok=False,
            output=(
                f"[Security / Permission Blocked] {exc.message} (code={exc.code}). "
                "The operation was refused by security policy; try a permitted alternative "
                "or explain the restriction to the user."
            ),
            error=exc.message,
            exit_code=126,
            tool_name=tool_name,
        )
    return core.ToolResult(
        ok=False,
        output=f"[Tool Error] {exc.message} (code={exc.code})",
        error=exc.message,
        exit_code=1,
        tool_name=tool_name,
    )


def _format_blocked_shell_result(
    reason_text: str,
    *,
    policy_name: str,
    exit_code: int = 126,
) -> core.ToolResult:
    """Build a structured ``ToolResult`` for a policy/sandbox-blocked shell command."""
    return core.ToolResult(
        ok=False,
        output=(
            f"[Security / Sandbox Blocked] {reason_text} (sandbox_policy={policy_name}). "
            "This command was NOT executed due to security policy. Use a safer alternative "
            "within policy or explain the security restriction to the user."
        ),
        error=reason_text,
        exit_code=exit_code or 126,
        tool_name="shell",
    )


def _pos_int_or(val: Any, fallback: int) -> int:
    if isinstance(val, bool) or val is None:
        return fallback
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        return fallback
    return parsed if parsed > 0 else fallback


def _pos_float_or(val: Any, fallback: float) -> float:
    if isinstance(val, bool) or val is None:
        return fallback
    try:
        parsed = float(val)
    except (TypeError, ValueError):
        return fallback
    return parsed if parsed > 0 else fallback


def _load_tools_config(workspace_root: str) -> dict[str, Any]:
    try:
        from ..providers.store import load_config

        cfg = load_config(workspace_root=workspace_root)
    except Exception:  # noqa: BLE001
        return {}
    tools_cfg = cfg.get("tools") if isinstance(cfg, dict) else None
    merged = dict(tools_cfg) if isinstance(tools_cfg, dict) else {}
    if isinstance(cfg, dict) and "tools.ptc_enabled" in cfg and "ptc_enabled" not in merged:
        merged["ptc_enabled"] = cfg["tools.ptc_enabled"]
    return merged


_CURRENT_TOOL_CTX: contextvars.ContextVar[tuple[Any, Any]] = contextvars.ContextVar(
    "_CURRENT_TOOL_CTX", default=(None, None)
)
_OFFLOAD_SYNC_TOOLS: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "_OFFLOAD_SYNC_TOOLS", default=False
)


@dataclass
class ToolSpec:
    """Registered tool definition, JSON input schema, and execution handler."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]
    source: str = "core"
    lazy: bool = False
    eager: bool = False
    concurrency_safe: bool = False
    concurrency_check: Callable[[dict[str, Any]], bool] | None = None

    def schema(self) -> dict[str, Any]:
        """Return the wire-format tool schema sent to LLM providers."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


def _obj_schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def canonical_json(obj: Any) -> str:
    """Deterministic JSON encoding used for the frozen digest."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _normalize_intelligent_ui_mode(raw: Any) -> str:
    """Normalize ``ui.intelligent_ui`` into ``auto`` | ``on_request`` | ``off``."""
    if raw is False:
        return "off"
    if raw is None or raw is True:
        return "auto"
    val = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    if val in ("off", "false", "disabled", "none", "simple"):
        return "off"
    if val in ("on_request", "manual", "explicit", "ask"):
        return "on_request"
    return "auto"


class ToolRegistry(ToolRegistryProto):
    """Per-thread tool registry. Build, then ``freeze()`` before Turn 1."""

    def __init__(
        self,
        workspace_root: str | Path,
        archive_store: Any = None,
        sandbox: Any = None,
        additional_roots: list[str | Path] | None = None,
        readonly_roots: list[str | Path] | None = None,
        task_manager: Any = None,
        subagent_manager: Any = None,
        thread_id: str | None = None,
        allow_subagent_tool: bool = True,
        session_store: Any = None,
        marketplace: Any = None,
        plan_handler: Any = None,
        require_read_before_edit: bool | None = None,
        read_max_lines: int | None = None,
        max_read_bytes: int | None = None,
        shell_timeout_s: float | None = None,
        intelligent_ui_mode: str = "auto",
        ptc_enabled: bool | None = None,
        allow_plugin_tool: bool | None = None,
        allow_context_tool: bool | None = None,
    ) -> None:
        self.workspace_root = str(workspace_root)
        self.archive_store = archive_store
        self.session_store = session_store
        self.marketplace = marketplace
        self.plan_handler = plan_handler
        tools_cfg = _load_tools_config(self.workspace_root)
        if require_read_before_edit is not None:
            self.require_read_before_edit = bool(require_read_before_edit)
        else:
            raw_rbe = tools_cfg.get("require_read_before_edit", False)
            self.require_read_before_edit = bool(raw_rbe) if isinstance(raw_rbe, bool) else False
        self.read_max_lines = _pos_int_or(
            read_max_lines if read_max_lines is not None else tools_cfg.get("read_max_lines"),
            DEFAULT_READ_MAX_LINES,
        )
        self.max_read_bytes = _pos_int_or(
            max_read_bytes if max_read_bytes is not None else tools_cfg.get("max_read_bytes"),
            core.MAX_READ_BYTES,
        )
        self.shell_timeout_s = _pos_float_or(
            shell_timeout_s if shell_timeout_s is not None else tools_cfg.get("shell_timeout_s"),
            DEFAULT_SHELL_TIMEOUT_S,
        )
        self._file_fingerprints: dict[str, str] = {}
        self.sandbox = sandbox
        self.task_manager = task_manager
        self.subagent_manager = subagent_manager
        self.thread_id = thread_id or ""
        self.allow_subagent_tool = allow_subagent_tool
        self.intelligent_ui_mode = _normalize_intelligent_ui_mode(intelligent_ui_mode)
        if ptc_enabled is not None:
            self.ptc_enabled = bool(ptc_enabled)
        else:
            raw_ptc = tools_cfg.get("ptc_enabled", True)
            self.ptc_enabled = bool(raw_ptc) if isinstance(raw_ptc, bool) else True
        if allow_plugin_tool is not None:
            self.allow_plugin_tool = bool(allow_plugin_tool)
        else:
            raw_pm = tools_cfg.get("allow_plugin_management", True)
            self.allow_plugin_tool = bool(raw_pm) if isinstance(raw_pm, bool) else True
        if allow_context_tool is not None:
            self.allow_context_tool = bool(allow_context_tool)
        else:
            raw_cm = tools_cfg.get("allow_context_management", True)
            self.allow_context_tool = bool(raw_cm) if isinstance(raw_cm, bool) else True
        self.additional_roots = [str(r) for r in (additional_roots or ()) if str(r or "").strip()]
        self.readonly_roots = [str(r) for r in (readonly_roots or ()) if str(r or "").strip()]
        from ..runtime.lazy_context import curated_readonly_context_roots

        self._readonly_context_dirs, self._readonly_context_files = curated_readonly_context_roots(
            self.workspace_root
        )
        self._tools: dict[str, ToolSpec] = {}
        self._deferred_tools: dict[str, ToolSpec] = {}
        self._frozen = False
        self._digest: str | None = None
        self.hook = HookWaterfall()
        self._register_core_tools()

    # -- registration ------------------------------------------------------
    def _register_core_tools(self) -> None:
        self.register(
            ToolSpec(
                name="read_file",
                description=(
                    "Read a UTF-8 text file with 1-based line numbers (bounded to 400 lines by "
                    "default; pass start_line/end_line to read more), or base64 with encoding=binary. "
                    "Raster images (PNG/JPEG/WEBP/GIF) are also returned visually when read without "
                    "line ranges, or use view_image directly."
                ),
                input_schema=_obj_schema(
                    {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                        "max_lines": {"type": "integer"},
                        "line_numbers": {"type": "boolean"},
                        "encoding": {"type": "string", "enum": ["text", "binary"]},
                    },
                    ["path"],
                ),
                handler=self._h_read_file,
                concurrency_safe=True,
            )
        )
        self.register(
            ToolSpec(
                name="view_image",
                description=(
                    "View a local image file (PNG, JPEG, WEBP, GIF, up to 10 MB) directly so you "
                    "can inspect screenshots, UI mockups, diagrams, or generated visual outputs."
                ),
                input_schema=_obj_schema(
                    {
                        "path": {
                            "type": "string",
                            "description": "Path to the image file inside the workspace (relative or absolute).",
                        },
                    },
                    ["path"],
                ),
                handler=self._h_view_image,
                concurrency_safe=True,
            )
        )
        self.register(
            ToolSpec(
                name="apply_patch",
                description=(
                    "Atomically apply a patch (SEARCH/REPLACE blocks or unified diff) to edit or "
                    "create a file. All hunks must match uniquely (include enough surrounding "
                    "context or unified diff @@ line headers) or no changes are written. For new "
                    "files, unified diff (--- /dev/null, +++ b/path, @@ -0,0 +1,N @@) or raw file "
                    "content both work."
                ),
                input_schema=_obj_schema(
                    {"path": {"type": "string"}, "patch": {"type": "string"}},
                    ["path", "patch"],
                ),
                handler=self._h_apply_patch,
            )
        )
        self.register(
            ToolSpec(
                name="grep",
                description="Regex search across workspace files.",
                input_schema=_obj_schema(
                    {
                        "pattern": {"type": "string"},
                        "path": {"type": "string"},
                        "include": {"type": "string"},
                        "ignore_case": {"type": "boolean"},
                    },
                    ["pattern"],
                ),
                handler=self._h_grep,
                concurrency_safe=True,
            )
        )
        self.register(
            ToolSpec(
                name="glob",
                description="List files matching a glob pattern.",
                input_schema=_obj_schema(
                    {"pattern": {"type": "string"}, "path": {"type": "string"}},
                    ["pattern"],
                ),
                handler=self._h_glob,
                concurrency_safe=True,
            )
        )
        self.register(
            ToolSpec(
                name="archive",
                description="Fetch archived raw step outputs for a thread (supports offset pagination).",
                input_schema=_obj_schema(
                    {
                        "thread_id": {"type": "string"},
                        "step_ids": {"type": "array", "items": {"type": "integer"}},
                        "offset": {"type": "integer"},
                        "limit_bytes": {"type": "integer"},
                    },
                    ["step_ids"],
                ),
                handler=self._h_archive,
                concurrency_safe=True,
            )
        )
        self.register(
            ToolSpec(
                name="read_conversation",
                description=(
                    "Inspect another conversation thread on demand without loading its entire "
                    "transcript into context. Use action='outline' for compacted summaries and "
                    "turn index, action='search' to find keywords across turns/tools/archive, "
                    "or action='read' to fetch specific turn ranges or archived step_ids."
                ),
                input_schema=_obj_schema(
                    {
                        "thread_id": {"type": "string"},
                        "action": {"type": "string", "enum": ["outline", "search", "read"]},
                        "query": {"type": "string"},
                        "start_turn": {"type": "integer"},
                        "end_turn": {"type": "integer"},
                        "step_ids": {"type": "array", "items": {"type": "integer"}},
                        "offset": {"type": "integer"},
                        "max_chars": {"type": "integer"},
                    },
                    ["thread_id"],
                ),
                handler=self._h_read_conversation,
                concurrency_safe=True,
            )
        )
        from ..prompts import load_prompt

        self.register(
            ToolSpec(
                name="memory",
                description=load_prompt("tool_memory"),
                input_schema=_obj_schema(
                    {
                        "action": {"type": "string", "enum": ["list", "read", "write", "delete"]},
                        "scope": {"type": "string", "enum": ["project", "global", "all"]},
                        "name": {"type": "string"},
                        "content": {"type": "string"},
                        "append": {"type": "boolean"},
                    },
                    ["action"],
                ),
                handler=self._h_memory,
                concurrency_check=lambda a: (
                    str((a or {}).get("action") or "").strip().lower() in ("list", "read")
                ),
            )
        )
        self.register(
            ToolSpec(
                name="shell",
                description=(
                    "Execute a project shell command inside the thread's workspace sandbox "
                    "(e.g. pytest, git, build tools). Pass background=true (or wait_ms) "
                    "to run long-lived jobs or daemons in the background."
                ),
                input_schema=_obj_schema(
                    {
                        "command": {"type": "string"},
                        "description": {
                            "type": "string",
                            "description": (
                                "Short, human-readable purpose of this command (3-10 words, e.g. "
                                "'list sandbox RPC methods in app_server' or "
                                "'run backend pytest suite'). Shown in the UI activity row."
                            ),
                        },
                        "timeout_s": {"type": "number"},
                        "background": {"type": "boolean"},
                        "wait_ms": {"type": "integer"},
                        "is_daemon": {"type": "boolean"},
                        "label": {"type": "string"},
                    },
                    ["command"],
                ),
                handler=self._h_shell,
            )
        )
        self.register(
            ToolSpec(
                name="task",
                description=(
                    "Inspect, read logs from, send stdin to, wait on, or terminate "
                    "background shell tasks started with shell(background=true)."
                ),
                input_schema=_obj_schema(
                    {
                        "action": {
                            "type": "string",
                            "enum": ["list", "status", "logs", "wait", "send_input", "kill"],
                        },
                        "task_id": {"type": "string"},
                        "tail_lines": {"type": "integer"},
                        "input": {"type": "string"},
                        "timeout_s": {"type": "number"},
                    },
                    ["action"],
                ),
                handler=self._h_task,
                concurrency_check=lambda a: (
                    str((a or {}).get("action") or "").strip().lower() in ("list", "status", "logs")
                ),
            )
        )
        if self.allow_subagent_tool:
            self.register(
                ToolSpec(
                    name="subagent",
                    description=(
                        "Spawn and coordinate isolated first-class child-thread subagents "
                        "(explore/edit/default) with optional provider/model/effort overrides, "
                        "inspect available models via action='models', send follow-up instructions, "
                        "or post/read the shared Swarm Message Board."
                    ),
                    input_schema=_obj_schema(
                        {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "spawn",
                                    "models",
                                    "list",
                                    "status",
                                    "wait",
                                    "cancel",
                                    "send",
                                    "cleanup",
                                    "board_post",
                                    "board_read",
                                ],
                            },
                            "goal": {"type": "string"},
                            "profile": {"type": "string", "enum": ["explore", "edit", "default"]},
                            "role": {"type": "string"},
                            "name": {"type": "string"},
                            "model": {
                                "type": "string",
                                "description": "Optional target model ID (or 'provider / model') for action='spawn'. Call action='models' first to inspect configured models.",
                            },
                            "provider": {
                                "type": "string",
                                "description": "Optional target provider name for action='spawn'.",
                            },
                            "effort": {
                                "type": "string",
                                "enum": ["low", "medium", "high", "max", "default"],
                                "description": "Optional reasoning effort override for action='spawn'.",
                            },
                            "message": {"type": "string"},
                            "workspace": {"type": "string", "enum": ["inherit", "worktree"]},
                            "background": {
                                "type": "boolean",
                                "description": "Run asynchronously in the background (default: true, recommended). Returns immediately with run_id and child_thread_id; the system automatically notifies and wakes you when the subagent completes—do NOT poll in a loop. Only set false when you strictly need the result before your very next tool call.",
                            },
                            "run_id": {"type": "string"},
                            "since_seq": {"type": "integer"},
                            "timeout_s": {
                                "type": "number",
                                "description": "Wait timeout in seconds when background=false or action='wait' (default: 90). Timing out a wait does NOT cancel the subagent; it continues in the background and will auto-wake you on completion.",
                            },
                        },
                        ["action"],
                    ),
                    handler=self._h_subagent,
                    concurrency_check=lambda a: (
                        str((a or {}).get("action") or "").strip().lower()
                        in ("spawn", "models", "list", "status", "board_read")
                    ),
                )
            )
        if self.marketplace is not None:
            self.register(
                ToolSpec(
                    name="search_marketplace",
                    description=(
                        "Search the cached Tobi plugin/skill marketplace on demand using 1-3 "
                        "short keywords when no installed tool covers a service or workflow."
                    ),
                    input_schema=_obj_schema(
                        {
                            "queries": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "capability": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                        ["queries"],
                    ),
                    handler=self._h_search_marketplace,
                    concurrency_safe=True,
                )
            )
        if self.allow_plugin_tool and self.plan_handler is not None:
            self.register(
                ToolSpec(
                    name="plugin",
                    description=(
                        "Inspect and manage Tobi plugins. Read-only actions: 'list', 'inspect', "
                        "'secrets_status'. Mutating actions (approval follows thread security tier): "
                        "'install', 'uninstall', 'enable', 'disable', 'configure', 'reload', "
                        "'reload_thread' (schedules seamless thread reload right after this turn so "
                        "newly installed/enabled plugin tools become active without breaking KV cache). "
                        "Use 'request_secrets' to open a secure zero-knowledge secret form for the "
                        "user (secret values go straight to SecretStore and are never exposed to you)."
                    ),
                    input_schema=_obj_schema(
                        {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "list",
                                    "inspect",
                                    "secrets_status",
                                    "install",
                                    "uninstall",
                                    "enable",
                                    "disable",
                                    "configure",
                                    "reload",
                                    "request_secrets",
                                    "reload_thread",
                                ],
                            },
                            "plugin_id": {"type": "string"},
                            "source": {"type": "string"},
                            "ref": {"type": "string"},
                            "config": {"type": "object"},
                            "keys": {"type": "array", "items": {"type": "string"}},
                            "reason": {"type": "string"},
                            "reload_plugins": {"type": "boolean"},
                        },
                        ["action"],
                    ),
                    handler=self._h_plugin,
                    concurrency_safe=False,
                )
            )
        if self.allow_context_tool and self.plan_handler is not None:
            self.register(
                ToolSpec(
                    name="context",
                    description=(
                        "Inspect and manage the current thread's active context window safely. "
                        "'inspect' reports token usage, budget, horizon_step, and segment list. "
                        "'pin' / 'unpin' protects or unprotects a segment_id (or step_range) from "
                        "compaction. 'compact' monotonically folds older turns into summaries after "
                        "archiving raw steps to ArchiveStore (reversible via archive tool)."
                    ),
                    input_schema=_obj_schema(
                        {
                            "action": {
                                "type": "string",
                                "enum": ["inspect", "pin", "unpin", "compact"],
                            },
                            "segment_id": {"type": "string"},
                            "step_range": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "minItems": 2,
                                "maxItems": 2,
                            },
                            "instructions": {"type": "string"},
                        },
                        ["action"],
                    ),
                    handler=self._h_context,
                    concurrency_safe=False,
                )
            )
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_automation_manage"):
            self.register(
                ToolSpec(
                    name="automation",
                    description=(
                        "Inspect and manage Tobi background automations and scheduled tasks. "
                        "Read-only actions: 'list', 'get', 'runs', 'run_get', 'templates'. "
                        "Mutating actions (follow security tier & approval; blocked in subagents "
                        "and automation runs): 'create' (pass name, prompt, and optional cron e.g. "
                        "'0 9 * * *' or trigger object / template_id), 'update', 'enable', "
                        "'disable', 'delete', 'run_now', 'cancel_run'. Repo-shared "
                        ".tobi/automations/*.toml trust must always be approved by the user."
                    ),
                    input_schema=_obj_schema(
                        {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "list",
                                    "get",
                                    "runs",
                                    "run_get",
                                    "templates",
                                    "create",
                                    "update",
                                    "enable",
                                    "disable",
                                    "delete",
                                    "run_now",
                                    "cancel_run",
                                ],
                            },
                            "automation_id": {"type": "string"},
                            "run_id": {"type": "string"},
                            "name": {"type": "string"},
                            "prompt": {"type": "string"},
                            "description": {"type": "string"},
                            "cron": {
                                "type": "string",
                                "description": "Standard 5-field cron expression (e.g. '0 9 * * 1-5').",
                            },
                            "trigger": {"type": "object"},
                            "template_id": {"type": "string"},
                            "enabled": {"type": "boolean"},
                            "workspace_root": {"type": "string"},
                            "source": {"type": "string", "enum": ["all", "user", "repo"]},
                            "definition": {"type": "object"},
                            "patch": {"type": "object"},
                            "limit": {"type": "integer"},
                        },
                        ["action"],
                    ),
                    handler=self._h_automation,
                    concurrency_check=lambda args: (
                        str((args or {}).get("action") or "").strip().lower()
                        in {"list", "get", "runs", "run_get", "templates"}
                    ),
                )
            )
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_sandbox_manage"):
            self.register(
                ToolSpec(
                    name="sandbox_manage",
                    description=(
                        "Inspect and scale the current thread's sandbox without switching its "
                        "bound sandbox backend. Read-only actions: 'status', 'snapshot_list'. "
                        "Mutating actions (blocked in subagents and read-only policy): "
                        "'snapshot_save' (checkpoint before risky edits), 'fork' (spawn 1..4 "
                        "isolated sandboxes for parallel work or A/B tests), 'artifact_export' "
                        "(copy Tier-2 build outputs to host or relay volume), 'destroy_fork'."
                    ),
                    input_schema=_obj_schema(
                        {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "status",
                                    "snapshot_list",
                                    "snapshot_save",
                                    "fork",
                                    "artifact_export",
                                    "destroy_fork",
                                ],
                            },
                            "name": {"type": "string"},
                            "snapshot_id": {"type": "string"},
                            "instance_id": {"type": "string"},
                            "count": {"type": "integer", "minimum": 1, "maximum": 4},
                            "workspace_mode": {
                                "type": "string",
                                "enum": ["worktree", "readonly", "git_clone"],
                            },
                            "relay_artifacts": {"type": "boolean"},
                            "include_tier2": {"type": "boolean"},
                            "paths": {"type": "array", "items": {"type": "string"}},
                            "destination": {"type": "string", "enum": ["host", "relay"]},
                        },
                        ["action"],
                    ),
                    handler=self._h_sandbox_manage,
                    concurrency_check=lambda args: (
                        str((args or {}).get("action") or "").strip().lower()
                        in {"status", "snapshot_list"}
                    ),
                )
            )
        self.register(
            ToolSpec(
                name="enter_plan_mode",
                description=(
                    "Enter read-only Plan Mode before modifying files. Use proactively for complex, "
                    "multi-file, architectural, or ambiguous tasks even if the user did not explicitly "
                    "toggle Plan Mode."
                ),
                input_schema=_obj_schema(
                    {
                        "reason": {
                            "type": "string",
                            "description": "Brief explanation of why structured planning is needed.",
                        },
                    },
                    ["reason"],
                ),
                handler=self._h_enter_plan_mode,
            )
        )
        self.register(
            ToolSpec(
                name="update_plan",
                description=(
                    "Show and update a live, user-visible step checklist for any multi-step task "
                    "(works in Normal, Goal, and Plan modes). Always pass the full ordered steps "
                    "array—each call replaces the previous checklist so starting a new task "
                    "cleanly replaces old steps. Mark the active step 'in_progress' and check off "
                    "finished steps as 'done'. Skip for trivial 1–2 step requests."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "goal": {"type": "string"},
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string"},
                                    "status": {
                                        "type": "string",
                                        "enum": ["pending", "in_progress", "done", "abandoned"],
                                    },
                                    "detail": {"type": "string"},
                                },
                                "required": ["title", "status"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["steps"],
                    "additionalProperties": False,
                },
                handler=self._h_update_plan,
                concurrency_safe=True,
            )
        )
        self.register(
            ToolSpec(
                name="exit_plan_mode",
                description=(
                    "Submit a complete, verifiable Markdown implementation plan for user review and "
                    "approval before exiting read-only Plan Mode and editing files."
                ),
                input_schema=_obj_schema(
                    {
                        "title": {
                            "type": "string",
                            "description": "Short title for the implementation plan.",
                        },
                        "plan": {
                            "type": "string",
                            "description": "Complete Markdown implementation plan (files, changes, verification).",
                        },
                        "summary": {
                            "type": "string",
                            "description": "Optional one-sentence summary of the plan.",
                        },
                    },
                    ["title", "plan"],
                ),
                handler=self._h_exit_plan_mode,
            )
        )
        self.register(
            ToolSpec(
                name="ask_user_question",
                description=(
                    "Ask the user 1-4 structured interactive questions (single-select, multi-select, "
                    "or open-ended with automatic custom 'Other' text input) when clarifying "
                    "genuinely ambiguous requirements or design trade-offs. Do not overuse for "
                    "trivial yes/no checks or facts directly inspectable in the codebase."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Optional short title shown at the top of the question card.",
                        },
                        "questions": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 4,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string"},
                                    "header": {
                                        "type": "string",
                                        "description": "Optional short chip label (e.g. 'Auth' or 'Scope').",
                                    },
                                    "question": {
                                        "type": "string",
                                        "description": "Clear, concise question presented to the user.",
                                    },
                                    "options": {
                                        "type": "array",
                                        "maxItems": 6,
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "label": {"type": "string"},
                                                "description": {"type": "string"},
                                            },
                                            "required": ["label"],
                                            "additionalProperties": False,
                                        },
                                    },
                                    "multi_select": {"type": "boolean"},
                                    "allow_other": {"type": "boolean"},
                                },
                                "required": ["question"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["questions"],
                    "additionalProperties": False,
                },
                handler=self._h_ask_user_question,
            )
        )
        if self.plan_handler is not None:
            if self.ptc_enabled:
                self.register(
                    ToolSpec(
                        name="ptc_exec",
                        description=(
                            "Run a short async Python orchestration script with the injected `tobi` SDK "
                            "(`await tobi.read_file`, `grep`, `glob`, `apply_patch`, `shell`, `call_tool`, "
                            "`project_tool`, `gather`) for multi-step batching, parallel reads/searches "
                            "(up to 4 concurrent), and in-memory filtering/aggregation. Inside `ptc_exec`, "
                            "child calls receive up to 8 MiB raw data while final output is structurally "
                            "compressed to 64 KiB. Mutating calls (`apply_patch`, `shell`) are serialized "
                            "and follow normal approvals (pausing the timeout clock). Do NOT use for simple "
                            "1-2 step actions or top-level control tools."
                        ),
                        input_schema={
                            "type": "object",
                            "properties": {
                                "code": {
                                    "type": "string",
                                    "description": (
                                        "Async Python body (top-level `await` and `return` supported) "
                                        "using the injected `tobi` SDK."
                                    ),
                                },
                                "description": {
                                    "type": "string",
                                    "description": "Brief 3-10 word summary of what this script does.",
                                },
                                "timeout_s": {
                                    "type": "number",
                                    "description": "Active wall-clock timeout in seconds (default 120, max 600; pauses during user approvals).",
                                },
                            },
                            "required": ["code"],
                            "additionalProperties": False,
                        },
                        handler=self._h_ptc_exec,
                        concurrency_safe=False,
                    )
                )
            self.register(
                ToolSpec(
                    name="project_tool",
                    description=(
                        "List, inspect, save, delete, or run reusable project-specific Python tools "
                        "stored in `.tobi/tools/<name>.py` (works in BOTH normal and PTC modes). "
                        "Saved tools define `TOOL_META` and `async def run(args, tobi):` (or sync `def run`). "
                        "Untrusted repo tools require one-time user approval (SHA-256 trust pinned)."
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": ["list", "inspect", "save", "delete", "run"],
                                "description": "Operation to perform on .tobi/tools/.",
                            },
                            "name": {
                                "type": "string",
                                "description": "Tool name (alphanumeric, hyphen, underscore; no .py extension).",
                            },
                            "args": {
                                "type": "object",
                                "description": "Arguments dict passed to `run(args, tobi)` when action='run'.",
                            },
                            "description": {
                                "type": "string",
                                "description": "Concise one-line description when action='save'.",
                            },
                            "parameters": {
                                "type": "object",
                                "description": "Optional JSON Schema for tool args when action='save'.",
                            },
                            "code": {
                                "type": "string",
                                "description": "Python module source defining `run(args, tobi)` when action='save'.",
                            },
                            "overwrite": {
                                "type": "boolean",
                                "description": "Allow overwriting an existing tool when action='save' (default false).",
                            },
                            "timeout_s": {
                                "type": "number",
                                "description": "Active wall-clock timeout in seconds when action='run' (default 120).",
                            },
                        },
                        "required": ["action"],
                        "additionalProperties": False,
                    },
                    handler=self._h_project_tool,
                    concurrency_check=lambda a: (
                        str((a or {}).get("action") or "").strip().lower() in ("list", "inspect")
                    ),
                )
            )
        if self.intelligent_ui_mode != "off":
            widget_desc = (
                "Render inline Intelligent UI blocks seamlessly inside the conversation ONLY when "
                "the user explicitly requests an interactive visual, diagram, chart, or widget. "
                "You may call `render_widget` multiple times in a single response, interleaving "
                "short prose between focused widgets rather than cramming everything into one box. "
                "Prefer native declarative `spec` ({state?, body: [...]}) for cards, metrics, "
                "comparisons, charts, sliders, toggles, tabs, and checklists; use `html` only for "
                "custom SVG/Canvas diagrams or bespoke simulations."
                if self.intelligent_ui_mode == "on_request"
                else (
                    "Proactively render inline Intelligent UI blocks seamlessly inside your "
                    "response whenever visual or interactive elements make the answer clearer at "
                    "a glance—even for everyday questions; do NOT wait for the user to ask. You "
                    "may call `render_widget` MULTIPLE times within a single response, "
                    "interleaving short prose between 2–4 focused, single-purpose widgets (each "
                    "renders inline right where called—e.g. overview metrics -> interactive "
                    "diagram/chart -> comparison or actionable checklist) rather than stopping "
                    "after one or cramming everything into a single crowded box. Great fits: "
                    "weather/city/product comparisons, KPI & metric cards, trend curves, "
                    "interactive sliders/toggles/unit switchers, concept/geometry/architecture "
                    "diagrams, visual reference image galleries, and checklists. Only skip when a "
                    "short plain-text answer is genuinely clearer. PREFER native declarative `spec` "
                    "({state?, body: [...]}) so it blends natively into the conversation typography "
                    "with zero iframe chrome; use `html` for bespoke interactive SVG/Canvas diagrams "
                    "(e.g. a diagram that animates or shifts live as the user drags a slider)."
                )
            )
            self.register(
                ToolSpec(
                    name="render_widget",
                    description=widget_desc,
                    input_schema=_obj_schema(
                        {
                            "title": {
                                "type": "string",
                                "description": "Short descriptive title (shown subtly on hover / Inspector).",
                            },
                            "spec": {
                                "type": "object",
                                "description": (
                                    "PREFERRED native declarative UI spec rendered directly in Tobi's "
                                    "design system: {state?: {<key>: <value>}, body: [WidgetNode, ...]}. "
                                    "Supported node types: stack (direction, gap, children), grid (columns, children), "
                                    "card (title?, subtitle?, children), tabs (tabs: [{label, children}]), "
                                    "accordion (title, default_open?, children), divider, heading (text, level?), "
                                    "text (text, muted?, mono?), metric (label, value, delta?, tone?), "
                                    "badge (text, tone?), callout (title?, text, tone?), kv (items: [{label, value}]), "
                                    "table (columns: [str], rows: [[str]]), progress (label?, value, max?), "
                                    "bar_chart (items: [{label, value, display?, tone?}], max?), "
                                    "line_chart (label?, items: [{label, value, display?}], tone?, fill?), "
                                    "image_grid (columns?, items: [{url, title?, subtitle?, alt?}]), "
                                    "slider (bind, label, min, max, step?, unit?), toggle (bind, label, description?), "
                                    "segmented (bind, label?, options: [{label, value}]), "
                                    "checklist (items: [{id, label, checked?}]), "
                                    "button (label, variant?, action: 'send_prompt'|'set_state', prompt?, state_key?, state_value?). "
                                    "Strings and numeric fields support live {{stateKey}} and arithmetic {{expr}} interpolation."
                                ),
                            },
                            "html": {
                                "type": "string",
                                "description": (
                                    "Optional offline self-contained HTML/SVG/CSS/JS fallback for custom "
                                    "SVG diagrams, Canvas visuals, or bespoke simulations (use var(--tobi-*) "
                                    "theme variables, transparent background, and optional window.tobi.sendPrompt(text))."
                                ),
                            },
                            "summary": {
                                "type": "string",
                                "description": "Concise plain-text summary shown in CLI/TUI fallbacks.",
                            },
                            "height": {
                                "type": "integer",
                                "description": "Optional initial height hint in pixels (80-900) for html mode.",
                            },
                        },
                        ["title"],
                    ),
                    handler=self._h_render_widget,
                )
            )

    def register(self, spec: ToolSpec) -> None:
        """Register a tool before the registry is frozen; raises ``TOOLSET_FROZEN`` after."""
        if self._frozen:
            raise RpcError(TOOLSET_FROZEN, "Cannot register tools on a frozen registry")
        self._tools[spec.name] = spec

    def register_deferred_tools(self, specs: list[ToolSpec]) -> None:
        """Register lazy external tools behind a single frozen ``call_deferred_tool`` entrypoint."""
        if self._frozen:
            raise RpcError(TOOLSET_FROZEN, "Cannot register deferred tools on a frozen registry")
        if not specs:
            return
        for spec in specs:
            self._deferred_tools[spec.name] = spec
        if "call_deferred_tool" not in self._tools:
            self.register(
                ToolSpec(
                    name="call_deferred_tool",
                    description=(
                        "Invoke a deferred external tool listed in the Lazy Schema Index. "
                        "Always read its schema JSON file via read_file first."
                    ),
                    input_schema=_obj_schema(
                        {
                            "tool_name": {"type": "string"},
                            "arguments": {"type": "object"},
                            "source": {"type": "string"},
                        },
                        ["tool_name"],
                    ),
                    handler=self._h_call_deferred_tool,
                    concurrency_check=self._is_deferred_tool_concurrency_safe,
                )
            )

    def _is_deferred_tool_concurrency_safe(self, args: dict[str, Any] | None) -> bool:
        tname = str((args or {}).get("tool_name") or "").strip()
        spec = self._deferred_tools.get(tname)
        if spec is None:
            return False
        if spec.concurrency_check is not None:
            sub_args = (args or {}).get("arguments")
            return bool(spec.concurrency_check(sub_args if isinstance(sub_args, dict) else {}))
        return bool(spec.concurrency_safe)

    # -- freeze / digest ---------------------------------------------------
    def freeze(self) -> str:
        """Lock the toolset for the thread's lifetime and return its SHA-256 digest."""
        self._digest = self.digest()
        self._frozen = True
        return self._digest

    @property
    def frozen(self) -> bool:
        """Return whether this registry is frozen against further mutations."""
        return self._frozen

    @property
    def digest_value(self) -> str | None:
        """Return the cached digest captured at ``freeze()``, or ``None`` if unfrozen."""
        return self._digest

    def schema(self) -> list[dict[str, Any]]:
        """Return the deterministically sorted list of active tool schemas."""
        return [self._tools[name].schema() for name in sorted(self._tools)]

    def digest(self) -> str:
        """Compute the canonical-JSON SHA-256 digest of the active tool schemas."""
        payload = canonical_json(self.schema())
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def names(self) -> list[str]:
        """Return the sorted names of all directly registered tools."""
        return sorted(self._tools)

    def is_concurrency_safe(self, name: str, args: dict[str, Any] | None = None) -> bool:
        """Return True if invoking ``name`` with ``args`` is safe to overlap in parallel."""
        spec = self._tools.get(name)
        if spec is None:
            return False
        if spec.concurrency_check is not None:
            return bool(spec.concurrency_check(args if isinstance(args, dict) else {}))
        return bool(spec.concurrency_safe)

    # -- dispatch ----------------------------------------------------------
    async def dispatch(
        self,
        name: str,
        args: dict[str, Any],
        *,
        thread: Any = None,
        turn: Any = None,
        run_hooks: bool = True,
        offload_sync: bool | None = None,
    ) -> core.ToolResult:
        """Execute a registered tool by name through pre-execute hooks and error normalization."""
        if name not in self._tools:
            return core.ToolResult(
                ok=False, error=f"unknown tool: {name}", exit_code=127, tool_name=name
            )
        if run_hooks:
            try:
                args = await self.hook.tools_pre_execute(thread, turn, name, args or {})
            except HookBlock as block:
                return core.ToolResult(
                    ok=False,
                    output=(
                        f"[Security / Hook Blocked] {block.reason}. The operation was blocked "
                        "by a security/policy hook; choose a permitted alternative or inform "
                        "the user."
                    ),
                    error=f"blocked: {block.reason}",
                    exit_code=126,
                    tool_name=name,
                )
        spec = self._tools[name]
        should_offload = _OFFLOAD_SYNC_TOOLS.get() if offload_sync is None else bool(offload_sync)
        token = _CURRENT_TOOL_CTX.set((thread, turn))
        try:
            call_args = args or {}
            is_async_handler = inspect.iscoroutinefunction(spec.handler) or (
                not inspect.isfunction(spec.handler)
                and not inspect.ismethod(spec.handler)
                and inspect.iscoroutinefunction(type(spec.handler).__call__)
            )
            if should_offload and not is_async_handler:
                res = await asyncio.to_thread(spec.handler, **call_args)
            else:
                res = spec.handler(**call_args)
            if inspect.isawaitable(res):
                res = await res
        except TypeError as exc:
            return core.ToolResult(ok=False, error=f"bad args: {exc}", exit_code=2, tool_name=name)
        except RpcError as exc:
            return _rpc_error_to_tool_result(exc, name)
        except Exception as exc:  # noqa: BLE001
            return core.ToolResult(ok=False, error=str(exc), exit_code=1, tool_name=name)
        finally:
            _CURRENT_TOOL_CTX.reset(token)
        if isinstance(res, core.ToolResult):
            res.tool_name = name
            return res
        return core.ToolResult(ok=True, output=str(res), tool_name=name)

    # -- handlers ----------------------------------------------------------
    def _allow_outside_workspace(self) -> bool:
        """Allow unrestricted host file access when running under ``danger-full-access``."""
        return getattr(self.sandbox, "policy", None) == "danger-full-access"

    def _is_read_only(self) -> bool:
        """Return True when the active sandbox policy forbids mutations."""
        return getattr(self.sandbox, "policy", None) == "read-only"

    def _is_plan_mode(self) -> bool:
        """Return True when the active thread is in read-only Plan Mode."""
        ctx = _CURRENT_TOOL_CTX.get()
        if isinstance(ctx, tuple) and ctx and getattr(ctx[0], "plan_mode", False):
            return True
        if self.plan_handler is not None and self.thread_id:
            threads = getattr(self.plan_handler, "threads", None)
            if isinstance(threads, dict):
                st = threads.get(self.thread_id)
                if getattr(st, "plan_mode", False):
                    return True
        return False

    def _h_read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
        encoding: str = "text",
        line_numbers: bool | None = None,
        max_lines: int | None = None,
    ):
        use_line_numbers = line_numbers
        if use_line_numbers is None:
            is_deferred_schema = False
            try:
                cand = Path(path)
                if not cand.is_absolute():
                    cand = Path(self.workspace_root) / cand
                resolved = cand.resolve(strict=False)
                for d in self._readonly_context_dirs:
                    if d.name != "tool_schemas":
                        continue
                    try:
                        resolved.relative_to(d.resolve(strict=False))
                        is_deferred_schema = True
                        break
                    except ValueError:
                        continue
            except OSError:
                is_deferred_schema = False
            use_line_numbers = not is_deferred_schema

        eff_max_lines = max_lines
        if eff_max_lines is None and end_line is None and use_line_numbers:
            eff_max_lines = self.read_max_lines

        allow_outside = self._allow_outside_workspace()
        res = core.read_file(
            self.workspace_root,
            path,
            start_line=start_line,
            end_line=end_line,
            max_bytes=self.max_read_bytes,
            encoding=encoding,
            extra_roots=[*self.additional_roots, *self._readonly_context_dirs],
            extra_allowed_files=self._readonly_context_files,
            line_numbers=bool(use_line_numbers),
            max_lines=eff_max_lines,
            allow_outside=allow_outside,
        )
        if res.ok and encoding == "text" and res.raw_stdout:
            try:
                resolved_target = core.resolve_within(
                    self.workspace_root,
                    path,
                    extra_roots=[*self.additional_roots, *self._readonly_context_dirs],
                    extra_allowed_files=self._readonly_context_files,
                    allow_outside=allow_outside,
                )
                if resolved_target.stat().st_size <= self.max_read_bytes:
                    self._file_fingerprints[os.path.normcase(str(resolved_target))] = res.raw_stdout
            except Exception:  # noqa: BLE001
                pass
        return res

    def _h_view_image(self, path: str) -> core.ToolResult:
        allow_outside = self._allow_outside_workspace()
        return core.view_image(
            self.workspace_root,
            path,
            extra_roots=[*self.additional_roots, *self._readonly_context_dirs],
            extra_allowed_files=self._readonly_context_files,
            allow_outside=allow_outside,
        )

    def _h_apply_patch(self, path: str, patch: str):
        if self._is_read_only():
            return core.ToolResult(
                ok=False,
                error="apply_patch blocked: read-only sandbox policy forbids file edits",
                exit_code=126,
                tool_name="apply_patch",
                is_edit=True,
                file_paths=[path],
            )
        if self._is_plan_mode():
            return core.ToolResult(
                ok=False,
                error=(
                    "apply_patch blocked: Plan Mode is active (read-only) until the plan "
                    "is approved via exit_plan_mode"
                ),
                exit_code=126,
                tool_name="apply_patch",
                is_edit=True,
                file_paths=[path],
            )
        allow_outside = self._allow_outside_workspace()
        target = core.resolve_within(
            self.workspace_root,
            path,
            extra_roots=self.additional_roots,
            allow_outside=allow_outside,
        )
        resolved_key = os.path.normcase(str(target))
        existed = target.exists()
        expected_sha256: str | None = None
        if existed:
            if resolved_key in self._file_fingerprints:
                expected_sha256 = self._file_fingerprints[resolved_key]
            elif self.require_read_before_edit:
                return core.ToolResult(
                    ok=False,
                    error=(
                        f"File {path} must be read with read_file before editing "
                        "(require_read_before_edit is enabled)."
                    ),
                    exit_code=1,
                    tool_name="apply_patch",
                    is_edit=True,
                    file_paths=[path],
                )

        res = core.apply_patch(
            self.workspace_root,
            path,
            patch,
            extra_roots=self.additional_roots,
            readonly_roots=self.readonly_roots,
            expected_sha256=expected_sha256,
            allow_outside=allow_outside,
        )
        if res.ok:
            new_sha = res.raw_stdout
            if not new_sha:
                try:
                    new_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                except OSError:
                    new_sha = ""
            if new_sha:
                self._file_fingerprints[resolved_key] = new_sha
        return res

    def _h_grep(
        self, pattern: str, path: str = ".", include: str | None = None, ignore_case: bool = False
    ):
        return core.grep(
            self.workspace_root,
            pattern,
            path=path,
            include=include,
            ignore_case=ignore_case,
            extra_roots=self.additional_roots,
            allow_outside=self._allow_outside_workspace(),
        )

    def _h_glob(self, pattern: str, path: str = "."):
        return core.glob(
            self.workspace_root,
            pattern,
            path=path,
            extra_roots=self.additional_roots,
            allow_outside=self._allow_outside_workspace(),
        )

    def _h_archive(
        self,
        step_ids: list[int],
        thread_id: str | None = None,
        offset: int = 0,
        limit_bytes: int | None = None,
    ):
        if self.archive_store is None:
            return core.ToolResult(ok=False, error="archive store unavailable", tool_name="archive")
        tid = thread_id or self.thread_id
        return core.archive_tool(
            self.archive_store,
            self.workspace_root,
            tid,
            step_ids,
            offset=offset,
            limit_bytes=limit_bytes,
        )

    def _h_read_conversation(
        self,
        thread_id: str,
        action: str = "outline",
        query: str = "",
        start_turn: int | None = None,
        end_turn: int | None = None,
        step_ids: list[int] | None = None,
        offset: int = 0,
        max_chars: int = 12_000,
    ):
        return core.read_conversation_tool(
            self.session_store,
            self.archive_store,
            thread_id,
            action=action,
            query=query,
            start_turn=start_turn,
            end_turn=end_turn,
            step_ids=step_ids,
            offset=offset,
            max_chars=max_chars,
        )

    def _h_memory(
        self,
        action: str,
        scope: str = "project",
        name: str = "",
        content: str = "",
        append: bool = False,
    ):
        act = str(action or "").strip().lower()
        if act in ("write", "delete"):
            if self._is_read_only():
                return core.ToolResult(
                    ok=False,
                    error=(
                        f"memory(action={act!r}) blocked: "
                        "read-only sandbox policy forbids memory mutations"
                    ),
                    exit_code=126,
                    tool_name="memory",
                )
            if self._is_plan_mode():
                return core.ToolResult(
                    ok=False,
                    error=(
                        f"memory(action={act!r}) blocked: Plan Mode is active (read-only) "
                        "until the plan is approved via exit_plan_mode"
                    ),
                    exit_code=126,
                    tool_name="memory",
                )
        from ..runtime.memory_store import execute_memory_tool

        return execute_memory_tool(
            self.workspace_root,
            action=action,
            scope=scope,
            name=name,
            content=content,
            append=append,
        )

    async def _h_shell(
        self,
        command: str,
        description: str | None = None,
        timeout_s: float | None = None,
        background: bool = False,
        wait_ms: int | None = None,
        is_daemon: bool = False,
        label: str | None = None,
    ):
        from ..sandbox.launcher import SandboxLauncher

        launcher = self.sandbox or SandboxLauncher(workspace_root=self.workspace_root)
        policy_name = str(getattr(launcher, "policy", "workspace-write"))
        effective_label = label or (
            description.strip() if isinstance(description, str) and description.strip() else None
        )
        if background or (wait_ms is not None and int(wait_ms) > 0):
            if self.task_manager is None:
                return core.ToolResult(
                    ok=False,
                    error="background task manager unavailable",
                    exit_code=1,
                    tool_name="shell",
                )
            res = await self.task_manager.start(
                self.thread_id or "default",
                command,
                sandbox=launcher,
                cwd=self.workspace_root,
                is_daemon=bool(is_daemon),
                wait_ms=int(wait_ms) if wait_ms is not None else None,
                label=effective_label,
            )
            if not res.get("ok"):
                err_text = str(res.get("error") or "background task failed")
                rc_bg = int(res.get("exit_code", 1) or 1)
                if res.get("blocked"):
                    return _format_blocked_shell_result(
                        err_text,
                        policy_name=policy_name,
                        exit_code=rc_bg,
                    )
                return core.ToolResult(
                    ok=False,
                    error=err_text,
                    output=str(res.get("output") or ""),
                    exit_code=rc_bg,
                    tool_name="shell",
                )
            t = res.get("task") or {}
            if res.get("backgrounded"):
                partial = str(res.get("output") or "").strip()
                msg = (
                    f"Started background task {t.get('task_id')} "
                    f"(pid={t.get('pid')}, daemon={t.get('is_daemon')})."
                )
                if partial:
                    msg = f"{msg}\n{partial}"
                return core.ToolResult(ok=True, output=msg, exit_code=0, tool_name="shell")
            return core.ToolResult(
                ok=True,
                output=str(res.get("output") or ""),
                exit_code=int(res.get("exit_code", 0) or 0),
                tool_name="shell",
            )

        eff_timeout_s = float(timeout_s) if timeout_s is not None else self.shell_timeout_s
        res = await launcher.run(command, timeout=eff_timeout_s)
        rc = int(res.get("exit_code", 0) or 0)
        blocked = bool(res.get("blocked", False))
        stdout = str(res.get("stdout") or "")
        stderr = str(res.get("stderr") or "")
        if blocked:
            return _format_blocked_shell_result(
                stderr or "command blocked by sandbox policy",
                policy_name=str(res.get("policy") or policy_name),
                exit_code=rc,
            )
        combined = stdout if not stderr else (f"{stdout}\n[stderr]\n{stderr}".strip())
        if rc != 0:
            sbx_enf = res.get("sandbox_enforcement")
            low_err = stderr.lower()
            if (
                isinstance(sbx_enf, dict)
                and sbx_enf.get("enforced")
                and any(marker in low_err for marker in _OS_SANDBOX_DENY_MARKERS)
            ):
                backend = str(sbx_enf.get("backend") or "os-sandbox")
                eff_pol = str(res.get("policy") or policy_name)
                note = (
                    f"[Security / OS Sandbox Note] Command failed inside active OS sandbox "
                    f"({backend}, policy={eff_pol}). Writes outside the workspace or to "
                    "protected paths such as .git are blocked by the OS sandbox. Choose an "
                    "in-workspace alternative or explain the restriction to the user."
                )
                combined = f"{combined}\n{note}".strip()
        return core.ToolResult(
            ok=(rc == 0),
            output=combined,
            error=(stderr or "command failed") if rc != 0 else None,
            exit_code=rc,
            tool_name="shell",
        )

    async def _h_task(
        self,
        action: str,
        task_id: str | None = None,
        tail_lines: int = 100,
        input: str | None = None,
        timeout_s: float = 30.0,
    ):
        if self.task_manager is None:
            return core.ToolResult(
                ok=False, error="background task manager unavailable", exit_code=1, tool_name="task"
            )
        act = str(action or "").strip().lower()
        if act == "list":
            tasks = self.task_manager.list_tasks(self.thread_id or None)
            return core.ToolResult(
                ok=True,
                output=json.dumps({"tasks": tasks}, ensure_ascii=False),
                tool_name="task",
            )
        if not task_id:
            return core.ToolResult(
                ok=False,
                error=f"task_id is required for action={act!r}",
                exit_code=2,
                tool_name="task",
            )
        try:
            if act == "status":
                t = self.task_manager.get_task(task_id)
                if t is None:
                    raise KeyError(f"unknown task_id: {task_id}")
                return core.ToolResult(
                    ok=True,
                    output=json.dumps({"task": t.to_dict()}, ensure_ascii=False),
                    tool_name="task",
                )
            if act == "logs":
                res = self.task_manager.read_logs(task_id, tail_lines=int(tail_lines))
                return core.ToolResult(
                    ok=True,
                    output=json.dumps(res, ensure_ascii=False),
                    tool_name="task",
                )
            if act == "wait":
                res = await self.task_manager.wait_task(task_id, timeout_s=float(timeout_s))
                return core.ToolResult(
                    ok=True,
                    output=json.dumps(res, ensure_ascii=False),
                    tool_name="task",
                )
            if act == "send_input":
                if self._is_read_only():
                    return core.ToolResult(
                        ok=False,
                        error=(
                            "task(action='send_input') blocked: "
                            "read-only sandbox policy forbids sending interactive input"
                        ),
                        exit_code=126,
                        tool_name="task",
                    )
                if self._is_plan_mode():
                    return core.ToolResult(
                        ok=False,
                        error=(
                            "task(action='send_input') blocked: Plan Mode is active (read-only) "
                            "until the plan is approved via exit_plan_mode"
                        ),
                        exit_code=126,
                        tool_name="task",
                    )
                res = await self.task_manager.send_input(task_id, str(input or ""))
                return core.ToolResult(
                    ok=bool(res.get("ok")),
                    output=json.dumps(res, ensure_ascii=False),
                    error=res.get("error"),
                    exit_code=0 if res.get("ok") else 1,
                    tool_name="task",
                )
            if act == "kill":
                res = await self.task_manager.kill_task(task_id)
                return core.ToolResult(
                    ok=True,
                    output=json.dumps(res, ensure_ascii=False),
                    tool_name="task",
                )
        except KeyError as exc:
            return core.ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="task")
        return core.ToolResult(
            ok=False, error=f"unknown task action: {act!r}", exit_code=2, tool_name="task"
        )

    async def _h_subagent(
        self,
        action: str,
        goal: str | None = None,
        profile: str = "explore",
        role: str | None = None,
        name: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        effort: str | None = None,
        message: str | None = None,
        workspace: str = "inherit",
        background: bool = True,
        run_id: str | None = None,
        since_seq: int = 0,
        timeout_s: float = 90.0,
    ):
        """Dispatch subagent lifecycle and Swarm Message Board tool actions."""
        if self.subagent_manager is None:
            return core.ToolResult(
                ok=False, error="subagent manager unavailable", exit_code=1, tool_name="subagent"
            )
        act = str(action or "").strip().lower()
        if act == "models":
            kernel = self.subagent_manager.kernel
            parent = kernel.threads.get(self.thread_id) if self.thread_id else None
            if parent is None:
                return core.ToolResult(
                    ok=False,
                    error="active thread required for subagent",
                    exit_code=2,
                    tool_name="subagent",
                )
            data = await self.subagent_manager.list_available_models(parent)
            return core.ToolResult(
                ok=True,
                output=json.dumps(data, ensure_ascii=False),
                tool_name="subagent",
            )
        if act == "list":
            runs = self.subagent_manager.list_runs(self.thread_id or None)
            return core.ToolResult(
                ok=True,
                output=json.dumps({"runs": runs}, ensure_ascii=False),
                tool_name="subagent",
            )
        if act == "board_post":
            kernel = self.subagent_manager.kernel
            board = getattr(kernel, "swarm_board", None)
            if board is None:
                return core.ToolResult(
                    ok=False,
                    error="swarm board unavailable",
                    exit_code=1,
                    tool_name="subagent",
                )
            txt = str(message or goal or "").strip()
            if not txt:
                return core.ToolResult(
                    ok=False,
                    error="message is required for action='board_post'",
                    exit_code=2,
                    tool_name="subagent",
                )
            msg = board.post(
                self.thread_id,
                sender="coordinator",
                text=txt,
                sender_thread_id=self.thread_id or None,
            )
            return core.ToolResult(
                ok=True,
                output=json.dumps({"ok": True, "message": msg}, ensure_ascii=False),
                tool_name="subagent",
            )
        if act == "board_read":
            kernel = self.subagent_manager.kernel
            board = getattr(kernel, "swarm_board", None)
            if board is None:
                return core.ToolResult(
                    ok=False,
                    error="swarm board unavailable",
                    exit_code=1,
                    tool_name="subagent",
                )
            data = board.read(self.thread_id, since_seq=int(since_seq or 0))
            return core.ToolResult(
                ok=True,
                output=json.dumps(data, ensure_ascii=False),
                tool_name="subagent",
            )
        if act == "spawn":
            kernel = self.subagent_manager.kernel
            parent = kernel.threads.get(self.thread_id) if self.thread_id else None
            if parent is None:
                return core.ToolResult(
                    ok=False,
                    error="active thread required for subagent",
                    exit_code=2,
                    tool_name="subagent",
                )
            res = await self.subagent_manager.spawn(
                parent,
                goal=str(goal or ""),
                profile=profile,
                role=role,
                name=name,
                model=model,
                provider=provider,
                effort=effort,
                workspace=workspace,
                background=bool(background),
                timeout_s=float(timeout_s),
            )
            return core.ToolResult(
                ok=bool(res.get("ok")),
                output=json.dumps(res, ensure_ascii=False),
                error=res.get("error"),
                exit_code=0 if res.get("ok") else 1,
                tool_name="subagent",
            )
        if act == "send":
            target_id = str(run_id or "").strip()
            if not target_id and name and self.thread_id:
                found = self.subagent_manager.find_run_by_name(self.thread_id, name)
                if found is not None:
                    target_id = found.run_id
            if not target_id:
                return core.ToolResult(
                    ok=False,
                    error="run_id or name is required for action='send'",
                    exit_code=2,
                    tool_name="subagent",
                )
            msg_txt = str(message or goal or "").strip()
            if not msg_txt:
                return core.ToolResult(
                    ok=False,
                    error="message is required for action='send'",
                    exit_code=2,
                    tool_name="subagent",
                )
            try:
                res = await self.subagent_manager.send_message(
                    target_id,
                    msg_txt,
                    background=bool(background),
                    timeout_s=float(timeout_s),
                )
            except KeyError as exc:
                return core.ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="subagent")
            return core.ToolResult(
                ok=bool(res.get("ok")),
                output=json.dumps(res, ensure_ascii=False),
                error=res.get("error"),
                exit_code=0 if res.get("ok") else 1,
                tool_name="subagent",
            )
        if act == "cleanup":
            target_id = str(run_id or "").strip()
            if not target_id and name and self.thread_id:
                found = self.subagent_manager.find_run_by_name(self.thread_id, name)
                if found is not None:
                    target_id = found.run_id
            if not target_id:
                return core.ToolResult(
                    ok=False,
                    error="run_id or name is required for action='cleanup'",
                    exit_code=2,
                    tool_name="subagent",
                )
            try:
                res = await self.subagent_manager.cleanup_worktree(target_id)
            except KeyError as exc:
                return core.ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="subagent")
            return core.ToolResult(
                ok=bool(res.get("ok")),
                output=json.dumps(res, ensure_ascii=False),
                tool_name="subagent",
            )
        if not run_id:
            return core.ToolResult(
                ok=False,
                error=f"run_id is required for action={act!r}",
                exit_code=2,
                tool_name="subagent",
            )
        try:
            if act == "status":
                r = self.subagent_manager.get_run(run_id)
                if r is None:
                    raise KeyError(f"unknown run_id: {run_id}")
                return core.ToolResult(
                    ok=True,
                    output=json.dumps({"run": r.to_dict()}, ensure_ascii=False),
                    tool_name="subagent",
                )
            if act == "wait":
                res = await self.subagent_manager.wait_run(run_id, timeout_s=float(timeout_s))
                return core.ToolResult(
                    ok=bool(res.get("ok")),
                    output=json.dumps(res, ensure_ascii=False),
                    error=res.get("error"),
                    exit_code=0 if res.get("ok") else 1,
                    tool_name="subagent",
                )
            if act == "cancel":
                res = await self.subagent_manager.cancel_run(run_id)
                return core.ToolResult(
                    ok=True,
                    output=json.dumps(res, ensure_ascii=False),
                    tool_name="subagent",
                )
        except KeyError as exc:
            return core.ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="subagent")
        return core.ToolResult(
            ok=False, error=f"unknown subagent action: {act!r}", exit_code=2, tool_name="subagent"
        )

    async def _h_call_deferred_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        source: str | None = None,
    ):
        tname = str(tool_name or "").strip()
        if not tname or tname not in self._deferred_tools:
            available = ", ".join(sorted(self._deferred_tools)) or "(none)"
            return core.ToolResult(
                ok=False,
                error=f"unknown deferred tool: {tname!r} (available: {available})",
                exit_code=127,
                tool_name="call_deferred_tool",
            )
        spec = self._deferred_tools[tname]
        if source and spec.source != source:
            return core.ToolResult(
                ok=False,
                error=f"deferred tool {tname!r} belongs to {spec.source!r}, not {source!r}",
                exit_code=2,
                tool_name="call_deferred_tool",
            )
        call_args = dict(arguments or {})
        try:
            call_args = await self.hook.tools_pre_execute(
                None, self.thread_id or None, tname, call_args
            )
        except HookBlock as block:
            return core.ToolResult(
                ok=False,
                output=(
                    f"[Security / Hook Blocked] {block.reason}. The operation was blocked "
                    "by a security/policy hook; choose a permitted alternative or inform "
                    "the user."
                ),
                error=f"blocked: {block.reason}",
                exit_code=126,
                tool_name="call_deferred_tool",
            )
        try:
            res = spec.handler(**call_args)
            if inspect.isawaitable(res):
                res = await res
        except TypeError as exc:
            return core.ToolResult(ok=False, error=f"bad args: {exc}", exit_code=2, tool_name=tname)
        except RpcError as exc:
            return _rpc_error_to_tool_result(exc, tname)
        except Exception as exc:  # noqa: BLE001
            return core.ToolResult(ok=False, error=str(exc), exit_code=1, tool_name=tname)
        if isinstance(res, core.ToolResult):
            if not res.tool_name:
                res.tool_name = tname
            return res
        return core.ToolResult(ok=True, output=str(res), tool_name=tname)

    def _h_search_marketplace(
        self,
        queries: list[str],
        capability: str | None = None,
        limit: int = 10,
    ):
        if self.marketplace is None:
            return core.ToolResult(
                ok=False,
                error="marketplace unavailable",
                exit_code=1,
                tool_name="search_marketplace",
            )
        terms = [str(q or "").strip() for q in (queries or []) if str(q or "").strip()][:3]
        if not terms:
            terms = [""]
        cap_lim = max(1, min(30, int(limit or 10)))
        seen_ids: set[str] = set()
        merged: list[dict[str, Any]] = []
        for q in terms:
            res = self.marketplace.search(query=q or None, capability=capability, limit=cap_lim)
            for item in res.get("plugins") or []:
                pid = str(item.get("id") or "")
                if not pid or pid in seen_ids:
                    continue
                seen_ids.add(pid)
                merged.append(
                    {
                        "id": pid,
                        "name": item.get("name"),
                        "summary": item.get("summary"),
                        "trust_tier": item.get("trust_tier"),
                        "capabilities": item.get("capabilities"),
                        "installed_version": item.get("installed_version"),
                        "enabled": item.get("enabled"),
                    }
                )
                if len(merged) >= cap_lim:
                    break
            if len(merged) >= cap_lim:
                break
        return core.ToolResult(
            ok=True,
            output=json.dumps(
                {"queries": terms, "count": len(merged), "results": merged},
                ensure_ascii=False,
            ),
            tool_name="search_marketplace",
        )

    async def _h_enter_plan_mode(self, reason: str = "") -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_plan_enter"):
            out = await self.plan_handler._plan_enter(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                reason=str(reason or ""),
            )
            return core.ToolResult(
                ok=True,
                output=json.dumps(out, ensure_ascii=False),
                tool_name="enter_plan_mode",
            )
        return core.ToolResult(
            ok=True,
            output=json.dumps(
                {"ok": True, "plan_mode": True, "reason": str(reason or "")},
                ensure_ascii=False,
            ),
            tool_name="enter_plan_mode",
        )

    async def _h_update_plan(
        self,
        steps: list[dict[str, Any]],
        goal: str = "",
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_plan_update"):
            out = await self.plan_handler._plan_update(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                goal=str(goal or ""),
                steps=list(steps or []),
            )
            return core.ToolResult(
                ok=True,
                output=json.dumps(out, ensure_ascii=False),
                tool_name="update_plan",
            )
        return core.ToolResult(
            ok=True,
            output=json.dumps({"ok": True, "goal": goal, "steps": steps}, ensure_ascii=False),
            tool_name="update_plan",
        )

    async def _h_exit_plan_mode(
        self,
        title: str,
        plan: str,
        summary: str = "",
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_plan_exit"):
            out = await self.plan_handler._plan_exit(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                title=str(title or ""),
                plan=str(plan or ""),
                summary=str(summary or ""),
            )
            ok = bool(out.get("ok", True))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                tool_name="exit_plan_mode",
            )
        return core.ToolResult(
            ok=True,
            output=json.dumps(
                {
                    "ok": True,
                    "decision": "approve",
                    "plan_mode": False,
                    "title": title,
                    "summary": summary,
                },
                ensure_ascii=False,
            ),
            tool_name="exit_plan_mode",
        )

    async def _h_ask_user_question(
        self,
        questions: list[dict[str, Any]],
        title: str = "",
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_ask_user_question"):
            out = await self.plan_handler._ask_user_question(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                title=str(title or ""),
                questions=list(questions or []),
            )
            ok = bool(out.get("ok", False))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                error=out.get("error"),
                tool_name="ask_user_question",
            )
        return core.ToolResult(
            ok=False,
            output=json.dumps(
                {
                    "ok": False,
                    "interactive": False,
                    "cancelled": True,
                    "reason": "non_interactive_session",
                    "message": "Interactive user prompting is unavailable in this environment.",
                },
                ensure_ascii=False,
            ),
            tool_name="ask_user_question",
        )

    async def _h_render_widget(
        self,
        title: str,
        html: str = "",
        spec: dict[str, Any] | None = None,
        summary: str = "",
        height: int | None = None,
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_render_widget"):
            out = await self.plan_handler._render_widget(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                title=str(title or ""),
                html=str(html or ""),
                spec=spec if isinstance(spec, dict) else None,
                summary=str(summary or ""),
                height=height,
            )
            ok = bool(out.get("ok", False))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                error=out.get("error"),
                tool_name="render_widget",
            )
        return core.ToolResult(
            ok=False,
            error="widget renderer unavailable in this runtime",
            exit_code=1,
            tool_name="render_widget",
        )

    async def _h_plugin(
        self,
        action: str,
        plugin_id: str = "",
        source: str = "",
        ref: str = "",
        config: dict[str, Any] | None = None,
        keys: list[str] | None = None,
        reason: str = "",
        reload_plugins: bool = True,
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_plugin_manage"):
            out = await self.plan_handler._tool_plugin_manage(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                action=str(action or ""),
                plugin_id=str(plugin_id or ""),
                source=str(source or ""),
                ref=str(ref or ""),
                config=config if isinstance(config, dict) else None,
                keys=[str(k) for k in keys] if isinstance(keys, list) else None,
                reason=str(reason or ""),
                reload_plugins=bool(reload_plugins),
            )
            ok = bool(out.get("ok", False))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                error=out.get("error"),
                exit_code=0 if ok else 1,
                tool_name="plugin",
            )
        return core.ToolResult(
            ok=False,
            error="plugin management is unavailable in this runtime",
            exit_code=1,
            tool_name="plugin",
        )

    async def _h_context(
        self,
        action: str,
        segment_id: str = "",
        step_range: list[int] | None = None,
        instructions: str = "",
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_context_manage"):
            out = await self.plan_handler._tool_context_manage(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                action=str(action or ""),
                segment_id=str(segment_id or ""),
                step_range=step_range if isinstance(step_range, list) else None,
                instructions=str(instructions or ""),
            )
            ok = bool(out.get("ok", False))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                error=out.get("error"),
                exit_code=0 if ok else 1,
                tool_name="context",
            )
        return core.ToolResult(
            ok=False,
            error="context management is unavailable in this runtime",
            exit_code=1,
            tool_name="context",
        )

    async def _h_automation(
        self,
        action: str,
        automation_id: str = "",
        run_id: str = "",
        name: str = "",
        prompt: str = "",
        description: str = "",
        cron: str = "",
        trigger: dict[str, Any] | None = None,
        template_id: str = "",
        enabled: bool | None = None,
        workspace_root: str = "",
        source: str = "all",
        definition: dict[str, Any] | None = None,
        patch: dict[str, Any] | None = None,
        limit: int = 20,
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_automation_manage"):
            out = await self.plan_handler._tool_automation_manage(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                action=str(action or ""),
                automation_id=str(automation_id or ""),
                run_id=str(run_id or ""),
                name=str(name or ""),
                prompt=str(prompt or ""),
                description=str(description or ""),
                cron=str(cron or ""),
                trigger=trigger if isinstance(trigger, dict) else None,
                template_id=str(template_id or ""),
                enabled=enabled,
                workspace_root=str(workspace_root or ""),
                source=str(source or "all"),
                definition=definition if isinstance(definition, dict) else None,
                patch=patch if isinstance(patch, dict) else None,
                limit=int(limit or 20),
            )
            ok = bool(out.get("ok", False))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                error=out.get("error"),
                exit_code=0 if ok else 1,
                tool_name="automation",
            )
        return core.ToolResult(
            ok=False,
            error="automation management is unavailable in this runtime",
            exit_code=1,
            tool_name="automation",
        )

    async def _h_sandbox_manage(
        self,
        *,
        action: str = "",
        name: str = "",
        snapshot_id: str = "",
        instance_id: str = "",
        count: int = 1,
        workspace_mode: str = "worktree",
        relay_artifacts: bool = False,
        include_tier2: bool = True,
        paths: list[str] | None = None,
        destination: str = "relay",
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_sandbox_manage"):
            out = await self.plan_handler._tool_sandbox_manage(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                action=str(action or ""),
                name=str(name or ""),
                snapshot_id=str(snapshot_id or ""),
                instance_id=str(instance_id or ""),
                count=int(count or 1),
                workspace_mode=str(workspace_mode or "worktree"),
                relay_artifacts=bool(relay_artifacts),
                include_tier2=bool(include_tier2),
                paths=paths if isinstance(paths, list) else None,
                destination=str(destination or "relay"),
            )
            ok = bool(out.get("ok", False))
            return core.ToolResult(
                ok=ok,
                output=json.dumps(out, ensure_ascii=False),
                error=out.get("error"),
                exit_code=0 if ok else 1,
                tool_name="sandbox_manage",
            )
        return core.ToolResult(
            ok=False,
            error="sandbox_manage is unavailable in this runtime",
            exit_code=1,
            tool_name="sandbox_manage",
        )

    async def _h_ptc_exec(
        self,
        *,
        code: str = "",
        description: str = "",
        timeout_s: float = 120.0,
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_ptc_exec"):
            return await self.plan_handler._tool_ptc_exec(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                code=str(code or ""),
                description=str(description or ""),
                timeout_s=float(timeout_s or 120.0),
            )
        return core.ToolResult(
            ok=False,
            error="ptc_exec is unavailable in this runtime",
            exit_code=1,
            tool_name="ptc_exec",
        )

    async def _h_project_tool(
        self,
        *,
        action: str = "",
        name: str = "",
        args: dict[str, Any] | None = None,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        code: str = "",
        overwrite: bool = False,
        timeout_s: float = 120.0,
    ) -> core.ToolResult:
        thread, turn = _CURRENT_TOOL_CTX.get()
        if self.plan_handler is not None and hasattr(self.plan_handler, "_tool_project_tool"):
            return await self.plan_handler._tool_project_tool(
                thread=thread,
                thread_id=self.thread_id,
                turn_id=str(turn or ""),
                action=str(action or ""),
                name=str(name or ""),
                args=args if isinstance(args, dict) else None,
                description=str(description or ""),
                parameters=parameters if isinstance(parameters, dict) else None,
                code=str(code or ""),
                overwrite=bool(overwrite),
                timeout_s=float(timeout_s or 120.0),
            )
        return core.ToolResult(
            ok=False,
            error="project_tool is unavailable in this runtime",
            exit_code=1,
            tool_name="project_tool",
        )


def build_registry(
    workspace_root: str | Path,
    archive_store: Any = None,
    extra_tools: list[ToolSpec] | None = None,
    *,
    sandbox: Any = None,
    task_manager: Any = None,
    subagent_manager: Any = None,
    thread_id: str | None = None,
    allow_subagent_tool: bool = True,
    session_store: Any = None,
    marketplace: Any = None,
    freeze: bool = True,
) -> ToolRegistry:
    """Build a ``ToolRegistry`` with core + optional extra tools and optionally freeze it."""
    reg = ToolRegistry(
        workspace_root,
        archive_store=archive_store,
        sandbox=sandbox,
        task_manager=task_manager,
        subagent_manager=subagent_manager,
        thread_id=thread_id,
        allow_subagent_tool=allow_subagent_tool,
        session_store=session_store,
        marketplace=marketplace,
    )
    for spec in extra_tools or []:
        reg.register(spec)
    if freeze:
        reg.freeze()
    return reg


__all__ = ["ToolRegistry", "ToolSpec", "build_registry", "canonical_json"]
