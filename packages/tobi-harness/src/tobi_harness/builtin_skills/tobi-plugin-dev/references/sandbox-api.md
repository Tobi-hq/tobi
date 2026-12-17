# Sandbox Plugin & Port Forwarding Reference (`tobi_plugin_sdk`)

Self-contained reference for building Stable Tier cloud/container sandbox plugins (`[capabilities.sandbox]`) with port forwarding and Declarative UI management views.

---

## 1. Manifest (`tobi-plugin.toml`)

Combine `[capabilities.sandbox]`, `[capabilities.backend]` (with `PluginApp` hosting tools/views), `[secrets.*]`, and `[permissions]`:

```toml
[plugin]
id = "acme/cloud-sandbox"
name = "Acme Cloud Sandbox"
version = "0.1.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "acme_sandbox.plugin:app"
rpc_namespace = "ext.acme.cloud-sandbox"

[capabilities.sandbox]
entry = "acme_sandbox.sandbox:CloudSandboxBackend"
backend_id = "acme-cloud"
kind = "remote_cloud"            # "local_os" | "local_container" | "remote_cloud"
fs_mode = "proxied"              # "host_shared" | "proxied"
supported_policies = ["workspace-write", "danger-full-access"]
supports_network_isolation = true
supports_ro_git = false
supports_native_checkpoint = true
supports_suspend_resume = true
supports_port_forward = true

[[capabilities.frontend.declarative_views]]
id = "sandbox-fleet"
slot = "workbench.left_rail"     # Left Rail full management view
title = "Sandboxes"
icon = "dns"
order = 50

[[capabilities.frontend.declarative_views]]
id = "sandbox-settings"
slot = "settings.section"        # Injected into Settings -> Terminal & Sandbox
settings_group = "sandbox"
title = "Cloud Sandbox Account"
icon = "cloud"
order = 60

[[capabilities.frontend.declarative_views]]
id = "sandbox-inspector"
slot = "inspector.tabs"          # Per-thread Inspector tab
title = "Cloud Box"
icon = "lan"
order = 80

[permissions]
spawn_subprocesses = true        # Required if invoking CLI helpers (e.g. port-forward)
sandbox_exec = true
network_hosts = ["api.example.com"]

[secrets.API_KEY]
title = "Cloud API Key"
description = "Stored encrypted by tobi-app-server and injected via backend.secrets."
required = true
```

---

## 2. Port Forwarding DTOs & Invariants (`tobi_plugin_sdk`)

```python
class PortForwardRequest(SdkModel):
    remote_port: int  # 1..65535
    local_port: int | None = None  # Optional explicit local port; None = auto-pick
    protocol: Literal["http", "https", "tcp"] = "http"
    label: str = ""  # e.g. "vite", "api"
    public_preview: bool = False  # Request HTTPS preview URL if backend supports it


class PortForwardInfo(SdkModel):
    forward_id: str  # Unique ID returned to Core for unforward/UI
    remote_port: int
    local_host: str = "127.0.0.1"  # MUST be loopback: "127.0.0.1" | "localhost" | "::1"
    local_port: int | None = None
    protocol: Literal["http", "https", "tcp"] = "http"
    local_url: str | None = None  # e.g. "http://127.0.0.1:5173"
    preview_url: str | None = None  # Optional https:// URL
    label: str = ""
    state: Literal["active", "starting", "stopped", "error"] = "active"
    error: str | None = None
```

Security & lifecycle rules enforced by `tobi-harness` and `tobi-plugin-host`:
- **Loopback-only binding**: Returning a non-loopback `local_host` (such as `"0.0.0.0"`) or non-`http(s)` `preview_url` is rejected with `-32012 PLUGIN_PERMISSION_DENIED`.
- **Automatic cleanup**: Before `sandbox.session.destroy` (and during plugin unload), `tobi-plugin-host` automatically enumerates `port_list()` and invokes `port_unforward(p.forward_id)` on active tunnels.
- **Process hygiene**: If spawning a local tunnel child process (e.g. `instabox port-forward`), open with `stdin=subprocess.DEVNULL` (prevents Windows `WinError 6`) and terminate it deterministically inside both `port_unforward` and `destroy`.

---

## 3. Minimal `SandboxBackend` + `SandboxSession` + `port_forward` Skeleton

```python
from __future__ import annotations

import asyncio
import uuid
from tobi_plugin_sdk import (
    PortForwardInfo,
    PortForwardRequest,
    SandboxBackend,
    SandboxSession,
    SandboxSessionInfo,
    SessionCreateRequest,
)


class CloudSandboxSession(SandboxSession):
    def __init__(self, session_id: str, backend_id: str) -> None:
        self.session_id = session_id
        self.backend_id = backend_id
        self.fs_mode = "proxied"
        self._ports: dict[str, PortForwardInfo] = {}

    async def status(self) -> SandboxSessionInfo:
        return SandboxSessionInfo(
            session_id=self.session_id,
            backend_id=self.backend_id,
            state="ready",
            fs_mode=self.fs_mode,
            **self.detected_fs_capabilities(),
        )

    async def port_forward(self, req: PortForwardRequest) -> PortForwardInfo:
        local_port = req.local_port or req.remote_port
        fid = f"pf_{req.remote_port}_{uuid.uuid4().hex[:6]}"
        info = PortForwardInfo(
            forward_id=fid,
            remote_port=req.remote_port,
            local_host="127.0.0.1",
            local_port=local_port,
            protocol=req.protocol,
            local_url=f"{req.protocol}://127.0.0.1:{local_port}",
            label=req.label,
            state="active",
        )
        self._ports[fid] = info
        return info

    async def port_unforward(self, forward_id: str) -> bool:
        return self._ports.pop(forward_id, None) is not None

    async def port_list(self) -> list[PortForwardInfo]:
        return list(self._ports.values())


class CloudSandboxBackend(SandboxBackend):
    backend_id = "acme-cloud"
    kind = "remote_cloud"
    fs_mode = "proxied"
    supported_policies = ["workspace-write", "danger-full-access"]
    supports_suspend_resume = True
    supports_port_forward = True

    async def create_session(self, req: SessionCreateRequest) -> SandboxSession:
        return CloudSandboxSession(f"sbx_{uuid.uuid4().hex[:10]}", self.backend_id)
```
