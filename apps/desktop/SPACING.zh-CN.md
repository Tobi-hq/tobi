# Tobi Desktop 全局间距体系（4px 基准 · 格式塔语义 Token）

> **语言版本：** [English](SPACING.md) · 简体中文

Tobi Desktop (`apps/desktop`) 采用以 **4px 为严格基准步长** 的双层间距 Token 体系：

1. **原始步长层（Primitive Scale, `--space-*`）**：锁定 `4px` 倍数物理网格。
2. **格式塔语义层（Gestalt Semantic Tokens）**：依据元素间的**逻辑关系**与**嵌套包含层级**赋值，而非机械按像素取整。

---

## 1. 4px 原始步长刻度（Primitive Scale）

定义位置：[tokens.css](src/renderer/styles/tokens.css)，映射位置：[tailwind.config.js](tailwind.config.js)。

| CSS 变量 | Tailwind Key | 物理值 | 备注 |
|---|---|---:|---|
| `--space-0` | `space-0` | `0px` | 零间距 / 贴合 |
| `--space-1` | `space-1` | `4px` | `1×4`，最小感知单位（旧 `gutter-2xs`） |
| `--space-2` | `space-2` | `8px` | `2×4`，紧凑关联单元（旧 `gutter-xs`） |
| `--space-3` | `space-3` | `12px` | `3×4`，同级子块间隔（旧 `gutter-sm`） |
| `--space-4` | `space-4` | `16px` | `4×4`，标准卡片 / 逻辑组（旧 `gutter-md`） |
| `--space-5` | `space-5` | `20px` | `5×4`，工作台 / Inspector 画布（旧 `pane-pad`） |
| `--space-6` | `space-6` | `24px` | `6×4`，对话流画布 / 大分组（旧 `gutter-lg`） |
| `--space-8` | `space-8` | `32px` | `8×4`，页面级大区域（旧 `gutter-xl` / `section`） |
| `--space-10` | `space-10` | `40px` | `10×4`，空状态垂直留白 |
| `--space-12` | `space-12` | `48px` | `12×4`，无边框标题栏 / 顶部 Chrome 高度（旧 `gutter-2xl`） |
| `--space-16` | `space-16` | `64px` | `16×4`，页面英雄留白 |

---

## 2. 格式塔原则与语义 Token 映射

### 2.1 接近性原则（Proximity — `rel-*`）
> **规则**：元素之间的逻辑耦合度越高，物理间距越小；`内部配对 < 同组元素 < 同级块 < 独立逻辑组 < 区块 < 页面级区域`。

| CSS 变量 | Tailwind (`gap-*` / `mt-*` / `mb-*`) | 物理值 | 逻辑关系与典型场景 |
|---|---|---:|---|
| `--space-rel-tight` | `rel-tight` | `4px` | **原子配对**：Icon + 文本标签、标题 + 副标题、Label + Hint、徽章内图标与文字、行内芯片内部 |
| `--space-rel-related` | `rel-related` | `8px` | **紧邻同级元素**：工具栏图标按钮组、标签列表、卡片标题区与状态徽章、列表项内图标与文案块 |
| `--space-rel-sibling` | `rel-sibling` | `12px` | **同级子块**：卡片内相邻字段/表单行、弹窗 Header 标题组与关闭按钮、时间线消息条目 |
| `--space-rel-group` | `rel-group` | `16px` | **独立逻辑组**：`StreamView` 消息块之间、Settings 行左右文案与控件之间、`Modal` 主体各块之间 |
| `--space-rel-section` | `rel-section` | `24px` | **核心大区块**：Settings 页各分类卡片之间、`SwarmOverviewTab` 区块之间、空状态图与引导组 |
| `--space-rel-region` | `rel-region` | `32px` | **页面级区域**：独立视图头部到正文区域、大型设置分组的强视觉分隔 |

### 2.2 共同区域与嵌套包含法则（Common Region & Containment — `inset-*`）
> **嵌套包含不等式（Containment Invariant）**：
> - **外宽内紧**：`父级容器内边距 >= 子块间距 > 子容器内边距 >= 原子间距`
> - 例如：Settings 页面边距 `32px` > 卡片间距 `24px` >= 卡片内边距 `16px` > 行间距 `12px` >= 嵌套子列表内边距 `8px` > 原子配对 `4px`。

| CSS 变量 | Tailwind (`p-*` / `px-*` / `py-*`) | 物理值 | 容器层级与典型场景 |
|---|---|---:|---|
| `--space-inset-micro` | `inset-micro` | `4px` | **最内层微容器**：PopOver / 右键菜单外框、`tobi-inline-chip` 左右内边距、状态微标签、状态栏 Y 内边距 |
| `--space-inset-xs` | `inset-xs` | `8px` | **紧凑容器 / 行**：下拉菜单项、文件树滚动画布、Alert 横幅 Y 内边距、左栏导航分组 |
| `--space-inset-sm` | `inset-sm` | `12px` | **嵌套子卡 / 紧凑头部**：通知/队列子卡、Popover Header、Modal Header Y 内边距、`Button sm` 水平内边距 |
| `--space-inset-md` | `inset-md` | `16px` | **标准容器 / 卡片**：`Modal` 主体、标准卡片、`Composer` 水平内边距、顶部栏 `px-inset-md`、`Button md` X |
| `--space-inset-lg` | `inset-lg` | `20px` | **工作台容器**：Inspector / 侧边抽屉内部画布、`Composer` 底部视觉留白 |
| `--space-inset-xl` | `inset-xl` | `24px` | **阅读与对话流画布**：`StreamView` 标准模式内边距、Settings 主体顶部栏 |
| `--space-inset-2xl` | `inset-2xl` | `32px` | **宽屏画布边界**：Settings 内容区左右留白、宽屏对话流水平 gutter |

### 2.3 主体-背景与浮层（Figure-Ground — `chrome-bar` / `float-*`）

| CSS 变量 | Tailwind Key | 值 | 用途 |
|---|---|---:|---|
| `--space-chrome-bar` | `chrome-bar` | `48px` | 无边框窗口标题栏 / 视图头部高度（`h-12`） |
| `--space-float-gap` | `float-gap` | `8px` | 触发器与浮层菜单/Tooltip 的安全间隙（同时满足 `top-14` = `48px + 8px = 56px`） |
| `--space-float-edge` | `float-edge` | `16px` | Modal 遮罩与 Notification 浮层距离视口边缘的安全边距 |
| `--space-float-top` | —（CSS） | `60px` | 顶部 Toast / 通知层距视口顶部偏移（`48px + 12px = 4×15`） |

---

## 3. 产品核心视图嵌套矩阵（Nesting Matrix）

```text
Window Shell
├── Top Chrome Bar (h-12 = 48px, px-inset-md = 16px)
│   └── Controls cluster (gap-rel-tight = 4px) · WindowControls (pr-inset-xs = 8px)
├── LeftRail
│   ├── Nav groups (px-inset-xs = 8px, gap-rel-tight = 4px)
│   └── Section break (mt-rel-group = 16px)
├── ThreadView (center stage)
│   ├── StreamView canvas (p-inset-xl lg:px-inset-2xl = 24px/32px, gap-rel-group = 16px)
│   │   ├── Prompt / Assistant / WorkLog cards (px-inset-sm py-inset-xs = 12x8)
│   │   │   └── Inline code / status pills (px-inset-xs py-0 leading-5 / leading-4)
│   │   └── Inline Diff / Code rows (px-inset-sm py-0 leading-5 = 20px = 5×4px)
│   └── Composer shell (px-inset-md pt-inset-sm pb-inset-xs = 16/12/8, gap-rel-related = 8px)
├── SettingsView
│   ├── Scroll canvas (px-inset-2xl pb-inset-2xl = 32px, gap-rel-section = 24px)
│   │   └── Section Card (px-inset-md py-inset-xs = 16x8)
│   │       └── SettingRow (py-inset-sm = 12px, gap-rel-group = 16px)
│   │           └── Label + Hint (gap-rel-tight = 4px)
└── Modals & Overlays (p-float-edge = 16px)
    └── Modal Header (px-inset-md py-inset-sm = 16x12) · Modal Body (p-inset-md = 16px, gap-rel-group = 16px)
```

> **相似性原则（Similarity）**：全应用所有行内状态徽章（Pill/Tag）统一使用 `px-inset-xs py-0 leading-4`（`16px` 高）或 `leading-5`（`20px` 高），多行代码块与 Diff 行统一使用 `leading-5`（`20px` 行高），Icon 与首行文本统一使用 `inline-flex h-5 items-center` 进行垂直光学居中对齐，彻底消除 `mt-0.5` / `py-[1px]` 等 1px/2px 像素补丁。

---

## 4. 自动化静态守卫

每次执行以下任一命令时都会自动校验 4px 网格与 Token 完整性：

```bash
npm --prefix apps/desktop run verify:spacing
npm --prefix apps/desktop run verify
```

[check-spacing.mjs](scripts/check-spacing.mjs) 会自动拦截：
- `tokens.css` 与 `tailwind.config.js` 中缺失或不满足 `4px` 倍数的 Token；
- `src/renderer/**/*.{ts,tsx}` 中任意 `0.5` / `1.5` / `2.5` / `3.5` / `-px` 间距 class 及非 4px 倍数 `[Npx]` 任意值；
- `src/renderer/styles/*.css` 中非 4px 倍数的 `padding` / `margin` / `gap` 字面像素值。
