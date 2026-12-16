"""Pluggable TUI frontend discovery, resolution, and native launcher.

Uses **stdlib only** (``tomllib``, ``json``, ``os``, ``sys``, ``pathlib``,
``subprocess``, ``dataclasses``, ``importlib``) so CLI cold start stays minimal
and ``tobi --tui-frontend native`` can spawn a compiled native TUI binary
without importing ``textual``, ``rich``, or ``tobi_harness.kernel``.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_VALID_RUNTIMES = frozenset({"python", "native"})
_VALID_MODES = frozenset({"fullscreen", "inline"})
_VALID_TRANSPORTS = frozenset({"stdio", "ws", "inprocess"})
_BUILTIN_PYTHON_IDS = frozenset({"python-fullscreen", "python-inline"})


@dataclass(frozen=True)
class TuiFrontendDescriptor:
    """Metadata and launch configuration for one discovered TUI frontend."""

    id: str
    name: str
    description: str
    runtime: str  # "python" | "native"
    modes: tuple[str, ...]
    priority: int
    source: str  # "builtin" | "registry" | "workspace" | "repo" | "env" | "entrypoint"
    available: bool
    unavailable_reason: str | None = None
    plugin_id: str | None = None
    plugin_dir: Path | None = None
    entry: str = ""
    command: tuple[str, ...] = ()
    transports: tuple[str, ...] = ("stdio",)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["modes"] = list(self.modes)
        d["command"] = list(self.command)
        d["transports"] = list(self.transports)
        d["plugin_dir"] = str(self.plugin_dir) if self.plugin_dir is not None else None
        return d


@dataclass
class TuiLaunchContext:
    """Execution parameters forwarded to a resolved TUI frontend."""

    workspace_root: str = "."
    mode: str = "auto"  # "auto" | "fullscreen" | "inline"
    thread_id: str | None = None
    continue_session: bool = False
    since_seq: int | None = None
    prompt: str | None = None
    server_argv: list[str] | None = None
    extra_args: list[str] = field(default_factory=list)


def _tobi_home() -> Path:
    env = os.environ.get("TOBI_HOME")
    return Path(env) if env else Path.home() / ".tobi"


def _is_tty() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except Exception:  # noqa: BLE001
        return False


def _builtin_frontends() -> list[TuiFrontendDescriptor]:
    has_textual = importlib.util.find_spec("textual") is not None
    return [
        TuiFrontendDescriptor(
            id="python-fullscreen",
            name="Tobi Python Textual TUI",
            description="Built-in full-screen Textual alt-screen workspace",
            runtime="python",
            modes=("fullscreen",),
            priority=50,
            source="builtin",
            available=has_textual,
            unavailable_reason=None if has_textual else "textual is not installed",
            entry="tobi_cli.tui_app:run_fullscreen_tui",
            transports=("inprocess", "stdio", "ws"),
        ),
        TuiFrontendDescriptor(
            id="python-inline",
            name="Tobi Python Inline REPL",
            description="Built-in scrollback / inline REPL TUI",
            runtime="python",
            modes=("inline",),
            priority=40,
            source="builtin",
            available=True,
            entry="tobi_cli.tui:TuiSession",
            transports=("inprocess", "stdio", "ws"),
        ),
    ]


def _validate_relative_plugin_path(
    raw_exe: str, plugin_dir: Path
) -> tuple[Path | None, str | None]:
    """Resolve ``raw_exe`` strictly inside ``plugin_dir``, rejecting traversal/absolutes."""
    if not raw_exe or not raw_exe.strip():
        return None, "empty executable path"
    # Reject explicit POSIX/Windows absolute paths, drive letters, UNC paths, and '..' segments.
    normalized = raw_exe.replace("\\", "/")
    if (
        normalized.startswith("/")
        or (len(raw_exe) >= 2 and raw_exe[1] == ":")
        or Path(raw_exe).is_absolute()
    ):
        return None, f"absolute executable path rejected: {raw_exe!r}"
    parts = [p for p in normalized.split("/") if p]
    if any(p == ".." for p in parts):
        return None, f"path traversal rejected in executable path: {raw_exe!r}"
    try:
        base = plugin_dir.resolve()
        candidate = (base / Path(*parts)).resolve()
        candidate.relative_to(base)
    except Exception:  # noqa: BLE001
        return None, f"executable escapes plugin directory: {raw_exe!r}"
    return candidate, None


def _parse_manifest_frontends(manifest_path: Path, *, source: str) -> list[TuiFrontendDescriptor]:
    if not manifest_path.is_file():
        return []
    try:
        data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    if not isinstance(data, dict):
        return []

    plugin_tbl = data.get("plugin") if isinstance(data.get("plugin"), dict) else {}
    plugin_id = str(plugin_tbl.get("id") or manifest_path.parent.name)
    caps = data.get("capabilities") if isinstance(data.get("capabilities"), dict) else {}
    frontend_cap = caps.get("frontend") if isinstance(caps.get("frontend"), dict) else {}
    specs = frontend_cap.get("tui_frontends")
    if not isinstance(specs, list):
        return []

    plugin_dir = manifest_path.parent
    out: list[TuiFrontendDescriptor] = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        fid = str(spec.get("id") or "").strip()
        if not fid or not _ID_RE.match(fid):
            continue
        runtime = str(spec.get("runtime") or "python").strip().lower()
        if runtime not in _VALID_RUNTIMES:
            continue

        raw_modes = spec.get("modes")
        if isinstance(raw_modes, list) and raw_modes:
            modes = tuple(str(m) for m in raw_modes if str(m) in _VALID_MODES)
        else:
            modes = ("fullscreen", "inline")
        if not modes:
            modes = ("fullscreen", "inline")

        raw_transports = spec.get("transports")
        if isinstance(raw_transports, list) and raw_transports:
            transports = tuple(str(t) for t in raw_transports if str(t) in _VALID_TRANSPORTS)
        else:
            transports = ("stdio",)
        if not transports:
            transports = ("stdio",)

        try:
            priority = int(spec.get("priority", 50))
        except (TypeError, ValueError):
            priority = 50

        name = str(spec.get("name") or fid)
        description = str(spec.get("description") or "")
        entry = str(spec.get("entry") or "").strip()
        resolved_cmd: tuple[str, ...] = ()
        available = False
        unavailable_reason: str | None = None

        if runtime == "native":
            plat_cmds = (
                spec.get("platform_commands")
                if isinstance(spec.get("platform_commands"), dict)
                else {}
            )
            base_cmd = spec.get("command") if isinstance(spec.get("command"), list) else []
            raw_cmd = plat_cmds.get(sys.platform)
            if not isinstance(raw_cmd, list) or not raw_cmd:
                raw_cmd = base_cmd
            if not raw_cmd or not all(isinstance(x, str) and x for x in raw_cmd):
                unavailable_reason = "no native command configured for current platform"
            else:
                exe_path, err = _validate_relative_plugin_path(raw_cmd[0], plugin_dir)
                if err is not None or exe_path is None:
                    unavailable_reason = err
                elif not exe_path.is_file():
                    unavailable_reason = f"binary not built/found: {exe_path}"
                else:
                    available = True
                    resolved_cmd = (str(exe_path), *(str(a) for a in raw_cmd[1:]))
        else:  # python
            if entry and ":" in entry:
                mod_name = entry.partition(":")[0]
                if importlib.util.find_spec(mod_name) is not None or (
                    (plugin_dir / f"{mod_name.split('.')[0]}.py").is_file()
                    or (plugin_dir / mod_name.split(".")[0] / "__init__.py").is_file()
                ):
                    available = True
                else:
                    unavailable_reason = f"python module not importable: {mod_name}"
            else:
                unavailable_reason = "missing python entry (module:callable)"

        out.append(
            TuiFrontendDescriptor(
                id=fid,
                name=name,
                description=description,
                runtime=runtime,
                modes=modes,
                priority=priority,
                source=source,
                available=available,
                unavailable_reason=unavailable_reason,
                plugin_id=plugin_id,
                plugin_dir=plugin_dir,
                entry=entry,
                command=resolved_cmd,
                transports=transports,
            )
        )
    return out


def _repo_plugins_dir() -> Path | None:
    try:
        root = Path(__file__).resolve().parents[4]
        p = root / "plugins"
        return p if p.is_dir() else None
    except IndexError:
        return None


def _scan_plugin_parent(parent: Path, *, source: str) -> list[TuiFrontendDescriptor]:
    if not parent.is_dir():
        return []
    out: list[TuiFrontendDescriptor] = []
    try:
        children = sorted(parent.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for child in children:
        if child.is_dir():
            manifest = child / "tobi-plugin.toml"
            if manifest.is_file():
                out.extend(_parse_manifest_frontends(manifest, source=source))
    return out


def _discover_entrypoints() -> list[TuiFrontendDescriptor]:
    out: list[TuiFrontendDescriptor] = []
    try:
        eps = importlib.metadata.entry_points(group="tobi.tui_frontends")
    except Exception:  # noqa: BLE001
        return out
    for ep in eps:
        fid = str(getattr(ep, "name", "") or "").strip()
        if not fid or not _ID_RE.match(fid):
            continue
        out.append(
            TuiFrontendDescriptor(
                id=fid,
                name=fid,
                description=f"Python entry-point TUI frontend ({ep.value})",
                runtime="python",
                modes=("fullscreen", "inline"),
                priority=45,
                source="entrypoint",
                available=True,
                entry=str(ep.value),
                transports=("inprocess", "stdio", "ws"),
            )
        )
    return out


def discover_tui_frontends(
    *,
    workspace_root: str | None = None,
    registry_dir: Path | None = None,
) -> list[TuiFrontendDescriptor]:
    """Discover built-in, registry, workspace/repo, env, and entry-point TUI frontends."""
    found: dict[str, TuiFrontendDescriptor] = {}

    def _add(descs: list[TuiFrontendDescriptor]) -> None:
        for d in descs:
            existing = found.get(d.id)
            if existing is None or (not existing.available and d.available):
                found[d.id] = d

    # 1. Built-in Python frontends
    _add(_builtin_frontends())

    # 2. Enabled plugins in ~/.tobi/plugins/registry.json (or registry_dir)
    reg_base = registry_dir if registry_dir is not None else (_tobi_home() / "plugins")
    reg_file = reg_base / "registry.json"
    if reg_file.is_file():
        try:
            raw_reg = json.loads(reg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw_reg = {}
        plugins_map = raw_reg.get("plugins") if isinstance(raw_reg, dict) else None
        if isinstance(plugins_map, dict):
            for rec in plugins_map.values():
                if not isinstance(rec, dict) or not rec.get("enabled", True):
                    continue
                inst = rec.get("install_path")
                if isinstance(inst, str) and inst.strip():
                    _add(
                        _parse_manifest_frontends(
                            Path(inst) / "tobi-plugin.toml", source="registry"
                        )
                    )

    # 3. Explicit TOBI_TUI_PLUGIN_DIRS (os.pathsep-separated)
    env_dirs = os.environ.get("TOBI_TUI_PLUGIN_DIRS", "").strip()
    if env_dirs:
        for raw_dir in env_dirs.split(os.pathsep):
            raw_dir = raw_dir.strip()
            if not raw_dir:
                continue
            p = Path(raw_dir)
            if (p / "tobi-plugin.toml").is_file():
                _add(_parse_manifest_frontends(p / "tobi-plugin.toml", source="env"))
            else:
                _add(_scan_plugin_parent(p, source="env"))

    # 4. Workspace plugins/ and .tobi/plugins/
    if workspace_root:
        ws = Path(workspace_root)
        _add(_scan_plugin_parent(ws / "plugins", source="workspace"))
        _add(_scan_plugin_parent(ws / ".tobi" / "plugins", source="workspace"))

    # 5. Repo plugins/ (for editable checkouts)
    repo_plugins = _repo_plugins_dir()
    if repo_plugins is not None:
        _add(_scan_plugin_parent(repo_plugins, source="repo"))

    # 6. Python entry points (tobi.tui_frontends)
    _add(_discover_entrypoints())

    return sorted(found.values(), key=lambda d: (-d.priority, d.id))


def _read_config_tui_frontend(workspace_root: str | None) -> str | None:
    paths = [_tobi_home() / "config.toml"]
    if workspace_root:
        paths.append(Path(workspace_root) / ".tobi" / "config.toml")
    selected: str | None = None
    for p in paths:
        if not p.is_file():
            continue
        try:
            cfg = tomllib.loads(p.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if not isinstance(cfg, dict):
            continue
        if isinstance(cfg.get("tui_frontend"), str) and cfg["tui_frontend"].strip():
            selected = cfg["tui_frontend"].strip()
        tui_tbl = cfg.get("tui")
        if isinstance(tui_tbl, dict) and isinstance(tui_tbl.get("frontend"), str):
            val = tui_tbl["frontend"].strip()
            if val:
                selected = val
    return selected


def resolve_tui_frontend(
    requested: str | None = None,
    *,
    mode: str = "auto",
    workspace_root: str | None = None,
    registry_dir: Path | None = None,
    is_tty: bool | None = None,
) -> TuiFrontendDescriptor:
    """Resolve the TUI frontend honoring CLI > env > config > default ``python``."""
    pref = (
        (requested.strip() if isinstance(requested, str) and requested.strip() else None)
        or (os.environ.get("TOBI_TUI_FRONTEND", "").strip() or None)
        or _read_config_tui_frontend(workspace_root)
        or "python"
    ).lower()

    tty_ok = _is_tty() if is_tty is None else bool(is_tty)
    frontends = discover_tui_frontends(workspace_root=workspace_root, registry_dir=registry_dir)
    by_id = {f.id.lower(): f for f in frontends}

    def _mode_ok(desc: TuiFrontendDescriptor) -> bool:
        if mode in ("fullscreen", "inline"):
            return mode in desc.modes
        return True

    if pref == "python":
        py_fs = by_id.get("python-fullscreen")
        py_in = by_id.get("python-inline")
        if mode != "inline" and tty_ok and py_fs is not None and py_fs.available:
            return py_fs
        if py_in is not None and py_in.available:
            return py_in
        if py_fs is not None and py_fs.available:
            return py_fs
        raise RuntimeError("No Python TUI frontend available")

    if pref == "native":
        native_avail = [
            f for f in frontends if f.runtime == "native" and f.available and _mode_ok(f)
        ]
        if native_avail:
            return native_avail[0]
        native_all = [f for f in frontends if f.runtime == "native"]
        if native_all:
            reasons = "; ".join(
                f"{f.id}: {f.unavailable_reason or 'mode unsupported'}" for f in native_all
            )
            raise RuntimeError(
                f"No available native TUI frontend for mode={mode!r} ({reasons}). "
                "Build with `python plugins/tui-native-cpp/build.py` or omit `--tui-frontend native`."
            )
        raise RuntimeError(
            "No native TUI frontend plugin found. Install or enable a native TUI plugin "
            "(e.g. plugins/tui-native-cpp) and build it with `python plugins/tui-native-cpp/build.py`."
        )

    if pref == "auto":
        candidates: list[TuiFrontendDescriptor] = []
        for f in frontends:
            if not f.available or not _mode_ok(f):
                continue
            if f.id == "python-fullscreen" and mode == "auto" and not tty_ok:
                continue
            candidates.append(f)
        if candidates:
            return candidates[0]
        # Ultimate fallback to python-inline if present
        py_in = by_id.get("python-inline")
        if py_in is not None and py_in.available:
            return py_in
        raise RuntimeError(f"No available TUI frontend found for mode={mode!r}")

    # Explicit frontend ID
    match = by_id.get(pref)
    if match is None:
        known = ", ".join(f.id for f in frontends)
        raise RuntimeError(f"Unknown TUI frontend {pref!r}. Available: {known}")
    if not match.available:
        raise RuntimeError(
            f"TUI frontend {match.id!r} is unavailable: {match.unavailable_reason or 'not ready'}"
        )
    if not _mode_ok(match):
        raise RuntimeError(
            f"TUI frontend {match.id!r} does not support mode {mode!r} "
            f"(supported: {', '.join(match.modes)})"
        )
    return match


def probe_native_tui(desc: TuiFrontendDescriptor, *, timeout: float = 5.0) -> dict[str, Any] | None:
    """Invoke ``<exe> --probe`` on a native TUI frontend and parse its JSON response."""
    if desc.runtime != "native" or not desc.available or not desc.command:
        return None
    # Default stdin=DEVNULL so pytest capture / GUI parents without a valid stdin
    # handle never fail with WinError 6 on Windows.
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run([desc.command[0], "--probe"], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    if not raw:
        return None
    first_line = raw.splitlines()[0].strip()
    try:
        parsed = json.loads(first_line)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _build_native_env(ctx: TuiLaunchContext) -> dict[str, str]:
    env = dict(os.environ)
    server_argv = ctx.server_argv or [
        sys.executable,
        "-m",
        "tobi_harness.app_server",
        "--stdio",
    ]
    env["TOBI_SERVER_ARGV"] = json.dumps(server_argv)
    # Preserve PYTHONPATH if already set; otherwise include any repo packages/*/src
    # currently on sys.path so editable checkouts spawn tobi_harness.app_server cleanly.
    if not env.get("PYTHONPATH"):
        pkg_paths = [
            p
            for p in sys.path
            if isinstance(p, str)
            and p
            and (
                Path(p, "tobi_harness").is_dir()
                or Path(p, "tobi_core").is_dir()
                or Path(p, "tobi_cli").is_dir()
            )
        ]
        if pkg_paths:
            env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(pkg_paths))
    return env


def launch_native_tui(desc: TuiFrontendDescriptor, ctx: TuiLaunchContext) -> int:
    """Spawn a native TUI frontend binary directly with inherited terminal stdio."""
    if desc.runtime != "native" or not desc.available or not desc.command:
        raise RuntimeError(
            f"Cannot launch TUI frontend {desc.id!r}: {desc.unavailable_reason or 'unavailable'}"
        )

    argv = list(desc.command)
    argv.extend(["--workspace", str(ctx.workspace_root or ".")])
    if ctx.mode in ("fullscreen", "inline", "auto"):
        argv.extend(["--mode", ctx.mode])
    if ctx.thread_id:
        argv.extend(["--thread", ctx.thread_id])
    if ctx.continue_session:
        argv.append("--continue")
    if ctx.since_seq is not None:
        argv.extend(["--since-seq", str(ctx.since_seq)])
    if ctx.prompt is not None:
        argv.extend(["--prompt", ctx.prompt])
    if ctx.extra_args:
        argv.extend(ctx.extra_args)

    env = _build_native_env(ctx)
    proc = subprocess.run(argv, env=env, check=False)
    return int(proc.returncode)


__all__ = [
    "TuiFrontendDescriptor",
    "TuiLaunchContext",
    "discover_tui_frontends",
    "launch_native_tui",
    "probe_native_tui",
    "resolve_tui_frontend",
]
