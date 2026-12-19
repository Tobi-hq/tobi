"""User theme CRUD, local wallpaper asset storage, and portable bundle export/import.

All files written by these helpers stay strictly inside ``~/.tobi/themes/`` and
``~/.tobi/themes/assets/`` with magic-byte verification, 50 MiB size enforcement,
and zero remote URLs or SVG wallpapers.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errors import INVALID_PARAMS, RpcError

if TYPE_CHECKING:
    from .themes import ThemeDefinition

_ASSETS_DIR_NAME = "assets"
_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_WALLPAPER_MAX_BYTES = 50 * 1024 * 1024  # 50 MiB
_EXPORT_TOTAL_ASSET_BYTES = 25 * 1024 * 1024  # 25 MiB cap for inline bundle export
_MIME_TO_EXT: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}


def sanitize_theme_slug(raw: str | None, fallback_name: str = "") -> str:
    """Normalize a user theme slug to safe filename characters."""
    text = str(raw or "").strip()
    if text.startswith("user:"):
        text = text[len("user:") :]
    slug = _SLUG_RE.sub("-", text).strip(".-").lower()
    if not slug and fallback_name:
        slug = _SLUG_RE.sub("-", fallback_name.strip()).strip(".-").lower()
    if not slug:
        slug = f"theme-{uuid.uuid4().hex[:8]}"
    return slug[:64]


def _decode_base64_payload(raw_b64: str) -> bytes:
    text = raw_b64.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    # Fast upper-bound check before decoding (~3/4 bytes per b64 char)
    if len(text) > int(_WALLPAPER_MAX_BYTES * 4 / 3) + 64:
        raise RpcError(
            INVALID_PARAMS,
            f"Wallpaper payload exceeds maximum size ({_WALLPAPER_MAX_BYTES} bytes)",
        )
    try:
        data = base64.b64decode(text, validate=True)
    except Exception:  # noqa: BLE001
        try:
            data = base64.b64decode(text)
        except Exception as exc:  # noqa: BLE001
            raise RpcError(INVALID_PARAMS, f"Invalid base64 wallpaper data: {exc}") from None
    if not data or len(data) > _WALLPAPER_MAX_BYTES:
        raise RpcError(
            INVALID_PARAMS,
            f"Wallpaper payload exceeds size limits (max {_WALLPAPER_MAX_BYTES} bytes)",
        )
    return data


def store_wallpaper_bytes(
    *,
    root: Path,
    raw_bytes: bytes,
    filename: str = "",
) -> tuple[str, str, str]:
    """Validate magic bytes and store a wallpaper binary under ``<root>/assets/``.

    Returns ``(rel_path, mime_type, kind)``.
    """
    from .themes import detect_wallpaper_magic

    if not raw_bytes or len(raw_bytes) > _WALLPAPER_MAX_BYTES:
        raise RpcError(
            INVALID_PARAMS,
            f"Wallpaper exceeds size limits (max {_WALLPAPER_MAX_BYTES} bytes)",
        )
    detected = detect_wallpaper_magic(raw_bytes[:16])
    if detected is None:
        raise RpcError(
            INVALID_PARAMS,
            "Unsupported wallpaper binary format (allowed: png, jpg, webp, avif, mp4, webm)",
        )
    mime_type, kind = detected
    ext = _MIME_TO_EXT.get(mime_type, ".bin")
    stem = _SLUG_RE.sub("-", Path(filename or "wallpaper").stem).strip(".-").lower()[:32] or "wp"
    digest = hashlib.sha256(raw_bytes).hexdigest()[:12]
    assets_dir = root.resolve() / _ASSETS_DIR_NAME
    assets_dir.mkdir(parents=True, exist_ok=True)
    dest_name = f"{stem}-{digest}{ext}"
    dest = (assets_dir / dest_name).resolve()
    dest.relative_to(assets_dir.resolve())
    if not dest.exists():
        tmp = assets_dir / f".{dest_name}.{uuid.uuid4().hex[:6]}.tmp"
        tmp.write_bytes(raw_bytes)
        tmp.replace(dest)
    return f"{_ASSETS_DIR_NAME}/{dest_name}", mime_type, kind


def write_user_theme_json(
    *,
    root: Path,
    payload: Mapping[str, Any],
) -> tuple[Path, ThemeDefinition]:
    """Validate and atomically write a user theme JSON file under ``<root>/<slug>.json``."""
    from .themes import (
        _clamp_blur,
        _clamp_opacity,
        _clamp_rotation_minutes,
        load_user_theme_file,
        validate_palette,
        validate_theme_tokens,
    )

    root_resolved = root.resolve()
    root_resolved.mkdir(parents=True, exist_ok=True)

    name = str(payload.get("name") or "").strip()
    if not name:
        raise RpcError(INVALID_PARAMS, "Theme name is required")
    appearance = str(payload.get("appearance") or "dark").strip().lower()
    if appearance not in ("light", "dark"):
        raise RpcError(INVALID_PARAMS, f"Invalid theme appearance {appearance!r}")

    slug = sanitize_theme_slug(payload.get("id") or payload.get("theme_id"), fallback_name=name)
    tokens = validate_theme_tokens(payload.get("tokens") or {})
    ansi = validate_palette(payload.get("ansi"), kind="ansi")
    syntax = validate_palette(payload.get("syntax"), kind="syntax")

    opacity = _clamp_opacity(payload.get("opacity", 0.22))
    blur = _clamp_blur(payload.get("blur", 0))
    glass = bool(payload.get("glass", False))
    raw_mode = str(payload.get("rotation_mode") or "fixed").strip().lower()
    rotation_mode = raw_mode if raw_mode in ("fixed", "sequential", "random") else "fixed"
    rotation_minutes = _clamp_rotation_minutes(payload.get("rotation_minutes", 30))

    raw_wallpapers = payload.get("wallpapers")
    wallpapers_clean: list[dict[str, Any]] = []
    if isinstance(raw_wallpapers, list):
        for item in raw_wallpapers:
            if not isinstance(item, Mapping):
                continue
            rel_file = str(item.get("file") or "").strip()
            if not rel_file:
                continue
            entry: dict[str, Any] = {"file": rel_file}
            label = str(item.get("label") or "").strip()
            if label:
                entry["label"] = label[:120]
            wallpapers_clean.append(entry)
    elif isinstance(payload.get("wallpaper"), Mapping):
        wp = payload["wallpaper"]
        rel_file = str(wp.get("file") or "").strip()
        if rel_file:
            wallpapers_clean.append({"file": rel_file})
            if payload.get("opacity") is None and wp.get("opacity") is not None:
                opacity = _clamp_opacity(wp.get("opacity"))
            if payload.get("blur") is None and wp.get("blur") is not None:
                blur = _clamp_blur(wp.get("blur"))
            if payload.get("glass") is None and wp.get("glass") is not None:
                glass = bool(wp.get("glass"))

    try:
        active_idx = int(payload.get("active_wallpaper_index", 0))
    except (TypeError, ValueError):
        active_idx = 0
    if not wallpapers_clean:
        active_idx = 0
    else:
        active_idx = max(0, min(len(wallpapers_clean) - 1, active_idx))

    doc: dict[str, Any] = {
        "id": slug,
        "name": name[:120],
        "appearance": appearance,
        "description": str(payload.get("description") or "").strip()[:400],
        "tokens": tokens,
        "opacity": opacity,
        "blur": blur,
        "glass": glass,
        "rotation_mode": rotation_mode,
        "rotation_minutes": rotation_minutes,
        "active_wallpaper_index": active_idx,
    }
    if ansi:
        doc["ansi"] = ansi
    if syntax:
        doc["syntax"] = syntax
    if wallpapers_clean:
        doc["wallpapers"] = wallpapers_clean
        doc["wallpaper"] = {
            "file": wallpapers_clean[active_idx]["file"],
            "opacity": opacity,
            "blur": blur,
            "glass": glass,
        }

    target = (root_resolved / f"{slug}.json").resolve()
    target.relative_to(root_resolved)

    # Validate before overwriting by staging into a temp file
    tmp = root_resolved / f".{slug}.{uuid.uuid4().hex[:6]}.tmp.json"
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        # Validate wallpapers & full schema against root_resolved
        load_user_theme_file(tmp)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(target)
    loaded = load_user_theme_file(target)
    return target, loaded


def cleanup_orphan_assets(root: Path, candidate_rel_files: list[str]) -> list[str]:
    """Delete unreferenced files in ``<root>/assets/`` that no other theme JSON references."""
    if not candidate_rel_files:
        return []
    root_resolved = root.resolve()
    assets_dir = (root_resolved / _ASSETS_DIR_NAME).resolve()
    if not assets_dir.is_dir():
        return []

    referenced: set[Path] = set()
    for json_file in root_resolved.glob("*.json"):
        if not json_file.is_file():
            continue
        try:
            raw = json.loads(json_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(raw, dict):
            continue
        wp = raw.get("wallpaper")
        if isinstance(wp, dict) and wp.get("file"):
            try:
                referenced.add((root_resolved / str(wp["file"])).resolve())
            except Exception:  # noqa: BLE001
                pass
        wps = raw.get("wallpapers")
        if isinstance(wps, list):
            for entry in wps:
                if isinstance(entry, dict) and entry.get("file"):
                    try:
                        referenced.add((root_resolved / str(entry["file"])).resolve())
                    except Exception:  # noqa: BLE001
                        pass

    removed: list[str] = []
    for rel in candidate_rel_files:
        try:
            cand = (root_resolved / rel).resolve()
            cand.relative_to(assets_dir)
        except Exception:  # noqa: BLE001
            continue
        if cand in referenced or not cand.is_file():
            continue
        cand.unlink(missing_ok=True)
        removed.append(rel)
    return removed


def build_export_bundle(
    theme: ThemeDefinition,
    *,
    include_assets: bool = True,
) -> dict[str, Any]:
    """Serialize a theme into a portable pure-data JSON bundle."""
    assets_out: dict[str, dict[str, str]] = {}
    skipped_assets: list[str] = []
    total_bytes = 0

    wallpapers_meta: list[dict[str, Any]] = []
    for entry in theme.wallpapers:
        item: dict[str, Any] = {"file": entry.file}
        if entry.label:
            item["label"] = entry.label
        wallpapers_meta.append(item)
        if include_assets and entry.abs_path and entry.file not in assets_out:
            p = Path(entry.abs_path)
            if p.is_file():
                size = p.stat().st_size
                if total_bytes + size <= _EXPORT_TOTAL_ASSET_BYTES:
                    raw = p.read_bytes()
                    total_bytes += size
                    assets_out[entry.file] = {
                        "mime_type": entry.mime_type,
                        "data_base64": base64.b64encode(raw).decode("ascii"),
                    }
                else:
                    skipped_assets.append(entry.file)

    theme_doc: dict[str, Any] = {
        "id": theme.theme_id or theme.id,
        "name": theme.name,
        "appearance": theme.appearance,
        "description": theme.description,
        "tokens": dict(theme.tokens),
        "opacity": theme.opacity,
        "blur": theme.blur,
        "glass": theme.glass,
        "rotation_mode": theme.rotation_mode,
        "rotation_minutes": theme.rotation_minutes,
        "active_wallpaper_index": theme.active_wallpaper_index,
    }
    if theme.ansi:
        theme_doc["ansi"] = dict(theme.ansi)
    if theme.syntax:
        theme_doc["syntax"] = dict(theme.syntax)
    if wallpapers_meta:
        theme_doc["wallpapers"] = wallpapers_meta

    return {
        "format": "tobi-theme-bundle",
        "version": 1,
        "theme": theme_doc,
        "assets": assets_out,
        "skipped_assets": skipped_assets,
    }


def import_theme_bundle(
    *,
    root: Path,
    bundle: Mapping[str, Any],
    overwrite: bool = False,
) -> tuple[Path, ThemeDefinition]:
    """Import either a ``tobi-theme-bundle`` or a plain pure-data theme JSON."""
    root_resolved = root.resolve()
    root_resolved.mkdir(parents=True, exist_ok=True)

    if bundle.get("format") == "tobi-theme-bundle" and isinstance(bundle.get("theme"), Mapping):
        raw_theme = dict(bundle["theme"])
        raw_assets = bundle.get("assets") if isinstance(bundle.get("assets"), Mapping) else {}
    else:
        raw_theme = dict(bundle)
        raw_assets = {}

    # Materialize embedded assets first with strict magic-byte validation
    asset_remap: dict[str, str] = {}
    for orig_rel, meta in raw_assets.items():
        if not isinstance(meta, Mapping):
            continue
        b64 = meta.get("data_base64")
        if not isinstance(b64, str) or not b64.strip():
            continue
        raw_bytes = _decode_base64_payload(b64)
        stored_rel, _, _ = store_wallpaper_bytes(
            root=root_resolved,
            raw_bytes=raw_bytes,
            filename=Path(str(orig_rel)).name,
        )
        asset_remap[str(orig_rel)] = stored_rel

    # Remap wallpaper file paths to stored assets (or drop missing ones cleanly)
    raw_wps = raw_theme.get("wallpapers")
    if isinstance(raw_wps, list):
        mapped_wps: list[dict[str, Any]] = []
        for entry in raw_wps:
            if not isinstance(entry, Mapping):
                continue
            orig_file = str(entry.get("file") or "").strip()
            if orig_file in asset_remap:
                new_entry = dict(entry)
                new_entry["file"] = asset_remap[orig_file]
                mapped_wps.append(new_entry)
            elif orig_file and (root_resolved / orig_file).is_file():
                mapped_wps.append(dict(entry))
        raw_theme["wallpapers"] = mapped_wps
        if not mapped_wps:
            raw_theme.pop("wallpaper", None)
    elif isinstance(raw_theme.get("wallpaper"), Mapping):
        orig_file = str(raw_theme["wallpaper"].get("file") or "").strip()
        if orig_file in asset_remap:
            wp_copy = dict(raw_theme["wallpaper"])
            wp_copy["file"] = asset_remap[orig_file]
            raw_theme["wallpaper"] = wp_copy
        elif not orig_file or not (root_resolved / orig_file).is_file():
            raw_theme.pop("wallpaper", None)

    base_slug = sanitize_theme_slug(
        raw_theme.get("id") or raw_theme.get("theme_id"),
        fallback_name=str(raw_theme.get("name") or "imported-theme"),
    )
    if not overwrite and (root_resolved / f"{base_slug}.json").exists():
        suffix = 2
        while (root_resolved / f"{base_slug}-{suffix}.json").exists():
            suffix += 1
        raw_theme["id"] = f"{base_slug}-{suffix}"
    else:
        raw_theme["id"] = base_slug

    if not str(raw_theme.get("name") or "").strip():
        raw_theme["name"] = raw_theme["id"]

    return write_user_theme_json(root=root_resolved, payload=raw_theme)
