# Tobi 可扩展沙箱环境规范（设计 RFC）

> **状态：** 设计草案（v1）  
> **语言：** [English](../ENVIRONMENT.md) · 简体中文

本文档定义 **Tobi 可扩展沙箱环境（Scalable Sandbox Environment）**——包括极简声明式环境契约（`.tobi/env.yaml`）、**三级文件分层存储模型**、跨平台本地/远程 OCI 控制层（`sandbox-oci`），以及面向 `tobi-plugin-sdk`（`plugin_api = "1"`）的向后兼容 **Scale API**（`env`、`snapshot`、`fork`、`artifact_relay`）。

它是日常交互式沙箱与后续 [Tobi Workflows](WORKFLOWS.md) 的基础设施底座。

相关文档：
- [SANDBOX.md](../SANDBOX.md) — 底层厂商中立 Sandbox API 与 `tobi-agentd`
- [WORKFLOWS.md](WORKFLOWS.md) — 建立在本文沙箱底座之上的多阶段工作流规范
- [PLUGINS.md](PLUGINS.md) — 稳定层 `plugin_api = "1"` 与 `SandboxBackend` / `SandboxSession`
- [../../AGENTS.md](../../AGENTS.md) — 不可违背的架构红线（禁止中途切沙箱、Windows 规则、纯 RPC Desktop）

---

## 1. 设计目标与原则

1. **极简持久化、零重型运维**：开发者在 5 分钟内就能为项目配好持久化、可复现的 Agent 环境，无需维护 K8s 集群或自研 Firecracker 调度器。
2. **统一通用货币 —— OCI 镜像 + Git Checkpoint**：本地容器（Apple `container`、Docker、Podman）、内网 SSH Linux 大机、云端沙箱（InstaBox）与企业自建平台（OpenSandbox）全部原生认 **OCI 镜像** 与 **Git Checkpoint**。
3. **告别无意义的整仓双份拷贝**：本地源码始终只有 1 份权威副本；重型编译产物和依赖分别落在原生 Linux 卷与写时复制（CoW）镜像层里。
4. **本地与云端无缝 Scale（1 → N）**：同一份 `.tobi/env.yaml`，平时本地起 1 个容器省钱省延迟，需要重编译或并行测试时一键扩展到 N 个本地/内网/云端沙箱。
5. **100% 向后兼容 `plugin_api = "1"`**：所有新能力均以可选能力位增量扩展，老插件零破坏，缺失能力时显式降级。

---

## 2. 三级文件分层存储模型（Three-Tier Storage Model）

Tobi 将项目文件明确拆分为**三个层级**：

| 层级 | 存放内容 | 存储载体 | 生命周期与 Scale 方式 |
|---|---|---|---|
| **一级文件（Tier-1：源码）** | 项目源代码（`/workspace`） | **本机单容器**：宿主目录直接挂载（只有 1 份源码，读写开销可忽略）。<br>**本机并行写改**：挂载独立 Git Worktree（共享 `.git` 对象库）。<br>**云端 / 远程**：来自 Git Repo 或轻量增量同步。 | 唯一权威源码，不掺杂 `node_modules` 或构建产物。 |
| **二级文件（Tier-2：编译产物）** | 构建产物、编译缓存与运行态数据（`dist/`、`target/`、`.next/`、测试库） | **容器/沙箱原生持久化卷**（满速原生 Linux I/O），不与宿主实时同步；宿主机需要时按需 Copy 出来。 | 下游测试需要横向 Scale 到 N 个沙箱时，通过**共享中继卷（Artifact Relay Volume）**一份拷贝分发，避免重复编译。 |
| **三级文件（Tier-3：系统与依赖）** | 系统运行时、基础工具、第三方依赖（`node_modules`、`.venv`、Cargo 缓存） | **与基础系统镜像平级**，直接打进预制 OCI 镜像 / 云端 Snapshot，按 `lockfiles` 哈希索引。 | 程序监听 lockfile 变更：依赖变化则自动构建新镜像/快照，并 **自动 GC 清理旧镜像**。 |

### 2.1 避免一级挂载“遮盖”三级依赖

许多语言默认把依赖装在源码树内部（如 `/workspace/node_modules`、`/workspace/.venv`）。若一级把宿主目录挂载到 `/workspace`，会遮盖镜像中预装的三级依赖，甚至污染宿主机目录。

**规范约定**：
- 三级依赖统一安装在**源码树外部、且位于沙箱持久化根目录下的路径**（默认 `/data/tobi-deps/`，由沙箱后端通过 `SandboxCapabilities.persistent_root` 上报并解析为 `${TOBI_PERSISTENT_ROOT}/tobi-deps`，如 `/data/tobi-deps/.venv`、`/data/tobi-deps/node_modules`），并通过标准环境变量（`VIRTUAL_ENV`、`UV_PROJECT_ENVIRONMENT`、`PATH`、`NODE_PATH`、`CARGO_HOME`）接管；
- 若某云沙箱提供商的持久化目录不是 `/data`（例如 `/home/sandbox`），只需在插件里上报真实的 `persistent_root`，用户的 `.tobi/env.yaml` 无需硬编码路径即可无缝跨平台运行；
- 这样既保持宿主机源码目录绝对干净，又能确保三级依赖在云沙箱休眠/恢复后持久不丢、在本地容器里 100% 共享 CoW 镜像层。

---

## 3. 声明式环境契约（`.tobi/env.yaml`）

位于 `<workspace_root>/.tobi/env.yaml` 的极简配置文件（受 SQLite **SHA-256 信任锁定**保护，绝不静默执行未信任仓库的配置）：

```yaml
id: tobi-dev
# 标准 OCI 镜像，或指向项目现有 Dockerfile / .devcontainer/devcontainer.json
base: python:3.12-slim
# dockerfile: ./Dockerfile

# 三级依赖安装步骤（同一 lockfile 哈希仅执行一次 -> 固化为 OCI 镜像 / 云快照）
# 默认解析为 "${TOBI_PERSISTENT_ROOT}/tobi-deps"（通常为 /data/tobi-deps，由沙箱后端上报真实持久化根目录）
deps_dir: ${TOBI_PERSISTENT_ROOT}/tobi-deps
lockfiles:
  - pyproject.toml
  - uv.lock
setup:
  - name: 创建独立虚拟环境
    run: uv venv ${TOBI_DEPS_DIR}/.venv
  - name: 安装 Python 开发依赖
    run: uv pip install --python ${TOBI_DEPS_DIR}/.venv -e '.[dev]'

# 二级持久化编译/产物目录（存原生卷，可中继分发给下游测试沙箱）
artifacts:
  - dist
  - build
  - .pytest_cache

# 可选默认运行时环境变量（可在 GUI 或单次会话中动态修改，不触发三级镜像重建）
vars:
  VIRTUAL_ENV: ${TOBI_DEPS_DIR}/.venv
  PATH: ${TOBI_DEPS_DIR}/.venv/bin:/usr/local/bin:/usr/bin:/bin

# 可选默认凭据键名（绝不写明文；运行时凭据键可在 GUI 中随时动态增删，不写死）
secrets:
  build: [NPM_TOKEN]         # 仅在三级依赖构建期使用
  runtime: [OPENAI_API_KEY]  # 默认运行时凭据键，可在会话/GUI 动态覆盖

# 可选默认端口与伴生服务（端口支持在运行期随时动态增删映射，不写死）
network:
  ports: [3000, 8000]

gc:
  keep_previous_bases: 1     # 新镜像构建成功后自动清理更老的旧版本镜像/快照
```

### 3.1 Lockfile 哈希与旧镜像自动 GC

1. `tobi-app-server` 计算 `env_hash = sha256(三级构建相关字段 + lockfiles 内容)[:12]`。仅影响三级底座的字段（`base`、`dockerfile`、`deps_dir`、`setup`、`secrets.build` 与 `lockfiles`）计入哈希；后期在配置文件或 GUI 中动态调整 `network.ports`、`vars`、`secrets.runtime` **不会触发三级镜像重建**。
2. 三级底座标签确定性生成：`tobi-env/<workspace_slug>:<env_hash>`（附带 `tobi.managed=true`、`tobi.workspace_id`、`tobi.env_hash` 标签）。
3. 当依赖锁文件变更时：
   - 构建并验证新的三级镜像/快照；
   - 确认就绪且无活跃会话引用旧哈希后，自动 GC 清理超出 `keep_previous_bases` 数量的旧镜像/快照，避免撑爆磁盘。

---

## 4. 三大平台本地与自托管运行时策略

所有平台共用同一套 OCI 镜像与三级文件模型，内建 `sandbox-oci` 后端按以下顺序自动探测最优运行时：

| 平台 | 自动探测优先级 | 关键工程细则 |
|---|---|---|
| **macOS** | 1. 用户显式配置（`engine` / `DOCKER_HOST`）<br>2. **Apple 原生 `container`**（`v1.0+`，macOS 26+ Apple Silicon，Apache-2.0）<br>3. `docker` / `podman`（OrbStack / Colima / Lima / Docker Desktop） | Apple `container` 采用 **单容器一微 VM（VM-per-container）** 硬件隔离、亚秒启动、原生兼容 OCI，无需 Docker Desktop；旧版 macOS 或 Intel Mac 无缝回退到 `Virtualization.framework` 驱动的 Docker / OrbStack / Colima。 |
| **Windows** | 1. 用户显式配置（`DOCKER_HOST=ssh://...`、`engine`、`wsl_distro`）<br>2. **宿主机直连 `docker` / `podman` CLI**（Docker Desktop / Rancher / Podman Desktop）<br>3. **回退探测用户 WSL2 distro 内原生 `docker` / `podman`** | Docker Desktop 本身运行在独立的 WSL2 distro（`docker-desktop`）中并直接向宿主暴露守护进程，无需额外包一层 `wsl -d`。回退到第 3 步枚举 `wsl -l -q` 时，**显式跳过 `docker-desktop` 与 `docker-desktop-data`**。无论走哪种路径，二级持久化卷与三级镜像均落在 WSL2 原生 `ext4.vhdx` 虚拟盘里，彻底避开 `/mnt/c` 的慢 I/O。所有子进程严格走 `tobi_harness.sandbox.subproc`（`CREATE_NO_WINDOW`，禁止 `cmd.exe` / `powershell.exe`）。 |
| **Linux** | 1. 用户显式配置（`DOCKER_HOST=ssh://...`、`--runtime=runsc`）<br>2. 本机 `docker` / rootless `podman` | 零虚拟化开销、原生 OverlayFS；宿主机装有 gVisor（`runsc`）或 Kata 时可一键开启强隔离。 |

### 4.1 向内网大机、云端与企业集群平滑扩展

- **内网算力机（零云费用）**：在 `sandbox-oci` 配置 `DOCKER_HOST=ssh://user@internal-linux-box`，笔记本轻装上阵，编译与并行容器全跑在内网 Linux 大机上。
- **托管云沙箱（InstaBox / E2B 等）**：`SandboxBackend` 插件将 `env.build` 映射到云端快照（如 `instabox snapshot import` / `save`），将 `sandbox.fork` 映射到 `create --snapshot` / `fork`。
- **企业内网自托管（OpenSandbox）**：代码不能出内网的大公司可在内网部署 Apache-2.0 的 **OpenSandbox**（统一支持 Docker、K8s `agent-sandbox` 与预热 Firecracker MicroVM），Tobi 仅需一个薄 `sandbox-opensandbox` 插件即可无缝接入。

---

## 5. 向后兼容 Scale API（`tobi-plugin-sdk` v1 与 `tobi-app-server` RPC）

### 5.1 `SandboxCapabilities` 增量能力位

```python
class SandboxCapabilities(SdkModel):
    # ... 现有字段完全不变 ...
    supports_env_build: bool = False       # 支持基于 .tobi/env.yaml 构建与 GC 三级底座镜像/快照
    supports_snapshots: bool = False       # 支持保存/列出/恢复/删除快照
    supports_fork: bool = False            # 支持从当前会话或快照秒级克隆/Scale N 个实例
    supports_artifact_relay: bool = False  # 支持二级产物导出到宿主或经由共享中继卷分发
    persistent_root: str = "/data"         # 沙箱后端上报的真实持久化根目录（解析为 ${TOBI_PERSISTENT_ROOT}）
```

### 5.2 新增 `sandbox.*` JSON-RPC 2.0 方法

| 方法 | 参数 | 说明 |
|---|---|---|
| `sandbox.env.status` | `{ workspace_root, backend_id? }` | 解析 `.tobi/env.yaml`，返回信任状态、`env_hash`、三级底座是否最新或已过期、探测到的 OCI 运行时及可回收旧镜像列表。 |
| `sandbox.env.trust` | `{ workspace_root, sha256 }` | 在 SQLite（`env_trust`）中锁定 `.tobi/env.yaml` 的 SHA-256 哈希。 |
| `sandbox.env.build` | `{ workspace_root, backend_id?, force?: bool = false, gc_old?: bool = true }` | 按当前 `env_hash` 构建三级底座镜像/快照（流式推送构建日志），构建成功后自动 GC 清理旧版本。 |
| `sandbox.env.gc` | `{ workspace_root?, backend_id?, prune_orphans?: bool = true }` | 清理过期三级镜像及带 `tobi.managed=true` 标签的孤儿容器/卷。 |
| `sandbox.snapshot.list` | `{ backend_id, workspace_root? }` | 列出可用的三级底座与手工/阶段快照。 |
| `sandbox.snapshot.save` | `{ thread_id, name, include_tier2?: bool = true }` | 为当前活跃沙箱会话打一个可复用快照。 |
| `sandbox.snapshot.delete` | `{ backend_id, snapshot_id }` | 删除未使用的快照。 |
| `sandbox.fork` | `{ source_thread_id? \| snapshot_id?, count: int = 1, workspace_mode?: "worktree" \| "readonly" \| "git_clone", relay_artifacts?: bool = false }` | 从快照或当前会话秒级拉起 `count` 个隔离实例，可选挂载共享二级产物中继卷。 |
| `sandbox.artifact.export` | `{ thread_id, paths?: list[str], destination?: "host" \| "relay" }` | 将二级编译产物从沙箱原生卷拷贝回宿主机，或写入命名中继卷（返回 `relay_id`）。 |
| `sandbox.artifact.import` | `{ thread_id, relay_id, paths?: list[str] }` | 将中继卷中的二级编译产物快速拷贝进目标沙箱的原生卷。 |
| `sandbox.env.packages.list` | `{ workspace_root, backend_id? }` | 自动识别项目工具链（`uv`/`pip`、`npm`/`pnpm`/`bun`、`cargo` 以及 `.tobi/env.yaml` 中的系统包），列出当前三级依赖包及版本。 |
| `sandbox.env.packages.mutate` | `{ workspace_root, manager, action: "add" \| "remove" \| "upgrade", packages: list[str], dev?: bool = false, rebuild_base?: bool = true }` | 通过原生工具链增删/升级依赖并更新 lockfile（或系统包列表），可选自动触发三级底座重建与旧镜像 GC。 |

### 5.3 专属错误码（`-32031` .. `-32034`）

顺延 [WORKFLOWS.md](WORKFLOWS.md) 的 `-32025 .. -32030`：

| 错误码 | 名称 | 含义 |
|---|---|---|
| `-32031` | `SANDBOX_ENV_UNTRUSTED` | `.tobi/env.yaml` 尚未信任，或其磁盘内容 SHA-256 已变化。 |
| `-32032` | `SANDBOX_ENV_BUILD_FAILED` | 三级底座镜像/快照构建失败（日志附于 `data`）。 |
| `-32033` | `SANDBOX_CAPABILITY_UNSUPPORTED` | 目标沙箱后端未声明所需能力位（`supports_snapshots` / `supports_fork` / `supports_artifact_relay`）。 |
| `-32034` | `SANDBOX_RUNTIME_UNAVAILABLE` | 未检测到可用的本地 OCI 运行时（`container`/`docker`/`podman`/WSL2）或远程守护进程不可达。 |

---

## 6. `Tobi Desktop` 独立沙箱页升级（`InspectorSandboxTab`）

在已剥离出的独立 **沙箱** 右侧栏面板（`InspectorSandboxTab.tsx`，纯 RPC）上增量扩展：

1. **环境与三级底座状态卡**：
   - 显示当前运行时徽章（`Apple container` / `Docker (WSL2)` / `SSH Docker` / `InstaBox`）、`.tobi/env.yaml` 信任状态、当前 `env_hash` 及是否与 lockfile 同步；
   - 一键 **构建 / 重建底座**（带实时日志抽屉）与 **清理旧镜像（GC）**。
2. **快照与快速 Scale 区**：
   - 展示三级底座和已保存快照，一键 **保存快照**；
   - **Fork / Scale 面板**：选择实例数（`1..8`）、工作区模式（`只读测试` / `Git Worktree`）、是否勾选 **中继二级编译产物**，一键拉起并实时管理/回收子实例。
3. **三级依赖包管理器面板（GUI Package Manager）**：
   - 自动识别当前项目的语言与系统包工具链（`uv`/`pip`、`npm`/`pnpm`/`bun`、`cargo`、`apt`/`apk`），在沙箱页直接浏览、安装、升级或移除依赖；
   - 操作完成后自动更新原生 lockfile 并通过 `sandbox.env.packages.*` 触发三级底座重建与旧镜像 GC。
4. **二级产物区**：
   - 展示配置的二级产物路径与卷体积，一键 **拷贝回宿主机**（`sandbox.artifact.export`）。
5. **保留现有实时监控与基础控制**：
   - 继续保留 3 秒自动轮询的 CPU/内存波形图、磁盘条、挂起/恢复、多并发文件同步与端口转发。

---

## 7. 四阶段实施路线

1. **Phase 1 — Scale API 与 `.tobi/env.yaml` 核心**：
   - 实现 `.tobi/env.yaml` 解析器、lockfile 哈希计算与 SQLite SHA-256 `env_trust`；
   - 向后兼容地扩展 `tobi-plugin-sdk`（`SandboxCapabilities` / `SandboxBackend` / `SandboxSession`）与 `tobi-harness` 的 `sandbox.*` RPC 及单元测试。
2. **Phase 2 — 跨平台 `sandbox-oci` 控制层**：
   - 实现 macOS（`apple/container` → `docker`）、Windows（宿主机 `docker`/`podman` → 用户 WSL2 distro 跳过 `docker-desktop*`）、Linux（`docker`/`podman` + 可选 `runsc` + `DOCKER_HOST=ssh://...`）；
   - 落地三级文件分层（一级挂载/Worktree、二级原生卷 + 中继卷、三级源码外依赖镜像 + 自动 GC）与孤儿回收器。
3. **Phase 3 — `InspectorSandboxTab` GUI 升级**：
   - 在 Desktop 独立沙箱页接入环境底座卡、快照与一键 Fork/Scale、二级产物导出（`en`/`zh` i18n 对齐，纯 RPC）。
4. **Phase 4 — 云端与企业底座对齐**：
   - 将 InstaBox 插件接入新的 `env.build` / `snapshot.*` / `fork` 契约；后续按需补充 `sandbox-opensandbox` 承接企业自托管集群。
   - 待 Phase 1–4 稳定运行后，再在此底座之上顺滑推进 [Tobi Workflows](WORKFLOWS.md)。
