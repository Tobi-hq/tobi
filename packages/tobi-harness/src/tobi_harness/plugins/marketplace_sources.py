"""Marketplace index validation, git source sync, search, and detail lookup."""

from __future__ import annotations

import datetime
import io
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from .. import __version__
from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from ..paths import config_path, plugins_dir, tobi_home
from ..providers.store import _format_toml_key, _format_toml_value
from ..sandbox.subproc import run_sync
from ..tls import configure_tls
from .env_manager import PluginEnvManager
from .manifest import (
    PLUGIN_ID_RE,
    diff_permissions,
    encode_plugin_icon,
    is_valid_relative_icon_path,
)
from .secrets import PluginSecretStore

PLUGIN_NOT_FOUND = getattr(_errors, "PLUGIN_NOT_FOUND", -32009)
PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

INDEX_SCHEMA_VERSION = "1"
_GIT_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ALIAS_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_GITHUB_HTTPS_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$",
    re.IGNORECASE,
)
_GITLAB_HTTPS_RE = re.compile(
    r"^https://gitlab\.com/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)$",
    re.IGNORECASE,
)

DEFAULT_OFFICIAL_SOURCE: dict[str, Any] = {
    "alias": "official",
    "url": "https://github.com/tobi-hq/marketplace.git",
    "branch": "main",
    "enabled": True,
}


def _raw_repo_file_url(url: str, ref: str, rel_path: str) -> str | None:
    """Resolve a direct raw HTTPS URL for a repository file when hosted on GitHub or GitLab."""
    clean = (url or "").strip().rstrip("/")
    clean_ref = (ref or "").strip()
    clean_rel = (rel_path or "").strip().lstrip("/")
    if not clean or not clean_ref or not clean_rel:
        return None
    if clean.lower().endswith(".git"):
        clean = clean[:-4]
    gh_match = _GITHUB_HTTPS_RE.match(clean)
    if gh_match:
        owner, repo = gh_match.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{clean_ref}/{clean_rel}"
    gl_match = _GITLAB_HTTPS_RE.match(clean)
    if gl_match:
        repo_path = gl_match.group(1)
        return f"https://gitlab.com/{repo_path}/-/raw/{clean_ref}/{clean_rel}"
    return None


def _raw_index_url(url: str, branch: str) -> str | None:
    """Resolve a direct HTTPS URL for ``index.json`` when possible (avoids Git clone)."""
    clean = (url or "").strip()
    if not clean:
        return None
    if clean.startswith(("http://", "https://")) and clean.split("?", 1)[0].lower().endswith(
        ".json"
    ):
        return clean
    return _raw_repo_file_url(clean, branch, "index.json")


def _http_fetch_index(raw_url: str, *, timeout_s: float = 15.0) -> dict[str, Any]:
    """Fetch and decode a marketplace ``index.json`` over HTTPS using platform TLS."""
    configure_tls()
    sep = "&" if "?" in raw_url else "?"
    bust_url = f"{raw_url}{sep}t={int(time.time())}"
    req = urllib.request.Request(
        bust_url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"tobi-harness/{__version__}",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
        raw_bytes = resp.read()
    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Marketplace index root must be a JSON object")
    return data


def _iso_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump_toml(data: dict[str, Any]) -> str:
    """Serialize nested TOML dict supporting ``[[array.of.tables]]`` (e.g. ``[[marketplace.sources]]``)."""
    lines: list[str] = []

    def _emit(tbl: dict[str, Any], path: tuple[str, ...]) -> None:
        scalars: list[tuple[str, Any]] = []
        subtables: list[tuple[str, dict[str, Any]]] = []
        array_tables: list[tuple[str, list[dict[str, Any]]]] = []

        for k, v in tbl.items():
            if v is None:
                continue
            key = str(k)
            if isinstance(v, dict):
                subtables.append((key, v))
            elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                array_tables.append((key, v))
            else:
                scalars.append((key, v))

        if path and scalars:
            if lines:
                lines.append("")
            header = ".".join(_format_toml_key(p) for p in path)
            lines.append(f"[{header}]")
        for k, v in scalars:
            lines.append(f"{_format_toml_key(k)} = {_format_toml_value(v)}")
        for k, items in array_tables:
            arr_header = ".".join(_format_toml_key(p) for p in (*path, k))
            for item in items:
                if lines:
                    lines.append("")
                lines.append(f"[[{arr_header}]]")
                for ik, iv in item.items():
                    if iv is None:
                        continue
                    if isinstance(iv, dict):
                        # Nested dict inside array-of-tables emitted as subtable
                        _emit(iv, (*path, k, str(ik)))
                    else:
                        lines.append(f"{_format_toml_key(str(ik))} = {_format_toml_value(iv)}")
        for k, sub in subtables:
            _emit(sub, (*path, k))

    _emit(data, ())
    return ("\n".join(lines) + "\n") if lines else ""


def _git_source_url(url: str) -> str:
    """Normalize local filesystem paths to ``file://`` URIs so ``git clone --depth 1`` works offline."""
    p = Path(url)
    if p.exists():
        return p.resolve().as_uri()
    return url


def _isolated_git_env(dest: Path) -> dict[str, str]:
    """Build a child-process environment that prevents git from escaping ``dest``."""
    env = dict(os.environ)
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(var, None)
    ceiling = str(dest.parent.resolve())
    existing = env.get("GIT_CEILING_DIRECTORIES", "").strip()
    if existing:
        parts = [p for p in existing.split(os.pathsep) if p]
        if ceiling not in parts:
            parts.append(ceiling)
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(parts)
    else:
        env["GIT_CEILING_DIRECTORIES"] = ceiling
    return env


def _is_standalone_git_repo(dest: Path, env: dict[str, str]) -> bool:
    """Return True only when ``dest`` itself is the git repository toplevel."""
    if not (dest / ".git").exists():
        return False
    probe = run_sync(
        ["git", "-C", str(dest), "rev-parse", "--show-toplevel"],
        env=env,
        timeout=10,
    )
    if probe.returncode != 0:
        return False
    try:
        return Path((probe.stdout or "").strip()).resolve() == dest.resolve()
    except OSError:
        return False


def _validate_version_pin(plugin_id: str, version: str, vmeta: dict[str, Any]) -> None:
    if not isinstance(vmeta, dict):
        raise RpcError(
            INVALID_PARAMS,
            f"Marketplace entry {plugin_id!r} version {version!r} must be an object",
        )
    src = vmeta.get("source")
    if not isinstance(src, dict):
        raise RpcError(
            INVALID_PARAMS,
            f"Marketplace entry {plugin_id!r}@{version} is missing 'source'",
        )
    kind = str(src.get("kind") or "").strip().lower()
    url = str(src.get("url") or "").strip()
    if not url:
        raise RpcError(
            INVALID_PARAMS,
            f"Marketplace entry {plugin_id!r}@{version} source is missing 'url'",
        )
    if kind == "git":
        commit = str(src.get("commit") or "").strip()
        if not _GIT_COMMIT_SHA_RE.match(commit):
            raise RpcError(
                INVALID_PARAMS,
                f"Unpinned git source rejected for {plugin_id!r}@{version}: "
                "expected a full 40-char hexadecimal 'commit' SHA (branch tips are forbidden)",
                {"plugin_id": plugin_id, "version": version, "source": src},
            )
    elif kind in ("wheel", "tarball"):
        sha256 = str(src.get("sha256") or "").strip()
        if not _SHA256_RE.match(sha256):
            raise RpcError(
                INVALID_PARAMS,
                f"Unpinned {kind} source rejected for {plugin_id!r}@{version}: "
                "expected a 64-char hexadecimal 'sha256' digest",
                {"plugin_id": plugin_id, "version": version, "source": src},
            )
        if not url.startswith(("https://", "file://")):
            raise RpcError(
                INVALID_PARAMS,
                f"Insecure {kind} source URL for {plugin_id!r}@{version}: expected https://",
                {"plugin_id": plugin_id, "version": version, "url": url},
            )
    else:
        raise RpcError(
            INVALID_PARAMS,
            f"Unsupported source kind {kind!r} for {plugin_id!r}@{version}",
            {"plugin_id": plugin_id, "version": version, "kind": kind},
        )


def validate_index(data: dict[str, Any], *, alias: str = "") -> dict[str, Any]:
    """Strictly validate a marketplace ``index.json`` v1 payload and source pins."""
    if not isinstance(data, dict):
        raise RpcError(INVALID_PARAMS, f"Marketplace {alias!r} index.json must be a JSON object")
    schema_ver = str(data.get("schema_version") or "")
    if schema_ver != INDEX_SCHEMA_VERSION:
        raise RpcError(
            INVALID_PARAMS,
            f"Marketplace {alias!r} unsupported index.json schema_version={schema_ver!r} "
            f"(expected {INDEX_SCHEMA_VERSION!r})",
        )
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        raise RpcError(INVALID_PARAMS, f"Marketplace {alias!r} index.json 'plugins' must be a list")

    for entry in plugins:
        if not isinstance(entry, dict):
            raise RpcError(INVALID_PARAMS, f"Marketplace {alias!r} plugin entry must be an object")
        pid = str(entry.get("id") or "").strip()
        if not PLUGIN_ID_RE.match(pid):
            raise RpcError(
                INVALID_PARAMS,
                f"Marketplace {alias!r} contains invalid plugin id {pid!r}",
            )
        versions = entry.get("versions")
        if not isinstance(versions, dict) or not versions:
            raise RpcError(
                INVALID_PARAMS,
                f"Marketplace {alias!r} plugin {pid!r} must declare at least one pinned version",
            )
        for ver, vmeta in versions.items():
            _validate_version_pin(pid, str(ver), vmeta)
    return data


def _rmtree(path: Path) -> None:
    """Remove a directory tree cleanly on Windows (clearing read-only ``.git`` bits)."""
    if not path.exists():
        return

    def _handle_readonly(func: Any, p: str, _exc: BaseException) -> None:
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_readonly)
    else:
        shutil.rmtree(path, onerror=lambda f, p, _ei: _handle_readonly(f, p, OSError()))


def _copy_plugin_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        _rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".venv", ".pytest_cache")
    shutil.copytree(src, dst, ignore=ignore)


def _safe_extract_tar(raw_bytes: bytes, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:*") as tf:
        for member in tf.getmembers():
            target = (dest / member.name).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError:
                raise RpcError(
                    INVALID_PARAMS,
                    f"Archive member escapes extraction directory: {member.name!r}",
                ) from None
        if hasattr(tarfile, "data_filter"):
            tf.extractall(dest, filter="data")
        else:
            tf.extractall(dest)


def _safe_extract_zip(raw_bytes: bytes, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError:
                raise RpcError(
                    INVALID_PARAMS,
                    f"Archive member escapes extraction directory: {info.filename!r}",
                ) from None
        zf.extractall(dest)


class MarketplaceSourcesMixin:
    def __init__(
        self,
        *,
        home_dir: Path | None = None,
        env_manager: PluginEnvManager | None = None,
        secret_store: PluginSecretStore | None = None,
    ) -> None:
        self._explicit_home = home_dir
        self._env_manager = env_manager
        self._secret_store = secret_store

    @property
    def home(self) -> Path:
        return self._explicit_home if self._explicit_home is not None else tobi_home()

    @property
    def _config_file(self) -> Path:
        if self._explicit_home is not None:
            return self._explicit_home / "config.toml"
        return config_path("user")

    @property
    def marketplaces_dir(self) -> Path:
        return self.home / "marketplaces"

    @property
    def _plugins_root(self) -> Path:
        if self._explicit_home is not None:
            return self._explicit_home / "plugins"
        return plugins_dir()

    @property
    def installed_dir(self) -> Path:
        return self._plugins_root / "installed"

    @property
    def registry_path(self) -> Path:
        return self._plugins_root / "registry.json"

    @property
    def env_manager(self) -> PluginEnvManager:
        if self._env_manager is not None:
            return self._env_manager
        return PluginEnvManager(env_dir=self.home / "plugin-env")

    @property
    def secret_store(self) -> PluginSecretStore:
        if self._secret_store is not None:
            return self._secret_store
        return PluginSecretStore(creds_path=self.home / "credentials.json")

    # -- TOML config helpers ----------------------------------------------
    def _read_config(self) -> dict[str, Any]:
        p = self._config_file
        if not p.exists():
            return {}
        try:
            return tomllib.loads(p.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return {}

    def _write_config(self, cfg: dict[str, Any]) -> None:
        p = self._config_file
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_dump_toml(cfg), encoding="utf-8")

    def _get_sources(self, cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        c = cfg if cfg is not None else self._read_config()
        mkt = c.get("marketplace")
        if isinstance(mkt, dict) and "sources" in mkt and isinstance(mkt["sources"], list):
            return [dict(s) for s in mkt["sources"] if isinstance(s, dict)]
        return [dict(DEFAULT_OFFICIAL_SOURCE)]

    def _save_sources(self, sources: list[dict[str, Any]]) -> None:
        cfg = self._read_config()
        mkt = dict(cfg.get("marketplace") or {})
        mkt["sources"] = [dict(s) for s in sources]
        cfg["marketplace"] = mkt
        self._write_config(cfg)

    # -- registry.json helpers --------------------------------------------
    def _read_registry(self) -> dict[str, Any]:
        p = self.registry_path
        if not p.exists():
            return {"schema_version": "1", "plugins": {}}
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema_version": "1", "plugins": {}}
        if not isinstance(raw, dict):
            return {"schema_version": "1", "plugins": {}}
        plugins = raw.get("plugins")
        if not isinstance(plugins, dict):
            plugins = {}
        return {"schema_version": "1", "plugins": dict(plugins)}

    def _write_registry(self, reg: dict[str, Any]) -> None:
        p = self.registry_path
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema_version": "1", "plugins": reg.get("plugins", {})}
        p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # -- Marketplace source management ------------------------------------
    def _source_dir(self, alias: str) -> Path:
        if not _ALIAS_RE.match(alias):
            raise RpcError(INVALID_PARAMS, f"Invalid marketplace alias: {alias!r}")
        return self.marketplaces_dir / alias

    def _read_cached_index(self, alias: str, *, validate: bool = True) -> dict[str, Any] | None:
        idx_path = self._source_dir(alias) / "index.json"
        if not idx_path.is_file():
            return None
        try:
            data = json.loads(idx_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            if validate:
                raise RpcError(
                    INVALID_PARAMS, f"Corrupt index.json for source {alias!r}: {exc}"
                ) from None
            return None
        if validate:
            validate_index(data, alias=alias)
        return data

    def source_list(self) -> dict[str, Any]:
        sources = self._get_sources()
        out: list[dict[str, Any]] = []
        for s in sources:
            alias = str(s.get("alias") or "")
            count = 0
            try:
                idx = self._read_cached_index(alias, validate=False) if alias else None
                if idx and isinstance(idx.get("plugins"), list):
                    count = len(idx["plugins"])
            except RpcError:
                count = 0
            out.append(
                {
                    "alias": alias,
                    "url": str(s.get("url") or ""),
                    "branch": str(s.get("branch") or "main"),
                    "enabled": bool(s.get("enabled", True)),
                    "last_synced_at": s.get("last_synced_at"),
                    "plugin_count": count,
                }
            )
        return {"sources": out}

    def source_add(
        self,
        alias: str,
        url: str,
        *,
        branch: str = "main",
        enabled: bool = True,
        sync: bool = True,
    ) -> dict[str, Any]:
        if not _ALIAS_RE.match(alias):
            raise RpcError(INVALID_PARAMS, f"Invalid marketplace alias: {alias!r}")
        if not url or not isinstance(url, str):
            raise RpcError(INVALID_PARAMS, "Marketplace url is required")

        sources = self._get_sources()
        existing_idx = next((i for i, s in enumerate(sources) if s.get("alias") == alias), None)
        entry: dict[str, Any] = {
            "alias": alias,
            "url": url,
            "branch": branch or "main",
            "enabled": bool(enabled),
        }
        if existing_idx is not None:
            sources[existing_idx] = entry
        else:
            sources.append(entry)
        self._save_sources(sources)

        sync_result: dict[str, Any] | None = None
        if sync and enabled:
            try:
                sync_result = self.sync(alias=alias)
            except Exception:
                # Roll back newly added source if initial sync/validation fails.
                if existing_idx is None:
                    self._save_sources([s for s in sources if s.get("alias") != alias])
                    _rmtree(self._source_dir(alias))
                raise
        return {
            "source": entry,
            "sync": sync_result,
        }

    def source_remove(self, alias: str) -> dict[str, Any]:
        sources = self._get_sources()
        remaining = [s for s in sources if s.get("alias") != alias]
        if len(remaining) == len(sources):
            raise RpcError(INVALID_PARAMS, f"Unknown marketplace source: {alias!r}")
        self._save_sources(remaining)
        dest = self._source_dir(alias)
        if dest.exists():
            _rmtree(dest)
        return {"removed": True, "alias": alias}

    def _git_sync_source(self, src: dict[str, Any]) -> dict[str, Any]:
        alias = str(src["alias"])
        raw_src_url = str(src["url"])
        url = _git_source_url(raw_src_url)
        branch = str(src.get("branch") or "main")
        dest = self._source_dir(alias)
        dest.parent.mkdir(parents=True, exist_ok=True)

        # HTTP-first sync avoids spawning git clone/fetch for public HTTPS registries.
        http_err: str | None = None
        raw_idx_url = _raw_index_url(raw_src_url, branch)
        if raw_idx_url is not None:
            try:
                data = _http_fetch_index(raw_idx_url)
                validate_index(data, alias=alias)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "index.json").write_text(
                    json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                return {
                    "alias": alias,
                    "synced_at": _iso_now(),
                    "plugin_count": len(data.get("plugins") or []),
                    "source_name": data.get("source_name") or alias,
                }
            except (urllib.error.URLError, TimeoutError, OSError, ValueError, RpcError) as exc:
                http_err = str(exc)

        git_env = _isolated_git_env(dest)
        if _is_standalone_git_repo(dest, git_env):
            fetch = run_sync(
                ["git", "-C", str(dest), "fetch", "--depth", "1", "origin", branch],
                env=git_env,
                timeout=60,
            )
            if fetch.returncode != 0:
                git_err = fetch.stderr.strip()[:300]
                detail = f"HTTP: {http_err[:150]}; git: {git_err}" if http_err else git_err
                raise RpcError(
                    INVALID_PARAMS,
                    f"git fetch failed for marketplace {alias!r}: {detail}",
                )
            reset = run_sync(
                ["git", "-C", str(dest), "reset", "--hard", "FETCH_HEAD"],
                env=git_env,
                timeout=30,
            )
            if reset.returncode != 0:
                raise RpcError(
                    INVALID_PARAMS,
                    f"git reset failed for marketplace {alias!r}: {reset.stderr.strip()[:300]}",
                )
        else:
            if dest.exists():
                _rmtree(dest)
            clone = run_sync(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    branch,
                    url,
                    str(dest),
                ],
                env=git_env,
                timeout=120,
            )
            if clone.returncode != 0:
                git_err = clone.stderr.strip()[:300]
                detail = f"HTTP: {http_err[:150]}; git: {git_err}" if http_err else git_err
                raise RpcError(
                    INVALID_PARAMS,
                    f"git clone failed for marketplace {alias!r}: {detail}",
                )

        idx_file = dest / "index.json"
        if not idx_file.is_file():
            raise RpcError(
                INVALID_PARAMS,
                f"Marketplace {alias!r} repository does not contain index.json at root",
            )
        try:
            data = json.loads(idx_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RpcError(
                INVALID_PARAMS,
                f"Marketplace {alias!r} index.json is not valid JSON: {exc}",
            ) from None
        validate_index(data, alias=alias)

        now = _iso_now()
        return {
            "alias": alias,
            "synced_at": now,
            "plugin_count": len(data.get("plugins", [])),
            "source_name": data.get("source_name", alias),
        }

    def sync(self, alias: str | None = None) -> dict[str, Any]:
        sources = self._get_sources()
        targets = (
            [s for s in sources if s.get("alias") == alias]
            if alias
            else [s for s in sources if s.get("enabled", True)]
        )
        if alias and not targets:
            raise RpcError(INVALID_PARAMS, f"Unknown marketplace source: {alias!r}")

        results: list[dict[str, Any]] = []
        updated_timestamps: dict[str, str] = {}
        for src in targets:
            res = self._git_sync_source(src)
            results.append(res)
            updated_timestamps[res["alias"]] = res["synced_at"]

        if updated_timestamps:
            for s in sources:
                a = s.get("alias")
                if a in updated_timestamps:
                    s["last_synced_at"] = updated_timestamps[a]
            self._save_sources(sources)

        return {"synced": results}

    # -- Offline search & detail ------------------------------------------
    def _iter_cached_plugins(
        self, *, source: str | None = None
    ) -> list[tuple[str, dict[str, Any]]]:
        sources = self._get_sources()
        out: list[tuple[str, dict[str, Any]]] = []
        for s in sources:
            alias = str(s.get("alias") or "")
            if source and alias != source:
                continue
            if not source and not s.get("enabled", True):
                continue
            idx = self._read_cached_index(alias, validate=True)
            if not idx:
                continue
            for p in idx.get("plugins", []):
                out.append((alias, p))
        return out

    def _resolve_marketplace_icon(
        self,
        alias: str,
        entry: dict[str, Any],
        source_cfg: dict[str, Any] | None = None,
    ) -> str | None:
        raw_icon = entry.get("icon") or entry.get("logo")
        if not isinstance(raw_icon, str):
            return None
        clean = raw_icon.strip()
        if not clean:
            return None
        direct = encode_plugin_icon(None, clean)
        if direct is not None:
            return direct
        rel = is_valid_relative_icon_path(clean)
        if rel is None:
            return None

        latest_ver = str(entry.get("latest") or "").strip()
        versions = entry.get("versions") if isinstance(entry.get("versions"), dict) else {}
        vmeta = versions.get(latest_ver) if latest_ver else None
        if not isinstance(vmeta, dict) and versions:
            vmeta = next(iter(versions.values()), None)
        vsrc = (vmeta.get("source") or {}) if isinstance(vmeta, dict) else {}
        subdir = str(vsrc.get("subdir") or "").strip().strip("/")

        cache_dir = self.marketplaces_dir / alias
        if subdir:
            local_sub = encode_plugin_icon(cache_dir / subdir, rel)
            if local_sub is not None:
                return local_sub
        local_root = encode_plugin_icon(cache_dir, rel)
        if local_root is not None:
            return local_root

        repo_rel = rel if (not subdir or rel.startswith(subdir + "/")) else f"{subdir}/{rel}"
        if str(vsrc.get("kind") or "").lower() == "git" and vsrc.get("url") and vsrc.get("commit"):
            raw_url = _raw_repo_file_url(str(vsrc["url"]), str(vsrc["commit"]), repo_rel)
            if raw_url:
                return raw_url
        if source_cfg and source_cfg.get("url"):
            raw_url = _raw_repo_file_url(
                str(source_cfg["url"]),
                str(source_cfg.get("branch") or "main"),
                repo_rel,
            )
            if raw_url:
                return raw_url
        return None

    def search(
        self,
        *,
        query: str | None = None,
        capability: str | None = None,
        trust_tier: str | None = None,
        source: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        reg = self._read_registry().get("plugins", {})
        sources_by_alias = {str(s.get("alias") or ""): s for s in self._get_sources()}
        q = (query or "").strip().lower()
        matches: list[dict[str, Any]] = []

        for alias, p in self._iter_cached_plugins(source=source):
            if capability and capability not in (p.get("capabilities") or []):
                continue
            if trust_tier and p.get("trust_tier") != trust_tier:
                continue
            if q:
                haystack = " ".join(
                    [
                        str(p.get("id") or ""),
                        str(p.get("name") or ""),
                        str(p.get("summary") or ""),
                        " ".join(str(t) for t in (p.get("tags") or [])),
                    ]
                ).lower()
                if q not in haystack:
                    continue
            pid = str(p["id"])
            installed = reg.get(pid)
            matches.append(
                {
                    "id": pid,
                    "name": p.get("name") or pid,
                    "publisher": p.get("publisher") or pid.split("/", 1)[0],
                    "summary": p.get("summary") or "",
                    "license": p.get("license") or "",
                    "trust_tier": p.get("trust_tier") or "community",
                    "capabilities": list(p.get("capabilities") or []),
                    "providers": list(p.get("providers") or []),
                    "tags": list(p.get("tags") or []),
                    "homepage": p.get("homepage"),
                    "icon": self._resolve_marketplace_icon(alias, p, sources_by_alias.get(alias)),
                    "latest": p.get("latest"),
                    "source": alias,
                    "source_alias": alias,
                    "installed_version": installed.get("version") if installed else None,
                    "enabled": bool(installed.get("enabled")) if installed else False,
                }
            )

        offset = int(cursor) if cursor and str(cursor).isdigit() else 0
        lim = max(1, int(limit))
        page = matches[offset : offset + lim]
        next_cursor = str(offset + lim) if offset + lim < len(matches) else None
        return {
            "plugins": page,
            "total": len(matches),
            "next_cursor": next_cursor,
        }

    def detail(
        self,
        plugin_id: str,
        *,
        source: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        reg = self._read_registry().get("plugins", {})
        sources_by_alias = {str(s.get("alias") or ""): s for s in self._get_sources()}
        installed = reg.get(plugin_id)
        found: tuple[str, dict[str, Any]] | None = None
        for alias, p in self._iter_cached_plugins(source=source):
            if p.get("id") == plugin_id:
                found = (alias, p)
                break
        if found is None:
            raise RpcError(
                PLUGIN_NOT_FOUND,
                f"Plugin {plugin_id!r} not found in marketplace",
                {"plugin_id": plugin_id, "source": source},
            )
        alias, p = found
        versions = p.get("versions") or {}
        target_ver = version or p.get("latest") or next(iter(versions.keys()), "")
        if target_ver not in versions:
            raise RpcError(
                PLUGIN_NOT_FOUND,
                f"Version {target_ver!r} not found for plugin {plugin_id!r}",
                {"plugin_id": plugin_id, "version": target_ver},
            )
        vmeta = versions[target_ver]
        new_perms = vmeta.get("permissions") or {}
        old_perms = installed.get("permissions") if installed else None
        pdiff = diff_permissions(old_perms, new_perms)
        return {
            "id": plugin_id,
            "name": p.get("name") or plugin_id,
            "publisher": p.get("publisher") or plugin_id.split("/", 1)[0],
            "summary": p.get("summary") or "",
            "license": p.get("license") or "",
            "trust_tier": p.get("trust_tier") or "community",
            "capabilities": list(p.get("capabilities") or []),
            "providers": list(vmeta.get("providers") or p.get("providers") or []),
            "tags": list(p.get("tags") or []),
            "homepage": p.get("homepage"),
            "icon": self._resolve_marketplace_icon(alias, p, sources_by_alias.get(alias)),
            "latest": p.get("latest"),
            "version": target_ver,
            "versions": list(versions.keys()),
            "version_info": vmeta,
            "permissions": new_perms,
            "permission_diff": pdiff.to_dict(),
            "settings": vmeta.get("settings") or {},
            "secrets": vmeta.get("secrets") or {},
            "source": alias,
            "source_alias": alias,
            "installed_version": installed.get("version") if installed else None,
        }
