"""Tests for hardened search_tools, OS-backed provider credential store, and redacted trace export."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tobi_core.types import TurnMeta

from tobi_harness.paths import credentials_path
from tobi_harness.providers.store import (
    active_credential_backend,
    credential_backend_status,
    delete_credential,
    list_configured_providers,
    load_credentials,
    migrate_credentials,
    save_credentials,
    set_credential,
)
from tobi_harness.stores.archive_store import ArchiveStore
from tobi_harness.stores.session_store import SessionStore
from tobi_harness.stores.trace_export import (
    REDACTED,
    build_session_trace,
    export_session_trace,
    redact_secrets,
)
from tobi_harness.tools import search_tools
from tobi_harness.tools.search_tools import SearchToolResult, glob, grep


def _write(ws: Path, rel: str, content: str | bytes) -> Path:
    p = ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        p.write_bytes(content)
    else:
        p.write_text(content, encoding="utf-8")
    return p


# ===========================================================================
# 1. search_tools: .gitignore, default skips, binary/size guards, caps, rg
# ===========================================================================


def test_grep_and_glob_respect_root_and_nested_gitignore(workspace: Path) -> None:
    _write(
        workspace,
        ".gitignore",
        "\n".join(
            [
                "# comment",
                "*.log",
                "!important.log",
                "/root_only.txt",
                "ignored_dir/",
                "*.tmp",
                "**/generated/**",
            ]
        )
        + "\n",
    )
    _write(workspace, "sub/.gitignore", "!keep.tmp\nlocal_secret.txt\n")

    _write(workspace, "keep.py", "NEEDLE in keep\n")
    _write(workspace, "debug.log", "NEEDLE in debug log\n")
    _write(workspace, "important.log", "NEEDLE in important log\n")
    _write(workspace, "root_only.txt", "NEEDLE in root only\n")
    _write(workspace, "sub/root_only.txt", "NEEDLE in nested root_only\n")
    _write(workspace, "ignored_dir/a.py", "NEEDLE in ignored dir\n")
    _write(workspace, "top.tmp", "NEEDLE in top tmp\n")
    _write(workspace, "sub/drop.tmp", "NEEDLE in sub drop tmp\n")
    _write(workspace, "sub/keep.tmp", "NEEDLE in sub keep tmp\n")
    _write(workspace, "sub/local_secret.txt", "NEEDLE in sub secret\n")
    _write(workspace, "local_secret.txt", "NEEDLE in root local_secret\n")
    _write(workspace, "pkg/generated/out.py", "NEEDLE in generated\n")

    res = grep(workspace, "NEEDLE", use_rg=False)
    assert res.ok
    files = set(res.file_paths or [])
    assert "keep.py" in files
    assert "important.log" in files
    assert "sub/root_only.txt" in files
    assert "sub/keep.tmp" in files
    assert "local_secret.txt" in files

    assert "debug.log" not in files
    assert "root_only.txt" not in files
    assert "ignored_dir/a.py" not in files
    assert "top.tmp" not in files
    assert "sub/drop.tmp" not in files
    assert "sub/local_secret.txt" not in files
    assert "pkg/generated/out.py" not in files

    # Explicitly targeting an ignored dir still searches inside it.
    explicit = grep(workspace, "NEEDLE", path="ignored_dir", use_rg=False)
    assert explicit.ok
    assert explicit.file_paths == ["ignored_dir/a.py"]

    # glob also honors root & nested .gitignore.
    gres = glob(workspace, "**/*")
    gfiles = set(gres.file_paths or [])
    assert "keep.py" in gfiles
    assert "important.log" in gfiles
    assert "sub/keep.tmp" in gfiles
    assert "debug.log" not in gfiles
    assert "ignored_dir/a.py" not in gfiles
    assert "sub/local_secret.txt" not in gfiles


def test_default_skip_dirs_skipped_unless_explicitly_targeted(workspace: Path) -> None:
    skip_dirs = [
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".pytest_work",
        "dist",
        "build",
        ".mypy_cache",
        ".ruff_cache",
    ]
    _write(workspace, "src/main.py", "TOKEN_ABC\n")
    for d in skip_dirs:
        _write(workspace, f"{d}/file.py", "TOKEN_ABC\n")

    res = grep(workspace, "TOKEN_ABC", use_rg=False)
    assert res.ok
    assert res.file_paths == ["src/main.py"]

    gres = glob(workspace, "**/*.py")
    assert gres.ok
    assert gres.file_paths == ["src/main.py"]

    # Explicitly targeting `build` searches inside it.
    res_build = grep(workspace, "TOKEN_ABC", path="build", use_rg=False)
    assert res_build.ok
    assert res_build.file_paths == ["build/file.py"]

    gres_build = glob(workspace, "*.py", path="build")
    assert gres_build.ok
    assert gres_build.file_paths == ["build/file.py"]


def test_grep_skips_binary_8kb_and_oversized_files(workspace: Path) -> None:
    _write(workspace, "good.txt", "FINDME here\n")
    # Binary file with NUL byte past 4KB but within 8KB sniff window.
    _write(workspace, "bin_at_6kb.dat", (b"FINDME " * 800) + b"\x00" + b"tail")
    # Oversized file (> 2MB default)
    _write(workspace, "huge.txt", "FINDME\n" + ("x" * (2 * 1024 * 1024 + 128)))

    res = grep(workspace, "FINDME", use_rg=False)
    assert isinstance(res, SearchToolResult)
    assert res.ok
    assert res.file_paths == ["good.txt"]
    assert res.metadata["skipped_binary"] >= 1
    assert res.metadata["skipped_oversized"] >= 1


def test_grep_and_glob_deterministic_caps_and_truncation_metadata(workspace: Path) -> None:
    for i in range(10):
        _write(workspace, f"f_{i:02d}.txt", f"MATCH line A {i}\nMATCH line B {i}\n")

    # Cap by max_matches
    res_m = grep(workspace, "MATCH", max_matches=5, use_rg=False)
    assert isinstance(res_m, SearchToolResult)
    assert res_m.ok
    assert res_m.truncated is True
    assert res_m.truncation_reason == "max_matches"
    assert res_m.metadata["matches"] == 5
    assert "[truncated: reason=max_matches;" in res_m.output
    assert res_m.raw_stdout == "5"
    # Deterministic alphabetical order
    assert res_m.file_paths == ["f_00.txt", "f_01.txt", "f_02.txt"]

    # Cap by max_files
    res_f = grep(workspace, "MATCH", max_files=2, use_rg=False)
    assert isinstance(res_f, SearchToolResult)
    assert res_f.truncated is True
    assert res_f.truncation_reason == "max_files"
    assert res_f.metadata["files_scanned"] == 2
    assert "[truncated: reason=max_files;" in res_f.output

    # Cap by max_output_bytes
    res_b = grep(workspace, "MATCH", max_output_bytes=80, use_rg=False)
    assert isinstance(res_b, SearchToolResult)
    assert res_b.truncated is True
    assert res_b.truncation_reason == "max_output_bytes"
    assert "[truncated: reason=max_output_bytes;" in res_b.output

    # glob cap by max_results
    gres = glob(workspace, "*.txt", max_results=3)
    assert isinstance(gres, SearchToolResult)
    assert gres.truncated is True
    assert gres.truncation_reason == "max_results"
    assert gres.file_paths == ["f_00.txt", "f_01.txt", "f_02.txt"]
    assert "[truncated: reason=max_results;" in gres.output


def test_grep_rg_fast_path_via_subproc_and_fallback(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(workspace, "a.py", "hello world\n")
    _write(workspace, "b.py", "hello again\n")
    (workspace / ".git").mkdir()

    calls: list[list[str]] = []

    def fake_run_sync(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        if "--help" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout="--no-require-git\n", stderr="")
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=".\\a.py:1:hello world\n.\\b.py:1:hello again\n.\\c.py:1:hello third\n",
            stderr="",
        )

    monkeypatch.setattr(
        search_tools.shutil, "which", lambda name: "/fake/rg" if name == "rg" else None
    )
    monkeypatch.setattr(search_tools.subproc, "run_sync", fake_run_sync)
    search_tools._RG_NO_REQUIRE_GIT_CACHE.clear()

    res = grep(workspace, "hello", max_matches=2)
    assert isinstance(res, SearchToolResult)
    assert res.ok
    assert res.metadata["backend"] == "rg"
    assert res.truncated is True
    assert res.truncation_reason == "max_matches"
    assert res.file_paths == ["a.py", "b.py"]
    assert "a.py:1: hello world" in res.output
    assert any("--no-require-git" in c for c in calls)

    # When rg exits 2 (e.g. unsupported regex feature), gracefully fall back to pure Python.
    def fake_rg_error(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--help" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout="--no-require-git\n", stderr="")
        return subprocess.CompletedProcess(argv, 2, stdout="", stderr="regex parse error")

    monkeypatch.setattr(search_tools.subproc, "run_sync", fake_rg_error)
    fallback = grep(workspace, "hello")
    assert isinstance(fallback, SearchToolResult)
    assert fallback.ok
    assert fallback.metadata["backend"] == "python"
    assert fallback.file_paths == ["a.py", "b.py"]


# ===========================================================================
# 2. providers/store.py: OS-backed credential storage & safe fallback
# ===========================================================================


def test_credential_store_windows_dpapi_and_migration(
    tobi_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TOBI_CREDENTIAL_BACKEND", raising=False)
    backend = active_credential_backend()
    if sys.platform == "win32":
        assert backend == "windows_dpapi"
        status = credential_backend_status()
        assert status["backend"] == "windows_dpapi"
        assert status["encrypted_at_rest"] is True

    # Write legacy plaintext credentials.json + unrelated plugins key
    creds_file = credentials_path()
    creds_file.parent.mkdir(parents=True, exist_ok=True)
    legacy_payload = {
        "providers": {"deepseek": "sk-legacy-plaintext-secret-9988"},
        "plugins": {"demo-plugin": {"TOKEN": "keep-me"}},
    }
    creds_file.write_text(json.dumps(legacy_payload), encoding="utf-8")

    # Transparently loads legacy plaintext
    loaded = load_credentials()
    assert loaded == {"deepseek": "sk-legacy-plaintext-secret-9988"}

    # Explicit migration encrypts at rest (on Windows) & preserves plugins bucket
    mig = migrate_credentials()
    assert mig["count"] == 1
    if sys.platform == "win32":
        assert mig["migrated"] is True
        assert mig["backend"] == "windows_dpapi"
        raw_text = creds_file.read_text(encoding="utf-8")
        assert "sk-legacy-plaintext-secret-9988" not in raw_text
        raw_json = json.loads(raw_text)
        assert raw_json["credential_backend"] == "windows_dpapi"
        assert raw_json["providers_encrypted"]["deepseek"].startswith("dpapi:")
        assert "providers" not in raw_json
        assert raw_json["plugins"] == {"demo-plugin": {"TOKEN": "keep-me"}}

    # Decrypts back accurately
    assert load_credentials() == {"deepseek": "sk-legacy-plaintext-secret-9988"}

    # set_credential & save_credentials round-trip + list_configured_providers status
    set_credential("openai", "sk-openai-dpapi-test-556677")
    assert load_credentials()["openai"] == "sk-openai-dpapi-test-556677"
    if sys.platform == "win32":
        assert "sk-openai-dpapi-test-556677" not in creds_file.read_text(encoding="utf-8")

    listed = list_configured_providers()
    assert listed["credential_backend"] == backend
    assert "sk-openai-dpapi-test-556677" not in str(listed)

    assert delete_credential("openai") is True
    assert "openai" not in load_credentials()
    assert delete_credential("nonexistent") is False
    assert delete_credential() is True
    assert load_credentials() == {}

    # Flat legacy credentials.json (no "providers" wrapper) + file_0600 override
    creds_file.write_text(json.dumps({"openai": "sk-flat-legacy-key-123456"}), encoding="utf-8")
    assert load_credentials() == {"openai": "sk-flat-legacy-key-123456"}
    monkeypatch.setenv("TOBI_CREDENTIAL_BACKEND", "file_0600")
    assert active_credential_backend() == "file_0600"
    assert credential_backend_status()["encrypted_at_rest"] is False
    set_credential("openai", "sk-file0600-key-777777")
    assert json.loads(creds_file.read_text(encoding="utf-8"))["credential_backend"] == "file_0600"
    assert load_credentials() == {"openai": "sk-file0600-key-777777"}


def test_credential_store_macos_keychain_backend_and_fallback(
    tobi_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tobi_harness.providers.store as pstore

    monkeypatch.delenv("TOBI_CREDENTIAL_BACKEND", raising=False)
    monkeypatch.setattr(pstore.sys, "platform", "darwin")
    monkeypatch.setattr(pstore, "_macos_security_bin", lambda: "/usr/bin/security")

    keychain_db: dict[tuple[str, str], str] = {}

    def fake_run_sync(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmd = argv[1]
        svc = argv[argv.index("-s") + 1]
        acct = argv[argv.index("-a") + 1]
        if cmd == "add-generic-password":
            secret = argv[argv.index("-w") + 1]
            keychain_db[(svc, acct)] = secret
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if cmd == "find-generic-password":
            if (svc, acct) in keychain_db:
                return subprocess.CompletedProcess(
                    argv, 0, stdout=keychain_db[(svc, acct)] + "\n", stderr=""
                )
            return subprocess.CompletedProcess(argv, 44, stdout="", stderr="not found")
        if cmd == "delete-generic-password":
            keychain_db.pop((svc, acct), None)
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="unknown")

    monkeypatch.setattr(pstore.subproc, "run_sync", fake_run_sync)

    assert active_credential_backend() == "macos_keychain"
    save_credentials({"anthropic": "sk-ant-macos-secret-112233"})

    # No plaintext key on disk
    raw_text = credentials_path().read_text(encoding="utf-8")
    assert "sk-ant-macos-secret-112233" not in raw_text
    raw_json = json.loads(raw_text)
    assert raw_json["credential_backend"] == "macos_keychain"
    assert raw_json["providers_index"] == ["anthropic"]

    assert load_credentials() == {"anthropic": "sk-ant-macos-secret-112233"}
    assert delete_credential("anthropic") is True
    assert load_credentials() == {}
    assert keychain_db == {}

    # Runtime failure in /usr/bin/security falls back safely to file_0600
    def failing_security(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 36, stdout="", stderr="keychain locked")

    monkeypatch.setattr(pstore.subproc, "run_sync", failing_security)
    set_credential("openai", "sk-fallback-macos-9999")
    assert load_credentials() == {"openai": "sk-fallback-macos-9999"}
    assert (
        json.loads(credentials_path().read_text(encoding="utf-8"))["credential_backend"]
        == "file_0600"
    )


def test_credential_store_linux_secret_service_and_headless_fallback(
    tobi_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tobi_harness.providers.store as pstore

    monkeypatch.delenv("TOBI_CREDENTIAL_BACKEND", raising=False)
    monkeypatch.setattr(pstore.sys, "platform", "linux")

    # Headless Linux without DBUS_SESSION_BUS_ADDRESS -> file_0600
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setattr(
        pstore.shutil,
        "which",
        lambda name: "/usr/bin/secret-tool" if name == "secret-tool" else None,
    )
    assert active_credential_backend() == "file_0600"

    # With D-Bus session bus + secret-tool -> linux_secret_service
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    assert active_credential_backend() == "linux_secret_service"

    secret_db: dict[tuple[str, str], str] = {}

    def fake_run_sync(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        subcmd = argv[1]
        svc = argv[argv.index("service") + 1]
        prov = argv[argv.index("provider") + 1]
        if subcmd == "store":
            # Secret MUST arrive via stdin, never in argv!
            stdin_obj = kwargs.get("stdin")
            assert stdin_obj is not None
            val = stdin_obj.read().decode("utf-8")
            assert val not in argv
            secret_db[(svc, prov)] = val
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if subcmd == "lookup":
            if (svc, prov) in secret_db:
                return subprocess.CompletedProcess(
                    argv, 0, stdout=secret_db[(svc, prov)], stderr=""
                )
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")
        if subcmd == "clear":
            secret_db.pop((svc, prov), None)
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")

    monkeypatch.setattr(pstore.subproc, "run_sync", fake_run_sync)

    set_credential("gemini", "AIzaSyLinuxSecretToolKey99887766")
    raw_text = credentials_path().read_text(encoding="utf-8")
    assert "AIzaSyLinuxSecretToolKey99887766" not in raw_text
    assert load_credentials() == {"gemini": "AIzaSyLinuxSecretToolKey99887766"}
    assert delete_credential("gemini") is True
    assert secret_db == {}


# ===========================================================================
# 3. stores/trace_export.py: Redacted Session Flight Recorder
# ===========================================================================


def test_trace_export_json_and_markdown_with_strict_secret_redaction(
    tobi_home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Configure a provider credential with a non-standard opaque secret and set TOBI_PAIRING_TOKEN
    opaque_provider_key = "custom-opaque-relay-token-xyz987654"
    pairing_token = "pair-live-secret-token-445566"
    set_credential("custom-relay", opaque_provider_key)
    monkeypatch.setenv("TOBI_PAIRING_TOKEN", pairing_token)

    sk_key = "sk-proj-abcDEF1234567890"
    ant_key = "sk-ant-api03-SECRETKEY998877"
    gemini_key = "AIzaSyD-1234567890abcdefGHIJ"
    gh_token = "ghp_1234567890abcdef1234567890abcd"
    slack_token = "xoxb-1234567890-abcdef123456"
    bearer_tok = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secretpayload"

    store = SessionStore(workspace / "state.sqlite")
    archive = ArchiveStore(workspace / "sessions")

    tid = "thr_trace_01"
    store.create_thread(
        {
            "thread_id": tid,
            "workspace_root": str(workspace),
            "title": f"Debug with {sk_key}",
            "provider": "anthropic",
            "model": "claude-sonnet-4-5",
            "provider_protocol": "anthropic_messages",
            "sandbox_policy": "workspace-write",
            "approval_policy": "on-request",
            "horizon_step": 3,
        }
    )

    turn_id = "turn_01"
    store.create_turn(
        {
            "turn_id": turn_id,
            "thread_id": tid,
            "status": "completed",
            "prompt": f"Check API with {ant_key} and TOBI_PAIRING_TOKEN={pairing_token}",
            "seq_start": 1,
            "seq_end": 7,
        }
    )

    t0 = 1_700_000_000.0
    store.append_event(tid, "turn.started", {"turn_id": turn_id}, ts=t0)
    store.append_event(
        tid,
        "item.started",
        {
            "turn_id": turn_id,
            "item_id": "itm_tc_1",
            "kind": "tool_call",
            "status": "running",
            "tool_name": "shell",
            "args": {
                "command": f"curl -H 'Authorization: Bearer {bearer_tok}' https://api.example.com",
                "authorization": f"Bearer {bearer_tok}",
            },
        },
        ts=t0 + 0.1,
    )
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": turn_id,
            "item_id": "itm_tc_1",
            "kind": "tool_call",
            "status": "completed",
            "tool_name": "shell",
            "args": {"command": f"echo {gh_token} {slack_token}"},
            "result": {
                "ok": True,
                "exit_code": 0,
                "output": f"gemini={gemini_key} relay={opaque_provider_key}",
                "file_paths": ["src/app.py"],
            },
            "archived_step_id": 1,
            "spilled": False,
        },
        ts=t0 + 0.35,
    )
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": turn_id,
            "item_id": "itm_fold_1",
            "kind": "folded_segment",
            "status": "completed",
            "segment": {
                "segment_id": "seg_1",
                "goal": "Investigate auth",
                "status": "folded",
                "folded": True,
                "summary": f"Checked token {sk_key} and header X-API-Key: supersecretheader99",
                "start_step": 1,
                "end_step": 2,
                "archived_steps": [1, 2],
                "pinned": False,
                "raw_tokens": 1200,
                "summary_tokens": 180,
            },
        },
        ts=t0 + 0.5,
    )
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": turn_id,
            "item_id": "itm_tel_1",
            "kind": "telemetry",
            "status": "completed",
            "telemetry": {
                "model": "claude-sonnet-4-5",
                "prompt_tokens": 2000,
                "cached_tokens": 1500,
                "uncached_tokens": 500,
                "cache_write_tokens": 0,
                "output_tokens": 300,
                "kv_hit_rate": 0.75,
                "output_tps": 42.5,
                "generation_ms": 700,
                "ttft_ms": 120,
                "horizon_step": 3,
                "cost": {
                    "pricing_source": "bundled",
                    "billing_mode": "pay_as_you_go",
                    "turn_cost_usd": 0.0045,
                    "session_cost_usd": 0.0045,
                    "cache_saved_usd": 0.0031,
                },
            },
        },
        ts=t0 + 0.8,
    )
    store.append_event(
        tid, "turn.completed", {"turn_id": turn_id, "status": "completed"}, ts=t0 + 1.0
    )

    # Archive a raw step containing multiple secrets
    archive.archive_step(
        tid,
        TurnMeta(
            step=1, tool_name="shell", commands=[f"export KEY={sk_key}"], returncodes=[0], ok=True
        ),
        f"stdout: {ant_key} {gemini_key} {gh_token} {slack_token} {opaque_provider_key} {pairing_token}",
    )

    out_json_path = workspace / "exports" / "trace.json"
    json_text = export_session_trace(store, archive, tid, format="json", output_path=out_json_path)
    md_text = export_session_trace(store, archive, tid, format="markdown")

    assert out_json_path.is_file()
    assert out_json_path.read_text(encoding="utf-8") == json_text

    # Verify ZERO secrets leaked in either JSON or Markdown exports
    all_secrets = [
        sk_key,
        ant_key,
        gemini_key,
        gh_token,
        slack_token,
        bearer_tok,
        opaque_provider_key,
        pairing_token,
        "supersecretheader99",
    ]
    for secret in all_secrets:
        assert secret not in json_text, f"secret leaked into JSON trace: {secret}"
        assert secret not in md_text, f"secret leaked into Markdown trace: {secret}"

    # Validate parsed JSON structure & metrics
    parsed = json.loads(json_text)
    assert parsed["thread"]["thread_id"] == tid
    assert parsed["summary"]["turn_count"] == 1
    assert parsed["summary"]["event_count"] == 6
    assert parsed["summary"]["tool_call_count"] == 1
    assert parsed["summary"]["tool_calls_ok"] == 1
    assert parsed["summary"]["folded_segment_count"] == 1
    assert parsed["summary"]["archived_step_count"] == 1
    assert parsed["summary"]["overall_kv_hit_rate"] == 0.75
    assert parsed["summary"]["session_cost_usd"] == pytest.approx(0.0045)
    assert parsed["summary"]["redactions_applied"] > 0

    assert len(parsed["tool_calls"]) == 1
    tc = parsed["tool_calls"][0]
    assert tc["tool_name"] == "shell"
    assert tc["status"] == "completed"
    assert tc["duration_ms"] == 250
    assert tc["archived_step_id"] == 1

    assert len(parsed["folded_segments"]) == 1
    assert parsed["folded_segments"][0]["segment_id"] == "seg_1"
    assert REDACTED in parsed["folded_segments"][0]["summary"]

    assert len(parsed["archived_steps"]) == 1
    assert parsed["archived_steps"][0]["step_id"] == 1
    assert REDACTED in parsed["archived_steps"][0]["preview"]

    # Validate Markdown sections
    assert "# Tobi Session Trace:" in md_text
    assert "## Telemetry & KV-Cache Summary" in md_text
    assert "75.00%" in md_text
    assert "## Tool Calls" in md_text
    assert "## Folded Segments" in md_text
    assert "## Archived Steps" in md_text
    assert "## Event Timeline" in md_text

    store.close()


def test_trace_export_estimated_ratio_honesty_idempotency_and_errors(workspace: Path) -> None:
    store = SessionStore(workspace / "state2.sqlite")
    tid = "thr_est"
    store.create_thread(
        {"thread_id": tid, "workspace_root": str(workspace), "model": "custom-local"}
    )
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": "t1",
            "item_id": "tel1",
            "kind": "telemetry",
            "telemetry": {
                "model": "custom-local",
                "prompt_tokens": 1000,
                "cached_tokens": 500,
                "output_tokens": 100,
                "kv_hit_rate": 0.5,
                "cost": {
                    "pricing_source": "estimated_ratio",
                    "turn_cost_usd": None,
                    "session_cost_usd": None,
                    "cache_saved_usd": None,
                },
            },
        },
    )

    trace = build_session_trace(store, None, tid, include_provider_credentials=False)
    assert trace["summary"]["pricing_source"] == "estimated_ratio"
    assert trace["summary"]["session_cost_usd"] is None
    assert trace["summary"]["cache_saved_usd"] is None

    # Redaction idempotency (must not double-wrap `[REDACTED]]`)
    sample = "Authorization: Bearer tok_secret_123456789\nX-API-Key: secret_val_999\nTOBI_PAIRING_TOKEN=pair123456"
    once = redact_secrets(sample, include_provider_credentials=False)
    twice = redact_secrets(once, include_provider_credentials=False)
    assert once == twice
    assert "[REDACTED]]" not in once

    with pytest.raises(ValueError):
        export_session_trace(store, None, tid, format="xml")
    with pytest.raises(KeyError):
        export_session_trace(store, None, "nonexistent-thread", format="json")

    # Failed & incomplete (running) tool calls + md alias
    store.append_event(
        tid,
        "item.started",
        {"turn_id": "t1", "item_id": "tc_fail", "kind": "tool_call", "tool_name": "shell"},
        ts=100.0,
    )
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": "t1",
            "item_id": "tc_fail",
            "kind": "tool_call",
            "tool_name": "shell",
            "result": {"ok": False, "exit_code": 1, "error": "boom sk-proj-failSecret123456"},
        },
        ts=100.4,
    )
    store.append_event(
        tid,
        "item.started",
        {"turn_id": "t1", "item_id": "tc_open", "kind": "tool_call", "tool_name": "grep"},
        ts=101.0,
    )
    md_alias = export_session_trace(
        store, None, tid, format="md", include_provider_credentials=False
    )
    assert "sk-proj-failSecret123456" not in md_alias
    t2 = build_session_trace(store, None, tid, include_provider_credentials=False)
    assert t2["summary"]["tool_calls_failed"] == 1
    statuses = {tc["item_id"]: tc["status"] for tc in t2["tool_calls"]}
    assert statuses["tc_fail"] == "failed"
    assert statuses["tc_open"] == "running"

    store.close()


# ===========================================================================
# 4. Wave 2: Stale server.json cleanup, trace.export RPC, honest doctor.py
# ===========================================================================


def test_shared_server_stale_cleanup_corrupt_dead_pid_unreachable_and_race(
    tobi_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    from tobi_cli import _shared_server as shared

    info_path = tobi_home / "run" / "server.json"
    info_path.parent.mkdir(parents=True, exist_ok=True)

    # 1. Corrupt JSON -> detected and removed
    info_path.write_text("{not valid json", encoding="utf-8")
    res_corrupt = shared.cleanup_stale_server_info(timeout=0.2)
    assert res_corrupt["removed"] is True
    assert res_corrupt["reason"] == "corrupt_json"
    assert not info_path.exists()

    # 2. Dead PID -> detected and removed immediately without hitting network
    info_path.write_text(
        json.dumps({"pid": 999_999_999, "url": "http://127.0.0.1:65432", "token": "t"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(shared, "_pid_is_alive", lambda pid: False)
    res_dead = shared.cleanup_stale_server_info(timeout=0.2)
    assert res_dead["removed"] is True
    assert res_dead["reason"] == "dead_pid"
    assert not info_path.exists()

    # 3. Live PID + unreachable port -> detected and removed via probe_shared_server
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]
    monkeypatch.setattr(shared, "_pid_is_alive", lambda pid: True)
    info_path.write_text(
        json.dumps({"pid": 12345, "url": f"http://127.0.0.1:{closed_port}", "token": "t"}),
        encoding="utf-8",
    )
    assert shared.probe_shared_server(timeout=0.25, cleanup_stale=True) is None
    assert not info_path.exists()

    # 4. Race protection: _unlink_if_unchanged refuses to unlink if a healthy server replaced it
    stale_bytes = b'{"pid": 1, "url": "http://127.0.0.1:1"}'
    fresh_bytes = b'{"pid": 2, "url": "http://127.0.0.1:8080", "token": "fresh"}'
    info_path.write_bytes(fresh_bytes)
    assert shared._unlink_if_unchanged(info_path, stale_bytes) is False
    assert info_path.read_bytes() == fresh_bytes

    # 5. ensure_shared_server cleans stale descriptor and spawns a fresh server
    info_path.write_text("{corrupt", encoding="utf-8")
    spawned: list[list[str]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> Any:
        spawned.append(list(cmd))
        # Simulate fresh healthy server writing server.json
        info_path.write_text(
            json.dumps({"pid": 54321, "url": "http://127.0.0.1:45678", "token": "tok_new"}),
            encoding="utf-8",
        )
        return object()

    orig_inspect = shared._inspect_server_info

    def fake_inspect(path: Path, *, timeout: float = 0.75):
        if path.exists() and "tok_new" in path.read_text(encoding="utf-8", errors="ignore"):
            return (
                {
                    "host": "127.0.0.1",
                    "port": 45678,
                    "url": "http://127.0.0.1:45678",
                    "ws_url": "ws://127.0.0.1:45678/ws",
                    "token": "tok_new",
                    "pid": 54321,
                },
                None,
                path.read_bytes(),
            )
        return orig_inspect(path, timeout=timeout)

    monkeypatch.setattr(shared.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(shared, "_inspect_server_info", fake_inspect)

    conn = shared.ensure_shared_server(timeout=1.5)
    assert conn is not None
    assert conn["token"] == "tok_new"
    assert len(spawned) == 1


async def test_trace_export_rpc_via_router_and_workspace_confinement(
    tobi_home: Path, workspace: Path
) -> None:
    from tobi_harness.app_server.router import Router
    from tobi_harness.errors import INVALID_PARAMS, PATH_OUTSIDE_WORKSPACE, THREAD_NOT_FOUND
    from tobi_harness.kernel import ServerKernel

    store = SessionStore(workspace / "rpc_state.sqlite")
    archive = ArchiveStore(workspace / "rpc_sessions")
    kernel = ServerKernel(store=store, archive=archive, workspace_root=str(workspace))
    router = Router(kernel, authenticated=True)
    assert "trace.export" in Router.REGISTERED_METHODS

    created = await kernel.handle_rpc(
        "thread.create", {"workspace_root": str(workspace), "bare": True}
    )
    tid = created["thread_id"]
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": "t1",
            "item_id": "itm_1",
            "kind": "assistant_message",
            "text": "leaked key sk-proj-RpcSecretKey12345678",
        },
    )

    # JSON export via Router + workspace output_path
    resp = await router.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "trace.export",
            "params": {"thread_id": tid, "format": "json", "output_path": "out/trace.json"},
        }
    )
    assert resp is not None and "result" in resp
    result = resp["result"]
    assert result["format"] == "json"
    assert result["thread_id"] == tid
    assert "sk-proj-RpcSecretKey12345678" not in result["content"]
    assert result["trace"]["thread"]["thread_id"] == tid
    out_file = Path(result["output_path"])
    assert out_file.is_file()
    assert "sk-proj-RpcSecretKey12345678" not in out_file.read_text(encoding="utf-8")

    # Markdown export via Router
    md_resp = await router.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "trace.export",
            "params": {"thread_id": tid, "format": "markdown"},
        }
    )
    assert md_resp is not None and "result" in md_resp
    assert "# Tobi Session Trace:" in md_resp["result"]["content"]
    assert "sk-proj-RpcSecretKey12345678" not in md_resp["result"]["content"]

    # Path traversal outside workspace rejected
    esc_resp = await router.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "trace.export",
            "params": {"thread_id": tid, "output_path": "../outside_trace.json"},
        }
    )
    assert esc_resp is not None and esc_resp["error"]["code"] == PATH_OUTSIDE_WORKSPACE

    # Invalid format -> INVALID_PARAMS; unknown thread -> THREAD_NOT_FOUND
    bad_fmt = await router.handle(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "trace.export",
            "params": {"thread_id": tid, "format": "yaml"},
        }
    )
    assert bad_fmt is not None and bad_fmt["error"]["code"] == INVALID_PARAMS

    missing_thr = await router.handle(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "trace.export",
            "params": {"thread_id": "thr_does_not_exist"},
        }
    )
    assert missing_thr is not None and missing_thr["error"]["code"] == THREAD_NOT_FOUND

    store.close()


def test_doctor_reports_credential_backend_and_honest_sandbox_status(
    tobi_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tobi_harness import doctor

    # 1. Windows without Docker or native helper: MUST NOT falsely claim OS filesystem confinement
    monkeypatch.delenv("TOBI_WIN_SANDBOX_HELPER", raising=False)
    monkeypatch.setattr(doctor, "_docker_status", lambda: (False, False, None))
    monkeypatch.setattr(doctor, "_win_native_sandbox_helper", lambda: None)

    monkeypatch.setenv("TOBI_CREDENTIAL_BACKEND", "file_0600")
    rep_win_no_docker = doctor.run_doctor(platform="win32")
    checks_map = {c["name"]: c for c in rep_win_no_docker["checks"]}
    assert "git_bash_available" in checks_map
    assert "pwsh_available" in checks_map
    assert "credential_backend" in checks_map
    assert "file_0600" in checks_map["credential_backend"]["detail"]
    assert rep_win_no_docker["credential_backend"]["backend"] == "file_0600"

    sb_win = checks_map["sandbox"]
    assert sb_win["ok"] is False
    assert "no OS filesystem confinement" in sb_win["detail"]
    assert "Job Object" in sb_win["detail"]
    assert sb_win["hint"] is not None

    # 2. Windows WITH Docker daemon ready: ok=True and still honest about local-os
    monkeypatch.setattr(doctor, "_docker_status", lambda: (True, True, "v27.1.0"))
    rep_win_docker = doctor.run_doctor(platform="win32")
    sb_win_docker = {c["name"]: c for c in rep_win_docker["checks"]}["sandbox"]
    assert sb_win_docker["ok"] is True
    assert "Docker container isolation" in sb_win_docker["detail"]
    assert "no native OS filesystem confinement" in sb_win_docker["detail"]

    # 3. Linux with bwrap vs without bwrap
    monkeypatch.setattr(doctor, "_docker_status", lambda: (False, False, None))
    monkeypatch.setattr(doctor, "_which", lambda cmd: "/usr/bin/bwrap" if cmd == "bwrap" else None)
    rep_linux_bwrap = doctor.run_doctor(platform="linux")
    linux_names = {c["name"] for c in rep_linux_bwrap["checks"]}
    assert "git_bash_available" not in linux_names
    assert "pwsh_available" not in linux_names
    sb_linux = {c["name"]: c for c in rep_linux_bwrap["checks"]}["sandbox"]
    assert sb_linux["ok"] is True
    assert "bwrap" in sb_linux["detail"]

    monkeypatch.setattr(doctor, "_which", lambda cmd: None)
    rep_linux_none = doctor.run_doctor(platform="linux")
    sb_linux_none = {c["name"]: c for c in rep_linux_none["checks"]}["sandbox"]
    assert sb_linux_none["ok"] is False
    assert "bwrap missing" in sb_linux_none["detail"]

    # 4. macOS with sandbox-exec vs without
    monkeypatch.setattr(
        doctor, "_which", lambda cmd: "/usr/bin/sandbox-exec" if cmd == "sandbox-exec" else None
    )
    rep_mac = doctor.run_doctor(platform="darwin")
    mac_names = {c["name"] for c in rep_mac["checks"]}
    assert "git_bash_available" not in mac_names
    assert "pwsh_available" not in mac_names
    sb_mac = {c["name"]: c for c in rep_mac["checks"]}["sandbox"]
    assert sb_mac["ok"] is True
    assert "sandbox-exec" in sb_mac["detail"]

    monkeypatch.setattr(doctor, "_which", lambda cmd: None)
    rep_mac_none = doctor.run_doctor(platform="darwin")
    sb_mac_none = {c["name"]: c for c in rep_mac_none["checks"]}["sandbox"]
    assert sb_mac_none["ok"] is False
    assert "sandbox-exec missing" in sb_mac_none["detail"]


# ===========================================================================
# 5. Wave 3: Config-driven overrides for search_tools, trace_export & tobi-cli
# ===========================================================================


def test_search_tools_config_toml_overrides(
    tobi_home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(
        workspace,
        ".tobi/config.toml",
        "\n".join(
            [
                "[tools.search]",
                'extra_skip_dirs = ["vendor_cache"]',
                "max_matches = 2",
                "max_file_bytes = 256",
                "rg_timeout_s = 7.5",
            ]
        )
        + "\n",
    )
    _write(workspace, "vendor_cache/skip.py", "NEEDLE\n")
    _write(workspace, "0_big.py", "NEEDLE\n" + ("a" * 512))
    _write(workspace, "a.py", "NEEDLE 1\nNEEDLE 2\nNEEDLE 3\n")

    # Config caps & extra_skip_dirs apply automatically
    res = grep(workspace, "NEEDLE", use_rg=False)
    assert isinstance(res, SearchToolResult)
    assert res.ok
    assert res.file_paths == ["a.py"]
    assert res.truncated is True
    assert res.truncation_reason == "max_matches"
    assert res.metadata["matches"] == 2
    assert res.metadata["skipped_oversized"] >= 1

    # Explicit caller args override config.toml
    res_override = grep(workspace, "NEEDLE", max_matches=10, max_file_bytes=2048, use_rg=False)
    assert res_override.ok
    assert res_override.truncated is False
    assert set(res_override.file_paths or []) == {"a.py", "0_big.py"}

    # Explicit path override still searches inside extra_skip_dirs
    res_vendor = grep(workspace, "NEEDLE", path="vendor_cache", use_rg=False)
    assert res_vendor.file_paths == ["vendor_cache/skip.py"]

    # glob also honors extra_skip_dirs
    gres = glob(workspace, "**/*.py")
    assert "vendor_cache/skip.py" not in (gres.file_paths or [])
    assert "a.py" in (gres.file_paths or [])

    # rg fast-path honors rg_timeout_s from config.toml
    (workspace / ".git").mkdir()
    seen_timeouts: list[float | None] = []

    def fake_run_sync(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--help" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout="--no-require-git\n", stderr="")
        seen_timeouts.append(kwargs.get("timeout"))
        return subprocess.CompletedProcess(argv, 0, stdout="a.py:1:NEEDLE 1\n", stderr="")

    monkeypatch.setattr(
        search_tools.shutil, "which", lambda name: "/fake/rg" if name == "rg" else None
    )
    monkeypatch.setattr(search_tools.subproc, "run_sync", fake_run_sync)
    search_tools._RG_NO_REQUIRE_GIT_CACHE.clear()

    rg_res = grep(workspace, "NEEDLE", use_rg=True)
    assert rg_res.ok
    assert seen_timeouts == [7.5]


def test_trace_export_config_toml_custom_redaction(
    tobi_home: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(
        workspace,
        ".tobi/config.toml",
        "\n".join(
            [
                "[trace]",
                'extra_redact_patterns = ["CORP_SECRET_[0-9]{6}"]',
                'extra_sensitive_env_vars = ["MY_INTERNAL_TOKEN"]',
            ]
        )
        + "\n",
    )
    monkeypatch.setenv("MY_INTERNAL_TOKEN", "internal-corp-val-889900")

    store = SessionStore(workspace / "trace_cfg.sqlite")
    tid = "thr_cfg_trace"
    store.create_thread({"thread_id": tid, "workspace_root": str(workspace), "model": "m"})
    store.append_event(
        tid,
        "item.completed",
        {
            "turn_id": "t1",
            "item_id": "i1",
            "kind": "tool_call",
            "tool_name": "shell",
            "args": {"my_internal_token": "dict-field-secret-11"},
            "result": {
                "ok": True,
                "exit_code": 0,
                "output": (
                    "pat=CORP_SECRET_123456 "
                    "live=internal-corp-val-889900 "
                    "MY_INTERNAL_TOKEN=inline-other-secret"
                ),
            },
        },
    )

    out_json = export_session_trace(
        store, None, tid, format="json", include_provider_credentials=False
    )
    out_md = export_session_trace(
        store, None, tid, format="markdown", include_provider_credentials=False
    )

    for leaked in (
        "CORP_SECRET_123456",
        "internal-corp-val-889900",
        "inline-other-secret",
        "dict-field-secret-11",
    ):
        assert leaked not in out_json
        assert leaked not in out_md

    # Direct redact_secrets also respects workspace_root config
    red = redact_secrets(
        "token CORP_SECRET_654321 and internal-corp-val-889900",
        workspace_root=str(workspace),
        include_provider_credentials=False,
    )
    assert "CORP_SECRET_654321" not in red
    assert "internal-corp-val-889900" not in red
    store.close()


async def test_cli_timeouts_idle_reset_and_model_fallback_cleanup(
    tobi_home: Path, workspace: Path
) -> None:
    import asyncio

    from tobi_cli.cli import (
        _drain_until_turn_done,
        _split_prompt,
        build_parser,
        resolve_turn_timeout,
    )
    from tobi_cli.tui_app import TobiTuiApp
    from tobi_cli.tui_format import format_banner

    # 1. --timeout flag parsing and _split_prompt handling
    rest, prompt = _split_prompt(["--timeout", "600", "fix", "bug"])
    assert prompt == "fix bug"
    parsed = build_parser().parse_args(rest)
    assert parsed.timeout == 600.0

    # 2. resolve_turn_timeout precedence: explicit > config.toml [cli].turn_timeout_s > default
    _write(workspace, ".tobi/config.toml", "[cli]\nturn_timeout_s = 420\n")
    assert resolve_turn_timeout(None, workspace_root=str(workspace), default=120.0) == 420.0
    assert resolve_turn_timeout(90.0, workspace_root=str(workspace), default=120.0) == 90.0
    assert resolve_turn_timeout(0.0, workspace_root=str(workspace), default=120.0) is None

    # 3. _drain_until_turn_done resets idle timeout per streamed event
    class _StreamingClient:
        def __init__(self) -> None:
            self._idx = 0
            self._events = [
                {
                    "params": {
                        "event": "item.delta",
                        "payload": {"kind": "assistant_message", "delta": {"text": "a"}},
                    }
                },
                {
                    "params": {
                        "event": "item.delta",
                        "payload": {"kind": "assistant_message", "delta": {"text": "b"}},
                    }
                },
                {
                    "params": {
                        "event": "item.completed",
                        "payload": {"kind": "assistant_message", "text": "ab"},
                    }
                },
                {
                    "params": {
                        "event": "turn.completed",
                        "payload": {"turn_id": "t1", "status": "completed"},
                    }
                },
            ]

        async def next_event(self) -> dict[str, Any]:
            await asyncio.sleep(0.06)
            ev = self._events[self._idx]
            self._idx += 1
            return ev

    # Total time ~0.24s > idle_timeout=0.14s, yet completes because each event resets idle clock!
    collected: list[dict[str, Any]] = []
    await _drain_until_turn_done(_StreamingClient(), "thr_1", collected, idle_timeout=0.14)
    assert len(collected) == 4

    # 4. TUI turn idle wait resets on streamed activity
    class _DummyClient:
        async def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            return {"turn_id": "t1"}

    app = TobiTuiApp(
        _DummyClient(),
        thread_id="thr_1",
        workspace_root=str(workspace),
        snapshot={},
        turn_timeout_s=0.15,
    )
    assert app._turn_idle_timeout_s == 0.15

    # No hardcoded "claude-sonnet-4-5" display fallback when model is omitted
    footer = app._footer_text()
    assert "claude-sonnet-4-5" not in footer
    assert "<unconfigured>" in footer

    banner = format_banner({"thread_id": "thr_1"}, provider_configured=False, use_rich=False)
    assert "claude-sonnet-4-5" not in banner
    assert "<unconfigured>" in banner

    # Simulate active turn receiving periodic activity beyond 0.15s total wall-clock
    loop = asyncio.get_running_loop()
    turn_done: asyncio.Future[Any] = loop.create_future()
    app._local_turn_done = turn_done

    async def _feed_activity() -> None:
        import time as _t

        for _ in range(3):
            await asyncio.sleep(0.07)
            app._turn_last_activity_ts = _t.monotonic()
        if not turn_done.done():
            turn_done.set_result("completed")

    feeder = asyncio.create_task(_feed_activity())
    await app._run_local_turn("hi", turn_done)
    await feeder
    assert turn_done.done() and turn_done.result() == "completed"
