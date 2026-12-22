"""Unit tests for cross-platform OCI runtime detection (docs/ENVIRONMENT.md §4)."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from tobi_harness.sandbox import oci_runtime
from tobi_harness.sandbox.oci_runtime import (
    ENGINE_APPLE_CONTAINER,
    ENGINE_DOCKER,
    ENGINE_PODMAN,
    OciConfigError,
    OciRuntime,
    OciRuntimeUnavailableError,
    SshTarget,
    build_cli_argv,
    build_cli_env,
    daemon_probe_argv,
    detect_oci_runtime,
    list_wsl_distros_argv,
    parse_docker_host,
    parse_macos_version,
    parse_ssh_target,
    parse_version,
    parse_wsl_distro_list,
    resolve_oci_runtime,
    validate_cli_args,
    validate_oci_runtime,
    validate_wsl_distro,
    version_probe_argv,
    wrap_wsl_argv,
)


class FakeRunner:
    """Deterministic stand-in for ``subproc.run_sync`` keyed by exact argv."""

    def __init__(self, responses: dict[tuple[str, ...], tuple[int, Any, Any]]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        text: bool = True,
    ) -> subprocess.CompletedProcess[Any]:
        self.calls.append(
            {"argv": list(argv), "env": dict(env or {}), "timeout": timeout, "text": text}
        )
        key = tuple(argv)
        if key not in self.responses:
            raise AssertionError(f"unexpected argv: {argv!r}")
        rc, stdout, stderr = self.responses[key]
        return subprocess.CompletedProcess(argv, rc, stdout, stderr)


def _which_map(mapping: dict[str, str | None]):
    def _which(name: str) -> str | None:
        return mapping.get(name)

    return _which


def test_parse_versions_and_macos_versions() -> None:
    assert parse_version("container version 1.2.3 (build 4)") == (1, 2, 3)
    assert parse_version("v27.3.1") == (27, 3, 1)
    assert parse_version("5.2") == (5, 2, 0)
    assert parse_version("garbage") is None
    assert parse_macos_version("26.0.1") == (26, 0)
    assert parse_macos_version("15.5") == (15, 5)


def test_darwin_prefers_apple_container_when_eligible() -> None:
    container = "/opt/homebrew/bin/container"
    runner = FakeRunner(
        {
            (container, "--version"): (0, "container version 1.0.0\n", ""),
            (container, "system", "status"): (0, "container system service is running\n", ""),
        }
    )
    rt = detect_oci_runtime(
        platform="darwin",
        env={},
        which=_which_map({"container": container, "docker": "/usr/local/bin/docker"}),
        run=runner,
        machine="arm64",
        macos_version="26.0",
    )
    assert rt.available is True
    assert rt.engine == ENGINE_APPLE_CONTAINER
    assert rt.version == "1.0.0"
    assert rt.mode == "local"
    assert rt.daemon_available is True
    assert rt.label == "Apple container"
    assert [c["argv"][0] for c in runner.calls] == [container, container]


def test_darwin_old_apple_version_falls_back_in_auto_and_never_in_explicit() -> None:
    container = "/usr/local/bin/container"
    docker = "/usr/local/bin/docker"
    which = _which_map({"container": container, "docker": docker})
    responses = {
        (container, "--version"): (0, "container version 0.9.0\n", ""),
        (docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.1.0\n", ""),
    }
    auto = detect_oci_runtime(
        platform="darwin",
        env={},
        which=which,
        run=FakeRunner(responses),
        machine="arm64",
        macos_version="26.0",
    )
    assert auto.available and auto.engine == ENGINE_DOCKER

    explicit = detect_oci_runtime(
        engine="container",
        platform="darwin",
        env={},
        which=which,
        run=FakeRunner(responses),
        machine="arm64",
        macos_version="26.0",
    )
    assert explicit.available is False
    assert explicit.explicit is True
    assert "below required 1.0" in explicit.reason


def test_darwin_old_macos_or_intel_skips_apple_container() -> None:
    container = "/usr/bin/container"
    docker = "/usr/bin/docker"
    which = _which_map({"container": container, "docker": docker})
    old_runner = FakeRunner(
        {(docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.0.0\n", "")}
    )
    old = detect_oci_runtime(
        platform="darwin",
        env={},
        which=which,
        run=old_runner,
        machine="arm64",
        macos_version="15.7",
    )
    assert old.available and old.engine == ENGINE_DOCKER
    assert all(c["argv"][0] != container for c in old_runner.calls)

    intel_runner = FakeRunner(
        {(docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.0.0\n", "")}
    )
    intel = detect_oci_runtime(
        platform="darwin",
        env={},
        which=which,
        run=intel_runner,
        machine="x86_64",
        macos_version="26.0",
    )
    assert intel.available and intel.engine == ENGINE_DOCKER
    assert all(c["argv"][0] != container for c in intel_runner.calls)

    explicit_intel = detect_oci_runtime(
        engine="container",
        platform="darwin",
        env={},
        which=which,
        run=FakeRunner({}),
        machine="x86_64",
        macos_version="26.0",
    )
    assert not explicit_intel.available
    assert "Apple Silicon" in explicit_intel.reason


def test_apple_daemon_unavailable_explicit_fails_and_auto_falls_back() -> None:
    container = "/usr/bin/container"
    docker = "/usr/bin/docker"
    which = _which_map({"container": container, "docker": docker})
    responses = {
        (container, "--version"): (0, "container 1.1.0\n", ""),
        (container, "system", "status"): (0, "container system service is not running\n", ""),
        (docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.2.0\n", ""),
    }
    auto = detect_oci_runtime(
        platform="darwin",
        env={},
        which=which,
        run=FakeRunner(responses),
        machine="arm64",
        macos_version="26.0",
    )
    assert auto.available and auto.engine == ENGINE_DOCKER

    explicit_runner = FakeRunner(
        {
            (container, "--version"): (0, "container 1.1.0\n", ""),
            (container, "system", "status"): (0, "container system service is not running\n", ""),
        }
    )
    explicit = detect_oci_runtime(
        engine="container",
        platform="darwin",
        env={},
        which=which,
        run=explicit_runner,
        machine="arm64",
        macos_version="26.0",
    )
    assert not explicit.available
    assert "daemon unavailable" in explicit.reason
    assert len(explicit_runner.calls) == 2
    assert all(c["argv"][0] == container for c in explicit_runner.calls)


def test_linux_explicit_engine_pins_without_fallback() -> None:
    docker = "/usr/bin/docker"
    podman = "/usr/bin/podman"
    which = _which_map({"docker": docker, "podman": podman})
    podman_runner = FakeRunner(
        {(podman, "version", "--format", "{{.Server.Version}}"): (0, "5.1.0\n", "")}
    )
    rt = detect_oci_runtime(
        engine="podman", platform="linux", env={}, which=which, run=podman_runner
    )
    assert rt.available and rt.engine == ENGINE_PODMAN and rt.explicit is True
    assert rt.to_dict()["engine"] == "podman"
    assert rt.to_dict()["version"] == "5.1.0"

    docker_runner = FakeRunner(
        {
            (docker, "version", "--format", "{{.ServerVersion}}"): (
                1,
                "",
                "Cannot connect to the Docker daemon",
            )
        }
    )
    failed = detect_oci_runtime(
        engine="docker", platform="linux", env={}, which=which, run=docker_runner
    )
    assert failed.available is False
    assert failed.explicit is True
    assert "docker" in failed.reason and "Cannot connect" in failed.reason
    assert [c["argv"][0] for c in docker_runner.calls] == [docker]


def test_linux_auto_falls_back_to_podman_and_resolve_error() -> None:
    docker = "/usr/bin/docker"
    podman = "/usr/bin/podman"
    which = _which_map({"docker": docker, "podman": podman})
    runner = FakeRunner(
        {
            (docker, "version", "--format", "{{.ServerVersion}}"): (1, "", "daemon down"),
            (podman, "version", "--format", "{{.Server.Version}}"): (0, "5.2.0\n", ""),
        }
    )
    rt = detect_oci_runtime(platform="linux", env={}, which=which, run=runner)
    assert rt.available and rt.engine == ENGINE_PODMAN
    assert rt.tried == ("docker",)

    both_down = FakeRunner(
        {
            (docker, "version", "--format", "{{.ServerVersion}}"): (1, "", "daemon down"),
            (podman, "version", "--format", "{{.Server.Version}}"): (1, "", "cannot connect"),
        }
    )
    with pytest.raises(OciRuntimeUnavailableError) as ei:
        resolve_oci_runtime(platform="linux", env={}, which=which, run=both_down)
    assert ei.value.code == -32034
    assert ei.value.runtime is not None and ei.value.runtime.available is False
    data = ei.value.to_data()
    assert data["platform"] == "linux"
    assert data["tried"] == ["docker", "podman"]
    assert "docker" in ei.value.message and "podman" in ei.value.message


def test_ssh_docker_host_explicit_uses_env_and_no_fallback() -> None:
    docker = "/usr/local/bin/docker"
    podman = "/usr/local/bin/podman"
    which = _which_map({"docker": docker, "podman": podman})
    runner = FakeRunner(
        {(docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.5.1\n", "")}
    )
    rt = detect_oci_runtime(
        docker_host="ssh://deploy@internal-linux-box:2222",
        platform="linux",
        env={
            "PATH": "/usr/bin",
            "DOCKER_HOST": "ssh://ignored@example",
            "OPENAI_API_KEY": "secret",
        },
        which=which,
        run=runner,
    )
    assert rt.available and rt.engine == ENGINE_DOCKER
    assert rt.mode == "ssh" and rt.explicit is True
    assert rt.ssh_target == SshTarget(
        user="deploy",
        host="internal-linux-box",
        port=2222,
        url="ssh://deploy@internal-linux-box:2222",
    )
    call = runner.calls[0]
    assert call["argv"] == [docker, "version", "--format", "{{.ServerVersion}}"]
    assert call["env"]["DOCKER_HOST"] == "ssh://deploy@internal-linux-box:2222"
    assert "OPENAI_API_KEY" not in call["env"]
    assert "DOCKER_CONTEXT" not in call["env"]
    cli_env = build_cli_env(
        rt,
        {"PATH": "/usr/bin", "OPENAI_API_KEY": "secret", "DOCKER_HOST": "ssh://old@host"},
    )
    assert cli_env["DOCKER_HOST"] == "ssh://deploy@internal-linux-box:2222"
    assert "OPENAI_API_KEY" not in cli_env


def test_podman_ssh_uses_container_host_and_remote_flag() -> None:
    podman = "/usr/bin/podman"
    which = _which_map({"podman": podman})
    runner = FakeRunner(
        {
            (podman, "--remote", "version", "--format", "{{.Server.Version}}"): (
                0,
                "5.3.0\n",
                "",
            )
        }
    )
    rt = detect_oci_runtime(
        engine="podman",
        docker_host="ssh://dev@host",
        platform="linux",
        env={},
        which=which,
        run=runner,
    )
    assert rt.available and rt.engine == ENGINE_PODMAN and rt.mode == "ssh"
    assert runner.calls[0]["env"]["CONTAINER_HOST"] == "ssh://dev@host"
    assert "DOCKER_HOST" not in runner.calls[0]["env"]
    assert build_cli_argv(rt, ["ps"]) == [podman, "--remote", "ps"]
    assert build_cli_env(rt, {})["CONTAINER_HOST"] == "ssh://dev@host"


@pytest.mark.parametrize(
    "bad",
    [
        "ssh://-oProxyCommand=calc@host",
        "ssh://user@-evil-host",
        "ssh://user@host:99999",
        "ssh://user@host name",
        "tcp://10.0.0.1:2375",
        "http://docker.example:2375",
        "unix://relative/path",
        "unix:///var/run/../escape.sock",
    ],
)
def test_docker_host_rejects_unsafe_or_insecure_urls(bad: str) -> None:
    with pytest.raises(OciConfigError):
        parse_docker_host(bad)


def test_parse_ssh_target_and_docker_host_variants() -> None:
    target = parse_ssh_target("ssh://user@host")
    assert target.user == "user" and target.host == "host" and target.port is None
    assert target.url == "ssh://user@host"
    target6 = parse_ssh_target("ssh://[::1]:22/")
    assert target6.host == "[::1]" and target6.port == 22 and target6.url == "ssh://[::1]:22"
    spec = parse_docker_host("unix:///var/run/docker.sock")
    assert spec.scheme == "unix" and spec.url == "unix:///var/run/docker.sock"


def test_parse_wsl_distro_list_filters_docker_desktop_utf16() -> None:
    raw = ("Ubuntu 22.04\r\ndocker-desktop\r\ndocker-desktop-data\r\nDebian\r\n\r\n").encode(
        "utf-16-le"
    )
    assert parse_wsl_distro_list(raw) == ["Ubuntu 22.04", "Debian"]
    assert parse_wsl_distro_list(b"\xff\xfe" + raw) == ["Ubuntu 22.04", "Debian"]
    assert parse_wsl_distro_list(raw, include_excluded=True) == [
        "Ubuntu 22.04",
        "docker-desktop",
        "docker-desktop-data",
        "Debian",
    ]
    assert parse_wsl_distro_list("Ubuntu\ndocker-desktop\n") == ["Ubuntu"]


def test_validate_wsl_distro_rejects_excluded_and_unsafe() -> None:
    assert validate_wsl_distro("Ubuntu 22.04") == "Ubuntu 22.04"
    for bad in (
        "",
        "-d",
        "Ubuntu/../x",
        "docker-desktop",
        "Docker-Desktop-Data",
        "bad\x00name",
        "a" * 129,
    ):
        with pytest.raises(OciConfigError):
            validate_wsl_distro(bad)


def test_windows_prefers_host_docker_over_wsl() -> None:
    docker = r"C:\Program Files\Docker\docker.exe"
    wsl = r"C:\Windows\System32\wsl.exe"
    which = _which_map({"docker": docker, "wsl": wsl})
    runner = FakeRunner(
        {(docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.0.0\n", "")}
    )
    rt = detect_oci_runtime(platform="win32", env={}, which=which, run=runner)
    assert rt.available and rt.mode == "local" and rt.engine == ENGINE_DOCKER
    assert len(runner.calls) == 1
    assert all(c["argv"][0] != wsl for c in runner.calls)


def test_windows_wsl_fallback_skips_docker_desktop_distros() -> None:
    wsl = r"C:\Windows\System32\wsl.exe"
    which = _which_map({"wsl": wsl})
    listing = ("Ubuntu 22.04\r\ndocker-desktop\r\ndocker-desktop-data\r\nDebian\r\n").encode(
        "utf-16-le"
    )
    ubuntu = "Ubuntu 22.04"
    responses = {
        (wsl, "-l", "-q"): (0, listing, ""),
        (wsl, "-d", ubuntu, "-e", "docker", "version", "--format", "{{.ServerVersion}}"): (
            1,
            "",
            "docker: command not found",
        ),
        (wsl, "-d", ubuntu, "-e", "podman", "version", "--format", "{{.Server.Version}}"): (
            1,
            "",
            "podman: command not found",
        ),
        (wsl, "-d", "Debian", "-e", "docker", "version", "--format", "{{.ServerVersion}}"): (
            0,
            "27.1.0\n",
            "",
        ),
    }
    runner = FakeRunner(responses)
    rt = detect_oci_runtime(platform="win32", env={"DOCKER_HOST": ""}, which=which, run=runner)
    assert rt.available and rt.engine == ENGINE_DOCKER
    assert rt.mode == "wsl" and rt.wsl_distro == "Debian"
    assert rt.source == "wsl-fallback"
    assert rt.binary == "docker" and rt.wsl_binary == wsl
    joined = [" ".join(c["argv"]) for c in runner.calls]
    assert any(wsl in line and "-l -q" in line for line in joined)
    assert not any("docker-desktop" in line for line in joined)
    assert build_cli_argv(rt, ["run", "--rm", "python:3.12-slim", "echo", "hi"]) == [
        wsl,
        "-d",
        "Debian",
        "-e",
        "docker",
        "run",
        "--rm",
        "python:3.12-slim",
        "echo",
        "hi",
    ]
    env = build_cli_env(rt, {"PATH": "x", "DOCKER_HOST": "ssh://old@host", "SECRET": "y"})
    assert "DOCKER_HOST" not in env and "SECRET" not in env


def test_windows_explicit_wsl_distro_is_pinned_and_excluded_rejected() -> None:
    wsl = r"C:\Windows\System32\wsl.exe"
    which = _which_map({"wsl": wsl})
    runner = FakeRunner(
        {
            (wsl, "-d", "Ubuntu", "-e", "docker", "version", "--format", "{{.ServerVersion}}"): (
                0,
                "27.0.0\n",
                "",
            )
        }
    )
    rt = detect_oci_runtime(wsl_distro="Ubuntu", platform="win32", env={}, which=which, run=runner)
    assert rt.available and rt.mode == "wsl" and rt.wsl_distro == "Ubuntu"
    assert rt.source == "explicit" and len(runner.calls) == 1
    with pytest.raises(OciConfigError):
        detect_oci_runtime(
            wsl_distro="docker-desktop",
            platform="win32",
            env={},
            which=which,
            run=FakeRunner({}),
        )
    failed_runner = FakeRunner(
        {
            (wsl, "-d", "Ubuntu", "-e", "docker", "version", "--format", "{{.ServerVersion}}"): (
                1,
                "",
                "down",
            ),
            (wsl, "-d", "Ubuntu", "-e", "podman", "version", "--format", "{{.Server.Version}}"): (
                1,
                "",
                "down",
            ),
        }
    )
    failed = detect_oci_runtime(
        wsl_distro="Ubuntu",
        platform="win32",
        env={},
        which=_which_map({"wsl": wsl, "docker": r"C:\docker.exe"}),
        run=failed_runner,
    )
    assert failed.available is False and failed.explicit is True
    assert all(c["argv"][0] == wsl for c in failed_runner.calls)


def test_forbidden_shells_are_never_used_as_engine_binaries() -> None:
    which = _which_map({"docker": r"C:\Windows\System32\cmd.exe"})
    runner = FakeRunner({})
    rt = detect_oci_runtime(engine="docker", platform="win32", env={}, which=which, run=runner)
    assert rt.available is False
    assert "forbidden shell" in rt.reason.lower()
    assert runner.calls == []
    with pytest.raises(OciConfigError):
        oci_runtime.version_probe_argv("docker", r"C:\Windows\System32\powershell.exe")
    with pytest.raises(OciConfigError):
        oci_runtime.version_probe_argv("docker", "/usr/bin/podman")


def test_build_cli_argv_and_env_are_safe() -> None:
    rt = OciRuntime(
        available=True,
        engine="docker",
        version="27.0.0",
        binary="/usr/bin/docker",
        mode="local",
        oci_runtime="runsc",
    )
    assert build_cli_argv(rt, ["run", "--rm", "img"]) == [
        "/usr/bin/docker",
        "run",
        "--runtime=runsc",
        "--rm",
        "img",
    ]
    assert build_cli_argv(rt, ["run", "--rm", "img"], include_runtime=False) == [
        "/usr/bin/docker",
        "run",
        "--rm",
        "img",
    ]
    assert build_cli_argv(rt, ["ps"]) == ["/usr/bin/docker", "ps"]
    with pytest.raises(OciConfigError):
        build_cli_argv(rt, ["ps"], include_runtime=True)
    with pytest.raises(OciConfigError):
        build_cli_argv(rt, ["run", "bad\x00arg"])
    with pytest.raises(OciConfigError):
        build_cli_argv(rt, "run --rm img")
    with pytest.raises(OciConfigError):
        build_cli_argv(rt, [123])
    with pytest.raises(OciRuntimeUnavailableError):
        build_cli_argv(OciRuntime(available=False, reason="none"), ["ps"])

    plain = OciRuntime(available=True, engine="docker", binary="/usr/bin/docker", mode="local")
    env = build_cli_env(
        plain,
        {
            "PATH": "/usr/bin",
            "HOME": "/home/me",
            "OPENAI_API_KEY": "sk-secret",
            "AWS_SECRET_ACCESS_KEY": "nope",
            "DOCKER_HOST": "ssh://stale@host",
        },
    )
    assert env["PATH"] == "/usr/bin" and env["HOME"] == "/home/me"
    assert "OPENAI_API_KEY" not in env and "AWS_SECRET_ACCESS_KEY" not in env
    assert "DOCKER_HOST" not in env
    assert (
        build_cli_env(plain, {}, extra={"DOCKER_CLI_HINTS": "false"})["DOCKER_CLI_HINTS"] == "false"
    )
    with pytest.raises(OciConfigError):
        build_cli_env(plain, {}, extra={"BAD-NAME": "x"})
    with pytest.raises(OciConfigError):
        build_cli_env(plain, {}, extra={"OK": "bad\x00"})


def test_version_daemon_argv_contracts() -> None:
    assert version_probe_argv("docker", "/usr/bin/docker") == [
        "/usr/bin/docker",
        "version",
        "--format",
        "{{.ServerVersion}}",
    ]
    assert version_probe_argv("podman", "/usr/bin/podman") == [
        "/usr/bin/podman",
        "version",
        "--format",
        "{{.Server.Version}}",
    ]
    assert version_probe_argv("container", "/usr/bin/container") == [
        "/usr/bin/container",
        "--version",
    ]
    assert daemon_probe_argv("container", "/usr/bin/container") == [
        "/usr/bin/container",
        "system",
        "status",
    ]
    assert daemon_probe_argv("docker", "/usr/bin/docker") == [
        "/usr/bin/docker",
        "version",
        "--format",
        "{{.ServerVersion}}",
    ]
    wsl = r"C:\Windows\System32\wsl.exe"
    assert version_probe_argv("docker", "docker", wsl_binary=wsl, wsl_distro="Ubuntu") == [
        wsl,
        "-d",
        "Ubuntu",
        "-e",
        "docker",
        "version",
        "--format",
        "{{.ServerVersion}}",
    ]
    assert list_wsl_distros_argv(wsl) == [wsl, "-l", "-q"]
    with pytest.raises(OciConfigError):
        version_probe_argv("docker", "docker", wsl_binary=wsl, wsl_distro="docker-desktop")
    with pytest.raises(OciConfigError):
        version_probe_argv("container", "container", wsl_binary=wsl, wsl_distro="Ubuntu")
    with pytest.raises(OciConfigError):
        wrap_wsl_argv(wsl, "Ubuntu", "docker ps")


def test_linux_runtime_flag_and_config_precedence() -> None:
    docker = "/usr/bin/docker"
    podman = "/usr/bin/podman"
    which = _which_map({"docker": docker, "podman": podman})
    runner = FakeRunner(
        {
            (docker, "version", "--format", "{{.ServerVersion}}"): (1, "", "down"),
            (podman, "version", "--format", "{{.Server.Version}}"): (0, "5.2.1\n", ""),
        }
    )
    rt = detect_oci_runtime(runtime="runsc", platform="linux", env={}, which=which, run=runner)
    assert rt.available and rt.engine == ENGINE_PODMAN and rt.oci_runtime == "runsc"
    assert rt.explicit is True
    assert build_cli_argv(rt, ["create", "img"]) == [
        podman,
        "create",
        "--runtime=runsc",
        "img",
    ]
    cfg_runner = FakeRunner(
        {(podman, "version", "--format", "{{.Server.Version}}"): (0, "5.0.0\n", "")}
    )
    cfg_rt = detect_oci_runtime(
        {"engine": "podman"},
        platform="linux",
        env={"TOBI_SANDBOX_ENGINE": "docker"},
        which=which,
        run=cfg_runner,
    )
    assert cfg_rt.available and cfg_rt.engine == ENGINE_PODMAN
    ssh_runner = FakeRunner(
        {(docker, "version", "--format", "{{.ServerVersion}}"): (0, "27.0.0\n", "")}
    )
    ssh_rt = detect_oci_runtime(
        platform="linux",
        env={"DOCKER_HOST": "ssh://ci@build-box"},
        which=which,
        run=ssh_runner,
    )
    assert ssh_rt.available and ssh_rt.mode == "ssh"
    assert ssh_rt.ssh_target is not None and ssh_rt.ssh_target.host == "build-box"


def test_invalid_explicit_config_and_runtime_names_raise() -> None:
    empty_runner = FakeRunner({})
    empty_which = _which_map({})
    with pytest.raises(OciConfigError):
        detect_oci_runtime(
            engine="bogus", platform="linux", env={}, which=empty_which, run=empty_runner
        )
    with pytest.raises(OciConfigError):
        detect_oci_runtime(
            engine="container",
            docker_host="ssh://u@h",
            platform="darwin",
            env={},
            which=empty_which,
            run=empty_runner,
        )
    with pytest.raises(OciConfigError):
        detect_oci_runtime(
            wsl_distro="Ubuntu",
            docker_host="ssh://u@h",
            platform="win32",
            env={},
            which=empty_which,
            run=empty_runner,
        )
    with pytest.raises(OciConfigError):
        detect_oci_runtime(
            wsl_distro="Ubuntu",
            platform="linux",
            env={},
            which=empty_which,
            run=empty_runner,
        )
    for bad in ("", "--runtime", "runsc;rm", "a b", "-runsc", "runsc=1"):
        with pytest.raises(OciConfigError):
            validate_oci_runtime(bad)
    assert validate_cli_args(["run", "img"]) == ["run", "img"]
