"""Tests for model-initiated image inspection (``view_image``, ``read_file`` auto-image,
and multimodal ``role='tool'`` serialization across all 4 native provider protocols).
"""

from __future__ import annotations

import base64
import struct
from pathlib import Path
from typing import Any

import pytest

from tobi_harness.errors import RpcError
from tobi_harness.providers.anthropic import build_anthropic_payload
from tobi_harness.providers.gemini import build_gemini_payload
from tobi_harness.providers.openai_chat import build_openai_chat_payload
from tobi_harness.providers.openai_responses import build_openai_responses_payload
from tobi_harness.providers.types import ProviderRequest
from tobi_harness.tools.core import (
    MAX_IMAGE_BYTES,
    detect_image_magic,
    read_file,
    view_image,
)
from tobi_harness.tools.fs_tools import parse_image_dimensions
from tobi_harness.tools.registry import ToolRegistry


def _make_png(width: int = 16, height: int = 9) -> bytes:
    """Build a minimal valid PNG header with IHDR dimensions."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    iend = struct.pack(">I", 0) + b"IEND" + b"\x00\x00\x00\x00"
    return sig + ihdr + iend


def _make_gif(width: int = 32, height: int = 24) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00;"


def _make_jpeg(width: int = 640, height: int = 480) -> bytes:
    # SOI + SOF0 segment + EOI
    sof0_body = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_body) + 2) + sof0_body
    return b"\xff\xd8" + sof0 + b"\xff\xd9"


def test_detect_magic_and_dimensions() -> None:
    png = _make_png(128, 72)
    assert detect_image_magic(png) == "image/png"
    assert parse_image_dimensions(png, "image/png") == (128, 72)

    gif = _make_gif(40, 20)
    assert detect_image_magic(gif) == "image/gif"
    assert parse_image_dimensions(gif, "image/gif") == (40, 20)

    jpg = _make_jpeg(800, 600)
    assert detect_image_magic(jpg) == "image/jpeg"
    assert parse_image_dimensions(jpg, "image/jpeg") == (800, 600)

    # SVG / HTML / plain text must be rejected.
    assert detect_image_magic(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>') is None
    assert detect_image_magic(b"<html><body>hi</body></html>") is None
    assert detect_image_magic(b"plain text") is None


def test_view_image_loads_png_and_keeps_to_dict_lightweight(tmp_path: Path) -> None:
    img_path = tmp_path / "shots" / "ui.png"
    img_path.parent.mkdir(parents=True)
    raw = _make_png(320, 180)
    img_path.write_bytes(raw)

    res = view_image(tmp_path, "shots/ui.png")
    assert res.ok is True
    assert res.tool_name == "view_image"
    assert res.file_paths == ["shots/ui.png"]
    assert "320x180" in res.output
    assert "image/png" in res.output
    assert res.images is not None and len(res.images) == 1
    assert res.images[0]["type"] == "image"
    assert res.images[0]["mime_type"] == "image/png"
    assert base64.b64decode(res.images[0]["base64"]) == raw

    # to_dict() must omit raw base64 so RPC events / SQLite logs never bloat.
    d = res.to_dict()
    assert "images" not in d
    assert d["images_meta"] == [
        {
            "mime_type": "image/png",
            "name": "ui.png",
            "path": "shots/ui.png",
            "bytes": len(raw),
            "width": 320,
            "height": 180,
        }
    ]


def test_view_image_rejects_svg_oversized_and_escape(tmp_path: Path) -> None:
    svg_path = tmp_path / "icon.svg"
    svg_path.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
    res_svg = view_image(tmp_path, "icon.svg")
    assert res_svg.ok is False
    assert "unsupported or invalid image" in (res_svg.error or "")

    big_path = tmp_path / "huge.png"
    big_path.write_bytes(_make_png() + b"\x00" * 512)
    res_big = view_image(tmp_path, "huge.png", max_bytes=128)
    assert res_big.ok is False
    assert "exceeds maximum size" in (res_big.error or "")
    assert MAX_IMAGE_BYTES == 10 * 1024 * 1024

    with pytest.raises(RpcError):
        view_image(tmp_path, "../outside.png")


def test_read_file_auto_detects_images_but_keeps_binary_mode(tmp_path: Path) -> None:
    raw = _make_png(64, 64)
    p = tmp_path / "logo.png"
    p.write_bytes(raw)

    # Default text read on a raster image returns multimodal image blocks.
    res_visual = read_file(tmp_path, "logo.png")
    assert res_visual.ok is True
    assert res_visual.tool_name == "read_file"
    assert res_visual.images is not None and len(res_visual.images) == 1
    assert res_visual.images[0]["mime_type"] == "image/png"
    assert "64x64" in res_visual.output

    # Explicit encoding='binary' preserves raw base64 text output without images.
    res_bin = read_file(tmp_path, "logo.png", encoding="binary")
    assert res_bin.ok is True
    assert res_bin.images is None
    assert base64.b64decode(res_bin.output) == raw


@pytest.mark.asyncio
async def test_registry_registers_view_image_concurrency_safe(tmp_path: Path) -> None:
    reg = ToolRegistry(workspace_root=tmp_path)
    spec = reg._tools.get("view_image")
    assert spec is not None
    assert spec.concurrency_safe is True
    assert reg.is_concurrency_safe("view_image", {"path": "a.png"}) is True

    raw = _make_gif(10, 10)
    (tmp_path / "a.gif").write_bytes(raw)
    res = await reg.dispatch("view_image", {"path": "a.gif"})
    assert res.ok is True
    assert res.images is not None and res.images[0]["mime_type"] == "image/gif"


def _sample_multimodal_tool_messages() -> list[dict[str, Any]]:
    b64 = base64.b64encode(_make_png(16, 16)).decode("ascii")
    return [
        {"role": "user", "content": "Check the screenshot."},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_img_1",
                    "type": "function",
                    "function": {"name": "view_image", "arguments": '{"path":"shot.png"}'},
                },
                {
                    "id": "call_txt_2",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path":"README.md"}'},
                },
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_img_1",
            "name": "view_image",
            "content": [
                {"type": "text", "text": "[Image loaded: shot.png (image/png, 16x16)]"},
                {"type": "image", "mime_type": "image/png", "base64": b64},
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_txt_2",
            "name": "read_file",
            "content": "1: # Hello",
        },
    ]


def test_providers_serialize_multimodal_tool_output() -> None:
    msgs = _sample_multimodal_tool_messages()

    # 1. OpenAI Responses API: function_call_output.output accepts input_text + input_image list
    resp_payload = build_openai_responses_payload(ProviderRequest(model="gpt-5", messages=msgs))
    fco_items = [it for it in resp_payload["input"] if it.get("type") == "function_call_output"]
    assert len(fco_items) == 2
    assert isinstance(fco_items[0]["output"], list)
    assert fco_items[0]["output"][0]["type"] == "input_text"
    assert fco_items[0]["output"][1]["type"] == "input_image"
    assert fco_items[0]["output"][1]["image_url"].startswith("data:image/png;base64,")
    assert fco_items[1]["output"] == "1: # Hello"

    # 2. Anthropic Messages API: tool_result.content accepts text + base64 image blocks
    anth_payload = build_anthropic_payload(
        ProviderRequest(model="claude-sonnet-4-5", messages=msgs)
    )
    user_tool_msg = anth_payload["messages"][-1]
    assert user_tool_msg["role"] == "user"
    tr_blocks = [b for b in user_tool_msg["content"] if b.get("type") == "tool_result"]
    assert len(tr_blocks) == 2
    assert isinstance(tr_blocks[0]["content"], list)
    assert tr_blocks[0]["content"][0]["type"] == "text"
    assert tr_blocks[0]["content"][1]["type"] == "image"
    assert tr_blocks[0]["content"][1]["source"]["type"] == "base64"
    assert tr_blocks[0]["content"][1]["source"]["media_type"] == "image/png"
    assert tr_blocks[1]["content"] == "1: # Hello"

    # 3. Google Gemini API: functionResponse + sibling inlineData part in user turn
    gem_payload = build_gemini_payload(ProviderRequest(model="gemini-2.5-pro", messages=msgs))
    gem_user_turn = gem_payload["contents"][-1]
    assert gem_user_turn["role"] == "user"
    part_keys = [set(p.keys()) for p in gem_user_turn["parts"]]
    assert {"functionResponse"} in part_keys
    inline_parts = [p for p in gem_user_turn["parts"] if "inlineData" in p]
    assert len(inline_parts) == 1
    assert inline_parts[0]["inlineData"]["mimeType"] == "image/png"

    # 4. OpenAI Chat Completions API: tool messages remain pure strings, followed by a user image turn
    chat_payload = build_openai_chat_payload(ProviderRequest(model="gpt-4o", messages=msgs))
    chat_msgs = chat_payload["messages"]
    roles = [m["role"] for m in chat_msgs]
    assert roles == ["user", "assistant", "tool", "tool", "user"]
    assert isinstance(chat_msgs[2]["content"], str)
    assert "shot.png" in chat_msgs[2]["content"]
    assert chat_msgs[3]["content"] == "1: # Hello"
    assert isinstance(chat_msgs[4]["content"], list)
    assert chat_msgs[4]["content"][1]["type"] == "image_url"
    assert chat_msgs[4]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
