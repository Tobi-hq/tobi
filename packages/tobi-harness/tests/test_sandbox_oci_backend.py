"""Tests for the built-in ``sandbox-oci`` backend, tier-3 build, and safe GC."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tobi_harness.errors import RpcError
from tobi_harness.sandbox import env as env_mod
from tobi_harness.sandbox import oci_build, oci_runtime, oci_scale
from tobi_harness.sandbox.oci_backend import OciSandboxBackend, OciSandboxSession


class FakeExecutor:
    """Stateful fake OCI CLI executor (records argv, simulates resources)."""

    def __init__(self, runtime: oci_runtime.OciRuntime) -> None:
        self.runtime = runtime
        self.calls: list[list[str]] = []
        self.extra_envs: list[dict[str, str] | None] = []
        self.images: dict[str, dict[str, Any]] = {}
        self.containers: dict[str, dict[str, Any]] = {}
        self.volumes: dict[str, dict[str, Any]] = {}
        self.build_rc = 0
        self.build_stdout = "Step 1/1 : FROM base\nSuccessfully built\n"
        self.build_stderr = ""
        self.run_stdout = ""
        self.run_rc = 0
        self.handler: Any = None
        self.build_dockerfile_text = ""
        self.build_context_entries: list[str] = []
        self.build_context_files: list[str] = []

    def run(
        self,
        args: list[str],
        *,
        timeout: float = 60.0,
        extra_env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> Any:
        args = [str(a) for a in args]
        self.calls.append(args)
        self.extra_envs.append(dict(extra_env) if extra_env else None)
        if self.handler is not None:
            res = self.handler(self, args)
            if res is not None:
                return res
        cmd = args[0] if args else ""
        if cmd == "build":
            tag = args[args.index("--tag") + 1]
            labels: dict[str, str] = {}
            for i, tok in enumerate(args):
                if tok == "--label" and i + 1 < len(args):
                    k, _, v = args[i + 1].partition("=")
                    labels[k] = v
            if "--file" in args:
                df = Path(args[args.index("--file") + 1])
                self.build_dockerfile_text = df.read_text(encoding="utf-8")
            ctx = Path(args[-1])
            if ctx.is_dir():
                self.build_context_entries = sorted(p.name for p in ctx.iterdir())
                self.build_context_files = sorted(
                    p.relative_to(ctx).as_posix()
                    for p in ctx.rglob("*")
                    if p.is_file() or p.is_symlink()
                )
            if self.build_rc == 0:
                self.images[tag] = {
                    "labels": labels,
                    "created": "2026-01-04T00:00:00Z",
                }
            return SimpleNamespace(
                returncode=self.build_rc,
                stdout=self.build_stdout,
                stderr=self.build_stderr,
            )
        if cmd == "image":
            sub = args[1]
            if sub == "inspect":
                ref = args[-1]
                img = self.images.get(ref)
                if img is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no such image")
                payload = {
                    "Id": f"sha256-{ref}",
                    "Created": img.get("created", ""),
                    "Config": {"Labels": img.get("labels") or {}},
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            if sub == "ls":
                refs: list[str] = []
                want_label = False
                for tok in args:
                    if tok.startswith("label=tobi.managed=true"):
                        want_label = True
                for ref, img in self.images.items():
                    labels = img.get("labels") or {}
                    if want_label and str(labels.get("tobi.managed", "")).lower() != "true":
                        continue
                    refs.append(ref)
                return SimpleNamespace(
                    returncode=0, stdout="\n".join(refs) + ("\n" if refs else ""), stderr=""
                )
            if sub == "tag":
                src, dst = args[2], args[3]
                if src not in self.images:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no such image")
                self.images[dst] = {
                    "labels": dict(self.images[src].get("labels") or {}),
                    "created": "2026-01-05T00:00:00Z",
                }
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            if sub == "rm":
                ref = args[-1]
                if ref in self.images:
                    del self.images[ref]
                    return SimpleNamespace(returncode=0, stdout=ref, stderr="")
                return SimpleNamespace(returncode=1, stdout="", stderr="no such image")
        if cmd == "volume":
            sub = args[1]
            if sub == "create":
                labels: dict[str, str] = {}
                for i, tok in enumerate(args):
                    if tok == "--label" and i + 1 < len(args):
                        k, _, v = args[i + 1].partition("=")
                        labels[k] = v
                name = args[-1]
                self.volumes[name] = {"name": name, "labels": labels}
                return SimpleNamespace(returncode=0, stdout=name, stderr="")
            if sub == "inspect":
                name = args[-1]
                vol = self.volumes.get(name)
                if vol is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no volume")
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({"Name": name, "Labels": vol["labels"]}),
                    stderr="",
                )
            if sub == "ls":
                names = [
                    n
                    for n, v in self.volumes.items()
                    if str(v["labels"].get("tobi.managed", "")).lower() == "true"
                ]
                return SimpleNamespace(
                    returncode=0,
                    stdout="\n".join(names) + ("\n" if names else ""),
                    stderr="",
                )
            if sub == "rm":
                name = args[-1]
                if name in self.volumes:
                    del self.volumes[name]
                    return SimpleNamespace(returncode=0, stdout=name, stderr="")
                return SimpleNamespace(returncode=1, stdout="", stderr="no volume")
        if cmd == "ps":
            ids = [
                cid
                for cid, c in self.containers.items()
                if str(c.get("labels", {}).get("tobi.managed", "")).lower() == "true"
            ]
            return SimpleNamespace(
                returncode=0, stdout="\n".join(ids) + ("\n" if ids else ""), stderr=""
            )
        if cmd == "container":
            if args[1] == "inspect":
                cid = args[-1]
                c = self.containers.get(cid)
                if c is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr="no container")
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps(
                        {
                            "Id": cid,
                            "Name": c.get("name", cid),
                            "Config": {"Labels": c.get("labels") or {}},
                        }
                    ),
                    stderr="",
                )
        if cmd == "rm":
            target = args[-1]
            removed = False
            for cid, c in list(self.containers.items()):
                if cid == target or c.get("name") == target:
                    del self.containers[cid]
                    removed = True
            return SimpleNamespace(
                returncode=0 if removed else 1, stdout=target if removed else "", stderr=""
            )
        if cmd == "run":
            self._simulate_run_side_effects(args)
            return SimpleNamespace(returncode=self.run_rc, stdout=self.run_stdout, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def _simulate_run_side_effects(self, args: list[str]) -> None:
        name = ""
        labels: dict[str, str] = {}
        mounts: dict[str, str] = {}
        for i, tok in enumerate(args):
            if tok == "--name" and i + 1 < len(args):
                name = args[i + 1]
            if tok == "--label" and i + 1 < len(args):
                k, _, v = args[i + 1].partition("=")
                labels[k] = v
            if tok == "--volume" and i + 1 < len(args):
                raw_vol = args[i + 1]
                # Handle Windows drive-letter prefixes like C:\path:/backup[:ro]
                if len(raw_vol) >= 3 and raw_vol[1] == ":" and raw_vol[2] in ("\\", "/"):
                    rest = raw_vol[2:].split(":")
                    if len(rest) >= 2:
                        mounts[rest[1]] = raw_vol[:2] + rest[0]
                else:
                    spec = raw_vol.split(":")
                    if len(spec) >= 2:
                        mounts[spec[1]] = spec[0]
        inner = " ".join(args[-4:])
        if "tar -cf /backup/" in inner:
            # Create a placeholder tar file in the host archive directory.
            idx = inner.find("tar -cf /backup/")
            tail = inner[idx + len("tar -cf /backup/") :]
            filename = tail.split()[0]
            host_dir = mounts.get("/backup")
            if host_dir:
                Path(host_dir).mkdir(parents=True, exist_ok=True)
                (Path(host_dir) / filename).write_bytes(b"tobi-snapshot")
        if name:
            self.containers.setdefault(name, {"name": name, "labels": dict(labels)})


def _runtime(available: bool = True) -> oci_runtime.OciRuntime:
    return oci_runtime.OciRuntime(
        available=available,
        engine="docker" if available else None,
        version="24.0.7" if available else "",
        binary="/usr/bin/docker" if available else None,
        platform="darwin",
        mode="local",
        daemon_available=available,
        reason="" if available else "no usable runtime",
        tried=() if available else ("apple-container", "docker", "podman"),
    )


ENV_YAML = """\
id: tobi-dev
base: python:3.12-slim
lockfiles:
  - uv.lock
setup:
  - name: create venv
    run: uv venv ${TOBI_DEPS_DIR}/.venv
  - name: install
    run: uv pip install --python ${TOBI_DEPS_DIR}/.venv -e '.[dev]'
artifacts:
  - dist
  - build
vars:
  VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/bin:/bin
secrets:
  build: [NPM_TOKEN]
  runtime: [OPENAI_API_KEY]
network:
  ports: [3000]
gc:
  keep_previous_bases: 1
"""


def _make_workspace(
    tmp_path: Path,
    *,
    trusted: bool = True,
    name: str = "project",
) -> tuple[Path, env_mod.EnvTrustStore, env_mod.EnvConfig, str]:
    ws = tmp_path / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / ".tobi").mkdir(exist_ok=True)
    (ws / ".tobi" / "env.yaml").write_text(ENV_YAML, encoding="utf-8")
    (ws / "uv.lock").write_text('[[package]]\nname = "demo"\nversion = "1.0"\n', encoding="utf-8")
    store = env_mod.EnvTrustStore(tmp_path / f"{name}.sqlite")
    loaded = env_mod.load_env_config(ws)
    assert loaded is not None
    cfg, _raw, sha = loaded
    if trusted:
        store.trust_env(ws, sha)
    env_hash = env_mod.compute_env_hash(cfg, ws)
    return ws, store, cfg, env_hash


def _backend(
    tmp_path: Path,
    store: env_mod.EnvTrustStore,
    executor: FakeExecutor | None = None,
    runtime: oci_runtime.OciRuntime | None = None,
    **kwargs: Any,
) -> tuple[OciSandboxBackend, FakeExecutor]:
    rt = runtime or _runtime(True)
    ex = executor or FakeExecutor(rt)
    be = OciSandboxBackend(
        runtime=rt,
        executor=ex,
        state_dir=tmp_path / "oci-state",
        env_trust_store=store,
        **kwargs,
    )
    return be, ex


def _seed_image(
    ex: FakeExecutor,
    ref: str,
    *,
    managed: bool = True,
    workspace: str | None = None,
    env_hash: str | None = None,
    created: str = "2026-01-01T00:00:00Z",
) -> None:
    labels: dict[str, str] = {}
    if managed:
        labels = {"tobi.managed": "true"}
        if workspace:
            labels["tobi.workspace_id"] = workspace
        if env_hash:
            labels["tobi.env_hash"] = env_hash
    ex.images[ref] = {"labels": labels, "created": created}


# -- capabilities / runtime honesty -----------------------------------------


def test_capabilities_and_runtime_probe(tmp_path: Path) -> None:
    _ws, store, _cfg, _hash = _make_workspace(tmp_path)
    be, _ex = _backend(tmp_path, store)
    caps = be.info.capabilities
    assert caps.supports_env_build is True
    assert caps.supports_snapshots is True
    assert caps.supports_fork is True
    assert caps.supports_artifact_relay is True
    assert caps.persistent_root == "/data"
    assert be.info.backend_id == "sandbox-oci"
    probe = be.detect_runtime()
    assert probe["available"] is True
    assert probe["engine"] == "docker"
    assert probe["version"] == "24.0.7"


def test_runtime_unavailable_maps_to_32034_and_no_fake_support(tmp_path: Path) -> None:
    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    rt = _runtime(False)
    be = OciSandboxBackend(
        runtime=rt,
        executor=None,
        state_dir=tmp_path / "oci-state",
        env_trust_store=store,
    )
    assert be.detect_runtime()["available"] is False
    with pytest.raises(RpcError) as exc:
        import asyncio

        asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert exc.value.code == -32034
    with pytest.raises(RpcError) as exc2:
        import asyncio

        asyncio.run(be.env_gc(str(ws)))
    assert exc2.value.code == -32034
    with pytest.raises(RpcError) as exc3:
        import asyncio

        asyncio.run(be.create_session("t1", str(ws), "workspace-write"))
    assert exc3.value.code == -32034


# -- trusted tier-3 builds ---------------------------------------------------


def test_env_build_rejects_untrusted_and_tampered(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path, trusted=False)
    be, ex = _backend(tmp_path, store)
    with pytest.raises(RpcError) as exc:
        asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert exc.value.code == -32031
    assert not any(call and call[0] == "build" for call in ex.calls)

    # Trust, then tamper with env.yaml on disk.
    loaded = env_mod.load_env_config(ws)
    assert loaded is not None
    store.trust_env(ws, loaded[2])
    (ws / ".tobi" / "env.yaml").write_text(
        ENV_YAML.replace("python:3.12-slim", "python:3.11-slim"), encoding="utf-8"
    )
    with pytest.raises(RpcError) as exc2:
        asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert exc2.value.code == -32031
    assert not any(call and call[0] == "build" for call in ex.calls)


def test_env_build_success_labels_cache_logs_and_secrets(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store, config={"build_secrets": {"NPM_TOKEN": "super-secret"}})
    ex.build_stdout = (
        "using token super-secret for registry\nStep 1/1 : FROM base\nSuccessfully built\n"
    )
    logs: list[str] = []
    res = asyncio.run(be.env_build(str(ws), env_hash, {}, on_log=logs.append))
    assert res["ok"] is True
    slug = oci_build.workspace_slug(ws)
    ref = f"tobi-env/{slug}:{env_hash}"
    assert res["image_ref"] == ref
    assert res["env_hash"] == env_hash
    build_call = next(call for call in ex.calls if call and call[0] == "build")
    assert "tobi.managed=true" in build_call
    assert f"tobi.workspace_id={slug}" in build_call
    assert f"tobi.env_hash={env_hash}" in build_call
    assert "--secret" in build_call
    assert "id=NPM_TOKEN,env=NPM_TOKEN" in build_call
    # Secret value is passed only through the CLI env, never in argv/logs.
    assert "super-secret" not in " ".join(build_call)
    secret_env = next(e for e in ex.extra_envs if e and "NPM_TOKEN" in e)
    assert secret_env["NPM_TOKEN"] == "super-secret"
    assert secret_env.get("DOCKER_BUILDKIT") == "1"
    assert "super-secret" not in res["logs"]
    assert "super-secret" not in "\n".join(logs)
    assert logs  # emitted build log lines
    # Generated Dockerfile keeps deps outside /workspace and does not bake vars.
    assert "TOBI_DEPS_DIR=/data/tobi-deps" in ex.build_dockerfile_text
    assert "FROM python:3.12-slim" in ex.build_dockerfile_text
    assert "/data/tobi-deps/.venv" in ex.build_dockerfile_text
    assert "VIRTUAL_ENV" not in ex.build_dockerfile_text
    assert ".tobi" not in ex.build_context_entries
    assert "COPY . /workspace" not in ex.build_dockerfile_text
    assert "--mount=type=bind,source=.,target=/workspace" in ex.build_dockerfile_text
    assert "--mount=type=secret,id=NPM_TOKEN,env=NPM_TOKEN" in ex.build_dockerfile_text
    assert "super-secret" not in ex.build_dockerfile_text
    assert "uv.lock" in ex.build_context_files
    assert all(
        not item.startswith((".env", ".git/", ".tobi/", "dist/")) for item in ex.build_context_files
    )

    # Cached second build (labels match) skips a second build invocation.
    builds_before = sum(1 for c in ex.calls if c and c[0] == "build")
    res2 = asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert res2["ok"] is True and res2.get("cached") is True
    builds_after = sum(1 for c in ex.calls if c and c[0] == "build")
    assert builds_after == builds_before


def test_env_build_failure_reports_logs(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    ex.build_rc = 1
    ex.build_stderr = "ERROR: dependency resolution failed"
    res = asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert res["ok"] is False
    assert "dependency resolution failed" in res["error"]
    assert "dependency resolution failed" in res["logs"]
    assert res.get("image_ref") is None


def test_generated_dockerfile_bind_and_secret_mounts_only_when_needed(
    tmp_path: Path,
) -> None:
    ws, _store, cfg, _env_hash = _make_workspace(tmp_path)
    text = oci_build.render_generated_dockerfile(cfg, bind_steps={1}, secret_ids=["NPM_TOKEN"])
    assert text.startswith("# syntax=docker/dockerfile:1\n")
    assert "COPY" not in text
    assert "COPY . /workspace" not in text
    lines = text.splitlines()
    venv_line = next(line for line in lines if "uv venv" in line)
    assert "--mount=type=bind" not in venv_line
    assert "--mount=type=secret" not in venv_line
    install_line = next(line for line in lines if "uv pip install" in line)
    assert "--mount=type=bind,source=.,target=/workspace" in install_line
    assert "--mount=type=secret,id=NPM_TOKEN,env=NPM_TOKEN" in install_line
    assert ",rw" not in install_line  # bind mount stays read-only (default)
    no_secret = oci_build.render_generated_dockerfile(cfg, bind_steps={1}, secret_ids=[])
    assert "--mount=type=secret" not in no_secret

    raw = (
        b"id: minimal\nbase: python:3.12-slim\n"
        b"setup:\n  - name: venv\n    run: uv venv ${TOBI_DEPS_DIR}/.venv\n"
    )
    cfg_min, _sha = env_mod.parse_env_yaml_bytes(raw)
    assert oci_build.collect_build_inputs(ws, cfg_min) == []
    minimal = oci_build.render_generated_dockerfile(cfg_min)
    assert "--mount=type=bind" not in minimal
    assert "COPY" not in minimal


def test_build_context_minimal_filtered_hardlinked_and_no_copytree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import os
    import shutil as _shutil

    ws, store, cfg, env_hash = _make_workspace(tmp_path)
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (ws / "dist").mkdir()
    (ws / "dist" / "out.js").write_text("bundle", encoding="utf-8")
    (ws / ".git").mkdir()
    (ws / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (ws / ".tobi" / "config.toml").write_text("token = 'x'\n", encoding="utf-8")
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
    for name in (".env", ".npmrc", "id_rsa", "secret.pem", "credentials.json"):
        (ws / name).write_text(f"SECRET_{name}=1\n", encoding="utf-8")

    inputs = oci_build.collect_build_inputs(ws, cfg)
    assert inputs == ["."]
    tmp_root, dockerfile = oci_build.prepare_build_context(
        ws,
        cfg,
        inputs=inputs,
        dockerfile_text=oci_build.render_generated_dockerfile(cfg),
    )
    try:
        ctx = tmp_root / "ctx"
        assert (ctx / "uv.lock").is_file()
        assert (ctx / "src" / "app.py").is_file()
        if os.stat(ws).st_dev == os.stat(tmp_root).st_dev:
            assert os.path.samefile(ws / "uv.lock", ctx / "uv.lock")
            assert os.path.samefile(ws / "src" / "app.py", ctx / "src" / "app.py")
        assert not (ctx / ".env").exists()
        assert not (ctx / ".npmrc").exists()
        assert not (ctx / "id_rsa").exists()
        assert not (ctx / "secret.pem").exists()
        assert not (ctx / "credentials.json").exists()
        assert not (ctx / ".git").exists()
        assert not (ctx / ".tobi").exists()
        assert not (ctx / "dist").exists()
        assert not (ctx / "node_modules").exists()
        assert dockerfile.is_file()
    finally:
        _shutil.rmtree(tmp_root, ignore_errors=True)

    # A custom Dockerfile receives only filtered inputs plus the Dockerfile itself.
    (ws / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    cfg_custom = cfg.model_copy(update={"dockerfile": "Dockerfile"})
    tmp2, df2 = oci_build.prepare_build_context(ws, cfg_custom)
    try:
        ctx2 = tmp2 / "ctx"
        assert (ctx2 / "Dockerfile").is_file()
        assert not (ctx2 / ".env").exists()
        assert not (ctx2 / ".tobi").exists()
        assert df2 == ctx2 / "Dockerfile"
    finally:
        _shutil.rmtree(tmp2, ignore_errors=True)

    # Build path must not call shutil.copytree at all.
    be, ex = _backend(tmp_path, store)

    def _forbid_copytree(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("full-repo copytree is forbidden")

    monkeypatch.setattr(oci_build.shutil, "copytree", _forbid_copytree)
    res = asyncio.run(be.env_build(str(ws), env_hash, {}))
    assert res["ok"] is True
    assert "src/app.py" in ex.build_context_files
    assert "uv.lock" in ex.build_context_files
    for forbidden in (".env", ".npmrc", "id_rsa", "secret.pem", "credentials.json"):
        assert forbidden not in ex.build_context_files
    assert not any(
        f.startswith((".git/", ".tobi/", "dist/", "node_modules/")) for f in ex.build_context_files
    )


def test_build_requires_buildkit_and_fails_explicitly(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    rt = oci_runtime.OciRuntime(
        available=True,
        engine=oci_runtime.ENGINE_APPLE_CONTAINER,
        version="1.0.0",
        binary="/usr/bin/container",
        platform="darwin",
        mode="local",
        daemon_available=True,
    )
    ex = FakeExecutor(rt)
    be = OciSandboxBackend(
        runtime=rt,
        executor=ex,
        state_dir=tmp_path / "oci-state",
        env_trust_store=store,
    )
    res = asyncio.run(
        be.env_build(
            str(ws),
            env_hash,
            {},
            config={"build_secrets": {"NPM_TOKEN": "token-value"}},
        )
    )
    assert res["ok"] is False
    assert "BuildKit" in res["error"]
    assert "refusing" in res["error"]
    assert "token-value" not in res["logs"]
    assert not any(call and call[0] == "build" for call in ex.calls)

    # Builder rejecting RUN --mount is surfaced explicitly, never silently downgraded.
    ws2, store2, _cfg2, env_hash2 = _make_workspace(tmp_path, name="dockerfail")
    be2, ex2 = _backend(tmp_path, store2)
    ex2.build_rc = 1
    ex2.build_stderr = "the --mount option requires BuildKit"
    res2 = asyncio.run(be2.env_build(str(ws2), env_hash2, {}))
    assert res2["ok"] is False
    assert "BuildKit" in res2["error"]
    assert "refusing" in res2["error"]


# -- safe GC -----------------------------------------------------------------


def test_env_gc_only_removes_labeled_old_images_and_orphans(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, _hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    slug = oci_build.workspace_slug(ws)
    refs = {}
    for idx, digest in enumerate(["aaaa11111111", "bbbb22222222", "cccc33333333", "dddd44444444"]):
        ref = f"tobi-env/{slug}:{digest}"
        refs[digest] = ref
        _seed_image(
            ex,
            ref,
            workspace=slug,
            env_hash=digest,
            created=f"2026-01-0{idx + 1}T00:00:00Z",
        )
    _seed_image(ex, "ubuntu:24.04", managed=False)
    _seed_image(
        ex,
        f"tobi-snapshot/{slug}:snap",
        workspace=slug,
        env_hash="dddd44444444",
        created="2026-02-01T00:00:00Z",
    )
    _seed_image(
        ex,
        "tobi-env/other-workspace:eeee55555555",
        workspace="other-workspace",
        env_hash="eeee55555555",
        created="2026-01-01T00:00:00Z",
    )
    ex.containers["c1"] = {
        "name": "tobi-orphan-1",
        "labels": {"tobi.managed": "true", "tobi.role": "exec"},
    }
    ex.containers["c2"] = {
        "name": "tobi-active-1",
        "labels": {"tobi.managed": "true", "tobi.role": "exec"},
    }
    ex.containers["c3"] = {
        "name": "tobi-session-1",
        "labels": {"tobi.managed": "true", "tobi.role": "session"},
    }
    ex.volumes["v-relay"] = {
        "name": "v-relay",
        "labels": {"tobi.managed": "true", "tobi.role": "relay"},
    }
    ex.volumes["v-tier2"] = {
        "name": "v-tier2",
        "labels": {"tobi.managed": "true", "tobi.role": "tier2"},
    }
    gc_session = asyncio.run(be.create_session("gc-thread", str(ws), "workspace-write"))
    gc_session._active_containers.add("c2")

    candidates = asyncio.run(be.env_gc_candidates(str(ws)))
    assert sorted(candidates) == sorted([refs["aaaa11111111"], refs["bbbb22222222"]])

    out = asyncio.run(be.env_gc(str(ws), "dddd44444444", prune_orphans=True))
    assert sorted(out["removed_images"]) == sorted([refs["aaaa11111111"], refs["bbbb22222222"]])
    assert "c1" not in ex.containers and "tobi-orphan-1" in out["removed_containers"]
    assert "c2" in ex.containers  # protected active container
    assert "c3" in ex.containers  # session-role containers are never GC'd
    assert "v-relay" not in ex.volumes and "v-relay" in out["removed_volumes"]
    assert "v-tier2" in ex.volumes  # persistent tier-2 volume never auto-pruned
    assert "ubuntu:24.04" in ex.images
    assert f"tobi-snapshot/{slug}:snap" in ex.images
    assert "tobi-env/other-workspace:eeee55555555" in ex.images
    assert refs["cccc33333333"] in ex.images and refs["dddd44444444"] in ex.images

    # Verify protected active container is honored when passed via backend state.
    gc_session._active_containers.discard("c2")
    ex.containers["c2"]["labels"]["tobi.role"] = "helper"
    out2 = asyncio.run(be.env_gc(str(ws), "dddd44444444", prune_orphans=True))
    assert "c2" not in ex.containers  # no longer protected once role helper
    assert out2["removed_images"] == []


def test_select_gc_images_keeps_previous_and_protected() -> None:
    images = [
        {
            "ref": "tobi-env/ws:h4",
            "created": "2026-01-04",
            "labels": {
                "tobi.managed": "true",
                "tobi.workspace_id": "ws",
                "tobi.env_hash": "h4",
            },
        },
        {
            "ref": "tobi-env/ws:h3",
            "created": "2026-01-03",
            "labels": {
                "tobi.managed": "true",
                "tobi.workspace_id": "ws",
                "tobi.env_hash": "h3",
            },
        },
        {
            "ref": "tobi-env/ws:h2",
            "created": "2026-01-02",
            "labels": {
                "tobi.managed": "true",
                "tobi.workspace_id": "ws",
                "tobi.env_hash": "h2",
            },
        },
    ]
    keep, remove = oci_build.select_gc_images(
        images, workspace="ws", current_hash="h4", keep_previous=1, protected_hashes={"h2"}
    )
    assert "tobi-env/ws:h2" not in remove
    assert "tobi-env/ws:h4" in keep


# -- session tier mounts / policy -------------------------------------------


def test_session_three_tier_mounts_and_env_scrub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    monkeypatch.setenv("OPENAI_API_KEY", "host-secret")
    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    session = asyncio.run(be.create_session("t1", str(ws), "workspace-write"))
    assert isinstance(session, OciSandboxSession)
    args = session.build_run_argv("echo hi", container_name="tobi-test", env={"EXTRA_FLAG": "1"})
    joined = "|".join(args)
    assert args[0] == "run"
    assert f"{session.workspace_root}:/workspace" in joined
    for rel in ("dist", "build"):
        vol = oci_build.tier2_volume_name(session.workspace_root, rel)
        assert f"{vol}:/workspace/{rel}" in joined
    assert "TOBI_PERSISTENT_ROOT=/data" in joined
    assert "TOBI_DEPS_DIR=/data/tobi-deps" in joined
    assert "VIRTUAL_ENV=/data/tobi-deps/.venv" in joined
    assert "NODE_PATH=/data/tobi-deps/node_modules" in joined
    assert "CARGO_HOME=/data/tobi-deps/cargo" in joined
    assert "PATH=/data/tobi-deps/.venv/bin:/usr/bin:/bin" in joined
    assert "EXTRA_FLAG=1" in joined
    assert "OPENAI_API_KEY" not in joined
    assert "--read-only" in args
    assert "--network" in args and "none" in args
    assert "--cap-drop=ALL" in args
    assert "--security-opt=no-new-privileges" in args
    assert args[-3:] == ["/bin/sh", "-c", "echo hi"]

    session.set_policy("read-only")
    ro_args = session.build_run_argv("ls", container_name="tobi-ro")
    ro_joined = "|".join(ro_args)
    assert f"{session.workspace_root}:/workspace:ro" in ro_joined
    for rel in ("dist", "build"):
        vol = oci_build.tier2_volume_name(session.workspace_root, rel)
        assert f"{vol}:/workspace/{rel}:ro" in ro_joined
    with pytest.raises(RpcError) as exc:
        session._ensure_writable_path("dist/app.js")
    assert exc.value.code == -32013 or exc.value.code < 0

    # Relay mount is read-only at /data/relay.
    relay_session = OciSandboxSession(
        thread_id="t2",
        workspace_root=str(ws),
        runtime=be._runtime,
        executor=ex,
        image="python:3.12-slim",
        relay_id="relay-abc123",
    )
    relay_args = relay_session.build_run_argv("true", container_name="tobi-relay")
    relay_joined = "|".join(relay_args)
    assert f"{oci_build.relay_volume_name('relay-abc123')}:/data/relay:ro" in relay_joined


def test_session_picks_built_tier3_image_when_present(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    slug = oci_build.workspace_slug(ws)
    built_ref = f"tobi-env/{slug}:{env_hash}"
    _seed_image(ex, built_ref, workspace=slug, env_hash=env_hash)
    session = asyncio.run(be.create_session("t1", str(ws), "workspace-write"))
    assert session.image == built_ref
    assert session.env_hash == env_hash
    status = asyncio.run(session.status())
    assert status.health["image"] == built_ref
    assert len(status.health["tier2_volumes"]) == 2


# -- snapshots / fork / artifacts -------------------------------------------


def test_snapshot_save_list_delete_and_fork_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    slug = oci_build.workspace_slug(ws)
    built_ref = f"tobi-env/{slug}:{env_hash}"
    _seed_image(ex, built_ref, workspace=slug, env_hash=env_hash)
    asyncio.run(be.create_session("t1", str(ws), "workspace-write"))
    # Pre-create tier-2 volume so snapshot archives it.
    vol = oci_build.tier2_volume_name(ws, "dist")
    ex.volumes[vol] = {
        "name": vol,
        "labels": {"tobi.managed": "true", "tobi.role": "tier2"},
    }
    saved = asyncio.run(be.snapshot_save("t1", str(ws), "before-tests", include_tier2=True))
    assert saved["snapshot_id"].startswith("snap-")
    assert saved["includes_tier2"] is True
    assert saved["env_hash"] == env_hash
    assert any(ref.startswith(f"tobi-snapshot/{slug}:") for ref in ex.images)
    listed = asyncio.run(be.snapshot_list(str(ws)))
    ids = [s["snapshot_id"] for s in listed["snapshots"]]
    assert saved["snapshot_id"] in ids
    assert any(s.get("kind") == "base" for s in listed["snapshots"])

    # Fork from snapshot: readonly + relay seeds archives into relay volume.
    # Use fake git helper for readonly? readonly requires no git.
    forked = asyncio.run(
        be.fork(
            snapshot_id=saved["snapshot_id"],
            count=2,
            workspace_mode="readonly",
            relay_artifacts=True,
        )
    )
    assert len(forked["instances"]) == 2
    assert forked.get("relay_id", "").startswith("relay-")
    for inst in forked["instances"]:
        assert inst["status"] == "ready"
        assert inst["workspace_root"] == str(ws.resolve())
        assert inst["snapshot_id"] == saved["snapshot_id"]
        fsess = be._sessions[inst["session_id"]]
        assert fsess.readonly is True
        assert fsess.policy == "read-only"
    assert any(oci_build.relay_volume_name(forked["relay_id"]) in ex.volumes for _ in [0])

    deleted = asyncio.run(be.snapshot_delete(saved["snapshot_id"]))
    assert deleted is True
    assert asyncio.run(be.snapshot_delete(saved["snapshot_id"])) is False
    listed2 = asyncio.run(be.snapshot_list(str(ws)))
    assert saved["snapshot_id"] not in [s["snapshot_id"] for s in listed2["snapshots"]]


def test_fork_worktree_mode_uses_git_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    (ws / ".git").mkdir()
    be, ex = _backend(tmp_path, store)
    _seed_image(
        ex,
        f"tobi-env/{oci_build.workspace_slug(ws)}:{env_hash}",
        workspace=oci_build.workspace_slug(ws),
        env_hash=env_hash,
    )
    asyncio.run(be.create_session("t1", str(ws), "workspace-write"))
    git_calls: list[list[str]] = []

    def fake_run_sync(argv: list[str], **kwargs: Any) -> Any:
        git_calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(oci_scale, "run_sync", fake_run_sync)
    out = asyncio.run(
        be.fork(
            source_thread_id="t1",
            count=1,
            workspace_mode="worktree",
            relay_artifacts=False,
        )
    )
    assert len(out["instances"]) == 1
    inst = out["instances"][0]
    assert inst["workspace_root"] != str(ws.resolve())
    assert "worktrees" in inst["workspace_root"]
    assert any("worktree" in call and "add" in call for call in git_calls)

    # Fork must fail clearly on non-git workspace in worktree mode.
    ws2, store2, _cfg2, _hash2 = _make_workspace(tmp_path, name="nogit")
    be2, ex2 = _backend(tmp_path, store2)
    asyncio.run(be2.create_session("t2", str(ws2), "workspace-write"))
    with pytest.raises(RpcError):
        asyncio.run(be2.fork(source_thread_id="t2", count=1, workspace_mode="worktree"))


def test_artifact_export_import_validation_and_relay(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, env_hash = _make_workspace(tmp_path)
    be, ex = _backend(tmp_path, store)
    slug = oci_build.workspace_slug(ws)
    _seed_image(ex, f"tobi-env/{slug}:{env_hash}", workspace=slug, env_hash=env_hash)
    asyncio.run(be.create_session("t1", str(ws), "workspace-write"))
    vol = oci_build.tier2_volume_name(ws, "dist")
    ex.volumes[vol] = {
        "name": vol,
        "labels": {"tobi.managed": "true", "tobi.role": "tier2"},
    }
    (ws / "dist").mkdir()
    (ws / "dist" / "app.js").write_text("hello", encoding="utf-8")
    exported = asyncio.run(be.artifact_export("t1", str(ws), paths=["dist"], destination="host"))
    assert exported["destination"] == "host"
    assert exported["total_bytes"] == 5
    assert exported["files"][0]["path"] == "dist/app.js"
    assert Path(exported["files"][0]["host_path"]).as_posix().endswith("dist/app.js")

    # Paths outside configured artifacts are rejected.
    with pytest.raises(RpcError):
        asyncio.run(be.artifact_export("t1", str(ws), paths=["src"], destination="host"))
    with pytest.raises(RpcError):
        asyncio.run(be.artifact_export("t1", str(ws), paths=["../etc"], destination="host"))

    # Relay export/import (fake helper prints wc -c output).
    def handler(executor: FakeExecutor, args: list[str]) -> Any:
        if args and args[0] == "run":
            inner = " ".join(args[-5:])
            if "cp -a" in inner and "wc -c" in inner:
                if "/relay/" in inner and "cd /relay/" in inner:
                    return SimpleNamespace(returncode=0, stdout="5\t./app.js\n", stderr="")
                return SimpleNamespace(returncode=0, stdout="5\tdist/app.js\n", stderr="")
        return None

    ex.handler = handler
    relay_exp = asyncio.run(be.artifact_export("t1", str(ws), paths=["dist"], destination="relay"))
    relay_id = relay_exp["relay_id"]
    assert relay_id.startswith("relay-")
    assert oci_build.relay_volume_name(relay_id) in ex.volumes
    assert relay_exp["total_bytes"] == 5
    assert relay_exp["files"][0]["path"] == "dist/app.js"
    imp = asyncio.run(be.artifact_import("t1", str(ws), relay_id, paths=["dist"]))
    assert imp["files_imported"] == 1
    assert imp["bytes_imported"] == 5
    assert imp["paths"] == ["dist"]
    with pytest.raises(RpcError):
        asyncio.run(be.artifact_import("t1", str(ws), "relay-missing", paths=["dist"]))


# -- packages -----------------------------------------------------------------


def test_packages_list_and_mutate(tmp_path: Path) -> None:
    import asyncio

    ws, store, _cfg, _hash = _make_workspace(tmp_path)
    (ws / "pyproject.toml").write_text(
        '[project]\nname="demo"\ndependencies=["requests>=2.31"]\n'
        '[project.optional-dependencies]\ndev=["pytest==8.0.0"]\n',
        encoding="utf-8",
    )
    (ws / "requirements.txt").write_text("flask==3.0.0\n", encoding="utf-8")
    (ws / "package.json").write_text(
        '{"name":"demo","dependencies":{"left-pad":"^1.3.0"}}', encoding="utf-8"
    )
    (ws / "package-lock.json").write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "demo"},
                    "node_modules/left-pad": {"version": "1.3.0"},
                    "node_modules/eslint": {"version": "9.0.0", "dev": True},
                }
            }
        ),
        encoding="utf-8",
    )
    (ws / "Cargo.lock").write_text(
        '[[package]]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (ws / "Cargo.toml").write_text('[package]\nname="demo"\nversion="0.1.0"\n', encoding="utf-8")
    be, ex = _backend(tmp_path, store)
    listed = asyncio.run(be.packages_list(str(ws)))
    managers = {m["manager"]: m for m in listed["managers"]}
    assert {"uv", "pip", "npm", "cargo"} <= set(managers)
    uv_pkgs = {p["name"]: p["version"] for p in managers["uv"]["packages"]}
    assert uv_pkgs["demo"] == "1.0"
    npm_pkgs = {p["name"]: p["version"] for p in managers["npm"]["packages"]}
    assert npm_pkgs["left-pad"] == "1.3.0"
    assert npm_pkgs["eslint"] == "9.0.0"
    pip_pkgs = {p["name"] for p in managers["pip"]["packages"]}
    assert "flask" in pip_pkgs

    # pip add/remove/upgrade are file edits (no container needed).
    res = asyncio.run(be.packages_mutate(str(ws), "pip", "add", ["httpx==0.27.0"]))
    assert res["ok"] is True and "requirements.txt" in res["changed"]
    assert "httpx==0.27.0" in (ws / "requirements.txt").read_text(encoding="utf-8")
    res2 = asyncio.run(be.packages_mutate(str(ws), "pip", "remove", ["flask"]))
    assert res2["ok"] is True
    assert "flask" not in (ws / "requirements.txt").read_text(encoding="utf-8")
    res3 = asyncio.run(be.packages_mutate(str(ws), "pip", "upgrade", ["httpx"]))
    assert res3["ok"] is False and "version" in res3.get("error", "")

    # npm add runs inside an OCI helper container and reports lockfile changes.
    def handler(executor: FakeExecutor, args: list[str]) -> Any:
        if args and args[0] == "run" and any("npm" in a for a in args):
            (ws / "package-lock.json").write_text('{"changed":true}', encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="added 1 package", stderr="")
        return None

    ex.handler = handler
    res4 = asyncio.run(be.packages_mutate(str(ws), "npm", "add", ["is-odd"], dev=True))
    assert res4["ok"] is True
    assert "package-lock.json" in res4["changed"]
    run_calls = [c for c in ex.calls if c and c[0] == "run"]
    assert any("npm" in c and "install" in c and "--save-dev" in c for c in run_calls)

    # System package managers refuse to silently mutate env.yaml.
    res5 = asyncio.run(be.packages_mutate(str(ws), "apt", "add", ["curl"]))
    assert res5["ok"] is False and "error" in res5
    with pytest.raises(RpcError):
        asyncio.run(be.packages_mutate(str(ws), "npm", "add", ["--evil"]))
