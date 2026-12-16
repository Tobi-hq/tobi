"""Tests for pluggable TUI frontend discovery, resolution, CLI wiring, and native launch."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tobi_cli import _runtime as rt
from tobi_cli.cli import _split_prompt, build_parser
from tobi_cli.tui_frontends import (
    TuiLaunchContext,
    discover_tui_frontends,
    launch_native_tui,
    probe_native_tui,
    resolve_tui_frontend,
)


def _write_native_plugin(
    root: Path,
    *,
    plugin_id: str = "acme/native-test",
    frontend_id: str = "native-test",
    priority: int = 100,
    create_binary: bool = True,
    rel_cmd: str = "bin/mock-tui.exe" if sys.platform == "win32" else "bin/mock-tui",
    modes: list[str] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    modes_toml = json.dumps(modes or ["fullscreen", "inline"])
    cmd_toml = json.dumps([rel_cmd])
    manifest = f"""[plugin]
id = "{plugin_id}"
name = "Test Native TUI"
version = "0.1.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[[capabilities.frontend.tui_frontends]]
id = "{frontend_id}"
name = "Test Native TUI"
runtime = "native"
modes = {modes_toml}
priority = {priority}
transports = ["stdio"]
command = {cmd_toml}
"""
    (root / "tobi-plugin.toml").write_text(manifest, encoding="utf-8")
    if create_binary and not rel_cmd.startswith(("/", "\\")) and ".." not in rel_cmd:
        bin_path = root / rel_cmd
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        bin_path.write_text("stub", encoding="utf-8")
    return root


def test_discover_builtins_registry_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    monkeypatch.delenv("TOBI_TUI_PLUGIN_DIRS", raising=False)
    monkeypatch.setattr("tobi_cli.tui_frontends._repo_plugins_dir", lambda: None)

    reg_dir = tmp_path / "tobi_home" / "plugins"
    enabled_dir = _write_native_plugin(
        tmp_path / "installed_enabled",
        plugin_id="acme/enabled-tui",
        frontend_id="native-enabled",
        priority=95,
        create_binary=True,
    )
    disabled_dir = _write_native_plugin(
        tmp_path / "installed_disabled",
        plugin_id="acme/disabled-tui",
        frontend_id="native-disabled",
        priority=99,
        create_binary=True,
    )
    reg_dir.mkdir(parents=True, exist_ok=True)
    (reg_dir / "registry.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "plugins": {
                    "acme/enabled-tui": {"enabled": True, "install_path": str(enabled_dir)},
                    "acme/disabled-tui": {"enabled": False, "install_path": str(disabled_dir)},
                },
            }
        ),
        encoding="utf-8",
    )

    env_plugin = _write_native_plugin(
        tmp_path / "env_plugin",
        plugin_id="acme/env-tui",
        frontend_id="native-env",
        priority=90,
        create_binary=True,
    )
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", str(env_plugin))

    descs = discover_tui_frontends(workspace_root=str(tmp_path / "ws"), registry_dir=reg_dir)
    by_id = {d.id: d for d in descs}

    assert {"python-fullscreen", "python-inline", "native-enabled", "native-env"} <= set(by_id)
    assert "native-disabled" not in by_id
    assert by_id["native-enabled"].available is True
    assert by_id["native-enabled"].source == "registry"
    assert by_id["native-env"].available is True
    assert by_id["native-env"].source == "env"


@pytest.mark.parametrize(
    "bad_cmd",
    [
        "../outside.exe",
        "bin/../../evil.exe",
        "/usr/local/bin/evil",
        "C:\\Windows\\System32\\cmd.exe" if sys.platform == "win32" else "/bin/sh",
    ],
)
def test_path_traversal_and_absolute_paths_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_cmd: str
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    pdir = _write_native_plugin(
        tmp_path / "ws" / "plugins" / "bad-plugin",
        frontend_id="bad-native",
        create_binary=False,
        rel_cmd=bad_cmd,
    )
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", str(pdir))
    descs = discover_tui_frontends(workspace_root=str(tmp_path / "ws"))
    bad = next(d for d in descs if d.id == "bad-native")
    assert bad.available is False
    assert bad.unavailable_reason is not None
    assert "rejected" in bad.unavailable_reason


def test_resolution_precedence_and_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tobi_home = tmp_path / "tobi_home"
    tobi_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TOBI_HOME", str(tobi_home))
    monkeypatch.delenv("TOBI_TUI_FRONTEND", raising=False)
    monkeypatch.setattr("tobi_cli.tui_frontends._repo_plugins_dir", lambda: None)

    ws = tmp_path / "ws"
    built = _write_native_plugin(
        ws / "plugins" / "nat1",
        frontend_id="nat-low",
        priority=80,
        create_binary=True,
    )
    unbuilt = _write_native_plugin(
        ws / "plugins" / "nat2",
        frontend_id="nat-unbuilt",
        priority=120,
        create_binary=False,
    )
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", os.pathsep.join([str(built), str(unbuilt)]))

    # 1. Default without explicit/env/config stays "python" even when native is available
    d_default_tty = resolve_tui_frontend(None, mode="auto", workspace_root=str(ws), is_tty=True)
    assert d_default_tty.id == "python-fullscreen"

    d_default_nontty = resolve_tui_frontend(None, mode="auto", workspace_root=str(ws), is_tty=False)
    assert d_default_nontty.id == "python-inline"

    # 2. Config file setting [tui].frontend = "auto" selects available native (nat-low, priority 80)
    (tobi_home / "config.toml").write_text('[tui]\nfrontend = "auto"\n', encoding="utf-8")
    d_cfg = resolve_tui_frontend(None, mode="auto", workspace_root=str(ws), is_tty=True)
    assert d_cfg.id == "nat-low"

    # 3. Env TOBI_TUI_FRONTEND overrides config.toml
    monkeypatch.setenv("TOBI_TUI_FRONTEND", "python-inline")
    d_env = resolve_tui_frontend(None, mode="auto", workspace_root=str(ws), is_tty=True)
    assert d_env.id == "python-inline"

    # 4. Explicit CLI flag overrides env + config
    d_cli = resolve_tui_frontend("native", mode="fullscreen", workspace_root=str(ws), is_tty=True)
    assert d_cli.id == "nat-low"

    # 5. Explicit unavailable frontend raises clear RuntimeError
    with pytest.raises(RuntimeError, match="unavailable"):
        resolve_tui_frontend("nat-unbuilt", workspace_root=str(ws))

    # 6. Auto falls back cleanly to python when no native binary is available
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", str(unbuilt))
    ws_empty = tmp_path / "ws_empty"
    ws_empty.mkdir()
    d_auto_fallback = resolve_tui_frontend(
        "auto", mode="auto", workspace_root=str(ws_empty), is_tty=True
    )
    assert d_auto_fallback.id == "python-fullscreen"


def test_native_unavailable_raises_helpful_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    monkeypatch.delenv("TOBI_TUI_PLUGIN_DIRS", raising=False)
    monkeypatch.setattr("tobi_cli.tui_frontends._repo_plugins_dir", lambda: None)
    ws = tmp_path / "ws"
    unbuilt = _write_native_plugin(
        ws / "plugins" / "nat-missing",
        frontend_id="nat-missing",
        priority=200,
        create_binary=False,
    )
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", str(unbuilt))
    with pytest.raises(RuntimeError, match="build.py"):
        resolve_tui_frontend("native", workspace_root=str(ws))
    with pytest.raises(RuntimeError, match="unavailable"):
        resolve_tui_frontend("nat-missing", workspace_root=str(ws))


def test_cli_parsing_tui_frontend_and_subcommand() -> None:
    rest, prompt = _split_prompt(["--tui-frontend", "native", "fix", "bug"])
    assert rest == ["--tui-frontend", "native"]
    assert prompt == "fix bug"

    parser = build_parser()
    args1 = parser.parse_args(["--tui-frontend", "native-cpp"])
    assert args1.tui_frontend == "native-cpp"

    args2 = parser.parse_args(["tui", "list", "--json"])
    assert args2.command == "tui"
    assert args2.action == "list"
    assert args2.json is True

    args3 = parser.parse_args(["tui", "probe", "native-cpp", "--json"])
    assert args3.command == "tui"
    assert args3.action == "probe"
    assert args3.target == "native-cpp"
    assert args3.json is True


async def test_cli_tui_list_json_and_native_session_bypass_kernel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TOBI_HOME", str(tmp_path / "tobi_home"))
    ws = tmp_path / "ws"
    pdir = _write_native_plugin(
        ws / "plugins" / "mock-nat",
        frontend_id="mock-nat",
        priority=150,
        create_binary=True,
    )
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", str(pdir))
    monkeypatch.setattr(rt, "_workspace_root", lambda: str(ws))

    rc = await rt.dispatch(build_parser().parse_args(["tui", "list", "--json"]))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    ids = {f["id"]: f for f in payload["frontends"]}
    assert {"python-fullscreen", "python-inline", "mock-nat"} <= set(ids)
    assert ids["mock-nat"]["available"] is True

    # Launching with --tui-frontend mock-nat MUST NOT call _open_client
    called_open = False

    async def _fail_open(_args: Any) -> Any:
        nonlocal called_open
        called_open = True
        raise AssertionError("_open_client should not be called for native frontend")

    launched: dict[str, Any] = {}

    def _fake_launch(desc: Any, ctx: TuiLaunchContext) -> int:
        launched["id"] = desc.id
        launched["ctx"] = ctx
        return 0

    monkeypatch.setattr(rt, "_open_client", _fail_open)
    import tobi_cli.tui_frontends as tf_mod

    monkeypatch.setattr(tf_mod, "launch_native_tui", _fake_launch)

    rest, prompt = _split_prompt(["--tui-frontend", "mock-nat", "--tui", "inline", "hello world"])
    args = build_parser().parse_args(rest)
    args.prompt = prompt
    rc2 = await rt.dispatch(args)
    assert rc2 == 0
    assert called_open is False
    assert launched["id"] == "mock-nat"
    assert launched["ctx"].mode == "inline"
    assert launched["ctx"].prompt == "hello world"


def test_launch_native_tui_propagates_args_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdir = _write_native_plugin(tmp_path / "nat", frontend_id="nat-exec", create_binary=True)
    monkeypatch.setenv("TOBI_TUI_PLUGIN_DIRS", str(pdir))
    desc = resolve_tui_frontend("nat-exec", workspace_root=str(tmp_path))

    captured: dict[str, Any] = {}

    class _FakeCompleted:
        returncode = 0

    def _fake_run(argv: list[str], *, env: dict[str, str], check: bool = False) -> _FakeCompleted:
        captured["argv"] = argv
        captured["env"] = env
        return _FakeCompleted()

    monkeypatch.setattr("tobi_cli.tui_frontends.subprocess.run", _fake_run)
    rc = launch_native_tui(
        desc,
        TuiLaunchContext(
            workspace_root=str(tmp_path),
            mode="fullscreen",
            thread_id="thr_99",
            continue_session=True,
            since_seq=12,
            prompt="run tests",
        ),
    )
    assert rc == 0
    argv = captured["argv"]
    assert argv[0] == desc.command[0]
    assert "--workspace" in argv and str(tmp_path) in argv
    assert "--mode" in argv and "fullscreen" in argv
    assert "--thread" in argv and "thr_99" in argv
    assert "--continue" in argv
    assert "--since-seq" in argv and "12" in argv
    assert "--prompt" in argv and "run tests" in argv
    server_argv = json.loads(captured["env"]["TOBI_SERVER_ARGV"])
    assert server_argv == [sys.executable, "-m", "tobi_harness.app_server", "--stdio"]


def test_native_cpp_binary_probe_and_mock_stdio_e2e(tmp_path: Path) -> None:
    """When plugins/tui-native-cpp binary is built, verify --probe and stdio RPC turn flow."""
    descs = {d.id: d for d in discover_tui_frontends()}
    native_cpp = descs.get("native-cpp")
    if native_cpp is None or not native_cpp.available:
        pytest.skip("plugins/tui-native-cpp binary not built yet")

    probe = probe_native_tui(native_cpp)
    assert isinstance(probe, dict)
    assert probe.get("id") == "native-cpp"
    assert probe.get("runtime") == "native"

    mock_server = tmp_path / "mock_server.py"
    mock_server.write_text(
        """import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    rid = req.get("id")
    m = req.get("method")
    if m == "thread.create":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"thread_id": "thr_mock"}}) + "\\n")
    elif m == "thread.attach":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"thread_id": "thr_mock", "model": "mock-model"}}) + "\\n")
    elif m == "command.list":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"commands": []}}) + "\\n")
    elif m == "turn.start":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"turn_id": "turn_1"}}) + "\\n")
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "thread.event", "params": {"event": "item.delta", "payload": {"kind": "assistant_message", "delta": {"text": "hello from mock"}}}}) + "\\n")
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "thread.event", "params": {"event": "item.completed", "payload": {"kind": "assistant_message", "text": "hello from mock"}}}) + "\\n")
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "thread.event", "params": {"event": "turn.completed", "payload": {}}}) + "\\n")
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {}}) + "\\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["TOBI_ISOLATED"] = "1"
    env["TOBI_HOME"] = str(tmp_path / "tobi_home")
    env["TOBI_SERVER_ARGV"] = json.dumps([sys.executable, str(mock_server)])
    proc = subprocess.run(
        [
            native_cpp.command[0],
            "--workspace",
            str(tmp_path),
            "--mode",
            "inline",
            "--prompt",
            "hi native",
        ],
        input="/exit\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0
    assert "hello from mock" in proc.stdout
