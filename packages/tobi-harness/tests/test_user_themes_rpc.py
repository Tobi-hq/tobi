"""Tests for user pure-data themes (~/.tobi/themes/*.json) and theme.delete RPC."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest import TestCase

from tobi_harness.errors import PLUGIN_PERMISSION_DENIED, RpcError
from tobi_harness.kernel import ServerKernel
from tobi_harness.plugins.manifest import PluginManifest
from tobi_harness.plugins.themes import ThemeRegistry
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore


class TestUserThemesAndDeleteRpc(TestCase):
    def test_registry_scans_user_themes_validates_css_and_blocks_plugin_delete(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_str:
            tmp = Path(tmp_str)
            user_dir = tmp / "user_themes"
            user_dir.mkdir()
            (user_dir / "ocean.json").write_text(
                json.dumps(
                    {
                        "id": "ocean",
                        "name": "Ocean Breeze",
                        "appearance": "dark",
                        "tokens": {"--primary": "#38bdf8", "--surface": "#0b1220"},
                    }
                ),
                encoding="utf-8",
            )
            # Unsafe CSS value must be skipped rather than crashing sync
            (user_dir / "bad_css.json").write_text(
                json.dumps(
                    {
                        "id": "evil",
                        "name": "Evil",
                        "appearance": "dark",
                        "tokens": {"--primary": "url(https://evil.example/x.png)"},
                    }
                ),
                encoding="utf-8",
            )

            plugin_dir = tmp / "plug"
            plugin_dir.mkdir()
            (plugin_dir / "dark.json").write_text(
                json.dumps(
                    {
                        "name": "Official Dark",
                        "appearance": "dark",
                        "tokens": {"--primary": "#a78bfa"},
                    }
                ),
                encoding="utf-8",
            )
            manifest = PluginManifest.model_validate(
                {
                    "plugin": {
                        "id": "tobi-official/themes",
                        "name": "Official Themes",
                        "version": "0.1.0",
                        "tier": "stable",
                        "plugin_api": "1",
                    },
                    "capabilities": {
                        "themes": [
                            {
                                "id": "official-dark",
                                "name": "Official Dark",
                                "appearance": "dark",
                                "file": "dark.json",
                            }
                        ]
                    },
                    "permissions": {},
                }
            )

            reg = ThemeRegistry(user_themes_dir=user_dir)
            listed = reg.sync_from_installed([(manifest, plugin_dir)], user_themes_dir=user_dir)
            by_id = {t["id"]: t for t in listed}

            assert "user:ocean" in by_id
            assert by_id["user:ocean"]["source"] == "user"
            assert by_id["user:ocean"]["removable"] is True
            assert "user:evil" not in by_id

            assert "tobi-official/themes:official-dark" in by_id
            assert by_id["tobi-official/themes:official-dark"]["source"] == "plugin"
            assert by_id["tobi-official/themes:official-dark"]["removable"] is False

            # Deleting plugin theme must be rejected
            with self.assertRaises(RpcError) as ctx:
                reg.delete_user_theme(
                    "tobi-official/themes:official-dark", user_themes_dir=user_dir
                )
            assert ctx.exception.code == PLUGIN_PERMISSION_DENIED

            # Deleting user theme succeeds and removes JSON file
            res = reg.delete_user_theme("user:ocean", user_themes_dir=user_dir)
            assert res["deleted"] is True
            assert res["theme_id"] == "user:ocean"
            assert not (user_dir / "ocean.json").exists()
            assert "user:ocean" not in {t["id"] for t in reg.list_themes()}

    def test_kernel_theme_list_and_delete_rpc(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_str:
                tmp = Path(tmp_str)
                user_dir = tmp / "themes"
                user_dir.mkdir()
                (user_dir / "sunset.json").write_text(
                    json.dumps(
                        {
                            "name": "Sunset",
                            "appearance": "light",
                            "tokens": {"--primary": "#f97316"},
                        }
                    ),
                    encoding="utf-8",
                )
                store = SessionStore(tmp / "sessions.sqlite")
                kernel = ServerKernel(
                    store=store,
                    archive=ArchiveStore(tmp / "archive"),
                    workspace_root=str(tmp),
                )
                kernel.user_themes_dir = user_dir  # type: ignore[attr-defined]
                try:
                    listed = await kernel.handle_rpc("theme.list", {})
                    ids = [t["id"] for t in listed["themes"]]
                    assert "user:sunset" in ids

                    detail = await kernel.handle_rpc("theme.get", {"theme_id": "user:sunset"})
                    assert detail["theme"]["source"] == "user"
                    assert detail["theme"]["removable"] is True

                    deleted = await kernel.handle_rpc("theme.delete", {"theme_id": "user:sunset"})
                    assert deleted["deleted"] is True
                    assert deleted["theme_id"] == "user:sunset"
                    assert not (user_dir / "sunset.json").exists()
                finally:
                    await kernel.aclose()
                    store.close()

        asyncio.run(_run())

    def test_theme_wallpaper_magic_byte_validation_and_rejection(self) -> None:
        from tobi_harness.plugins.themes import detect_wallpaper_magic, validate_wallpaper_spec

        # Magic byte detection
        assert detect_wallpaper_magic(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8) == ("image/png", "image")
        assert detect_wallpaper_magic(b"\xff\xd8\xff\xe0" + b"\x00" * 12) == ("image/jpeg", "image")
        assert detect_wallpaper_magic(b"RIFF\x00\x00\x00\x00WEBP\x00\x00\x00\x00") == (
            "image/webp",
            "image",
        )
        assert detect_wallpaper_magic(b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00") == (
            "image/avif",
            "image",
        )
        assert detect_wallpaper_magic(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00") == (
            "video/mp4",
            "video",
        )
        assert detect_wallpaper_magic(b"\x1a\x45\xdf\xa3" + b"\x00" * 12) == ("video/webm", "video")
        assert detect_wallpaper_magic(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_str:
            user_dir = Path(tmp_str)
            png_path = user_dir / "bg.png"
            png_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)
            fake_png = user_dir / "spoofed.png"
            fake_png.write_bytes(b"<script>alert(1)</script>")

            spec = validate_wallpaper_spec(
                {"file": "bg.png", "opacity": 0.3, "blur": 6, "glass": True},
                base_dir=user_dir,
                full_theme_id="user:whale",
            )
            assert spec is not None
            assert spec.kind == "image"
            assert spec.mime_type == "image/png"
            assert spec.opacity == 0.3
            assert spec.blur == 6
            assert spec.glass is True
            assert spec.url == "/theme-wallpaper/user%3Awhale"

            # Reject remote URL, SVG, path traversal, and spoofed magic bytes
            for bad in (
                {"file": "https://cdn.example.com/bg.png"},
                {"file": "bg.svg"},
                {"file": "../outside.png"},
                {"file": "spoofed.png"},
            ):
                with self.assertRaises(RpcError):
                    validate_wallpaper_spec(bad, base_dir=user_dir, full_theme_id="user:bad")

            # Verify ThemeRegistry registers wallpaper and serves via get_wallpaper_file
            (user_dir / "whale.json").write_text(
                json.dumps(
                    {
                        "id": "whale",
                        "name": "Whale Glass",
                        "appearance": "dark",
                        "tokens": {"--primary": "#38bdf8"},
                        "wallpaper": {"file": "bg.png", "opacity": 0.25, "blur": 4, "glass": True},
                    }
                ),
                encoding="utf-8",
            )
            reg = ThemeRegistry(user_themes_dir=user_dir)
            listed = reg.sync_from_installed([], user_themes_dir=user_dir)
            assert len(listed) == 1
            assert listed[0]["wallpaper"]["url"] == "/theme-wallpaper/user%3Awhale"
            assert "abs_path" not in listed[0]["wallpaper"]
            wp_file = reg.get_wallpaper_file("user:whale")
            assert wp_file is not None
            assert wp_file[0].resolve() == png_path.resolve()
            assert wp_file[1] == "image/png"

    def test_theme_save_multi_wallpaper_export_import_and_orphan_cleanup(self) -> None:
        import base64

        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32
        webp_bytes = b"RIFF\x24\x00\x00\x00WEBP" + b"\x02" * 24

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_str:
            user_dir = Path(tmp_str)
            reg = ThemeRegistry(user_themes_dir=user_dir)

            saved = reg.save_user_theme(
                {
                    "id": "sunset-kite",
                    "name": "Sunset Kite",
                    "appearance": "light",
                    "tokens": {"--primary": "#d97706", "--background": "#fffbeb"},
                    "opacity": 0.4,
                    "blur": 2,
                    "glass": True,
                    "rotation_mode": "sequential",
                    "rotation_minutes": 15,
                },
                user_themes_dir=user_dir,
            )
            assert saved["theme"]["id"] == "user:sunset-kite"
            assert saved["summary"]["preview_tokens"]["--primary"] == "#d97706"

            # Add two wallpapers via base64
            add1 = reg.add_wallpaper_asset(
                theme_id="user:sunset-kite",
                filename="sky.png",
                data_base64=base64.b64encode(png_bytes).decode("ascii"),
                label="Sky",
                user_themes_dir=user_dir,
            )
            assert add1["kind"] == "image"
            assert add1["mime_type"] == "image/png"
            assert add1["file"].startswith("assets/")

            add2 = reg.add_wallpaper_asset(
                theme_id="user:sunset-kite",
                filename="clouds.webp",
                data_base64=base64.b64encode(webp_bytes).decode("ascii"),
                label="Clouds",
                user_themes_dir=user_dir,
            )
            assert add2["theme"]["active_wallpaper_index"] == 1
            assert len(add2["theme"]["wallpapers"]) == 2
            assert add2["theme"]["wallpapers"][0]["url"] == "/theme-wallpaper/user%3Asunset-kite/0"
            assert add2["theme"]["wallpapers"][1]["url"] == "/theme-wallpaper/user%3Asunset-kite/1"

            # Verify indexed wallpaper file resolution
            f0 = reg.get_wallpaper_file("user:sunset-kite", index=0)
            f1 = reg.get_wallpaper_file("user:sunset-kite", index=1)
            assert f0 is not None and f0[1] == "image/png"
            assert f1 is not None and f1[1] == "image/webp"

            # Export portable bundle & re-import as a new copy
            bundle = reg.export_theme("user:sunset-kite", include_assets=True)
            assert bundle["format"] == "tobi-theme-bundle"
            assert len(bundle["assets"]) == 2

            imported = reg.import_theme(bundle, user_themes_dir=user_dir)
            assert imported["theme"]["id"] == "user:sunset-kite-2"
            assert len(imported["theme"]["wallpapers"]) == 2

            # Remove wallpaper 0 from original theme
            rem = reg.remove_wallpaper_asset(
                "user:sunset-kite",
                index=0,
                user_themes_dir=user_dir,
            )
            assert len(rem["theme"]["wallpapers"]) == 1

            # Delete both themes and verify orphan assets are cleaned up
            reg.delete_user_theme("user:sunset-kite", user_themes_dir=user_dir)
            del2 = reg.delete_user_theme("user:sunset-kite-2", user_themes_dir=user_dir)
            assert del2["deleted"] is True
            remaining_assets = list((user_dir / "assets").glob("*"))
            assert remaining_assets == []
