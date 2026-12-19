"""Turn attachment parsing and workspace/image staging mixin."""

from __future__ import annotations

import base64
import binascii
import re
from pathlib import Path
from typing import Any

from ..errors import invalid_params
from ..paths import tobi_home
from .state import ThreadState

_IMAGE_MIME_TO_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_MAX_IMAGES_PER_TURN = 6
_MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024
_MAX_UPLOAD_FILES_PER_TURN = 10
_INLINE_UPLOAD_TEXT_BYTES = 16 * 1024
_MAX_PREVIEW_DATA_URL_CHARS = 120_000
_SAFE_IMG_REF_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_DATA_URL_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", flags=re.DOTALL)
_UPLOAD_DATA_URL_RE = re.compile(
    r"^data:([^;,]+)?(?:;[^;,=]+=[^;,]+)*;base64,(.*)$",
    flags=re.DOTALL | re.IGNORECASE,
)


def _parse_image_attachment(item: dict[str, Any]) -> tuple[str, str, bytes]:
    """Validate and decode an image attachment into ``(mime_type, clean_b64, raw_bytes)``."""
    raw_content = item.get("content")
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    if not isinstance(raw_content, str) or not raw_content.strip():
        raw_content = meta.get("data_url")
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise invalid_params("image attachment requires base64 content or data URL")

    raw_str = raw_content.strip()
    mime = str(meta.get("mime_type") or "").strip().lower()
    b64_part = raw_str
    m = _DATA_URL_RE.match(raw_str)
    if m:
        mime = m.group(1).lower()
        b64_part = m.group(2)
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime not in _IMAGE_MIME_TO_EXT:
        raise invalid_params(f"unsupported image mime type: {mime or 'unknown'}")

    compact_b64 = "".join(b64_part.split())
    # Rough pre-decode cap before allocating decoded bytes
    if len(compact_b64) > (_MAX_IMAGE_BYTES * 4 // 3) + 64:
        raise invalid_params(
            f"image exceeds maximum size of {_MAX_IMAGE_BYTES // (1024 * 1024)} MB"
        )
    try:
        decoded = base64.b64decode(compact_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise invalid_params(f"invalid image base64 payload: {exc}") from exc
    if not decoded:
        raise invalid_params("image attachment is empty")
    if len(decoded) > _MAX_IMAGE_BYTES:
        raise invalid_params(
            f"image exceeds maximum size of {_MAX_IMAGE_BYTES // (1024 * 1024)} MB"
        )
    clean_b64 = base64.b64encode(decoded).decode("ascii")
    return mime, clean_b64, decoded


def _parse_uploaded_file_attachment(item: dict[str, Any]) -> tuple[str, bytes]:
    """Validate and decode an uploaded file attachment into ``(mime_type, raw_bytes)``."""
    raw_content = item.get("content")
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    if not isinstance(raw_content, str):
        raw_content = meta.get("data_url")
    if not isinstance(raw_content, str):
        raise invalid_params("uploaded file attachment requires base64 content or data URL")

    raw_str = raw_content.strip()
    mime = str(meta.get("mime_type") or "").strip().lower()
    b64_part = raw_str
    m = _UPLOAD_DATA_URL_RE.match(raw_str)
    if m:
        if m.group(1):
            mime = m.group(1).strip().lower()
        b64_part = m.group(2)
    if not mime:
        mime = "application/octet-stream"

    compact_b64 = "".join(b64_part.split())
    if len(compact_b64) > (_MAX_UPLOAD_FILE_BYTES * 4 // 3) + 64:
        raise invalid_params(
            f"file exceeds maximum size of {_MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} MB"
        )
    try:
        decoded = base64.b64decode(compact_b64, validate=True) if compact_b64 else b""
    except (binascii.Error, ValueError) as exc:
        raise invalid_params(f"invalid uploaded file base64 payload: {exc}") from exc
    if len(decoded) > _MAX_UPLOAD_FILE_BYTES:
        raise invalid_params(
            f"file exceeds maximum size of {_MAX_UPLOAD_FILE_BYTES // (1024 * 1024)} MB"
        )
    return mime, decoded


class KernelAttachmentsMixin:
    """Attachment normalization, image staging, and file upload handling for turns."""

    async def _resolve_turn_attachments(
        self, st: ThreadState, raw_attachments: list[Any]
    ) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]]]:
        """Resolve structured ``turn.start`` mention & image attachments without
        mutating the thread's static prefix or frozen toolset.
        """
        from xml.sax.saxutils import quoteattr

        summaries: list[dict[str, Any]] = []
        blocks: list[str] = []
        image_blocks: list[dict[str, Any]] = []
        uploaded_count = 0
        max_att_chars = 32_768
        for item in raw_attachments:
            if not isinstance(item, dict):
                raise invalid_params("each attachment must be a JSON object")
            kind = str(item.get("kind") or "").strip()
            ref = str(item.get("ref") or "").strip()
            if not kind or not ref:
                raise invalid_params("attachment requires non-empty kind and ref")
            plugin_id = item.get("plugin_id")
            prefix = item.get("prefix")
            label = str(item.get("label") or ref)

            if kind == "image":
                if len(image_blocks) >= _MAX_IMAGES_PER_TURN:
                    raise invalid_params(
                        f"at most {_MAX_IMAGES_PER_TURN} image attachments allowed per turn"
                    )
                mime, clean_b64, raw_bytes = _parse_image_attachment(item)
                ext = _IMAGE_MIME_TO_EXT[mime]
                safe_stem = _SAFE_IMG_REF_RE.sub("_", ref).strip("._")[:48] or "image"
                att_dir = tobi_home() / "sessions" / st.thread_id / "attachments"
                att_dir.mkdir(parents=True, exist_ok=True)
                dest = att_dir / f"{safe_stem}_{len(image_blocks) + 1}.{ext}"
                dest.write_bytes(raw_bytes)

                raw_meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
                preview = raw_meta.get("preview_data_url")
                summary_meta: dict[str, Any] = {
                    "mime_type": mime,
                    "size_bytes": len(raw_bytes),
                    "path": str(dest),
                }
                if (
                    isinstance(preview, str)
                    and preview.startswith("data:image/")
                    and len(preview) <= _MAX_PREVIEW_DATA_URL_CHARS
                ):
                    summary_meta["preview_data_url"] = preview

                summaries.append(
                    {
                        "kind": "image",
                        "ref": ref,
                        "label": label,
                        "truncated": False,
                        "metadata": summary_meta,
                    }
                )
                image_blocks.append(
                    {
                        "type": "image",
                        "mime_type": mime,
                        "base64": clean_b64,
                        "label": label,
                        "path": str(dest),
                    }
                )
                continue

            raw_meta_obj = item.get("metadata")
            if kind == "file" and isinstance(raw_meta_obj, dict) and raw_meta_obj.get("upload_b64"):
                if uploaded_count >= _MAX_UPLOAD_FILES_PER_TURN:
                    raise invalid_params(
                        f"at most {_MAX_UPLOAD_FILES_PER_TURN} uploaded file attachments allowed per turn"
                    )
                uploaded_count += 1
                mime, raw_bytes = _parse_uploaded_file_attachment(item)
                raw_name = Path(ref).name or "file"
                stem_raw, dot, ext_raw = raw_name.rpartition(".")
                if not dot:
                    stem_raw, ext_raw = raw_name, ""
                safe_stem = _SAFE_IMG_REF_RE.sub("_", stem_raw).strip("._")[:48] or "file"
                safe_ext = _SAFE_IMG_REF_RE.sub("", ext_raw)[:16]
                ext_suffix = f".{safe_ext}" if safe_ext else ""
                att_dir = tobi_home() / "sessions" / st.thread_id / "attachments"
                att_dir.mkdir(parents=True, exist_ok=True)
                dest = att_dir / f"{safe_stem}{ext_suffix}"
                if dest.exists():
                    suffix_idx = uploaded_count
                    while True:
                        candidate = att_dir / f"{safe_stem}_{suffix_idx}{ext_suffix}"
                        if not candidate.exists():
                            dest = candidate
                            break
                        suffix_idx += 1
                dest.write_bytes(raw_bytes)

                inlined_text: str | None = None
                if len(raw_bytes) <= _INLINE_UPLOAD_TEXT_BYTES and b"\x00" not in raw_bytes:
                    try:
                        inlined_text = raw_bytes.decode("utf-8")
                    except UnicodeDecodeError:
                        inlined_text = None

                if inlined_text is not None:
                    res_mode = "inline"
                    content = f"Staged path: {dest}\n\n{inlined_text}"
                    if len(content) > max_att_chars:
                        content = content[:max_att_chars]
                        truncated = True
                    else:
                        truncated = False
                else:
                    res_mode = "pointer"
                    content = (
                        f"Uploaded file: {label} ({mime}, {len(raw_bytes)} bytes)\n"
                        f"Staged path: {dest}\n"
                        "Inspect this staged file on demand with read_file or shell tools."
                    )
                    truncated = False

                up_meta: dict[str, Any] = {
                    "mime_type": mime,
                    "size_bytes": len(raw_bytes),
                    "path": str(dest),
                    "uploaded": True,
                    "resolution_mode": res_mode,
                }
                if isinstance(raw_meta_obj.get("source_path"), str) and raw_meta_obj["source_path"]:
                    up_meta["source_path"] = raw_meta_obj["source_path"]

                summaries.append(
                    {
                        "kind": "file",
                        "ref": ref,
                        "label": label,
                        "truncated": truncated,
                        "metadata": up_meta,
                    }
                )
                up_attrs = [
                    'kind="file"',
                    f"ref={quoteattr(ref)}",
                    f"label={quoteattr(label)}",
                    f"mode={quoteattr(res_mode)}",
                ]
                blocks.append(f"<attachment {' '.join(up_attrs)}>\n{content}\n</attachment>")
                continue

            raw_content = item.get("content")
            truncated = bool(item.get("truncated", False))
            metadata = dict(item.get("metadata") or {})
            if raw_content is None:
                resolved = await self._rpc_mention_resolve(
                    {
                        "kind": kind,
                        "ref": ref,
                        "plugin_id": plugin_id,
                        "prefix": prefix,
                        "thread_id": st.thread_id,
                        "workspace_root": st.workspace_root,
                    }
                )
                label = str(resolved.get("label") or label)
                content = str(resolved.get("content") or "")
                truncated = bool(resolved.get("truncated", False))
                metadata = dict(resolved.get("metadata") or metadata)
            else:
                content = str(raw_content)
                if len(content) > max_att_chars:
                    content = content[:max_att_chars]
                    truncated = True

            summary: dict[str, Any] = {
                "kind": kind,
                "ref": ref,
                "label": label,
                "truncated": truncated,
            }
            if plugin_id:
                summary["plugin_id"] = str(plugin_id)
            if prefix:
                summary["prefix"] = str(prefix)
            if metadata:
                summary["metadata"] = metadata
            summaries.append(summary)

            attrs = [
                f"kind={quoteattr(kind)}",
                f"ref={quoteattr(ref)}",
                f"label={quoteattr(label)}",
            ]
            res_mode = metadata.get("resolution_mode") if isinstance(metadata, dict) else None
            if res_mode in ("inline", "pointer"):
                attrs.append(f"mode={quoteattr(str(res_mode))}")
            if plugin_id:
                attrs.append(f"plugin_id={quoteattr(str(plugin_id))}")
            if prefix:
                attrs.append(f"prefix={quoteattr(str(prefix))}")
            blocks.append(f"<attachment {' '.join(attrs)}>\n{content}\n</attachment>")

        att_block = (
            "<attached_context>\n" + "\n".join(blocks) + "\n</attached_context>" if blocks else ""
        )
        return summaries, att_block, image_blocks
