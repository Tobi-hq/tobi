# Credits & Acknowledgments

**Tobi** (`github.com/tobi-hq/tobi`) is built on the shoulders of the open-source community. We are deeply grateful to the projects, open standards, designers, and maintainers listed below.

> **Legal Notices:** Formal Apache License 2.0 terms and third-party license attributions for bundled components live in [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

---

## Architecture & Product Inspirations

- **[Cordis](https://github.com/cordiverse/cordis)** — Scoped plugin lifecycle (`apply(ctx)` and reversible resource disposal) that inspired Tobi's Kernel Tier `PluginScope` (`contextlib.AsyncExitStack`).
- **[OpenAI Codex](https://github.com/openai/codex)** — Orthogonal 3-tier security model (`SandboxPolicy` × `ApprovalPolicy`), app-server architecture, and isolated worktree review workflows.
- **[Claude Code](https://docs.anthropic.com/en/docs/claude-code)** — Ergonomic CLI flags and slash-command conventions (`/compact`, `/btw`, `/plan`, `/rewind`, `/memory`, `/mcp`, and more).
- **[Google Antigravity](https://antigravity.google/)** — Interactive inline UI widgets, per-turn modified-files summary & diff review workbench, and split-pane appearance/theme gallery UX.
- **[MiniMax Code](https://github.com/MiniMax-AI/minimax-code)** — Layered concurrent Programmatic Tool Calling (PTC) design (control vs. data-plane split, serialized mutating child calls with approval-paused wall clocks, wide-inside / narrow-outside structured output compression, and reusable saved PTC scripts).
- **[OpenCode](https://github.com/anomalyco/opencode) & [models.dev](https://models.dev/)** — Open-source coding agent ecosystem and community model pricing & capability metadata.

---

## Open Protocols & Standards

- **[Model Context Protocol (MCP)](https://modelcontextprotocol.io/)** — Standardized integration for external tool and resource servers.
- **[Agent Plugins](https://agent-plugins.org/)** — Open portable plugin bundle specification (`plugin.json`, `mcp.json`, `hooks.json`).
- **[Agent Client Protocol (ACP)](https://agentclientprotocol.com/)** — Interoperability with external editors and ADEs via `tobi acp` (Zed, JetBrains, Neovim, and more).
- **[JSON-RPC 2.0](https://www.jsonrpc.org/specification)** — Bidirectional wire protocol foundation for `tobi-app-server` and `tobi-plugin-host`.

---

## Typography & Visual Assets

### Fonts *(SIL Open Font License 1.1, packaged via [Fontsource](https://fontsource.org/))*
- **[Inter](https://rsms.me/inter/)**
- **[Noto Sans SC](https://fonts.google.com/noto/specimen/Noto+Sans+SC)**
- **[JetBrains Mono](https://www.jetbrains.com/lp/mono/)**
- **[Geist Sans & Geist Mono](https://vercel.com/font)**
- **[IBM Plex Sans & IBM Plex Mono](https://github.com/IBM/plex)**

### Icons *(MIT License)*
- **[Kubai Icons](https://github.com/kubai087/kubai-icons)** (`kubai-icons` / `kubai-icons-react`) — Linear animated UI icons.
- **[LobeHub Icons](https://github.com/lobehub/lobe-icons)** (`@lobehub/icons-static-svg`) — Monochrome AI vendor and model brand marks.

---

## Core Open-Source Libraries & Tooling

### Python Microkernel & CLI
- **[Python](https://www.python.org/)** (`asyncio`, `sqlite3`)
- **[Pydantic](https://github.com/pydantic/pydantic)** — Typed schemas, protocol validation, and `tobi-plugin-sdk` contracts.
- **[Textual](https://github.com/Textualize/textual)** — Interactive `tobi` CLI TUI framework.
- **[psutil](https://github.com/giampaolo/psutil)** — Cross-platform process-tree inspection and cleanup.
- **[truststore](https://github.com/sethmlarson/truststore)** — Native OS TLS certificate trust integration.
- **[Ruff](https://github.com/astral-sh/ruff)** & **[pytest](https://github.com/pytest-dev/pytest)** — Fast Python linting, formatting, and testing.

### Tobi Desktop
- **[Electron](https://github.com/electron/electron)**, **[React](https://github.com/facebook/react)**, **[Vite](https://vite.dev/)**, **[TypeScript](https://www.typescriptlang.org/)**, and **[Tailwind CSS](https://tailwindcss.com/)** — Pure-RPC desktop client stack.
- **[xterm.js](https://github.com/xtermjs/xterm.js)** — Embedded terminal rendering (`@xterm/xterm`, `@xterm/addon-fit`).
- **[electron-builder](https://www.electron.build/)** — Cross-platform Desktop packaging.

### Optional OS Tooling & Sandboxing
- **[ripgrep](https://github.com/BurntSushi/ripgrep)** — Fast code search acceleration when available.
- **[Bubblewrap (`bwrap`)](https://github.com/containers/bubblewrap)** — Unprivileged Linux user-namespace sandboxing.
