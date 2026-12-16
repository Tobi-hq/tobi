"""Cross-platform sandbox: OS confinement, env scrubbing, shell resolver, process-tree cleanup, launcher."""

from __future__ import annotations

from .launcher import SandboxLauncher, SandboxResult
from .os_sandbox import (
    IsolationLevel,
    OsSandboxStatus,
    WindowsJobObject,
    build_macos_seatbelt_profile,
    detect_os_sandbox,
    is_sensitive_env_var,
    load_sandbox_env_overrides,
    scrub_env,
    wrap_argv_for_sandbox,
)
from .process_tree import kill_process_tree
from .pty_terminal import (
    InteractiveShellSpec,
    TerminalManager,
    list_interactive_shells,
    resolve_interactive_shell,
)
from .shell_resolver import (
    BLACKLIST,
    ShellSpec,
    is_blacklisted,
    resolve_shell,
    shell_available,
)

__all__ = [
    "BLACKLIST",
    "InteractiveShellSpec",
    "IsolationLevel",
    "OsSandboxStatus",
    "SandboxLauncher",
    "SandboxResult",
    "ShellSpec",
    "TerminalManager",
    "WindowsJobObject",
    "build_macos_seatbelt_profile",
    "detect_os_sandbox",
    "is_blacklisted",
    "is_sensitive_env_var",
    "kill_process_tree",
    "list_interactive_shells",
    "load_sandbox_env_overrides",
    "resolve_interactive_shell",
    "resolve_shell",
    "scrub_env",
    "shell_available",
    "wrap_argv_for_sandbox",
]
