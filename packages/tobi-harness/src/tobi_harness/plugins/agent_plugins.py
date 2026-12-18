"""Agent Plugins open standard (v1.0.0 / v1.1.0) parser, validator, and hook runner.

Implements https://agent-plugins.org/ (v1.1.0):
  * ``plugin.json`` manifest validation (unknown top-level keys warned & ignored;
    all other schema violations fatal).
  * ``mcp.json`` server configuration validation, placeholder expansion
    (``${PLUGIN_ROOT}``, ``${PLUGIN_DATA}``), and containment checks.
  * ``hooks.json`` (v1.1.0) portable lifecycle hooks (``SessionStart``,
    ``UserPromptSubmit``, ``PreToolUse``, ``PostToolUse``, ``Stop``) with
    portable ``tool_profile`` mapping and safe ``subproc`` execution.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import urlparse

from ..errors import INVALID_PARAMS, RpcError
from ..paths import tobi_home
from ..sandbox.process_tree import kill_process_tree
from ..sandbox.subproc import spawn_async

logger = logging.getLogger(__name__)

AGENT_PLUGINS_SCHEMA_VERSIONS: dict[str, str] = {
    "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json": "1.0.0",
    "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json": "1.1.0",
}

AGENT_PLUGINS_MCP_SCHEMAS: dict[str, str] = {
    "1.0.0": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
    "1.1.0": "https://agent-plugins.org/schemas/1.1.0/mcp.schema.json",
}

AGENT_PLUGINS_HOOKS_SCHEMAS: dict[str, str] = {
    "1.1.0": "https://agent-plugins.org/schemas/1.1.0/hooks.schema.json",
}

HOOK_EVENT_NAMES: tuple[str, ...] = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "Stop",
)

_PLUGIN_NAME_START_RE = re.compile(r"^[a-z0-9]")
_PLUGIN_NAME_FORBIDDEN_RE = re.compile(r"[^a-z0-9.-]|[.-]$|--|\.\.")
_KNOWN_PLUGIN_TOP_KEYS: frozenset[str] = frozenset(
    {
        "$schema",
        "name",
        "version",
        "displayName",
        "description",
        "author",
        "homepage",
        "repository",
        "license",
        "privacyPolicyUrl",
        "termsOfServiceUrl",
        "keywords",
        "extensions",
    }
)
_KNOWN_AUTHOR_KEYS: frozenset[str] = frozenset({"name", "email", "url"})
_SHELL_META_RE = re.compile(r'[\s;|&><`$()*?\'"]')
_FORBIDDEN_ENV_KEYS: frozenset[str] = frozenset({"PLUGIN_ROOT", "PLUGIN_DATA"})
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")

DEFAULT_HOOK_TIMEOUT_S = 30.0
MAX_HOOK_OUTPUT_BYTES = 256 * 1024


def plugin_data_dir(plugin_id: str) -> Path:
    """Return the per-plugin persistent data directory (``${PLUGIN_DATA}``)."""
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "__", plugin_id.strip())
    return tobi_home() / "plugin-data" / safe


def _validate_agent_plugin_name(name: Any) -> str:
    if not isinstance(name, str) or not (1 <= len(name) <= 64):
        raise RpcError(
            INVALID_PARAMS,
            "Invalid Agent Plugin name: must be a string of 1..64 characters",
        )
    if not _PLUGIN_NAME_START_RE.match(name) or _PLUGIN_NAME_FORBIDDEN_RE.search(name):
        raise RpcError(
            INVALID_PARAMS,
            f"Invalid Agent Plugin name {name!r}: must use [a-z0-9.-], start/end "
            "alphanumeric, and contain no '--' or '..'",
        )
    return name


def _validate_extensions(raw: Any, *, ctx: str) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise RpcError(INVALID_PARAMS, f"{ctx}.extensions must be an object")
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            raise RpcError(
                INVALID_PARAMS,
                f"{ctx}.extensions[{k!r}] must map string namespace to an object",
            )
        out[k] = dict(v)
    return out


def validate_executable_command(command: Any, plugin_root: Path, *, ctx: str) -> str:
    """Validate an Agent Plugins ``command`` token (no shell strings, no escapes)."""
    if not isinstance(command, str) or not command:
        raise RpcError(INVALID_PARAMS, f"{ctx}.command must be a non-empty string")
    if "${PLUGIN_ROOT}" in command or "${PLUGIN_DATA}" in command:
        raise RpcError(
            INVALID_PARAMS,
            f"{ctx}.command must not contain ${{PLUGIN_ROOT}} or ${{PLUGIN_DATA}}; "
            "use a relative './' path or pass placeholders in args",
        )
    if _SHELL_META_RE.search(command):
        raise RpcError(
            INVALID_PARAMS,
            f"{ctx}.command {command!r} must be a single executable token, not a shell string",
        )
    if command.startswith("./"):
        posix = PurePosixPath(command)
        if posix.is_absolute() or ".." in posix.parts:
            raise RpcError(
                INVALID_PARAMS,
                f"{ctx}.command {command!r} must stay within the plugin root",
            )
        root_resolved = plugin_root.resolve()
        candidate = (root_resolved / posix.as_posix()).resolve()
        try:
            candidate.relative_to(root_resolved)
        except ValueError:
            raise RpcError(
                INVALID_PARAMS,
                f"{ctx}.command {command!r} escapes plugin root directory",
            ) from None
        return command
    if "/" in command or "\\" in command or ":" in command:
        raise RpcError(
            INVALID_PARAMS,
            f"{ctx}.command {command!r} must be a bare executable name or './'-relative path",
        )
    return command


def resolve_command_executable(command: str, plugin_root: Path) -> str:
    """Resolve a validated ``command`` token into an executable path or program name."""
    if command.startswith("./"):
        root_resolved = plugin_root.resolve()
        candidate = (root_resolved / PurePosixPath(command).as_posix()).resolve()
        candidate.relative_to(root_resolved)
        return str(candidate)
    return command


def expand_plugin_placeholders(text: str, *, plugin_root: Path, data_dir: Path) -> str:
    """Expand ``${PLUGIN_ROOT}`` and ``${PLUGIN_DATA}`` placeholders."""
    return text.replace("${PLUGIN_ROOT}", str(plugin_root.resolve())).replace(
        "${PLUGIN_DATA}", str(data_dir.resolve())
    )


def validate_and_resolve_cwd(
    cwd: Any,
    *,
    plugin_root: Path,
    data_dir: Path,
    ctx: str,
) -> str:
    """Validate an Agent Plugins MCP ``cwd`` and return the resolved directory path."""
    if not isinstance(cwd, str) or not cwd:
        raise RpcError(INVALID_PARAMS, f"{ctx}.cwd must be a non-empty string")

    if cwd == "${PLUGIN_ROOT}":
        return str(plugin_root.resolve())
    if cwd == "${PLUGIN_DATA}":
        return str(data_dir.resolve())

    if cwd.startswith("./"):
        base = plugin_root.resolve()
        rel = cwd[2:]
    elif cwd.startswith("${PLUGIN_ROOT}/"):
        base = plugin_root.resolve()
        rel = cwd[len("${PLUGIN_ROOT}/") :]
    elif cwd.startswith("${PLUGIN_DATA}/"):
        base = data_dir.resolve()
        rel = cwd[len("${PLUGIN_DATA}/") :]
    else:
        raise RpcError(
            INVALID_PARAMS,
            f"{ctx}.cwd {cwd!r} must start with './', '${{PLUGIN_ROOT}}', or '${{PLUGIN_DATA}}'",
        )

    posix = PurePosixPath(rel)
    if posix.is_absolute() or ".." in posix.parts:
        raise RpcError(INVALID_PARAMS, f"{ctx}.cwd {cwd!r} must not contain '..' or escape root")
    target = (base / posix.as_posix()).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise RpcError(
            INVALID_PARAMS, f"{ctx}.cwd {cwd!r} escapes allowed root directory"
        ) from None
    return str(target)


def parse_agent_mcp_json(
    path: Path,
    *,
    expected_version: str,
    plugin_root: Path,
) -> dict[str, dict[str, Any]]:
    """Parse and validate ``mcp.json`` against Agent Plugins 1.0/1.1 rules."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RpcError(INVALID_PARAMS, f"Failed to parse {path.name}: {exc}") from None

    if not isinstance(raw, dict):
        raise RpcError(INVALID_PARAMS, "mcp.json must be a JSON object")

    extra_top = set(raw.keys()) - {"$schema", "mcpServers"}
    if extra_top:
        raise RpcError(
            INVALID_PARAMS,
            f"mcp.json contains unrecognized top-level keys: {sorted(extra_top)}",
        )

    expected_schema = AGENT_PLUGINS_MCP_SCHEMAS.get(expected_version)
    schema = raw.get("$schema")
    if not isinstance(schema, str) or schema != expected_schema:
        raise RpcError(
            INVALID_PARAMS,
            f"mcp.json $schema {schema!r} must match plugin.json version {expected_version!r} "
            f"({expected_schema!r})",
        )

    servers_raw = raw.get("mcpServers")
    if not isinstance(servers_raw, dict):
        raise RpcError(INVALID_PARAMS, "mcp.json requires an 'mcpServers' object")

    data_dir = plugin_data_dir("preview")
    out: dict[str, dict[str, Any]] = {}
    for sname, sraw in servers_raw.items():
        if not isinstance(sname, str) or not sname.strip():
            raise RpcError(INVALID_PARAMS, "mcp.json server name must be a non-empty string")
        if not isinstance(sraw, dict):
            raise RpcError(INVALID_PARAMS, f"mcp.json server {sname!r} must be an object")
        ctx = f"mcp.json mcpServers[{sname!r}]"
        stype = sraw.get("type")
        if stype == "stdio":
            allowed = {"type", "command", "args", "env", "cwd", "extensions"}
            unknown = set(sraw.keys()) - allowed
            if unknown:
                raise RpcError(INVALID_PARAMS, f"{ctx} has unexpected keys: {sorted(unknown)}")
            cmd = validate_executable_command(sraw.get("command"), plugin_root, ctx=ctx)
            args_raw = sraw.get("args", [])
            if not isinstance(args_raw, list) or not all(isinstance(a, str) for a in args_raw):
                raise RpcError(INVALID_PARAMS, f"{ctx}.args must be an array of strings")
            env_raw = sraw.get("env", {})
            if not isinstance(env_raw, dict):
                raise RpcError(INVALID_PARAMS, f"{ctx}.env must be an object")
            env_clean: dict[str, str] = {}
            for ek, ev in env_raw.items():
                if not isinstance(ek, str) or not isinstance(ev, str):
                    raise RpcError(INVALID_PARAMS, f"{ctx}.env must map strings to strings")
                if ek in _FORBIDDEN_ENV_KEYS:
                    raise RpcError(
                        INVALID_PARAMS,
                        f"{ctx}.env must not declare reserved variable {ek!r}",
                    )
                env_clean[ek] = ev
            cwd_val = sraw.get("cwd")
            if cwd_val is not None:
                validate_and_resolve_cwd(
                    cwd_val, plugin_root=plugin_root, data_dir=data_dir, ctx=ctx
                )
            exts = _validate_extensions(sraw["extensions"], ctx=ctx) if "extensions" in sraw else {}
            out[sname] = {
                "type": "stdio",
                "command": cmd,
                "args": list(args_raw),
                "env": env_clean,
                "cwd": cwd_val,
                "extensions": exts,
            }
        elif stype in ("streamable-http", "sse"):
            allowed = {"type", "url", "headers", "extensions"}
            unknown = set(sraw.keys()) - allowed
            if unknown:
                raise RpcError(INVALID_PARAMS, f"{ctx} has unexpected keys: {sorted(unknown)}")
            url = sraw.get("url")
            if not isinstance(url, str) or not url.strip():
                raise RpcError(INVALID_PARAMS, f"{ctx}.url must be a non-empty string")
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise RpcError(
                    INVALID_PARAMS,
                    f"{ctx}.url {url!r} must be a valid http(s) URL",
                )
            headers_raw = sraw.get("headers", {})
            if not isinstance(headers_raw, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in headers_raw.items()
            ):
                raise RpcError(INVALID_PARAMS, f"{ctx}.headers must map strings to strings")
            exts = _validate_extensions(sraw["extensions"], ctx=ctx) if "extensions" in sraw else {}
            out[sname] = {
                "type": stype,
                "url": url,
                "headers": dict(headers_raw),
                "extensions": exts,
            }
        else:
            raise RpcError(
                INVALID_PARAMS,
                f"{ctx}.type must be one of 'stdio', 'streamable-http', or 'sse' (got {stype!r})",
            )
    return out


def parse_agent_hooks_json(
    path: Path,
    *,
    expected_version: str,
    plugin_root: Path,
) -> dict[str, list[dict[str, Any]]]:
    """Parse and validate ``hooks.json`` against Agent Plugins 1.1.0 rules."""
    expected_schema = AGENT_PLUGINS_HOOKS_SCHEMAS.get(expected_version)
    if expected_schema is None:
        raise RpcError(
            INVALID_PARAMS,
            f"hooks.json is not supported in Agent Plugins {expected_version!r} (requires 1.1.0)",
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RpcError(INVALID_PARAMS, f"Failed to parse {path.name}: {exc}") from None

    if not isinstance(raw, dict):
        raise RpcError(INVALID_PARAMS, "hooks.json must be a JSON object")

    extra_top = set(raw.keys()) - {"$schema", "hooks"}
    if extra_top:
        raise RpcError(
            INVALID_PARAMS,
            f"hooks.json contains unrecognized top-level keys: {sorted(extra_top)}",
        )

    schema = raw.get("$schema")
    if not isinstance(schema, str) or schema != expected_schema:
        raise RpcError(
            INVALID_PARAMS,
            f"hooks.json $schema {schema!r} must match plugin.json version {expected_version!r} "
            f"({expected_schema!r})",
        )

    hooks_raw = raw.get("hooks")
    if not isinstance(hooks_raw, dict):
        raise RpcError(INVALID_PARAMS, "hooks.json requires a 'hooks' object")

    unknown_events = set(hooks_raw.keys()) - set(HOOK_EVENT_NAMES)
    if unknown_events:
        raise RpcError(
            INVALID_PARAMS,
            f"hooks.json contains unsupported hook event(s): {sorted(unknown_events)}",
        )

    out: dict[str, list[dict[str, Any]]] = {}
    for event_name, handlers_raw in hooks_raw.items():
        if not isinstance(handlers_raw, list) or len(handlers_raw) < 1:
            raise RpcError(
                INVALID_PARAMS,
                f"hooks.json hooks.{event_name} must be a non-empty array",
            )
        parsed_handlers: list[dict[str, Any]] = []
        for idx, hraw in enumerate(handlers_raw):
            ctx = f"hooks.json hooks.{event_name}[{idx}]"
            if not isinstance(hraw, dict):
                raise RpcError(INVALID_PARAMS, f"{ctx} must be an object")
            extra_h = set(hraw.keys()) - {"command", "args", "extensions"}
            if extra_h:
                raise RpcError(INVALID_PARAMS, f"{ctx} has unexpected keys: {sorted(extra_h)}")
            cmd = validate_executable_command(hraw.get("command"), plugin_root, ctx=ctx)
            args_raw = hraw.get("args", [])
            if not isinstance(args_raw, list) or not all(isinstance(a, str) for a in args_raw):
                raise RpcError(INVALID_PARAMS, f"{ctx}.args must be an array of strings")
            exts = _validate_extensions(hraw["extensions"], ctx=ctx) if "extensions" in hraw else {}
            parsed_handlers.append(
                {
                    "command": cmd,
                    "args": list(args_raw),
                    "extensions": exts,
                }
            )
        out[event_name] = parsed_handlers
    return out


def parse_agent_plugin_manifest(plugin_dir: Path) -> tuple[dict[str, Any], list[str]]:
    """Parse ``plugin.json`` (plus optional ``skills/``, ``mcp.json``, ``hooks.json``).

    Returns ``(manifest_dict, warnings)`` ready for :func:`parse_manifest`.
    """
    plugin_root = plugin_dir.resolve()
    manifest_path = plugin_root / "plugin.json"
    if not manifest_path.is_file():
        raise RpcError(INVALID_PARAMS, f"Agent Plugin manifest not found: {manifest_path}")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RpcError(INVALID_PARAMS, f"Failed to parse {manifest_path}: {exc}") from None

    if not isinstance(raw, dict):
        raise RpcError(INVALID_PARAMS, "plugin.json must be a JSON object")

    schema = raw.get("$schema")
    if not isinstance(schema, str) or schema not in AGENT_PLUGINS_SCHEMA_VERSIONS:
        raise RpcError(
            INVALID_PARAMS,
            f"Unsupported or missing Agent Plugins $schema {schema!r}; expected one of "
            f"{sorted(AGENT_PLUGINS_SCHEMA_VERSIONS)}",
        )
    spec_version = AGENT_PLUGINS_SCHEMA_VERSIONS[schema]

    warnings: list[str] = []
    unknown_top = sorted(k for k in raw.keys() if k not in _KNOWN_PLUGIN_TOP_KEYS)
    for uk in unknown_top:
        msg = f"Unrecognized top-level property {uk!r} in plugin.json; ignoring per spec"
        warnings.append(msg)
        logger.warning(msg)

    name = _validate_agent_plugin_name(raw.get("name"))

    def _opt_str(key: str) -> str | None:
        val = raw.get(key)
        if val is None:
            return None
        if not isinstance(val, str):
            raise RpcError(INVALID_PARAMS, f"plugin.json.{key} must be a string")
        return val

    display_name = _opt_str("displayName") or name
    raw_version = _opt_str("version")
    version = (
        raw_version.strip() if raw_version and _SEMVER_RE.match(raw_version.strip()) else "0.0.0"
    )
    description = _opt_str("description") or ""
    homepage = _opt_str("homepage")
    repository = _opt_str("repository")
    license_str = _opt_str("license") or "UNLICENSED"
    _opt_str("privacyPolicyUrl")
    _opt_str("termsOfServiceUrl")

    if "author" in raw and raw["author"] is not None:
        author = raw["author"]
        if not isinstance(author, dict):
            raise RpcError(INVALID_PARAMS, "plugin.json.author must be an object")
        bad_author = set(author.keys()) - _KNOWN_AUTHOR_KEYS
        if bad_author:
            raise RpcError(
                INVALID_PARAMS,
                f"plugin.json.author has unexpected keys: {sorted(bad_author)}",
            )
        for ak, av in author.items():
            if not isinstance(av, str):
                raise RpcError(INVALID_PARAMS, f"plugin.json.author.{ak} must be a string")

    if "keywords" in raw and raw["keywords"] is not None:
        kw = raw["keywords"]
        if not isinstance(kw, list) or not all(isinstance(x, str) for x in kw):
            raise RpcError(INVALID_PARAMS, "plugin.json.keywords must be an array of strings")

    if "extensions" in raw and raw["extensions"] is not None:
        _validate_extensions(raw["extensions"], ctx="plugin.json")

    slug = re.sub(r"[^a-z0-9-]+", "-", name).strip("-") or "plugin"
    plugin_id = f"agent-plugins/{slug}"

    capabilities: dict[str, Any] = {}
    permissions: dict[str, Any] = {}
    network_hosts: list[str] = []

    if (plugin_root / "skills").is_dir():
        capabilities["skills"] = {"paths": ["skills"]}

    mcp_path = plugin_root / "mcp.json"
    if mcp_path.is_file():
        mcp_servers = parse_agent_mcp_json(
            mcp_path,
            expected_version=spec_version,
            plugin_root=plugin_root,
        )
        if mcp_servers:
            capabilities["mcp_servers"] = mcp_servers
            for srv in mcp_servers.values():
                if srv["type"] == "stdio":
                    permissions["spawn_subprocesses"] = True
                elif srv["type"] in ("streamable-http", "sse"):
                    host = urlparse(srv["url"]).hostname
                    if host and host not in network_hosts:
                        network_hosts.append(host)

    hooks_path = plugin_root / "hooks.json"
    if hooks_path.is_file():
        hooks = parse_agent_hooks_json(
            hooks_path,
            expected_version=spec_version,
            plugin_root=plugin_root,
        )
        if hooks:
            capabilities["hooks"] = hooks
            permissions["spawn_subprocesses"] = True

    if network_hosts:
        permissions["network_hosts"] = network_hosts

    manifest_dict: dict[str, Any] = {
        "plugin": {
            "id": plugin_id,
            "name": display_name,
            "version": version,
            "description": description,
            "license": license_str,
            "homepage": homepage,
            "repository": repository,
            "tier": "stable",
            "plugin_api": "1",
            "spec_format": "agent-plugins",
            "spec_version": spec_version,
            "agent_plugin_name": name,
        },
        "capabilities": capabilities,
        "permissions": permissions,
    }
    return manifest_dict, warnings


# ---------------------------------------------------------------------------
# Portable tool_profile builders (Agent Plugins 1.1.0)
# ---------------------------------------------------------------------------


def build_pre_tool_profile(
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    tool_source: str = "",
) -> dict[str, Any] | None:
    """Map a Tobi tool invocation to an Agent Plugins 1.1 portable ``tool_profile``."""
    name = (tool_name or "").strip()
    args = tool_input if isinstance(tool_input, dict) else {}

    if tool_source.startswith("mcp:"):
        return {"name": "mcp", "input": {"name": name, "arguments": dict(args)}}

    if name in ("run_shell", "bash", "shell", "exec_command"):
        cmd = args.get("command") or args.get("cmd")
        if isinstance(cmd, str):
            return {"name": "shell", "input": {"command": cmd}}
        return None

    if name in ("read_file", "view_file"):
        path = args.get("path") or args.get("file_path")
        if isinstance(path, str) and path:
            return {"name": "file.read", "input": {"path": path}}
        return None

    if name in ("apply_patch", "edit_file", "write_file", "delete_file"):
        path = args.get("path") or args.get("file_path")
        if isinstance(path, str) and path:
            kind = (
                "write" if name == "write_file" else ("delete" if name == "delete_file" else "edit")
            )
            return {"name": "file.modify", "input": {"operations": [{"kind": kind, "path": path}]}}
        return None

    if name in ("web_fetch", "fetch_url"):
        url = args.get("url")
        if isinstance(url, str) and url:
            return {"name": "web.fetch", "input": {"url": url}}
        return None

    if name in ("web_search", "search_web"):
        queries: list[str] = []
        if isinstance(args.get("queries"), list):
            queries = [str(q) for q in args["queries"] if isinstance(q, str) and q]
        elif isinstance(args.get("query"), str) and args["query"]:
            queries = [args["query"]]
        if queries:
            return {"name": "web.search", "input": {"queries": queries}}
        return None

    return None


def build_post_tool_profile(
    tool_name: str,
    tool_input: dict[str, Any],
    tool_result: dict[str, Any],
    *,
    tool_source: str = "",
) -> dict[str, Any] | None:
    """Map a completed Tobi tool call to an Agent Plugins 1.1 ``toolAfterProfile``."""
    base = build_pre_tool_profile(tool_name, tool_input, tool_source=tool_source)
    if base is None:
        return None

    res = tool_result if isinstance(tool_result, dict) else {}
    ok = bool(res.get("ok", True))
    output = str(res.get("output") or "")
    err = str(res.get("error") or output or "Tool execution failed")
    pname = base["name"]

    if pname == "shell":
        exit_code = int(res.get("exit_code", 0 if ok else 1))
        return {**base, "result": {"output": output, "exit_code": exit_code}}

    if pname == "file.read":
        if ok:
            return {**base, "result": {"content": [{"type": "text", "text": output}]}}
        return {**base, "result": {"error": err}}

    if pname == "file.modify":
        return {**base, "result": {} if ok else {"error": err}}

    if pname == "mcp":
        mcp_res = res.get("mcp_result")
        if isinstance(mcp_res, dict):
            return {**base, "result": mcp_res}
        return {
            **base,
            "result": {
                "content": [{"type": "text", "text": output if ok else err}],
                "isError": not ok,
            },
        }

    if pname == "web.fetch":
        status = int(res.get("status_code") or (200 if ok else 500))
        status = max(100, min(599, status))
        return {
            **base,
            "result": {
                "status_code": status,
                "content": [{"type": "text", "text": output if ok else err}],
            },
        }

    if pname == "web.search":
        if not ok:
            return {**base, "result": {"error": err}}
        items_raw = res.get("items")
        items: list[dict[str, Any]] = []
        if isinstance(items_raw, list):
            for it in items_raw:
                if isinstance(it, dict) and isinstance(it.get("url"), str) and it["url"]:
                    entry: dict[str, Any] = {
                        "url": it["url"],
                        "title": str(it.get("title") or it["url"]),
                    }
                    if isinstance(it.get("snippet"), str):
                        entry["snippet"] = it["snippet"]
                    items.append(entry)
        return {**base, "result": {"items": items}}

    return None


# ---------------------------------------------------------------------------
# Portable Hooks Runner (Agent Plugins 1.1.0)
# ---------------------------------------------------------------------------


@dataclass
class RegisteredHookHandler:
    plugin_id: str
    plugin_root: Path
    data_dir: Path
    command: str
    args: list[str] = field(default_factory=list)


@dataclass
class HookDecision:
    decision: Literal["allow", "deny", "continue"] | None = None
    reason: str | None = None
    additional_contexts: list[str] = field(default_factory=list)


class AgentPluginHookRunner:
    """Executes Agent Plugins 1.1 portable lifecycle hooks via ``subproc``."""

    def __init__(self, *, timeout_s: float = DEFAULT_HOOK_TIMEOUT_S) -> None:
        self.timeout_s = max(1.0, float(timeout_s))
        self._handlers: dict[str, list[RegisteredHookHandler]] = {ev: [] for ev in HOOK_EVENT_NAMES}

    def sync_from_plugins(self, plugin_entries: list[tuple[Any, Path]]) -> None:
        """Rebuild the registered hook table from active plugin ``(manifest, plugin_dir)`` pairs."""
        fresh: dict[str, list[RegisteredHookHandler]] = {ev: [] for ev in HOOK_EVENT_NAMES}
        for manifest, plugin_dir in plugin_entries:
            hooks_map = getattr(manifest.capabilities, "hooks", None)
            if not isinstance(hooks_map, dict) or not hooks_map:
                continue
            root = Path(plugin_dir).resolve()
            data_dir = plugin_data_dir(manifest.plugin_id)
            for event_name, handlers in hooks_map.items():
                if event_name not in fresh or not isinstance(handlers, list):
                    continue
                for h in handlers:
                    cmd = getattr(h, "command", None) or (
                        h.get("command") if isinstance(h, dict) else None
                    )
                    args = getattr(h, "args", None)
                    if args is None and isinstance(h, dict):
                        args = h.get("args", [])
                    if not isinstance(cmd, str) or not cmd:
                        continue
                    fresh[event_name].append(
                        RegisteredHookHandler(
                            plugin_id=manifest.plugin_id,
                            plugin_root=root,
                            data_dir=data_dir,
                            command=cmd,
                            args=list(args or []),
                        )
                    )
        self._handlers = fresh

    def has_handlers(self, event_name: str) -> bool:
        return bool(self._handlers.get(event_name))

    async def _invoke_handler(
        self,
        handler: RegisteredHookHandler,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        handler.data_dir.mkdir(parents=True, exist_ok=True)
        exe = resolve_command_executable(handler.command, handler.plugin_root)
        expanded_args = [
            expand_plugin_placeholders(
                a, plugin_root=handler.plugin_root, data_dir=handler.data_dir
            )
            for a in handler.args
        ]
        env = dict(os.environ)
        env["PLUGIN_ROOT"] = str(handler.plugin_root)
        env["PLUGIN_DATA"] = str(handler.data_dir)
        cwd = payload.get("cwd")
        run_cwd = cwd if isinstance(cwd, str) and Path(cwd).is_dir() else str(handler.plugin_root)

        proc = await spawn_async(
            [exe, *expanded_args],
            cwd=run_cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
        )
        stdin_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(stdin_bytes),
                timeout=self.timeout_s,
            )
        except TimeoutError:
            if proc.pid:
                await asyncio.to_thread(kill_process_tree, proc.pid)
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
            logger.warning(
                "Agent Plugin hook timed out (%ss): plugin=%s event=%s cmd=%s",
                self.timeout_s,
                handler.plugin_id,
                payload.get("hook_event_name"),
                handler.command,
            )
            return None
        except asyncio.CancelledError:
            if proc.pid:
                await asyncio.to_thread(kill_process_tree, proc.pid)
            raise

        if proc.returncode != 0:
            err_preview = (stderr_b or b"").decode("utf-8", errors="replace").strip()[:300]
            logger.warning(
                "Agent Plugin hook exited %s: plugin=%s event=%s stderr=%s",
                proc.returncode,
                handler.plugin_id,
                payload.get("hook_event_name"),
                err_preview,
            )
            return None

        text = (stdout_b or b"")[:MAX_HOOK_OUTPUT_BYTES].decode("utf-8", errors="replace").strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            logger.warning(
                "Agent Plugin hook emitted invalid JSON: plugin=%s event=%s err=%s",
                handler.plugin_id,
                payload.get("hook_event_name"),
                exc,
            )
            return None
        if not isinstance(parsed, dict):
            return None
        return parsed

    async def run_session_start(self, *, session_id: str, cwd: str) -> HookDecision:
        handlers = self._handlers.get("SessionStart") or []
        if not handlers:
            return HookDecision()
        payload = {"hook_event_name": "SessionStart", "session_id": session_id, "cwd": cwd}
        contexts: list[str] = []
        for h in list(handlers):
            out = await self._invoke_handler(h, payload)
            if out and set(out.keys()) == {"additional_context"}:
                ctx = out.get("additional_context")
                if isinstance(ctx, str) and ctx.strip():
                    contexts.append(ctx)
        return HookDecision(additional_contexts=contexts)

    async def run_user_prompt_submit(
        self,
        *,
        session_id: str,
        cwd: str,
        prompt: str,
    ) -> HookDecision:
        handlers = self._handlers.get("UserPromptSubmit") or []
        if not handlers:
            return HookDecision()
        payload = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": session_id,
            "cwd": cwd,
            "prompt": prompt,
        }
        contexts: list[str] = []
        for h in list(handlers):
            out = await self._invoke_handler(h, payload)
            if not out:
                continue
            keys = set(out.keys())
            if keys == {"decision", "reason"} and out.get("decision") == "deny":
                reason = out.get("reason")
                if isinstance(reason, str) and reason.strip():
                    return HookDecision(decision="deny", reason=reason.strip())
            elif keys == {"additional_context"}:
                ctx = out.get("additional_context")
                if isinstance(ctx, str) and ctx.strip():
                    contexts.append(ctx)
        return HookDecision(additional_contexts=contexts)

    async def run_pre_tool_use(
        self,
        *,
        session_id: str,
        cwd: str,
        tool_use_id: str,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_source: str = "",
    ) -> HookDecision:
        handlers = self._handlers.get("PreToolUse") or []
        if not handlers:
            return HookDecision()
        payload: dict[str, Any] = {
            "hook_event_name": "PreToolUse",
            "session_id": session_id,
            "cwd": cwd,
            "tool_use_id": tool_use_id,
            "tool_name": tool_name,
            "tool_input": tool_input,
        }
        profile = build_pre_tool_profile(tool_name, tool_input, tool_source=tool_source)
        if profile is not None:
            payload["tool_profile"] = profile
        allow_seen = False
        for h in list(handlers):
            out = await self._invoke_handler(h, payload)
            if not out:
                continue
            keys = set(out.keys())
            if keys == {"decision", "reason"} and out.get("decision") == "deny":
                reason = out.get("reason")
                if isinstance(reason, str) and reason.strip():
                    return HookDecision(decision="deny", reason=reason.strip())
            elif keys == {"decision"} and out.get("decision") == "allow":
                allow_seen = True
        return HookDecision(decision="allow" if allow_seen else None)

    async def run_post_tool_use(
        self,
        *,
        session_id: str,
        cwd: str,
        tool_use_id: str,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_result: dict[str, Any],
        tool_source: str = "",
    ) -> HookDecision:
        handlers = self._handlers.get("PostToolUse") or []
        if not handlers:
            return HookDecision()
        payload: dict[str, Any] = {
            "hook_event_name": "PostToolUse",
            "session_id": session_id,
            "cwd": cwd,
            "tool_use_id": tool_use_id,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_result": tool_result,
        }
        profile = build_post_tool_profile(
            tool_name, tool_input, tool_result, tool_source=tool_source
        )
        if profile is not None:
            payload["tool_profile"] = profile
        contexts: list[str] = []
        for h in list(handlers):
            out = await self._invoke_handler(h, payload)
            if out and set(out.keys()) == {"additional_context"}:
                ctx = out.get("additional_context")
                if isinstance(ctx, str) and ctx.strip():
                    contexts.append(ctx)
        return HookDecision(additional_contexts=contexts)

    async def run_stop(
        self,
        *,
        session_id: str,
        cwd: str,
        continuation_active: bool,
    ) -> HookDecision:
        handlers = self._handlers.get("Stop") or []
        if not handlers:
            return HookDecision()
        payload = {
            "hook_event_name": "Stop",
            "session_id": session_id,
            "cwd": cwd,
            "continuation_active": bool(continuation_active),
        }
        for h in list(handlers):
            out = await self._invoke_handler(h, payload)
            if (
                out
                and set(out.keys()) == {"decision", "reason"}
                and out.get("decision") == "continue"
            ):
                reason = out.get("reason")
                if isinstance(reason, str) and reason.strip():
                    return HookDecision(decision="continue", reason=reason.strip())
        return HookDecision()


__all__ = [
    "AGENT_PLUGINS_HOOKS_SCHEMAS",
    "AGENT_PLUGINS_MCP_SCHEMAS",
    "AGENT_PLUGINS_SCHEMA_VERSIONS",
    "HOOK_EVENT_NAMES",
    "AgentPluginHookRunner",
    "HookDecision",
    "RegisteredHookHandler",
    "build_post_tool_profile",
    "build_pre_tool_profile",
    "expand_plugin_placeholders",
    "parse_agent_hooks_json",
    "parse_agent_mcp_json",
    "parse_agent_plugin_manifest",
    "plugin_data_dir",
    "resolve_command_executable",
    "validate_and_resolve_cwd",
    "validate_executable_command",
]
