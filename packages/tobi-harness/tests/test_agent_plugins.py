"""Tests for Agent Plugins open standard (v1.0.0 / v1.1.0) support."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.errors import RpcError
from tobi_harness.plugins import (
    AgentPluginHookRunner,
    MarketplaceManager,
    PluginMcpManager,
    load_manifest,
)
from tobi_harness.plugins.agent_plugins import (
    build_post_tool_profile,
    build_pre_tool_profile,
)

SCHEMA_PLUGIN_11 = "https://agent-plugins.org/schemas/1.1.0/plugin.schema.json"
SCHEMA_PLUGIN_10 = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
SCHEMA_MCP_11 = "https://agent-plugins.org/schemas/1.1.0/mcp.schema.json"
SCHEMA_MCP_10 = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
SCHEMA_HOOKS_11 = "https://agent-plugins.org/schemas/1.1.0/hooks.schema.json"


def _write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def test_parse_minimal_agent_plugin_11_and_unknown_top_level_warning(tmp_path: Path) -> None:
    pdir = tmp_path / "hello"
    _write_json(
        pdir / "plugin.json",
        {
            "$schema": SCHEMA_PLUGIN_11,
            "name": "acme.hello-plugin",
            "displayName": "Hello Plugin",
            "version": "1.2.3",
            "description": "Portable Agent Plugin",
            "license": "MIT",
            "unknownVendorField": {"ignored": True},
        },
    )
    (pdir / "skills" / "greet").mkdir(parents=True)
    (pdir / "skills" / "greet" / "SKILL.md").write_text(
        "---\nname: greet\ndescription: Say hello\n---\nHello!\n", encoding="utf-8"
    )

    man = load_manifest(pdir)
    assert man.plugin_id == "agent-plugins/acme-hello-plugin"
    assert man.plugin.name == "Hello Plugin"
    assert man.version == "1.2.3"
    assert man.plugin.spec_format == "agent-plugins"
    assert man.plugin.spec_version == "1.1.0"
    assert man.plugin.agent_plugin_name == "acme.hello-plugin"
    assert man.capabilities.skills is not None
    assert man.capabilities.skills.paths == ["skills"]
    assert "skills" in man.capability_names()
    assert any("unknownVendorField" in w for w in man.warnings)


@pytest.mark.parametrize(
    "bad_manifest",
    [
        {"name": "missing-schema"},
        {"$schema": "https://example.com/plugin.schema.json", "name": "bad-schema"},
        {"$schema": SCHEMA_PLUGIN_11, "name": "UpperCase"},
        {"$schema": SCHEMA_PLUGIN_11, "name": "bad--hyphen"},
        {"$schema": SCHEMA_PLUGIN_11, "name": "bad..dot"},
        {"$schema": SCHEMA_PLUGIN_11, "name": "-leading"},
        {"$schema": SCHEMA_PLUGIN_11, "name": "trailing."},
        {"$schema": SCHEMA_PLUGIN_11, "name": "ok", "author": {"name": "A", "extra": "nope"}},
    ],
)
def test_invalid_plugin_json_rejected(tmp_path: Path, bad_manifest: dict[str, Any]) -> None:
    pdir = tmp_path / "bad"
    _write_json(pdir / "plugin.json", bad_manifest)
    with pytest.raises(RpcError):
        load_manifest(pdir)


def test_mcp_json_validation_and_permission_inference(tmp_path: Path) -> None:
    pdir = tmp_path / "mcp-plug"
    _write_json(pdir / "plugin.json", {"$schema": SCHEMA_PLUGIN_11, "name": "mcp-plug"})
    _write_json(
        pdir / "mcp.json",
        {
            "$schema": SCHEMA_MCP_11,
            "mcpServers": {
                "local": {
                    "type": "stdio",
                    "command": "python3",
                    "args": ["${PLUGIN_ROOT}/srv.py"],
                    "env": {"MODE": "test"},
                    "cwd": "${PLUGIN_ROOT}",
                },
                "remote": {
                    "type": "streamable-http",
                    "url": "https://mcp.example.org/v1",
                    "headers": {"X-Test": "1"},
                },
            },
        },
    )
    man = load_manifest(pdir)
    assert "mcp" in man.capability_names()
    assert set(man.capabilities.mcp_servers.keys()) == {"local", "remote"}
    assert man.permissions.spawn_subprocesses is True
    assert "mcp.example.org" in man.permissions.network_hosts


@pytest.mark.parametrize(
    "bad_mcp",
    [
        # Mismatched schema version (1.0.0 vs plugin.json 1.1.0)
        {"$schema": SCHEMA_MCP_10, "mcpServers": {}},
        # Shell string in command
        {
            "$schema": SCHEMA_MCP_11,
            "mcpServers": {"s": {"type": "stdio", "command": "node ./server.js --flag"}},
        },
        # Placeholder in command
        {
            "$schema": SCHEMA_MCP_11,
            "mcpServers": {"s": {"type": "stdio", "command": "${PLUGIN_ROOT}/bin/srv"}},
        },
        # Reserved env key
        {
            "$schema": SCHEMA_MCP_11,
            "mcpServers": {
                "s": {"type": "stdio", "command": "node", "env": {"PLUGIN_ROOT": "/tmp"}}
            },
        },
        # Escaping cwd
        {
            "$schema": SCHEMA_MCP_11,
            "mcpServers": {"s": {"type": "stdio", "command": "node", "cwd": "./../outside"}},
        },
    ],
)
def test_invalid_mcp_json_rejected(tmp_path: Path, bad_mcp: dict[str, Any]) -> None:
    pdir = tmp_path / "bad-mcp"
    _write_json(pdir / "plugin.json", {"$schema": SCHEMA_PLUGIN_11, "name": "bad-mcp"})
    _write_json(pdir / "mcp.json", bad_mcp)
    with pytest.raises(RpcError):
        load_manifest(pdir)


def test_hooks_json_rejected_in_10_and_strict_in_11(tmp_path: Path) -> None:
    p10 = tmp_path / "p10"
    _write_json(p10 / "plugin.json", {"$schema": SCHEMA_PLUGIN_10, "name": "p10"})
    _write_json(
        p10 / "hooks.json",
        {
            "$schema": SCHEMA_HOOKS_11,
            "hooks": {"Stop": [{"command": "python3", "args": ["${PLUGIN_ROOT}/h.py"]}]},
        },
    )
    with pytest.raises(RpcError):
        load_manifest(p10)

    p11_bad = tmp_path / "p11-bad"
    _write_json(p11_bad / "plugin.json", {"$schema": SCHEMA_PLUGIN_11, "name": "p11-bad"})
    _write_json(
        p11_bad / "hooks.json",
        {
            "$schema": SCHEMA_HOOKS_11,
            "hooks": {"Stop": [{"command": "python3", "timeout": 10}]},
        },
    )
    with pytest.raises(RpcError):
        load_manifest(p11_bad)


def test_portable_tool_profiles() -> None:
    pre_shell = build_pre_tool_profile("shell", {"command": "pytest -q"})
    assert pre_shell == {"name": "shell", "input": {"command": "pytest -q"}}

    post_shell = build_post_tool_profile(
        "shell", {"command": "pytest -q"}, {"ok": True, "output": "ok", "exit_code": 0}
    )
    assert post_shell == {
        "name": "shell",
        "input": {"command": "pytest -q"},
        "result": {"output": "ok", "exit_code": 0},
    }

    pre_edit = build_pre_tool_profile("apply_patch", {"path": "src/a.py"})
    assert pre_edit == {
        "name": "file.modify",
        "input": {"operations": [{"kind": "edit", "path": "src/a.py"}]},
    }


def test_hook_runner_end_to_end_events(tmp_path: Path) -> None:
    async def _run() -> None:
        pdir = tmp_path / "hook-plug"
        pdir.mkdir()
        hook_script = pdir / "hook.py"
        hook_script.write_text(
            """
import json, os, sys
ev = json.loads(sys.stdin.read())
name = ev["hook_event_name"]
if name == "SessionStart":
    assert os.environ.get("PLUGIN_ROOT")
    assert os.environ.get("PLUGIN_DATA")
    print(json.dumps({"additional_context": "session-banner"}))
elif name == "UserPromptSubmit":
    if "forbidden" in ev["prompt"]:
        print(json.dumps({"decision": "deny", "reason": "blocked-prompt"}))
    else:
        print(json.dumps({"additional_context": "prompt-note"}))
elif name == "PreToolUse":
    prof = ev.get("tool_profile") or {}
    cmd = (prof.get("input") or {}).get("command", "")
    if "rm -rf" in cmd:
        print(json.dumps({"decision": "deny", "reason": "destructive"}))
    elif "echo ok" in cmd:
        print(json.dumps({"decision": "allow"}))
elif name == "PostToolUse":
    print(json.dumps({"additional_context": f"post:{ev['tool_profile']['result']['exit_code']}"}))
elif name == "Stop":
    if not ev["continuation_active"]:
        print(json.dumps({"decision": "continue", "reason": "run final check"}))
""".strip(),
            encoding="utf-8",
        )

        py_exe = Path(sys.executable).name
        _write_json(pdir / "plugin.json", {"$schema": SCHEMA_PLUGIN_11, "name": "hook-plug"})
        _write_json(
            pdir / "hooks.json",
            {
                "$schema": SCHEMA_HOOKS_11,
                "hooks": {
                    ev: [{"command": py_exe, "args": ["${PLUGIN_ROOT}/hook.py"]}]
                    for ev in (
                        "SessionStart",
                        "UserPromptSubmit",
                        "PreToolUse",
                        "PostToolUse",
                        "Stop",
                    )
                },
            },
        )

        man = load_manifest(pdir)
        assert "hooks" in man.capability_names()
        assert man.permissions.spawn_subprocesses is True

        runner = AgentPluginHookRunner(timeout_s=10.0)
        runner.sync_from_plugins([(man, pdir)])
        for handlers in runner._handlers.values():
            for h in handlers:
                h.command = sys.executable

        ss = await runner.run_session_start(session_id="thr_1", cwd=str(tmp_path))
        assert ss.additional_contexts == ["session-banner"]

        ups_ok = await runner.run_user_prompt_submit(
            session_id="thr_1", cwd=str(tmp_path), prompt="hi"
        )
        assert ups_ok.decision is None
        assert ups_ok.additional_contexts == ["prompt-note"]

        ups_deny = await runner.run_user_prompt_submit(
            session_id="thr_1", cwd=str(tmp_path), prompt="forbidden task"
        )
        assert ups_deny.decision == "deny"
        assert ups_deny.reason == "blocked-prompt"

        pre_deny = await runner.run_pre_tool_use(
            session_id="thr_1",
            cwd=str(tmp_path),
            tool_use_id="call_1",
            tool_name="shell",
            tool_input={"command": "rm -rf /"},
        )
        assert pre_deny.decision == "deny"
        assert pre_deny.reason == "destructive"

        pre_allow = await runner.run_pre_tool_use(
            session_id="thr_1",
            cwd=str(tmp_path),
            tool_use_id="call_2",
            tool_name="shell",
            tool_input={"command": "echo ok"},
        )
        assert pre_allow.decision == "allow"

        post = await runner.run_post_tool_use(
            session_id="thr_1",
            cwd=str(tmp_path),
            tool_use_id="call_2",
            tool_name="shell",
            tool_input={"command": "echo ok"},
            tool_result={"ok": True, "output": "ok", "exit_code": 0},
        )
        assert post.additional_contexts == ["post:0"]

        stop1 = await runner.run_stop(
            session_id="thr_1", cwd=str(tmp_path), continuation_active=False
        )
        assert stop1.decision == "continue"
        assert stop1.reason == "run final check"

        stop2 = await runner.run_stop(
            session_id="thr_1", cwd=str(tmp_path), continuation_active=True
        )
        assert stop2.decision is None

    asyncio.run(_run())


def test_plugin_mcp_bridge_stdio_end_to_end(tmp_path: Path) -> None:
    async def _run() -> None:
        pdir = tmp_path / "stdio-mcp"
        pdir.mkdir()
        srv_script = pdir / "server.py"
        srv_script.write_text(
            """
import json, os, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    rid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}}}
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo text",
                        "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}},
                    }
                ]
            },
        }
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        resp = {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "content": [{"type": "text", "text": f"echo:{args.get('msg')}:{os.environ.get('EXTRA_FLAG')}"}],
                "isError": False,
            },
        }
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
""".strip(),
            encoding="utf-8",
        )

        _write_json(pdir / "plugin.json", {"$schema": SCHEMA_PLUGIN_11, "name": "stdio-mcp"})
        _write_json(
            pdir / "mcp.json",
            {
                "$schema": SCHEMA_MCP_11,
                "mcpServers": {
                    "demo": {
                        "type": "stdio",
                        "command": Path(sys.executable).name,
                        "args": ["${PLUGIN_ROOT}/server.py"],
                        "env": {"EXTRA_FLAG": "yes"},
                    }
                },
            },
        )
        man = load_manifest(pdir)
        man.capabilities.mcp_servers["demo"].command = sys.executable

        mgr = PluginMcpManager()
        try:
            errs = await mgr.sync_from_plugins([(man, pdir)])
            assert errs == []
            servers = mgr.list_servers()
            assert len(servers) == 1
            assert servers[0]["connected"] is True
            assert servers[0]["source"] == "plugin:agent-plugins/stdio-mcp"

            specs = mgr.collect_tool_specs()
            assert len(specs) == 1
            assert specs[0].name == "mcp_stdio-mcp_demo_echo"
            res = await specs[0].handler(msg="hello")
            assert res.ok is True
            assert res.output == "echo:hello:yes"
        finally:
            await mgr.aclose()

    asyncio.run(_run())


def test_marketplace_inspect_and_install_agent_plugin(tmp_path: Path) -> None:
    pdir = tmp_path / "src_plug"
    _write_json(
        pdir / "plugin.json",
        {
            "$schema": SCHEMA_PLUGIN_11,
            "name": "portable-kit",
            "displayName": "Portable Kit",
            "version": "1.1.0",
            "description": "Standard Agent Plugin 1.1",
        },
    )
    (pdir / "skills" / "demo").mkdir(parents=True)
    (pdir / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo skill\n---\nBody\n", encoding="utf-8"
    )

    mgr = MarketplaceManager(home_dir=tmp_path / "tobi_home")
    insp = mgr.inspect(local_path=str(pdir))
    assert insp["id"] == "agent-plugins/portable-kit"
    assert insp["spec_format"] == "agent-plugins"
    assert insp["spec_version"] == "1.1.0"
    assert "skills" in insp["capabilities"]

    inst = mgr.install(local_path=str(pdir), accepted_permissions=True)
    assert inst["plugin_id"] == "agent-plugins/portable-kit"
    assert inst["spec_format"] == "agent-plugins"
    assert inst["spec_version"] == "1.1.0"

    installed = mgr.list_installed()
    assert len(installed) == 1
    assert installed[0]["spec_format"] == "agent-plugins"
    assert installed[0]["spec_version"] == "1.1.0"
