"""Tests for DockerSandboxBackend / DockerSandboxSession and scripts/live_eval.py."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from tobi_core.seams import SandboxBackend, SandboxSession

from tobi_harness.errors import INVALID_PARAMS, PATH_OUTSIDE_WORKSPACE, RpcError
from tobi_harness.sandbox import docker_backend
from tobi_harness.sandbox.docker_backend import (
    DEFAULT_DOCKER_IMAGE,
    DockerProbeResult,
    DockerSandboxBackend,
    DockerSandboxSession,
    _scrub_docker_cli_env,
    probe_docker,
)
from tobi_harness.sandbox.local_session import (
    PLUGIN_HOST_UNAVAILABLE,
    PLUGIN_PERMISSION_DENIED,
)
from tobi_harness.sandbox.registry import SandboxBackendRegistry
from tobi_harness.sandbox.subproc import run_sync

_REPO_ROOT = Path(__file__).resolve().parents[3]
_LIVE_EVAL_PATH = _REPO_ROOT / "scripts" / "live_eval.py"


def _load_live_eval_module() -> Any:
    spec = importlib.util.spec_from_file_location("tobi_live_eval_test_mod", _LIVE_EVAL_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeAsyncProc:
    """Minimal async subprocess stand-in for Docker exec lifecycle tests."""

    def __init__(
        self,
        *,
        returncode: int = 0,
        stdout: bytes = b"ok\n",
        stderr: bytes = b"",
        pid: int = 424242,
        hang: bool = False,
    ) -> None:
        self.returncode: int | None = returncode
        self._stdout = stdout
        self._stderr = stderr
        self.pid = pid
        self._hang = hang
        self._unblock = asyncio.Event()

    async def communicate(self) -> tuple[bytes, bytes]:
        if self._hang:
            await self._unblock.wait()
            return b"", b""
        return self._stdout, self._stderr


class TestDockerProbeAndRegistry(unittest.IsolatedAsyncioTestCase):
    def test_registry_registers_docker_without_changing_default(self) -> None:
        registry = SandboxBackendRegistry()
        backends = registry.list_backends()
        ids = [b.backend_id for b in backends]
        self.assertGreaterEqual(len(ids), 2)
        # Default backend stays local-os first.
        self.assertEqual(ids[0], "local-os")
        self.assertIn("docker", ids)

        dkr = registry.get("docker")
        self.assertIsInstance(dkr, DockerSandboxBackend)
        self.assertIsInstance(dkr, SandboxBackend)
        self.assertEqual(dkr.info.kind, "local_container")
        self.assertEqual(dkr.info.fs_mode, "host_shared")
        self.assertTrue(dkr.info.supports_network_isolation)
        self.assertTrue(dkr.info.supports_ro_git)
        self.assertEqual(
            dkr.info.supported_policies,
            ["read-only", "workspace-write", "danger-full-access"],
        )

        # Honesty checks accept network isolation & ro .git on docker backend.
        validated = registry.validate_policy(
            "docker",
            "workspace-write",
            require_network_isolation=True,
            require_ro_git=True,
        )
        self.assertEqual(validated.backend_id, "docker")

    def test_probe_docker_missing_binary(self) -> None:
        with patch.object(docker_backend.shutil, "which", return_value=None):
            res = probe_docker()
        self.assertFalse(res.available)
        self.assertIsNone(res.binary)
        self.assertIn("not found", res.reason.lower())

    def test_probe_docker_daemon_stopped_or_error(self) -> None:
        stopped = subprocess.CompletedProcess(
            args=["docker", "info"],
            returncode=1,
            stdout="",
            stderr="Cannot connect to the Docker daemon",
        )
        with (
            patch.object(docker_backend.shutil, "which", return_value="/usr/bin/docker"),
            patch.object(docker_backend, "run_sync", return_value=stopped),
        ):
            res = probe_docker()
        self.assertFalse(res.available)
        self.assertIn("daemon", res.reason.lower())

        with (
            patch.object(docker_backend.shutil, "which", return_value="/usr/bin/docker"),
            patch.object(docker_backend, "run_sync", side_effect=OSError("spawn failed")),
        ):
            res_err = probe_docker()
        self.assertFalse(res_err.available)
        self.assertIn("spawn failed", res_err.reason)

    def test_probe_docker_available(self) -> None:
        ok_proc = subprocess.CompletedProcess(
            args=["docker", "info"],
            returncode=0,
            stdout="27.3.1\n",
            stderr="",
        )
        with (
            patch.object(docker_backend.shutil, "which", return_value="/usr/bin/docker"),
            patch.object(docker_backend, "run_sync", return_value=ok_proc),
        ):
            res = probe_docker()
        self.assertTrue(res.available)
        self.assertEqual(res.server_version, "27.3.1")
        self.assertEqual(res.binary, "/usr/bin/docker")

    async def test_create_session_fails_cleanly_when_docker_unavailable(self) -> None:
        backend = DockerSandboxBackend()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with patch.object(
                docker_backend,
                "probe_docker",
                return_value=DockerProbeResult(available=False, reason="daemon stopped"),
            ):
                with self.assertRaises(RpcError) as ctx:
                    await backend.create_session("thr_1", tmp, "workspace-write")
            self.assertEqual(ctx.exception.code, PLUGIN_HOST_UNAVAILABLE)
            self.assertIn("daemon stopped", ctx.exception.message)

    async def test_docker_config_toml_overrides_and_precedence(self) -> None:
        backend = DockerSandboxBackend(check_availability_on_create=False)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ws = Path(tmp)
            cfg_dir = ws / ".tobi"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (cfg_dir / "config.toml").write_text(
                "[sandbox.docker]\n"
                'image = "ubuntu:24.04"\n'
                "allow_network = true\n"
                'memory_limit = "1g"\n'
                "cpus = 2\n"
                "pids_limit = 256\n",
                encoding="utf-8",
            )
            sess = await backend.create_session("thr_cfg", str(ws), "workspace-write")
            argv = sess.build_docker_run_argv("echo hi", container_name="c_cfg")
            self.assertEqual(sess.image, "ubuntu:24.04")
            self.assertIn("--network=bridge", argv)
            self.assertIn("1g", argv)
            self.assertIn("2", argv)
            self.assertIn("256", argv)

            # Explicit constructor args override config.toml
            explicit_backend = DockerSandboxBackend(
                image="python:3.13-slim",
                allow_network=False,
                memory_limit="2g",
                check_availability_on_create=False,
            )
            sess_ctor = await explicit_backend.create_session(
                "thr_ctor", str(ws), "workspace-write"
            )
            argv_ctor = sess_ctor.build_docker_run_argv("echo hi", container_name="c_ctor")
            self.assertEqual(sess_ctor.image, "python:3.13-slim")
            self.assertIn("--network=none", argv_ctor)
            self.assertIn("2g", argv_ctor)
            # Non-overridden fields still inherit from config.toml
            self.assertIn("256", argv_ctor)

            # Explicit per-session config overrides both constructor args and config.toml
            sess2 = await explicit_backend.create_session(
                "thr_cfg2",
                str(ws),
                "workspace-write",
                config={"image": "alpine:3.20", "allow_network": True},
            )
            argv2 = sess2.build_docker_run_argv("echo hi", container_name="c_cfg2")
            self.assertEqual(sess2.image, "alpine:3.20")
            self.assertIn("--network=bridge", argv2)


class TestDockerPoliciesAndScrubbing(unittest.TestCase):
    def test_read_only_policy_flags(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ws = str(Path(tmp).resolve())
            sess = DockerSandboxSession(
                thread_id="thr_ro",
                workspace_root=ws,
                policy="read-only",
                docker_bin="docker",
            )
            self.assertIsInstance(sess, SandboxSession)
            argv = sess.build_docker_run_argv("ls -la", container_name="tobi-test-ro")
            self.assertEqual(
                argv[:6], ["docker", "run", "--rm", "--init", "--name", "tobi-test-ro"]
            )
            self.assertIn("--read-only", argv)
            self.assertIn("--network=none", argv)
            self.assertIn("--cap-drop=ALL", argv)
            self.assertIn("--security-opt=no-new-privileges", argv)
            self.assertIn(f"{ws}:/workspace:ro", argv)
            self.assertIn("/tmp:rw,noexec,nosuid", argv)
            w_idx = argv.index("-w")
            self.assertEqual(argv[w_idx + 1], "/workspace")
            self.assertEqual(argv[-4:], [DEFAULT_DOCKER_IMAGE, "sh", "-c", "ls -la"])

    def test_workspace_write_policy_flags_and_ro_git_overlay(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ws_path = Path(tmp).resolve()
            ws = str(ws_path)
            # Without .git -> no .git overlay
            sess_no_git = DockerSandboxSession(
                thread_id="thr_ww1",
                workspace_root=ws,
                policy="workspace-write",
                docker_bin="docker",
            )
            argv_no_git = sess_no_git.build_docker_run_argv("pytest", container_name="tobi-ww-1")
            self.assertIn("--read-only", argv_no_git)
            self.assertIn("--network=none", argv_no_git)
            self.assertIn("--cap-drop=ALL", argv_no_git)
            self.assertIn("--security-opt=no-new-privileges", argv_no_git)
            self.assertIn(f"{ws}:/workspace:rw", argv_no_git)
            self.assertIn("/tmp:rw", argv_no_git)
            self.assertFalse(any("/workspace/.git:ro" in a for a in argv_no_git))

            # With .git present -> :ro overlay added automatically
            git_dir = ws_path / ".git"
            git_dir.mkdir()
            sess_git = DockerSandboxSession(
                thread_id="thr_ww2",
                workspace_root=ws,
                policy="workspace-write",
                docker_bin="docker",
                allow_network=True,
                memory_limit="512m",
                cpus="1.5",
                pids_limit=128,
            )
            argv_git = sess_git.build_docker_run_argv(
                ["python", "-m", "pytest"],
                container_name="tobi-ww-2",
            )
            self.assertIn("--network=bridge", argv_git)
            self.assertIn(f"{git_dir}:/workspace/.git:ro", argv_git)
            self.assertIn("--memory", argv_git)
            self.assertIn("512m", argv_git)
            self.assertIn("--cpus", argv_git)
            self.assertIn("1.5", argv_git)
            self.assertIn("--pids-limit", argv_git)
            self.assertIn("128", argv_git)
            self.assertEqual(argv_git[-4:], [DEFAULT_DOCKER_IMAGE, "python", "-m", "pytest"])

    def test_danger_full_access_policy_flags(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ws = str(Path(tmp).resolve())
            sess = DockerSandboxSession(
                thread_id="thr_full",
                workspace_root=ws,
                policy="danger-full-access",
                docker_bin="docker",
            )
            argv = sess.build_docker_run_argv("echo full", container_name="tobi-full-1")
            self.assertIn(f"{ws}:/workspace:rw", argv)
            self.assertIn("-w", argv)
            self.assertNotIn("--read-only", argv)
            self.assertNotIn("--network=none", argv)
            self.assertNotIn("--cap-drop=ALL", argv)
            self.assertNotIn("--security-opt=no-new-privileges", argv)

    def test_cwd_subpath_and_escape_rejection(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ws_path = Path(tmp).resolve()
            sub = ws_path / "pkg" / "src"
            sub.mkdir(parents=True)
            sess = DockerSandboxSession(
                thread_id="thr_cwd",
                workspace_root=str(ws_path),
                policy="workspace-write",
                docker_bin="docker",
            )
            argv = sess.build_docker_run_argv("pwd", container_name="c1", cwd="pkg/src")
            self.assertEqual(argv[argv.index("-w") + 1], "/workspace/pkg/src")

            with self.assertRaises(RpcError) as ctx:
                sess.build_docker_run_argv("pwd", container_name="c2", cwd="../../outside")
            self.assertEqual(ctx.exception.code, PATH_OUTSIDE_WORKSPACE)

    def test_host_env_never_leaked_into_container_or_docker_cli(self) -> None:
        secret_env = {
            "OPENAI_API_KEY": "sk-secret-must-not-leak",
            "AWS_SECRET_ACCESS_KEY": "aws-secret-must-not-leak",
            "GITHUB_TOKEN": "ghp_secret_must_not_leak",
            "PATH": "/usr/bin",
            "DOCKER_HOST": "unix:///var/run/docker.sock",
        }
        scrubbed_cli = _scrub_docker_cli_env(secret_env)
        self.assertIn("PATH", scrubbed_cli)
        self.assertIn("DOCKER_HOST", scrubbed_cli)
        self.assertNotIn("OPENAI_API_KEY", scrubbed_cli)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", scrubbed_cli)
        self.assertNotIn("GITHUB_TOKEN", scrubbed_cli)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            with patch.dict(os.environ, secret_env, clear=False):
                sess = DockerSandboxSession(
                    thread_id="thr_env",
                    workspace_root=tmp,
                    policy="workspace-write",
                    docker_bin="docker",
                )
                argv = sess.build_docker_run_argv(
                    "env",
                    container_name="c_env",
                    env={"EXPLICIT_VAR": "allowed_val"},
                )
                joined = " ".join(argv)
                self.assertIn("-e EXPLICIT_VAR=allowed_val", joined)
                self.assertNotIn("sk-secret-must-not-leak", joined)
                self.assertNotIn("aws-secret-must-not-leak", joined)
                self.assertNotIn("ghp_secret_must_not_leak", joined)
                self.assertNotIn("OPENAI_API_KEY", joined)

                with self.assertRaises(RpcError) as ctx:
                    sess.build_docker_run_argv("env", container_name="c_bad", env={"BAD=KEY": "1"})
                self.assertEqual(ctx.exception.code, INVALID_PARAMS)


class TestDockerSessionLifecycleAndFs(unittest.IsolatedAsyncioTestCase):
    async def test_exec_stream_timeout_cancel_destroy_and_health(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            backend = DockerSandboxBackend(check_availability_on_create=False)
            sess = await backend.create_session(
                "thr_lc",
                tmp,
                "workspace-write",
                config={"docker_bin": "docker", "image": "alpine:3.20"},
            )
            self.assertEqual(sess.image, "alpine:3.20")

            # 1. Normal exec + streaming callback + host env scrubbing
            captured_spawn: list[tuple[list[str], dict[str, str]]] = []

            async def _fake_spawn(
                argv: list[str], *, cwd: str | None = None, env: dict[str, str] | None = None
            ) -> Any:
                captured_spawn.append((list(argv), dict(env or {})))
                return _FakeAsyncProc(returncode=0, stdout=b"hello container\n", stderr=b"warn\n")

            chunks: list[dict[str, Any]] = []
            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "sk-do-not-leak"}, clear=False),
                patch.object(
                    docker_backend, "_resolve_docker_binary", return_value="/usr/bin/docker"
                ),
                patch.object(docker_backend, "spawn_async", side_effect=_fake_spawn),
            ):
                res = await sess.exec(
                    "echo hello",
                    env={"APP_ENV": "test"},
                    stream=True,
                    on_chunk=chunks.append,
                    exec_id="exec_1",
                )
            self.assertEqual(res["exit_code"], 0)
            self.assertIn("hello container", res["stdout"])
            self.assertEqual(len(chunks), 2)
            self.assertEqual(chunks[0]["stream"], "stdout")
            self.assertEqual(chunks[1]["stream"], "stderr")
            self.assertNotIn("OPENAI_API_KEY", captured_spawn[0][1])

            # 2. Timeout triggers deterministic `docker rm -f <container>`
            rm_calls: list[list[str]] = []

            def _fake_run_sync(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                rm_calls.append(list(argv))
                return subprocess.CompletedProcess(args=argv, returncode=0, stdout="", stderr="")

            hanging_proc = _FakeAsyncProc(hang=True, pid=999999)

            async def _fake_spawn_hang(argv: list[str], **kwargs: Any) -> Any:
                return hanging_proc

            with (
                patch.object(
                    docker_backend, "_resolve_docker_binary", return_value="/usr/bin/docker"
                ),
                patch.object(docker_backend, "spawn_async", side_effect=_fake_spawn_hang),
                patch.object(docker_backend, "run_sync", side_effect=_fake_run_sync),
                patch.object(docker_backend, "kill_process_tree") as mock_kill,
            ):
                timeout_res = await sess.exec("sleep 60", timeout_s=0.05, exec_id="exec_hang")
                hanging_proc._unblock.set()
            self.assertTrue(timeout_res["timed_out"])
            self.assertTrue(any(cmd[1:3] == ["rm", "-f"] for cmd in rm_calls))
            mock_kill.assert_called_once_with(999999)

            # 3. Cancel & destroy force-remove tracked containers
            sess._active_containers.add("tobi-orphan-1")
            sess._active_execs["e_active"] = ("tobi-orphan-2", _FakeAsyncProc(pid=888888))
            rm_calls.clear()
            with (
                patch.object(
                    docker_backend, "_resolve_docker_binary", return_value="/usr/bin/docker"
                ),
                patch.object(docker_backend, "run_sync", side_effect=_fake_run_sync),
                patch.object(docker_backend, "kill_process_tree"),
            ):
                self.assertTrue(await sess.cancel("e_active"))
                self.assertFalse(await sess.cancel("missing_exec"))
                await sess.destroy()
            removed_names = [cmd[3] for cmd in rm_calls if cmd[1:3] == ["rm", "-f"]]
            self.assertIn("tobi-orphan-2", removed_names)
            self.assertIn("tobi-orphan-1", removed_names)

            st = await sess.status()
            self.assertEqual(st.state, "destroyed")
            with self.assertRaises(RpcError) as destroyed_err:
                await sess.exec("echo nope")
            self.assertEqual(destroyed_err.exception.code, INVALID_PARAMS)

            # 4. Health & unsupported suspend/resume
            with patch.object(
                docker_backend,
                "probe_docker",
                return_value=DockerProbeResult(
                    available=True, binary="docker", server_version="27.0"
                ),
            ):
                h = await sess.health()
            self.assertFalse(h["ok"])  # state is destroyed
            self.assertTrue(h["docker_available"])
            with self.assertRaises(RpcError):
                await sess.suspend()
            with self.assertRaises(RpcError):
                await sess.resume()

    async def test_pure_python_fs_and_ro_git_guards(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ws = Path(tmp)
            run_sync(["git", "init", "-q", "-b", "main", str(ws)], timeout=30)
            (ws / "README.md").write_text("hello\n", encoding="utf-8")

            sess = DockerSandboxSession(
                thread_id="thr_fs",
                workspace_root=str(ws),
                policy="workspace-write",
            )
            wr = await sess.fs_write("src/app.py", "x = 1\n")
            self.assertTrue(wr["ok"])
            rd = await sess.fs_read("src/app.py")
            self.assertEqual(rd["content"], "x = 1\n")
            patched = await sess.fs_apply_patch(
                "src/app.py",
                "<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n",
            )
            self.assertTrue(patched["ok"])
            gr = await sess.fs_grep("x = 2", path="src")
            self.assertIn("src/app.py", gr["file_paths"])
            gl = await sess.fs_glob("*.py", path="src")
            self.assertEqual(gl["file_paths"], ["src/app.py"])
            gd = await sess.git_diff()
            self.assertTrue(gd["git"])

            # workspace-write protects .git from pure-Python writes as well
            with self.assertRaises(RpcError) as git_err:
                await sess.fs_write(".git/config", "corrupted")
            self.assertEqual(git_err.exception.code, PLUGIN_PERMISSION_DENIED)

            # read-only blocks all fs writes/deletes/patches
            ro_sess = DockerSandboxSession(
                thread_id="thr_ro_fs",
                workspace_root=str(ws),
                policy="read-only",
            )
            with self.assertRaises(RpcError) as ro_err:
                await ro_sess.fs_write("src/new.py", "nope")
            self.assertEqual(ro_err.exception.code, PLUGIN_PERMISSION_DENIED)
            with self.assertRaises(RpcError) as ro_del:
                await ro_sess.fs_delete("src/app.py")
            self.assertEqual(ro_del.exception.code, PLUGIN_PERMISSION_DENIED)


class TestLiveEvalSuite(unittest.IsolatedAsyncioTestCase):
    def test_tool_call_pairing_validator(self) -> None:
        mod = _load_live_eval_module()
        valid = [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
                    {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "r1"},
            {"role": "tool", "tool_call_id": "c2", "content": "r2"},
            {"role": "assistant", "content": "done"},
        ]
        ok, _ = mod.validate_tool_call_pairing(valid)
        self.assertTrue(ok)

        orphan = [
            {"role": "user", "content": "hi"},
            {"role": "tool", "tool_call_id": "c1", "content": "x"},
        ]
        ok_o, reason_o = mod.validate_tool_call_pairing(orphan)
        self.assertFalse(ok_o)
        self.assertIn("orphan", reason_o)

        unmatched = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}}
                ],
            },
            {"role": "user", "content": "next"},
        ]
        ok_u, reason_u = mod.validate_tool_call_pairing(unmatched)
        self.assertFalse(ok_u)
        self.assertIn("unmatched", reason_u)

    async def test_mock_eval_suite_runs_all_10_scenarios_and_formats_scorecard(self) -> None:
        mod = _load_live_eval_module()
        report = await mod.run_eval_suite(mode="mock")
        self.assertEqual(report["mode"], "mock")
        self.assertEqual(report["total"], 10)
        self.assertEqual(len(report["scenarios"]), 10)
        self.assertLess(report["duration_s"], 60.0)

        # Verify scorecard renders valid Markdown & JSON telemetry
        md = mod.format_markdown_scorecard(report)
        self.assertIn("# Tobi Harness Eval Scorecard", md)
        self.assertIn("large_file_navigation", md)
        self.assertIn("provider_transient_retry", md)
        self.assertGreater(report["telemetry_totals"]["prompt_tokens"], 0)
        self.assertIsInstance(json.dumps(report), str)

        # Assert all 10 scenarios pass
        failed = [
            (s["id"], s["name"], s.get("error") or s.get("details"), s.get("checks"))
            for s in report["scenarios"]
            if not s["passed"]
        ]
        self.assertEqual(failed, [], f"Eval scenarios failed: {failed}")

    def test_live_mode_fails_cleanly_without_credentials(self) -> None:
        mod = _load_live_eval_module()
        with patch.object(mod, "resolve_provider_config", return_value=None):
            rc = mod.main(["--mode", "live", "--scenarios", "1"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
