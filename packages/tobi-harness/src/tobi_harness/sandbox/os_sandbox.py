"""Native OS sandbox detection, argv wrapping, host env scrubbing, and Win32 Job Objects.

Design principles (ARCHITECTURE.md §6 & AGENTS.md):
  * Pure Python standard library only (``ctypes`` on Windows, zero external binaries,
    zero GPL/AGPL dependencies).
  * Honest enforcement reporting: NEVER report ``enforced=True`` or
    ``isolation_level="os_enforced"`` unless an OS-level filesystem confinement
    wrapper (``bwrap`` on Linux or ``sandbox-exec`` on macOS) is actually wrapping
    the child process.
  * Host environment scrubbing under ``read-only`` and ``workspace-write`` so
    credentials and API keys in the host environment are never leaked verbatim to
    untrusted agent subprocesses.
"""

from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import shutil
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from tobi_core.types import SandboxPolicy

IsolationLevel = Literal["os_enforced", "process_job_only", "none"]

# ---------------------------------------------------------------------------
# Honest OS sandbox capability / enforcement reporting
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OsSandboxStatus:
    """Honest report of active OS-level sandbox enforcement."""

    enforced: bool
    backend: str
    isolation_level: IsolationLevel
    reason: str
    network_isolated: bool = False
    ro_git: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize the OS sandbox status into a JSON-compatible dictionary."""
        return {
            "enforced": self.enforced,
            "backend": self.backend,
            "isolation_level": self.isolation_level,
            "reason": self.reason,
            "network_isolated": self.network_isolated,
            "ro_git": self.ro_git,
        }


# ---------------------------------------------------------------------------
# Host environment scrubbing
# ---------------------------------------------------------------------------

# Exact variable names (uppercase) that MUST always be stripped under restricted policies.
_SENSITIVE_EXACT: frozenset[str] = frozenset(
    {
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GITLAB_TOKEN",
        "NPM_TOKEN",
        "NODE_AUTH_TOKEN",
        "PYPI_TOKEN",
        "TWINE_PASSWORD",
        "TWINE_USERNAME",
        "CARGO_REGISTRY_TOKEN",
        "HF_TOKEN",
        "SSH_AUTH_SOCK",
        "SSH_AGENT_PID",
        "GPG_AGENT_INFO",
        "TOBI_PAIRING_TOKEN",
        "KUBECONFIG",
        "NETRC",
        "PGPASSWORD",
        "MYSQL_PWD",
        "DATABASE_URL",
        "REDIS_URL",
        "MONGO_URI",
        "MONGODB_URI",
        "VAULT_TOKEN",
        "GIT_ASKPASS",
        "SSH_ASKPASS",
        "GIT_CONFIG_PARAMETERS",
        "GIT_SSH_COMMAND",
    }
)

# Prefixes (uppercase) of provider / cloud / service credential namespaces to strip.
_SENSITIVE_PREFIXES: tuple[str, ...] = (
    "AWS_",
    "AZURE_",
    "GCP_",
    "GOOGLE_CLOUD_",
    "ANTHROPIC_",
    "OPENAI_",
    "DEEPSEEK_",
    "GEMINI_",
    "HUGGINGFACE_",
    "TOBI_PAIRING_",
    "STRIPE_",
    "SLACK_",
    "DISCORD_",
    "DATADOG_",
    "SENTRY_",
    "TWILIO_",
    "CLOUDFLARE_",
    "VERCEL_",
    "SUPABASE_",
    "NETLIFY_",
    "HEROKU_",
    "DOCKER_AUTH",
    "GH_ENTERPRISE_",
    "GITHUB_AUTH",
)

# Regex catching credential/secret naming patterns anywhere in variable names.
_SENSITIVE_PATTERN = re.compile(
    r"(?:^|_)(?:API_?KEYS?|SECRETS?|TOKENS?|PASSWORDS?|PASSWD|CREDENTIALS?|PRIVATE_?KEYS?|ACCESS_?KEYS?|AUTH_?KEYS?|BEARER|COOKIES?)(?:$|_)",
    re.IGNORECASE,
)

# Essential runtime & toolchain variables preserved under read-only / workspace-write.
_ESSENTIAL_EXACT: frozenset[str] = frozenset(
    {
        # Core OS / shell / paths
        "PATH",
        "PATHEXT",
        "HOME",
        "USER",
        "USERNAME",
        "LOGNAME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "COMMONPROGRAMFILES",
        "COMMONPROGRAMFILES(X86)",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "OS",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "COMPUTERNAME",
        "SHELL",
        "SHLVL",
        "PWD",
        "OLDPWD",
        "TEMP",
        "TMP",
        "TMPDIR",
        # Terminal / locale / display
        "TERM",
        "COLORTERM",
        "NO_COLOR",
        "FORCE_COLOR",
        "CLICOLOR",
        "COLUMNS",
        "LINES",
        "TZ",
        "LANG",
        "LANGUAGE",
        "PAGER",
        "EDITOR",
        "VISUAL",
        "CI",
        # Python / virtualenv / pip / uv
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "PYTHONUNBUFFERED",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONWARNINGS",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        "CONDA_DEFAULT_ENV",
        "UV_CACHE_DIR",
        "UV_PYTHON",
        "PIP_CACHE_DIR",
        "PIP_DISABLE_PIP_VERSION_CHECK",
        # Safe Git identity & behavior vars (excludes GIT_ASKPASS / GIT_SSH_COMMAND)
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_AUTHOR_DATE",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "GIT_COMMITTER_DATE",
        "GIT_TERMINAL_PROMPT",
        "GIT_PAGER",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_CEILING_DIRECTORIES",
        "GIT_OPTIONAL_LOCKS",
        "GIT_EXEC_PATH",
        "GIT_TEMPLATE_DIR",
        "GIT_SSL_CAINFO",
        # Node / Rust / Go / Java / C toolchains
        "NODE_ENV",
        "NODE_OPTIONS",
        "NODE_PATH",
        "NPM_CONFIG_CACHE",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "RUST_BACKTRACE",
        "RUST_LOG",
        "GOPATH",
        "GOROOT",
        "GOMODCACHE",
        "GOCACHE",
        "JAVA_HOME",
        "MAVEN_HOME",
        "GRADLE_HOME",
        "DOTNET_ROOT",
        "CC",
        "CXX",
        "CFLAGS",
        "CXXFLAGS",
        "LDFLAGS",
        "PKG_CONFIG_PATH",
        "CMAKE_PREFIX_PATH",
        "MSYSTEM",
        "MINGW_PREFIX",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
    }
)

_ESSENTIAL_PREFIXES: tuple[str, ...] = (
    "LC_",
    "XDG_",
    "MSYS",
    "MINGW",
)


def is_sensitive_env_var(name: str) -> bool:
    """Return True if ``name`` looks like a secret, token, password, or cloud credential."""
    upper = (name or "").strip().upper()
    if not upper:
        return True
    if upper in _SENSITIVE_EXACT:
        return True
    if any(upper.startswith(pref) for pref in _SENSITIVE_PREFIXES):
        return True
    return bool(_SENSITIVE_PATTERN.search(upper))


def _is_essential_env_var(name: str) -> bool:
    upper = (name or "").strip().upper()
    if not upper or is_sensitive_env_var(upper):
        return False
    if upper in _ESSENTIAL_EXACT:
        return True
    return any(upper.startswith(pref) for pref in _ESSENTIAL_PREFIXES)


def load_sandbox_env_overrides(
    workspace_root: str | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Load effective ``[sandbox.env]`` ``allow`` and ``deny`` lists from ``config.toml``.

    Gracefully returns ``((), ())`` when unset or unreadable.
    """
    try:
        from ..providers.store import load_config

        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        return (), ()
    if not isinstance(cfg, Mapping):
        return (), ()
    sbx = cfg.get("sandbox")
    if not isinstance(sbx, Mapping):
        return (), ()
    env_cfg = sbx.get("env")
    if not isinstance(env_cfg, Mapping):
        return (), ()

    def _clean(key: str) -> tuple[str, ...]:
        val = env_cfg.get(key)
        if isinstance(val, str):
            s = val.strip()
            return (s,) if s else ()
        if not isinstance(val, (list, tuple)):
            return ()
        return tuple(str(x).strip() for x in val if str(x or "").strip())

    return _clean("allow"), _clean("deny")


def _matches_env_patterns(name: str, patterns: Iterable[str]) -> bool:
    upper = (name or "").strip().upper()
    if not upper:
        return False
    for raw_pat in patterns:
        pat = (raw_pat or "").strip().upper()
        if not pat:
            continue
        if fnmatch.fnmatchcase(upper, pat):
            return True
    return False


def _matches_allow_env(name: str, patterns: Iterable[str]) -> bool:
    """Match ``name`` against ``allow_env`` entries safely.

    Exact entries (no glob wildcards) explicitly opt-in a named variable (e.g.
    ``HTTP_PROXY``, ``HTTPS_PROXY``, ``NO_PROXY``, ``CUDA_VISIBLE_DEVICES``).
    Wildcard entries (e.g. ``CUDA_*``, ``MYAPP_*``) never bypass sensitive-secret
    filtering so ``allow = ["*"]`` cannot accidentally leak API keys or tokens.
    """
    upper = (name or "").strip().upper()
    if not upper:
        return False
    for raw_pat in patterns:
        pat = (raw_pat or "").strip().upper()
        if not pat:
            continue
        has_glob = any(ch in pat for ch in ("*", "?", "["))
        if not has_glob:
            if upper == pat:
                return True
        elif fnmatch.fnmatchcase(upper, pat) and not is_sensitive_env_var(upper):
            return True
    return False


def scrub_env(
    base_env: Mapping[str, str] | None,
    extra_env: Mapping[str, str] | None = None,
    *,
    policy: SandboxPolicy = "workspace-write",
    allow_env: Iterable[str] | None = None,
    deny_env: Iterable[str] | None = None,
    workspace_root: str | None = None,
) -> dict[str, str]:
    """Return a sanitized child-process environment for ``policy``.

    * Under ``danger-full-access``, preserves ``base_env`` verbatim (except any
      variable explicitly listed in ``deny_env`` / ``[sandbox.env].deny``) and
      overlays ``extra_env``.
    * Under ``read-only`` and ``workspace-write``, passes essential runtime and
      toolchain variables plus any explicitly allowed variables from ``allow_env``
      / ``[sandbox.env].allow`` (e.g. ``HTTP_PROXY``, ``HTTPS_PROXY``, ``NO_PROXY``,
      ``CUDA_*``), while always stripping host secrets and ``deny_env`` matches,
      and then overlays explicitly provided ``extra_env``.
    """
    cfg_allow: tuple[str, ...] = ()
    cfg_deny: tuple[str, ...] = ()
    if workspace_root is not None:
        cfg_allow, cfg_deny = load_sandbox_env_overrides(workspace_root)

    eff_allow = tuple(cfg_allow) + tuple(
        str(x).strip() for x in (allow_env or ()) if str(x).strip()
    )
    eff_deny = tuple(cfg_deny) + tuple(str(x).strip() for x in (deny_env or ()) if str(x).strip())

    src = base_env if base_env is not None else os.environ
    if policy == "danger-full-access":
        out = {
            str(k): str(v)
            for k, v in src.items()
            if not (eff_deny and _matches_env_patterns(str(k), eff_deny))
        }
    else:
        out = {}
        for k, v in src.items():
            ks = str(k)
            if eff_deny and _matches_env_patterns(ks, eff_deny):
                continue
            if _is_essential_env_var(ks) or (eff_allow and _matches_allow_env(ks, eff_allow)):
                out[ks] = str(v)

    if extra_env:
        # On Windows / case-insensitive callers, replace any case-colliding key cleanly.
        existing_upper = {k.upper(): k for k in out}
        for k, v in extra_env.items():
            ks = str(k)
            prev = existing_upper.get(ks.upper())
            if prev is not None and prev != ks:
                del out[prev]
            out[ks] = str(v)
            existing_upper[ks.upper()] = ks
    return out


# ---------------------------------------------------------------------------
# Path normalization helper (safe for cross-platform tests on Windows)
# ---------------------------------------------------------------------------


def _normalize_posix_path(raw: str) -> str:
    if sys.platform != "win32":
        try:
            return str(Path(raw).resolve())
        except OSError:
            return posixpath.normpath(raw)
    # Running cross-platform POSIX wrapping tests on Windows: avoid prepending C:\
    cleaned = raw.replace("\\", "/")
    return posixpath.normpath(cleaned)


def _sbpl_escape(path: str) -> str:
    return path.replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------------------
# Native OS sandbox detection & wrapping (Linux bwrap / macOS Seatbelt / Win32)
# ---------------------------------------------------------------------------


def build_macos_seatbelt_profile(
    workspace_root: str,
    *,
    policy: SandboxPolicy,
    isolate_network: bool = False,
    tmpdir: str | None = None,
) -> str:
    """Generate a macOS Seatbelt SBPL profile for ``sandbox-exec -p``."""
    ws = _normalize_posix_path(workspace_root)
    ws_esc = _sbpl_escape(ws)
    git_esc = _sbpl_escape(posixpath.join(ws, ".git"))

    lines: list[str] = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        '(allow file-write* (literal "/dev/null") (literal "/dev/tty") (literal "/dev/dtracehelper"))',
    ]

    if policy == "workspace-write":
        allow_paths = [
            f'(subpath "{ws_esc}")',
            '(subpath "/tmp")',
            '(subpath "/private/tmp")',
        ]
        if tmpdir:
            td = _normalize_posix_path(tmpdir)
            if td not in ("/tmp", "/private/tmp", ws):
                allow_paths.append(f'(subpath "{_sbpl_escape(td)}")')
        lines.append(f"(allow file-write* {' '.join(allow_paths)})")
        # Keep .git (including hooks & config) read-only inside workspace-write.
        lines.append(f'(deny file-write* (subpath "{git_esc}"))')

    if isolate_network:
        lines.append("(deny network-outbound (remote ip))")
        lines.append("(deny network-inbound (local ip))")

    return "\n".join(lines)


def detect_os_sandbox(
    *,
    policy: SandboxPolicy = "workspace-write",
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
    path_exists: Callable[[str], bool] | None = None,
    isolate_network: bool = False,
    workspace_root: str | None = None,
) -> OsSandboxStatus:
    """Detect native OS sandbox enforcement honestly for the current platform and policy."""
    plat = (platform or sys.platform).lower()
    which_fn = which or shutil.which
    exists_fn = path_exists or os.path.exists

    if policy == "danger-full-access":
        return OsSandboxStatus(
            enforced=False,
            backend="unrestricted",
            isolation_level="none",
            reason="danger-full-access policy disables OS sandbox confinement",
            network_isolated=False,
            ro_git=False,
        )

    if plat.startswith("linux"):
        bwrap = which_fn("bwrap")
        if bwrap:
            return OsSandboxStatus(
                enforced=True,
                backend="bwrap",
                isolation_level="os_enforced",
                reason=f"Linux bubblewrap ({bwrap}) mount namespace confinement active",
                network_isolated=bool(isolate_network),
                ro_git=True,
            )
        return OsSandboxStatus(
            enforced=False,
            backend="policy_only",
            isolation_level="none",
            reason="bubblewrap (bwrap) not found on PATH; command-policy guards only",
            network_isolated=False,
            ro_git=False,
        )

    if plat == "darwin":
        sb_exec = (
            "/usr/bin/sandbox-exec"
            if exists_fn("/usr/bin/sandbox-exec")
            else which_fn("sandbox-exec")
        )
        if sb_exec:
            return OsSandboxStatus(
                enforced=True,
                backend="sandbox-exec",
                isolation_level="os_enforced",
                reason=f"macOS Seatbelt ({sb_exec}) profile confinement active",
                network_isolated=bool(isolate_network),
                ro_git=True,
            )
        return OsSandboxStatus(
            enforced=False,
            backend="policy_only",
            isolation_level="none",
            reason="/usr/bin/sandbox-exec unavailable; command-policy guards only",
            network_isolated=False,
            ro_git=False,
        )

    if plat == "win32":
        return OsSandboxStatus(
            enforced=False,
            backend="windows_job_plus_policy",
            isolation_level="process_job_only",
            reason=(
                "Windows Win32 Job Object process containment + command-policy/approval "
                "guards active (no OS filesystem confinement)"
            ),
            network_isolated=False,
            ro_git=False,
        )

    return OsSandboxStatus(
        enforced=False,
        backend="policy_only",
        isolation_level="none",
        reason=f"No native OS filesystem sandbox backend for platform {plat!r}; command-policy guards only",
        network_isolated=False,
        ro_git=False,
    )


def wrap_argv_for_sandbox(
    argv: list[str],
    *,
    workspace_root: str,
    policy: SandboxPolicy = "workspace-write",
    cwd: str | None = None,
    platform: str | None = None,
    which: Callable[[str], str | None] | None = None,
    path_exists: Callable[[str], bool] | None = None,
    isolate_network: bool = False,
    allow_fallback: bool = True,
    tmpdir: str | None = None,
) -> tuple[list[str], OsSandboxStatus]:
    """Wrap ``argv`` with the platform's native OS sandbox when available.

    Returns ``(wrapped_argv, OsSandboxStatus)``. Raises ``RuntimeError`` if
    ``allow_fallback=False`` and no OS filesystem confinement is available for
    a restricted policy.
    """
    plat = (platform or sys.platform).lower()
    which_fn = which or shutil.which
    exists_fn = path_exists or os.path.exists

    if policy == "danger-full-access":
        return (
            list(argv),
            detect_os_sandbox(
                policy=policy,
                platform=plat,
                which=which_fn,
                path_exists=exists_fn,
                isolate_network=isolate_network,
                workspace_root=workspace_root,
            ),
        )

    if plat.startswith("linux"):
        bwrap = which_fn("bwrap")
        if bwrap:
            ws = _normalize_posix_path(workspace_root)
            target_cwd = _normalize_posix_path(cwd) if cwd else ws
            wrapped: list[str] = [
                bwrap,
                "--ro-bind",
                "/",
                "/",
                "--dev",
                "/dev",
                "--proc",
                "/proc",
                "--tmpfs",
                "/tmp",
            ]
            if isolate_network:
                wrapped.append("--unshare-net")
            ro_git = True
            if policy == "workspace-write":
                wrapped.extend(["--bind", ws, ws])
                git_dir = posixpath.join(ws, ".git")
                if exists_fn(git_dir):
                    wrapped.extend(["--ro-bind", git_dir, git_dir])
                else:
                    ro_git = False
            wrapped.extend(["--die-with-parent", "--chdir", target_cwd, "--", *argv])
            status = OsSandboxStatus(
                enforced=True,
                backend="bwrap",
                isolation_level="os_enforced",
                reason=f"Linux bubblewrap ({bwrap}) mount namespace confinement active",
                network_isolated=bool(isolate_network),
                ro_git=ro_git,
            )
            return wrapped, status

        status = detect_os_sandbox(
            policy=policy,
            platform=plat,
            which=which_fn,
            path_exists=exists_fn,
            isolate_network=isolate_network,
            workspace_root=workspace_root,
        )
        if not allow_fallback:
            raise RuntimeError(status.reason)
        return list(argv), status

    if plat == "darwin":
        sb_exec = (
            "/usr/bin/sandbox-exec"
            if exists_fn("/usr/bin/sandbox-exec")
            else which_fn("sandbox-exec")
        )
        if sb_exec:
            eff_tmp = tmpdir if tmpdir is not None else os.environ.get("TMPDIR")
            profile = build_macos_seatbelt_profile(
                workspace_root,
                policy=policy,
                isolate_network=isolate_network,
                tmpdir=eff_tmp,
            )
            wrapped = [sb_exec, "-p", profile, *argv]
            status = OsSandboxStatus(
                enforced=True,
                backend="sandbox-exec",
                isolation_level="os_enforced",
                reason=f"macOS Seatbelt ({sb_exec}) profile confinement active",
                network_isolated=bool(isolate_network),
                ro_git=True,
            )
            return wrapped, status

        status = detect_os_sandbox(
            policy=policy,
            platform=plat,
            which=which_fn,
            path_exists=exists_fn,
            isolate_network=isolate_network,
            workspace_root=workspace_root,
        )
        if not allow_fallback:
            raise RuntimeError(status.reason)
        return list(argv), status

    status = detect_os_sandbox(
        policy=policy,
        platform=plat,
        which=which_fn,
        path_exists=exists_fn,
        isolate_network=isolate_network,
        workspace_root=workspace_root,
    )
    if not allow_fallback:
        raise RuntimeError(status.reason)
    return list(argv), status


# ---------------------------------------------------------------------------
# Pure-Python Win32 Job Object containment (ctypes kernel32)
# ---------------------------------------------------------------------------

_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    def _load_kernel32() -> Any:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE

        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        k32.SetInformationJobObject.restype = wintypes.BOOL

        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE

        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL

        k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateJobObject.restype = wintypes.BOOL

        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        return k32

else:  # pragma: no cover - non-Windows platforms
    _load_kernel32 = None  # type: ignore[assignment]


class WindowsJobObject:
    """Win32 Job Object configured with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``.

    Ensures spawned subprocesses and all of their descendants are terminated
    deterministically on ``terminate()``, ``close()``, or parent exit. On
    non-Windows platforms this is a safe no-op.
    """

    def __init__(self) -> None:
        self._handle: int | None = None
        self._k32: Any = None
        self.active: bool = False
        if sys.platform != "win32" or _load_kernel32 is None:
            return
        try:
            k32 = _load_kernel32()
            handle = k32.CreateJobObjectW(None, None)
            if not handle:
                return
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(
                handle,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                k32.CloseHandle(handle)
                return
            self._k32 = k32
            self._handle = int(handle)
            self.active = True
        except OSError:
            self._handle = None
            self.active = False

    def assign_pid(self, pid: int) -> bool:
        """Assign process ``pid`` to this Job Object. Returns True on success."""
        if not self.active or self._handle is None or self._k32 is None or pid <= 0:
            return False
        proc_handle = self._k32.OpenProcess(
            _PROCESS_SET_QUOTA | _PROCESS_TERMINATE,
            False,
            int(pid),
        )
        if not proc_handle:
            return False
        try:
            return bool(self._k32.AssignProcessToJobObject(self._handle, proc_handle))
        finally:
            self._k32.CloseHandle(proc_handle)

    def terminate(self, exit_code: int = 1) -> bool:
        """Terminate all processes currently assigned to this Job Object."""
        if not self.active or self._handle is None or self._k32 is None:
            return False
        return bool(self._k32.TerminateJobObject(self._handle, int(exit_code)))

    def close(self) -> None:
        """Close the Job Object handle (killing all remaining assigned processes)."""
        if self._handle is not None and self._k32 is not None:
            handle = self._handle
            self._handle = None
            self.active = False
            try:
                self._k32.CloseHandle(handle)
            except OSError:
                pass

    def __enter__(self) -> WindowsJobObject:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()


__all__ = [
    "IsolationLevel",
    "OsSandboxStatus",
    "WindowsJobObject",
    "build_macos_seatbelt_profile",
    "detect_os_sandbox",
    "is_sensitive_env_var",
    "load_sandbox_env_overrides",
    "scrub_env",
    "wrap_argv_for_sandbox",
]
