# Track A: New to Coding Agent Harnesses? Start Here

> **Who this is for:** You've used web AI chat (ChatGPT / Claude / DeepSeek) or inline IDE autocomplete, and this is your **first time** using a **Coding Agent Harness**—an AI workbench that reads files, edits code, and runs tests directly inside your project.  
> **Reading time:** ~5 minutes. No commands to memorize and no config files to edit by hand.  
> **Already using Claude Code / Codex / OpenCode?** Jump to the **[Fast Migration Guide →](migrating.md)**.

---

## 1. In 30 Seconds: What Is a "Coding Agent Harness"?

If you're wondering how this differs from a web chat window:

| Dimension | Web AI Chat | IDE Autocomplete | Coding Agent Harness (like Tobi) |
|---|---|---|---|
| **Reading code** | You copy-paste snippets manually | Only sees lines near your cursor | **Searches your repository, reads files, and traces call chains on its own** |
| **Editing code** | Gives you a block to paste back | Completes a few lines on `Tab` | **Applies patches directly and shows line-by-line diffs for review** |
| **Verifying changes** | You run tests and paste errors back | Doesn't run checks | **Runs builds/tests itself, reads failures, and iterates until green** |
| **Safety guardrails** | No local machine access | Minimal scope | **Tiered sandbox policies, approval prompts for risky actions, and per-turn Git checkpoints** |

In short: **a "harness" wraps a capable LLM in real tools and strict guardrails**—letting it inspect, edit, and verify your actual repository while keeping destructive actions and secrets under lock and key.

---

## 2. Two Faces of Tobi

Day to day, you'll primarily use **Tobi Desktop**, and occasionally **`tobi` CLI** in the terminal:

- **Tobi Desktop *(recommended for beginners)***: A dedicated desktop coding workbench. Diff review, file browser, integrated terminal, permissions, model presets, and cost telemetry are all point-and-click—**no config files required**.
- **`tobi` CLI / TUI**: The terminal counterpart for command-line lovers, SSH workflows, and CI scripts.

You don't have to pick just one: both talk to the same local engine (`tobi-app-server`), so you can start a task in the terminal and continue watching or approving it in Tobi Desktop.

---

## 3. 5-Minute Walkthrough: Run Your First Task

### Step 1: Install and Launch Tobi

#### Recommended: Download the Tobi Desktop Release Package

Grab the pre-built desktop package for your OS from [**GitHub Releases**](https://github.com/Tobi-hq/tobi/releases). `Tobi Desktop` bundles the `tobi-app-server` runtime and requires **no separate Python or Node.js installation**:

- **Windows (`x64`)**: Run `*-win-x64-setup.exe` (or extract `*-win-x64-portable.zip`).
- **macOS (`arm64` Apple Silicon)**: Open `*-mac-arm64.dmg` and drag **Tobi Desktop** into **Applications**. For unsigned Nightly builds, run `xattr -cr "/Applications/Tobi Desktop.app"` in Terminal if Gatekeeper warns on first launch.
- **Linux (`x64`)**: Choose `*-linux-x86_64.AppImage` (`chmod +x`), `*-linux-amd64.deb`, or `*-linux-x64.tar.gz`.

> [!TIP]
> Want the `tobi` command in your terminal as well? **Windows**: check **Add `tobi` CLI to PATH** during the Setup wizard. **macOS / Linux**: open **Settings → Shell → Install `tobi` to PATH** inside Tobi Desktop—no separate Python environment needed.

#### Developer Option: Run from Source

If you're developing locally from the repository (**Python >= 3.11** and **Node.js >= 20** for Desktop):

```bash
# 1. Install desktop dependencies (first time only)
cd apps/desktop
npm install

# 2. Launch Tobi Desktop in dev mode (automatically starts local tobi-app-server)
npm run dev
```

To try **`tobi` CLI** from source without Node.js:

```bash
# Run from the repository root (Linux / macOS / Git Bash)
export PYTHONPATH="packages/tobi-core/src:packages/tobi-harness/src:packages/tobi-cli/src:packages/tobi-plugin-sdk/src"

# On Windows PowerShell (7.3+), separate entries with semicolons (;):
# $env:PYTHONPATH = "packages/tobi-core/src;packages/tobi-harness/src;packages/tobi-cli/src;packages/tobi-plugin-sdk/src"

# Run environment diagnostics, then start interactive TUI
python -m tobi_cli doctor
python -m tobi_cli
```

> [!NOTE]
> **You can explore the harness even before adding an API key.**  
> In local development/testing without an LLM key, `tobi-app-server` uses a built-in deterministic fallback runner so you can exercise the UI, tool lifecycle, and review workflow; plug in your real model key whenever you're ready to code.

### Step 2: Complete the 4-Step First-Run Onboarding

When **Tobi Desktop** opens for the first time, a short 4-step wizard walks you through setup:

1. **Welcome & Theme**: Pick Light, Dark, or System appearance.
2. **Connect a Model Provider**: Select or add a provider, enter your API key, and test the connection.
   - **Credential Safety**: API keys are stored via your OS credential vault first (Windows **DPAPI**, macOS **Keychain**, Linux **Secret Service**, falling back to `0600` local files)—never mixed as plaintext into normal settings.
3. **Workspace & Plugins**: Choose your default execution mode and approval policy (we recommend **Sandbox Auto** or **Read-Only / Ask** to start) and toggle initial built-in tools.
4. **Open Your First Project**: Click **Open Local Folder**, select a repository, and launch Tobi.

### Step 3: Send Your First Two Prompts

Start with a calm two-step habit—**read first, edit second**:

1. **Read-only exploration (build confidence):**
   > Read through the main directory layout of this repository, explain where the entrypoints live and what each core module is responsible for, and don't modify any files yet.
2. **Small edit + verification:**
   > Add edge-case handling to a helper function, run the relevant tests to confirm everything passes, and tell me which files changed.

Watch the center stream as Tobi reads files, reasons, and calls tools. Any high-risk command pauses with a clear approval prompt before running.

---

## 4. 3-Minute UI Tour: Inside Tobi Desktop

Once a project thread is open, the workspace splits cleanly into **Left**, **Center**, and **Right** panes plus the top telemetry bar:

```text
+--------------------+----------------------------------+---------------------------+
| Left Rail (Ctrl+B) | Top: Thread Title · Telemetry HUD| Right Inspector (Ctrl+J)  |
+--------------------+----------------------------------+---------------------------+
| + New Thread       | Conversation Stream (StreamView) | [Review Diff] [Files] +   |
|                    |  - Assistant thinking & replies  |                           |
| Project A          |  - Tool cards (ok / failed /     |  Line-by-line diffs or    |
|   · Fix login bug  |    cancelled)                    |  one-click Rollback; also |
|   · Add unit tests |  - Live streaming shell output   |  Terminal, Browser, /btw  |
|                    |  - Folded chips (click to expand)|                           |
|                    +----------------------------------+                           |
| Automations /      | Composer                         |                           |
| Plugins / Settings |  @ mention  / slash commands     |                           |
+--------------------+----------------------------------+---------------------------+
```

- **Left Rail (`Ctrl+B`)**: Conversations grouped by project (pin, rename, fork, or archive), plus bottom shortcuts to **Automations**, **Plugins**, and **Settings (`Ctrl+,`)**.
- **Center Stream & Composer**:
  - **Honest Tool States**: Every tool call clearly reports **Completed**, **Cancelled** (amber), or **Failed** (red), while `shell` commands stream incremental output live.
  - **Composer**: Type **`/`** for slash commands, **`@`** to attach files, folders, rules, or past threads, and use the right pills to pick **Model**, **Effort**, **Plan Mode**, and **Security Tier**.
- **Right Inspector (`Ctrl+J`)**: Multi-tab workbench (open more via `+`):
  - **Review**: Red/green line-level diffs plus one-click **Rollback**.
  - **Files**: Browse the repository tree and read files.
  - **Terminal**: Interactive workspace terminal.
  - **Browser**: Origin-scoped isolated web preview/automation tab.
  - **Side Question**: Run `/btw` questions without cluttering the main thread.
  - **Tasks**, **Swarm & Subagents**, and **Plugins**.
- **Telemetry Drawer**: Click the top token/cost pill to inspect context budget usage, KV-cache hit rate, real cost breakdown, and **Export Diagnostics Trace (`JSON` / `Markdown`)**.

---

## 5. Three Safety Guardrails So You Can Experiment Safely

Nobody wants an AI accidentally wrecking a working tree or leaking secrets. Tobi protects your workspace with three layered guardrails:

### ① 3 Security Tiers (Switchable Anytime Below the Composer)

| Security tier | Meaning & best use case |
|---|---|
| **Read-Only / Ask** | Most conservative. Reads freely, but prompts for approval before every file write or command. Ideal when inspecting an unfamiliar or critical repo. |
| **Sandbox Auto** *(recommended daily default)* | Autonomous edits and tests inside the workspace root; prompts before out-of-workspace writes, network access, or risky commands. |
| **Full Access** | Unrestricted host execution without prompts. Intended for isolated containers/CI or expert opt-in. |

> [!IMPORTANT]
> **Honest Sandbox Status Indicators**  
> Tobi displays the **actual enforcement level** of your environment rather than faking a green shield:  
> - When Docker container sandboxing (or full native OS enforcement) is active, you'll see **OS-Enforced Sandbox** (green).  
> - On plain Windows without containers, Tobi honestly displays **Process Controls + Approval Gate** (amber) so you always know what is enforced by the OS vs. by approval prompts.

### ② Explicit Approval Prompts (`PendingApproval`)

Sensitive actions pause and display the exact command or target path with **Allow Once**, **Allow for Thread**, or **Deny** options.

### ③ One-Click Turn Rollback (`/rewind`)

Before every mutating turn, Tobi captures a lightweight Git Turn Checkpoint (`refs/tobi/checkpoints/...`).  
If an edit goes sideways, type `/rewind` or click **Rollback** (`turn.rollback`) in the **Review** tab to deterministically restore the workspace to how it looked before that turn.

---

## 6. Five Practical Tips for Better Results

1. **Put "Goal + Constraints + Verification" in one prompt**

   | Vague prompt | Clear, actionable prompt |
   |---|---|
   | "Fix this login bug" | "Session state drops after a page refresh. Inspect the `auth` code to find why, fix it, and run existing tests to verify." |
   | "Optimize this page" | "Scrolling lags with large lists. Optimize rendering without changing layout or animations, and tell me which files changed." |

2. **Toggle Plan Mode (`/plan`) before big refactors**  
   Have Tobi analyze the codebase read-only and present a step-by-step plan for approval before touching files.
3. **Mention exact files with `@`**  
   Already know where the bug lives? Type `@` to attach the file or folder directly so the model skips blind searching and saves tokens.
4. **Got a quick side question? Use `/btw <question>`**  
   Ask tangent questions without polluting your main conversation ledger—`/btw` reuses your already-warm context prefix read-only.
5. **Long conversation? Use `/compact`, `/pin`, and `/archive`**  
   Tobi automatically compacts older turns cleanly (or run `/compact [focus]`). Use `/pin` to protect key decisions; raw tool logs are always preserved in `ArchiveStore` and expandable from `[Folded: ...]` chips anytime.

---

## 7. FAQ

<details>
<summary><strong>1. Do I ever need to hand-edit <code>config.toml</code>?</strong></summary>

**No.** Press `Ctrl+,` to open **Settings** in Tobi Desktop—every major section (`[permissions]`, `[sandbox.docker]`, `[providers.*]`, `[agent]`, `[compaction]`, `[shell]`, `[tools]`, `[retry]`, `[pricing]`, `[trace]`) has dedicated GUI controls.

</details>

<details>
<summary><strong>2. I'm on Windows—how does Tobi avoid shell encoding and quoting bugs?</strong></summary>

Open **Settings → Advanced → Run Doctor Check** (or run `tobi doctor`) to inspect Python, Git, Ripgrep, shells, and sandboxing in one pass.  
On Windows, Tobi prioritizes **Git Bash > PowerShell 7.3+ (`pwsh`) > WSL2** and explicitly blacklists legacy `powershell.exe` (5.1) and `cmd.exe`.

</details>

<details>
<summary><strong>3. Why does cost show <code>n/a</code> for some models?</strong></summary>

**That's intentional ("Honest Cost Reporting").** For custom, local, or unlisted models where Tobi falls back to `estimated_ratio` rather than verified pricing data, it sets USD fields to `null` (`n/a` in UI) instead of fabricating dollar amounts, while still showing accurate token counts and cache hit rates.

</details>

<details>
<summary><strong>4. Something behaved unexpectedly—how do I export logs safely?</strong></summary>

Click the top telemetry bar to open the **Telemetry Drawer**, then click **Export Diagnostics Trace** (`JSON` or `Markdown`). API keys and sensitive environment variables are automatically redacted.

</details>

---

**Next steps:**
- Bookmark the **[One-Page Cheatsheet (Shortcuts / Commands / Settings / CLI) →](cheatsheet.md)**
- Ready for worktrees, headless CI, sandboxing internals, and plugins? Continue to **[Track B: Fast Migration Guide →](migrating.md)**.
