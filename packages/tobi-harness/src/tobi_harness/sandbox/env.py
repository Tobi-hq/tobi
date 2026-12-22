"""Declarative sandbox environment contract (``.tobi/env.yaml``).

Implements the Phase 1 core described in ``docs/ENVIRONMENT.md`` §3–§5.1:

- YAML contract parsing and strict validation (workspace path containment,
  ``deps_dir`` placeholder safety, ports, env/secret keys, setup steps);
- deterministic tier-3 ``env_hash`` computation (lockfile contents included,
  runtime-only fields such as ``vars`` / ``network.ports`` /
  ``secrets.runtime`` excluded);
- lockfile change detection;
- SQLite SHA-256 trust pinning and last-built base tracking (``env_trust``).

This module deliberately contains no JSON-RPC handlers and no SDK types.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from ..paths import state_db_path

ENV_REL_PATH = ".tobi/env.yaml"
DEFAULT_DEPS_DIR = "${TOBI_PERSISTENT_ROOT}/tobi-deps"
ENV_HASH_LEN = 12

SANDBOX_ENV_UNTRUSTED = -32031
SANDBOX_ENV_BUILD_FAILED = -32032

_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SECRET_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_ENV_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class EnvContractError(ValueError):
    """Invalid or unsafe ``.tobi/env.yaml`` contract."""

    code = SANDBOX_ENV_BUILD_FAILED

    def __init__(self, message: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.data = data or {}


class EnvUntrustedError(EnvContractError):
    """``.tobi/env.yaml`` is untrusted or changed on disk since trust was pinned."""

    code = SANDBOX_ENV_UNTRUSTED


class EnvSetupStep(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""
    run: str

    @field_validator("run")
    @classmethod
    def _non_empty_run(cls, v: str) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("setup step 'run' must be a non-empty string")
        return v


class EnvSecrets(BaseModel):
    model_config = ConfigDict(extra="ignore")

    build: list[str] = Field(default_factory=list)
    runtime: list[str] = Field(default_factory=list)

    @field_validator("build", "runtime")
    @classmethod
    def _valid_keys(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for key in v:
            if not isinstance(key, str) or not _SECRET_KEY_RE.match(key.strip()):
                raise ValueError(f"invalid secret key name: {key!r}")
            out.append(key.strip())
        return out


class EnvNetwork(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ports: list[StrictInt] = Field(default_factory=list)

    @field_validator("ports")
    @classmethod
    def _valid_ports(cls, v: list[int]) -> list[int]:
        out: list[int] = []
        for port in v:
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError(f"invalid port: {port!r} (must be 1..65535)")
            out.append(port)
        return out


class EnvGc(BaseModel):
    model_config = ConfigDict(extra="ignore")

    keep_previous_bases: StrictInt = 1

    @field_validator("keep_previous_bases")
    @classmethod
    def _non_negative(cls, v: int) -> int:
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError("gc.keep_previous_bases must be a non-negative integer")
        return v


class EnvConfig(BaseModel):
    """Validated ``.tobi/env.yaml`` contract."""

    model_config = ConfigDict(extra="ignore")

    id: str = "tobi-env"
    base: str = "ubuntu:24.04"
    dockerfile: str | None = None
    deps_dir: str = DEFAULT_DEPS_DIR
    lockfiles: list[str] = Field(default_factory=list)
    setup: list[EnvSetupStep] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    vars: dict[str, str] = Field(default_factory=dict)
    secrets: EnvSecrets = Field(default_factory=EnvSecrets)
    network: EnvNetwork = Field(default_factory=EnvNetwork)
    gc: EnvGc = Field(default_factory=EnvGc)

    @field_validator("id")
    @classmethod
    def _valid_id(cls, v: str) -> str:
        text = str(v or "").strip()
        if not _ENV_ID_RE.match(text):
            raise ValueError(f"invalid env id: {v!r}")
        return text

    @field_validator("base")
    @classmethod
    def _valid_base(cls, v: str) -> str:
        text = str(v or "").strip()
        if not text or any(c.isspace() for c in text):
            raise ValueError(f"invalid base image reference: {v!r}")
        return text

    @field_validator("vars")
    @classmethod
    def _valid_vars(cls, v: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, val in v.items():
            k = str(key).strip()
            if not _ENV_KEY_RE.match(k):
                raise ValueError(f"invalid env var name: {key!r}")
            if not isinstance(val, (str, int, float, bool)):
                raise ValueError(f"env var {k!r} must be a scalar")
            out[k] = str(val)
        return out


def _resolved_root(workspace_root: str | os.PathLike[str]) -> Path:
    return Path(workspace_root).expanduser().resolve()


def env_file_path(workspace_root: str | os.PathLike[str]) -> Path:
    """Return ``<workspace_root>/.tobi/env.yaml``."""
    return _resolved_root(workspace_root) / ".tobi" / "env.yaml"


def _has_control_chars(text: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in text)


def _within_posix(path: PurePosixPath, base: PurePosixPath) -> bool:
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True


def validate_workspace_relpath(
    workspace_root: str | os.PathLike[str],
    rel: str,
    *,
    field: str = "path",
) -> Path:
    """Validate a workspace-relative path and return its contained absolute path.

    Rejects absolute paths, Windows drive/UNC prefixes, ``..`` traversal,
    control characters, and symlink escapes outside ``workspace_root``.
    """
    if not isinstance(rel, str) or not rel.strip():
        raise EnvContractError(f"{field} must be a non-empty relative path", {"field": field})
    raw = rel.strip()
    if _has_control_chars(raw) or "\x00" in raw:
        raise EnvContractError(f"{field} contains control characters", {"field": field})
    if raw.startswith(("/", "\\")) or _DRIVE_RE.match(raw):
        raise EnvContractError(f"{field} must be workspace-relative: {rel!r}", {"field": field})
    if any(part == ".." for part in re.split(r"[\\/]", raw)):
        raise EnvContractError(f"{field} escapes workspace_root: {rel!r}", {"field": field})
    posix = PurePosixPath(raw.replace("\\", "/"))
    if posix.is_absolute() or not posix.parts or any(p in {"", "..", "."} for p in posix.parts):
        raise EnvContractError(f"{field} escapes workspace_root: {rel!r}", {"field": field})
    root = _resolved_root(workspace_root)
    candidate = (root / posix).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise EnvContractError(
            f"{field} escapes workspace_root: {rel!r}", {"field": field, "path": rel}
        ) from None
    return candidate


def resolve_deps_dir(
    config: EnvConfig | str,
    *,
    persistent_root: str = "/data",
) -> str:
    """Resolve ``deps_dir`` placeholders to an absolute path outside the workspace."""
    raw = config.deps_dir if isinstance(config, EnvConfig) else str(config)
    raw = (raw or DEFAULT_DEPS_DIR).strip()
    if not raw or _has_control_chars(raw):
        raise EnvContractError("deps_dir contains invalid characters", {"field": "deps_dir"})
    if "${TOBI_DEPS_DIR}" in raw:
        raise EnvContractError(
            "deps_dir must not reference ${TOBI_DEPS_DIR} recursively", {"field": "deps_dir"}
        )
    expanded = _PLACEHOLDER_RE.sub(
        lambda m: persistent_root if m.group(1) == "TOBI_PERSISTENT_ROOT" else m.group(0), raw
    )
    if "${" in expanded:
        raise EnvContractError(
            "deps_dir only supports ${TOBI_PERSISTENT_ROOT}", {"field": "deps_dir", "value": raw}
        )
    root_text = str(persistent_root or "").strip()
    root_path = PurePosixPath(root_text.replace("\\", "/"))
    if (
        not root_text
        or _DRIVE_RE.match(root_text)
        or _has_control_chars(root_text)
        or not root_path.is_absolute()
        or any(part == ".." for part in root_path.parts)
        or str(root_path) == "/"
    ):
        raise EnvContractError(
            "persistent_root must be an absolute root path", {"persistent_root": persistent_root}
        )
    posix = PurePosixPath(expanded.replace("\\", "/"))
    if not posix.is_absolute() or _DRIVE_RE.match(expanded):
        raise EnvContractError(
            "deps_dir must be absolute or use ${TOBI_PERSISTENT_ROOT}",
            {"field": "deps_dir", "value": raw},
        )
    workspace_mount = PurePosixPath("/workspace")
    if _within_posix(root_path, workspace_mount) or _within_posix(posix, workspace_mount):
        raise EnvContractError(
            "deps_dir must not overlap the /workspace source tree",
            {"field": "deps_dir", "value": raw},
        )
    if (
        any(part == ".." for part in posix.parts)
        or posix == root_path
        or root_path not in posix.parents
    ):
        raise EnvContractError(
            "deps_dir must be strictly inside persistent_root",
            {"field": "deps_dir", "value": raw, "persistent_root": root_text},
        )
    return str(posix)


def expand_env_value(
    value: str,
    *,
    persistent_root: str = "/data",
    deps_dir: str | None = None,
) -> str:
    """Expand ``${TOBI_PERSISTENT_ROOT}`` and ``${TOBI_DEPS_DIR}`` placeholders."""
    resolved_deps = resolve_deps_dir(deps_dir or DEFAULT_DEPS_DIR, persistent_root=persistent_root)
    out = str(value).replace("${TOBI_PERSISTENT_ROOT}", persistent_root)
    return out.replace("${TOBI_DEPS_DIR}", resolved_deps)


def sha256_hex(raw: bytes) -> str:
    """Return the lowercase hex SHA-256 digest of ``raw``."""
    return hashlib.sha256(raw).hexdigest()


def _validate_relpath_syntax(rel: str, *, field: str) -> None:
    validate_workspace_relpath("/__tobi_root__", rel, field=field)


def _validate_config_paths(
    config: EnvConfig,
    workspace_root: str | os.PathLike[str] | None = None,
) -> None:
    """Validate contract paths; symlink containment runs when a root is supplied."""
    resolve_deps_dir(config)
    if config.dockerfile is not None:
        if workspace_root is not None:
            validate_workspace_relpath(workspace_root, config.dockerfile, field="dockerfile")
        else:
            _validate_relpath_syntax(config.dockerfile, field="dockerfile")
    for field in ("lockfiles", "artifacts"):
        for rel in getattr(config, field):
            if workspace_root is not None:
                validate_workspace_relpath(workspace_root, rel, field=field)
            else:
                _validate_relpath_syntax(rel, field=field)


def validate_env_config(
    config: EnvConfig,
    workspace_root: str | os.PathLike[str] | None = None,
) -> EnvConfig:
    """Validate a constructed ``EnvConfig`` against path safety rules."""
    _validate_config_paths(config, workspace_root)
    return config


def parse_env_yaml_bytes(
    raw: bytes,
    *,
    default_id: str = "tobi-env",
    workspace_root: str | os.PathLike[str] | None = None,
) -> tuple[EnvConfig, str]:
    """Parse ``.tobi/env.yaml`` bytes into ``(EnvConfig, file_sha256)``."""
    if not isinstance(raw, (bytes, bytearray)):
        raise EnvContractError("env.yaml content must be bytes")
    data = bytes(raw)
    file_sha = sha256_hex(data)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EnvContractError(f"env.yaml is not valid UTF-8: {exc}") from None
    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise EnvContractError(f"Invalid env.yaml: {exc}") from None
    if parsed is None:
        raise EnvContractError("env.yaml is empty")
    if not isinstance(parsed, dict):
        raise EnvContractError("env.yaml root must be a mapping")
    payload = dict(parsed)
    if not payload.get("id"):
        payload["id"] = str(default_id or "").strip() or "tobi-env"
    if "dockerfile" in payload and not payload.get("dockerfile"):
        payload.pop("dockerfile", None)
    try:
        config = EnvConfig.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError
        raise EnvContractError(f"Invalid env.yaml contract: {exc}") from None
    _validate_config_paths(config, workspace_root)
    return config, file_sha


def load_env_config(
    workspace_root: str | os.PathLike[str],
) -> tuple[EnvConfig, bytes, str] | None:
    """Read and validate ``<workspace_root>/.tobi/env.yaml``.

    Returns ``(config, raw_bytes, file_sha256)`` or ``None`` when absent.
    Raises ``EnvContractError`` for unreadable/invalid content.
    """
    root = _resolved_root(workspace_root)
    path = root / ".tobi" / "env.yaml"
    if not path.exists():
        return None
    if not path.is_file():
        raise EnvContractError(f"env contract is not a file: {ENV_REL_PATH}")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise EnvContractError(f"Unable to read {ENV_REL_PATH}: {exc}") from None
    config, file_sha = parse_env_yaml_bytes(
        raw, default_id=root.name or "tobi-env", workspace_root=root
    )
    return config, raw, file_sha


def snapshot_lockfiles(
    config: EnvConfig,
    workspace_root: str | os.PathLike[str],
) -> list[dict[str, Any]]:
    """Return ``[{path, sha256, exists}]`` for each declared lockfile."""
    root = _resolved_root(workspace_root)
    out: list[dict[str, Any]] = []
    for rel in config.lockfiles:
        target = validate_workspace_relpath(root, rel, field="lockfiles")
        if target.is_file():
            try:
                digest: str | None = sha256_hex(target.read_bytes())
            except OSError as exc:
                raise EnvContractError(
                    f"Unable to read lockfile {rel!r}: {exc}", {"path": rel}
                ) from None
            out.append({"path": rel, "sha256": digest, "exists": True})
        else:
            out.append({"path": rel, "sha256": None, "exists": False})
    return out


def compute_env_hash(
    config: EnvConfig,
    workspace_root: str | os.PathLike[str],
) -> str:
    """Compute the 12-hex tier-3 ``env_hash`` for ``config``.

    Only tier-3 build inputs are hashed: ``base``, ``dockerfile``, ``deps_dir``,
    ``setup``, ``secrets.build``, and the declared ``lockfiles`` with their
    on-disk contents. Runtime-adjustable fields (``vars``, ``network.ports``,
    ``secrets.runtime``, ``gc``) never change the hash.
    """
    snapshot = snapshot_lockfiles(config, workspace_root)
    payload = {
        "base": config.base,
        "dockerfile": config.dockerfile,
        "deps_dir": config.deps_dir,
        "setup": [{"name": step.name, "run": step.run} for step in config.setup],
        "secrets_build": sorted(config.secrets.build),
        "lockfiles": [
            {
                "path": entry["path"].replace("\\", "/"),
                "sha256": entry["sha256"],
                "exists": entry["exists"],
            }
            for entry in snapshot
        ],
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_hex(blob.encode("utf-8"))[:ENV_HASH_LEN]


def detect_env_changes(
    config: EnvConfig,
    workspace_root: str | os.PathLike[str],
    *,
    previous_env_hash: str | None = None,
    previous_lockfiles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Detect tier-3 changes against a previous hash and/or lockfile snapshot."""
    env_hash = compute_env_hash(config, workspace_root)
    lockfiles = snapshot_lockfiles(config, workspace_root)
    prev_map: dict[str, str | None] | None = None
    if previous_lockfiles is not None:
        prev_map = {
            str(e.get("path", "")).replace("\\", "/"): e.get("sha256")
            for e in previous_lockfiles
            if isinstance(e, dict)
        }
    changed_lockfiles: list[str] = []
    if prev_map is not None:
        cur_map = {e["path"].replace("\\", "/"): e["sha256"] for e in lockfiles}
        for path in sorted(set(prev_map) | set(cur_map)):
            if prev_map.get(path) != cur_map.get(path):
                changed_lockfiles.append(path)
    env_hash_changed = bool(previous_env_hash) and previous_env_hash != env_hash
    changed = env_hash_changed or bool(changed_lockfiles)
    return {
        "changed": changed,
        "env_hash": env_hash,
        "previous_env_hash": previous_env_hash,
        "env_hash_changed": env_hash_changed,
        "lockfiles": lockfiles,
        "changed_lockfiles": changed_lockfiles,
    }


def _iso_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")[:-6] + "Z"


_ENV_TRUST_TABLE = """
CREATE TABLE IF NOT EXISTS env_trust (
    workspace_root TEXT PRIMARY KEY,
    trusted_sha256 TEXT NOT NULL,
    env_hash TEXT,
    built_env_hash TEXT,
    runtime TEXT,
    image_ref TEXT,
    trusted_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""


def _row_to_env_trust(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["trusted"] = bool(d.get("trusted_sha256"))
    for key in ("env_hash", "built_env_hash", "runtime", "image_ref"):
        d.setdefault(key, None)
    return d


class EnvTrustStore:
    """SQLite SHA-256 trust pinning and last-built base tracking for ``env.yaml``."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = str(db_path or state_db_path())
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute(_ENV_TRUST_TABLE)
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(env_trust)").fetchall()}
        for col_name in ("env_hash", "built_env_hash", "runtime", "image_ref"):
            if col_name not in cols:
                self._conn.execute(f"ALTER TABLE env_trust ADD COLUMN {col_name} TEXT")
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _ws_key(self, workspace_root: str | os.PathLike[str]) -> str:
        raw = str(workspace_root or "").strip()
        if not raw:
            raise EnvContractError("workspace_root is required")
        try:
            return str(Path(raw).expanduser().resolve())
        except OSError:
            return raw

    def get_trust(self, workspace_root: str | os.PathLike[str]) -> dict[str, Any] | None:
        ws = self._ws_key(workspace_root)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM env_trust WHERE workspace_root=?", (ws,)
            ).fetchone()
        return _row_to_env_trust(row) if row else None

    def trust_env(
        self,
        workspace_root: str | os.PathLike[str],
        sha256: str,
    ) -> dict[str, Any]:
        """Pin the ``.tobi/env.yaml`` SHA-256 after verifying the on-disk file."""
        ws = self._ws_key(workspace_root)
        wanted = str(sha256 or "").strip().lower()
        if len(wanted) != 64 or any(c not in "0123456789abcdef" for c in wanted):
            raise EnvContractError("sha256 must be a 64-character hex digest", {"sha256": sha256})
        loaded = load_env_config(ws)
        if loaded is None:
            raise EnvUntrustedError(f"Missing env contract: {ENV_REL_PATH}", {"path": ENV_REL_PATH})
        config, _raw, actual_sha = loaded
        if actual_sha != wanted:
            raise EnvUntrustedError(
                "env.yaml SHA-256 does not match current file content",
                {"expected": wanted, "actual": actual_sha, "path": ENV_REL_PATH},
            )
        env_hash = compute_env_hash(config, ws)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM env_trust WHERE workspace_root=?", (ws,)
            ).fetchone()
            prev_built = existing["built_env_hash"] if existing else None
            prev_runtime = existing["runtime"] if existing else None
            prev_image = existing["image_ref"] if existing else None
            self._conn.execute(
                """INSERT INTO env_trust (
                    workspace_root, trusted_sha256, env_hash, built_env_hash,
                    runtime, image_ref, trusted_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(workspace_root) DO UPDATE SET
                    trusted_sha256=excluded.trusted_sha256,
                    env_hash=excluded.env_hash,
                    built_env_hash=excluded.built_env_hash,
                    runtime=excluded.runtime,
                    image_ref=excluded.image_ref,
                    trusted_at=excluded.trusted_at,
                    updated_at=excluded.updated_at""",
                (ws, wanted, env_hash, prev_built, prev_runtime, prev_image, now, now),
            )
            self._conn.commit()
        return self.get_trust(ws) or {}

    def record_build(
        self,
        workspace_root: str | os.PathLike[str],
        env_hash: str,
        *,
        image_ref: str | None = None,
        runtime: str | None = None,
    ) -> dict[str, Any]:
        """Record the last successfully built tier-3 base hash."""
        ws = self._ws_key(workspace_root)
        now = _iso_now()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM env_trust WHERE workspace_root=?", (ws,)
            ).fetchone()
            trusted_sha = existing["trusted_sha256"] if existing else ""
            trusted_at = existing["trusted_at"] if existing else now
            self._conn.execute(
                """INSERT INTO env_trust (
                    workspace_root, trusted_sha256, env_hash, built_env_hash,
                    runtime, image_ref, trusted_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(workspace_root) DO UPDATE SET
                    built_env_hash=excluded.built_env_hash,
                    runtime=COALESCE(excluded.runtime, env_trust.runtime),
                    image_ref=COALESCE(excluded.image_ref, env_trust.image_ref),
                    updated_at=excluded.updated_at""",
                (
                    ws,
                    trusted_sha,
                    existing["env_hash"] if existing else None,
                    env_hash,
                    runtime,
                    image_ref,
                    trusted_at,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_trust(ws) or {}

    def revoke_trust(self, workspace_root: str | os.PathLike[str]) -> bool:
        ws = self._ws_key(workspace_root)
        with self._lock:
            cur = self._conn.execute("DELETE FROM env_trust WHERE workspace_root=?", (ws,))
            self._conn.commit()
            return cur.rowcount > 0


def get_env_trust(
    workspace_root: str | os.PathLike[str], *, db_path: Path | str | None = None
) -> dict[str, Any] | None:
    store = EnvTrustStore(db_path)
    try:
        return store.get_trust(workspace_root)
    finally:
        store.close()


def trust_env_file(
    workspace_root: str | os.PathLike[str],
    sha256: str,
    *,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    store = EnvTrustStore(db_path)
    try:
        return store.trust_env(workspace_root, sha256)
    finally:
        store.close()


def record_env_build(
    workspace_root: str | os.PathLike[str],
    env_hash: str,
    *,
    image_ref: str | None = None,
    runtime: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    store = EnvTrustStore(db_path)
    try:
        return store.record_build(workspace_root, env_hash, image_ref=image_ref, runtime=runtime)
    finally:
        store.close()


def resolve_env_status(
    workspace_root: str | os.PathLike[str],
    *,
    trust_store: EnvTrustStore | None = None,
    persistent_root: str = "/data",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Resolve trust, hash, stale-base, and contract fields for ``sandbox.env.status``."""
    root = _resolved_root(workspace_root)
    ws = str(root)
    owns_store = trust_store is None
    store = trust_store or EnvTrustStore(db_path)
    try:
        trust = store.get_trust(ws) or {}
        validation_error: str | None = None
        config: EnvConfig | None = None
        raw_bytes: bytes | None = None
        file_sha: str | None = None
        try:
            loaded = load_env_config(root)
            if loaded is not None:
                config, raw_bytes, file_sha = loaded
        except EnvContractError as exc:
            validation_error = exc.message
        present = raw_bytes is not None or validation_error is not None
        env_hash: str | None = None
        if config is not None:
            try:
                env_hash = compute_env_hash(config, root)
            except EnvContractError as exc:
                validation_error = exc.message
        full_vars: dict[str, str] = {}
        expanded_deps = ""
        if config is not None:
            try:
                expanded_deps = resolve_deps_dir(config, persistent_root=persistent_root)
                full_vars = {
                    k: expand_env_value(v, persistent_root=persistent_root, deps_dir=expanded_deps)
                    for k, v in config.vars.items()
                }
            except EnvContractError as exc:
                validation_error = validation_error or exc.message
        recorded_sha = trust.get("trusted_sha256") or None
        changed = bool(recorded_sha and file_sha and recorded_sha != file_sha)
        if not present:
            trust_state = "untrusted"
        elif recorded_sha is None:
            trust_state = "untrusted"
        elif changed or validation_error is not None:
            trust_state = "stale"
        else:
            trust_state = "trusted"
        trusted = trust_state == "trusted"
        built_hash = trust.get("built_env_hash") or None
        base_stale = bool(built_hash and env_hash and built_hash != env_hash)
        base_current = bool(built_hash and env_hash and built_hash == env_hash)
        return {
            "workspace_root": ws,
            "env_file": str(root / ".tobi" / "env.yaml"),
            "path": ENV_REL_PATH,
            "present": present,
            "exists": bool(raw_bytes is not None),
            "sha256": file_sha,
            "file_sha256": file_sha,
            "trusted_sha256": recorded_sha,
            "recorded_sha256": recorded_sha,
            "trusted": trusted,
            "trust_state": trust_state,
            "changed": changed,
            "validation_error": validation_error,
            "config": config.model_dump() if config is not None else None,
            "env_hash": env_hash,
            "built_env_hash": built_hash,
            "base_image": config.base if config is not None else None,
            "dockerfile": config.dockerfile if config is not None else None,
            "deps_dir": config.deps_dir if config is not None else None,
            "expanded_deps_dir": expanded_deps,
            "lockfiles": list(config.lockfiles) if config is not None else [],
            "artifacts": list(config.artifacts) if config is not None else [],
            "full_vars": full_vars,
            "secret_keys": (
                {
                    "build": list(config.secrets.build),
                    "runtime": list(config.secrets.runtime),
                }
                if config is not None
                else {"build": [], "runtime": []}
            ),
            "ports": list(config.network.ports) if config is not None else [],
            "keep_previous_bases": (config.gc.keep_previous_bases if config is not None else 1),
            "runtime": trust.get("runtime"),
            "image_ref": trust.get("image_ref"),
            "base": {
                "env_hash": env_hash,
                "built_env_hash": built_hash,
                "current": base_current,
                "stale": base_stale,
                "runtime": trust.get("runtime"),
                "image_ref": trust.get("image_ref"),
            },
            "base_current": base_current,
            "base_stale": base_stale,
            "stale": base_stale or trust_state != "trusted",
        }
    finally:
        if owns_store:
            store.close()


__all__ = [
    "DEFAULT_DEPS_DIR",
    "ENV_HASH_LEN",
    "ENV_REL_PATH",
    "SANDBOX_ENV_BUILD_FAILED",
    "SANDBOX_ENV_UNTRUSTED",
    "EnvConfig",
    "EnvContractError",
    "EnvGc",
    "EnvNetwork",
    "EnvSecrets",
    "EnvSetupStep",
    "EnvTrustStore",
    "EnvUntrustedError",
    "compute_env_hash",
    "detect_env_changes",
    "env_file_path",
    "expand_env_value",
    "get_env_trust",
    "load_env_config",
    "parse_env_yaml_bytes",
    "record_env_build",
    "resolve_deps_dir",
    "resolve_env_status",
    "sha256_hex",
    "snapshot_lockfiles",
    "trust_env_file",
    "validate_env_config",
    "validate_workspace_relpath",
]
