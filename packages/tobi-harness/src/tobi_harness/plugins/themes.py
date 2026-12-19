"""Pure-data Theme plugin validation and registry (no Python host required).

Theme plugins declare ``[[capabilities.themes]]`` in ``tobi-plugin.toml``
pointing to JSON token bundles inside the plugin package. Tokens are strictly
validated against :data:`ALLOWED_THEME_TOKENS` and sanitized against unsafe CSS
constructs before being exposed to Tobi Desktop / Remote-Control clients.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from .manifest import PluginManifest, ThemeContributionSpec

PLUGIN_NOT_FOUND = getattr(_errors, "PLUGIN_NOT_FOUND", -32009)
PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

ALLOWED_THEME_TOKENS: frozenset[str] = frozenset(
    {
        "--primary",
        "--on-primary",
        "--primary-container",
        "--on-primary-container",
        "--secondary",
        "--on-secondary",
        "--secondary-container",
        "--on-secondary-container",
        "--tertiary",
        "--on-tertiary",
        "--tertiary-container",
        "--on-tertiary-container",
        "--error",
        "--on-error",
        "--error-container",
        "--on-error-container",
        "--background",
        "--on-background",
        "--surface",
        "--surface-dim",
        "--surface-bright",
        "--surface-container-lowest",
        "--surface-container-low",
        "--surface-container",
        "--surface-container-high",
        "--surface-container-highest",
        "--on-surface",
        "--surface-variant",
        "--on-surface-variant",
        "--outline",
        "--outline-variant",
        "--inverse-surface",
        "--inverse-on-surface",
        "--inverse-primary",
        "--diff-add",
        "--diff-add-bg",
        "--diff-add-hl",
        "--diff-del",
        "--diff-del-bg",
        "--diff-del-hl",
        "--status-running",
        "--hairline",
        "--ui-font-size",
        "--ui-font-scale",
        "--ui-code-font",
        "--radius-sm",
        "--radius-md",
        "--radius-lg",
    }
)

_UNSAFE_CSS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"url\s*\(", re.IGNORECASE),
    re.compile(r"expression\s*\(", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
    re.compile(r"vbscript\s*:", re.IGNORECASE),
    re.compile(r"data\s*:", re.IGNORECASE),
    re.compile(r"@import", re.IGNORECASE),
    re.compile(r"[;{}\n\r\x00]"),
    re.compile(r"/\*|\*/"),
)

_MAX_CSS_VALUE_LEN = 256
_PALETTE_KEY_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _validate_css_value(token_name: str, raw_val: Any) -> str:
    if not isinstance(raw_val, str):
        raise RpcError(
            INVALID_PARAMS,
            f"Theme token {token_name!r} value must be a string",
            {"token": token_name},
        )
    val = raw_val.strip()
    if not val or len(val) > _MAX_CSS_VALUE_LEN:
        raise RpcError(
            INVALID_PARAMS,
            f"Theme token {token_name!r} has empty or oversized CSS value",
            {"token": token_name},
        )
    for pat in _UNSAFE_CSS_PATTERNS:
        if pat.search(val):
            raise RpcError(
                INVALID_PARAMS,
                f"Theme token {token_name!r} contains unsafe CSS value",
                {"token": token_name},
            )
    return val


def validate_theme_tokens(tokens: Mapping[str, Any]) -> dict[str, str]:
    """Validate theme token names and sanitize CSS values."""
    if not isinstance(tokens, Mapping):
        raise RpcError(INVALID_PARAMS, "Theme tokens must be a JSON object")
    out: dict[str, str] = {}
    for key, val in tokens.items():
        if not isinstance(key, str) or key not in ALLOWED_THEME_TOKENS:
            raise RpcError(
                INVALID_PARAMS,
                f"Unknown or disallowed theme token: {key!r}",
                {"token": key},
            )
        out[key] = _validate_css_value(key, val)
    return out


def validate_palette(palette: Mapping[str, Any] | None, *, kind: str = "palette") -> dict[str, str]:
    """Validate optional ``ansi`` or ``syntax`` palette entries."""
    if palette is None:
        return {}
    if not isinstance(palette, Mapping):
        raise RpcError(INVALID_PARAMS, f"Theme {kind} must be a JSON object")
    out: dict[str, str] = {}
    for key, val in palette.items():
        if not isinstance(key, str) or not _PALETTE_KEY_RE.match(key):
            raise RpcError(
                INVALID_PARAMS,
                f"Invalid {kind} key: {key!r}",
                {"key": key, "kind": kind},
            )
        out[key] = _validate_css_value(f"{kind}.{key}", val)
    return out


DEFAULT_USER_THEMES_DIR = Path.home() / ".tobi" / "themes"
_USER_THEME_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_WALLPAPER_MAX_BYTES = 50 * 1024 * 1024  # 50 MiB
_WALLPAPER_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_AVIF_BRANDS = frozenset({b"avif", b"avis", b"mif1", b"msf1"})
_MP4_BRANDS = frozenset({b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"M4V ", b"qt  "})
_PREVIEW_TOKEN_KEYS: tuple[str, ...] = (
    "--primary",
    "--on-primary",
    "--background",
    "--surface",
    "--surface-container-low",
    "--surface-container",
    "--on-surface",
    "--on-surface-variant",
    "--hairline",
)


def detect_wallpaper_magic(head: bytes) -> tuple[str, Literal["image", "video"]] | None:
    """Identify allowed wallpaper MIME type strictly by file header magic bytes."""
    if len(head) >= 8 and head[:8] == b"\x89PNG\r\n\x1a\n":
        return ("image/png", "image")
    if len(head) >= 3 and head[:3] == b"\xff\xd8\xff":
        return ("image/jpeg", "image")
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ("image/webp", "image")
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _AVIF_BRANDS:
            return ("image/avif", "image")
        if brand in _MP4_BRANDS:
            return ("video/mp4", "video")
    if len(head) >= 4 and head[:4] == b"\x1a\x45\xdf\xa3":
        return ("video/webm", "video")
    return None


class ThemeWallpaperEntry(BaseModel):
    """A single validated local image or video wallpaper entry inside a theme."""

    model_config = ConfigDict(extra="ignore")

    file: str
    label: str = ""
    kind: Literal["image", "video"] = "image"
    mime_type: str = "image/png"
    url: str = ""
    abs_path: str = Field(default="", exclude=True)


class ThemeWallpaperSpec(BaseModel):
    """Controlled local-only wallpaper metadata attached to a pure-data theme."""

    model_config = ConfigDict(extra="ignore")

    file: str
    kind: Literal["image", "video"] = "image"
    mime_type: str = "image/png"
    opacity: float = Field(default=0.22, ge=0.0, le=1.0)
    blur: int = Field(default=0, ge=0, le=40)
    glass: bool = False
    url: str = ""
    abs_path: str = Field(default="", exclude=True)


def _validate_local_wallpaper_file(
    rel_file: str,
    *,
    base_dir: Path,
) -> tuple[Path, str, Literal["image", "video"]]:
    """Validate that ``rel_file`` is a safe relative local file with allowed magic bytes."""
    rel_file = rel_file.strip()
    if not rel_file:
        raise RpcError(INVALID_PARAMS, "Theme wallpaper.file is required")
    if _WALLPAPER_URL_SCHEME_RE.match(rel_file) or rel_file.startswith(("//", "/", "\\")):
        raise RpcError(
            INVALID_PARAMS,
            "Theme wallpaper.file must be a relative local path (remote URLs are forbidden)",
        )
    if rel_file.lower().endswith((".svg", ".svgz")):
        raise RpcError(INVALID_PARAMS, "SVG wallpapers are not allowed")

    target = _resolve_within_dir(base_dir, rel_file)
    if not target.is_file():
        raise RpcError(INVALID_PARAMS, f"Wallpaper file not found: {rel_file!r}")
    size = target.stat().st_size
    if size <= 0 or size > _WALLPAPER_MAX_BYTES:
        raise RpcError(
            INVALID_PARAMS,
            f"Wallpaper file {rel_file!r} exceeds size limits (max {_WALLPAPER_MAX_BYTES} bytes)",
        )
    with target.open("rb") as fh:
        head = fh.read(16)
    detected = detect_wallpaper_magic(head)
    if detected is None:
        raise RpcError(
            INVALID_PARAMS,
            f"Unsupported wallpaper binary format for {rel_file!r} "
            "(allowed magic headers: png, jpg, webp, avif, mp4, webm)",
        )
    mime_type, kind = detected
    return target, mime_type, kind


def _clamp_opacity(raw: Any, default: float = 0.22) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        val = default
    return max(0.0, min(1.0, val))


def _clamp_blur(raw: Any, default: int = 0) -> int:
    try:
        val = int(round(float(raw)))
    except (TypeError, ValueError):
        val = default
    return max(0, min(40, val))


def _clamp_rotation_minutes(raw: Any, default: int = 30) -> int:
    try:
        val = int(round(float(raw)))
    except (TypeError, ValueError):
        val = default
    return max(1, min(1440, val))


def validate_wallpaper_spec(
    raw_wallpaper: Any,
    *,
    base_dir: Path,
    full_theme_id: str,
) -> ThemeWallpaperSpec | None:
    """Validate optional single ``wallpaper`` config: local relative file + magic-byte check."""
    if raw_wallpaper is None:
        return None
    if not isinstance(raw_wallpaper, Mapping):
        raise RpcError(INVALID_PARAMS, "Theme wallpaper must be a JSON object")

    rel_file = str(raw_wallpaper.get("file") or "").strip()
    target, mime_type, kind = _validate_local_wallpaper_file(rel_file, base_dir=base_dir)
    opacity = _clamp_opacity(raw_wallpaper.get("opacity", 0.22))
    blur = _clamp_blur(raw_wallpaper.get("blur", 0))
    glass = bool(raw_wallpaper.get("glass", False))
    url = f"/theme-wallpaper/{quote(full_theme_id, safe='')}"
    return ThemeWallpaperSpec(
        file=rel_file,
        kind=kind,
        mime_type=mime_type,
        opacity=opacity,
        blur=blur,
        glass=glass,
        url=url,
        abs_path=str(target),
    )


def validate_theme_wallpapers(
    raw: Mapping[str, Any],
    *,
    base_dir: Path,
    full_theme_id: str,
) -> tuple[
    ThemeWallpaperSpec | None,
    list[ThemeWallpaperEntry],
    int,
    Literal["fixed", "sequential", "random"],
    int,
    float,
    int,
    bool,
]:
    """Validate both multi-wallpaper ``wallpapers`` and legacy single ``wallpaper`` fields."""
    raw_single = raw.get("wallpaper")
    raw_list = raw.get("wallpapers")

    single_map = raw_single if isinstance(raw_single, Mapping) else {}
    opacity = _clamp_opacity(
        raw.get("opacity") if raw.get("opacity") is not None else single_map.get("opacity", 0.22)
    )
    blur = _clamp_blur(
        raw.get("blur") if raw.get("blur") is not None else single_map.get("blur", 0)
    )
    glass = bool(
        raw.get("glass") if raw.get("glass") is not None else single_map.get("glass", False)
    )

    raw_mode = str(raw.get("rotation_mode") or "fixed").strip().lower()
    rotation_mode: Literal["fixed", "sequential", "random"] = (
        raw_mode if raw_mode in ("fixed", "sequential", "random") else "fixed"  # type: ignore[assignment]
    )
    rotation_minutes = _clamp_rotation_minutes(raw.get("rotation_minutes", 30))

    entries: list[ThemeWallpaperEntry] = []
    encoded_id = quote(full_theme_id, safe="")

    if isinstance(raw_list, list) and len(raw_list) > 0:
        for idx, item in enumerate(raw_list):
            if not isinstance(item, Mapping):
                raise RpcError(INVALID_PARAMS, f"Theme wallpapers[{idx}] must be a JSON object")
            rel_file = str(item.get("file") or "").strip()
            target, mime_type, kind = _validate_local_wallpaper_file(rel_file, base_dir=base_dir)
            label = str(item.get("label") or Path(rel_file).name).strip()[:120]
            entries.append(
                ThemeWallpaperEntry(
                    file=rel_file,
                    label=label,
                    kind=kind,
                    mime_type=mime_type,
                    url=f"/theme-wallpaper/{encoded_id}/{idx}",
                    abs_path=str(target),
                )
            )
    elif raw_single is not None:
        spec = validate_wallpaper_spec(
            raw_single,
            base_dir=base_dir,
            full_theme_id=full_theme_id,
        )
        if spec is not None:
            entries.append(
                ThemeWallpaperEntry(
                    file=spec.file,
                    label=Path(spec.file).name,
                    kind=spec.kind,
                    mime_type=spec.mime_type,
                    url=f"/theme-wallpaper/{encoded_id}/0",
                    abs_path=spec.abs_path,
                )
            )

    if not entries:
        return None, [], 0, rotation_mode, rotation_minutes, opacity, blur, glass

    raw_idx = raw.get("active_wallpaper_index", 0)
    try:
        active_idx = int(raw_idx)
    except (TypeError, ValueError):
        active_idx = 0
    if active_idx < 0 or active_idx >= len(entries):
        active_idx = 0

    active_entry = entries[active_idx]
    active_spec = ThemeWallpaperSpec(
        file=active_entry.file,
        kind=active_entry.kind,
        mime_type=active_entry.mime_type,
        opacity=opacity,
        blur=blur,
        glass=glass,
        url=f"/theme-wallpaper/{encoded_id}",
        abs_path=active_entry.abs_path,
    )
    return (
        active_spec,
        entries,
        active_idx,
        rotation_mode,
        rotation_minutes,
        opacity,
        blur,
        glass,
    )


class ThemeDefinition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    theme_id: str = ""
    plugin_id: str = ""
    name: str
    appearance: Literal["light", "dark"] = "dark"
    description: str = ""
    source: Literal["plugin", "user"] = "plugin"
    removable: bool = False
    file_path: str = Field(default="", exclude=True)
    wallpaper: ThemeWallpaperSpec | None = None
    wallpapers: list[ThemeWallpaperEntry] = Field(default_factory=list)
    active_wallpaper_index: int = 0
    rotation_mode: Literal["fixed", "sequential", "random"] = "fixed"
    rotation_minutes: int = 30
    opacity: float = 0.22
    blur: int = 0
    glass: bool = False
    tokens: dict[str, str] = Field(default_factory=dict)
    ansi: dict[str, str] = Field(default_factory=dict)
    syntax: dict[str, str] = Field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        preview_tokens = {k: self.tokens[k] for k in _PREVIEW_TOKEN_KEYS if k in self.tokens}
        return {
            "id": self.id,
            "theme_id": self.theme_id or self.id,
            "plugin_id": self.plugin_id,
            "name": self.name,
            "appearance": self.appearance,
            "description": self.description,
            "source": self.source,
            "removable": self.removable,
            "wallpaper": self.wallpaper.model_dump() if self.wallpaper is not None else None,
            "wallpapers": [w.model_dump() for w in self.wallpapers],
            "active_wallpaper_index": self.active_wallpaper_index,
            "rotation_mode": self.rotation_mode,
            "rotation_minutes": self.rotation_minutes,
            "opacity": self.opacity,
            "blur": self.blur,
            "glass": self.glass,
            "preview_tokens": preview_tokens,
            "token_count": len(self.tokens),
        }


def _resolve_within_dir(plugin_dir: Path, rel_path: str) -> Path:
    root = plugin_dir.resolve()
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise RpcError(
            INVALID_PARAMS,
            f"Theme file {rel_path!r} escapes plugin directory",
            {"file": rel_path},
        ) from None
    return target


def load_theme_contribution(
    manifest: PluginManifest,
    plugin_dir: Path,
    contrib: ThemeContributionSpec,
) -> ThemeDefinition:
    """Load and validate a single ``[[capabilities.themes]]`` JSON file."""
    path = _resolve_within_dir(plugin_dir, contrib.file)
    if not path.is_file():
        raise RpcError(
            INVALID_PARAMS,
            f"Theme file not found: {contrib.file!r} for plugin {manifest.plugin_id!r}",
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RpcError(
            INVALID_PARAMS,
            f"Failed to parse theme file {contrib.file!r}: {exc}",
        ) from None
    if not isinstance(raw, dict):
        raise RpcError(INVALID_PARAMS, f"Theme file {contrib.file!r} must contain a JSON object")

    tokens = validate_theme_tokens(raw.get("tokens") or {})
    ansi = validate_palette(raw.get("ansi"), kind="ansi")
    syntax = validate_palette(raw.get("syntax"), kind="syntax")
    appearance = raw.get("appearance") or contrib.appearance
    if appearance not in ("light", "dark"):
        raise RpcError(INVALID_PARAMS, f"Invalid theme appearance {appearance!r}")

    full_id = f"{manifest.plugin_id}:{contrib.id}"
    (
        wallpaper,
        wallpapers,
        active_idx,
        rotation_mode,
        rotation_minutes,
        opacity,
        blur,
        glass,
    ) = validate_theme_wallpapers(
        raw,
        base_dir=plugin_dir,
        full_theme_id=full_id,
    )
    return ThemeDefinition(
        id=full_id,
        theme_id=contrib.id,
        plugin_id=manifest.plugin_id,
        name=str(contrib.name or raw.get("name") or contrib.id),
        appearance=appearance,
        description=str(contrib.description or raw.get("description") or ""),
        source="plugin",
        removable=False,
        wallpaper=wallpaper,
        wallpapers=wallpapers,
        active_wallpaper_index=active_idx,
        rotation_mode=rotation_mode,
        rotation_minutes=rotation_minutes,
        opacity=opacity,
        blur=blur,
        glass=glass,
        tokens=tokens,
        ansi=ansi,
        syntax=syntax,
    )


def load_user_theme_file(path: Path) -> ThemeDefinition:
    """Load and strictly validate a user pure-data theme JSON file under ``~/.tobi/themes/``."""
    resolved = path.resolve()
    if not resolved.is_file():
        raise RpcError(INVALID_PARAMS, f"User theme file not found: {path.name!r}")
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RpcError(
            INVALID_PARAMS,
            f"Failed to parse user theme file {path.name!r}: {exc}",
        ) from None
    if not isinstance(raw, dict):
        raise RpcError(INVALID_PARAMS, f"User theme file {path.name!r} must contain a JSON object")

    tokens = validate_theme_tokens(raw.get("tokens") or {})
    ansi = validate_palette(raw.get("ansi"), kind="ansi")
    syntax = validate_palette(raw.get("syntax"), kind="syntax")
    appearance = raw.get("appearance") or "dark"
    if appearance not in ("light", "dark"):
        raise RpcError(INVALID_PARAMS, f"Invalid user theme appearance {appearance!r}")

    raw_slug = str(raw.get("id") or path.stem).strip()
    if raw_slug.startswith("user:"):
        raw_slug = raw_slug[len("user:") :]
    slug = _USER_THEME_SLUG_RE.sub("-", raw_slug).strip("-") or path.stem
    full_id = f"user:{slug}"
    (
        wallpaper,
        wallpapers,
        active_idx,
        rotation_mode,
        rotation_minutes,
        opacity,
        blur,
        glass,
    ) = validate_theme_wallpapers(
        raw,
        base_dir=resolved.parent,
        full_theme_id=full_id,
    )
    return ThemeDefinition(
        id=full_id,
        theme_id=slug,
        plugin_id="user",
        name=str(raw.get("name") or slug),
        appearance=appearance,
        description=str(raw.get("description") or ""),
        source="user",
        removable=True,
        file_path=str(resolved),
        wallpaper=wallpaper,
        wallpapers=wallpapers,
        active_wallpaper_index=active_idx,
        rotation_mode=rotation_mode,
        rotation_minutes=rotation_minutes,
        opacity=opacity,
        blur=blur,
        glass=glass,
        tokens=tokens,
        ansi=ansi,
        syntax=syntax,
    )


class ThemeRegistry:
    """Registry of pure-data themes from enabled plugins and ``~/.tobi/themes/`` plus live overrides."""

    def __init__(self, *, user_themes_dir: str | Path | None = None) -> None:
        self._themes: dict[str, ThemeDefinition] = {}
        self._by_short_id: dict[str, str] = {}
        self._overrides: dict[str, str] = {}
        self._user_themes_dir: Path = (
            Path(user_themes_dir) if user_themes_dir is not None else DEFAULT_USER_THEMES_DIR
        )

    def clear(self) -> None:
        self._themes.clear()
        self._by_short_id.clear()

    def register_plugin_themes(
        self, manifest: PluginManifest, plugin_dir: str | Path
    ) -> list[ThemeDefinition]:
        """Load and register all themes declared by ``manifest``."""
        self.unregister_plugin(manifest.plugin_id)
        if not manifest.capabilities.themes:
            return []
        base = Path(plugin_dir)
        loaded: list[ThemeDefinition] = []
        for contrib in manifest.capabilities.themes:
            theme = load_theme_contribution(manifest, base, contrib)
            self._themes[theme.id] = theme
            self._by_short_id.setdefault(contrib.id, theme.id)
            loaded.append(theme)
        return loaded

    def unregister_plugin(self, plugin_id: str) -> None:
        removed_ids = [tid for tid, t in self._themes.items() if t.plugin_id == plugin_id]
        for tid in removed_ids:
            self._themes.pop(tid, None)
        self._by_short_id = {
            short: full for short, full in self._by_short_id.items() if full in self._themes
        }

    def register_user_themes(
        self, user_themes_dir: str | Path | None = None
    ) -> list[ThemeDefinition]:
        """Scan and register validated pure-data JSON themes from ``~/.tobi/themes/*.json``."""
        root = Path(user_themes_dir) if user_themes_dir is not None else self._user_themes_dir
        if not root.is_dir():
            return []
        loaded: list[ThemeDefinition] = []
        for candidate in sorted(root.glob("*.json")):
            if not candidate.is_file():
                continue
            try:
                theme = load_user_theme_file(candidate)
            except Exception:  # noqa: BLE001
                continue
            self._themes[theme.id] = theme
            self._by_short_id.setdefault(theme.theme_id, theme.id)
            loaded.append(theme)
        return loaded

    def sync_from_installed(
        self,
        entries: Iterable[tuple[PluginManifest, str | Path] | Mapping[str, Any]],
        *,
        user_themes_dir: str | Path | None = None,
    ) -> list[dict[str, Any]]:
        """Rebuild registry from enabled installed plugins and user themes directory."""
        self.clear()
        for entry in entries:
            if isinstance(entry, tuple):
                manifest, pdir = entry
                self.register_plugin_themes(manifest, pdir)
            elif isinstance(entry, Mapping):
                if entry.get("enabled", True) is False:
                    continue
                manifest_obj = entry.get("manifest")
                pdir = entry.get("plugin_dir") or entry.get("install_dir") or entry.get("path")
                if isinstance(manifest_obj, PluginManifest) and pdir:
                    self.register_plugin_themes(manifest_obj, pdir)
        self.register_user_themes(user_themes_dir)
        return self.list_themes()

    def delete_user_theme(
        self,
        theme_id: str,
        *,
        user_themes_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Delete a removable user theme JSON file strictly inside ``~/.tobi/themes/``."""
        theme = self._themes.get(theme_id)
        if theme is None and theme_id in self._by_short_id:
            theme = self._themes.get(self._by_short_id[theme_id])
        if theme is None:
            raise RpcError(
                PLUGIN_NOT_FOUND,
                f"Unknown theme_id: {theme_id!r}",
                {"theme_id": theme_id},
            )
        if theme.source != "user" or not theme.removable or not theme.file_path:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Theme {theme.id!r} cannot be deleted (only user themes under ~/.tobi/themes/ are removable)",
                {"theme_id": theme.id, "source": theme.source},
            )
        root = (
            Path(user_themes_dir) if user_themes_dir is not None else self._user_themes_dir
        ).resolve()
        target = Path(theme.file_path).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Theme file for {theme.id!r} is outside the user themes directory",
                {"theme_id": theme.id},
            ) from None
        if target.suffix.lower() != ".json":
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Refusing to delete non-JSON theme file for {theme.id!r}",
                {"theme_id": theme.id},
            )
        candidate_assets = [w.file for w in theme.wallpapers]
        if theme.wallpaper and theme.wallpaper.file not in candidate_assets:
            candidate_assets.append(theme.wallpaper.file)
        target.unlink(missing_ok=True)
        from .theme_storage import cleanup_orphan_assets

        removed_assets = cleanup_orphan_assets(root, candidate_assets)
        self._themes.pop(theme.id, None)
        self._by_short_id = {
            short: full for short, full in self._by_short_id.items() if full in self._themes
        }
        return {
            "deleted": True,
            "theme_id": theme.id,
            "appearance": theme.appearance,
            "removed_assets": removed_assets,
        }

    def save_user_theme(
        self,
        payload: Mapping[str, Any],
        *,
        user_themes_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Create or update a pure-data user theme JSON under ``~/.tobi/themes/``."""
        from .theme_storage import write_user_theme_json

        root = Path(user_themes_dir) if user_themes_dir is not None else self._user_themes_dir
        _, loaded = write_user_theme_json(root=root, payload=payload)
        self._themes[loaded.id] = loaded
        self._by_short_id[loaded.theme_id] = loaded.id
        return {
            "theme": loaded.model_dump(),
            "summary": loaded.summary(),
        }

    def add_wallpaper_asset(
        self,
        *,
        theme_id: str | None = None,
        filename: str = "",
        data_base64: str,
        label: str = "",
        user_themes_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Store a magic-byte-verified local wallpaper asset and optionally attach it to a user theme."""
        from .theme_storage import (
            _decode_base64_payload,
            store_wallpaper_bytes,
            write_user_theme_json,
        )

        root = Path(user_themes_dir) if user_themes_dir is not None else self._user_themes_dir
        raw_bytes = _decode_base64_payload(data_base64)
        rel_path, mime_type, kind = store_wallpaper_bytes(
            root=root,
            raw_bytes=raw_bytes,
            filename=filename,
        )
        entry_label = (label or Path(filename or rel_path).name).strip()[:120]
        updated_theme: dict[str, Any] | None = None
        if theme_id:
            existing = self._themes.get(theme_id)
            if existing is None and theme_id in self._by_short_id:
                existing = self._themes.get(self._by_short_id[theme_id])
            if existing is None:
                raise RpcError(PLUGIN_NOT_FOUND, f"Unknown theme_id: {theme_id!r}")
            if existing.source != "user":
                raise RpcError(
                    PLUGIN_PERMISSION_DENIED,
                    f"Theme {existing.id!r} is read-only; duplicate it to edit wallpapers",
                )
            wps = [{"file": w.file, "label": w.label} for w in existing.wallpapers]
            wps.append({"file": rel_path, "label": entry_label})
            payload: dict[str, Any] = {
                "id": existing.theme_id,
                "name": existing.name,
                "appearance": existing.appearance,
                "description": existing.description,
                "tokens": dict(existing.tokens),
                "ansi": dict(existing.ansi),
                "syntax": dict(existing.syntax),
                "wallpapers": wps,
                "active_wallpaper_index": len(wps) - 1,
                "rotation_mode": existing.rotation_mode,
                "rotation_minutes": existing.rotation_minutes,
                "opacity": existing.opacity,
                "blur": existing.blur,
                "glass": existing.glass,
            }
            _, loaded = write_user_theme_json(root=root, payload=payload)
            self._themes[loaded.id] = loaded
            self._by_short_id[loaded.theme_id] = loaded.id
            updated_theme = loaded.model_dump()
        return {
            "file": rel_path,
            "label": entry_label,
            "kind": kind,
            "mime_type": mime_type,
            "theme": updated_theme,
        }

    def remove_wallpaper_asset(
        self,
        theme_id: str,
        *,
        index: int | None = None,
        file: str | None = None,
        user_themes_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Remove a wallpaper entry from a user theme and clean up orphan asset files."""
        from .theme_storage import cleanup_orphan_assets, write_user_theme_json

        root = Path(user_themes_dir) if user_themes_dir is not None else self._user_themes_dir
        existing = self._themes.get(theme_id)
        if existing is None and theme_id in self._by_short_id:
            existing = self._themes.get(self._by_short_id[theme_id])
        if existing is None:
            raise RpcError(PLUGIN_NOT_FOUND, f"Unknown theme_id: {theme_id!r}")
        if existing.source != "user":
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Theme {existing.id!r} is read-only; duplicate it to edit wallpapers",
            )
        wps = [{"file": w.file, "label": w.label} for w in existing.wallpapers]
        removed_files: list[str] = []
        if index is not None:
            if not (0 <= index < len(wps)):
                raise RpcError(INVALID_PARAMS, f"Wallpaper index out of range: {index}")
            removed = wps.pop(index)
            removed_files.append(removed["file"])
        elif file:
            kept: list[dict[str, str]] = []
            for item in wps:
                if item["file"] == file and not removed_files:
                    removed_files.append(item["file"])
                else:
                    kept.append(item)
            if not removed_files:
                raise RpcError(INVALID_PARAMS, f"Wallpaper file not found in theme: {file!r}")
            wps = kept
        else:
            raise RpcError(INVALID_PARAMS, "Either index or file is required")

        next_active = existing.active_wallpaper_index
        if not wps:
            next_active = 0
        elif index is not None and next_active >= len(wps):
            next_active = len(wps) - 1
        elif index is not None and index < next_active:
            next_active = max(0, next_active - 1)

        payload: dict[str, Any] = {
            "id": existing.theme_id,
            "name": existing.name,
            "appearance": existing.appearance,
            "description": existing.description,
            "tokens": dict(existing.tokens),
            "ansi": dict(existing.ansi),
            "syntax": dict(existing.syntax),
            "wallpapers": wps,
            "active_wallpaper_index": next_active,
            "rotation_mode": existing.rotation_mode,
            "rotation_minutes": existing.rotation_minutes,
            "opacity": existing.opacity,
            "blur": existing.blur,
            "glass": existing.glass,
        }
        _, loaded = write_user_theme_json(root=root, payload=payload)
        self._themes[loaded.id] = loaded
        self._by_short_id[loaded.theme_id] = loaded.id
        cleaned = cleanup_orphan_assets(root, removed_files)
        return {
            "theme": loaded.model_dump(),
            "removed_files": removed_files,
            "cleaned_assets": cleaned,
        }

    def export_theme(
        self,
        theme_id: str,
        *,
        include_assets: bool = True,
    ) -> dict[str, Any]:
        """Export a theme into a portable pure-data JSON bundle."""
        from .theme_storage import build_export_bundle

        theme = self._themes.get(theme_id)
        if theme is None and theme_id in self._by_short_id:
            theme = self._themes.get(self._by_short_id[theme_id])
        if theme is None:
            raise RpcError(PLUGIN_NOT_FOUND, f"Unknown theme_id: {theme_id!r}")
        return build_export_bundle(theme, include_assets=include_assets)

    def import_theme(
        self,
        bundle: Mapping[str, Any],
        *,
        overwrite: bool = False,
        user_themes_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Import a portable pure-data theme bundle or JSON object into ``~/.tobi/themes/``."""
        from .theme_storage import import_theme_bundle

        root = Path(user_themes_dir) if user_themes_dir is not None else self._user_themes_dir
        _, loaded = import_theme_bundle(root=root, bundle=bundle, overwrite=overwrite)
        self._themes[loaded.id] = loaded
        self._by_short_id[loaded.theme_id] = loaded.id
        return {
            "theme": loaded.model_dump(),
            "summary": loaded.summary(),
        }

    def list_themes(self) -> list[dict[str, Any]]:
        return [self._themes[k].summary() for k in sorted(self._themes.keys())]

    def get_theme(self, theme_id: str) -> dict[str, Any]:
        theme = self._themes.get(theme_id)
        if theme is None and theme_id in self._by_short_id:
            theme = self._themes.get(self._by_short_id[theme_id])
        if theme is None:
            raise RpcError(
                PLUGIN_NOT_FOUND,
                f"Unknown theme_id: {theme_id!r}",
                {"theme_id": theme_id},
            )
        return theme.model_dump()

    def validate_override(
        self,
        tokens: Mapping[str, Any],
        *,
        plugin_id: str | None = None,
        has_permission: bool = True,
    ) -> dict[str, str]:
        if plugin_id is not None and not has_permission:
            raise RpcError(
                PLUGIN_PERMISSION_DENIED,
                f"Plugin {plugin_id!r} lacks permission 'theme_override'",
                {"plugin_id": plugin_id},
            )
        return validate_theme_tokens(tokens)

    def set_override(
        self,
        tokens: Mapping[str, Any],
        *,
        plugin_id: str | None = None,
        has_permission: bool = True,
        replace: bool = False,
    ) -> dict[str, str]:
        validated = self.validate_override(
            tokens, plugin_id=plugin_id, has_permission=has_permission
        )
        if replace:
            self._overrides = dict(validated)
        else:
            self._overrides.update(validated)
        return dict(self._overrides)

    def get_overrides(self) -> dict[str, str]:
        return dict(self._overrides)

    def get_wallpaper_file(
        self,
        theme_id: str,
        *,
        index: int | None = None,
    ) -> tuple[Path, str] | None:
        """Resolve validated local wallpaper ``(path, mime_type)`` for ``theme_id``."""
        theme = self._themes.get(theme_id)
        if theme is None and theme_id in self._by_short_id:
            theme = self._themes.get(self._by_short_id[theme_id])
        if theme is None:
            return None
        if index is not None:
            if not (0 <= index < len(theme.wallpapers)):
                return None
            entry = theme.wallpapers[index]
            if not entry.abs_path:
                return None
            target = Path(entry.abs_path)
            if not target.is_file():
                return None
            return (target, entry.mime_type)
        if theme.wallpaper is None or not theme.wallpaper.abs_path:
            return None
        target = Path(theme.wallpaper.abs_path)
        if not target.is_file():
            return None
        return (target, theme.wallpaper.mime_type)

    def clear_overrides(self) -> None:
        self._overrides.clear()


__all__ = [
    "ALLOWED_THEME_TOKENS",
    "DEFAULT_USER_THEMES_DIR",
    "ThemeDefinition",
    "ThemeWallpaperEntry",
    "ThemeWallpaperSpec",
    "ThemeRegistry",
    "detect_wallpaper_magic",
    "validate_theme_tokens",
    "validate_palette",
    "validate_wallpaper_spec",
    "validate_theme_wallpapers",
    "load_theme_contribution",
    "load_user_theme_file",
]
