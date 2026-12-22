"""Unit tests for the declarative sandbox environment contract (sandbox/env.py)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tobi_harness.sandbox.env import (
    DEFAULT_DEPS_DIR,
    ENV_HASH_LEN,
    EnvContractError,
    EnvTrustStore,
    EnvUntrustedError,
    compute_env_hash,
    detect_env_changes,
    expand_env_value,
    load_env_config,
    parse_env_yaml_bytes,
    resolve_deps_dir,
    resolve_env_status,
    validate_workspace_relpath,
)

SAMPLE_YAML = """
id: tobi-dev
base: python:3.12-slim
deps_dir: ${TOBI_PERSISTENT_ROOT}/tobi-deps
lockfiles:
  - pyproject.toml
  - uv.lock
setup:
  - name: 创建独立虚拟环境
    run: uv venv ${TOBI_DEPS_DIR}/.venv
artifacts:
  - dist
vars:
  VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/bin
secrets:
  build: [NPM_TOKEN]
  runtime: [OPENAI_API_KEY]
network:
  ports: [3000, 8000]
gc:
  keep_previous_bases: 1
"""


def _write_env(ws: Path, text: str = SAMPLE_YAML) -> Path:
    tobi = ws / ".tobi"
    tobi.mkdir(parents=True, exist_ok=True)
    path = tobi / "env.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _write_lockfiles(ws: Path) -> None:
    (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (ws / "uv.lock").write_text("version = 1\n", encoding="utf-8")


def test_parse_yaml_validates_contract_and_returns_sha(tmp_path: Path) -> None:
    _write_env(tmp_path)
    loaded = load_env_config(tmp_path)
    assert loaded is not None
    cfg, raw, sha = loaded
    assert cfg.id == "tobi-dev"
    assert cfg.base == "python:3.12-slim"
    assert cfg.deps_dir == DEFAULT_DEPS_DIR
    assert cfg.lockfiles == ["pyproject.toml", "uv.lock"]
    assert cfg.setup[0].run.startswith("uv venv")
    assert cfg.artifacts == ["dist"]
    assert cfg.vars["VIRTUAL_ENV"] == "${TOBI_DEPS_DIR}/.venv"
    assert cfg.secrets.build == ["NPM_TOKEN"]
    assert cfg.secrets.runtime == ["OPENAI_API_KEY"]
    assert cfg.network.ports == [3000, 8000]
    assert cfg.gc.keep_previous_bases == 1
    assert raw == (tmp_path / ".tobi" / "env.yaml").read_bytes()
    assert sha == hashlib.sha256(raw).hexdigest()


def test_load_missing_returns_none(tmp_path: Path) -> None:
    assert load_env_config(tmp_path) is None


@pytest.mark.parametrize(
    "bad_yaml",
    [
        "",
        "- just\n- a list\n",
        "base: \n  nested: [1]\n",
        "base: python\nnetwork:\n  ports: [0]\n",
        "base: python\nnetwork:\n  ports: [70000]\n",
        "base: python\nnetwork:\n  ports: [true]\n",
        "base: python\nnetwork:\n  ports: ['3000']\n",
        "base: python\nnetwork:\n  ports: [3000.0]\n",
        "base: python\ngc:\n  keep_previous_bases: -1\n",
        "base: python\ngc:\n  keep_previous_bases: false\n",
        "base: python\ngc:\n  keep_previous_bases: true\n",
        "base: python\ngc:\n  keep_previous_bases: '2'\n",
        "base: python\nvars:\n  '1BAD': x\n",
        "base: python\nsetup:\n  - name: empty\n    run: '   '\n",
        "base: python\ndeps_dir: relative/deps\n",
        "base: python\ndeps_dir: /workspace/deps\n",
        "base: python\ndeps_dir: /tmp/deps\n",
        "base: python\ndeps_dir: /data\n",
        "base: python\ndeps_dir: ${TOBI_PERSISTENT_ROOT}\n",
        "base: python\ndeps_dir: ${TOBI_PERSISTENT_ROOT}/../escape\n",
        "base: python\ndeps_dir: ${TOBI_DEPS_DIR}/nested\n",
        "base: python\nartifacts: ['.']\n",
        "base: python\nlockfiles: ['./']\n",
        "base: python\ndockerfile: .\n",
        "base: 'bad image'\n",
    ],
)
def test_invalid_contract_rejected(tmp_path: Path, bad_yaml: str) -> None:
    with pytest.raises(EnvContractError):
        parse_env_yaml_bytes(bad_yaml.encode("utf-8"), workspace_root=tmp_path)


@pytest.mark.parametrize(
    "bad_path",
    [
        "/etc/passwd",
        "C:\\\\Windows\\\\system32",
        "\\\\server\\\\share",
        "../outside",
        "a/../../outside",
        "a/../b",
        "bad\x00name",
        ".",
        "./",
    ],
)
def test_workspace_relpath_rejects_escape(tmp_path: Path, bad_path: str) -> None:
    with pytest.raises(EnvContractError):
        validate_workspace_relpath(tmp_path, bad_path)


def test_workspace_relpath_rejects_symlink_escape(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = ws / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(EnvContractError):
        validate_workspace_relpath(ws, "link.txt")
    with pytest.raises(EnvContractError):
        validate_workspace_relpath(ws, "sub/../file.txt")
    assert validate_workspace_relpath(ws, "sub/file.txt").is_relative_to(ws.resolve())


def test_hash_ignores_runtime_fields_but_tracks_lockfiles(tmp_path: Path) -> None:
    _write_env(tmp_path)
    _write_lockfiles(tmp_path)
    cfg, _raw, _sha = load_env_config(tmp_path)  # type: ignore[misc]
    h1 = compute_env_hash(cfg, tmp_path)
    assert len(h1) == ENV_HASH_LEN
    assert h1 == compute_env_hash(cfg, tmp_path)

    variant = (
        SAMPLE_YAML.replace("ports: [3000, 8000]", "ports: [9999]")
        .replace("VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv", "VIRTUAL_ENV: /elsewhere")
        .replace("runtime: [OPENAI_API_KEY]", "runtime: [ANTHROPIC_API_KEY]")
        .replace("keep_previous_bases: 1", "keep_previous_bases: 5")
    )
    cfg2, _sha2 = parse_env_yaml_bytes(variant.encode(), workspace_root=tmp_path)
    assert compute_env_hash(cfg2, tmp_path) == h1

    (tmp_path / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    h2 = compute_env_hash(cfg, tmp_path)
    assert h2 != h1

    (tmp_path / "pyproject.toml").unlink()
    h3 = compute_env_hash(cfg, tmp_path)
    assert h3 != h2

    cfg_base, _s = parse_env_yaml_bytes(
        SAMPLE_YAML.replace("python:3.12-slim", "python:3.11-slim").encode(),
        workspace_root=tmp_path,
    )
    assert compute_env_hash(cfg_base, tmp_path) != h3


def test_detect_env_changes_reports_changed_lockfiles(tmp_path: Path) -> None:
    _write_env(tmp_path)
    _write_lockfiles(tmp_path)
    cfg, _raw, _sha = load_env_config(tmp_path)  # type: ignore[misc]
    first = detect_env_changes(cfg, tmp_path)
    assert first["changed"] is False
    assert first["changed_lockfiles"] == []

    prev_hash = first["env_hash"]
    prev_lockfiles = first["lockfiles"]
    assert (
        detect_env_changes(
            cfg, tmp_path, previous_env_hash=prev_hash, previous_lockfiles=prev_lockfiles
        )["changed"]
        is False
    )

    (tmp_path / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    diff = detect_env_changes(
        cfg, tmp_path, previous_env_hash=prev_hash, previous_lockfiles=prev_lockfiles
    )
    assert diff["changed"] is True
    assert diff["env_hash_changed"] is True
    assert diff["changed_lockfiles"] == ["uv.lock"]


def test_trust_store_pins_sha_and_tracks_built_hash(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    _write_env(ws)
    _write_lockfiles(ws)
    sha = hashlib.sha256((ws / ".tobi" / "env.yaml").read_bytes()).hexdigest()
    db = tmp_path / "state.sqlite"
    store = EnvTrustStore(db)
    try:
        assert store.get_trust(ws) is None
        with pytest.raises(EnvContractError):
            store.trust_env(ws, "not-a-sha")
        with pytest.raises(EnvUntrustedError):
            store.trust_env(ws, "0" * 64)
        rec = store.trust_env(ws, sha)
        assert rec["trusted_sha256"] == sha
        assert rec["trusted"] is True
        assert rec["env_hash"]
        assert rec["built_env_hash"] is None

        built = store.record_build(
            ws, rec["env_hash"], image_ref="tobi-env/proj:abc", runtime="docker"
        )
        assert built["built_env_hash"] == rec["env_hash"]
        assert built["image_ref"] == "tobi-env/proj:abc"
        assert built["runtime"] == "docker"
        assert built["trusted_sha256"] == sha

        # Re-trusting with a changed file preserves the last built hash.
        _write_env(ws, SAMPLE_YAML.replace("python:3.12-slim", "python:3.11-slim"))
        sha2 = hashlib.sha256((ws / ".tobi" / "env.yaml").read_bytes()).hexdigest()
        rec2 = store.trust_env(ws, sha2)
        assert rec2["trusted_sha256"] == sha2
        assert rec2["built_env_hash"] == rec["env_hash"]
        assert rec2["env_hash"] != rec["env_hash"]
        assert store.revoke_trust(ws) is True
        assert store.get_trust(ws) is None
    finally:
        store.close()
    # Persistence survives reopening the SQLite database.
    store2 = EnvTrustStore(db)
    try:
        assert store2.get_trust(ws) is None
    finally:
        store2.close()


def test_resolve_env_status_states_and_expansion(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    db = tmp_path / "state.sqlite"

    empty = resolve_env_status(ws, db_path=db)
    assert empty["present"] is False
    assert empty["trusted"] is False
    assert empty["trust_state"] == "untrusted"
    assert empty["env_hash"] is None

    _write_env(ws)
    _write_lockfiles(ws)
    untrusted = resolve_env_status(ws, db_path=db)
    assert untrusted["present"] is True
    assert untrusted["trust_state"] == "untrusted"
    assert untrusted["trusted"] is False
    assert untrusted["env_hash"] and len(untrusted["env_hash"]) == ENV_HASH_LEN
    assert untrusted["expanded_deps_dir"] == "/data/tobi-deps"
    assert untrusted["full_vars"]["VIRTUAL_ENV"] == "/data/tobi-deps/.venv"
    assert untrusted["secret_keys"] == {
        "build": ["NPM_TOKEN"],
        "runtime": ["OPENAI_API_KEY"],
    }
    assert untrusted["ports"] == [3000, 8000]
    assert untrusted["stale"] is True

    store = EnvTrustStore(db)
    try:
        sha = hashlib.sha256((ws / ".tobi" / "env.yaml").read_bytes()).hexdigest()
        store.trust_env(ws, sha)
        trusted = resolve_env_status(ws, trust_store=store)
        assert trusted["trust_state"] == "trusted"
        assert trusted["trusted"] is True
        assert trusted["changed"] is False
        store.record_build(ws, trusted["env_hash"], runtime="docker")
        current = resolve_env_status(ws, trust_store=store)
        assert current["base_current"] is True
        assert current["base_stale"] is False
        assert current["stale"] is False

        (tmp_path / "proj" / "uv.lock").write_text("version = 2\n", encoding="utf-8")
        stale = resolve_env_status(ws, trust_store=store)
        assert stale["trust_state"] == "trusted"  # env.yaml itself unchanged
        assert stale["base_stale"] is True
        assert stale["stale"] is True

        _write_env(ws, SAMPLE_YAML.replace("python:3.12-slim", "python:3.11-slim"))
        changed = resolve_env_status(ws, trust_store=store)
        assert changed["trust_state"] == "stale"
        assert changed["changed"] is True
        assert changed["trusted"] is False
    finally:
        store.close()


def test_strict_int_fields_reject_bool_and_string() -> None:
    cfg, _sha = parse_env_yaml_bytes(
        b"base: python\nnetwork:\n  ports: [1, 65535]\ngc:\n  keep_previous_bases: 0\n"
    )
    assert cfg.network.ports == [1, 65535]
    assert cfg.gc.keep_previous_bases == 0
    for bad in (
        b"base: python\nnetwork:\n  ports: [true]\n",
        b"base: python\ngc:\n  keep_previous_bases: false\n",
    ):
        with pytest.raises(EnvContractError):
            parse_env_yaml_bytes(bad)


def test_deps_and_placeholder_expansion() -> None:
    assert resolve_deps_dir(DEFAULT_DEPS_DIR, persistent_root="/home/sbx") == (
        "/home/sbx/tobi-deps"
    )
    assert resolve_deps_dir("/data/tobi-deps") == "/data/tobi-deps"
    assert resolve_deps_dir("/home/sbx/deps", persistent_root="/home/sbx") == "/home/sbx/deps"
    for outside in ("/workspace/deps", "/tmp/deps", "/data", "/data/../tmp/deps"):
        with pytest.raises(EnvContractError):
            resolve_deps_dir(outside)
    with pytest.raises(EnvContractError):
        resolve_deps_dir(DEFAULT_DEPS_DIR, persistent_root="/workspace")
    with pytest.raises(EnvContractError):
        expand_env_value("${TOBI_DEPS_DIR}", persistent_root="/data", deps_dir="/etc/deps")
    with pytest.raises(EnvContractError):
        resolve_deps_dir(DEFAULT_DEPS_DIR, persistent_root="/")
    with pytest.raises(EnvContractError):
        resolve_deps_dir("/data/tobi-deps", persistent_root="/home/sbx")
    assert (
        expand_env_value(
            "${TOBI_DEPS_DIR}/.venv",
            persistent_root="/data",
            deps_dir="/data/tobi-deps",
        )
        == "/data/tobi-deps/.venv"
    )
    assert expand_env_value("${TOBI_PERSISTENT_ROOT}/x", persistent_root="/data") == "/data/x"
    with pytest.raises(EnvContractError):
        resolve_deps_dir("/")
    with pytest.raises(EnvContractError):
        resolve_deps_dir("${TOBI_PERSISTENT_ROOT}")
