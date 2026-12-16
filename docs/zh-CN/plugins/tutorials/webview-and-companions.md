---
title: 第 6 章：沙箱 WebView 与桌宠伴侣插件
description: 6.1 何时升级 WebView 与安全铁律 → 6.2 最小 ui_dist 握手 → 6.3 经 tobi:rpc 调后端与通知 → 6.4 打造响应 tobi:activity 的黑耳鸢桌宠 → 6.5 扩展终端 TUI 前端 → 6.6 排错与参考插件。
---

# 第 6 章：沙箱 WebView 与桌宠伴侣插件

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/webview-and-companions.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [← 第 5 章：纯 Python 声明式 UI 与插槽树插件](declarative-ui.md) · **下一页：** [第 7 章：沙箱环境插件 →](sandbox.md)

**本章实战目标：** 学会用 **预构建静态 `ui_dist/` + `postMessage` Bridge v1** 做出两个声明式 UI 无法替代的效果：一个**可调后端 RPC 的自定义网页画布**，以及一只趴在输入框上方、跟着 Tobi 工作状态实时盘旋/俯冲的 **黑耳鸢（Black-Eared Kite）桌面宠物**。

```text
iframe (<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">, connect-src 'none')
   │
   ├── 6.2 tobi:ready ──► 宿主下发 tobi:theme (同步配色) + tobi:context (只读上下文)
   ├── 6.3 tobi:rpc   ──► 调 Python @app.rpc (ext.*) ──► tobi:rpc:response / tobi:notify
   └── 6.4 conversation.composer.above ──► 监听脱敏 tobi:activity 驱动黑耳鸢动画
```

---

## 6.1 何时才升级到 WebView？以及两条安全铁律

绝大多数表单和表格用上一章的声明式 UI 就够了；只有在需要 **`<canvas>` / WebGL、SVG 动画角色、D3/ECharts 拓扑图**，或者需要精妙自定义交互手势时，才上 **WebView**。

为保证插件安全且让用户零门槛安装，Tobi 定了两条架构铁律：

1. **零运行时打包器 / 零 Node 依赖：** 如果你用 React/Vite/Svelte 写网页，请在发版前自行 build 成静态文件放进插件目录的 `ui_dist/`（或者直接手写纯 HTML/CSS/JS）。Tobi 用户和 Python 贡献者永远不需要在机器上装 Node.js。
2. **沙箱 + CSP 双隔离：** `tobi-app-server` 签发短效专用 Token（`plugin.ui.token`），并在 `/plugin-ui/...` 托管资源，前端用：
   ```html
   <iframe sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>
   ```
   同时强制注入 `connect-src 'none'`。**这意味着：`iframe` 永远碰不到 Electron IPC / Node API，也无法直接在 JS 里 `fetch()` 外部网站。** 需要联网？全部交给 Python 后端的 `@app.rpc`（由 `[permissions].network_hosts` 管控），网页通过 `postMessage` 桥接调用。

---

## 6.2 第一步：最小沙箱 WebView 握手（`tobi:ready` / `theme` / `context`）

新建 `acme-kite-webview/`：

```text
acme-kite-webview/
├── tobi-plugin.toml
└── ui_dist/
    └── index.html
```

先声明 `[[capabilities.frontend.webview_slots]]`：

```toml
[plugin]
id = "acme/kite-webview"
name = "Acme Kite WebView"
version = "0.1.0"
description = "沙箱 WebView 与黑耳鸢桌宠演示。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.frontend.webview_slots]]
id = "topology"
slot = "inspector.tabs"
title = "Topology"
assets_dir = "ui_dist"
entry_html = "index.html"

[permissions]
```

再写极简 `ui_dist/index.html`：加载后发一条 `tobi:ready`，宿主就会回推当前明暗主题变量（`tobi:theme`）与上下文（`tobi:context`）：

```html
<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <style>
      body {
        margin: 0;
        padding: 12px;
        font-family: var(--ui-font-family, system-ui, sans-serif);
        background: var(--surface, #fff);
        color: var(--on-surface, #111);
      }
    </style>
  </head>
  <body>
    <h3 id="title">等待宿主握手…</h3>
    <script>
      window.addEventListener("message", (event) => {
        const msg = event.data;
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "tobi:theme" && msg.tokens) {
          for (const [k, v] of Object.entries(msg.tokens)) {
            document.documentElement.style.setProperty(k, v);
          }
        } else if (msg.type === "tobi:context") {
          const ctx = msg.context || msg;
          document.getElementById("title").textContent =
            `插件 ${ctx.plugin_id} · 线程：${ctx.thread_id || "未激活"}`;
        }
      });
      window.parent.postMessage({ type: "tobi:ready" }, "*");
    </script>
  </body>
</html>
```

*(提示：如果只是纯静态展示网页且不调用 `@app.rpc`，甚至无需声明 `[capabilities.backend]`。)*

---

## 6.3 第二步：通过 `tobi:rpc` 调用 Python 后端与弹出通知

因为 `connect-src 'none'` 禁用了直接外网 `fetch()`，我们给插件加上 Python `@app.rpc` 后端（见第 3 章），再在 WebView 里封装一个 `callTobiRpc`：

1. 在 `tobi-plugin.toml` 中加上 `[capabilities.backend]`：
   ```toml
   [capabilities.backend]
   entry = "acme_webview.plugin:app"
   ```
2. 在 `ui_dist/index.html` 中加入按钮与 RPC 请求/响应匹配：

```html
<button id="ping">调用插件 RPC</button>
<pre id="output"></pre>
<script>
  let rpcSeq = 0;
  const pending = new Map();

  function callTobiRpc(method, params = {}) {
    const id = ++rpcSeq;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      window.parent.postMessage({ type: "tobi:rpc", id, method, params }, "*");
    });
  }

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (msg?.type === "tobi:rpc:response" && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
    }
  });

  document.getElementById("ping").addEventListener("click", async () => {
    try {
      const res = await callTobiRpc("ext.acme.kite-webview.status", { from: "webview" });
      document.getElementById("output").textContent = JSON.stringify(res, null, 2);
      window.parent.postMessage({ type: "tobi:notify", level: "success", message: "RPC 调用成功！" }, "*");
    } catch (err) {
      window.parent.postMessage({ type: "tobi:notify", level: "error", message: err.message }, "*");
    }
  });
</script>
```

除插件自己的 `ext.<publisher>.<name>.*` 外，`tobi:rpc` 还开放了一小批**只读白名单**核心接口（`fs.list`、`fs.read`、`git.status`、`git.diff`、`context.inspect`、`sandbox.session.status`）。如果页面里需要跳转网页，可发送 `{ type: "tobi:open_external", url: "https://..." }`，宿主会在用户确认后在系统浏览器打开。

---

## 6.4 第三步：打造黑耳鸢桌宠伴侣（`conversation.composer.above` + `tobi:activity`）

现在来实现大家最喜欢的 **黑耳鸢（Black-Eared Kite）桌面宠物**：AI 思考时盘旋、跑工具时俯冲、整理压缩上下文时整理羽翼。

把它挂到以下任一伴侣插槽即可（推荐贴在输入框上方的 `conversation.composer.above`）：
- `conversation.composer.above` *(别名 `composer_companion`)* —— 紧贴输入框上缘的窄条；
- `workbench.overlay` *(别名 `floating_widget`)* —— 工作区角落有界悬浮小窗；
- `workbench.companion_window` —— Electron 托管的独立无边框伴侣小窗。

> [!IMPORTANT]
> **隐私隔离与防遮挡护栏：**  
> 1. **`tobi:activity` 严格脱敏：** 只广播粗粒度脉冲（`agent_state`、`tool_kind`、`kv_hit_rate`、`ttl_expired`），**绝不**传用户提示词、文件路径、源码或密钥。  
> 2. **Z-Index 护栏：** 所有伴侣浮层的渲染层级永远严格低于 `PendingApproval` / 权限 / 密钥弹窗，绝不会抢占或挡住安全确认界面。

在 `tobi-plugin.toml` 中新增一个 `webview_slots` 并指向 `kite_ui/index.html`：

```toml
[[capabilities.frontend.webview_slots]]
id = "kite-runway"
slot = "conversation.composer.above"
title = "黑耳鸢"
assets_dir = "kite_ui"
entry_html = "index.html"
```

在 `kite_ui/index.html` 中监听 `tobi:activity`：

```html
<div id="kite" style="font-size: 13px; padding: 4px 8px; color: var(--on-surface, #222);">
  🦅 黑耳鸢正安静停栖（idle）
</div>
<script>
  const LABELS = {
    idle: "🦅 黑耳鸢正安静停栖",
    thinking: "🦅 黑耳鸢正在高空盘旋思考…",
    running_tool: "🦅 黑耳鸢正在俯冲执行工具",
    awaiting_approval: "🦅 黑耳鸢正在等你点头授权",
    folding: "🦅 黑耳鸢正在整理上下文（压缩中）",
    completed: "🦅 本轮完成，平稳落地！",
    error: "🦅 遇到逆风了，请查看报错"
  };

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== "object" || msg.type !== "tobi:activity") return;
    const ev = msg.activity || msg;
    const state = ev.agent_state || "idle";
    const tool = ev.tool_kind ? ` [${ev.tool_kind}]` : "";
    const kv = typeof ev.kv_hit_rate === "number"
      ? ` · KV 命中 ${Math.round(ev.kv_hit_rate * 100)}%`
      : "";
    document.getElementById("kite").textContent = `${LABELS[state] || state}${tool}${kv}`;
  });

  window.parent.postMessage({ type: "tobi:ready" }, "*");
</script>
```

---

## 6.5 延伸了解：可插拔终端 TUI 前端（`[[capabilities.frontend.tui_frontends]]`）

除了桌面端的 `declarative_views` 与 `webview_slots`，`[capabilities.frontend]` 还允许高级插件通过 `[[capabilities.frontend.tui_frontends]]` 注册替代终端前端（纯 Python 或编译后的 Rust/C++ Native 二进制，通过 WebSocket / `stdio` 说同一套 `tobi-app-server` JSON-RPC 2.0 协议），供用户在命令行用 `--tui-frontend <id>` 切换。完整配置格式见 [PLUGINS.md §6.5](../../../PLUGINS.md#65-pluggable-tui-frontends-capabilitiesfrontendtui_frontends)。

---

## 6.6 联调避坑与参考插件

- **为什么页面一直是空白或主题色没跟上？** 请确认 `index.html` 末尾发送了 `window.parent.postMessage({ type: "tobi:ready" }, "*")`；宿主收到 `tobi:ready` 后才会推送首次 `tobi:theme` 与 `tobi:context`。
- **为什么 `fetch("https://...")` 报 CSP 错误？** 因为 `connect-src 'none'` 禁止网页直接外连；请把请求写进 Python `@app.rpc` 并声明 `[permissions].network_hosts`。
- **官方黄金参考插件：**
  - 沙箱 WebView + RPC 桥接：[`plugins/golden-v1/golden-ui-webview/`](../../../../plugins/golden-v1/golden-ui-webview/)
  - 完整动态 SVG 黑耳鸢伴侣 + `workbench.side_panel` 控制面板 + `keyed` 工具卡：[`plugins/golden-v1/golden-pet-tobi-kite/`](../../../../plugins/golden-v1/golden-pet-tobi-kite/)

---

**上一页：** [← 第 5 章：纯 Python 声明式 UI 与插槽树插件](declarative-ui.md) · **下一页：** [第 7 章：沙箱环境插件 →](sandbox.md)
