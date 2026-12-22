"""Cross-platform OCI runtime detection and safe CLI invocation helpers.

Implements the ``sandbox-oci`` runtime probe rules from ``docs/ENVIRONMENT.md`` §4:

* **macOS** — explicit config (``engine`` / ``DOCKER_HOST``), then Apple native
  ``container`` (v1.0+, macOS 26+ Apple Silicon, daemon checked), then
  ``docker`` / ``podman`` (OrbStack / Colima / Lima / Docker Desktop).
* **Windows** — explicit config (``DOCKER_HOST`` / ``engine`` / ``wsl_distro``),
  then host-direct ``docker`` / ``podman``, then user WSL2 distros (always
  excluding ``docker-desktop`` and ``docker-desktop-data``).
* **Linux** — explicit config (``DOCKER_HOST=ssh://...`` / ``runtime=runsc``),
  then local ``docker`` / rootless ``podman``.

All child processes route through ``tobi_harness.sandbox.subproc.run_sync``
(``stdin=DEVNULL`` + ``CREATE_NO_WINDOW`` on Windows). Forbidden shells
from the shared shell resolver blacklist are rejected as engine binaries and CLI
argv is always a validated list (never a shell string).
"""

from __future__ import annotations

import os
import platform as _platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import subproc
from .shell_resolver import BLACKLIST

ENGINE_APPLE_CONTAINER = "apple-container"
ENGINE_DOCKER = "docker"
ENGINE_PODMAN = "podman"

APPLE_MIN_VERSION = (1, 0, 0)
APPLE_MIN_MACOS_MAJOR = 26
APPLE_REQUIRED_MACHINES = frozenset({"arm64", "aarch64"})

WSL_EXCLUDED_DISTROS = frozenset({"docker-desktop", "docker-desktop-data"})
DEFAULT_PROBE_TIMEOUT_S = 8.0

_FORBIDDEN_ENGINE_BASENAMES = frozenset(BLACKLIST | {"pwsh", "pwsh.exe"})
_ENGINE_BASENAMES = {
    ENGINE_APPLE_CONTAINER: "container",
    ENGINE_DOCKER: "docker",
    ENGINE_PODMAN: "podman",
}
_ENGINE_ALIASES = {
    "apple-container": ENGINE_APPLE_CONTAINER,
    "apple_container": ENGINE_APPLE_CONTAINER,
    "applecontainer": ENGINE_APPLE_CONTAINER,
    "apple": ENGINE_APPLE_CONTAINER,
    "container": ENGINE_APPLE_CONTAINER,
    "docker": ENGINE_DOCKER,
    "podman": ENGINE_PODMAN,
}

_SEMVER_RE = re.compile(r"(?<![0-9A-Za-z])v?(\d+)\.(\d+)(?:\.(\d+))?(?:[-+][0-9A-Za-z.-]+)?")
_RUNTIME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SSH_URL_RE = re.compile(
    r"^ssh://(?:(?P<user>[A-Za-z0-9][A-Za-z0-9._-]*)@)?"
    r"(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)"
    r"(?::(?P<port>[0-9]{1,5}))?/?$"
)
_MACOS_VERSION_RE = re.compile(r"^\s*(\d+)(?:\.(\d+))?")

_CLI_ENV_ALLOWLIST = frozenset(
    {
        "PATH",
        "PATHEXT",
        "HOME",
        "USER",
        "USERNAME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "XDG_RUNTIME_DIR",
        "XDG_CONFIG_HOME",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
        "DOCKER_API_VERSION",
        "CONTAINER_HOST",
        "CONTAINER_CONNECTION",
        "CONTAINER_CONF",
        "WSLENV",
        "WSL_DISTRO_NAME",
    }
)
_SELECTOR_ENV_KEYS = ("DOCKER_HOST", "DOCKER_CONTEXT", "CONTAINER_HOST", "CONTAINER_CONNECTION")


class OciConfigError(ValueError):
    """Invalid, unsafe, or contradictory explicit OCI runtime configuration."""


class OciRuntimeUnavailableError(RuntimeError):
    """No usable local/remote OCI runtime matched the configured priority order.

    Maps to RPC error ``-32034`` (``SANDBOX_RUNTIME_UNAVAILABLE``).
    """

    code = -32034

    def __init__(self, message: str, *, runtime: OciRuntime | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.runtime = runtime
        self.platform = runtime.platform if runtime is not None else None
        self.tried = list(runtime.tried) if runtime is not None else []
        self.engine = runtime.engine if runtime is not None else None
        self.explicit = bool(runtime.explicit) if runtime is not None else False
        self.data = self.to_data()

    def to_data(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "engine": self.engine,
            "explicit": self.explicit,
            "tried": list(self.tried),
            "runtime": self.runtime.to_dict() if self.runtime is not None else None,
        }


@dataclass(frozen=True)
class SshTarget:
    """Validated Docker/Podman ``ssh://[user@]host[:port]`` endpoint."""

    user: str | None
    host: str
    port: int | None
    url: str


@dataclass(frozen=True)
class DockerHostSpec:
    """Validated explicit ``DOCKER_HOST`` value (SSH or local IPC socket)."""

    scheme: str
    url: str
    ssh: SshTarget | None = None


@dataclass(frozen=True)
class OciRuntime:
    """Resolved OCI runtime descriptor (also serialized into ``sandbox.env.status``)."""

    available: bool
    engine: str | None = None
    version: str = ""
    binary: str | None = None
    mode: str = "local"
    source: str = "auto"
    platform: str = ""
    explicit: bool = False
    daemon_available: bool = False
    daemon_detail: str = ""
    ssh_target: SshTarget | None = None
    docker_host: str | None = None
    wsl_distro: str | None = None
    wsl_binary: str | None = None
    oci_runtime: str | None = None
    reason: str = ""
    tried: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        if not self.available or not self.engine:
            return "Unavailable"
        if self.engine == ENGINE_APPLE_CONTAINER:
            return "Apple container"
        if self.ssh_target is not None:
            return f"SSH {self.engine.capitalize()}"
        if self.mode == "wsl":
            return f"{self.engine.capitalize()} (WSL2)"
        return self.engine.capitalize()

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "engine": self.engine,
            "version": self.version or None,
            "binary": self.binary,
            "label": self.label,
            "mode": self.mode,
            "source": self.source,
            "platform": self.platform,
            "explicit": self.explicit,
            "daemon_available": self.daemon_available,
            "daemon_detail": self.daemon_detail,
            "ssh_target": self.ssh_target.url if self.ssh_target is not None else None,
            "docker_host": self.docker_host,
            "wsl_distro": self.wsl_distro,
            "wsl_binary": self.wsl_binary,
            "oci_runtime": self.oci_runtime,
            "reason": self.reason,
            "tried": list(self.tried),
        }


def normalize_engine(raw: str) -> str:
    if not isinstance(raw, str):
        raise OciConfigError("engine must be a string")
    key = raw.strip().lower()
    if key not in _ENGINE_ALIASES:
        raise OciConfigError(
            f"Unsupported OCI engine {raw!r} (expected docker, podman, or container)"
        )
    return _ENGINE_ALIASES[key]


def normalize_platform(platform: str | None = None) -> str:
    raw = (platform if platform is not None else sys.platform) or ""
    value = str(raw).strip().lower()
    if value in {"darwin", "macos", "osx"}:
        return "darwin"
    if value.startswith("win"):
        return "win32"
    if value.startswith("linux"):
        return "linux"
    return value


def validate_oci_runtime(raw: str) -> str:
    if not isinstance(raw, str):
        raise OciConfigError("runtime must be a string")
    name = raw.strip()
    if not name or not _RUNTIME_NAME_RE.fullmatch(name):
        raise OciConfigError(f"Invalid OCI runtime name: {raw!r}")
    return name


def is_excluded_wsl_distro(name: str) -> bool:
    return str(name).strip().casefold() in WSL_EXCLUDED_DISTROS


def validate_wsl_distro(raw: str) -> str:
    if not isinstance(raw, str):
        raise OciConfigError("wsl_distro must be a string")
    name = raw.strip()
    if not name:
        raise OciConfigError("wsl_distro is empty")
    if len(name) > 128:
        raise OciConfigError("wsl_distro is too long")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name):
        raise OciConfigError("wsl_distro contains control characters")
    if name.startswith("-"):
        raise OciConfigError("wsl_distro must not start with '-'")
    if "/" in name or "\\" in name:
        raise OciConfigError("wsl_distro must not contain path separators")
    if is_excluded_wsl_distro(name):
        raise OciConfigError(
            f"WSL distro {name!r} is managed by Docker Desktop and must not be invoked "
            "through wsl -d; use the host docker/podman CLI instead"
        )
    return name


def parse_ssh_target(raw: str) -> SshTarget:
    if not isinstance(raw, str):
        raise OciConfigError("SSH URL must be a string")
    value = raw.strip()
    if not value:
        raise OciConfigError("SSH URL is empty")
    if value[:6].lower() != "ssh://":
        raise OciConfigError(f"Invalid SSH URL (expected ssh://): {raw!r}")
    value = "ssh://" + value[6:]
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in value):
        raise OciConfigError("SSH URL contains whitespace or control characters")
    match = _SSH_URL_RE.match(value)
    if not match:
        raise OciConfigError(f"Invalid SSH Docker host URL: {raw!r}")
    user = match.group("user")
    host = match.group("host")
    port_raw = match.group("port")
    port: int | None = None
    if port_raw is not None:
        port = int(port_raw)
        if not 1 <= port <= 65535:
            raise OciConfigError(f"SSH port out of range: {port_raw}")
    user_part = f"{user}@" if user else ""
    port_part = f":{port}" if port is not None else ""
    return SshTarget(user=user, host=host, port=port, url=f"ssh://{user_part}{host}{port_part}")


def parse_docker_host(raw: str) -> DockerHostSpec:
    if not isinstance(raw, str):
        raise OciConfigError("DOCKER_HOST must be a string")
    value = raw.strip()
    if not value:
        raise OciConfigError("DOCKER_HOST is empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in value):
        raise OciConfigError("DOCKER_HOST contains whitespace or control characters")
    lower = value.lower()
    if lower.startswith("ssh://"):
        target = parse_ssh_target(value)
        return DockerHostSpec("ssh", target.url, ssh=target)
    if lower.startswith("unix://"):
        path = value[len("unix://") :]
        if not re.fullmatch(r"/[A-Za-z0-9._/@+-]+", path) or ".." in path.split("/"):
            raise OciConfigError(f"Invalid unix DOCKER_HOST path: {raw!r}")
        return DockerHostSpec("unix", "unix://" + path)
    if lower.startswith("npipe://"):
        pipe = value[len("npipe://") :]
        if (
            not pipe
            or not re.fullmatch(r"[A-Za-z0-9._/\\-]+", pipe)
            or ".." in pipe.replace("\\", "/").split("/")
        ):
            raise OciConfigError(f"Invalid npipe DOCKER_HOST: {raw!r}")
        return DockerHostSpec("npipe", "npipe://" + pipe)
    if lower.startswith(("tcp://", "http://", "https://")):
        raise OciConfigError(
            "Insecure remote Docker daemon URLs are not supported; use ssh:// "
            "or a local unix:///npipe:// socket"
        )
    raise OciConfigError(f"Unsupported DOCKER_HOST URL scheme: {raw!r}")


def decode_wsl_text(raw: str | bytes) -> str:
    if isinstance(raw, bytes):
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16", errors="replace")
        if b"\x00" in raw:
            return raw.decode("utf-16-le", errors="replace")
        return raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        return raw
    raise OciConfigError("WSL output must be str or bytes")


def parse_wsl_distro_list(raw: str | bytes, *, include_excluded: bool = False) -> list[str]:
    text = decode_wsl_text(raw).lstrip("\ufeff").replace("\x00", "")
    out: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        name = line.strip()
        if not name:
            continue
        if not include_excluded and is_excluded_wsl_distro(name):
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def parse_version(raw: str) -> tuple[int, int, int] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    match = _SEMVER_RE.search(raw)
    if not match:
        return None
    major, minor, patch = match.groups()
    return (int(major), int(minor), int(patch or 0))


def parse_macos_version(raw: str) -> tuple[int, int] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    match = _MACOS_VERSION_RE.match(raw)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2) or 0))


def _version_ge(version: tuple[int, ...], minimum: tuple[int, ...]) -> bool:
    width = max(len(version), len(minimum))
    left = version + (0,) * (width - len(version))
    right = minimum + (0,) * (width - len(minimum))
    return left >= right


def validate_cli_args(args: Sequence[str]) -> list[str]:
    if isinstance(args, (str, bytes)):
        raise OciConfigError(
            "CLI arguments must be a sequence of strings, not a shell command string"
        )
    out: list[str] = []
    for item in args:
        if not isinstance(item, str):
            raise OciConfigError(f"CLI argument must be a string, got {type(item).__name__}")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in item):
            raise OciConfigError("CLI argument contains control characters")
        out.append(item)
    return out


def _validate_engine_binary(engine: str, binary: str) -> str:
    eng = normalize_engine(engine)
    if not isinstance(binary, str) or not binary.strip():
        raise OciConfigError("engine binary path must be a non-empty string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in binary):
        raise OciConfigError("engine binary path contains control characters")
    base = binary.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    if base in _FORBIDDEN_ENGINE_BASENAMES:
        raise OciConfigError(f"Refusing to use forbidden shell as OCI runtime binary: {binary!r}")
    stem = base[:-4] if base.endswith(".exe") else base
    if stem != _ENGINE_BASENAMES[eng]:
        raise OciConfigError(f"Resolved binary {binary!r} does not match engine {eng!r}")
    return binary


def _validate_wsl_binary(binary: str) -> str:
    if not isinstance(binary, str) or not binary.strip():
        raise OciConfigError("wsl binary path must be a non-empty string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in binary):
        raise OciConfigError("wsl binary path contains control characters")
    base = binary.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    if base in _FORBIDDEN_ENGINE_BASENAMES:
        raise OciConfigError(f"Refusing to use forbidden shell as WSL binary: {binary!r}")
    if base not in {"wsl", "wsl.exe"}:
        raise OciConfigError(f"Expected wsl.exe/wsl binary, got {binary!r}")
    return binary


def version_probe_argv(
    engine: str,
    binary: str,
    *,
    wsl_binary: str | None = None,
    wsl_distro: str | None = None,
    remote: bool = False,
) -> list[str]:
    eng = normalize_engine(engine)
    bin_path = _validate_engine_binary(eng, binary)
    if remote and eng != ENGINE_PODMAN:
        raise OciConfigError("--remote is only supported by podman")
    if eng == ENGINE_APPLE_CONTAINER:
        inner = [bin_path, "--version"]
    elif eng == ENGINE_DOCKER:
        inner = [bin_path, "version", "--format", "{{.ServerVersion}}"]
    else:
        prefix = [bin_path, "--remote"] if remote else [bin_path]
        inner = [*prefix, "version", "--format", "{{.Server.Version}}"]
    if wsl_distro is not None or wsl_binary is not None:
        if wsl_distro is None or wsl_binary is None:
            raise OciConfigError("wsl_binary and wsl_distro must be provided together")
        if eng == ENGINE_APPLE_CONTAINER:
            raise OciConfigError("Apple container cannot run inside WSL")
        return wrap_wsl_argv(wsl_binary, wsl_distro, inner)
    return inner


def daemon_probe_argv(
    engine: str,
    binary: str,
    *,
    wsl_binary: str | None = None,
    wsl_distro: str | None = None,
    remote: bool = False,
) -> list[str]:
    eng = normalize_engine(engine)
    bin_path = _validate_engine_binary(eng, binary)
    if eng == ENGINE_APPLE_CONTAINER:
        if wsl_binary is not None or wsl_distro is not None:
            raise OciConfigError("Apple container cannot run inside WSL")
        if remote:
            raise OciConfigError("--remote is only supported by podman")
        return [bin_path, "system", "status"]
    return version_probe_argv(
        engine, binary, wsl_binary=wsl_binary, wsl_distro=wsl_distro, remote=remote
    )


def list_wsl_distros_argv(wsl_binary: str) -> list[str]:
    return [_validate_wsl_binary(wsl_binary), "-l", "-q"]


def wrap_wsl_argv(wsl_binary: str, distro: str, argv: Sequence[str]) -> list[str]:
    wsl = _validate_wsl_binary(wsl_binary)
    name = validate_wsl_distro(distro)
    inner = validate_cli_args(argv)
    if not inner or not inner[0]:
        raise OciConfigError("WSL command argv must start with an executable")
    return [wsl, "-d", name, "-e", *inner]


def _base_cli_env(base_env: Mapping[str, str] | None) -> dict[str, str]:
    src = os.environ if base_env is None else base_env
    return {str(k): str(v) for k, v in src.items() if str(k).upper() in _CLI_ENV_ALLOWLIST}


def build_cli_env(
    runtime: OciRuntime,
    base_env: Mapping[str, str] | None = None,
    *,
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a minimal, secret-free environment for an OCI CLI subprocess."""
    env = _base_cli_env(base_env)
    for key in _SELECTOR_ENV_KEYS:
        env.pop(key, None)
    host_url = runtime.docker_host or (
        runtime.ssh_target.url if runtime.ssh_target is not None else None
    )
    if host_url:
        if runtime.engine == ENGINE_DOCKER:
            env["DOCKER_HOST"] = host_url
        elif runtime.engine == ENGINE_PODMAN:
            env["CONTAINER_HOST"] = host_url
    if extra:
        for raw_key, raw_value in extra.items():
            key = str(raw_key)
            if not _ENV_NAME_RE.fullmatch(key):
                raise OciConfigError(f"Invalid environment variable name: {key!r}")
            if not isinstance(raw_value, str):
                raise OciConfigError(f"Environment variable {key!r} must be a string")
            if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_value):
                raise OciConfigError(f"Environment variable {key!r} contains control characters")
            env[key] = raw_value
    return env


def build_cli_argv(
    runtime: OciRuntime,
    args: Sequence[str],
    *,
    include_runtime: bool | None = None,
) -> list[str]:
    """Build a validated argv list for the resolved runtime (never a shell string)."""
    if not runtime.available or not runtime.engine or not runtime.binary:
        raise OciRuntimeUnavailableError(
            runtime.reason or "OCI runtime is not available", runtime=runtime
        )
    eng = normalize_engine(runtime.engine)
    cleaned = validate_cli_args(args)
    if not cleaned or not cleaned[0]:
        raise OciConfigError("CLI arguments must start with a non-empty command")
    if eng == ENGINE_APPLE_CONTAINER:
        if runtime.mode != "local":
            raise OciConfigError("Apple container only supports local invocation")
        if runtime.oci_runtime is not None:
            raise OciConfigError("Apple container does not support --runtime")
        return [_validate_engine_binary(eng, runtime.binary), *cleaned]

    binary = _validate_engine_binary(eng, runtime.binary)
    inner = list(cleaned)
    if include_runtime is True and runtime.oci_runtime is None:
        raise OciConfigError("include_runtime=True requires runtime.oci_runtime")
    want_runtime = runtime.oci_runtime is not None and (
        include_runtime is True or (include_runtime is None and inner[0] in {"run", "create"})
    )
    if want_runtime:
        if inner[0] not in {"run", "create"}:
            raise OciConfigError("--runtime is only valid for the run/create subcommands")
        rt_name = validate_oci_runtime(runtime.oci_runtime or "")
        inner = [inner[0], f"--runtime={rt_name}", *inner[1:]]
    if eng == ENGINE_PODMAN and runtime.mode == "ssh":
        if not any(tok == "--remote" or tok.startswith("--remote=") for tok in inner[:2]):
            inner = ["--remote", *inner]
    if runtime.mode == "wsl":
        if not runtime.wsl_binary or not runtime.wsl_distro:
            raise OciConfigError("WSL runtime is missing wsl_binary or wsl_distro")
        return wrap_wsl_argv(runtime.wsl_binary, runtime.wsl_distro, [binary, *inner])
    return [binary, *inner]


@dataclass(frozen=True)
class _ExecResult:
    ok: bool
    returncode: int | None
    stdout: str
    stderr: str
    raw_stdout: str | bytes | None = None
    error: str = ""


@dataclass
class _Ctx:
    platform: str
    env: Mapping[str, str]
    which: Callable[[str], str | None]
    run: Callable[..., Any] | None
    timeout: float
    oci_runtime: str | None = None
    reasons: list[str] = field(default_factory=list)
    tried: list[str] = field(default_factory=list)

    def fail(self, name: str, reason: str) -> None:
        self.tried.append(name)
        self.reasons.append(f"{name}: {reason}")


_FALLBACK_BIN_DIRS_DARWIN: tuple[str, ...] = (
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "~/.orbstack/bin",
    "~/.rd/bin",
    "/Applications/Docker.app/Contents/Resources/bin",
    "/opt/podman/bin",
)

_FALLBACK_BIN_DIRS_LINUX: tuple[str, ...] = (
    "/usr/local/bin",
    "/usr/bin",
    "/opt/podman/bin",
)


def _which_cmd(ctx: _Ctx, *names: str) -> str | None:
    for name in names:
        try:
            found = ctx.which(name)
        except OSError:
            found = None
        if found:
            return str(found)
    # macOS GUI .app bundles and launchd daemons often inherit a minimal PATH
    # (/usr/bin:/bin) missing /usr/local/bin (Apple `container`), /opt/homebrew/bin,
    # and ~/.orbstack/bin. Probe standard locations when using real shutil.which.
    if ctx.which is shutil.which:
        fallback_dirs: tuple[str, ...] = ()
        if ctx.platform == "darwin":
            fallback_dirs = _FALLBACK_BIN_DIRS_DARWIN
        elif ctx.platform == "linux":
            fallback_dirs = _FALLBACK_BIN_DIRS_LINUX
        for raw_dir in fallback_dirs:
            expanded_dir = os.path.expanduser(raw_dir)
            if not os.path.isdir(expanded_dir):
                continue
            for name in names:
                cand = os.path.join(expanded_dir, name)
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    return cand
    return None


def _text_attr(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _summarize_failure(stdout: str, stderr: str, rc: int) -> str:
    detail = " ".join(((stderr or "").strip() or (stdout or "").strip()).split())
    if len(detail) > 240:
        detail = detail[:237] + "..."
    return f"exit {rc}: {detail}" if detail else f"exit {rc}"


def _last_nonempty_line(raw: str) -> str:
    lines = [ln.strip() for ln in (raw or "").replace("\r", "\n").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _run_probe(
    ctx: _Ctx,
    argv: list[str],
    env: Mapping[str, str],
    *,
    binary_output: bool = False,
) -> _ExecResult:
    runner = ctx.run if ctx.run is not None else subproc.run_sync
    try:
        proc = runner(argv, env=dict(env), timeout=ctx.timeout, text=not binary_output)
    except (OSError, subprocess.SubprocessError) as exc:
        return _ExecResult(False, None, "", "", error=f"failed to execute {argv[0]!r}: {exc}")
    rc = getattr(proc, "returncode", None)
    raw_out = getattr(proc, "stdout", None)
    raw_err = getattr(proc, "stderr", None)
    if not isinstance(rc, int):
        return _ExecResult(False, None, "", "", error="invalid subprocess result")
    if binary_output:
        out_source = raw_out if isinstance(raw_out, (str, bytes)) else b""
        err_source = raw_err if isinstance(raw_err, (str, bytes)) else b""
        out_text = decode_wsl_text(out_source)
        err_text = decode_wsl_text(err_source)
        raw_stdout: str | bytes | None = out_source
    else:
        out_text = _text_attr(raw_out)
        err_text = _text_attr(raw_err)
        raw_stdout = None
    if rc != 0:
        return _ExecResult(
            False,
            rc,
            out_text,
            err_text,
            raw_stdout,
            _summarize_failure(out_text, err_text, rc),
        )
    return _ExecResult(True, rc, out_text, err_text, raw_stdout, "")


def _find_wsl_binary(ctx: _Ctx) -> str | None:
    found = _which_cmd(ctx, "wsl", "wsl.exe")
    if not found:
        return None
    return _validate_wsl_binary(found)


def _probe_apple(
    ctx: _Ctx,
    *,
    explicit: bool,
    source: str,
    machine: str | None,
    macos_version: str | None,
) -> OciRuntime:
    def unavailable(reason: str) -> OciRuntime:
        return OciRuntime(
            available=False,
            engine=ENGINE_APPLE_CONTAINER,
            mode="local",
            source=source,
            platform=ctx.platform,
            explicit=explicit,
            reason=reason,
            tried=tuple(ctx.tried),
        )

    if ctx.platform != "darwin":
        return unavailable("Apple container is only supported on macOS 26+ Apple Silicon")
    machine_eff = machine if machine is not None else _platform.machine()
    if str(machine_eff).lower() not in APPLE_REQUIRED_MACHINES:
        return unavailable(f"Apple container requires Apple Silicon (arm64), found {machine_eff!r}")
    mac_raw = macos_version if macos_version is not None else _platform.mac_ver()[0]
    mac_ver = parse_macos_version(str(mac_raw or ""))
    if mac_ver is None:
        return unavailable("Unable to determine macOS version for Apple container eligibility")
    if mac_ver[0] < APPLE_MIN_MACOS_MAJOR:
        return unavailable(
            f"Apple container requires macOS {APPLE_MIN_MACOS_MAJOR}+ (found {mac_raw!r})"
        )
    binary = _which_cmd(ctx, "container")
    if not binary:
        return unavailable("`container` CLI not found on PATH")
    try:
        binary = _validate_engine_binary(ENGINE_APPLE_CONTAINER, binary)
    except OciConfigError as exc:
        return unavailable(str(exc))
    env = _base_cli_env(ctx.env)
    ver_res = _run_probe(ctx, [binary, "--version"], env)
    if not ver_res.ok:
        return unavailable(f"`container --version` failed: {ver_res.error}")
    version_line = _last_nonempty_line(ver_res.stdout) or _last_nonempty_line(ver_res.stderr)
    parsed = parse_version(version_line)
    if parsed is None:
        return unavailable(f"Unable to parse Apple container version from {version_line!r}")
    if not _version_ge(parsed, APPLE_MIN_VERSION):
        return unavailable(f"Apple container version {version_line!r} is below required 1.0+")
    version = ".".join(str(part) for part in parsed)
    daemon_res = _run_probe(ctx, [binary, "system", "status"], env)
    if not daemon_res.ok:
        return unavailable(f"Apple container daemon unavailable: {daemon_res.error}")
    daemon_text = f"{daemon_res.stdout}\n{daemon_res.stderr}".lower()
    bad_markers = ("not running", "stopped", "inactive", "not started", "unavailable", "failed")
    if any(marker in daemon_text for marker in bad_markers):
        detail = (
            _last_nonempty_line(daemon_res.stdout)
            or _last_nonempty_line(daemon_res.stderr)
            or "not running"
        )
        return unavailable(f"Apple container daemon unavailable: {detail}")
    detail = _last_nonempty_line(daemon_res.stdout) or "running"
    return OciRuntime(
        available=True,
        engine=ENGINE_APPLE_CONTAINER,
        version=version,
        binary=binary,
        mode="local",
        source=source,
        platform=ctx.platform,
        explicit=explicit,
        daemon_available=True,
        daemon_detail=detail,
        tried=tuple(ctx.tried),
    )


def _probe_engine(
    ctx: _Ctx,
    engine: str,
    *,
    explicit: bool,
    source: str,
    mode: str = "local",
    ssh_target: SshTarget | None = None,
    docker_host: str | None = None,
    wsl_binary: str | None = None,
    wsl_distro: str | None = None,
) -> OciRuntime:
    eng = normalize_engine(engine)
    if eng == ENGINE_APPLE_CONTAINER:
        raise OciConfigError("_probe_engine only handles docker and podman")

    def unavailable(reason: str) -> OciRuntime:
        return OciRuntime(
            available=False,
            engine=eng,
            mode=mode,
            source=source,
            platform=ctx.platform,
            explicit=explicit,
            ssh_target=ssh_target,
            docker_host=docker_host,
            wsl_distro=wsl_distro,
            wsl_binary=wsl_binary,
            oci_runtime=ctx.oci_runtime,
            reason=reason,
            tried=tuple(ctx.tried),
        )

    if mode == "wsl":
        if ctx.platform != "win32":
            return unavailable("WSL mode is only supported on Windows")
        if not wsl_binary or not wsl_distro:
            return unavailable("WSL runtime requires wsl_binary and wsl_distro")
        try:
            wsl_binary = _validate_wsl_binary(wsl_binary)
            wsl_distro = validate_wsl_distro(wsl_distro)
            binary = _validate_engine_binary(eng, eng)
        except OciConfigError as exc:
            return unavailable(str(exc))
    else:
        if wsl_binary is not None or wsl_distro is not None:
            return unavailable("wsl_binary/wsl_distro are only valid in WSL mode")
        found = _which_cmd(ctx, eng)
        if not found:
            return unavailable(f"{eng} CLI not found on PATH")
        try:
            binary = _validate_engine_binary(eng, found)
        except OciConfigError as exc:
            return unavailable(str(exc))

    stub = OciRuntime(
        available=False,
        engine=eng,
        binary=binary,
        mode=mode,
        source=source,
        platform=ctx.platform,
        explicit=explicit,
        ssh_target=ssh_target,
        docker_host=docker_host,
        wsl_distro=wsl_distro,
        wsl_binary=wsl_binary,
        oci_runtime=ctx.oci_runtime,
    )
    env = build_cli_env(stub, ctx.env)
    try:
        argv = version_probe_argv(
            eng,
            binary,
            wsl_binary=wsl_binary if mode == "wsl" else None,
            wsl_distro=wsl_distro if mode == "wsl" else None,
            remote=(eng == ENGINE_PODMAN and mode == "ssh"),
        )
    except OciConfigError as exc:
        return unavailable(str(exc))
    res = _run_probe(ctx, argv, env)
    if not res.ok:
        return unavailable(res.error or f"{eng} probe failed")
    line = _last_nonempty_line(res.stdout)
    if not line:
        return unavailable(f"{eng} returned no version (daemon unavailable?)")
    parsed = parse_version(line)
    if parsed is None:
        return unavailable(f"Unable to parse {eng} version from {line!r}")
    version = ".".join(str(part) for part in parsed)
    return OciRuntime(
        available=True,
        engine=eng,
        version=version,
        binary=binary,
        mode=mode,
        source=source,
        platform=ctx.platform,
        explicit=explicit,
        daemon_available=True,
        daemon_detail=f"{eng} daemon reachable",
        ssh_target=ssh_target,
        docker_host=docker_host,
        wsl_distro=wsl_distro,
        wsl_binary=wsl_binary,
        oci_runtime=ctx.oci_runtime,
        tried=tuple(ctx.tried),
    )


def _pick_value(
    name: str,
    *,
    param: str | None,
    config: Mapping[str, Any],
    env: Mapping[str, Any],
    config_keys: tuple[str, ...],
    env_keys: tuple[str, ...] = (),
) -> str | None:
    if param is not None:
        if not isinstance(param, str):
            raise OciConfigError(f"{name} must be a string")
        value = param.strip()
        if value:
            return value
    for key in config_keys:
        if key in config and config[key] is not None:
            raw = config[key]
            if not isinstance(raw, str):
                raise OciConfigError(f"config key {key!r} must be a string")
            value = raw.strip()
            if value:
                return value
    for key in env_keys:
        raw = env.get(key)
        if raw is not None:
            if not isinstance(raw, str):
                raise OciConfigError(f"environment variable {key!r} must be a string")
            value = raw.strip()
            if value:
                return value
    return None


@dataclass(frozen=True)
class _Explicit:
    engine: str | None = None
    docker_host: DockerHostSpec | None = None
    wsl_distro: str | None = None
    oci_runtime: str | None = None

    @property
    def active(self) -> bool:
        return any(
            value is not None
            for value in (self.engine, self.docker_host, self.wsl_distro, self.oci_runtime)
        )


def _final_unavailable(
    ctx: _Ctx,
    *,
    explicit: bool,
    source: str = "auto",
    engine: str | None = None,
    mode: str = "local",
    ssh_target: SshTarget | None = None,
    docker_host: str | None = None,
    wsl_distro: str | None = None,
    wsl_binary: str | None = None,
) -> OciRuntime:
    reason = "; ".join(ctx.reasons) if ctx.reasons else "No usable OCI runtime found"
    return OciRuntime(
        available=False,
        engine=engine,
        mode=mode,
        source=source,
        platform=ctx.platform,
        explicit=explicit,
        ssh_target=ssh_target,
        docker_host=docker_host,
        wsl_distro=wsl_distro,
        wsl_binary=wsl_binary,
        oci_runtime=ctx.oci_runtime,
        reason=reason,
        tried=tuple(ctx.tried),
    )


def _probe_pinned(ctx: _Ctx, explicit: _Explicit) -> OciRuntime | None:
    if explicit.wsl_distro is not None:
        try:
            wsl_bin = _find_wsl_binary(ctx)
        except OciConfigError as exc:
            ctx.fail("wsl", str(exc))
            wsl_bin = None
        if not wsl_bin:
            if not ctx.reasons:
                ctx.fail("wsl", "wsl.exe not found on PATH")
            return _final_unavailable(
                ctx,
                explicit=True,
                source="explicit",
                mode="wsl",
                wsl_distro=explicit.wsl_distro,
            )
        engines = (
            [explicit.engine]
            if explicit.engine in {ENGINE_DOCKER, ENGINE_PODMAN}
            else [ENGINE_DOCKER, ENGINE_PODMAN]
        )
        for eng in engines:
            res = _probe_engine(
                ctx,
                eng,
                explicit=True,
                source="explicit",
                mode="wsl",
                wsl_binary=wsl_bin,
                wsl_distro=explicit.wsl_distro,
            )
            if res.available:
                return res
            ctx.fail(f"{eng} (WSL:{explicit.wsl_distro})", res.reason)
        return _final_unavailable(
            ctx,
            explicit=True,
            source="explicit",
            mode="wsl",
            wsl_distro=explicit.wsl_distro,
            wsl_binary=wsl_bin,
        )
    if explicit.docker_host is not None:
        eng = explicit.engine or ENGINE_DOCKER
        mode = "ssh" if explicit.docker_host.scheme == "ssh" else "local"
        res = _probe_engine(
            ctx,
            eng,
            explicit=True,
            source="explicit",
            mode=mode,
            ssh_target=explicit.docker_host.ssh,
            docker_host=explicit.docker_host.url,
        )
        if res.available:
            return res
        ctx.fail(eng, res.reason)
        return _final_unavailable(
            ctx,
            explicit=True,
            source="explicit",
            engine=eng,
            mode=mode,
            ssh_target=explicit.docker_host.ssh,
            docker_host=explicit.docker_host.url,
        )
    if explicit.engine in {ENGINE_DOCKER, ENGINE_PODMAN}:
        res = _probe_engine(ctx, explicit.engine, explicit=True, source="explicit", mode="local")
        if res.available:
            return res
        ctx.fail(explicit.engine, res.reason)
        return _final_unavailable(ctx, explicit=True, source="explicit", engine=explicit.engine)
    return None


def _detect_darwin(
    ctx: _Ctx,
    explicit: _Explicit,
    *,
    machine: str | None,
    macos_version: str | None,
) -> OciRuntime:
    explicit_flag = explicit.active
    if explicit.engine == ENGINE_APPLE_CONTAINER:
        res = _probe_apple(
            ctx,
            explicit=True,
            source="explicit",
            machine=machine,
            macos_version=macos_version,
        )
        if res.available:
            return res
        ctx.fail(ENGINE_APPLE_CONTAINER, res.reason)
        return _final_unavailable(
            ctx, explicit=True, source="explicit", engine=ENGINE_APPLE_CONTAINER
        )
    pinned = _probe_pinned(ctx, explicit)
    if pinned is not None:
        return pinned
    if ctx.oci_runtime is None:
        apple = _probe_apple(
            ctx,
            explicit=False,
            source="auto",
            machine=machine,
            macos_version=macos_version,
        )
        if apple.available:
            return apple
        ctx.fail(ENGINE_APPLE_CONTAINER, apple.reason)
    for eng in (ENGINE_DOCKER, ENGINE_PODMAN):
        res = _probe_engine(ctx, eng, explicit=explicit_flag, source="auto", mode="local")
        if res.available:
            return res
        ctx.fail(eng, res.reason)
    return _final_unavailable(ctx, explicit=explicit_flag, source="auto")


def _detect_windows(ctx: _Ctx, explicit: _Explicit) -> OciRuntime:
    explicit_flag = explicit.active
    if explicit.engine == ENGINE_APPLE_CONTAINER:
        ctx.fail(
            ENGINE_APPLE_CONTAINER,
            "Apple container is only supported on macOS 26+ Apple Silicon",
        )
        return _final_unavailable(
            ctx, explicit=True, source="explicit", engine=ENGINE_APPLE_CONTAINER
        )
    pinned = _probe_pinned(ctx, explicit)
    if pinned is not None:
        return pinned
    for eng in (ENGINE_DOCKER, ENGINE_PODMAN):
        res = _probe_engine(ctx, eng, explicit=explicit_flag, source="auto", mode="local")
        if res.available:
            return res
        ctx.fail(eng, res.reason)
    try:
        wsl_bin = _find_wsl_binary(ctx)
    except OciConfigError as exc:
        ctx.fail("wsl", str(exc))
        wsl_bin = None
    if wsl_bin is None:
        if "wsl" not in ctx.tried:
            ctx.fail("wsl", "wsl.exe not found on PATH")
        return _final_unavailable(ctx, explicit=explicit_flag, source="auto")
    list_env = _base_cli_env(ctx.env)
    for key in _SELECTOR_ENV_KEYS:
        list_env.pop(key, None)
    list_res = _run_probe(ctx, list_wsl_distros_argv(wsl_bin), list_env, binary_output=True)
    if not list_res.ok:
        ctx.fail("wsl", f"failed to enumerate WSL2 distros: {list_res.error}")
        return _final_unavailable(ctx, explicit=explicit_flag, source="auto")
    raw_listing = list_res.raw_stdout if list_res.raw_stdout is not None else list_res.stdout
    distros = parse_wsl_distro_list(raw_listing)
    if not distros:
        ctx.fail(
            "wsl",
            "no usable user WSL2 distributions found (Docker Desktop distros are excluded)",
        )
        return _final_unavailable(ctx, explicit=explicit_flag, source="auto")
    for distro in distros:
        for eng in (ENGINE_DOCKER, ENGINE_PODMAN):
            res = _probe_engine(
                ctx,
                eng,
                explicit=explicit_flag,
                source="wsl-fallback",
                mode="wsl",
                wsl_binary=wsl_bin,
                wsl_distro=distro,
            )
            if res.available:
                return res
            ctx.fail(f"{eng} (WSL:{distro})", res.reason)
    return _final_unavailable(ctx, explicit=explicit_flag, source="auto")


def _detect_linux(ctx: _Ctx, explicit: _Explicit) -> OciRuntime:
    explicit_flag = explicit.active
    if explicit.engine == ENGINE_APPLE_CONTAINER:
        ctx.fail(
            ENGINE_APPLE_CONTAINER,
            "Apple container is only supported on macOS 26+ Apple Silicon",
        )
        return _final_unavailable(
            ctx, explicit=True, source="explicit", engine=ENGINE_APPLE_CONTAINER
        )
    pinned = _probe_pinned(ctx, explicit)
    if pinned is not None:
        return pinned
    for eng in (ENGINE_DOCKER, ENGINE_PODMAN):
        res = _probe_engine(ctx, eng, explicit=explicit_flag, source="auto", mode="local")
        if res.available:
            return res
        ctx.fail(eng, res.reason)
    return _final_unavailable(ctx, explicit=explicit_flag, source="auto")


def detect_oci_runtime(
    config: Mapping[str, Any] | None = None,
    *,
    engine: str | None = None,
    docker_host: str | None = None,
    wsl_distro: str | None = None,
    runtime: str | None = None,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
    run: Callable[..., Any] | None = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT_S,
    machine: str | None = None,
    macos_version: str | None = None,
) -> OciRuntime:
    """Detect the best available OCI runtime following docs/ENVIRONMENT.md §4."""
    if config is not None and not isinstance(config, Mapping):
        raise OciConfigError("config must be a mapping")
    config_map: Mapping[str, Any] = config if config is not None else {}
    env_map: Mapping[str, str] = os.environ if env is None else env
    platform_eff = normalize_platform(platform)
    try:
        timeout_val = float(timeout)
    except (TypeError, ValueError):
        raise OciConfigError("timeout must be a positive number") from None
    if timeout_val <= 0:
        raise OciConfigError("timeout must be positive")

    raw_engine = _pick_value(
        "engine",
        param=engine,
        config=config_map,
        env=env_map,
        config_keys=("engine", "oci_engine"),
        env_keys=("TOBI_SANDBOX_ENGINE", "TOBI_OCI_ENGINE"),
    )
    raw_docker_host = _pick_value(
        "docker_host",
        param=docker_host,
        config=config_map,
        env=env_map,
        config_keys=("docker_host", "DOCKER_HOST"),
        env_keys=("DOCKER_HOST",),
    )
    raw_wsl_distro = _pick_value(
        "wsl_distro",
        param=wsl_distro,
        config=config_map,
        env=env_map,
        config_keys=("wsl_distro",),
        env_keys=("TOBI_SANDBOX_WSL_DISTRO",),
    )
    raw_runtime = _pick_value(
        "runtime",
        param=runtime,
        config=config_map,
        env=env_map,
        config_keys=("runtime", "oci_runtime"),
        env_keys=("TOBI_SANDBOX_OCI_RUNTIME",),
    )
    engine_val = normalize_engine(raw_engine) if raw_engine else None
    docker_host_val = parse_docker_host(raw_docker_host) if raw_docker_host else None
    wsl_val = validate_wsl_distro(raw_wsl_distro) if raw_wsl_distro else None
    runtime_val = validate_oci_runtime(raw_runtime) if raw_runtime else None
    if engine_val == ENGINE_APPLE_CONTAINER:
        if docker_host_val is not None:
            raise OciConfigError("engine=container cannot be combined with docker_host")
        if wsl_val is not None:
            raise OciConfigError("engine=container cannot be combined with wsl_distro")
        if runtime_val is not None:
            raise OciConfigError("Apple container engine does not support --runtime")
    if wsl_val is not None and docker_host_val is not None:
        raise OciConfigError("wsl_distro and docker_host cannot be combined")
    if wsl_val is not None and platform_eff != "win32":
        raise OciConfigError("wsl_distro is only supported on Windows")

    ctx = _Ctx(
        platform=platform_eff,
        env=env_map,
        which=which if which is not None else shutil.which,
        run=run,
        timeout=timeout_val,
        oci_runtime=runtime_val,
    )
    explicit = _Explicit(
        engine=engine_val,
        docker_host=docker_host_val,
        wsl_distro=wsl_val,
        oci_runtime=runtime_val,
    )
    if platform_eff == "darwin":
        return _detect_darwin(ctx, explicit, machine=machine, macos_version=macos_version)
    if platform_eff == "win32":
        return _detect_windows(ctx, explicit)
    if platform_eff == "linux":
        return _detect_linux(ctx, explicit)
    ctx.fail("platform", f"Unsupported platform for OCI runtime detection: {platform_eff!r}")
    return _final_unavailable(
        ctx,
        explicit=explicit.active,
        source="explicit" if explicit.active else "auto",
    )


def resolve_oci_runtime(
    config: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> OciRuntime:
    rt = detect_oci_runtime(config, **kwargs)
    if not rt.available:
        raise OciRuntimeUnavailableError(
            f"No usable OCI runtime available on {rt.platform or 'unknown platform'}: {rt.reason}",
            runtime=rt,
        )
    return rt


__all__ = [
    "APPLE_MIN_MACOS_MAJOR",
    "APPLE_MIN_VERSION",
    "APPLE_REQUIRED_MACHINES",
    "DEFAULT_PROBE_TIMEOUT_S",
    "ENGINE_APPLE_CONTAINER",
    "ENGINE_DOCKER",
    "ENGINE_PODMAN",
    "WSL_EXCLUDED_DISTROS",
    "DockerHostSpec",
    "OciConfigError",
    "OciRuntime",
    "OciRuntimeUnavailableError",
    "SshTarget",
    "build_cli_argv",
    "build_cli_env",
    "daemon_probe_argv",
    "decode_wsl_text",
    "detect_oci_runtime",
    "is_excluded_wsl_distro",
    "list_wsl_distros_argv",
    "normalize_engine",
    "normalize_platform",
    "parse_docker_host",
    "parse_macos_version",
    "parse_ssh_target",
    "parse_version",
    "parse_wsl_distro_list",
    "resolve_oci_runtime",
    "validate_cli_args",
    "validate_oci_runtime",
    "validate_wsl_distro",
    "version_probe_argv",
    "wrap_wsl_argv",
]
