"""Linux ``man``-style per-command Markdown documentation loader for ``/help <cmd>``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

_MAN_DIR = Path(__file__).resolve().parent

ALIASES: dict[str, str] = {
    "new": "clear",
    "reset": "clear",
    "fold": "compact",
    "checkpoint": "rewind",
    "undo": "rewind",
    "provider": "connect",
    "plugin": "plugins",
    "usage": "cost",
    "stats": "cost",
    "rc": "remote-control",
    "teleport": "remote-control",
    "quit": "exit",
}


def resolve_canonical_command(raw: str) -> str:
    """Strip leading slash, lowercase, and resolve known aliases."""
    token = (raw or "").strip().split(None, 1)[0].lstrip("/").lower()
    return ALIASES.get(token, token)


def load_man_page(
    command: str,
    fallback_meta: dict[str, Any] | None = None,
) -> tuple[str, str] | None:
    """Load the ``.md`` man page for ``command`` or synthesize one from metadata."""
    canonical = resolve_canonical_command(command)
    if not canonical or "/" in canonical or "\\" in canonical or ".." in canonical:
        return None
    md_path = _MAN_DIR / f"{canonical}.md"
    if md_path.is_file():
        return canonical, md_path.read_text(encoding="utf-8")

    if isinstance(fallback_meta, dict):
        name = "/" + str(fallback_meta.get("name") or canonical).lstrip("/")
        desc = str(fallback_meta.get("description") or "No description available.")
        aliases = [
            "/" + str(a).lstrip("/") for a in (fallback_meta.get("aliases") or []) if str(a).strip()
        ]
        scope = str(fallback_meta.get("scope") or "thread")
        category = str(fallback_meta.get("category") or "general")
        lines = [
            f"# {name}",
            "",
            "## Synopsis",
            f"`{name}`",
            "",
            "## Description",
            desc,
            "",
            "## Details",
            f"- Scope: `{scope}`",
            f"- Category: `{category}`",
        ]
        if aliases:
            lines.append(f"- Aliases: {', '.join(f'`{a}`' for a in aliases)}")
        return canonical, "\n".join(lines) + "\n"
    return None


__all__ = ["ALIASES", "load_man_page", "resolve_canonical_command"]
