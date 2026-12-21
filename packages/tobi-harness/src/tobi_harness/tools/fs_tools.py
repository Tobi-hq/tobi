"""Core path confinement, ToolResult, and pure-Python read_file."""

from __future__ import annotations

import base64
import hashlib
import io
import itertools
import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import path_outside

MAX_READ_BYTES = 2_000_000
MAX_IMAGE_BYTES = 10 * 1024 * 1024
DEFAULT_READ_MAX_LINES = 400
_EXOTIC_LINE_SEPS = ("\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


def detect_image_magic(data: bytes) -> str | None:
    """Detect supported raster image MIME type by file magic bytes (SVG/HTML rejected)."""
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(data) >= 6 and data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_image_dimensions(data: bytes, mime_type: str) -> tuple[int, int] | None:
    """Best-effort pure-Python ``(width, height)`` parser for PNG/JPEG/GIF/WEBP."""
    try:
        if mime_type == "image/png" and len(data) >= 24 and data[12:16] == b"IHDR":
            w, h = struct.unpack(">II", data[16:24])
            return (w, h) if w > 0 and h > 0 else None
        if mime_type == "image/gif" and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
            return (w, h) if w > 0 and h > 0 else None
        if mime_type == "image/webp" and len(data) >= 30:
            chunk = data[12:16]
            if chunk == b"VP8X":
                w = 1 + int.from_bytes(data[24:27], "little")
                h = 1 + int.from_bytes(data[27:30], "little")
                return (w, h)
            if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
                w, h = struct.unpack("<HH", data[26:30])
                return (w & 0x3FFF, h & 0x3FFF)
            if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
                bits = int.from_bytes(data[21:25], "little")
                w = (bits & 0x3FFF) + 1
                h = ((bits >> 14) & 0x3FFF) + 1
                return (w, h)
        if mime_type == "image/jpeg" and len(data) >= 4:
            pos = 2
            n = len(data)
            while pos + 4 <= n:
                if data[pos] != 0xFF:
                    pos += 1
                    continue
                while pos < n and data[pos] == 0xFF:
                    pos += 1
                if pos >= n:
                    break
                marker = data[pos]
                pos += 1
                if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                    continue
                if pos + 2 > n:
                    break
                seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
                if seg_len < 2 or pos + seg_len > n:
                    break
                if marker in (
                    0xC0,
                    0xC1,
                    0xC2,
                    0xC3,
                    0xC5,
                    0xC6,
                    0xC7,
                    0xC9,
                    0xCA,
                    0xCB,
                    0xCD,
                    0xCE,
                    0xCF,
                ):
                    if seg_len >= 7:
                        h, w = struct.unpack(">HH", data[pos + 3 : pos + 7])
                        return (w, h) if w > 0 and h > 0 else None
                    break
                pos += seg_len
    except Exception:  # noqa: BLE001
        return None
    return None


def _format_byte_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


@dataclass
class ToolResult:
    """Uniform tool execution result recorded structurally into ``TurnMeta``."""

    ok: bool
    output: str = ""
    error: str | None = None
    exit_code: int = 0
    tool_name: str = ""
    is_edit: bool = False
    file_paths: list[str] | None = None
    raw_stdout: str = ""
    cards: list[dict[str, Any]] | None = None
    images: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the tool outcome for RPC items and structural TurnMeta.

        Raw image base64 payloads are intentionally omitted from ``to_dict()``
        so RPC event streams and SQLite logs stay lightweight; only compact
        metadata is emitted in ``images_meta``.
        """
        out: dict[str, Any] = {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "exit_code": self.exit_code,
            "tool_name": self.tool_name,
            "is_edit": self.is_edit,
            "file_paths": list(self.file_paths or []),
        }
        if self.cards:
            out["cards"] = self.cards
        if self.images:
            meta_list: list[dict[str, Any]] = []
            for img in self.images:
                if not isinstance(img, dict):
                    continue
                entry: dict[str, Any] = {
                    "mime_type": str(img.get("mime_type") or "image/png"),
                }
                if img.get("name"):
                    entry["name"] = str(img["name"])
                if img.get("path"):
                    entry["path"] = str(img["path"])
                if isinstance(img.get("bytes"), int):
                    entry["bytes"] = img["bytes"]
                if isinstance(img.get("width"), int) and isinstance(img.get("height"), int):
                    entry["width"] = img["width"]
                    entry["height"] = img["height"]
                meta_list.append(entry)
            if meta_list:
                out["images_meta"] = meta_list
        return out


def build_image_tool_result(
    raw: bytes,
    *,
    display_path: str,
    tool_name: str = "view_image",
    name: str | None = None,
    max_bytes: int = MAX_IMAGE_BYTES,
) -> ToolResult:
    """Validate raw image bytes and return a multimodal ``ToolResult``."""
    if not raw:
        return ToolResult(
            ok=False,
            error=f"image file is empty: {display_path}",
            exit_code=2,
            tool_name=tool_name,
        )
    if len(raw) > max_bytes:
        return ToolResult(
            ok=False,
            error=(
                f"image {display_path} ({_format_byte_size(len(raw))}) exceeds maximum size of "
                f"{_format_byte_size(max_bytes)}"
            ),
            exit_code=2,
            tool_name=tool_name,
        )
    mime = detect_image_magic(raw)
    if not mime:
        return ToolResult(
            ok=False,
            error=(
                f"unsupported or invalid image file: {display_path} "
                "(supported formats: PNG, JPEG, WEBP, GIF)"
            ),
            exit_code=2,
            tool_name=tool_name,
        )
    dims = parse_image_dimensions(raw, mime)
    b64 = base64.b64encode(raw).decode("ascii")
    img_name = name or Path(display_path).name or "image"
    img_block: dict[str, Any] = {
        "type": "image",
        "mime_type": mime,
        "base64": b64,
        "name": img_name,
        "path": display_path,
        "bytes": len(raw),
    }
    dim_part = ""
    if dims is not None:
        img_block["width"], img_block["height"] = dims
        dim_part = f", {dims[0]}x{dims[1]}"
    summary = f"[Image loaded: {display_path} ({mime}{dim_part}, {_format_byte_size(len(raw))})]"
    return ToolResult(
        ok=True,
        output=summary,
        tool_name=tool_name,
        file_paths=[display_path],
        images=[img_block],
    )


def _resolve_roots(
    workspace_root: str | Path,
    extra_roots: list[str | Path] | None = None,
) -> list[Path]:
    roots: list[Path] = [Path(workspace_root).resolve()]
    for r in extra_roots or ():
        if str(r or "").strip():
            roots.append(Path(r).resolve())
    return roots


def resolve_within(
    workspace_root: str | Path,
    rel_or_abs: str,
    *,
    extra_roots: list[str | Path] | None = None,
    _roots: list[Path] | None = None,
    extra_allowed_files: list[str | Path] | None = None,
    allow_outside: bool = False,
) -> Path:
    """Resolve a path inside ``workspace_root`` (or ``extra_roots``) or raise ``PATH_OUTSIDE_WORKSPACE``.

    When ``allow_outside=True`` (used under ``danger-full-access``), absolute or
    escaped paths outside the workspace are resolved without raising.
    """
    roots = _roots if _roots is not None else _resolve_roots(workspace_root, extra_roots)
    candidate = Path(rel_or_abs)
    if not candidate.is_absolute():
        candidate = roots[0] / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        resolved = Path(os.path.normpath(str(candidate.absolute())))
    if allow_outside:
        return resolved
    for root in roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    if extra_allowed_files:
        for allowed in extra_allowed_files:
            try:
                allowed_res = Path(allowed).resolve(strict=False)
            except OSError:
                allowed_res = Path(os.path.normpath(str(Path(allowed).absolute())))
            if resolved == allowed_res:
                return resolved
    raise path_outside(str(rel_or_abs))


def _rel_with_roots(roots: list[Path], resolved_path: Path) -> str:
    for idx, root in enumerate(roots):
        try:
            rel = resolved_path.relative_to(root).as_posix()
            return rel if idx == 0 else f"[{root.name}]/{rel}"
        except ValueError:
            continue
    return resolved_path.as_posix()


def _rel(
    workspace_root: str | Path,
    p: Path,
    *,
    extra_roots: list[str | Path] | None = None,
) -> str:
    roots = _resolve_roots(workspace_root, extra_roots)
    rp = p.resolve(strict=False)
    return _rel_with_roots(roots, rp)


def _root_prefix_for(roots: list[Path], target: Path) -> tuple[int, str, str]:
    """Return ``(root_idx, root_name, base_prefix)`` for an already-resolved ``target``."""
    for idx, root in enumerate(roots):
        try:
            rel = target.relative_to(root).as_posix()
            prefix = "" if rel in ("", ".") else f"{rel}/"
            return idx, root.name, prefix
        except ValueError:
            continue
    return 0, roots[0].name, ""


def _format_rel(root_idx: int, root_name: str, rel_posix: str) -> str:
    return rel_posix if root_idx == 0 else f"[{root_name}]/{rel_posix}"


# ---------------------------------------------------------------------------
# read_file
# ---------------------------------------------------------------------------


def read_file(
    workspace_root: str | Path,
    path: str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
    max_bytes: int = MAX_READ_BYTES,
    encoding: str = "text",
    extra_roots: list[str | Path] | None = None,
    extra_allowed_files: list[str | Path] | None = None,
    line_numbers: bool = False,
    max_lines: int | None = None,
    allow_outside: bool = False,
) -> ToolResult:
    """Read a workspace-confined file as UTF-8 text (optionally line-numbered) or base64."""
    roots = _resolve_roots(workspace_root, extra_roots)
    target = resolve_within(
        workspace_root,
        path,
        extra_roots=extra_roots,
        _roots=roots,
        extra_allowed_files=extra_allowed_files,
        allow_outside=allow_outside,
    )
    if not target.exists() or not target.is_file():
        return ToolResult(ok=False, error=f"not a file: {path}", exit_code=2, tool_name="read_file")
    eff_max_bytes = max(1, int(max_bytes)) if max_bytes is not None else MAX_READ_BYTES
    try:
        with target.open("rb") as fh:
            raw_plus = fh.read(eff_max_bytes + 1)
    except OSError as exc:
        return ToolResult(ok=False, error=str(exc), exit_code=2, tool_name="read_file")

    truncated_by_bytes = len(raw_plus) > eff_max_bytes
    raw = raw_plus[:eff_max_bytes]

    rel = _rel_with_roots(roots, target)
    if encoding == "binary":
        output = base64.b64encode(raw).decode("ascii")
        return ToolResult(
            ok=True,
            output=output,
            tool_name="read_file",
            file_paths=[rel],
        )
    if start_line is None and end_line is None and detect_image_magic(raw) is not None:
        if truncated_by_bytes:
            return view_image(
                workspace_root,
                path,
                extra_roots=extra_roots,
                extra_allowed_files=extra_allowed_files,
                allow_outside=allow_outside,
                _tool_name="read_file",
            )
        return build_image_tool_result(
            raw,
            display_path=rel,
            tool_name="read_file",
            name=target.name,
        )
    sha = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8", errors="replace")
    # Normalize universal newlines so line-range slicing is platform-stable.
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")

    if not line_numbers and max_lines is None:
        if start_line is not None or end_line is not None:
            s = max(1, start_line or 1)
            if end_line is not None and end_line < s:
                text = ""
            elif not any(sep in text for sep in _EXOTIC_LINE_SEPS):
                text = "".join(itertools.islice(io.StringIO(text, newline="\n"), s - 1, end_line))
            else:
                lines = text.splitlines(keepends=True)
                e = end_line if end_line is not None else len(lines)
                text = "".join(lines[s - 1 : e])
        return ToolResult(
            ok=True,
            output=text,
            tool_name="read_file",
            file_paths=[rel],
            raw_stdout=sha,
        )

    if not any(sep in text for sep in _EXOTIC_LINE_SEPS):
        all_lines = list(io.StringIO(text, newline="\n"))
    else:
        all_lines = text.splitlines(keepends=True)

    total_lines = len(all_lines)
    s = max(1, int(start_line)) if start_line is not None else 1
    e = int(end_line) if end_line is not None else total_lines

    if total_lines == 0 or s > total_lines or e < s:
        selected: list[str] = []
        shown_end = s - 1
        truncated_by_lines = False
    else:
        e_clamped = min(e, total_lines)
        if max_lines is not None and max_lines > 0 and e_clamped > (s + max_lines - 1):
            shown_end = s + max_lines - 1
            truncated_by_lines = True
        else:
            shown_end = e_clamped
            truncated_by_lines = False
        selected = all_lines[s - 1 : shown_end]

    if line_numbers:
        text = "".join(f"{s + idx}: {line}" for idx, line in enumerate(selected))
        if truncated_by_lines or truncated_by_bytes:
            if truncated_by_bytes:
                if selected:
                    footer = (
                        f"[truncated: showing lines {s}-{shown_end} of {total_lines}+ "
                        f"(exceeded max_bytes={eff_max_bytes}); call read_file with "
                        f"start_line={shown_end + 1} (and optional end_line) to read more]"
                    )
                else:
                    footer = (
                        f"[truncated: reached max_bytes={eff_max_bytes} "
                        f"(only {total_lines} line(s) in first {eff_max_bytes} bytes); "
                        "adjust start_line/end_line]"
                    )
            else:
                footer = (
                    f"[truncated: showing lines {s}-{shown_end} of {total_lines}; "
                    f"call read_file with start_line={shown_end + 1} "
                    "(and optional end_line) to read more]"
                )
            sep = "" if (not text or text.endswith("\n")) else "\n"
            text = f"{text}{sep}{footer}"
    else:
        text = "".join(selected)

    return ToolResult(
        ok=True,
        output=text,
        tool_name="read_file",
        file_paths=[rel],
        raw_stdout=sha,
    )


# ---------------------------------------------------------------------------
# view_image
# ---------------------------------------------------------------------------


def view_image(
    workspace_root: str | Path,
    path: str,
    *,
    max_bytes: int = MAX_IMAGE_BYTES,
    extra_roots: list[str | Path] | None = None,
    extra_allowed_files: list[str | Path] | None = None,
    allow_outside: bool = False,
    _tool_name: str = "view_image",
) -> ToolResult:
    """Read a workspace-confined raster image (PNG/JPEG/WEBP/GIF) for multimodal inspection."""
    roots = _resolve_roots(workspace_root, extra_roots)
    target = resolve_within(
        workspace_root,
        path,
        extra_roots=extra_roots,
        _roots=roots,
        extra_allowed_files=extra_allowed_files,
        allow_outside=allow_outside,
    )
    if not target.exists() or not target.is_file():
        return ToolResult(ok=False, error=f"not a file: {path}", exit_code=2, tool_name=_tool_name)
    eff_max_bytes = max(1, int(max_bytes)) if max_bytes is not None else MAX_IMAGE_BYTES
    try:
        with target.open("rb") as fh:
            raw_plus = fh.read(eff_max_bytes + 1)
    except OSError as exc:
        return ToolResult(ok=False, error=str(exc), exit_code=2, tool_name=_tool_name)

    rel = _rel_with_roots(roots, target)
    if len(raw_plus) > eff_max_bytes:
        try:
            actual_size = target.stat().st_size
        except OSError:
            actual_size = len(raw_plus)
        return ToolResult(
            ok=False,
            error=(
                f"image {rel} ({_format_byte_size(actual_size)}) exceeds maximum size of "
                f"{_format_byte_size(eff_max_bytes)}"
            ),
            exit_code=2,
            tool_name=_tool_name,
        )
    return build_image_tool_result(
        raw_plus,
        display_path=rel,
        tool_name=_tool_name,
        name=target.name,
        max_bytes=eff_max_bytes,
    )
