"""Plugin Marketplace Manager (sources, search, install/uninstall, settings)."""

from __future__ import annotations

import hashlib
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .. import __version__
from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from ..sandbox.subproc import run_sync
from ..tls import configure_tls
from .manifest import (
    PermissionDiff,
    PluginManifest,
    check_plugin_api_compatibility,
    default_settings_for_manifest,
    diff_permissions,
    encode_plugin_icon,
    find_manifest_file,
    load_manifest,
    validate_settings_values,
)
from .marketplace_sources import (
    _GITHUB_HTTPS_RE,
    MarketplaceSourcesMixin,
    _copy_plugin_tree,
    _git_source_url,
    _iso_now,
    _isolated_git_env,
    _rmtree,
    _safe_extract_tar,
    _safe_extract_zip,
    _validate_version_pin,
    validate_index,
)

PLUGIN_NOT_FOUND = getattr(_errors, "PLUGIN_NOT_FOUND", -32009)
PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

INDEX_SCHEMA_VERSION = "1"
_GIT_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_ALIAS_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")

DEFAULT_OFFICIAL_SOURCE: dict[str, Any] = {
    "alias": "official",
    "url": "https://github.com/tobi-hq/marketplace.git",
    "branch": "main",
    "enabled": True,
}


class MarketplaceManager(MarketplaceSourcesMixin):
    """Manages pinned Git/archive plugin sources, installation, upgrades, and settings."""

    @staticmethod
    def _github_tarball_url(url: str, commit: str) -> str | None:
        if not _GIT_COMMIT_SHA_RE.match(commit):
            return None
        normalized = (url or "").strip().rstrip("/")
        if normalized.lower().endswith(".git"):
            normalized = normalized[:-4]
        match = _GITHUB_HTTPS_RE.match(normalized)
        if not match:
            return None
        owner, repo = match.groups()
        return f"https://codeload.github.com/{owner}/{repo}/tar.gz/{commit.lower()}"

    def _fetch_github_tarball(self, url: str, commit: str, dest: Path) -> bool:
        tar_url = self._github_tarball_url(url, commit)
        if not tar_url:
            return False
        stage = dest.parent / f"{dest.name}_tar"
        try:
            configure_tls()
            req = urllib.request.Request(
                tar_url,
                headers={"User-Agent": f"tobi-harness/{__version__}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                raw_bytes = resp.read()
            _safe_extract_tar(raw_bytes, stage)
            entries = list(stage.iterdir())
            src_root = entries[0] if len(entries) == 1 and entries[0].is_dir() else stage
            _copy_plugin_tree(src_root, dest)
            return True
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, RpcError):
            if dest.exists():
                _rmtree(dest)
            return False
        finally:
            if stage.exists():
                _rmtree(stage)

    def _fetch_git_commit(self, url: str, commit: str, dest: Path) -> str:
        if self._fetch_github_tarball(url, commit, dest):
            return commit.lower()
        git_url = _git_source_url(url)
        dest.mkdir(parents=True, exist_ok=True)
        git_env = _isolated_git_env(dest)
        init = run_sync(["git", "-C", str(dest), "init"], env=git_env, timeout=15)
        if init.returncode != 0:
            raise RpcError(INVALID_PARAMS, f"git init failed: {init.stderr.strip()[:200]}")
        fetch = run_sync(
            ["git", "-C", str(dest), "fetch", "--depth", "1", git_url, commit],
            env=git_env,
            timeout=120,
        )
        if fetch.returncode != 0:
            # Some local git configurations disallow fetching an arbitrary SHA over
            # shallow protocol without uploadpack.allowReachableSHA1InWant; fall back to full clone.
            _rmtree(dest)
            clone = run_sync(["git", "clone", git_url, str(dest)], env=git_env, timeout=120)
            if clone.returncode != 0:
                raise RpcError(
                    INVALID_PARAMS,
                    f"git fetch/clone failed for {url!r}: {clone.stderr.strip()[:300]}",
                )
        co = run_sync(
            ["git", "-C", str(dest), "checkout", "--detach", commit], env=git_env, timeout=30
        )
        if co.returncode != 0:
            raise RpcError(
                INVALID_PARAMS,
                f"git checkout {commit!r} failed: {co.stderr.strip()[:300]}",
            )
        head = run_sync(["git", "-C", str(dest), "rev-parse", "HEAD"], env=git_env, timeout=10)
        actual = (head.stdout or "").strip().lower()
        if actual != commit.lower():
            raise RpcError(
                INVALID_PARAMS,
                f"Fetched commit {actual!r} does not match pinned commit {commit!r}",
            )
        return actual

    def _fetch_dev_git(self, url: str, dest: Path, commit: str | None = None) -> str:
        if commit:
            if not _GIT_COMMIT_SHA_RE.match(commit):
                raise RpcError(INVALID_PARAMS, f"Invalid commit SHA: {commit!r}")
            return self._fetch_git_commit(url, commit, dest)
        git_url = _git_source_url(url)
        git_env = _isolated_git_env(dest)
        clone = run_sync(
            ["git", "clone", "--depth", "1", git_url, str(dest)], env=git_env, timeout=120
        )
        if clone.returncode != 0:
            raise RpcError(
                INVALID_PARAMS,
                f"git clone failed for {url!r}: {clone.stderr.strip()[:300]}",
            )
        head = run_sync(["git", "-C", str(dest), "rev-parse", "HEAD"], env=git_env, timeout=10)
        return (head.stdout or "").strip()

    def _fetch_archive(self, url: str, sha256: str, kind: str, dest: Path) -> None:
        if not _SHA256_RE.match(sha256):
            raise RpcError(INVALID_PARAMS, f"Invalid sha256 digest: {sha256!r}")
        if url.startswith("file://"):
            parsed = urllib.parse.urlparse(url)
            raw_bytes = Path(urllib.request.url2pathname(parsed.path)).read_bytes()
        elif url.startswith("https://"):
            configure_tls()
            with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310
                raw_bytes = resp.read()
        else:
            raise RpcError(INVALID_PARAMS, f"Unsupported archive URL scheme: {url!r}")
        actual = hashlib.sha256(raw_bytes).hexdigest().lower()
        if actual != sha256.lower():
            raise RpcError(
                INVALID_PARAMS,
                f"SHA-256 mismatch for {url!r}: expected {sha256}, got {actual}",
            )
        dest.mkdir(parents=True, exist_ok=True)
        if kind == "wheel":
            _safe_extract_zip(raw_bytes, dest)
        else:
            _safe_extract_tar(raw_bytes, dest)

    def _active_dependency_constraints(
        self, reg_plugins: dict[str, Any], *, exclude_plugin_id: str | None = None
    ) -> dict[str, list[str]]:
        constraints: dict[str, list[str]] = {}
        for pid, meta in reg_plugins.items():
            if pid == exclude_plugin_id or not meta.get("enabled", True):
                continue
            deps = meta.get("dependencies")
            if isinstance(deps, list) and deps:
                constraints[pid] = [str(d) for d in deps]
        return constraints

    def _install_dir_for(self, manifest: PluginManifest) -> Path:
        return (
            self.installed_dir
            / manifest.plugin.publisher
            / manifest.plugin.short_name
            / manifest.version
        )

    def inspect(
        self,
        *,
        local_path: str | None = None,
        url: str | None = None,
        commit: str | None = None,
    ) -> dict[str, Any]:
        """Read-only inspect a local directory or Git URL manifest before installation."""
        clean_local = (local_path or "").strip()
        clean_url = (url or "").strip()
        if bool(clean_local) == bool(clean_url):
            raise RpcError(
                INVALID_PARAMS,
                "plugin.inspect requires exactly one of local_path or url",
            )

        reg = self._read_registry()
        reg_plugins: dict[str, Any] = dict(reg.get("plugins") or {})

        with tempfile.TemporaryDirectory(
            prefix="tobi_plug_insp_", ignore_cleanup_errors=True
        ) as tmp:
            tmp_root = Path(tmp)
            try:
                if clean_local:
                    src_dir = Path(clean_local).expanduser().resolve()
                    if not src_dir.is_dir():
                        raise RpcError(
                            INVALID_PARAMS,
                            f"Local plugin directory not found: {local_path!r}",
                        )
                    trust_tier = "local"
                    stage_dir = src_dir
                else:
                    trust_tier = "unverified"
                    fetched_dir = tmp_root / "repo"
                    self._fetch_dev_git(clean_url, fetched_dir, commit=commit)
                    stage_dir = fetched_dir

                manifest_file = find_manifest_file(stage_dir)
                if manifest_file is None:
                    raise RpcError(
                        INVALID_PARAMS,
                        f"Plugin manifest (tobi-plugin.toml or plugin.json) not found in {stage_dir}",
                    )
                manifest = load_manifest(manifest_file)
                check_plugin_api_compatibility(manifest)

                existing = reg_plugins.get(manifest.plugin_id)
                old_perms = existing.get("permissions") if existing else None
                pdiff: PermissionDiff = diff_permissions(old_perms, manifest.permissions)
                be = manifest.capabilities.backend
                tools = list(be.tools) if be else []
                commands = list(be.commands) if be else []
                providers = [p.model_dump() for p in manifest.capabilities.providers]

                return {
                    "id": manifest.plugin_id,
                    "name": manifest.plugin.name or manifest.plugin_id,
                    "version": manifest.version,
                    "summary": manifest.plugin.description,
                    "description": manifest.plugin.description,
                    "license": manifest.plugin.license,
                    "icon": encode_plugin_icon(stage_dir, manifest.plugin.icon),
                    "tier": manifest.tier,
                    "plugin_api": manifest.plugin_api,
                    "spec_format": manifest.plugin.spec_format,
                    "spec_version": manifest.plugin.spec_version,
                    "warnings": list(manifest.warnings),
                    "trust_tier": trust_tier,
                    "capabilities": manifest.capability_names(),
                    "permissions": manifest.permissions.model_dump(),
                    "permission_diff": pdiff.to_dict(),
                    "tools": tools,
                    "commands": commands,
                    "providers": providers,
                    "secrets": {k: v.model_dump() for k, v in manifest.secrets.items()},
                    "install_target_path": str(self._install_dir_for(manifest)),
                }
            finally:
                _rmtree(tmp_root)

    def install(
        self,
        *,
        plugin_id: str | None = None,
        source: str | None = None,
        version: str | None = None,
        url: str | None = None,
        local_path: str | None = None,
        accepted_permissions: bool = False,
        commit: str | None = None,
    ) -> dict[str, Any]:
        reg = self._read_registry()
        reg_plugins: dict[str, Any] = dict(reg.get("plugins") or {})

        with tempfile.TemporaryDirectory(prefix="tobi_plug_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            try:
                return self._install_in_tmpdir(
                    tmp_root,
                    reg=reg,
                    reg_plugins=reg_plugins,
                    plugin_id=plugin_id,
                    source=source,
                    version=version,
                    url=url,
                    local_path=local_path,
                    accepted_permissions=accepted_permissions,
                    commit=commit,
                )
            finally:
                _rmtree(tmp_root)

    def _install_in_tmpdir(
        self,
        tmp_root: Path,
        *,
        reg: dict[str, Any],
        reg_plugins: dict[str, Any],
        plugin_id: str | None,
        source: str | None,
        version: str | None,
        url: str | None,
        local_path: str | None,
        accepted_permissions: bool,
        commit: str | None,
    ) -> dict[str, Any]:
        trust_tier = "community"
        source_alias = source or "official"
        source_detail: dict[str, Any] = {}
        expected_sha256_manifest: str | None = None

        if local_path:
            src_dir = Path(local_path).resolve()
            if not src_dir.is_dir():
                raise RpcError(INVALID_PARAMS, f"Local plugin directory not found: {local_path!r}")
            trust_tier = "local"
            source_alias = "local"
            source_detail = {"kind": "local", "path": str(src_dir)}
            stage_dir = src_dir
        elif url:
            trust_tier = "unverified"
            source_alias = "url"
            fetched_dir = tmp_root / "repo"
            actual_commit = self._fetch_dev_git(url, fetched_dir, commit=commit)
            source_detail = {
                "kind": "git",
                "url": url,
                "commit": actual_commit,
                "unverified": True,
            }
            stage_dir = fetched_dir
        elif plugin_id:
            det = self.detail(plugin_id, source=source, version=version)
            vmeta = det["version_info"]
            _validate_version_pin(plugin_id, det["version"], vmeta)
            trust_tier = str(det.get("trust_tier") or "community")
            source_alias = str(det.get("source") or "official")
            expected_sha256_manifest = vmeta.get("sha256_manifest")
            src_spec = vmeta["source"]
            kind = str(src_spec["kind"]).lower()
            fetched_dir = tmp_root / "fetched"
            if kind == "git":
                actual_commit = self._fetch_git_commit(
                    src_spec["url"], src_spec["commit"], fetched_dir
                )
                subdir = str(src_spec.get("subdir") or ".").strip() or "."
                cand = (fetched_dir / subdir).resolve()
                try:
                    cand.relative_to(fetched_dir.resolve())
                except ValueError:
                    raise RpcError(
                        INVALID_PARAMS,
                        f"Invalid marketplace subdir escaping repository: {subdir!r}",
                    ) from None
                stage_dir = cand
                source_detail = {
                    "kind": "git",
                    "url": src_spec["url"],
                    "commit": actual_commit,
                    "subdir": subdir,
                }
            else:
                self._fetch_archive(src_spec["url"], src_spec["sha256"], kind, fetched_dir)
                subdir = str(src_spec.get("subdir") or ".").strip() or "."
                stage_dir = (fetched_dir / subdir).resolve()
                source_detail = {
                    "kind": kind,
                    "url": src_spec["url"],
                    "sha256": src_spec["sha256"],
                    "subdir": subdir,
                }
        else:
            raise RpcError(
                INVALID_PARAMS,
                "plugin.install requires one of plugin_id, url, or local_path",
            )

        manifest_file = find_manifest_file(stage_dir)
        if manifest_file is None:
            raise RpcError(
                INVALID_PARAMS,
                f"Plugin manifest (tobi-plugin.toml or plugin.json) not found in {stage_dir}",
            )
        manifest = load_manifest(manifest_file)
        if plugin_id and manifest.plugin_id != plugin_id:
            raise RpcError(
                INVALID_PARAMS,
                f"Manifest plugin id {manifest.plugin_id!r} does not match requested {plugin_id!r}",
            )
        if version and manifest.version != version:
            raise RpcError(
                INVALID_PARAMS,
                f"Manifest version {manifest.version!r} does not match requested {version!r}",
            )
        if expected_sha256_manifest:
            actual_man_sha = hashlib.sha256(manifest_file.read_bytes()).hexdigest().lower()
            if actual_man_sha != str(expected_sha256_manifest).lower():
                raise RpcError(
                    INVALID_PARAMS,
                    f"Manifest sha256 mismatch for {manifest.plugin_id!r}: "
                    f"expected {expected_sha256_manifest}, got {actual_man_sha}",
                )

        check_plugin_api_compatibility(manifest)

        existing = reg_plugins.get(manifest.plugin_id)
        old_perms = existing.get("permissions") if existing else None
        pdiff: PermissionDiff = diff_permissions(old_perms, manifest.permissions)

        if not accepted_permissions:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Installation of {manifest.plugin_id!r} requires accepted_permissions=true",
                {
                    "plugin_id": manifest.plugin_id,
                    "version": manifest.version,
                    "trust_tier": trust_tier,
                    "permissions": manifest.permissions.model_dump(),
                    "permission_diff": pdiff.to_dict(),
                },
            )

        # Dependency resolution into shared ~/.tobi/plugin-env/
        active_constraints = self._active_dependency_constraints(
            reg_plugins, exclude_plugin_id=manifest.plugin_id
        )
        self.env_manager.check_and_install(
            manifest.plugin_id,
            manifest.plugin.dependencies,
            active_constraints=active_constraints,
        )

        install_dir = self._install_dir_for(manifest)
        _copy_plugin_tree(stage_dir, install_dir)

        record = {
            "plugin_id": manifest.plugin_id,
            "name": manifest.plugin.name or manifest.plugin_id,
            "version": manifest.version,
            "icon": manifest.plugin.icon,
            "tier": manifest.tier,
            "plugin_api": manifest.plugin_api,
            "spec_format": manifest.plugin.spec_format,
            "spec_version": manifest.plugin.spec_version,
            "enabled": True,
            "trust_tier": trust_tier,
            "source": source_alias,
            "source_detail": source_detail,
            "sha256_manifest": expected_sha256_manifest
            or hashlib.sha256(manifest_file.read_bytes()).hexdigest(),
            "install_path": str(install_dir),
            "capabilities": manifest.capability_names(),
            "permissions": manifest.permissions.model_dump(),
            "dependencies": list(manifest.plugin.dependencies),
            "installed_at": _iso_now(),
        }
        reg_plugins[manifest.plugin_id] = record
        reg["plugins"] = reg_plugins
        self._write_registry(reg)

        return {
            "plugin_id": manifest.plugin_id,
            "version": manifest.version,
            "tier": manifest.tier,
            "spec_format": manifest.plugin.spec_format,
            "spec_version": manifest.plugin.spec_version,
            "warnings": list(manifest.warnings),
            "trust_tier": trust_tier,
            "install_path": str(install_dir),
            "permissions": record["permissions"],
            "permission_diff": pdiff.to_dict(),
            "providers": [p.model_dump() for p in manifest.capabilities.providers],
            "requires_new_thread": True,
        }

    def uninstall(self, plugin_id: str) -> dict[str, Any]:
        reg = self._read_registry()
        reg_plugins = dict(reg.get("plugins") or {})
        rec = reg_plugins.pop(plugin_id, None)
        if rec is None:
            raise RpcError(
                PLUGIN_NOT_FOUND,
                f"Plugin {plugin_id!r} is not installed",
                {"plugin_id": plugin_id},
            )
        reg["plugins"] = reg_plugins
        self._write_registry(reg)

        inst_path = Path(str(rec.get("install_path") or ""))
        if inst_path.exists():
            _rmtree(inst_path)
            # Clean up empty <publisher>/<name> / <publisher> parent directories
            parent_name = inst_path.parent
            if parent_name.exists() and not any(parent_name.iterdir()):
                parent_name.rmdir()
                parent_pub = parent_name.parent
                if parent_pub.exists() and not any(parent_pub.iterdir()):
                    parent_pub.rmdir()

        self.secret_store.delete_all(plugin_id)
        return {"plugin_id": plugin_id, "uninstalled": True, "requires_new_thread": True}

    def enable(self, plugin_id: str) -> dict[str, Any]:
        reg = self._read_registry()
        reg_plugins = dict(reg.get("plugins") or {})
        rec = reg_plugins.get(plugin_id)
        if rec is None:
            raise RpcError(PLUGIN_NOT_FOUND, f"Plugin {plugin_id!r} is not installed")
        manifest = load_manifest(Path(rec["install_path"]))
        check_plugin_api_compatibility(manifest)
        active_constraints = self._active_dependency_constraints(
            reg_plugins, exclude_plugin_id=plugin_id
        )
        self.env_manager.check_and_install(
            plugin_id,
            manifest.plugin.dependencies,
            active_constraints=active_constraints,
            dry_run_only=True,
        )
        rec["enabled"] = True
        reg["plugins"] = reg_plugins
        self._write_registry(reg)
        return {"plugin_id": plugin_id, "enabled": True, "requires_new_thread": True}

    def disable(self, plugin_id: str) -> dict[str, Any]:
        reg = self._read_registry()
        reg_plugins = dict(reg.get("plugins") or {})
        rec = reg_plugins.get(plugin_id)
        if rec is None:
            raise RpcError(PLUGIN_NOT_FOUND, f"Plugin {plugin_id!r} is not installed")
        rec["enabled"] = False
        reg["plugins"] = reg_plugins
        self._write_registry(reg)
        return {"plugin_id": plugin_id, "enabled": False, "requires_new_thread": True}

    def configure(self, plugin_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        reg_plugins = self._read_registry().get("plugins") or {}
        rec = reg_plugins.get(plugin_id)
        if rec is None:
            raise RpcError(PLUGIN_NOT_FOUND, f"Plugin {plugin_id!r} is not installed")
        manifest = load_manifest(Path(rec["install_path"]))
        existing = self.get_plugin_settings(plugin_id, manifest=manifest)
        merged = {**existing, **dict(settings)}
        validated = validate_settings_values(manifest, merged)

        cfg = self._read_config()
        plugins_cfg = dict(cfg.get("plugins") or {})
        plug_entry = dict(plugins_cfg.get(plugin_id) or {})
        plug_entry["settings"] = validated
        plugins_cfg[plugin_id] = plug_entry
        cfg["plugins"] = plugins_cfg
        self._write_config(cfg)
        return {"plugin_id": plugin_id, "settings": validated}

    def get_plugin_settings(
        self, plugin_id: str, *, manifest: PluginManifest | None = None
    ) -> dict[str, Any]:
        defaults = default_settings_for_manifest(manifest) if manifest else {}
        cfg = self._read_config()
        plugins_cfg = cfg.get("plugins")
        if not isinstance(plugins_cfg, dict):
            return defaults
        entry = plugins_cfg.get(plugin_id)
        if not isinstance(entry, dict):
            return defaults
        stored = entry.get("settings")
        if not isinstance(stored, dict):
            return defaults
        return {**defaults, **stored}

    def get_installed_manifest(self, plugin_id: str) -> PluginManifest:
        reg_plugins = self._read_registry().get("plugins") or {}
        rec = reg_plugins.get(plugin_id)
        if rec is None:
            raise RpcError(PLUGIN_NOT_FOUND, f"Plugin {plugin_id!r} is not installed")
        return load_manifest(Path(rec["install_path"]))

    def list_installed(self) -> list[dict[str, Any]]:
        reg_plugins = self._read_registry().get("plugins") or {}
        return [dict(v) for v in reg_plugins.values()]


__all__ = [
    "DEFAULT_OFFICIAL_SOURCE",
    "INDEX_SCHEMA_VERSION",
    "MarketplaceManager",
    "validate_index",
]
