---
title: 第 1 章：纯数据主题插件与壁纸体系（零 Python）
description: 1.1 为什么主题不需要 Python 子进程 → 1.2 最小暗色主题 → 1.3 终端 ansi 与 syntax 调色板 → 1.4 本地多壁纸、轮播与毛玻璃 → 1.5 48 个 Token 与安全护栏 → 1.6 用户主题、外观画廊与便携导入导出 → 1.7 动态 theme_override 进阶 → 1.8 热加载调试。
---

# 第 1 章：纯数据主题插件（零 Python）

> **语言版本：** **简体中文** · [English](../../../plugins/tutorials/themes.md)  
> **所属系列：** [Tobi 插件开发](../index.md) · **上一页：** [5 分钟快速上手](../quickstart.md) · **下一页：** [第 2 章：知识包与 `@` 提及插件 →](skills-and-mentions.md)

**本章实战目标：** 制作一套 **「Kite Night（黑耳鸢夜色）」** 主题包——从零 Python 的纯 JSON 配色起步，逐步补全代码高亮与终端调色板，最后演示进阶的运行时动态调色接口。

```text
tobi-plugin.toml ([[capabilities.themes]])   或   ~/.tobi/themes/<slug>.json
   └──► themes/kite-night.json
           ├── 1.2 核心 UI tokens（--primary / --background / --surface ...）
           ├── 1.3 ansi + syntax（内嵌终端与代码块高亮）
           ├── 1.4 本地多壁纸 wallpapers[] + 轮播 + 可见度 / 模糊度 / 毛玻璃
           ├── 1.6 外观画廊、双栏主题编辑器与方案导入/导出
           └── 1.7 (可选进阶) [permissions].theme_override -> theme.override RPC
```

---

## 1.1 为什么主题插件不需要 Python 子进程？

把 Tobi 看作一台微型操作系统时，**主题引擎（`ThemeRegistry`）是窗口合成器里的“静态资源表”**，而不是“后台用户态进程”：

- **零子进程开销：** 只要插件只声明 `[[capabilities.themes]]`，Tobi 根本不会拉起 `tobi-plugin-host`，也不会把任何代码放进 `~/.tobi/plugin-env/`。
- **首屏零闪烁（Zero FOUC）：** 如果用异步 Python 计算主题，Electron 桌面端启动时会先闪一下默认白底再变暗。Tobi 的做法是把你选中的主题 Token 缓存成一份快照，在 `index.html` 加载 React **之前同步注入** CSS 变量，做到启动零白屏。
- **和 Cordis 的对比：** 传统单进程插件框架往往用插件生命周期去动态往 DOM 里塞 `<style>` 标签；Tobi 则要求主题先经过内核态 `ThemeRegistry` 校验，再作为受控数据下发给所有前端（Tobi Desktop、Remote-Control Web）。

---

## 1.2 创建最小暗色主题

新建目录 `kite-night-theme/`，先只声明一个主题和最关键的界面底色/前景 Token：

```text
kite-night-theme/
├── tobi-plugin.toml
└── themes/
    └── kite-night.json
```

**第 1 步：`tobi-plugin.toml`**（无需 `[capabilities.backend]`）：

```toml
[plugin]
id = "acme/kite-night-theme"
name = "Kite Night Theme"
version = "0.1.0"
description = "灵感来自黑耳鸢夜色剪影的高对比度深色主题。"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"

[[capabilities.themes]]
id = "kite-night"
name = "Kite Night"
appearance = "dark"
file = "themes/kite-night.json"
description = "深石板底色搭配暖琥珀色高亮。"

[permissions]
```

**第 2 步：`themes/kite-night.json`（最小核心 `tokens`）**：

```json
{
  "name": "Kite Night",
  "appearance": "dark",
  "tokens": {
    "--primary": "#f59e0b",
    "--on-primary": "#1c1917",
    "--background": "#0f1419",
    "--on-background": "#e7edf3",
    "--surface": "#151b23",
    "--surface-container-low": "#1b232d",
    "--on-surface": "#e7edf3",
    "--hairline": "#2a3441",
    "--diff-add": "#34d399",
    "--diff-del": "#f87171"
  }
}
```

只要这 10 个核心 Token，Tobi Desktop 就能立刻呈现一致的主色调、背景板、边框与 Diff 增删色彩；其余未覆写的 Token 会自动继承 `appearance = "dark"` 的内置默认值。

---

## 1.3 补齐终端 `ansi` 与代码高亮 `syntax` 调色板

只改界面底色还不够，内嵌终端和代码块里的文字也需要配套配色。我们在同一个 `themes/kite-night.json` 中追加可选的 `ansi` 与 `syntax` 段落：

```json
{
  "name": "Kite Night",
  "appearance": "dark",
  "tokens": {
    "--primary": "#f59e0b",
    "--on-primary": "#1c1917",
    "--background": "#0f1419",
    "--on-background": "#e7edf3",
    "--surface": "#151b23",
    "--surface-container-low": "#1b232d",
    "--on-surface": "#e7edf3",
    "--hairline": "#2a3441",
    "--diff-add": "#34d399",
    "--diff-del": "#f87171"
  },
  "ansi": {
    "black": "#0f1419",
    "red": "#f87171",
    "green": "#34d399",
    "yellow": "#f59e0b"
  },
  "syntax": {
    "keyword": "#f59e0b",
    "string": "#34d399",
    "comment": "#64748b"
  }
}
```

> [!TIP]
> **在一个包里同时发日间/夜间变体：** 只需在 `tobi-plugin.toml` 中追加第二个 `[[capabilities.themes]]` 块（例如 `id = "kite-day"`、`appearance = "light"`、`file = "themes/kite-day.json"`），就能打包成一套完整主题家族。

---

## 1.4 本地多壁纸、轮播与毛玻璃

主题可以在**零第三方 JS** 的前提下附带本地静态图片（`png` / `jpg` / `webp` / `avif`）或静音循环视频（`mp4` / `webm`）壁纸：

```json
{
  "name": "Kite Night",
  "appearance": "dark",
  "tokens": { "--primary": "#f59e0b", "--background": "#0f1419" },
  "wallpapers": [
    { "file": "assets/dusk.webp", "label": "黄昏" },
    { "file": "assets/stars.mp4", "label": "夜空动态" }
  ],
  "active_wallpaper_index": 0,
  "rotation_mode": "sequential",
  "rotation_minutes": 30,
  "opacity": 0.25,
  "blur": 4,
  "glass": true
}
```

- **向后兼容：** 旧版单壁纸字段 `"wallpaper": { "file": "assets/bg.png", "opacity": 0.25, "blur": 0, "glass": false }` 仍完全兼容，加载时自动与 `wallpapers` 归一化。
- **严格二进制安全校验：** 服务端 `ThemeRegistry` 通过文件头**魔数校验**（`detect_wallpaper_magic`）验证真实格式，单文件上限 **50 MiB**，严格禁止 `http(s)://` 外链、路径穿越（`../`）以及 `svg`/`svgz`。
- **资产路由与自动轮播：** `tobi-app-server` 在 `/theme-wallpaper/<encoded_id>` 与 `/theme-wallpaper/<encoded_id>/<idx>`（及别名 `/plugins/themes/<encoded_id>/wallpaper/<idx>`）提供本地只读静态流。多图时，Desktop 按 `rotation_mode`（`fixed` / `sequential` / `random`）和 `rotation_minutes` 自动切换。

---

## 1.5 48 个 Token 白名单与 CSS 注入拦截护栏

为了防止恶意主题借 CSS 注入窃取界面信息或加载外部脚本，Tobi 在服务端做了两道严格检查：

1. **Token 键名白名单：** 只有登记过的 **48 个 UI Design Tokens**（覆盖表面层级、文字阶梯、字体/圆角尺度与语义状态色，完整清单见 [参考手册 §4](../reference.md)）会被写入页面。
2. **危险 CSS 值拦截：** 凡包含 `url(`、`expression(`、`javascript:`、`vbscript:`、`data:`、`@import`、`;`、`{`、`}` 或 `/*` 的值都会被直接拒绝。请老老实实使用纯色 Hex（`#rrggbb`）、`rgba(...)` 或安全尺寸单位（如 `10px`、`1`）。

---

## 1.6 用户主题、独立「外观」画廊与方案导入导出

除了插件声明的 `[[capabilities.themes]]`，`ThemeRegistry` 还会自动扫描用户纯数据主题目录 **`~/.tobi/themes/*.json`**（壁纸资产存放在 `~/.tobi/themes/assets/`）：

- **独立「外观」分页（设置 → 外观）：** 提供响应式 2~3 列视觉画廊网格，统一展示内置浅色/深色、已安装插件主题与用户主题。点击卡片封面立即切换；点击 **「编辑」**（内置与只读插件主题为 **「复制并编辑」**）可打开**左右双栏主题编辑器**，支持实时高保真预览与改动防抖自动保存。
- **导出 / 导入方案（`theme.export` / `theme.import`）：** 在主题编辑器右上角点击 **「导出方案」** 时，可自由选择 **「导出完整方案（含壁纸资产）」**（打包为单个 `*.tobi-theme-bundle.json`，内联资产总上限 25 MiB）或 **「仅导出纯配色 JSON（不含壁纸）」**（轻量 `*.tobi-theme.json`）。导入时服务端会逐项复检 Token 白名单与壁纸魔数。
- **全链路纯 RPC：** Desktop 严禁通过 Node `fs` 碰触 `~/.tobi/themes/`，所有新建、编辑、壁纸上传/移除、导出/导入与删除均经 `theme.save`、`theme.delete`、`theme.wallpaper.add`、`theme.wallpaper.remove`、`theme.export`、`theme.import` 完成，删除时自动清理无引用的闲置壁纸资产。

---

## 1.7 进阶：运行时动态微调主题（`theme_override`）

如果你的需求不只是“发布一套静态皮肤”，还想做一个“护眼色温滑块”或“专注模式开关”让用户一键微调 `--ui-font-scale`、`--radius-md`，才需要加上 Python 后端或沙箱 WebView 并申请 `[permissions].theme_override = true`：

```toml
[permissions]
theme_override = true
```

用户审批该权限后，即可通过 `tobi-app-server` 的 `theme.override`（传入局部 Token 覆写字典）和 `theme.clear_override` 实时生效，无需重启 Tobi，也不会影响当前对话的 KV Cache。*(如何把滑块控件放到侧边栏，将在 [第 5 章：声明式 UI 与插槽树](declarative-ui.md) 接着展开。)*

---

## 1.8 安装调试与参考插件

1. **本地安装：**
   ```bash
   tobi plugin install --local ./kite-night-theme -y
   ```
2. **微调配色后零惩罚热刷新：** 修改 `themes/kite-night.json` 后，直接在对话中输入 `/reload` 或执行 `tobi plugin reload`。因为主题不改动模型工具定义，对当前对话的 **KV Cache 惩罚为零**。
3. **检查已加载列表：** 运行 `tobi plugin list`，或在 **Tobi Desktop → 设置 → 外观（Appearance）** 画廊中直接切换预览（也可以点「复制并编辑」进入双栏编辑器可视化微调）。

> **官方黄金参考插件：** 见 [`plugins/golden-v1/golden-theme-kite-night/`](../../../../plugins/golden-v1/golden-theme-kite-night/)。

---

**上一页：** [← 5 分钟快速上手](../quickstart.md) · **下一页：** [第 2 章：知识包与 `@` 提及插件 →](skills-and-mentions.md)
