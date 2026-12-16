# Tobi User Guide

> **Language:** English · [简体中文](../zh-CN/guide/index.md) · For developers and newcomers using **Tobi Desktop** and the **`tobi` CLI** every day  
> **Building plugins or integrating protocols?** See the [Plugin Developer Guide](../plugins/index.md), [CLI & Slash Commands Reference](../COMMANDS.md), [Automations Spec](../AUTOMATIONS.md), and [Architecture](../../ARCHITECTURE.md)

**Tobi** (*Black-eared Kite* / 黑耳鸢 / 鳶, *Milvus migrans lineatus*) is an open-source, model-agnostic **Coding Agent Harness & Workbench**. It brings AI conversation, code reading/patching, command execution, diff review, OS sandboxing, and reversible context management together around one local microkernel. You can work visually in **Tobi Desktop**, drive everything from your terminal with **`tobi` CLI**, or plug external IDEs (Zed, JetBrains, Neovim) straight in over `tobi acp`.

Whichever background you're coming from, pick the track that fits you best and get up and running in **5 minutes**.

---

## 30-Second Routing: Which Track Fits You?

| Your background | Recommended guide | What you'll learn |
|---|---|---|
| **New to coding agent harnesses**<br>Used web chat (ChatGPT / Claude web) or inline editor autocomplete, never used a terminal or desktop coding agent | **[Track A: Beginners Guide (Zero Prerequisites) →](beginners.md)** | What a harness is in 30s, installing Desktop, the 4-step Onboarding wizard, 3-pane UI tour, 3 safety guardrails, one-click rollback, and starter tips |
| **Already used coding agent harnesses**<br>Experienced with Claude Code, Codex CLI/Desktop, OpenCode, or Cursor / Windsurf Agent | **[Track B: Fast Migration Guide →](migrating.md)** | 1-minute concept mapping, Tobi's KV-prefix freezing & reversible archive engine, honest sandbox/cost telemetry, GUI-complete Settings without editing TOML, ACP, and Worktree workflows |
| **Already using Tobi and need a quick lookup** | **[One-Page Cheatsheet →](cheatsheet.md)** | Desktop shortcuts, high-frequency slash commands, Settings 12-category map, and `tobi` CLI flags |

---

## Pick Your Entrypoint

Tobi Desktop, the terminal CLI/TUI, and external IDE integrations share the exact same local backend engine (`tobi-app-server`)—so sessions, slash commands, and security rules stay 100% consistent.

| Entrypoint | Best for | Key strengths |
|---|---|---|
| **Tobi Desktop** *(recommended daily driver)* | Most developers & beginners | Three-pane workbench (threads rail / live stream / Review · Files · Terminal · Browser inspector), visual Settings with zero manual `config.toml` editing |
| **`tobi` CLI / TUI** | Terminal power users, SSH remote dev, CI pipelines | Fullscreen or inline TUI, headless `tobi -p`, live `tobi attach` multi-client sync, and `tobi daemon` background service |
| **`tobi acp`** *(external editors)* | Zed / JetBrains / Neovim users | Bridges external ADEs over standard Agent Client Protocol into the same context & sandbox kernel |

> [!TIP]
> **Desktop and CLI work side by side.**  
> By default, Tobi Desktop and interactive `tobi` terminals automatically attach to the shared local `tobi-app-server`. Start a run in your terminal, open Tobi Desktop, and watch the exact same stream and approval prompts live—whichever client resolves an approval first takes effect immediately.

---

## Further Reading

- **Build Plugins & Extend Tobi:** [Plugin Developer Guide](../plugins/index.md) · [Plugin API Reference](../plugins/reference.md)
- **Full Technical Specs:** [CLI & Commands (`COMMANDS.md`)](../COMMANDS.md) · [Wire Protocol (`PROTOCOL.md`)](../PROTOCOL.md) · [Automations & Daemon (`AUTOMATIONS.md`)](../AUTOMATIONS.md) · [Browser Security (`BROWSER.md`)](../BROWSER.md)
- **Project Overview & Design:** [README](../../README.md) · [Architecture](../../ARCHITECTURE.md)
