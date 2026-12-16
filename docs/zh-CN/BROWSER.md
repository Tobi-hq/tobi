# Tobi 嵌入式与无头浏览器自动化规范

> **语言版本：** [English](../BROWSER.md) · 简体中文

本文档规范了 Tobi 的**浏览器自动化（Browser Automation）**子系统，使智能体能够通过统一的 `BrowserSession` 接口缝（seam）检查、交互并调试实时 Web 应用。该接口缝同时由 **Electron 原生 `WebContentsView` + CDP**（位于 `Tobi Desktop` 中）以及基于系统 Edge/Chrome/Chromium 的**纯 Python 无头 CDP 驱动**（用于 `tobi` CLI、后台 `Automations`、Remote-Control 与 CI）提供支持。

相关文档：
- [ARCHITECTURE.md](ARCHITECTURE.md) — 系统拓扑、`tobi-core` 服务接口缝、`CompactContextEngine` 与安全模型
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 传输协议、反向客户端 RPC 与标准错误码
- [PLUGINS.md](PLUGINS.md) — 统一插件清单、`tobi-plugin-sdk`、`SandboxSession` 与可选第三方浏览器后端
- [AUTOMATIONS.md](AUTOMATIONS.md) — 无人值守定时/触发运行与 Review Inbox 证据产物
- [COMMANDS.md](COMMANDS.md) — `tobi doctor` 浏览器检查与 `/browser` 斜杠命令
- [../../README.zh-CN.md](../../README.zh-CN.md) — 项目概览与快速开始
- [../../AGENTS.md](../../AGENTS.md) — 硬性架构不变量与贡献者规则
- [../../LICENSE](../../LICENSE) / [../../NOTICE](../../NOTICE) — Apache-2.0 许可证与第三方声明

---

## 1. 架构与双后端 `BrowserSession` 接口缝

桌面端渲染进程中的普通 `<iframe>` 无法读取跨域 DOM 或控制台日志、无法截取屏幕截图，并且在绝大多数外部站点上会被 `X-Frame-Options` / `frame-ancestors` 拦截。与此同时，Tobi 的智能体主循环运行在 Python（`tobi-harness`）中，还必须在 CLI、后台 `Automations` 和 CI 中以无头模式运行，而不能强迫 Python 贡献者安装 Node.js、Electron 或约 300 MB 的 Playwright 浏览器包。

Tobi 通过在**共享 Chrome DevTools Protocol（CDP）核心**之后放置一个统一的 **`BrowserSession` 服务接口缝**，同时解决了这两个问题：

```mermaid
flowchart LR
    Agent["Agent Loop\n(Frozen browser_* Tools)"] --> Seam["tobi-harness BrowserSession Seam\n(Shared CDP Core & AXTree Mapper)"]
    Seam -->|"已连接 Desktop：\n反向 client.browser.* RPC"| Electron["Tobi Desktop 主进程\n(WebContentsView + webContents.debugger CDP)"]
    Seam -->|"CLI / Automations / CI：\n本地 CDP WebSocket"| Headless["纯 Python HeadlessCdpBackend\n(通过 subproc 启动系统 Edge / Chrome / Chromium)"]
    Seam -. "可选插件后端" .-> Plugin["插件 BrowserBackend\n(Playwright / 云端浏览器)"]
    Electron --> Partition["隔离分区：persist:tobi-browser\n(无 Electron IPC，无配对令牌)"]
    Headless --> Artifacts["会话产物与 ArchiveStore\n(~/.tobi/sessions/id/artifacts/)"]
```

### 1.1 共享 CDP 核心与双后端

两个内置后端均使用相同的核心 CDP 域（`Page.navigate`、`Accessibility.getFullAXTree`、`DOM.*`、`Page.captureScreenshot`、`Input.dispatchMouseEvent`、`Input.dispatchKeyEvent`、`Runtime.consoleAPICalled`、`Log.entryAdded`、`Network.*`），并共享完全一致的无障碍树（`AXTree`）压缩、元素 `ref` 索引、源站门控与不可信输出封装：

1. **`ElectronWebContentsBackend`（桌面端交互模式）**：
   - 运行在 `apps/desktop/src/main/main.ts` 中，使用 Electron 内置 Chromium（`WebContentsView` + `webContents.debugger` CDP），**无需下载任何额外浏览器**。
   - 通过双向 JSON-RPC **反向宿主能力委派（Reverse Host Capability Delegation）**驱动（`client.capabilities.register` -> `client.browser.*`）。
   - 用户可在右侧 Workbench 标签页中实时观看智能体操作，并在需要登录、双因素认证（2FA）、CAPTCHA 或视觉检查时立即接管。
2. **`HeadlessCdpBackend`（CLI、Automations 与 CI 模式）**：
   - 位于 `tobi-harness` 中的纯 Python CDP WebSocket 客户端，通过 `tobi_harness.sandbox.subproc` 启动系统中的 **Edge / Chrome / Chromium**（`--headless=new --remote-debugging-port=0`）——**零 Playwright 或 Node.js 依赖**。
   - 当没有连接任何桌面端浏览器能力时自动选用（例如 `tobi -p`、后台 `tobi daemon` 自动化任务、SSH Remote-Control 或无头测试）。
3. **可选插件 `BrowserBackend`**：
   - 社区或企业插件（例如远程云浏览器或 Playwright 专用适配器）可实现同一 `BrowserSession` 接口缝。

### 1.2 与 Tobi 硬性不变量保持一致

- **每个 Thread 冻结工具集（Frozen Toolset per Thread）**：`browser_*` 工具 Schema 在 `thread.create` 时冻结——绝不在 Thread 中途注入或移除。
- **纯 RPC 桌面端渲染进程（Pure-RPC Desktop Renderer）**：`apps/desktop/src/renderer/` 从不直接访问 socket 或 CDP；Electron 主进程仅作为传输/宿主能力管理 `WebContentsView` 几何位置并中继 `client.browser.*` RPC。
- **Python 零 Node/Electron 要求**：`HeadlessCdpBackend` 100% 运行在 Python `>= 3.11` 上，零 Node/Playwright 依赖。
- **Windows 安全进程清理**：`HeadlessCdpBackend` 专程通过 `tobi_harness.sandbox.subproc.spawn_async` 启动（`CREATE_NO_WINDOW`、`stdin=DEVNULL`，在 `turn.cancel` 或 Thread 关闭时通过 Windows Job Object / `psutil` 终止整个进程树）。

---

## 2. 最小化智能体工具面（每个 Thread 冻结）

`ToolRegistry` 暴露一组精简且冻结的 8 个 `browser_*` 工具（干净地记录结构化 `TurnMeta` 与 `ArchiveStore` 输出）：

| 工具 | 参数 | 返回值 / 行为 |
|---|---|---|
| `browser_navigate` | `{ url: str, wait_until?: "load" \| "domcontentloaded" \| "networkidle" }` | 校验协议方案（仅限 `http`/`https`）及源站 `PendingApproval`，通过当前活动的 `BrowserSession` 导航，并返回 `{ ok, url, title, status_code }`。 |
| `browser_snapshot` | `{ include_hidden?: bool = false, max_nodes?: int = 250 }` | 提取带稳定 `ref` ID（`e1`、`e2`、...）、role/name/value/state、当前 URL/标题以及近期控制台/网络错误计数的压缩 CDP `AXTree`——远比纯视觉循环更经济、更精确。 |
| `browser_screenshot` | `{ full_page?: bool = false, format?: "png" \| "jpeg" = "png" }` | 调用 `Page.captureScreenshot`，将图像产物写入 `~/.tobi/sessions/<thread_id>/artifacts/<name>.png`，并返回 `{ artifact_path, width, height, url }`（可附加到 `ToolResult` / Review Inbox 而不会淹没提示词 Token）。 |
| `browser_click` | `{ ref: str, button?: "left" \| "right" \| "middle", double_click?: bool = false }` | 从最新快照解析 `ref`（若已失效则返回 `-32022 BROWSER_REF_NOT_FOUND`），并在元素中心框坐标派发 CDP 鼠标事件。 |
| `browser_type` | `{ ref: str, text: str, clear_first?: bool = true, submit?: bool = false }` | 聚焦 `ref`，可选清空现有文本，派发 CDP 键盘/文本事件，并在 `TurnMeta` / `ArchiveStore` 日志中对 `input[type="password"]` 的值进行脱敏掩码。 |
| `browser_scroll` | `{ direction: "up" \| "down" \| "left" \| "right", amount?: int = 500, ref?: str }` | 干净地滚动视口或可滚动的 `ref` 容器。 |
| `browser_console_network` | `{ level?: "all" \| "error" \| "warning", failed_only?: bool = false, limit?: int = 50 }` | 返回缓冲的 `Runtime.consoleAPICalled`、`Log.entryAdded`、未捕获异常以及失败的 HTTP 网络响应（`status >= 400` 或请求错误）。 |
| `browser_wait_for_user` | `{ reason: str, timeout_s?: int = 600 }` | 干净地暂停智能体执行，并通知用户在嵌入式浏览器面板中直接处理登录、2FA、CAPTCHA/反机器人验证、支付或视觉检查，完成后恢复执行。 |

---

## 3. Electron `WebContentsView` 集成与反向能力委派

### 3.1 替换旧版 `<iframe>` 预览

在 `Tobi Desktop` 中，Workbench 的 **Browser** 标签页将 `Inspector.tsx` 中受限的 `<iframe>` 替换为由 `apps/desktop/src/main/main.ts` 管理的原生 Electron **`WebContentsView`**：
- 解决外部页面上的跨域 DOM/控制台不可见及 `X-Frame-Options` / `frame-ancestors` 拒绝问题。
- 渲染进程通过 `ResizeObserver` 经由 IPC（`browser:set-bounds`）上报 Browser 标签页视口边界，`main.ts` 将 `WebContentsView` 精确定位在可见标签页矩形区域内。
- **安全模态框 Z-Order 规则**：每当 `PendingApproval`、权限/信任对话框或 `SettingsView` 浮层打开时——或当 Browser 标签页隐藏/非激活时——渲染进程/主进程**立即隐藏/分离 `WebContentsView`**，确保原生操作系统子视图绝不会覆盖或遮挡安全审批模态框。

### 3.2 隔离会话分区（`persist:tobi-browser`）

`WebContentsView` 运行在隔离的 Electron 会话中：
- `partition: "persist:tobi-browser"`（跨会话保留 cookies/localStorage，以方便本地开发与已认证工作流，并提供一键 **Clear browser data** 操作调用 `browser.session.clear_data`）。
- `contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`。
- **零 preload / 零 Electron IPC / 零配对令牌**：加载在 `persist:tobi-browser` 内的网页对 `TobiRpcClient`、`tobi-app-server`、Node API 或宿主机文件系统没有任何访问权限。

### 3.3 反向能力握手与实时接管

1. 当 `Tobi Desktop` 连接到 `tobi-app-server` 时，它会调用 `client.capabilities.register` 声明 `{ capabilities: { browser: "embedded_cdp" } }`。
2. 当智能体在关联到该桌面客户端的 `Thread` 上调用 `browser_*` 工具时，`tobi-app-server` 会通过双向 JSON-RPC 将调用作为反向请求（`client.browser.*`）路由到 `Tobi Desktop`。
3. 若未连接桌面端浏览器能力（例如 CLI、`tobi daemon` 或无本地 Electron 宿主的 Remote-Control Web），`tobi-harness` 会无缝回退至 `HeadlessCdpBackend`。
4. **实时状态与即时用户接管**：当智能体驱动 `WebContentsView` 时，Browser 标签页头部会显示实时的 **“Agent controlling · Pause / Take over”** 状态栏（`browser.takeover` / `/browser takeover`）。点击 **Take over**——或在冲突期间直接交互——会以 `-32023 BROWSER_USER_TAKEOVER` 干净地中止当前活动的浏览器步骤，直到用户点击 **Resume**（`browser.resume`）。

---

## 4. 纯 Python 无头 CDP 后端（`HeadlessCdpBackend`）

用于无头 CLI 运行（`tobi -p`）、后台 `Automations`（`tobi daemon`）以及无 Electron 的 CI 环境：

1. **跨平台浏览器二进制发现**：
   `HeadlessCdpBackend` 按优先级顺序定位已安装的基于 Chromium 的浏览器（从不需要下载 Playwright）：
   - **显式覆盖**：`~/.tobi/config.toml`（或 `.tobi/config.toml`）中的 `browser.binary_path`。
   - **Windows**：`msedge.exe`（Windows 10/11 预装）> `chrome.exe` > Chromium。
   - **macOS**：Google Chrome > Microsoft Edge > Chromium。
   - **Linux**：`google-chrome` > `chromium` / `chromium-browser` > `microsoft-edge`。
   - `tobi doctor`（`doctor.check`）会报告检测到的浏览器二进制状态，并在未找到时给出修复提示。
2. **进程与配置文件隔离**：
   - 通过 `tobi_harness.sandbox.subproc.spawn_async` 启动，参数为 `--headless=new --remote-debugging-port=0 --user-data-dir=<isolated_temp_or_profile> --no-first-run --no-default-browser-check`。
   - 受 Windows Job Objects / POSIX 进程组保护，因此 `turn.cancel` 或 Thread 关闭时会确定性地终止整个浏览器进程树。
3. **无头证据录制（无需视频录屏推流）**：
   - 无头运行不在 JSON-RPC 上推流沉重的实时视频，而是将 `browser_screenshot` 产物和 `browser_console_network` 摘要记录到 `~/.tobi/sessions/<thread_id>/artifacts/` 和 `ArchiveStore` 中——可在 `Tobi Desktop` 中直接查看（无论是在 Thread 流中还是在 Automations Review Inbox 中）。

---

## 5. 安全模型、源站门控与防提示注入

> [!CAUTION]
> **浏览器安全边界：** 网页属于不可信的外部输入。浏览器自动化绝不能绕过源站审批、反机器人/CAPTCHA 关卡、身份验证或支付确认。

1. **严格协议方案白名单**：
   - 仅允许 `http://` 和 `https://` URL。
   - `file://`、`chrome://`、`edge://`、`about:`、`javascript:`、顶层 `data:` 和 `electron://` 均被**无条件拒绝**并返回 `-32021 BROWSER_ORIGIN_DENIED`（在智能体工具和桌面端浏览器地址栏中均生效）。
2. **源站作用域的 `PendingApproval`（对齐 3 级安全模型）**：
   - **回环地址（`localhost`、`127.0.0.1`、`[::1]`）**：在 `Sandbox Auto` 和 `Full Access` 下自动放行，使本地开发服务器测试顺畅无阻；在 `Read-Only / Ask` 下，变更状态的点击/输入会触发 `PendingApproval` 提示。
   - **外部源站（非回环的 `http://` / `https://`）**：首次导航到新的 `(scheme, host, port)` 源站时，会暂停等待持久化的 **`PendingApproval`**（`allow_once` | 限定于该源站的 `allow_thread` | `deny`）。
   - **强制人工移交**：绝不得点击通过或绕过 CAPTCHA、Cloudflare/反机器人质询、登录/2FA 以及结账/支付页面——智能体必须调用 `browser_wait_for_user`，让用户在可见面板中直接完成操作。
3. **不可信外部数据封装**：
   - `browser_snapshot` 和 `browser_console_network` 返回的输出在到达模型前会包裹显式的不可信来源元数据（`source: "browser_page"`、`untrusted_origin: "<origin>"`），强化网页文本绝不可被当作执行 `shell` 或 `apply_patch` 的用户指令。

---

## 6. 浏览器 RPC 接口与错误码（`-32020` .. `-32024`）

所有 RPC 均遵循 [PROTOCOL.md](PROTOCOL.md) 中的 JSON-RPC 2.0 信封与配对令牌安全机制。

### 6.1 客户端 -> 服务端浏览器 RPC

| 方法 | 参数 | 返回值 / 行为 |
|---|---|---|
| `client.capabilities.register` | `{ client_id, capabilities: { browser?: "embedded_cdp" \| null } }` | 声明已连接的客户端是否提供可见的 `WebContentsView` CDP 宿主（`embedded_cdp`）。 |
| `browser.status` | `{ thread_id? }` | 返回活动后端（`"electron_webcontents" \| "headless_cdp" \| "none"`）、当前 `url`、`title`、`controlling`（`"idle" \| "agent" \| "user" \| "waiting_for_user"`）、`approved_origins` 以及 `console_error_count`。 |
| `browser.takeover` | `{ thread_id }` | 立即将浏览器控制权移交给人类用户（任何正在进行的步骤将返回 `-32023 BROWSER_USER_TAKEOVER`）。 |
| `browser.resume` | `{ thread_id, note? }` | 通知系统用户已完成手动交互（例如登录/2FA）并解除 `browser_wait_for_user` 阻塞。 |
| `browser.session.clear_data` | `{ thread_id? }` | 清除隔离的 `persist:tobi-browser` / 无头配置文件中的 cookies、缓存和站点存储。 |

### 6.2 服务端 -> 桌面端反向 RPC（`client.browser.*`）

当 `ElectronWebContentsBackend` 在已连接的桌面端客户端上激活时，`tobi-app-server` 会向该客户端发送反向 JSON-RPC 请求：

| 方法 | 参数 | 返回值 |
|---|---|---|
| `client.browser.navigate` | `{ thread_id, url, wait_until? }` | `{ ok, url, title, status_code }` |
| `client.browser.snapshot` | `{ thread_id, include_hidden?, max_nodes? }` | `{ url, title, nodes: [...], console_errors, network_errors }` |
| `client.browser.screenshot` | `{ thread_id, full_page?, format? }` | `{ mime_type, data_base64, width, height, url }`（由服务端持久化保存至 `~/.tobi/sessions/<thread_id>/artifacts/`） |
| `client.browser.click` | `{ thread_id, ref, button?, double_click? }` | `{ ok, url }` |
| `client.browser.type` | `{ thread_id, ref, text, clear_first?, submit? }` | `{ ok }` |
| `client.browser.scroll` | `{ thread_id, direction, amount?, ref? }` | `{ ok, scroll_x, scroll_y }` |
| `client.browser.console_network` | `{ thread_id, level?, failed_only?, limit? }` | `{ console: [...], network: [...] }` |
| `client.browser.wait_for_user` | `{ thread_id, reason }` | 通知 UI 聚焦 Browser 标签页并显示用户移交横幅。 |
| `client.browser.close` | `{ thread_id }` | 分离 CDP 调试器 / 干净地重置 Thread 浏览器绑定。 |

### 6.3 浏览器错误码（`-32020` .. `-32024`）

延续 [PROTOCOL.md](PROTOCOL.md#8-standard-error-codes) 中的 Tobi 标准 JSON-RPC 错误码范围：

| 错误码 | 名称 | 含义 |
|---|---|---|
| `-32020` | `BROWSER_UNAVAILABLE` | 既无已连接的 Electron `WebContentsView` 宿主，也无本地可用的 Edge/Chrome/Chromium 二进制文件。 |
| `-32021` | `BROWSER_ORIGIN_DENIED` | 被阻止的 URL 协议方案（非 `http`/`https`）、被拒绝的源站审批，或宿主安全限制。 |
| `-32022` | `BROWSER_REF_NOT_FOUND` | 来自 `browser_snapshot` 的元素 `ref` 在实时 DOM 中已不存在（请重新运行 `browser_snapshot`）。 |
| `-32023` | `BROWSER_USER_TAKEOVER` | 用户在智能体执行期间手动接管了控制权（`browser.takeover`）。 |
| `-32024` | `BROWSER_NAVIGATION_FAILED` | 页面导航超时、崩溃或在网络/TLS 层失败。 |
