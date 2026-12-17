"""Tests for argument parsing and thread-create parameter derivation."""

from __future__ import annotations

import pytest
from tobi_cli.cli import (
    PERMISSION_TO_POLICY,
    _resolve_policies,
    _split_prompt,
    _thread_create_params,
    build_parser,
)


def test_parser_defaults() -> None:
    args = build_parser().parse_args([])
    assert args.output_format == "text"
    assert args.continue_session is False


def test_split_prompt_positional() -> None:
    rest, prompt = _split_prompt(["hello world"])
    assert prompt == "hello world"
    assert rest == []


def test_split_prompt_with_flags() -> None:
    rest, prompt = _split_prompt(["--model", "m", "explain", "this"])
    assert prompt == "explain this"
    assert rest == ["--model", "m"]


def test_split_prompt_subcommand_not_prompt() -> None:
    rest, prompt = _split_prompt(["doctor"])
    assert prompt is None
    assert rest == ["doctor"]


def test_parser_print_with_output_format() -> None:
    args = build_parser().parse_args(["-p", "explain", "--output-format", "json"])
    assert args.print_prompt == "explain"
    assert args.output_format == "json"


def test_parser_flags() -> None:
    args = build_parser().parse_args(
        [
            "--model",
            "claude-sonnet-4-5",
            "--profile",
            "midtier-fast",
            "--effort",
            "high",
            "--plan",
            "--sandbox",
            "workspace-write",
            "--permission-mode",
            "auto",
            "--worktree",
            "--bare",
            "--append-system-prompt",
            "be terse",
            "--tui",
            "inline",
            "-d",
            "rpc,compact",
        ]
    )
    assert args.model == "claude-sonnet-4-5"
    assert args.profile == "midtier-fast"
    assert args.effort == "high"
    assert args.plan is True
    assert args.sandbox == "workspace-write"
    assert args.permission_mode == "auto"
    assert args.worktree is True
    assert args.bare is True
    assert args.append_system_prompt == "be terse"
    assert args.tui == "inline"
    assert args.debug == "rpc,compact"

    rest, prompt = _split_prompt(["--tui", "fullscreen", "hello", "world"])
    assert rest == ["--tui", "fullscreen"]
    assert prompt == "hello world"


@pytest.mark.parametrize(
    "cmdtuple",
    [
        ("serve",),
        ("attach", "thr_1"),
        ("remote-control",),
        ("rc",),
        ("doctor",),
        ("mcp", "list"),
        ("plugin", "list"),
        ("auth", "status"),
        ("acp",),
    ],
)
def test_subcommands_parse(cmdtuple: tuple[str, ...]) -> None:
    args = build_parser().parse_args(list(cmdtuple))
    assert args.command == cmdtuple[0] or (cmdtuple[0] == "rc" and args.command == "rc")


def test_permission_mode_derives_policy() -> None:
    args = build_parser().parse_args(["--permission-mode", "full"])
    sandbox, approval = _resolve_policies(args)
    assert (sandbox, approval) == PERMISSION_TO_POLICY["full"]


def test_thread_create_params_shape() -> None:
    args = build_parser().parse_args(
        [
            "--model",
            "m",
            "--profile",
            "frontier-cloud",
            "--permission-mode",
            "auto",
            "--bare",
            "--append-system-prompt",
            "x",
        ]
    )
    params = _thread_create_params(args, "/ws")
    assert params["workspace_root"] == "/ws"
    assert params["model"] == "m"
    assert params["profile"] == "frontier-cloud"
    assert params["sandbox_policy"] == "workspace-write"
    assert params["approval_policy"] == "on-request"
    assert params["bare"] is True
    assert params["append_system_prompt"] == "x"


async def test_serve_dispatch_invokes_harness_serve(monkeypatch, capsys) -> None:
    import tobi_harness.app_server.__main__ as app_server_main
    from tobi_cli._runtime import dispatch

    captured: dict = {}
    sentinel_kernel = object()

    def fake_build_kernel(*, workspace_root=None):
        captured["workspace_root"] = workspace_root
        return sentinel_kernel

    async def fake_run_http(kernel, host, port, version):
        captured["kernel"] = kernel
        captured["host"] = host
        captured["port"] = port
        captured["version"] = version

    monkeypatch.setattr(app_server_main, "build_kernel", fake_build_kernel)
    monkeypatch.setattr(app_server_main, "_run_http", fake_run_http)

    args = build_parser().parse_args(["serve", "--host", "127.0.0.1", "--port", "8765"])
    args.prompt = None
    rc = await dispatch(args)
    io = capsys.readouterr()
    assert rc == 0
    assert io.err == ""
    assert captured["kernel"] is sentinel_kernel
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8765


async def test_plugin_sdk_path_cli(capsys) -> None:
    import json
    from pathlib import Path

    from tobi_cli._runtime import dispatch

    args_text = build_parser().parse_args(["plugin", "sdk-path"])
    args_text.prompt = None
    rc_text = await dispatch(args_text)
    out_text = capsys.readouterr()
    assert rc_text == 0
    assert out_text.err == ""
    sdk_root = Path(out_text.out.strip())
    assert (sdk_root / "tobi_plugin_sdk" / "provider.py").is_file()

    args_json = build_parser().parse_args(["plugin", "sdk-path", "--json"])
    args_json.prompt = None
    rc_json = await dispatch(args_json)
    out_json = capsys.readouterr()
    assert rc_json == 0
    assert out_json.err == ""
    payload = json.loads(out_json.out)
    assert Path(payload["pythonpath"]) == sdk_root
    assert (Path(payload["package_dir"]) / "provider.py").is_file()
    assert "provider.py" in payload["files"]
