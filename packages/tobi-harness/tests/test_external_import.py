"""Tests for Claude Code / Codex MCP & Skill scanner and importer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tobi_harness.importers import apply_external_import, scan_external_configs
from tobi_harness.providers.store import dumps_toml, read_toml_file
from tobi_harness.runtime.lazy_context import discover_skills


def _seed_external_home(fake_home: Path) -> None:
    # Claude Code settings.json + .claude.json (.claude.json overrides duplicate name)
    claude_dir = fake_home / ".claude"
    claude_dir.mkdir(parents=True)
    (claude_dir / "settings.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github": {
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-github"],
                        "env": {"GITHUB_TOKEN": "ghp_old_should_be_overridden"},
                    },
                    "context7": {
                        "type": "http",
                        "url": "https://mcp.context7.com/mcp",
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    (fake_home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "github": {
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-github"],
                        "env": {"GITHUB_TOKEN": "ghp_super_secret_token"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # Claude Code skill
    claude_skill = claude_dir / "skills" / "pdf-helper"
    claude_skill.mkdir(parents=True)
    (claude_skill / "SKILL.md").write_text(
        "---\nname: pdf-helper\ndescription: Extract text and tables from PDFs.\n---\n\n# PDF Helper\n",
        encoding="utf-8",
    )
    (claude_skill / "notes.txt").write_text("helper notes\n", encoding="utf-8")

    # Codex config.toml + skills (including .system which MUST be skipped)
    codex_dir = fake_home / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "config.toml").write_text(
        '[mcp_servers.postgres]\ncommand = "uvx"\nargs = ["mcp-server-postgres", "postgres://db"]\n'
        '[mcp_servers.postgres.env]\nPGPASSWORD = "secret_pg_password"\n',
        encoding="utf-8",
    )

    codex_skill = codex_dir / "skills" / "code-audit"
    codex_skill.mkdir(parents=True)
    (codex_skill / "SKILL.md").write_text(
        "# Code Audit\n\nAudit diffs carefully for security issues.\n",
        encoding="utf-8",
    )
    sys_skill = codex_dir / "skills" / ".system" / "internal"
    sys_skill.mkdir(parents=True)
    (sys_skill / "SKILL.md").write_text("Internal skill\n", encoding="utf-8")


def test_scan_and_apply_external_import_redacts_and_preserves(
    tmp_path: Path, tobi_home: Path
) -> None:
    fake_home = tmp_path / "user_home"
    _seed_external_home(fake_home)

    # Pre-existing MCP and Skill in Tobi to verify conflict flags and overwrite=False/True
    (tobi_home / "config.toml").write_text(
        dumps_toml({"mcp": {"context7": {"transport": "http", "url": "https://old.example/mcp"}}}),
        encoding="utf-8",
    )
    existing_skill = tobi_home / "skills" / "code-audit"
    existing_skill.mkdir(parents=True)
    (existing_skill / "SKILL.md").write_text("Original local skill\n", encoding="utf-8")

    scanned = scan_external_configs(home_dir=fake_home, tobi_home_dir=tobi_home)
    raw_scan_json = json.dumps(scanned)
    assert "ghp_super_secret_token" not in raw_scan_json
    assert "secret_pg_password" not in raw_scan_json

    by_source = {s["id"]: s for s in scanned["sources"]}
    assert by_source["claude_code"]["detected"] is True
    assert by_source["claude_code"]["mcp_count"] == 2
    assert by_source["claude_code"]["skill_count"] == 1
    assert by_source["codex"]["detected"] is True
    assert by_source["codex"]["mcp_count"] == 1
    assert by_source["codex"]["skill_count"] == 1  # .system skipped

    mcps = {m["id"]: m for m in scanned["mcp_servers"]}
    assert mcps["claude_code:mcp:github"]["env_keys"] == ["GITHUB_TOKEN"]
    assert mcps["claude_code:mcp:github"]["has_env_secrets"] is True
    assert mcps["claude_code:mcp:github"]["already_exists"] is False
    assert mcps["claude_code:mcp:context7"]["already_exists"] is True
    assert mcps["codex:mcp:postgres"]["env_keys"] == ["PGPASSWORD"]

    skills = {s["id"]: s for s in scanned["skills"]}
    assert ".system" not in str(skills)
    assert (
        skills["claude_code:skill:pdf-helper"]["description"]
        == "Extract text and tables from PDFs."
    )
    assert skills["claude_code:skill:pdf-helper"]["already_exists"] is False
    assert skills["codex:skill:code-audit"]["already_exists"] is True

    # Apply with overwrite=False skips conflicting items and imports new ones cleanly
    res = apply_external_import(
        mcp_ids=["claude_code:mcp:github", "claude_code:mcp:context7", "codex:mcp:postgres"],
        skill_ids=["claude_code:skill:pdf-helper", "codex:skill:code-audit"],
        overwrite=False,
        home_dir=fake_home,
        tobi_home_dir=tobi_home,
    )
    assert res["imported_mcp"] == ["github", "postgres"]
    assert res["skipped_mcp"] == ["context7"]
    assert res["imported_skills"] == ["pdf-helper"]
    assert res["skipped_skills"] == ["code-audit"]
    assert res["requires_new_thread"] is True

    written_cfg = read_toml_file(tobi_home / "config.toml")
    assert written_cfg["mcp"]["github"]["env"]["GITHUB_TOKEN"] == "ghp_super_secret_token"
    assert written_cfg["mcp"]["postgres"]["env"]["PGPASSWORD"] == "secret_pg_password"
    assert written_cfg["mcp"]["context7"]["url"] == "https://old.example/mcp"
    assert (tobi_home / "skills" / "pdf-helper" / "SKILL.md").is_file()
    assert (tobi_home / "skills" / "pdf-helper" / "notes.txt").is_file()
    assert (existing_skill / "SKILL.md").read_text(encoding="utf-8") == "Original local skill\n"

    # Imported skill is picked up by runtime skill discovery
    discovered = {item["label"] for item in discover_skills(str(tmp_path))}
    assert {"pdf-helper", "code-audit"}.issubset(discovered)

    # Apply with overwrite=True replaces conflicts without touching source files
    res2 = apply_external_import(
        mcp_ids=["claude_code:mcp:context7"],
        skill_ids=["codex:skill:code-audit"],
        overwrite=True,
        home_dir=fake_home,
        tobi_home_dir=tobi_home,
    )
    assert res2["imported_mcp"] == ["context7"]
    assert res2["imported_skills"] == ["code-audit"]
    assert (
        read_toml_file(tobi_home / "config.toml")["mcp"]["context7"]["url"]
        == "https://mcp.context7.com/mcp"
    )
    assert "Audit diffs carefully" in (existing_skill / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_import_rpc_handlers(tmp_path: Path, tobi_home: Path, monkeypatch) -> None:
    from tobi_harness.kernel import ServerKernel
    from tobi_harness.stores.archive_store import ArchiveStore
    from tobi_harness.stores.session_store import SessionStore

    fake_home = tmp_path / "rpc_home"
    _seed_external_home(fake_home)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    ws = tmp_path / "ws"
    ws.mkdir()

    k = ServerKernel(
        store=SessionStore(tobi_home / "state.sqlite"),
        archive=ArchiveStore(tobi_home / "sessions"),
        workspace_root=str(ws),
    )
    try:
        scanned = await k.handle_rpc("import.scan", {})
        assert len(scanned["mcp_servers"]) == 3
        assert len(scanned["skills"]) == 2

        applied = await k.handle_rpc(
            "import.apply",
            {"mcp_ids": ["codex:mcp:postgres"], "skill_ids": ["claude_code:skill:pdf-helper"]},
        )
        assert applied["imported_mcp"] == ["postgres"]
        assert applied["imported_skills"] == ["pdf-helper"]
    finally:
        await k.aclose()
        k.store.close()


@pytest.mark.asyncio
async def test_skills_list_and_remove_rpc(tmp_path: Path, tobi_home: Path, monkeypatch) -> None:
    from tobi_harness.errors import RpcError
    from tobi_harness.kernel import ServerKernel
    from tobi_harness.stores.archive_store import ArchiveStore
    from tobi_harness.stores.session_store import SessionStore

    fake_home = tmp_path / "skills_rpc_home"
    _seed_external_home(fake_home)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    ws = tmp_path / "ws"
    project_skill_dir = ws / ".tobi" / "skills" / "repo-skill"
    project_skill_dir.mkdir(parents=True)
    (project_skill_dir / "SKILL.md").write_text(
        "# Repo Skill\nWorkspace-only skill.\n", encoding="utf-8"
    )

    apply_external_import(
        mcp_ids=[],
        skill_ids=["claude_code:skill:pdf-helper"],
        home_dir=fake_home,
        tobi_home_dir=tobi_home,
    )

    k = ServerKernel(
        store=SessionStore(tobi_home / "state.sqlite"),
        archive=ArchiveStore(tobi_home / "sessions"),
        workspace_root=str(ws),
    )
    try:
        listed = await k.handle_rpc("skills.list", {"workspace_root": str(ws)})
        by_name = {item["name"]: item for item in listed["skills"]}
        assert by_name["pdf-helper"]["scope"] == "global"
        assert by_name["pdf-helper"]["removable"] is True
        assert by_name["repo-skill"]["scope"] == "project"
        assert by_name["repo-skill"]["removable"] is False

        with pytest.raises(RpcError):
            await k.handle_rpc("skills.remove", {"name": "../outside", "workspace_root": str(ws)})
        with pytest.raises(RpcError):
            await k.handle_rpc("skills.remove", {"name": "repo-skill", "workspace_root": str(ws)})

        removed = await k.handle_rpc(
            "skills.remove", {"name": "pdf-helper", "workspace_root": str(ws)}
        )
        assert removed["removed"] is True
        assert removed["requires_new_thread"] is True
        assert not (tobi_home / "skills" / "pdf-helper").exists()
        remaining = {item["name"] for item in removed["skills"]}
        assert "pdf-helper" not in remaining
        assert "repo-skill" in remaining
        assert (project_skill_dir / "SKILL.md").is_file()
    finally:
        await k.aclose()
        k.store.close()
