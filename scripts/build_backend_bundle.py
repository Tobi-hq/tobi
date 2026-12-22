#!/usr/bin/env python3
# Copyright 2026 tobi-hq Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build a standalone ``tobi`` CLI + ``tobi-app-server`` PyInstaller ``--onedir`` bundle.

Used by CI/Release builds so Tobi Desktop ships self-contained ``tobi`` and
``tobi-app-server`` executables inside ``resources/backend/`` sharing one
``_internal/`` runtime without requiring a local Python environment.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]

_SRC_PATHS = (
    "packages/tobi-core/src",
    "packages/tobi-harness/src",
    "packages/tobi-cli/src",
    "packages/tobi-plugin-sdk/src",
    "plugins/plan-mode/src",
    "plugins/subagent/src",
)

_ADD_DATA = (
    ("packages/tobi-core/src/tobi_core/compact/prompt.md", "tobi_core/compact"),
    ("packages/tobi-harness/src/tobi_harness/prompts", "tobi_harness/prompts"),
    ("packages/tobi-harness/src/tobi_harness/builtin_skills", "tobi_harness/builtin_skills"),
    ("packages/tobi-cli/src/tobi_cli/man", "tobi_cli/man"),
    ("packages/tobi-plugin-sdk/src/tobi_plugin_sdk", "tobi_plugin_sdk_src/tobi_plugin_sdk"),
)

_COLLECT_DATA = (
    "tobi_core",
    "tobi_harness",
    "tobi_cli",
    "textual",
    "rich",
    "certifi",
)

_COLLECT_SUBMODULES = (
    "tobi_core",
    "tobi_harness",
    "tobi_cli",
    "tobi_plugin_sdk",
    "tobi_plugin_plan_mode",
    "tobi_plugin_subagent",
    "httpx",
    "httpcore",
)

_METADATA_DISTS = (
    "tobi-core",
    "tobi-harness",
    "tobi-cli",
    "tobi-plugin-sdk",
    "tobi-plugin-plan-mode",
    "tobi-plugin-subagent",
)

_HIDDEN_IMPORTS = (
    "psutil",
    "yaml",
    "h2",
    "hpack",
    "hyperframe",
    "socksio",
    "certifi",
    "truststore",
    # Stdlib modules commonly imported by Stable Tier plugins inside the bundled
    # `tobi-plugin-host` runtime even when `tobi-harness` does not import them directly.
    "html",
    "html.parser",
    "html.entities",
    "xml.etree.ElementTree",
    "xml.sax.saxutils",
    "http.cookies",
    "urllib.robotparser",
    "csv",
    "configparser",
    "difflib",
    "shlex",
    "mimetypes",
    "decimal",
    "fractions",
    "statistics",
    "gzip",
    "bz2",
    "lzma",
    "zipfile",
    "tarfile",
    "hmac",
    "secrets",
)

_REQUIRED_BUNDLED_FILES = (
    "tobi_harness/prompts/base.md",
    "tobi_harness/prompts/env.md",
    "tobi_harness/prompts/memory.md",
    "tobi_harness/prompts/tool_memory.md",
    "tobi_harness/prompts/cmd_init.md",
    "tobi_harness/prompts/cmd_review.md",
    "tobi_harness/prompts/cmd_grill_me.md",
    "tobi_harness/prompts/cmd_skill_invoke.md",
    "tobi_harness/prompts/skills_index_header.md",
    "tobi_harness/prompts/continuation_truncated.md",
    "tobi_harness/prompts/wrapup_max_steps.md",
    "tobi_harness/prompts/auto_approver.md",
    "tobi_harness/prompts/goal_mode.md",
    "tobi_harness/prompts/goal_continuation.md",
    "tobi_harness/builtin_skills/tobi-plugin-dev/SKILL.md",
    "tobi_harness/builtin_skills/tobi-plugin-dev/references/provider-api.md",
    "tobi_plugin_sdk_src/tobi_plugin_sdk/__init__.py",
    "tobi_plugin_sdk_src/tobi_plugin_sdk/provider.py",
    "tobi_core/compact/prompt.md",
    "tobi_cli/man/help.md",
)


def _exe_name(stem: str) -> str:
    return f"{stem}.exe" if sys.platform == "win32" else stem


def _smoke_test_bundle(output_dir: Path, cli_exe: Path, server_exe: Path) -> None:
    if not cli_exe.is_file():
        raise FileNotFoundError(f"Bundled CLI executable not found: {cli_exe}")
    if not server_exe.is_file():
        raise FileNotFoundError(f"Bundled backend executable not found: {server_exe}")

    internal_dir = output_dir / "_internal"
    for rel in _REQUIRED_BUNDLED_FILES:
        candidate = internal_dir / rel
        if not candidate.is_file():
            raise FileNotFoundError(f"Missing bundled data file inside _internal: {candidate}")

    cli_res = subprocess.run(
        [str(cli_exe), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    if cli_res.returncode != 0 or not cli_res.stdout.strip().startswith("tobi "):
        raise RuntimeError(
            "Smoke test failed for `tobi --version`.\n"
            f"returncode={cli_res.returncode}\n"
            f"stdout={cli_res.stdout[:500]}\n"
            f"stderr={cli_res.stderr[:500]}"
        )

    with (
        tempfile.TemporaryDirectory(prefix="tobi-smoke-home-") as tmp_home,
        tempfile.TemporaryDirectory(prefix="tobi-smoke-ws-") as tmp_ws,
    ):
        smoke_env = dict(os.environ)
        smoke_env["TOBI_HOME"] = tmp_home
        reqs = (
            "\n".join(
                [
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "command.list", "params": {}}),
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "thread.create",
                            "params": {"workspace_root": tmp_ws},
                        }
                    ),
                ]
            )
            + "\n"
        )

        proc = subprocess.Popen(
            [str(server_exe), "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=smoke_env,
        )
        try:
            stdout_data, stderr_data = proc.communicate(input=reqs, timeout=25)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise RuntimeError(f"Smoke test timed out waiting for {server_exe} --stdio") from None

    by_id: dict[int, dict[str, object]] = {}
    for raw_line in stdout_data.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and isinstance(payload.get("id"), int):
            by_id[payload["id"]] = payload

    for expected_id, label in ((1, "command.list"), (2, "thread.create")):
        resp = by_id.get(expected_id)
        if not resp or "error" in resp or "result" not in resp:
            raise RuntimeError(
                f"Smoke test RPC {label!r} (id={expected_id}) failed: {resp!r}\n"
                f"returncode={proc.returncode}\nstdout={stdout_data[:1000]}\nstderr={stderr_data[:1000]}"
            )

    thread_result = by_id[2]["result"]
    if not isinstance(thread_result, dict) or not str(
        thread_result.get("thread_id", "")
    ).startswith("thr_"):
        raise RuntimeError(f"Unexpected thread.create result: {thread_result!r}")

    ph_req = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "host.initialize",
                "params": {"plugin_api": "1", "server_version": "0.1.0", "capabilities": []},
            }
        )
        + "\n"
    )
    ph_proc = subprocess.Popen(
        [str(server_exe), "--plugin-host"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        ph_out, ph_err = ph_proc.communicate(input=ph_req, timeout=20)
    except subprocess.TimeoutExpired:
        ph_proc.kill()
        ph_proc.communicate()
        raise RuntimeError(f"Smoke test timed out waiting for {server_exe} --plugin-host") from None

    ph_resp: dict[str, object] | None = None
    for raw_line in ph_out.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and parsed.get("id") == 1:
            ph_resp = parsed
            break
    ph_result = ph_resp.get("result") if isinstance(ph_resp, dict) else None
    if not isinstance(ph_result, dict) or ph_result.get("plugin_api") != "1":
        raise RuntimeError(
            "Smoke test failed for `--plugin-host` handshake.\n"
            f"returncode={ph_proc.returncode}\nstdout={ph_out[:1000]}\nstderr={ph_err[:1000]}"
        )

    sdk_res = subprocess.run(
        [str(cli_exe), "plugin", "sdk-path", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    if sdk_res.returncode != 0:
        raise RuntimeError(
            "Smoke test failed for `tobi plugin sdk-path --json`.\n"
            f"returncode={sdk_res.returncode}\nstdout={sdk_res.stdout[:500]}\nstderr={sdk_res.stderr[:500]}"
        )
    try:
        sdk_info = json.loads(sdk_res.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Invalid JSON from `tobi plugin sdk-path --json`: {sdk_res.stdout[:500]}"
        ) from exc
    if (
        not isinstance(sdk_info, dict)
        or not (Path(str(sdk_info.get("package_dir", ""))) / "provider.py").is_file()
    ):
        raise RuntimeError(
            f"Bundled tobi_plugin_sdk provider.py missing from sdk-path output: {sdk_info!r}"
        )


def build_bundle(output_dir: Path, *, skip_smoke: bool = False) -> Path:
    """Build the ``--onedir`` PyInstaller ``tobi`` + ``tobi-app-server`` bundle."""
    with tempfile.TemporaryDirectory(prefix="tobi-pyinstaller-") as tmp:
        tmp_path = Path(tmp)
        entry_script = tmp_path / "tobi_multicall_entry.py"
        entry_script.write_text(
            "import sys\n"
            "from pathlib import Path\n\n"
            "try:\n"
            "    from tobi_harness.tls import configure_tls\n\n"
            "    configure_tls()\n"
            "except Exception:\n"
            "    pass\n\n"
            "stem = Path(sys.executable).stem.lower()\n"
            'if stem == "tobi-plugin-host" or (len(sys.argv) > 1 and sys.argv[1] == "--plugin-host"):\n'
            '    if len(sys.argv) > 1 and sys.argv[1] == "--plugin-host":\n'
            "        sys.argv.pop(1)\n"
            "    from tobi_plugin_sdk.runner import main\n"
            'elif stem == "tobi-app-server":\n'
            "    from tobi_harness.app_server.__main__ import main\n"
            "else:\n"
            "    from tobi_cli.__main__ import main\n\n"
            "if __name__ == '__main__':\n"
            "    raise SystemExit(main())\n",
            encoding="utf-8",
        )
        dist_path = tmp_path / "dist"
        work_path = tmp_path / "work"
        spec_path = tmp_path / "spec"

        cmd: list[str] = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onedir",
            "--name",
            "tobi",
            "--distpath",
            str(dist_path),
            "--workpath",
            str(work_path),
            "--specpath",
            str(spec_path),
        ]

        py_paths: list[str] = []
        for rel in _SRC_PATHS:
            src_dir = _REPO_ROOT / rel
            if src_dir.is_dir():
                src_str = str(src_dir)
                cmd.extend(["--paths", src_str])
                py_paths.append(src_str)

        for src_rel, dst_rel in _ADD_DATA:
            src_path = _REPO_ROOT / src_rel
            if not src_path.exists():
                raise FileNotFoundError(f"Required bundle data path missing: {src_path}")
            cmd.extend(["--add-data", f"{src_path}{os.pathsep}{dst_rel}"])

        for pkg in _COLLECT_DATA:
            cmd.extend(["--collect-data", pkg])

        for pkg in _COLLECT_SUBMODULES:
            cmd.extend(["--collect-submodules", pkg])

        for dist_name in _METADATA_DISTS:
            try:
                importlib.metadata.distribution(dist_name)
                cmd.extend(["--copy-metadata", dist_name])
            except importlib.metadata.PackageNotFoundError:
                print(
                    f"[build_backend_bundle] warning: metadata missing for {dist_name!r}",
                    file=sys.stderr,
                )

        for mod in _HIDDEN_IMPORTS:
            cmd.extend(["--hidden-import", mod])

        if importlib.util.find_spec("truststore") is not None:
            cmd.extend(["--hidden-import", "truststore", "--collect-submodules", "truststore"])

        cmd.append(str(entry_script))

        pyinstaller_env = dict(os.environ)
        existing_pp = pyinstaller_env.get("PYTHONPATH", "")
        if existing_pp:
            py_paths.append(existing_pp)
        if py_paths:
            pyinstaller_env["PYTHONPATH"] = os.pathsep.join(py_paths)

        print(f"[build_backend_bundle] running: {' '.join(cmd)}")
        subprocess.run(cmd, cwd=str(_REPO_ROOT), env=pyinstaller_env, check=True)

        built_dir = dist_path / "tobi"
        if not built_dir.is_dir():
            raise FileNotFoundError(f"Expected PyInstaller output directory missing: {built_dir}")

        if output_dir.exists():
            shutil.rmtree(output_dir)
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(built_dir, output_dir, symlinks=True)

    cli_exe = output_dir / _exe_name("tobi")
    server_exe = output_dir / _exe_name("tobi-app-server")
    shutil.copy2(cli_exe, server_exe)

    if not skip_smoke:
        _smoke_test_bundle(output_dir, cli_exe, server_exe)
        print(f"[build_backend_bundle] smoke test passed: {cli_exe} & {server_exe}")
    else:
        print(f"[build_backend_bundle] built bundle (smoke skipped): {cli_exe} & {server_exe}")
    return server_exe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone tobi CLI + server bundle")
    parser.add_argument(
        "--output",
        default=str(_REPO_ROOT / "apps" / "desktop" / "resources" / "backend"),
        help="Destination directory for the --onedir bundle",
    )
    parser.add_argument(
        "--skip-smoke",
        action="store_true",
        help="Skip spawning the bundled binaries to verify CLI and stdio JSON-RPC",
    )
    args = parser.parse_args(argv)
    build_bundle(Path(args.output).resolve(), skip_smoke=bool(args.skip_smoke))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
