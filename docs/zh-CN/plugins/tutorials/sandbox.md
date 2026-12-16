---
title: 第 7 章：沙箱环境插件
description: 7.1 核心模型与 host_shared vs proxied → 7.2 最小 host_shared 沙箱 → 7.3 升级 proxied（5 个基础 fs_* 与自动降级）→ 7.4 3 个可选单 RTT 原语 → 7.5 Git 检查与 Turn 检查点 → 7.6 休眠恢复与 3 档安全策略诚实声明 → 7.7 联调与参考插件。
---

# 第 7 章：沙箱环境插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/sandbox.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 6 章：沙箱 WebView 与桌宠伴侣插件](webview-and-companions.md) · **下一页：** [第 8 章：测试、热重载、插件市场与 Kernel Tier →](marketplace.md)

**本章实战目标：** 打造一个 **「Acme DevBox 沙箱插件」**——先只用约 40 行代码跑通本地共享目录模式（`host_shared`），再一级级升级为完全隔离的**远端云端容器模式（`proxied` VFS + 单 RTT 批量优化 + Git/检查点回滚 + 休眠恢复）**。

```text
Thread 创建 (--sandbox-backend acme-devbox)
   │
   ▼ SandboxBackend.create_session(SessionCreateRequest)
SandboxSession
   ├── 7.2 第一步 (host_shared 就能跑): exec / cancel / status / destroy
   ├── 7.3 第二步 (升级 proxied 必填 5 原语): fs_list / fs_stat / fs_read / fs_write / fs_delete
   ├── 7.4 第三步 (可选单 RTT 加速): fs_apply_patch / fs_grep / fs_glob (省略则自动回退)
   ├── 7.5 第四步 (Diff 与回滚): git_status / git_diff / checkpoint_create / checkpoint_restore
   └── 7.6 第五步 (休眠与安全护栏): suspend / resume + 3 档安全策略诚实声明
```

---

## 7.1 核心模型与 `host_shared` vs `proxied` 抉择

在操作系统类比中，沙箱插件就是 Tobi 的 **VFS（虚拟文件系统）与容器执行驱动**。你只需要实现两个类：

- **`SandboxBackend`（全局工厂）：** 插件加载时注册一次，负责对外汇报支持哪些安全档位和能力，并在新建对话线程时构造会话。
- **`SandboxSession`（单线程会话）：** 与一条 `Thread` 一对一绑定，线程不销毁，它就始终服务这条线程。

动笔前先选好 `fs_mode`：
- **`host_shared`（宿主机共享磁盘）：** 适合本地挂载目录的 Docker 容器。工作区文件就在本机，Tobi 的 `read_file`、`apply_patch`、`grep`、`glob` 直接本地高速跑，只把 `exec` 命令送进你的容器里。
- **`proxied`（远端全代理）：** 适合代码完全在远端 SSH 主机或云微虚机（microVM）里的场景。Tobi 会把 Agent 文件工具及桌面端/CLI 的 `fs.list`、`fs.read`、`git.status`、`git.diff` RPC **全部透明转发给你的 `SandboxSession`**。

---

## 7.2 第一步：先跑通最小 `host_shared` 沙箱

如果只做本地隔离执行，你甚至不需要实现任何 `fs_*` 或 `git_*` 方法！先看最小可用版本。

**`tobi-plugin.toml`：**

```toml
[plugin]
id = "acme/devbox-sandbox"
name = "Acme DevBox Sandbox"
version = "0.1.0"
description = "为 Tobi 提供容器与云端沙箱执行环境。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.sandbox]
entry = "acme_devbox.sandbox:DevboxBackend"
backend_id = "acme-devbox"
kind = "local_container"              # "local_os" | "local_container" | "remote_cloud"
fs_mode = "host_shared"               # 第一步先选 host_shared
supported_policies = ["workspace-write"]

[permissions]
sandbox_exec = true
```

**`acme_devbox/sandbox.py`（v1：最小 5 个核心方法）：**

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
        # 实际项目里在此把 req.command / req.argv 发给 Docker / SSH / 云执行接口
        if req.stream and self.host is not None:
            await self.host.emit_stream_chunk(
                f"$ {req.command or ' '.join(req.argv or [])}\n",
                stream="stdout",
                exec_id=req.exec_id or None,
            )
        return ExecResult(exit_code=0, stdout="ok\n", stderr="")

    async def cancel(self, exec_id: str) -> bool:
        return True  # 向目标环境传播终止信号（清理整棵进程树）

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

*(提示：如果插件同时导出 `PluginApp`，也可以用 `@app.sandbox_backend("acme-devbox")` 装饰 `DevboxBackend`。)*

---

## 7.3 第二步：升级到 `proxied`（5 个必填基础 `fs_*` 原语与自动回退）

当你的环境搬上云微虚机，本机不再能直接访问远端磁盘时，把 `kind` 改为 `"remote_cloud"`、`fs_mode` 改为 `"proxied"`，并在 `DevboxSession` 上补齐 **5 个基础文件代理方法**——这样无论是模型工具还是 Tobi Desktop 左侧文件树都能立刻工作：

```python
from tobi_plugin_sdk import FsEntry, FsStat


# 在 DevboxSession 中追加以下 5 个基础方法（将 self.fs_mode 改为 "proxied"）：
async def fs_list(self, path: str = ".") -> list[FsEntry]:
    return [FsEntry(name="README.md", path="README.md", is_dir=False, is_file=True, size=128)]


async def fs_stat(self, path: str) -> FsStat:
    return FsStat(path=path, exists=True, is_file=True, size=128)


async def fs_read(self, path: str, *, binary: bool = False) -> bytes | str:
    return b"" if binary else ""


async def fs_write(self, path: str, content: bytes | str) -> None:
    pass  # 将内容写入远端工作区


async def fs_delete(self, path: str) -> bool:
    return True
```

别忘了在 `status()` 中通过 `**self.detected_fs_capabilities()` 汇报自身能力；在 `DevboxBackend.create_session` 里也可以通过 `self.secrets.get("DEVBOX_API_KEY", "")` 读取在 `[secrets.*]` 声明好的云服务密钥。

---

## 7.4 第三步：添加 3 个可选单 RTT 批量优化原语

> [!TIP]
> **单次网络往返（Single-RTT）优化 + `-32601` 自动降级兜底：**  
> `fs_apply_patch`、`fs_grep`、`fs_glob` **不是必填的**！如果你暂时没实现它们，`tobi-harness` 会在握手或调用检测到 `-32601` 能力缺失后，自动用第 7.3 节的 5 个基础 `fs_*` 原语在内部组合兜底，**绝不让用户的 Turn 报错中断**。  
> 但一旦你在远端容器侧实现了这 3 个方法，全库搜索和跨文件补丁就能**一次网络往返**搞定，延迟大幅降低：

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

## 7.5 第四步：接入 Git 状态查看与 Turn 检查点回滚

为了让桌面端 **Changes 面板** 能看清远端改了什么，并支持 **确定性回合回滚（`turn.rollback`）**，我们接着补上 `git_*` 与 `checkpoint_*`：

```python
from tobi_plugin_sdk import CheckpointRef, GitDiff, GitStatus


async def git_status(self) -> GitStatus:
    return GitStatus(branch="main", clean=True)


async def git_diff(
    self, *, staged: bool = False, path: str | None = None, base: str | None = None
) -> GitDiff:
    return GitDiff(diff="", files=[])


async def checkpoint_create(self, turn_id: str) -> CheckpointRef:
    # 若不支持原生虚机/文件系统快照，可用 strategy="git_tree"；若支持则设为 "native"
    return CheckpointRef(checkpoint_id=f"ckpt_{turn_id}", turn_id=turn_id, strategy="native")


async def checkpoint_restore(self, checkpoint_id: str) -> bool:
    return True
```

---

## 7.6 第五步：休眠恢复与 3 档安全策略“诚实声明”检查清单

如果云端微虚机支持暂停省费，在清单设置 `supports_suspend_resume = true`，并实现：

```python
async def suspend(self) -> SandboxSessionInfo:
    self._state = "suspended"
    return await self.status()


async def resume(self) -> SandboxSessionInfo:
    self._state = "ready"
    return await self.status()
```

### 3 档安全策略“诚实声明”清单

Tobi 的 3 个核心安全档位（`Read-Only / Ask`、`Sandbox Auto`、`Full Access`）**严禁“虚标安全能力”**：

- [ ] **真正阻断写入才列入 `"read-only"`：** 如果远端 SSH 实际可写入，绝不要在 `supported_policies` 里声称支持 `"read-only"`。
- [ ] **真正阻断出站网络才设 `supports_network_isolation = true`。**
- [ ] **真正保护 `.git/` 目录不可被 Agent 篡改才设 `supports_ro_git = true`。**
- [ ] **绝不在线程中途切换沙箱：** 沙箱后端与策略在 `thread.create` 时锁定，任何中途切换都会被内核拦截（`-32006 SANDBOX_SWITCH_FORBIDDEN`）。

---

## 7.7 命令行联调与参考插件

装好插件并配置好 `[secrets.*]` 后，用一条参数就能让 Tobi 在你的沙箱里启动整场会话：

```bash
tobi --sandbox-backend acme-devbox
```

> **官方黄金参考插件：**
> - 完整 `proxied` 沙箱与单 RTT 原语参考：[`plugins/golden-v1/golden-sandbox/`](../../../../plugins/golden-v1/golden-sandbox/)
> - 专门验证省略 `fs_apply_patch` / `fs_grep` / `fs_glob` 后自动降级兜底路径：[`plugins/golden-v1/golden-sandbox/minimal/`](../../../../plugins/golden-v1/golden-sandbox/minimal/)

---

**上一页：** [← 第 6 章：沙箱 WebView 与桌宠伴侣插件](webview-and-companions.md) · **下一页：** [第 8 章：测试、热重载、插件市场与 Kernel Tier →](marketplace.md)
