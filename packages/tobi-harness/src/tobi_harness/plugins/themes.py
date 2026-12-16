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


class ThemeDefinition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    theme_id: str = ""
    plugin_id: str = ""
    name: str
    appearance: Literal["light", "dark"] = "dark"
    description: str = ""
    tokens: dict[str, str] = Field(default_factory=dict)
    ansi: dict[str, str] = Field(default_factory=dict)
    syntax: dict[str, str] = Field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "theme_id": self.theme_id or self.id,
            "plugin_id": self.plugin_id,
            "name": self.name,
            "appearance": self.appearance,
            "description": self.description,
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
    return ThemeDefinition(
        id=full_id,
        theme_id=contrib.id,
        plugin_id=manifest.plugin_id,
        name=str(contrib.name or raw.get("name") or contrib.id),
        appearance=appearance,
        description=str(contrib.description or raw.get("description") or ""),
        tokens=tokens,
        ansi=ansi,
        syntax=syntax,
    )


class ThemeRegistry:
    """Registry of pure-data themes from enabled plugins plus validated live overrides."""

    def __init__(self) -> None:
        self._themes: dict[str, ThemeDefinition] = {}
        self._by_short_id: dict[str, str] = {}
        self._overrides: dict[str, str] = {}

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

    def sync_from_installed(
        self,
        entries: Iterable[tuple[PluginManifest, str | Path] | Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        """Rebuild registry from enabled installed plugins."""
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
        return self.list_themes()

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

    def clear_overrides(self) -> None:
        self._overrides.clear()


__all__ = [
    "ALLOWED_THEME_TOKENS",
    "ThemeDefinition",
    "ThemeRegistry",
    "validate_theme_tokens",
    "validate_palette",
    "load_theme_contribution",
]
