"""Tier-3 trusted base builds, safe GC, and package management for ``sandbox-oci``.

Implements the OCI-independent orchestration behind ``docs/ENVIRONMENT.md``
§2–§3:

* deterministic ``tobi-env/<workspace_slug>:<env_hash>`` image references and
  ``tobi.managed=true`` / ``tobi.workspace_id`` / ``tobi.env_hash`` labels;
* SHA-256 trust re-verification before any build executes repository config;
* generated Dockerfiles that keep tier-3 dependencies outside the source tree
  (``${TOBI_PERSISTENT_ROOT}/tobi-deps``) and never bake runtime-only ``vars``;
* conservative GC that only removes labeled, workspace-scoped managed images
  beyond ``keep_previous_bases`` and never touches unmanaged resources.

Every OCI CLI invocation is routed through :class:`OciCliExecutor`, which
delegates argv/env hardening to :mod:`tobi_harness.sandbox.oci_runtime` and
process spawning to :mod:`tobi_harness.sandbox.subproc`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from . import env as env_mod
from . import oci_runtime, subproc

DEFAULT_PERSISTENT_ROOT = "/data"
MANAGED_LABEL = "tobi.managed"
WORKSPACE_LABEL = "tobi.workspace_id"
ENV_HASH_LABEL = "tobi.env_hash"
ROLE_LABEL = "tobi.role"
SESSION_LABEL = "tobi.session_id"
TIER2_LABEL = "tobi.tier2"
RELAY_LABEL = "tobi.relay_id"

ENV_IMAGE_REPO_PREFIX = "tobi-env"
SNAPSHOT_IMAGE_REPO_PREFIX = "tobi-snapshot"
TIER2_VOLUME_PREFIX = "tobi-tier2"
RELAY_VOLUME_PREFIX = "tobi-relay"

DEFAULT_BUILD_TIMEOUT_S = 1800.0
DEFAULT_GC_TIMEOUT_S = 60.0
DEFAULT_HELPER_TIMEOUT_S = 300.0
DEFAULT_MUTATE_TIMEOUT_S = 900.0

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_.-]+")
_HASH_RE = re.compile(r"^[0-9a-f]{6,64}$")
_ARTIFACT_IGNORE_PARTS = frozenset(
    {
        ".git",
        ".tobi",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        ".venv",
        "venv",
    }
)
_SECRET_DIR_NAMES = frozenset({".git", ".tobi", ".ssh", ".aws", ".gnupg", ".kube", ".docker"})
_SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.ppk",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".git-credentials",
    ".htpasswd",
    "credentials.json",
    "service-account*.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
)
_PATH_FLAGS = frozenset(
    {
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "-f",
        "--file",
        "--manifest-path",
        "--project",
        "--directory",
        "-C",
    }
)
_EDU_PATH_FLAGS = frozenset({"-e", "--editable"})
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_BUILDKIT_ENGINES = frozenset({oci_runtime.ENGINE_DOCKER, oci_runtime.ENGINE_PODMAN})


class OciBuildError(RuntimeError):
    """A tier-3 build/GC operation failed with diagnosable logs."""


def _now_utc() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def sanitize_name(raw: str, *, prefix: str = "tobi", max_len: int = 63) -> str:
    """Return a Docker/podman/Apple-container safe resource name."""
    cleaned = _SAFE_NAME_RE.sub("-", str(raw or "")).strip("-.")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"{prefix}-{cleaned or 'sbx'}"
    return cleaned[:max_len].strip("-.") or prefix


def workspace_slug(workspace_root: str | os.PathLike[str]) -> str:
    """Stable, collision-resistant workspace identifier used in labels/names."""
    raw = str(Path(workspace_root).expanduser())
    try:
        resolved = str(Path(raw).resolve())
    except OSError:
        resolved = raw
    digest = hashlib.sha256(resolved.encode("utf-8", errors="surrogatepass")).hexdigest()[:10]
    stem = sanitize_name(Path(resolved).name or "workspace", prefix="ws", max_len=30)
    return f"{stem}-{digest}"


def normalize_env_hash(env_hash: str) -> str:
    """Validate the abbreviated ``env_hash`` tag used in image references."""
    value = str(env_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(value):
        raise OciBuildError(f"Invalid env_hash: {env_hash!r}")
    return value


def env_image_repo(workspace_root: str | os.PathLike[str]) -> str:
    return f"{ENV_IMAGE_REPO_PREFIX}/{workspace_slug(workspace_root)}"


def env_image_ref(workspace_root: str | os.PathLike[str], env_hash: str) -> str:
    return f"{env_image_repo(workspace_root)}:{normalize_env_hash(env_hash)}"


def snapshot_image_ref(workspace_root: str | os.PathLike[str], snapshot_id: str) -> str:
    safe_id = sanitize_name(snapshot_id, prefix="snap", max_len=48)
    return f"{SNAPSHOT_IMAGE_REPO_PREFIX}/{workspace_slug(workspace_root)}:{safe_id}"


def tier2_volume_name(
    workspace_root: str | os.PathLike[str],
    artifact_path: str,
    *,
    scope_id: str | None = None,
) -> str:
    """Named volume backing one tier-2 artifact path (never host-synced)."""
    rel = str(artifact_path or "").strip().replace("\\", "/").strip("/")
    digest = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:10]
    label = sanitize_name(
        Path(rel).name or rel.replace("/", "-") or "artifacts",
        prefix="t2",
        max_len=24,
    )
    if scope_id:
        scope = sanitize_name(scope_id, prefix="scope", max_len=24)
        owner = f"{workspace_slug(workspace_root)}-{scope}"
    else:
        owner = workspace_slug(workspace_root)
    return sanitize_name(
        f"{TIER2_VOLUME_PREFIX}-{owner}-{label}-{digest}", prefix="tobi", max_len=63
    )


def relay_volume_name(relay_id: str) -> str:
    safe_id = sanitize_name(relay_id, prefix="relay", max_len=40)
    return f"{RELAY_VOLUME_PREFIX}-{safe_id}"


def new_relay_id() -> str:
    return "relay-" + os.urandom(8).hex()


def new_snapshot_id() -> str:
    return "snap-" + os.urandom(6).hex()


def new_instance_id() -> str:
    return "oci-" + os.urandom(6).hex()


@dataclass(frozen=True)
class OciCommandResult:
    """Minimal ``CompletedProcess``-compatible result used by fake executors."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


class OciCliExecutor:
    """Run OCI CLI subcommands with runtime-hardened argv and environment."""

    def __init__(self, runtime: oci_runtime.OciRuntime) -> None:
        self.runtime = runtime

    def bind(self, runtime: oci_runtime.OciRuntime) -> OciCliExecutor:
        return OciCliExecutor(runtime)

    def run(
        self,
        args: Sequence[str],
        *,
        timeout: float = DEFAULT_GC_TIMEOUT_S,
        extra_env: Mapping[str, str] | None = None,
        cwd: str | None = None,
    ) -> Any:
        """Execute one validated OCI CLI subcommand via ``subproc.run_sync``."""
        argv = oci_runtime.build_cli_argv(self.runtime, list(args))
        env = oci_runtime.build_cli_env(
            self.runtime,
            extra=dict(extra_env) if extra_env else None,
        )
        return subproc.run_sync(
            argv,
            cwd=cwd,
            env=env,
            timeout=max(0.1, float(timeout)),
        )


def _resolve_runtime(
    config: Mapping[str, Any] | None = None,
    *,
    runtime: oci_runtime.OciRuntime | None = None,
    **detect_kwargs: Any,
) -> oci_runtime.OciRuntime:
    if runtime is not None:
        return runtime
    merged = dict(config or {})
    merged.pop("build_secrets", None)
    merged.pop("persistent_root", None)
    return oci_runtime.detect_oci_runtime(merged, **detect_kwargs)


def runtime_info(
    config: Mapping[str, Any] | None = None,
    *,
    runtime: oci_runtime.OciRuntime | None = None,
    **detect_kwargs: Any,
) -> dict[str, Any]:
    """Return an honest runtime probe dict (never raises on unavailability)."""
    try:
        rt = _resolve_runtime(config, runtime=runtime, **detect_kwargs)
        return rt.to_dict()
    except oci_runtime.OciConfigError as exc:
        return {
            "available": False,
            "engine": None,
            "version": None,
            "reason": str(exc),
            "tried": [],
        }


def require_runtime(
    config: Mapping[str, Any] | None = None,
    *,
    runtime: oci_runtime.OciRuntime | None = None,
    **detect_kwargs: Any,
) -> oci_runtime.OciRuntime:
    rt = _resolve_runtime(config, runtime=runtime, **detect_kwargs)
    if not rt.available:
        raise oci_runtime.OciRuntimeUnavailableError(
            rt.reason or "No usable OCI runtime available",
            runtime=rt,
        )
    return rt


def executor_for(
    config: Mapping[str, Any] | None = None,
    *,
    runtime: oci_runtime.OciRuntime | None = None,
    executor: Any | None = None,
) -> Any:
    if executor is not None:
        return executor
    return OciCliExecutor(require_runtime(config, runtime=runtime))


def _get_labels(image_inspect: Mapping[str, Any]) -> dict[str, str]:
    config = image_inspect.get("Config")
    labels = config.get("Labels") if isinstance(config, Mapping) else None
    if not isinstance(labels, Mapping):
        labels = image_inspect.get("Labels")
    if not isinstance(labels, Mapping):
        return {}
    return {str(k): str(v) for k, v in labels.items()}


def _parse_json_output(text: str) -> Any:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if len(lines) == 1:
        try:
            return json.loads(lines[0])
        except json.JSONDecodeError:
            return None
    out: list[Any] = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            return None
    return out


def inspect_image(
    executor: Any, ref: str, *, timeout: float = DEFAULT_GC_TIMEOUT_S
) -> dict[str, Any] | None:
    """Inspect an image; returns ``None`` when absent or inspection fails."""
    try:
        proc = executor.run(
            ["image", "inspect", "--format", "{{json .}}", ref],
            timeout=timeout,
        )
    except Exception:  # noqa: BLE001
        return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    parsed = _parse_json_output(getattr(proc, "stdout", "") or "")
    if isinstance(parsed, list):
        parsed = parsed[0] if parsed else None
    if not isinstance(parsed, Mapping):
        parsed = {}
    labels = _get_labels(parsed)
    created = parsed.get("Created")
    return {
        "ref": ref,
        "id": parsed.get("Id") or parsed.get("ID"),
        "labels": labels,
        "created": str(created or ""),
    }


def image_exists(executor: Any, ref: str, *, timeout: float = DEFAULT_GC_TIMEOUT_S) -> bool:
    return inspect_image(executor, ref, timeout=timeout) is not None


def _is_managed_image(
    info: Mapping[str, Any],
    *,
    workspace: str | None = None,
    env_hash: str | None = None,
) -> bool:
    labels = info.get("labels") or {}
    if str(labels.get(MANAGED_LABEL, "")).lower() != "true":
        return False
    if workspace is not None and labels.get(WORKSPACE_LABEL) != workspace:
        return False
    if env_hash is not None and labels.get(ENV_HASH_LABEL) != env_hash:
        return False
    return True


def list_managed_images(
    executor: Any,
    *,
    workspace: str | None = None,
    timeout: float = DEFAULT_GC_TIMEOUT_S,
) -> list[dict[str, Any]]:
    """List images carrying ``tobi.managed=true`` (never unmanaged images)."""
    try:
        proc = executor.run(
            [
                "image",
                "ls",
                "--filter",
                f"label={MANAGED_LABEL}=true",
                "--format",
                "{{.Repository}}:{{.Tag}}",
            ],
            timeout=timeout,
        )
    except Exception:  # noqa: BLE001
        return []
    if getattr(proc, "returncode", 1) != 0:
        return []
    refs: list[str] = []
    for line in (getattr(proc, "stdout", "") or "").splitlines():
        ref = line.strip()
        if not ref or "<none>" in ref or ref.endswith(":<none>"):
            continue
        if ref not in refs:
            refs.append(ref)
    out: list[dict[str, Any]] = []
    for ref in refs:
        info = inspect_image(executor, ref, timeout=timeout)
        if info is None:
            continue
        if not _is_managed_image(info, workspace=workspace):
            continue
        out.append(info)
    return out


def resolve_trusted_contract(
    workspace_root: str | os.PathLike[str],
    *,
    env_hash: str | None = None,
    trust_store: Any | None = None,
    db_path: str | os.PathLike[str] | None = None,
) -> tuple[env_mod.EnvConfig, bytes, str, str]:
    """Re-load ``.tobi/env.yaml`` from disk and verify its pinned SHA-256.

    Returns ``(config, raw_bytes, file_sha256, computed_env_hash)``. Raises
    ``EnvUntrustedError`` when trust is missing or the file changed, and
    ``EnvContractError`` when the supplied ``env_hash`` does not match disk.
    """
    loaded = env_mod.load_env_config(workspace_root)
    if loaded is None:
        raise env_mod.EnvUntrustedError(
            f"Missing env contract: {env_mod.ENV_REL_PATH}",
            {"path": env_mod.ENV_REL_PATH},
        )
    config, raw, file_sha = loaded
    owns_store = trust_store is None
    store = trust_store or env_mod.EnvTrustStore(db_path)
    try:
        record = store.get_trust(workspace_root)
    finally:
        if owns_store:
            store.close()
    recorded = ""
    if isinstance(record, Mapping):
        recorded = str(record.get("trusted_sha256") or record.get("sha256") or "")
    if not recorded or recorded.lower() != file_sha.lower():
        raise env_mod.EnvUntrustedError(
            "env.yaml SHA-256 does not match its trusted pin",
            {
                "path": env_mod.ENV_REL_PATH,
                "sha256": file_sha,
                "recorded_sha256": recorded or None,
            },
        )
    computed = env_mod.compute_env_hash(config, workspace_root)
    if env_hash and normalize_env_hash(env_hash) != computed:
        raise env_mod.EnvContractError(
            "env_hash does not match current env.yaml and lockfiles",
            {"env_hash": env_hash, "computed_env_hash": computed},
        )
    return config, raw, file_sha, computed


def load_optional_contract(
    workspace_root: str | os.PathLike[str],
    *,
    trust_store: Any | None = None,
    db_path: str | os.PathLike[str] | None = None,
) -> tuple[env_mod.EnvConfig, str] | None:
    """Return ``(config, env_hash)`` only when env.yaml exists and is trusted."""
    try:
        loaded = env_mod.load_env_config(workspace_root)
    except env_mod.EnvContractError:
        return None
    if loaded is None:
        return None
    owns_store = trust_store is None
    store = trust_store or env_mod.EnvTrustStore(db_path)
    try:
        record = store.get_trust(workspace_root)
    except Exception:  # noqa: BLE001
        record = None
    finally:
        if owns_store:
            store.close()
    if not isinstance(record, Mapping):
        return None
    recorded = str(record.get("trusted_sha256") or record.get("sha256") or "")
    _config, _raw, file_sha = loaded
    if not recorded or recorded.lower() != file_sha.lower():
        return None
    try:
        env_hash = env_mod.compute_env_hash(loaded[0], workspace_root)
    except env_mod.EnvContractError:
        return None
    return loaded[0], env_hash


def resolve_deps_dir(
    config: env_mod.EnvConfig,
    persistent_root: str = DEFAULT_PERSISTENT_ROOT,
) -> str:
    """Resolve ``deps_dir`` using the runtime-reported persistent root."""
    return env_mod.resolve_deps_dir(config, persistent_root=persistent_root)


def _is_secret_file_name(name: str) -> bool:
    lower = str(name or "").lower()
    return any(fnmatch(lower, pat.lower()) for pat in _SECRET_FILE_PATTERNS)


def _should_skip_context_name(name: str, artifact_roots: set[str]) -> bool:
    if not name or name in {".", ".."}:
        return True
    if name in _ARTIFACT_IGNORE_PARTS or name in _SECRET_DIR_NAMES or name in artifact_roots:
        return True
    return _is_secret_file_name(name)


def _normalize_build_rel(raw: str, *, allow_root: bool = False) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().strip("\"'").replace("\\", "/")
    if not text or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        return None
    if "$" in text or "://" in text or text.startswith("git+"):
        return None
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return None
    if any(tok in {"&&", "||", ";", "|"} for tok in (text,)):
        return None
    if "[" in text and "]" in text:
        text = text.split("[", 1)[0]
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    if not parts:
        return "." if allow_root else None
    return "/".join(parts)


def _resolve_workspace_input(ws: Path, rel: str) -> Path | None:
    norm = _normalize_build_rel(rel, allow_root=True)
    if norm is None:
        return None
    try:
        target = (ws / norm).resolve()
    except OSError:
        return None
    if target != ws and ws not in target.parents:
        return None
    if not target.exists():
        return None
    return target


def _command_tokens(run: str) -> list[str]:
    try:
        return shlex.split(str(run or ""), comments=False, posix=True)
    except ValueError:
        return str(run or "").split()


def _program_needs_workspace(program: str, args: list[str]) -> bool:
    if program == "uv":
        return any(a in {"pip", "sync", "build", "lock", "run"} for a in args)
    if program in {"pip", "pip3", "python", "python3"}:
        return any(a in {"install", "wheel", "build"} for a in args)
    if program in {"poetry", "pdm", "hatch", "flit"}:
        return any(a in {"install", "sync", "build", "lock"} for a in args)
    if program in {"npm", "pnpm", "yarn", "bun"}:
        return any(
            a in {"ci", "install", "i", "add", "update", "build", "run", "exec"} for a in args
        )
    if program == "cargo":
        return any(a in {"build", "fetch", "install", "check", "test", "metadata"} for a in args)
    if program in {"make", "cmake", "meson", "gradle", "gradlew", "mvn", "go", "rustc", "just"}:
        return True
    return False


def _whole_tree_needed(program: str, args: list[str], paths: set[str]) -> bool:
    if "." in paths:
        return True
    if program in {"make", "cmake", "meson", "gradle", "gradlew", "mvn", "go", "rustc", "just"}:
        return True
    if program == "uv" and any(a in {"sync", "build", "run"} for a in args):
        return True
    if program == "cargo" and any(a in {"build", "check", "test", "install"} for a in args):
        return True
    if program in {"poetry", "pdm", "hatch", "flit"} and any(
        a in {"install", "build"} for a in args
    ):
        return True
    return False


def _manifests_for_programs(ws: Path, programs: set[str]) -> set[str]:
    names: set[str] = set()
    if programs & {"uv", "pip", "pip3", "python", "python3", "poetry", "pdm", "hatch", "flit"}:
        names.update({"pyproject.toml", "setup.py", "setup.cfg"})
    if programs & {"npm", "pnpm", "yarn", "bun"}:
        names.update(
            {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock"}
        )
    if programs & {"cargo"}:
        names.update({"Cargo.toml", "Cargo.lock"})
    if programs & {"make", "just"}:
        names.update({"Makefile", "makefile", "justfile"})
    out: set[str] = set()
    for name in names:
        if _resolve_workspace_input(ws, name) is not None:
            out.add(name)
    if programs & {"uv", "pip", "pip3", "python", "python3", "poetry", "pdm", "hatch", "flit"}:
        for pat in ("requirements*.txt",):
            try:
                for match in sorted(ws.glob(pat)):
                    if match.is_file() and not match.is_symlink():
                        out.add(match.relative_to(ws).as_posix())
            except OSError:
                pass
    return out


def _analyze_step(run: str, ws: Path | None) -> tuple[set[str], bool, set[str]]:
    """Extract referenced workspace inputs and whether a setup step needs source."""
    tokens = _command_tokens(run)
    paths: set[str] = set()
    programs: set[str] = set()
    uses = False

    def record(raw: str) -> bool:
        cand = str(raw or "").strip().strip("\"'")
        if not cand or cand.startswith("-"):
            return False
        if cand in {"&&", "||", ";", "|", ">", "<"}:
            return False
        if any(op in cand for op in ("&&", "||", ";", "|")):
            return False
        if "$" in cand or "\x00" in cand or "://" in cand or cand.startswith("git+"):
            return False
        base = cand.split("[", 1)[0] if "[" in cand and "]" in cand else cand
        if any(ch in base for ch in "*?"):
            norm_pat = _normalize_build_rel(base, allow_root=False)
            if norm_pat is None or ws is None:
                return False
            try:
                matches = sorted(ws.glob(norm_pat))[:200]
            except (OSError, ValueError):
                return False
            added = False
            for match in matches:
                try:
                    rel = match.resolve().relative_to(ws).as_posix()
                except (OSError, ValueError):
                    continue
                if not match.is_symlink() and match.exists():
                    paths.add(rel)
                    added = True
            return added
        norm = _normalize_build_rel(base, allow_root=True)
        if norm is None:
            return False
        if ws is not None:
            if _resolve_workspace_input(ws, norm) is None:
                return False
        elif not (
            norm == "."
            or "/" in base
            or base
            in {
                "pyproject.toml",
                "setup.py",
                "setup.cfg",
                "package.json",
                "package-lock.json",
                "pnpm-lock.yaml",
                "Cargo.toml",
                "Cargo.lock",
                "requirements.txt",
                "uv.lock",
                "Makefile",
            }
        ):
            return False
        paths.add(norm)
        return True

    start = 0
    while start < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[start]):
        start += 1
    if start >= len(tokens):
        return paths, False, programs
    program = Path(tokens[start].replace("\\", "/")).name.lower()
    programs.add(program)
    args = [t.lower() for t in tokens[start + 1 :]]
    if program in {"sh", "bash", "zsh"}:
        if "-c" in tokens[start:]:
            idx = tokens.index("-c", start)
            if idx + 1 < len(tokens):
                sub_paths, sub_uses, sub_programs = _analyze_step(tokens[idx + 1], ws)
                paths.update(sub_paths)
                uses = uses or sub_uses
                programs.update(sub_programs)
    skip_next = False
    for i in range(start + 1, len(tokens)):
        if skip_next:
            skip_next = False
            continue
        tok = tokens[i]
        if tok in _EDU_PATH_FLAGS or tok in _PATH_FLAGS:
            if i + 1 < len(tokens):
                if record(tokens[i + 1]):
                    uses = True
                skip_next = True
            continue
        if tok.startswith("--") and "=" in tok:
            flag, value = tok.split("=", 1)
            if flag in _PATH_FLAGS:
                if record(value):
                    uses = True
            continue
        if tok.startswith("-") or tok in {"&&", "||", ";", "|", ">", "<"}:
            continue
        if record(tok):
            uses = True
    if not uses and _program_needs_workspace(program, args):
        uses = True
    return paths, uses, programs


def _step_uses_workspace(run: str) -> bool:
    """Pure text heuristic used when rendering a Dockerfile standalone."""
    return _analyze_step(run, None)[1]


def collect_build_inputs(
    workspace_root: str | os.PathLike[str],
    config: env_mod.EnvConfig,
) -> list[str]:
    """Select only the workspace inputs required by declared setup steps."""
    ws = Path(workspace_root).expanduser().resolve()
    if config.dockerfile:
        return ["."]
    selected: set[str] = set()
    any_uses = False
    for step in config.setup:
        paths, uses, programs = _analyze_step(step.run, ws)
        if not uses:
            continue
        any_uses = True
        selected.update(paths)
        tokens = _command_tokens(step.run)
        args = [t.lower() for t in tokens[1:]]
        program = Path(tokens[0].replace("\\", "/")).name.lower() if tokens else ""
        if _whole_tree_needed(program, args, paths):
            selected.add(".")
        else:
            manifests = _manifests_for_programs(ws, programs)
            selected.update(manifests)
            if not paths and not manifests:
                selected.add(".")
    if not any_uses:
        return []
    if "." in selected:
        return ["."]
    for rel in config.lockfiles:
        norm = _normalize_build_rel(str(rel), allow_root=False)
        if norm and _resolve_workspace_input(ws, norm) is not None:
            selected.add(norm)
    return sorted(selected)


def _link_or_copy(src: Path, dest: Path) -> None:
    """Stage ``src`` at ``dest`` via hard link, falling back to a copy.

    Idempotent: re-staging the same file (e.g. an explicit ``dockerfile``
    that also appears in the selected build inputs) is a no-op instead of
    crashing on the already-created link.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dest.samefile(src):
            return
    except OSError:
        pass
    try:
        os.link(src, dest)
        return
    except OSError:
        pass
    try:
        shutil.copy2(src, dest)
    except shutil.SameFileError:
        return


def _stage_tree(
    ctx: Path,
    src_dir: Path,
    rel_dir: Path,
    artifact_roots: set[str],
) -> None:
    try:
        entries = sorted(os.scandir(src_dir), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if _should_skip_context_name(name, artifact_roots):
            continue
        if entry.is_symlink():
            # Never follow symlinks into host state/secrets during staging.
            continue
        src_path = Path(entry.path)
        rel_path = rel_dir / name
        try:
            if entry.is_dir(follow_symlinks=False):
                _stage_tree(ctx, src_path, rel_path, artifact_roots)
            elif entry.is_file(follow_symlinks=False):
                _link_or_copy(src_path, ctx / rel_path)
        except OSError:
            continue


def _stage_explicit_file(ws: Path, ctx: Path, rel: str) -> Path | None:
    norm = _normalize_build_rel(rel, allow_root=False)
    if norm is None:
        return None
    src = _resolve_workspace_input(ws, norm)
    if src is None or not src.is_file() or src.is_symlink():
        return None
    dest = ctx / norm
    _link_or_copy(src, dest)
    return dest


def _step_references_secret(run: str, secret_id: str) -> bool:
    pattern = (
        r"\$(?:\{" + re.escape(secret_id) + r"\}|" + re.escape(secret_id) + r"(?![A-Za-z0-9_]))"
    )
    return re.search(pattern, str(run or "")) is not None


def render_generated_dockerfile(
    config: env_mod.EnvConfig,
    *,
    persistent_root: str = DEFAULT_PERSISTENT_ROOT,
    bind_steps: set[int] | None = None,
    secret_ids: Sequence[str] = (),
) -> str:
    """Render a BuildKit Dockerfile that never bakes source or secrets.

    Workspace inputs are exposed only through read-only ``RUN --mount=type=bind``
    mounts for setup steps that need them; build secrets are consumed through
    ephemeral ``RUN --mount=type=secret`` mounts. ``COPY . /workspace`` is never
    emitted.
    """
    deps_dir = resolve_deps_dir(config, persistent_root)
    provided_secrets = []
    for raw_id in secret_ids:
        sid = str(raw_id or "").strip()
        if not sid or not re.fullmatch(r"[A-Za-z0-9_.-]+", sid):
            raise OciBuildError(f"Invalid build secret id: {raw_id!r}")
        if sid not in provided_secrets:
            provided_secrets.append(sid)
    lines: list[str] = [
        "# syntax=docker/dockerfile:1",
        "# Generated by tobi sandbox-oci (tier-3 base). Do not edit.",
        "# Workspace source is mounted read-only during RUN and never copied into a layer.",
        f"FROM {config.base}",
        f"ARG TOBI_PERSISTENT_ROOT={persistent_root}",
        f"ARG TOBI_DEPS_DIR={deps_dir}",
        "ENV TOBI_PERSISTENT_ROOT=${TOBI_PERSISTENT_ROOT} \\",
        "    TOBI_DEPS_DIR=${TOBI_DEPS_DIR}",
        'RUN ["/bin/sh", "-c", "mkdir -p \\"$TOBI_DEPS_DIR\\""]',
        "WORKDIR /workspace",
    ]
    for idx, step in enumerate(config.setup):
        cmd = env_mod.expand_env_value(
            step.run,
            persistent_root=persistent_root,
            deps_dir=deps_dir,
        )
        bind = idx in bind_steps if bind_steps is not None else _step_uses_workspace(step.run)
        flags: list[str] = []
        if bind:
            flags.append("--mount=type=bind,source=.,target=/workspace")
        for sid in provided_secrets:
            if not bind and not _step_references_secret(step.run, sid):
                continue
            if _ENV_NAME_RE.fullmatch(sid):
                flags.append(f"--mount=type=secret,id={sid},env={sid}")
            else:
                flags.append(f"--mount=type=secret,id={sid}")
        prefix = "RUN" + (" " + " ".join(flags) if flags else "")
        lines.append(f"{prefix} {json.dumps(['/bin/sh', '-c', cmd])}")
    return "\n".join(lines) + "\n"


def prepare_build_context(
    workspace_root: str | os.PathLike[str],
    config: env_mod.EnvConfig,
    *,
    build_root: Path | None = None,
    inputs: Sequence[str] | None = None,
    dockerfile_text: str | None = None,
) -> tuple[Path, Path]:
    """Stage a minimal filtered build context (hardlinks, no full-repo copy)."""
    ws = Path(workspace_root).expanduser().resolve()
    dir_arg = str(build_root) if build_root else None
    base_tmp = Path(tempfile.mkdtemp(prefix="tobi-oci-build-", dir=dir_arg))
    ctx = base_tmp / "ctx"
    ctx.mkdir(parents=True, exist_ok=True)
    artifact_roots = {str(a).replace("\\", "/").strip("/").split("/")[0] for a in config.artifacts}
    selected = list(inputs) if inputs is not None else collect_build_inputs(ws, config)
    for rel in selected:
        norm = _normalize_build_rel(rel, allow_root=True)
        if norm is None:
            continue
        src = _resolve_workspace_input(ws, norm)
        if src is None or src.is_symlink():
            continue
        if src.is_dir():
            _stage_tree(ctx, src, Path(".") if norm == "." else Path(norm), artifact_roots)
        elif src.is_file():
            if _should_skip_context_name(src.name, artifact_roots):
                continue
            _link_or_copy(src, ctx / norm)
    if config.dockerfile:
        src_rel = (
            env_mod.validate_workspace_relpath(ws, config.dockerfile, field="dockerfile")
            .relative_to(ws)
            .as_posix()
        )
        dest = _stage_explicit_file(ws, ctx, src_rel)
        if dest is None:
            raise OciBuildError(f"Invalid dockerfile path: {config.dockerfile!r}")
        return base_tmp, dest
    dockerfile = base_tmp / "Dockerfile.tobi"
    dockerfile.write_text(
        dockerfile_text if dockerfile_text is not None else render_generated_dockerfile(config),
        encoding="utf-8",
    )
    return base_tmp, dockerfile


def _redact_values(text: str, secrets: Iterable[str]) -> str:
    out = text
    for value in secrets:
        if value:
            out = out.replace(value, "<redacted>")
    return out


def _format_build_logs(stdout: str, stderr: str, secrets: Iterable[str]) -> str:
    parts = [p for p in (stdout or "", stderr or "") if p.strip()]
    return _redact_values("\n".join(parts).rstrip("\n"), secrets)


def _secret_args(
    config: env_mod.EnvConfig,
    build_secrets: Mapping[str, str] | None,
) -> tuple[list[str], dict[str, str], list[str]]:
    declared = list(config.secrets.build or [])
    if not declared or not build_secrets:
        return [], {}, []
    values: dict[str, str] = {}
    args: list[str] = []
    for key in declared:
        if key not in build_secrets:
            continue
        value = str(build_secrets[key])
        if not value:
            continue
        values[key] = value
        args.extend(["--secret", f"id={key},env={key}"])
    return args, values, list(values.values())


def _looks_like_buildkit_missing(text: str) -> bool:
    lower = str(text or "").lower()
    if "requires buildkit" in lower or "mount option requires" in lower:
        return True
    if "buildkit" in lower and ("--mount" in lower or "mount" in lower or "not enabled" in lower):
        return True
    if "unknown flag" in lower and ("--mount" in lower or "--secret" in lower):
        return True
    if "mount" in lower and any(
        phrase in lower
        for phrase in ("not supported", "unsupported", "unknown mount", "invalid mount")
    ):
        return True
    return False


def build_env_base(
    executor: Any,
    workspace_root: str | os.PathLike[str],
    config: env_mod.EnvConfig,
    env_hash: str,
    *,
    force: bool = False,
    persistent_root: str = DEFAULT_PERSISTENT_ROOT,
    build_secrets: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_BUILD_TIMEOUT_S,
    on_log: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Build the tier-3 base image for ``env_hash`` unless cached."""
    ws = str(Path(workspace_root).expanduser().resolve())
    try:
        digest = normalize_env_hash(env_hash)
    except OciBuildError as exc:
        return {"ok": False, "error": str(exc), "logs": "", "env_hash": env_hash, "image_ref": None}
    ref = env_image_ref(ws, digest)
    slug = workspace_slug(ws)
    logs: list[str] = []

    def emit(line: str) -> None:
        text = str(line)
        logs.append(text)
        if on_log is not None:
            on_log(text)

    if not force:
        existing = inspect_image(executor, ref)
        if existing is not None and _is_managed_image(existing, workspace=slug, env_hash=digest):
            emit(f"Using cached tier-3 base {ref}")
            return {
                "ok": True,
                "image_ref": ref,
                "env_hash": digest,
                "logs": "\n".join(logs),
                "cached": True,
                "runtime": getattr(getattr(executor, "runtime", None), "engine", None),
            }

    extra_args, env_values, secret_values = _secret_args(config, build_secrets)
    secret_ids = list(env_values.keys())
    ws_path = Path(ws)
    selected_inputs = collect_build_inputs(ws_path, config)
    bind_steps: set[int] = set()
    if selected_inputs and not config.dockerfile:
        for idx, step in enumerate(config.setup):
            _paths, uses, _programs = _analyze_step(step.run, ws_path)
            if uses:
                bind_steps.add(idx)
    runtime = getattr(executor, "runtime", None)
    engine = getattr(runtime, "engine", None)
    needs_buildkit = bool(bind_steps) or bool(secret_ids)
    if needs_buildkit and engine not in _BUILDKIT_ENGINES:
        msg = (
            "BuildKit RUN --mount/secret is not supported by OCI engine "
            f"{engine!r}; refusing to bake source or secrets into the image"
        )
        emit(msg)
        return {
            "ok": False,
            "error": msg,
            "env_hash": digest,
            "image_ref": None,
            "logs": "\n".join(logs),
            "runtime": engine,
        }
    dockerfile_text = (
        render_generated_dockerfile(
            config,
            persistent_root=persistent_root,
            bind_steps=bind_steps,
            secret_ids=secret_ids,
        )
        if not config.dockerfile
        else None
    )
    tmp_root: Path | None = None
    try:
        tmp_root, dockerfile = prepare_build_context(
            ws,
            config,
            inputs=selected_inputs,
            dockerfile_text=dockerfile_text,
        )
        emit(f"Building tier-3 base {ref} from {config.base}")
        for step in config.setup:
            emit(f"  setup: {step.name or step.run}")
        build_env = dict(env_values)
        if engine == oci_runtime.ENGINE_DOCKER and (not config.dockerfile or needs_buildkit):
            build_env["DOCKER_BUILDKIT"] = "1"
        labels = [
            (MANAGED_LABEL, "true"),
            (WORKSPACE_LABEL, slug),
            (ENV_HASH_LABEL, digest),
            (ROLE_LABEL, "env-base"),
        ]
        args: list[str] = ["build", "--tag", ref]
        for key, value in labels:
            args.extend(["--label", f"{key}={value}"])
        args.extend(["--file", str(dockerfile)])
        args.extend(extra_args)
        args.append(str(tmp_root / "ctx"))
        proc = executor.run(args, timeout=timeout, extra_env=build_env or None)
        out = _format_build_logs(
            getattr(proc, "stdout", "") or "",
            getattr(proc, "stderr", "") or "",
            secret_values,
        )
        for line in out.splitlines():
            emit(line)
        rc = int(getattr(proc, "returncode", 1))
        runtime_engine = getattr(getattr(executor, "runtime", None), "engine", None)
        if rc != 0:
            err = out.strip().splitlines()[-1] if out.strip() else f"exit code {rc}"
            if _looks_like_buildkit_missing(out):
                msg = (
                    "BuildKit RUN --mount/secret is not supported by this OCI "
                    f"builder; refusing to bake source or secrets into the image ({err})"
                )
                emit(msg)
                return {
                    "ok": False,
                    "error": msg,
                    "env_hash": digest,
                    "image_ref": None,
                    "logs": "\n".join(logs),
                    "runtime": runtime_engine,
                }
            return {
                "ok": False,
                "error": f"Tier-3 build failed: {err}",
                "env_hash": digest,
                "image_ref": None,
                "logs": "\n".join(logs),
                "runtime": runtime_engine,
            }
        emit(f"Built tier-3 base {ref}")
        return {
            "ok": True,
            "image_ref": ref,
            "env_hash": digest,
            "logs": "\n".join(logs),
            "cached": False,
            "runtime": runtime_engine,
        }
    except Exception as exc:  # noqa: BLE001 - surface build failures as logs
        return {
            "ok": False,
            "error": f"Tier-3 build failed: {exc}",
            "env_hash": digest,
            "image_ref": None,
            "logs": "\n".join(logs),
        }
    finally:
        if tmp_root is not None:
            shutil.rmtree(tmp_root, ignore_errors=True)


def env_base_status(
    executor: Any,
    workspace_root: str | os.PathLike[str],
    env_hash: str | None,
) -> dict[str, Any]:
    """Report whether the tier-3 base image for ``env_hash`` is present."""
    if not env_hash:
        return {"image_ref": None, "up_to_date": False, "present": False}
    try:
        digest = normalize_env_hash(env_hash)
    except OciBuildError:
        return {"image_ref": None, "up_to_date": False, "present": False}
    ref = env_image_ref(workspace_root, digest)
    info = inspect_image(executor, ref)
    if info is None:
        return {"image_ref": ref, "up_to_date": False, "present": False}
    matched = _is_managed_image(
        info,
        workspace=workspace_slug(workspace_root),
        env_hash=digest,
    )
    return {
        "image_ref": ref,
        "up_to_date": matched,
        "present": True,
        "created": info.get("created") or None,
        "managed": matched,
    }


def _sorted_managed_images(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        images,
        key=lambda i: (str(i.get("created") or ""), str(i.get("ref") or "")),
        reverse=True,
    )


def select_gc_images(
    images: list[dict[str, Any]],
    *,
    workspace: str,
    current_hash: str | None,
    keep_previous: int = 1,
    protected_hashes: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """Partition managed workspace images into ``(keep_refs, remove_refs)``."""
    protected = {str(h) for h in protected_hashes if h}
    if current_hash:
        protected.add(str(current_hash))
    order = _sorted_managed_images(images)
    keep_previous = max(0, int(keep_previous or 0))
    kept_previous = 0
    keep: list[str] = []
    remove: list[str] = []
    for info in order:
        labels = info.get("labels") or {}
        if labels.get(MANAGED_LABEL) != "true":
            continue
        if labels.get(WORKSPACE_LABEL) != workspace:
            continue
        digest = str(labels.get(ENV_HASH_LABEL) or "")
        ref = str(info.get("ref") or "")
        if not ref or not digest:
            continue
        if not ref.startswith(f"{ENV_IMAGE_REPO_PREFIX}/"):
            continue
        if digest in protected:
            keep.append(ref)
            continue
        if kept_previous < keep_previous:
            kept_previous += 1
            keep.append(ref)
            continue
        remove.append(ref)
    return keep, remove


def env_gc_candidates(
    executor: Any,
    workspace_root: str | os.PathLike[str],
    *,
    keep_previous: int = 1,
    protected_hashes: Iterable[str] = (),
) -> list[str]:
    """List old managed tier-3 refs that GC would remove (read-only)."""
    slug = workspace_slug(workspace_root)
    images = list_managed_images(executor, workspace=slug)
    if not images:
        return []
    current: str | None = None
    for info in _sorted_managed_images(images):
        labels = info.get("labels") or {}
        ref = str(info.get("ref") or "")
        if not ref.startswith(f"{ENV_IMAGE_REPO_PREFIX}/"):
            continue
        if labels.get(WORKSPACE_LABEL) == slug:
            current = str(labels.get(ENV_HASH_LABEL) or "") or None
            break
    _keep, remove = select_gc_images(
        images,
        workspace=slug,
        current_hash=current,
        keep_previous=keep_previous,
        protected_hashes=protected_hashes,
    )
    return sorted(remove)


def inspect_container(executor: Any, container: str) -> dict[str, Any] | None:
    try:
        proc = executor.run(
            ["container", "inspect", "--format", "{{json .}}", container],
            timeout=DEFAULT_GC_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    parsed = _parse_json_output(getattr(proc, "stdout", "") or "")
    if isinstance(parsed, list):
        parsed = parsed[0] if parsed else None
    if not isinstance(parsed, Mapping):
        return {"id": container, "name": container, "labels": {}}
    cfg = parsed.get("Config") if isinstance(parsed.get("Config"), Mapping) else {}
    labels = cfg.get("Labels") or parsed.get("Labels") or {}
    name = str(parsed.get("Name") or container).lstrip("/")
    return {
        "id": str(parsed.get("Id") or container),
        "name": name,
        "labels": {str(k): str(v) for k, v in dict(labels).items()},
    }


def _list_managed_containers(executor: Any) -> list[dict[str, Any]]:
    try:
        proc = executor.run(
            ["ps", "-a", "--filter", f"label={MANAGED_LABEL}=true", "--format", "{{.ID}}"],
            timeout=DEFAULT_GC_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return []
    if getattr(proc, "returncode", 1) != 0:
        return []
    out: list[dict[str, Any]] = []
    for raw in (getattr(proc, "stdout", "") or "").splitlines():
        cid = raw.strip()
        if not cid:
            continue
        info = inspect_container(executor, cid)
        if info is not None:
            out.append(info)
    return out


def inspect_volume(executor: Any, volume: str) -> dict[str, Any] | None:
    try:
        proc = executor.run(
            ["volume", "inspect", "--format", "{{json .}}", volume],
            timeout=DEFAULT_GC_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    parsed = _parse_json_output(getattr(proc, "stdout", "") or "")
    if isinstance(parsed, list):
        parsed = parsed[0] if parsed else None
    labels: Any = {}
    name = volume
    if isinstance(parsed, Mapping):
        labels = parsed.get("Labels") or {}
        name = str(parsed.get("Name") or volume)
    return {
        "name": name,
        "labels": {str(k): str(v) for k, v in dict(labels).items()},
    }


def _list_managed_volumes(executor: Any) -> list[dict[str, Any]]:
    try:
        proc = executor.run(
            ["volume", "ls", "--filter", f"label={MANAGED_LABEL}=true", "--format", "{{.Name}}"],
            timeout=DEFAULT_GC_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001
        return []
    if getattr(proc, "returncode", 1) != 0:
        return []
    out: list[dict[str, Any]] = []
    for raw in (getattr(proc, "stdout", "") or "").splitlines():
        name = raw.strip()
        if not name:
            continue
        info = inspect_volume(executor, name)
        if info is not None:
            out.append(info)
    return out


def env_gc(
    executor: Any,
    workspace_root: str | os.PathLike[str] | None,
    *,
    current_hash: str | None = None,
    keep_previous: int = 1,
    prune_orphans: bool = True,
    protected_hashes: Iterable[str] = (),
    protected_containers: Iterable[str] = (),
    protected_volumes: Iterable[str] = (),
    timeout: float = DEFAULT_GC_TIMEOUT_S,
) -> dict[str, list[str]]:
    """Safely remove expired managed tier-3 images and orphaned resources."""
    removed_images: list[str] = []
    removed_containers: list[str] = []
    removed_volumes: list[str] = []
    skipped: list[str] = []
    protected_c = {str(x) for x in protected_containers if x}
    protected_v = {str(x) for x in protected_volumes if x}

    if workspace_root is not None:
        slug = workspace_slug(workspace_root)
        images = list_managed_images(executor, workspace=slug, timeout=timeout)
        _keep, remove = select_gc_images(
            images,
            workspace=slug,
            current_hash=current_hash,
            keep_previous=keep_previous,
            protected_hashes=protected_hashes,
        )
        for ref in remove:
            try:
                proc = executor.run(["image", "rm", ref], timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                skipped.append(f"image:{ref}:{exc}")
                continue
            if int(getattr(proc, "returncode", 1)) == 0:
                removed_images.append(ref)
            else:
                detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
                skipped.append(f"image:{ref}:{detail[:120]}")

    if prune_orphans:
        for info in _list_managed_containers(executor):
            labels = info.get("labels") or {}
            name = str(info.get("name") or info.get("id") or "")
            cid = str(info.get("id") or name)
            if labels.get(MANAGED_LABEL) != "true":
                continue
            if name in protected_c or cid in protected_c:
                continue
            role = str(labels.get(ROLE_LABEL) or "")
            if role not in {"exec", "helper", "mutate", "fork"}:
                continue
            try:
                proc = executor.run(["rm", "-f", cid], timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                skipped.append(f"container:{name}:{exc}")
                continue
            if int(getattr(proc, "returncode", 1)) == 0:
                removed_containers.append(name or cid)
            else:
                skipped.append(f"container:{name}:remove-failed")
        for info in _list_managed_volumes(executor):
            labels = info.get("labels") or {}
            name = str(info.get("name") or "")
            if labels.get(MANAGED_LABEL) != "true" or not name:
                continue
            if name in protected_v:
                continue
            role = str(labels.get(ROLE_LABEL) or "")
            # Persistent tier-2 volumes are never auto-pruned; only relay /
            # explicitly ephemeral volumes are orphan candidates.
            if role not in {"relay", "ephemeral"}:
                continue
            relay_id = str(labels.get(RELAY_LABEL) or "")
            if relay_id and f"relay:{relay_id}" in protected_c:
                continue
            try:
                proc = executor.run(["volume", "rm", name], timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                skipped.append(f"volume:{name}:{exc}")
                continue
            if int(getattr(proc, "returncode", 1)) == 0:
                removed_volumes.append(name)
            else:
                skipped.append(f"volume:{name}:remove-failed")

    return {
        "removed_images": removed_images,
        "removed_containers": removed_containers,
        "removed_volumes": removed_volumes,
        "skipped": skipped,
    }


def posix_user_spec() -> str | None:
    """Return ``uid:gid`` for container writes on POSIX hosts."""
    if hasattr(os, "getuid") and hasattr(os, "getgid"):
        try:
            uid = os.getuid()
            gid = os.getgid()
        except OSError:
            return None
        if uid != 0:
            return f"{uid}:{gid}"
    return None


def helper_labels(
    *,
    role: str,
    workspace: str | None = None,
    session_id: str | None = None,
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    labels = {MANAGED_LABEL: "true", ROLE_LABEL: role}
    if workspace:
        labels[WORKSPACE_LABEL] = workspace
    if session_id:
        labels[SESSION_LABEL] = session_id
    if extra:
        for key, value in extra.items():
            labels[str(key)] = str(value)
    return labels


def build_run_argv(
    *,
    name: str,
    image: str,
    inner_args: Sequence[str],
    labels: Mapping[str, str] | None = None,
    mounts: Sequence[tuple[str, str, bool]] = (),
    env: Mapping[str, str] | None = None,
    workdir: str | None = None,
    tmpfs: Sequence[str] = (),
    user: str | None = None,
    network: str | None = None,
    read_only: bool = False,
    cap_drop_all: bool = False,
    no_new_privileges: bool = False,
    extra_flags: Sequence[str] = (),
) -> list[str]:
    """Build a Docker/Podman/Apple-compatible ``run`` argv (no binary)."""
    args: list[str] = ["run", "--rm", "--init", "--name", name]
    if read_only:
        args.append("--read-only")
    if network:
        args.extend(["--network", network])
    if cap_drop_all:
        args.append("--cap-drop=ALL")
    if no_new_privileges:
        args.append("--security-opt=no-new-privileges")
    if user:
        args.extend(["--user", user])
    for key, value in sorted((labels or {}).items()):
        args.extend(["--label", f"{key}={value}"])
    for src, target, ro in mounts:
        spec = f"{src}:{target}" + (":ro" if ro else "")
        args.extend(["--volume", spec])
    for fs in tmpfs:
        args.extend(["--tmpfs", fs])
    if workdir:
        args.extend(["--workdir", workdir])
    for key, value in sorted((env or {}).items()):
        args.extend(["--env", f"{key}={value}"])
    args.extend(extra_flags)
    args.append(image)
    args.extend(str(x) for x in inner_args)
    return args


def run_helper_container(
    executor: Any,
    *,
    image: str,
    inner_args: Sequence[str],
    name: str,
    labels: Mapping[str, str],
    mounts: Sequence[tuple[str, str, bool]] = (),
    env: Mapping[str, str] | None = None,
    workdir: str | None = None,
    timeout: float = DEFAULT_HELPER_TIMEOUT_S,
) -> Any:
    args = build_run_argv(
        name=sanitize_name(name, prefix="tobi-helper"),
        image=image,
        inner_args=inner_args,
        labels=labels,
        mounts=mounts,
        env=env,
        workdir=workdir,
        tmpfs=("/tmp:rw",),
        cap_drop_all=True,
        no_new_privileges=True,
    )
    return executor.run(args, timeout=timeout)


def ensure_volume(
    executor: Any,
    name: str,
    labels: Mapping[str, str],
    *,
    timeout: float = DEFAULT_GC_TIMEOUT_S,
) -> bool:
    """Create a labeled managed volume if absent; returns ``True`` if created."""
    existing = inspect_volume(executor, name)
    if existing is not None:
        return False
    args = ["volume", "create"]
    for key, value in sorted(labels.items()):
        args.extend(["--label", f"{key}={value}"])
    args.append(name)
    proc = executor.run(args, timeout=timeout)
    if int(getattr(proc, "returncode", 1)) != 0:
        detail = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
        raise OciBuildError(f"Unable to create volume {name!r}: {detail[:200]}")
    return True


def _load_toml_text(text: str) -> dict[str, Any]:
    import tomllib

    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _pkg(name: str, version: str = "", *, dev: bool = False, source: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"name": str(name), "version": str(version)}
    if dev:
        out["dev"] = True
    if source:
        out["source"] = source
    return out


def _spec_name_version(spec: str) -> tuple[str, str]:
    text = spec.strip().strip("\"'")
    if not text:
        return "", ""
    m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", text)
    name = m.group(1) if m else ""
    rest = text[len(name) :].strip()
    rest = rest.lstrip("([").strip()
    m2 = re.match(r"^(?:==|>=|<=|~=|!=|>|<|=)?\s*([0-9][0-9A-Za-z.+_-]*)", rest)
    return name, (m2.group(1) if m2 else "")


def _parse_python_dep_list(items: Any, *, dev: bool, source: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, str):
            continue
        name, version = _spec_name_version(item)
        if name:
            out.append(_pkg(name, version, dev=dev, source=source))
    return out


def _parse_uv_or_cargo_lock(text: str, source: str) -> list[dict[str, Any]]:
    data = _load_toml_text(text)
    out: list[dict[str, Any]] = []
    for item in data.get("package") or []:
        if isinstance(item, dict) and item.get("name"):
            out.append(
                _pkg(
                    str(item.get("name")),
                    str(item.get("version") or ""),
                    dev=bool(item.get("dev", False)),
                    source=source,
                )
            )
    return out


def _parse_pyproject(text: str, source: str) -> list[dict[str, Any]]:
    data = _load_toml_text(text)
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    out = _parse_python_dep_list(project.get("dependencies"), dev=False, source=source)
    optional = project.get("optional-dependencies")
    if isinstance(optional, dict):
        for group, items in optional.items():
            out.extend(
                _parse_python_dep_list(
                    items,
                    dev=str(group).lower() in {"dev", "test", "tests", "lint"},
                    source=source,
                )
            )
    return out


def _parse_requirements(text: str, source: str, *, dev: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http://", "https://")):
            continue
        name, version = _spec_name_version(line)
        if name:
            out.append(_pkg(name, version, dev=dev, source=source))
    return out


def _parse_package_json_deps(text: str, source: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    out: list[dict[str, Any]] = []
    for field, dev in (
        ("dependencies", False),
        ("devDependencies", True),
        ("optionalDependencies", False),
    ):
        deps = data.get(field)
        if isinstance(deps, dict):
            for name, version in deps.items():
                out.append(_pkg(str(name), str(version or "").lstrip("^~"), dev=dev, source=source))
    return out


def _parse_package_lock(text: str, source: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    out: dict[tuple[str, str], dict[str, Any]] = {}
    packages = data.get("packages")
    if isinstance(packages, dict):
        for path, entry in packages.items():
            if not isinstance(entry, dict) or not path:
                continue
            if "node_modules/" not in str(path):
                continue
            name = str(path).split("node_modules/")[-1]
            version = str(entry.get("version") or "")
            if name and version:
                out[(name, version)] = _pkg(
                    name,
                    version,
                    dev=bool(entry.get("dev")),
                    source=source,
                )
    if not out:
        deps = data.get("dependencies")
        if isinstance(deps, dict):
            for name, entry in deps.items():
                if isinstance(entry, dict) and entry.get("version"):
                    out[(str(name), str(entry["version"]))] = _pkg(
                        str(name),
                        str(entry["version"]),
                        dev=bool(entry.get("dev")),
                        source=source,
                    )
    return list(out.values())


def _parse_pnpm_lock(text: str, source: str) -> list[dict[str, Any]]:
    try:
        import yaml

        data = yaml.safe_load(text)
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(data, dict):
        return []
    out: dict[tuple[str, str], dict[str, Any]] = {}
    packages = data.get("packages")
    if isinstance(packages, dict):
        for key, entry in packages.items():
            raw = str(key).lstrip("/")
            name = ""
            version = ""
            if "@" in raw[1:]:
                idx = raw.rfind("@")
                name, version = raw[:idx], raw[idx + 1 :].split("(", 1)[0]
            elif "/" in raw:
                name, version = raw.rsplit("/", 1)
            if name and version:
                dev = bool(entry.get("dev")) if isinstance(entry, dict) else False
                out[(name, version)] = _pkg(name, version, dev=dev, source=source)
    importers = data.get("importers")
    if isinstance(importers, dict):
        for imp in importers.values():
            if not isinstance(imp, dict):
                continue
            for field, dev in (("dependencies", False), ("devDependencies", True)):
                deps = imp.get(field)
                if isinstance(deps, dict):
                    for name, version in deps.items():
                        v = str(version or "").lstrip("^~")
                        out.setdefault((str(name), v), _pkg(str(name), v, dev=dev, source=source))
    return list(out.values())


def _parse_bun_lock(text: str, source: str) -> list[dict[str, Any]]:
    cleaned = re.sub(r"//[^\n]*", "", text)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        return []
    out: dict[tuple[str, str], dict[str, Any]] = {}
    packages = data.get("packages") if isinstance(data, dict) else None
    if isinstance(packages, dict):
        for key in packages:
            raw = str(key)
            if raw.startswith("@"):
                m = re.match(r"^(@[^/]+/[^@]+)@(.+)$", raw)
            else:
                m = re.match(r"^([^@]+)@(.+)$", raw)
            if not m:
                continue
            name, version = m.group(1), m.group(2).split("(", 1)[0]
            out[(name, version)] = _pkg(name, version, source=source)
    return list(out.values())


def _parse_cargo_toml(text: str, source: str) -> list[dict[str, Any]]:
    data = _load_toml_text(text)
    out: list[dict[str, Any]] = []
    for field, dev in (("dependencies", False), ("dev-dependencies", True)):
        deps = data.get(field)
        if isinstance(deps, dict):
            for name, spec in deps.items():
                version = ""
                if isinstance(spec, str):
                    version = spec
                elif isinstance(spec, dict):
                    version = str(spec.get("version") or "")
                out.append(_pkg(str(name), version, dev=dev, source=source))
    return out


def _system_packages_from_setup(
    contract: env_mod.EnvConfig | None,
) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    if contract is None:
        return {}
    for step in contract.setup:
        for line in str(step.run or "").splitlines():
            try:
                tokens = shlex.split(line, comments=False, posix=True)
            except ValueError:
                tokens = line.split()
            idx = 0
            while idx < len(tokens):
                tok = tokens[idx]
                manager = None
                if tok in {"apt-get", "apt"}:
                    manager = "apt"
                elif tok == "apk":
                    manager = "apk"
                if manager is None:
                    idx += 1
                    continue
                j = idx + 1
                while j < len(tokens) and tokens[j].startswith("-"):
                    j += 1
                if j >= len(tokens) or tokens[j] not in {"install", "add"}:
                    idx += 1
                    continue
                j += 1
                bucket = found.setdefault(manager, {})
                while j < len(tokens):
                    item = tokens[j]
                    if item in {"&&", "||", ";", "|"} or item.startswith(("&&", "||", ";")):
                        break
                    if not item.startswith("-") and re.fullmatch(
                        r"[A-Za-z0-9][A-Za-z0-9+._-]*", item
                    ):
                        bucket.setdefault(
                            (item, ""),
                            _pkg(item, "", source=".tobi/env.yaml"),
                        )
                    j += 1
                idx = max(j, idx + 1)
    return {m: list(bucket.values()) for m, bucket in found.items()}


def _dedupe_packages(packages: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[tuple[str, str, bool], dict[str, Any]] = {}
    for item in packages:
        key = (
            str(item.get("name") or ""),
            str(item.get("version") or ""),
            bool(item.get("dev")),
        )
        if key[0]:
            seen.setdefault(key, item)
    return sorted(seen.values(), key=lambda p: (str(p.get("name")), str(p.get("version"))))


def list_packages(
    workspace_root: str | os.PathLike[str],
    contract: env_mod.EnvConfig | None = None,
) -> dict[str, Any]:
    """Detect project toolchains and enumerate tier-3 packages from lockfiles."""
    ws = Path(workspace_root).expanduser().resolve()
    if contract is None:
        try:
            loaded = env_mod.load_env_config(ws)
        except env_mod.EnvContractError:
            loaded = None
        contract = loaded[0] if loaded is not None else None
    managers: dict[str, dict[str, Any]] = {}

    def add_manager(
        manager: str,
        lockfiles: list[str],
        packages: list[dict[str, Any]],
    ) -> None:
        existing = managers.setdefault(
            manager, {"manager": manager, "lockfiles": [], "packages": []}
        )
        for lf in lockfiles:
            if lf not in existing["lockfiles"]:
                existing["lockfiles"].append(lf)
        existing["packages"].extend(packages)

    pyproject = ws / "pyproject.toml"
    uv_lock = ws / "uv.lock"
    if uv_lock.is_file():
        text = uv_lock.read_text(encoding="utf-8", errors="replace")
        pkgs = _parse_uv_or_cargo_lock(text, "uv.lock")
        if not pkgs and pyproject.is_file():
            pkgs = _parse_pyproject(
                pyproject.read_text(encoding="utf-8", errors="replace"), "pyproject.toml"
            )
        add_manager("uv", ["uv.lock"], pkgs)
    elif pyproject.is_file():
        pkgs = _parse_pyproject(
            pyproject.read_text(encoding="utf-8", errors="replace"), "pyproject.toml"
        )
        add_manager("pip", ["pyproject.toml"], pkgs)

    req_files = sorted(ws.glob("requirements*.txt"))
    if req_files:
        req_pkgs: list[dict[str, Any]] = []
        names: list[str] = []
        for path in req_files:
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(ws).as_posix()
            except ValueError:
                continue
            names.append(rel)
            req_pkgs.extend(
                _parse_requirements(
                    path.read_text(encoding="utf-8", errors="replace"),
                    rel,
                    dev=("dev" in path.name.lower() or "test" in path.name.lower()),
                )
            )
        if names:
            add_manager("pip", names, req_pkgs)

    package_json = ws / "package.json"
    if package_json.is_file():
        if (ws / "pnpm-lock.yaml").is_file():
            text = (ws / "pnpm-lock.yaml").read_text(encoding="utf-8", errors="replace")
            add_manager("pnpm", ["pnpm-lock.yaml"], _parse_pnpm_lock(text, "pnpm-lock.yaml"))
        elif (ws / "bun.lock").is_file() or (ws / "bun.lockb").is_file():
            lock_name = "bun.lock" if (ws / "bun.lock").is_file() else "bun.lockb"
            pkgs: list[dict[str, Any]] = []
            if lock_name == "bun.lock":
                pkgs = _parse_bun_lock(
                    (ws / lock_name).read_text(encoding="utf-8", errors="replace"),
                    lock_name,
                )
            if not pkgs:
                pkgs = _parse_package_json_deps(
                    package_json.read_text(encoding="utf-8", errors="replace"),
                    "package.json",
                )
            add_manager("bun", [lock_name], pkgs)
        elif (ws / "package-lock.json").is_file():
            text = (ws / "package-lock.json").read_text(encoding="utf-8", errors="replace")
            add_manager(
                "npm", ["package-lock.json"], _parse_package_lock(text, "package-lock.json")
            )
        else:
            add_manager(
                "npm",
                ["package.json"],
                _parse_package_json_deps(
                    package_json.read_text(encoding="utf-8", errors="replace"),
                    "package.json",
                ),
            )

    cargo_lock = ws / "Cargo.lock"
    cargo_toml = ws / "Cargo.toml"
    if cargo_lock.is_file():
        text = cargo_lock.read_text(encoding="utf-8", errors="replace")
        add_manager("cargo", ["Cargo.lock"], _parse_uv_or_cargo_lock(text, "Cargo.lock"))
    elif cargo_toml.is_file():
        add_manager(
            "cargo",
            ["Cargo.toml"],
            _parse_cargo_toml(
                cargo_toml.read_text(encoding="utf-8", errors="replace"), "Cargo.toml"
            ),
        )

    for manager, pkgs in _system_packages_from_setup(contract).items():
        lockfiles = [env_mod.ENV_REL_PATH] if contract is not None else []
        add_manager(manager, lockfiles, pkgs)

    out = []
    for name in sorted(managers):
        entry = managers[name]
        out.append(
            {
                "manager": name,
                "lockfiles": sorted(entry["lockfiles"]),
                "packages": _dedupe_packages(entry["packages"]),
            }
        )
    return {"managers": out}


def _validate_package_specs(packages: Sequence[str]) -> list[str]:
    out: list[str] = []
    for raw in packages:
        item = str(raw or "").strip()
        if not item:
            raise OciBuildError("package entries must be non-empty")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in item):
            raise OciBuildError(f"package entry contains control characters: {raw!r}")
        if item.startswith("-") or any(ch.isspace() for ch in item):
            raise OciBuildError(f"invalid package spec: {raw!r}")
        out.append(item)
    return out


def _manager_lock_relpaths(manager: str) -> list[str]:
    return {
        "uv": ["uv.lock", "pyproject.toml"],
        "npm": ["package-lock.json", "package.json"],
        "pnpm": ["pnpm-lock.yaml", "package.json"],
        "bun": ["bun.lock", "bun.lockb", "package.json"],
        "cargo": ["Cargo.lock", "Cargo.toml"],
        "pip": ["requirements.txt", "requirements-dev.txt"],
    }.get(manager, [])


def _file_hashes(workspace_root: Path, rels: Iterable[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for rel in rels:
        path = workspace_root / rel
        if path.is_file():
            try:
                out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                out[rel] = None
        else:
            out[rel] = None
    return out


def _mutate_pip_requirements(
    workspace_root: Path,
    action: str,
    packages: list[str],
) -> tuple[bool, list[str], list[str], str, str | None]:
    req_files = sorted(workspace_root.glob("requirements*.txt"))
    if not req_files:
        return False, [], [], "", "No requirements*.txt file found for pip mutation"
    target = workspace_root / "requirements.txt"
    if not target.is_file():
        target = req_files[0]
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    changed_file = False
    logs: list[str] = []
    names = [(_spec_name_version(p)[0] or p).lower().replace("_", "-") for p in packages]
    if action == "add":
        existing = {
            _spec_name_version(ln.split("#", 1)[0].strip())[0].lower().replace("_", "-")
            for ln in lines
            if ln.strip() and not ln.lstrip().startswith(("#", "-"))
        }
        for spec in packages:
            nm = (_spec_name_version(spec)[0] or spec).lower().replace("_", "-")
            if nm not in existing:
                lines.append(spec)
                existing.add(nm)
                changed_file = True
                logs.append(f"added {spec}")
    elif action == "remove":
        new_lines: list[str] = []
        for ln in lines:
            nm = _spec_name_version(ln.split("#", 1)[0].strip())[0].lower().replace("_", "-")
            if nm and nm in names:
                changed_file = True
                logs.append(f"removed {ln.strip()}")
                continue
            new_lines.append(ln)
        lines = new_lines
    elif action == "upgrade":
        for spec in packages:
            nm, ver = _spec_name_version(spec)
            if not ver:
                return (
                    False,
                    [],
                    [],
                    "\n".join(logs),
                    "pip upgrade requires an explicit version spec (e.g. pkg==1.2.3)",
                )
            norm = nm.lower().replace("_", "-")
            for i, ln in enumerate(lines):
                cur_name, _ = _spec_name_version(ln.split("#", 1)[0].strip())
                if cur_name and cur_name.lower().replace("_", "-") == norm:
                    lines[i] = spec
                    changed_file = True
                    logs.append(f"upgraded {nm} -> {spec}")
                    break
            else:
                lines.append(spec)
                changed_file = True
                logs.append(f"added {spec}")
    else:
        return False, [], [], "", f"Unsupported pip action: {action}"
    changed = []
    if changed_file:
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        changed.append(target.relative_to(workspace_root).as_posix())
    return True, changed, [target.relative_to(workspace_root).as_posix()], "\n".join(logs), None


def _mutate_commands(
    manager: str,
    action: str,
    packages: list[str],
    *,
    dev: bool,
) -> list[list[str]] | None:
    if manager == "uv":
        if action == "add":
            return [["uv", "add", *(["--dev"] if dev else []), *packages]]
        if action == "remove":
            return [["uv", "remove", *packages]]
        if action == "upgrade":
            return [["uv", "lock", "--upgrade-package", p] for p in packages]
    if manager == "npm":
        if action == "add":
            return [["npm", "install", *(["--save-dev"] if dev else []), *packages]]
        if action == "remove":
            return [["npm", "uninstall", *packages]]
        if action == "upgrade":
            return [["npm", "install", *[f"{p}@latest" if "@" not in p else p for p in packages]]]
    if manager == "pnpm":
        if action == "add":
            return [["pnpm", "add", *(["-D"] if dev else []), *packages]]
        if action == "remove":
            return [["pnpm", "remove", *packages]]
        if action == "upgrade":
            return [["pnpm", "update", "--latest", *packages]]
    if manager == "bun":
        if action == "add":
            return [["bun", "add", *(["-d"] if dev else []), *packages]]
        if action == "remove":
            return [["bun", "remove", *packages]]
        if action == "upgrade":
            return [["bun", "add", *[f"{p}@latest" if "@" not in p else p for p in packages]]]
    if manager == "cargo":
        if action == "add":
            return [["cargo", "add", *(["--dev"] if dev else []), *packages]]
        if action == "remove":
            return [["cargo", "remove", *packages]]
        if action == "upgrade":
            return [["cargo", "update", "-p", p] for p in packages]
    return None


def mutate_packages(
    executor: Any,
    workspace_root: str | os.PathLike[str],
    manager: str,
    action: str,
    packages: Sequence[str],
    *,
    dev: bool = False,
    image: str | None = None,
    timeout: float = DEFAULT_MUTATE_TIMEOUT_S,
) -> dict[str, Any]:
    """Mutate tier-3 lockfiles via the project's native toolchain."""
    ws = Path(workspace_root).expanduser().resolve()
    mgr = str(manager or "").strip().lower()
    act = str(action or "").strip().lower()
    if act not in {"add", "remove", "upgrade"}:
        raise OciBuildError("action must be add, remove, or upgrade")
    try:
        specs = _validate_package_specs(packages)
    except OciBuildError as exc:
        raise OciBuildError(str(exc)) from None
    if mgr in {"apt", "apk"}:
        return {
            "ok": False,
            "changed": [],
            "lockfiles": [],
            "logs": "",
            "error": (
                f"{mgr} package mutation is not supported automatically; "
                "update the setup steps in .tobi/env.yaml instead"
            ),
        }
    if mgr not in {"uv", "pip", "npm", "pnpm", "bun", "cargo"}:
        raise OciBuildError(f"Unsupported package manager: {manager!r}")

    if mgr == "pip":
        ok, changed, lockfiles, logs, error = _mutate_pip_requirements(ws, act, specs)
        out: dict[str, Any] = {
            "ok": ok,
            "changed": changed,
            "lockfiles": lockfiles,
            "logs": logs,
        }
        if error:
            out["error"] = error
        return out

    commands = _mutate_commands(mgr, act, specs, dev=dev)
    if not commands:
        raise OciBuildError(f"Unsupported action {action!r} for manager {manager!r}")
    rels = _manager_lock_relpaths(mgr)
    before = _file_hashes(ws, rels)
    img = image or "python:3.12-slim"
    logs_parts: list[str] = []
    ok = True
    error: str | None = None
    user = posix_user_spec()
    for idx, cmd in enumerate(commands):
        name = f"tobi-mutate-{ws.name}-{os.urandom(4).hex()}-{idx}"
        labels = helper_labels(
            role="mutate",
            workspace=workspace_slug(ws),
            extra={"tobi.ephemeral": "true"},
        )
        mounts = [(str(ws), "/workspace", False)]
        env = {"HOME": "/tmp", "CI": "1"}
        if user:
            env["TOBI_HOST_USER"] = user
        try:
            proc = executor.run(
                build_run_argv(
                    name=sanitize_name(name, prefix="tobi-mutate"),
                    image=img,
                    inner_args=cmd,
                    labels=labels,
                    mounts=mounts,
                    env=env,
                    workdir="/workspace",
                    tmpfs=("/tmp:rw",),
                    user=user,
                    cap_drop_all=False,
                ),
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001
            ok = False
            error = str(exc)
            logs_parts.append(error)
            break
        stdout = getattr(proc, "stdout", "") or ""
        stderr = getattr(proc, "stderr", "") or ""
        for chunk in (stdout, stderr):
            if chunk.strip():
                logs_parts.append(chunk.rstrip("\n"))
        if int(getattr(proc, "returncode", 1)) != 0:
            ok = False
            error = (stderr.strip() or stdout.strip() or "command failed")[:400]
            break
    after = _file_hashes(ws, rels)
    changed = [rel for rel in rels if before.get(rel) != after.get(rel) and after.get(rel)]
    lockfiles = [
        rel
        for rel in rels
        if (ws / rel).is_file() and not rel.endswith(("package.json", "pyproject.toml"))
    ]
    if not lockfiles:
        lockfiles = [rel for rel in rels if (ws / rel).is_file()]
    out = {
        "ok": ok,
        "changed": changed,
        "lockfiles": lockfiles,
        "logs": "\n".join(logs_parts),
    }
    if error:
        out["error"] = error
    return out
