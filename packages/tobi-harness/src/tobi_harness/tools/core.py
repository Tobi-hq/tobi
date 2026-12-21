"""Pure-Python core tools barrel: ``read_file``, ``apply_patch``, ``grep``,
``glob``, ``archive_tool``, and ``read_conversation_tool``.
"""

from __future__ import annotations

from .fs_tools import (
    MAX_IMAGE_BYTES,
    MAX_READ_BYTES,
    ToolResult,
    build_image_tool_result,
    detect_image_magic,
    read_file,
    resolve_within,
    view_image,
)
from .history_tools import (
    _parse_conversation_turns,
    archive_tool,
    read_conversation_tool,
)
from .patch_tool import (
    PatchHunk,
    _parse_simple_patch,
    apply_patch,
)
from .search_tools import (
    MAX_GREP_MATCHES,
    glob,
    grep,
)

__all__ = [
    "MAX_GREP_MATCHES",
    "MAX_IMAGE_BYTES",
    "MAX_READ_BYTES",
    "PatchHunk",
    "ToolResult",
    "_parse_conversation_turns",
    "_parse_simple_patch",
    "apply_patch",
    "archive_tool",
    "build_image_tool_result",
    "detect_image_magic",
    "glob",
    "grep",
    "read_conversation_tool",
    "read_file",
    "resolve_within",
    "view_image",
]
