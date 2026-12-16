# Tobi 一页速查卡（Cheatsheet）

> 回到导航：[使用指南首页](index.md) · [新手入门指南](beginners.md) · [老玩家迁移指南](migrating.md)

---

## 1. Tobi Desktop 常用快捷键

> 以下快捷键可在 **设置 › 快捷键** 中搜索与重新录制（带 `*` 标记的默认项支持自定义覆盖）。

| 快捷键 | 动作 | 说明 |
|---|---|---|
| `Ctrl+K` `*` | 打开命令面板 | 搜索历史会话、文件与斜杠命令 |
| `Ctrl+Shift+P` | 直接打开命令面板（命令模式） | 需未被重新绑定到其他动作 |
| `Ctrl+N` `*` | 新建会话 | 在当前项目开一个全新 `Thread` |
| `Ctrl+B` `*` | 切换左侧栏 | 展开 / 收起项目与会话列表 |
| `Ctrl+J` `*` / `Ctrl+Shift+B` | 切换右侧工作台（Inspector） | 展开 / 收起审查、文件、终端、浏览器等标签页 |
| `Ctrl+T` | 工作台新建标签页 | 在有活跃会话时打开 `+` 工具启动器 |
| `Ctrl+,` `*` | 打开 / 关闭设置 | 直达 Settings 面板 |
| `Ctrl+Shift+/` (`?`) | 直达快捷键设置页 | 快速查看或改绑按键 |
| `Alt+↑` / `Alt+↓` | 上一个 / 下一个会话 | 快速在会话列表间切换 |
| `Ctrl+[` / `Ctrl+]` | 历史导航后退 / 前进 | 在最近打开的会话与页面间跳转 |
| `Alt+Shift+P` | 置顶 / 取消置顶当前会话 | — |
| `Ctrl+Alt+A` | 归档当前会话 | 会话内容保留在「设置 › 已归档会话」中，可随时恢复 |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` `*` | 放大 / 缩小 / 重置缩放 | — |

---

## 2. 高频斜杠命令（Desktop 与 CLI 通用）

### 对话、回滚与旁路
| 命令 | 别名 | 用途 |
|---|---|---|
| `/clear` | `/new`, `/reset` | 开新会话（使新配好的 MCP / 插件 / 记忆生效） |
| `/resume [id\|name]` | — | 恢复历史会话（支持断线后无损补放事件） |
| `/rewind [turn_id]` | `/checkpoint`, `/undo` | 回滚工作区到该轮之前的 Git 检查点 |
| `/fork [name]` | — | 从当前节点分叉出新会话（继承预热好的 KV 前缀） |
| `/rename <title>` | — | 修改当前会话标题 |
| `/btw <问题>` | — | 旁路只读提问（复用当前上下文，不写入主会话记录） |
| `/export [filename]` | — | 导出会话文本、折叠摘要与遥测数据 |

### 上下文与归档（Tobi 特色）
| 命令 | 别名 | 用途 |
|---|---|---|
| `/compact [指导语]` | `/fold` | 按指定侧重点折叠早期上下文，原文自动存入本地归档 |
| `/context` | — | 查看预算占用、`horizon_step`、KV 命中率与 `cache_ttl` 倒计时 |
| `/pin <id\|range>` | — | 钉住重要上下文段，压缩时绝不折叠 |
| `/unpin <id>` | — | 解除钉住标记 |
| `/archive <step_id...>` | — | 查阅已被折叠步骤的原始未删减命令输入与输出 |

### 模式、安全与配置
| 命令 | 用途 |
|---|---|
| `/plan [任务]` | 开启/切换规划模式（先只读出方案，批准后再改代码） |
| `/model [model]` | 切换模型（在上下文尾部追加标记，不重算早先静态前缀） |
| `/effort [low\|medium\|high\|max]` | 调整模型推理强度 |
| `/fast [on\|off]` | 切换低延迟/快速档位配置 |
| `/permissions` / `/sandbox` | 查看或调整审批策略与沙箱状态（沙箱后端与策略仅在会话开始时绑定） |
| `/connect [provider]` | 配置或切换模型供应商 |
| `/config [key=val]` | 读取或更新持久化配置 |
| `/init` | 为当前仓库生成 `AGENTS.md` 与 `.tobi/rules/` 起始模板 |
| `/memory` | 编辑规范与记忆（盘面更新，新会话生效） |

### 工具、工作区与诊断
| 命令 | 别名 | 用途 |
|---|---|---|
| `/mcp` | — | 查看/管理 MCP 服务（新会话生效） |
| `/plugins` | `/plugin` | 管理插件与市场（新会话或 `/reload --apply` 生效） |
| `/reload` | `/reload-plugins` | 热刷插件 UI / 主题 / 命令（零 KV 惩罚） |
| `/reload --apply` | — | 分叉无缝延续会话并重新冻结新工具（保历史与沙箱） |
| `/worktree [new\|list\|apply\|remove]` | — | 为并行开发创建、查看、合并或清理独立 Git Worktree |
| `/automations [run <id>\|runs]` | `/auto` | 查看/触发自动化任务与 Review Inbox |
| `/browser [open <url>\|status\|takeover\|resume\|clear]` | — | 操作隔离内置浏览器或人工接管登录/验证码 |
| `/diff` / `/review [scope]` | — | 查看 Git Diff 或发起结构化代码审查 |
| `/cost` / `/status` / `/doctor` | `/usage`, `/stats` | 查看真实费用与缓存统计、会话状态、运行环境体检 |
| `/remote-control` | `/rc`, `/teleport` | 查看配对 Token 与远程附加命令 |

### 客户端本地 UI 命令
> 以下 5 个命令仅作用于当前打开的客户端窗口本身：
`/help` · `/copy` · `/theme` · `/vim` · `/exit` (`/quit`)

---

## 3. Desktop 设置页（`Ctrl+,`）找东西不迷路

| 左侧分类 | 你能在这里配置什么 |
|---|---|
| **通用** | 语言与外观、字号字体、主题预设、**沙箱后端与命令权限**（`local-os` / `docker` 切换、诚实隔离徽章、`[permissions]`、`[sandbox.env]`、`[sandbox.docker]`） |
| **模型** | 默认模型、添加/测试模型供应商、同步模型列表、查看真实凭据加密徽章（DPAPI / Keychain / Secret Service / 0600） |
| **上下文与记忆** | **智能体循环与上下文压缩**（`[agent]` 最大步数与死循环熔断、`[agent.subagents]`、`[compaction]` 触发比例与预算） |
| **终端 Shell** | **工具与代码搜索限制**（首选 Shell、`read_max_lines`、超时、编辑前先读取开关、`extra_skip_dirs`） |
| **用量与预算** | 用量预算上限与自定义价格覆盖 |
| **服务端** | `tobi-app-server` 传输状态、本地/远程连接信息与重启服务 |
| **快捷键** | 搜索并录制全部 Desktop 快捷键 |
| **自动化** | 后台守护状态、默认工作树与成本护栏 |
| **插件与扩展** | 已安装插件配置项、白名单密钥与插件自定义设置面板 |
| **已归档会话** | 搜索、打开、恢复或永久删除已归档的历史会话 |
| **高级** | **网络重试、离线计费与导出脱敏**（可折叠：`[retry]`、`[pricing].offline`、`[trace]`）、**运行环境体检（Doctor）**、导出诊断与重置设置 |
| **致谢** | 查看开源项目致谢（`CREDITS.md`）、第三方版权声明（`NOTICE`）与 Apache-2.0 协议全文 |

---

## 4. `tobi` CLI 常用命令速查

```bash
# 日常交互与会话恢复
tobi                         # 启动交互 TUI（默认共享本机 tobi-app-server）
tobi "帮我检查登录接口报错"    # 直接带着首条指令打开新会话
tobi -c                      # 继续当前目录最近更新的会话
tobi -r [id|name]            # 选择或指定恢复某个会话
tobi attach <thread_id|url>  # 实时接入一个运行中的本地或远程会话

# 无头模式与 CI 管道
tobi -p "总结改动" --output-format json --bare
cat error.log | tobi -p "定位根因" --output-format stream-json

# 服务、IDE 接入与后台守护
tobi serve                   # 启动独立 tobi-app-server (127.0.0.1 + pairing token)
tobi acp                     # 以 ACP 协议对接 Zed / JetBrains / Neovim
tobi remote-control          # 查看远程接入地址与配对 Token
tobi daemon install          # 安装系统后台守护（支持定时自动化离线执行）

# 环境检查与扩展管理
tobi doctor                  # 检查 Python / Git / Windows Shell / rg / 沙箱 / 浏览器
tobi connect                 # 交互式配置模型供应商与凭据
tobi mcp list                # 管理 MCP 服务
tobi plugin list             # 管理插件
tobi marketplace search <词> # 搜索 Git 市场插件
```

常用启动参数：`--provider` · `--model` · `--profile <frontier-cloud|midtier-fast|local-vllm>` · `--effort <low|medium|high|max>` · `--plan` · `--sandbox <read-only|workspace-write|danger-full-access>` · `--sandbox-backend <local-os|docker|id>` · `--permission-mode <ask|auto|full>` · `--worktree` · `--isolated` · `--bare` · `--tui <auto|fullscreen|inline>` · `--tui-frontend <python|native|auto|id>`。

完整技术细节请见 [CLI 与命令完整参考](../../COMMANDS.md)。
