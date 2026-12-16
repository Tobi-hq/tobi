"""Tests for Skill-as-Slash-Command, builtin_skills, and 4-protocol multimodal image attachments."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from tobi_core.compact import CompactContextEngine
from tobi_core.types import TurnMeta

from tobi_harness.errors import RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.providers.anthropic import build_anthropic_payload
from tobi_harness.providers.gemini import build_gemini_payload
from tobi_harness.providers.openai_chat import build_openai_chat_payload
from tobi_harness.providers.openai_responses import build_openai_responses_payload
from tobi_harness.providers.types import ProviderRequest
from tobi_harness.runtime.lazy_context import (
    builtin_skills_dir,
    curated_readonly_context_roots,
    discover_skills,
    render_skills_l1_index,
)
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.asyncio
async def test_builtin_and_user_skills_exposed_as_slash_commands(
    tmp_path: Path, tobi_home: Path, monkeypatch
) -> None:
    fake_home = tmp_path / "user_home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    user_skill = tobi_home / "skills" / "my-helper"
    user_skill.mkdir(parents=True)
    (user_skill / "SKILL.md").write_text(
        "---\nname: my-helper\ndescription: Custom helper workflow.\n---\n\n# Steps\nDo the thing.\n",
        encoding="utf-8",
    )
    hidden_skill = tobi_home / "skills" / "bg-only"
    hidden_skill.mkdir(parents=True)
    (hidden_skill / "SKILL.md").write_text(
        "---\nname: bg-only\ndescription: Model only.\nuser-invocable: false\n---\n\n# Internal\n",
        encoding="utf-8",
    )

    ws = tmp_path / "ws"
    ws.mkdir()

    allowed_dirs, _ = curated_readonly_context_roots(str(ws))
    assert builtin_skills_dir() in allowed_dirs

    discovered = {s["label"]: s for s in discover_skills(str(ws))}
    assert "tobi-plugin-dev" in discovered
    assert discovered["tobi-plugin-dev"]["metadata"]["scope"] == "builtin"
    assert discovered["my-helper"]["metadata"]["user_invocable"] is True
    assert discovered["bg-only"]["metadata"]["user_invocable"] is False

    l1 = render_skills_l1_index(list(discovered.values()))
    assert "<available_skills>" in l1
    assert "bg-only" in l1

    k = ServerKernel(
        store=SessionStore(tobi_home / "state.sqlite"),
        archive=ArchiveStore(tobi_home / "sessions"),
        workspace_root=str(ws),
    )
    try:
        listed = await k.handle_rpc("command.list", {"workspace_root": str(ws)})
        by_name = {c["name"]: c for c in listed["commands"]}
        assert by_name["tobi-plugin-dev"]["category"] == "skill"
        assert Path(by_name["tobi-plugin-dev"]["skill_path"]).name == "SKILL.md"
        assert by_name["my-helper"]["category"] == "skill"
        assert Path(by_name["my-helper"]["skill_path"]) == (user_skill / "SKILL.md").resolve()
        assert "bg-only" not in by_name

        # fs.read can inspect curated SKILL.md paths in Inspector while rejecting secrets/arbitrary outside files
        created = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
        tid = created["thread_id"]
        skill_read = await k.handle_rpc(
            "fs.read",
            {"thread_id": tid, "path": by_name["my-helper"]["skill_path"]},
        )
        assert "Custom helper workflow." in skill_read["content"]

        secret_file = tobi_home / "credentials.json"
        secret_file.write_text('{"api_key":"secret"}', encoding="utf-8")
        with pytest.raises(RpcError):
            await k.handle_rpc("fs.read", {"thread_id": tid, "path": str(secret_file)})

        outside_file = tmp_path / "outside.txt"
        outside_file.write_text("nope", encoding="utf-8")
        with pytest.raises(RpcError):
            await k.handle_rpc("fs.read", {"thread_id": tid, "path": str(outside_file)})

        res = await k.handle_rpc(
            "command.execute",
            {
                "command": "my-helper",
                "args": "check release readiness",
                "workspace_root": str(ws),
            },
        )
        assert res["kind"] == "prompt"
        assert res["display_prompt"] == "/my-helper check release readiness"
        assert str(user_skill / "SKILL.md") in res["prompt"]
        assert "check release readiness" in res["prompt"]

        builtin_res = await k.handle_rpc(
            "command.execute",
            {"command": "tobi-plugin-dev", "workspace_root": str(ws)},
        )
        assert builtin_res["kind"] == "prompt"
        assert "tobi-plugin-dev" in builtin_res["prompt"]
    finally:
        await k.aclose()
        k.store.close()


@pytest.mark.asyncio
async def test_image_attachment_persistence_and_validation(tmp_path: Path, tobi_home: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    k = ServerKernel(
        store=SessionStore(tobi_home / "state.sqlite"),
        archive=ArchiveStore(tobi_home / "sessions"),
        workspace_root=str(ws),
    )
    try:
        created = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
        st = k._require_thread(created["thread_id"])

        b64_png = base64.b64encode(_ONE_PIXEL_PNG).decode("ascii")
        data_url = f"data:image/png;base64,{b64_png}"
        preview_url = f"data:image/jpeg;base64,{b64_png}"

        summaries, att_block, image_blocks = await k._resolve_turn_attachments(
            st,
            [
                {
                    "kind": "image",
                    "ref": "shot_1",
                    "label": "screenshot.png",
                    "content": data_url,
                    "metadata": {
                        "mime_type": "image/png",
                        "preview_data_url": preview_url,
                    },
                }
            ],
        )
        assert att_block == ""
        assert len(summaries) == 1
        assert summaries[0]["kind"] == "image"
        assert summaries[0]["metadata"]["preview_data_url"] == preview_url
        assert "base64," not in str(summaries[0]["metadata"].get("path"))
        saved = Path(summaries[0]["metadata"]["path"])
        assert saved.is_file()
        assert saved.read_bytes() == _ONE_PIXEL_PNG

        # Thread-scoped fs.read can fetch the persisted attachment bytes, while another thread cannot
        bin_read = await k.handle_rpc(
            "fs.read",
            {"thread_id": st.thread_id, "path": str(saved), "encoding": "binary"},
        )
        assert base64.b64decode(bin_read["content"]) == _ONE_PIXEL_PNG

        other = await k.handle_rpc("thread.create", {"workspace_root": str(ws), "bare": True})
        with pytest.raises(RpcError):
            await k.handle_rpc(
                "fs.read",
                {"thread_id": other["thread_id"], "path": str(saved), "encoding": "binary"},
            )

        assert len(image_blocks) == 1
        assert image_blocks[0]["type"] == "image"
        assert image_blocks[0]["mime_type"] == "image/png"
        assert image_blocks[0]["base64"] == b64_png

        # Unsupported mime & corrupted base64 rejected cleanly
        with pytest.raises(RpcError):
            await k._resolve_turn_attachments(
                st,
                [{"kind": "image", "ref": "bad", "content": "data:image/svg+xml;base64,PHN2Zz4="}],
            )
        with pytest.raises(RpcError):
            await k._resolve_turn_attachments(
                st,
                [{"kind": "image", "ref": "bad2", "content": "data:image/png;base64,not_valid!!"}],
            )
    finally:
        await k.aclose()
        k.store.close()


def test_four_transports_and_compact_engine_handle_multimodal_images() -> None:
    b64_png = base64.b64encode(_ONE_PIXEL_PNG).decode("ascii")
    mm_msg = {
        "role": "user",
        "content": [
            {"type": "text", "text": "Inspect this UI bug."},
            {"type": "image", "mime_type": "image/png", "base64": b64_png},
        ],
    }
    req = ProviderRequest(model="test-model", system_prompt="sys", messages=[mm_msg])

    chat = build_openai_chat_payload(req)
    assert chat["messages"][1]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": f"data:image/png;base64,{b64_png}"},
    }

    resp = build_openai_responses_payload(req)
    assert resp["input"][0] == {
        "type": "message",
        "role": "user",
        "content": [
            {"type": "input_text", "text": "Inspect this UI bug."},
            {"type": "input_image", "image_url": f"data:image/png;base64,{b64_png}"},
        ],
    }

    ant = build_anthropic_payload(req)
    assert ant["messages"][0]["content"][1]["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": b64_png,
    }

    gem = build_gemini_payload(req)
    assert gem["contents"][0]["parts"][1] == {
        "inlineData": {"mimeType": "image/png", "data": b64_png}
    }

    eng = CompactContextEngine()
    eng.append_turn(
        {"messages": [mm_msg, {"role": "assistant", "content": "Looks misaligned."}]},
        TurnMeta(step=1, raw_chars=4020),
    )
    assert eng._active_tokens() >= 1000
