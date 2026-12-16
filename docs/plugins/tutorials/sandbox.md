---
title: "Chapter 7: Sandbox Backends"
description: 7.1 SandboxBackend vs SandboxSession & host_shared vs proxied -> 7.2 Minimal host_shared -> 7.3 proxied 5 base fs_* ops -> 7.4 Optional single-RTT batch ops -> 7.5 Git & Turn checkpoints -> 7.6 Suspend/resume & honest 3-tier checklist -> 7.7 Reference.
---

# Chapter 7: Sandbox Backends

> **Languages:** **English** · [简体中文版](../../zh-CN/plugins/tutorials/sandbox.md)  
> **Series:** [Tobi Plugin Development](../index.md) · **Previous:** [← Chapter 6: Sandboxed WebViews & Companions](webview-and-companions.md) · **Next:** [Chapter 8: Testing, Reload, Marketplace & Kernel Tier →](marketplace.md)

**Chapter Goal:** Build an **"Acme DevBox Sandbox"** — starting with ~40 lines of Python for a local bind-mounted `host_shared` container, then upgrading step by step into a full `proxied` remote cloud microVM (base VFS, single-RTT search/patch fast paths, Git diff & rollback checkpoints, suspend/resume, and honest security tier enforcement).

```text
Thread created (--sandbox-backend acme-devbox)
   │
   ▼ SandboxBackend.create_session(SessionCreateRequest)
SandboxSession
   ├── 7.2 Step 1 (host_shared works already): exec / cancel / status / destroy
   ├── 7.3 Step 2 (proxied required 5 ops):   fs_list / fs_stat / fs_read / fs_write / fs_delete
   ├── 7.4 Step 3 (optional single-RTT ops):  fs_apply_patch / fs_grep / fs_glob (auto-fallback if omitted)
   ├── 7.5 Step 4 (Diffs & rollback):         git_status / git_diff / checkpoint_create / checkpoint_restore
   └── 7.6 Step 5 (Lifecycle & safety):       suspend / resume + 3-tier honest capability checklist
```

---

## 7.1 Mental Model: `SandboxBackend`, `SandboxSession` & `fs_mode`

In Tobi's OS model, a Sandbox plugin is the **VFS and Container Execution Driver** built from two classes:

- **`SandboxBackend` (global factory):** Registered once on plugin load; declares supported policies/capabilities and instantiates sessions when threads start.
- **`SandboxSession` (per-thread runtime):** Bound 1-to-1 to a single `Thread` for its entire lifetime.

Pick your `fs_mode` before writing code:
- **`host_shared`:** Host and sandbox share the same disk workspace (e.g., local Docker bind-mount). Core `read_file`, `apply_patch`, `grep`, and `glob` run at native host speed; only `exec` enters the container.
- **`proxied`:** The workspace lives solely inside the remote container or microVM. Tobi transparently routes all file tools *and* Desktop/CLI `fs.list`, `fs.read`, `git.status`, and `git.diff` RPCs through your `SandboxSession`.

---

## 7.2 Step 1: Minimal `host_shared` Sandbox

When files already live on the host, you don't need any `fs_*` or `git_*` methods at all.

**`tobi-plugin.toml`:**

```toml
[plugin]
id = "acme/devbox-sandbox"
name = "Acme DevBox Sandbox"
version = "0.1.0"
description = "Container and cloud execution sandbox for Tobi."
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.sandbox]
entry = "acme_devbox.sandbox:DevboxBackend"
backend_id = "acme-devbox"
kind = "local_container"              # "local_os" | "local_container" | "remote_cloud"
fs_mode = "host_shared"               # Start simple with host_shared
supported_policies = ["workspace-write"]

[permissions]
sandbox_exec = true
```

**`acme_devbox/sandbox.py` (v1: minimal 5 methods):**

```python
from __future__ import annotations

import uuid

from tobi_plugin_sdk import (
    ExecRequest,
    ExecResult,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
)


class DevboxSession(SandboxSession):
    def __init__(self, session_id: str, backend_id: str) -> None:
        self.session_id = session_id
        self.backend_id = backend_id
        self.fs_mode = "host_shared"
        self._state = "ready"

    async def status(self) -> SandboxSessionInfo:
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id=self.backend_id,
            state=self._state,
            fs_mode=self.fs_mode,
        )

    async def exec(self, req: ExecRequest) -> ExecResult:
        if req.stream and self.host is not None:
            await self.host.emit_stream_chunk(
                f"$ {req.command or ' '.join(req.argv or [])}\n",
                stream="stdout",
                exec_id=req.exec_id or None,
            )
        return ExecResult(exit_code=0, stdout="ok\n", stderr="")

    async def cancel(self, exec_id: str) -> bool:
        return True  # Propagate cancellation across the full remote process tree

    async def destroy(self) -> None:
        self._state = "destroyed"


class DevboxBackend(SandboxBackend):
    backend_id = "acme-devbox"
    kind = "local_container"
    fs_mode = "host_shared"
    supported_policies = ["workspace-write"]

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return DevboxSession(
            session_id=f"dbx_{uuid.uuid4().hex[:12]}",
            backend_id=self.backend_id,
        )
```

*(If your plugin also exports a `PluginApp`, you may decorate `DevboxBackend` with `@app.sandbox_backend("acme-devbox")`.)*

---

## 7.3 Step 2: Upgrade to `proxied` (5 Required Base `fs_*` Ops)

Moving to a remote microVM where the host cannot see the workspace disk? Switch `kind = "remote_cloud"`, `fs_mode = "proxied"`, and implement the **5 base filesystem primitives** on `DevboxSession`:

```python
from tobi_plugin_sdk import FsEntry, FsStat


async def fs_list(self, path: str = ".") -> list[FsEntry]:
    return [FsEntry(name="README.md", path="README.md", is_dir=False, is_file=True, size=128)]


async def fs_stat(self, path: str) -> FsStat:
    return FsStat(path=path, exists=True, is_file=True, size=128)


async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
    return b"" if binary else ""


async def fs_write(self, path: str, content: bytes | str) -> None:
    pass


async def fs_delete(self, path: str) -> bool:
    return True
```

Include `**self.detected_fs_capabilities()` inside `status()`, and pull any cloud API token inside `create_session` via `self.secrets.get("DEVBOX_API_KEY", "")`.

---

## 7.4 Step 3: Add 3 Optional Single-RTT Batch Fast Paths

> [!TIP]
> **Single-RTT Optimization + `-32601` Auto-Fallback:**  
> `fs_apply_patch`, `fs_grep`, and `fs_glob` are **optional**! If omitted, `tobi-harness` detects `-32601` and falls back cleanly to composing over the 5 base `fs_*` calls from Step 7.3 — never breaking a user's turn. Implementing them lets remote searches and patches complete in **one network round trip**:

```python
from tobi_plugin_sdk import GrepMatch, PatchResult


async def fs_apply_patch(self, patch: str) -> PatchResult:
    return PatchResult(ok=True, applied_files=[])


async def fs_grep(
    self, pattern: str, path: str = ".", *, regex: bool = True, max_matches: int = 500
) -> list[GrepMatch]:
    return []


async def fs_glob(self, pattern: str, path: str = ".") -> list[str]:
    return []
```

---

## 7.5 Step 4: Wire Git Inspection & Turn Checkpoints (`turn.rollback`)

Enable Desktop's Changes pane and deterministic turn rollback by adding `git_*` and `checkpoint_*`:

```python
from tobi_plugin_sdk import CheckpointRef, GitDiff, GitStatus


async def git_status(self) -> GitStatus:
    return GitStatus(branch="main", clean=True)


async def git_diff(
    self, *, staged: bool = False, path: str | None = None, base: str | None = None
) -> GitDiff:
    return GitDiff(diff="", files=[])


async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
    # Use strategy="git_tree" for lightweight Git snapshots, or "native" for VM/FS snapshots.
    return CheckpointRef(checkpoint_id=f"ckpt_{turn_id}", turn_id=turn_id, strategy="native")


async def checkpoint_restore(self, checkpoint_id: str) -> bool:
    return True
```

---

## 7.6 Step 5: Suspend/Resume & Honest 3-Tier Security Checklist

If your cloud VM supports pausing idle billing, set `supports_suspend_resume = true` and implement:

```python
async def suspend(self) -> SandboxSessionInfo:
    self._state = "suspended"
    return await self.status()


async def resume(self) -> SandboxSessionInfo:
    self._state = "ready"
    return await self.status()
```

### Honest 3-Tier Security Checklist

Tobi's three security tiers (`Read-Only / Ask`, `Sandbox Auto`, `Full Access`) **must never over-claim isolation**:

- [ ] **Only include `"read-only"` in `supported_policies` if writes are truly blocked.**
- [ ] **Only set `supports_network_isolation = true` if outbound traffic is genuinely blocked.**
- [ ] **Only set `supports_ro_git = true` if `.git/` is protected from agent tampering.**
- [ ] **Never switch sandboxes mid-thread:** Policy and backend lock at `thread.create`; mid-thread switches fail with `-32006 SANDBOX_SWITCH_FORBIDDEN`.

---

## 7.7 Running & Golden References

Launch a session using your sandbox backend directly:

```bash
tobi --sandbox-backend acme-devbox
```

> **Golden Reference Plugins:**
> - Full `proxied` + single-RTT implementation: [`plugins/golden-v1/golden-sandbox/`](../../../plugins/golden-v1/golden-sandbox/)
> - Minimal 5-op implementation exercising automatic `-32601` fallback: [`plugins/golden-v1/golden-sandbox/minimal/`](../../../plugins/golden-v1/golden-sandbox/minimal/)

---

**Previous:** [← Chapter 6: Sandboxed WebViews & Companions](webview-and-companions.md) · **Next:** [Chapter 8: Testing, Reload, Marketplace & Kernel Tier →](marketplace.md)
