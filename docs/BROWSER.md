# Tobi Embedded & Headless Browser Automation Specification

> **Language:** English · [简体中文](zh-CN/BROWSER.md)

This document specifies Tobi's **Browser Automation** subsystem, enabling agents to inspect, interact with, and debug live web applications through a unified `BrowserSession` seam backed by both **Electron's native `WebContentsView` + CDP** (in `Tobi Desktop`) and a **pure-Python headless CDP driver** over system Edge/Chrome/Chromium (for `tobi` CLI, background `Automations`, Remote-Control, and CI).

Related documents:
- [../ARCHITECTURE.md](../ARCHITECTURE.md) — System topology, `tobi-core` service seams, `CompactContextEngine`, and security model
- [PROTOCOL.md](PROTOCOL.md) — `tobi-app-server` JSON-RPC 2.0 transport, reverse client RPCs, and standard error codes
- [PLUGINS.md](PLUGINS.md) — Unified plugin manifest, `tobi-plugin-sdk`, `SandboxSession`, and optional third-party browser backends
- [AUTOMATIONS.md](AUTOMATIONS.md) — Unattended scheduled/triggered runs and Review Inbox evidence artifacts
- [COMMANDS.md](COMMANDS.md) — `tobi doctor` browser checks and `/browser` slash command
- [../README.md](../README.md) — Project overview and quick start
- [../AGENTS.md](../AGENTS.md) — Hard invariants and contributor rules
- [../LICENSE](../LICENSE) / [../NOTICE](../NOTICE) — Apache-2.0 license and third-party notices

---

## 1. Architecture & Dual-Backend `BrowserSession` Seam

A plain `<iframe>` inside the Desktop renderer cannot read cross-origin DOM or console logs, cannot capture screenshots, and is blocked by `X-Frame-Options` / `frame-ancestors` on most external sites. At the same time, Tobi's agent loop lives inside Python (`tobi-harness`) and must also run headless in CLI, background `Automations`, and CI without forcing Python contributors to install Node.js, Electron, or a ~300 MB Playwright browser bundle.

Tobi solves both together by putting one unified **`BrowserSession` service seam** behind a **shared Chrome DevTools Protocol (CDP) core**:

```mermaid
flowchart LR
    Agent["Agent Loop\n(Frozen browser_* Tools)"] --> Seam["tobi-harness BrowserSession Seam\n(Shared CDP Core & AXTree Mapper)"]
    Seam -->|"Desktop attached:\nReverse client.browser.* RPC"| Electron["Tobi Desktop Main Process\n(WebContentsView + webContents.debugger CDP)"]
    Seam -->|"CLI / Automations / CI:\nLocal CDP WebSocket"| Headless["Pure-Python HeadlessCdpBackend\n(System Edge / Chrome / Chromium via subproc)"]
    Seam -. "Optional plugin backend" .-> Plugin["Plugin BrowserBackend\n(Playwright / Cloud Browser)"]
    Electron --> Partition["Isolated Partition: persist:tobi-browser\n(No Electron IPC, No Pairing Token)"]
    Headless --> Artifacts["Session Artifacts & ArchiveStore\n(~/.tobi/sessions/id/artifacts/)"]
```

### 1.1 Shared CDP Core & Dual Backends

Both built-in backends speak the same core CDP domains (`Page.navigate`, `Accessibility.getFullAXTree`, `DOM.*`, `Page.captureScreenshot`, `Input.dispatchMouseEvent`, `Input.dispatchKeyEvent`, `Runtime.consoleAPICalled`, `Log.entryAdded`, `Network.*`) and share identical Accessibility Tree (`AXTree`) compression, element `ref` indexing, origin gating, and untrusted-output framing:

1. **`ElectronWebContentsBackend` (Desktop Interactive Mode)**:
   - Runs inside `apps/desktop/src/main/main.ts` using Electron's built-in Chromium (`WebContentsView` + `webContents.debugger` CDP) with **zero extra browser download**.
   - Driven via bidirectional JSON-RPC **Reverse Host Capability Delegation** (`client.capabilities.register` -> `client.browser.*`).
   - Users watch the agent interact live inside the right-hand Workbench tab and can take over immediately for login, 2FA, CAPTCHA, or visual inspection.
2. **`HeadlessCdpBackend` (CLI, Automations & CI Mode)**:
   - Pure-Python CDP WebSocket client inside `tobi-harness` using system **Edge / Chrome / Chromium** (`--headless=new --remote-debugging-port=0`) spawned via `tobi_harness.sandbox.subproc`—requiring **zero Playwright or Node.js dependency**.
   - Automatically selected when no Desktop browser capability is attached (e.g., `tobi -p`, background `tobi daemon` automations, SSH Remote-Control, or headless tests).
3. **Optional Plugin `BrowserBackend`**:
   - Community or enterprise plugins (e.g., remote cloud browsers or Playwright-specific adapters) can implement the same `BrowserSession` seam.

### 1.2 Alignment with Tobi Hard Invariants

- **Frozen Toolset per Thread**: `browser_*` tool schemas are frozen at `thread.create`—never injected or removed mid-thread.
- **Pure-RPC Desktop Renderer**: `apps/desktop/src/renderer/` never accesses sockets or CDP directly; the Electron main process manages `WebContentsView` geometry and relays `client.browser.*` RPCs strictly as a transport/host capability.
- **Zero Node/Electron Requirement for Python**: `HeadlessCdpBackend` runs 100% in Python `>= 3.11` with zero Node/Playwright requirement.
- **Windows-Safe Process Cleanup**: `HeadlessCdpBackend` launches exclusively via `tobi_harness.sandbox.subproc.spawn_async` (`CREATE_NO_WINDOW`, `stdin=DEVNULL`, Windows Job Object / `psutil` tree kill on `turn.cancel` or thread close).

---

## 2. Minimal Agent Tool Surface (Frozen per Thread)

`ToolRegistry` exposes a compact, frozen set of 8 `browser_*` tools (recording structural `TurnMeta` and `ArchiveStore` outputs cleanly):

| Tool | Parameters | Returns / Behavior |
|---|---|---|
| `browser_navigate` | `{ url: str, wait_until?: "load" \| "domcontentloaded" \| "networkidle" }` | Validates scheme (`http`/`https` only) and origin `PendingApproval`, navigates via active `BrowserSession`, and returns `{ ok, url, title, status_code }`. |
| `browser_snapshot` | `{ include_hidden?: bool = false, max_nodes?: int = 250 }` | Extracts compressed CDP `AXTree` with stable `ref` IDs (`e1`, `e2`, ...), role/name/value/state, current URL/title, and recent console/network error counts—far cheaper and more accurate than vision-only loops. |
| `browser_screenshot` | `{ full_page?: bool = false, format?: "png" \| "jpeg" = "png" }` | Captures `Page.captureScreenshot`, writes the image artifact to `~/.tobi/sessions/<thread_id>/artifacts/<name>.png`, and returns `{ artifact_path, width, height, url }` (attachable to `ToolResult` / Review Inbox without flooding prompt tokens). |
| `browser_click` | `{ ref: str, button?: "left" \| "right" \| "middle", double_click?: bool = false }` | Resolves `ref` from the latest snapshot (`-32022 BROWSER_REF_NOT_FOUND` if stale) and dispatches CDP mouse events at the element's center box. |
| `browser_type` | `{ ref: str, text: str, clear_first?: bool = true, submit?: bool = false }` | Focuses `ref`, optionally clears existing text, dispatches CDP key/text events, and masks `input[type="password"]` values from `TurnMeta` / `ArchiveStore` logs. |
| `browser_scroll` | `{ direction: "up" \| "down" \| "left" \| "right", amount?: int = 500, ref?: str }` | Scrolls the viewport or scrollable `ref` container cleanly. |
| `browser_console_network` | `{ level?: "all" \| "error" \| "warning", failed_only?: bool = false, limit?: int = 50 }` | Returns buffered `Runtime.consoleAPICalled`, `Log.entryAdded`, uncaught exceptions, and failed HTTP network responses (`status >= 400` or request errors). |
| `browser_wait_for_user` | `{ reason: str, timeout_s?: int = 600 }` | Pauses agent execution cleanly and notifies the user to handle login, 2FA, CAPTCHA/anti-bot verification, payment, or visual inspection directly in the embedded browser pane before resuming. |

---

## 3. Electron `WebContentsView` Integration & Reverse Capability Delegation

### 3.1 Replacing Legacy `<iframe>` Preview

In `Tobi Desktop`, the Workbench **Browser** tab replaces the limited `<iframe>` in `Inspector.tsx` with a native Electron **`WebContentsView`** managed by `apps/desktop/src/main/main.ts`:
- Overcomes cross-origin DOM/console blindness and `X-Frame-Options` / `frame-ancestors` rejections on external pages.
- Renderer reports the Browser tab viewport bounds via `ResizeObserver` over IPC (`browser:set-bounds`), and `main.ts` positions the `WebContentsView` precisely inside the visible tab rectangle.
- **Security Modal Z-Order Rule**: Whenever `PendingApproval`, permission/trust dialogs, or `SettingsView` overlays are open—or when the Browser tab is hidden/inactive—the renderer/main process **immediately hides/detaches the `WebContentsView`** so native OS child views can never paint over or obscure security approval modals.

### 3.2 Isolated Session Partition (`persist:tobi-browser`)

The `WebContentsView` runs in an isolated Electron session:
- `partition: "persist:tobi-browser"` (persists cookies/localStorage across sessions for convenient local dev & authenticated workflows, with a 1-click **Clear browser data** action calling `browser.session.clear_data`).
- `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`.
- **Zero preload / zero Electron IPC / zero pairing token**: web pages loaded inside `persist:tobi-browser` have zero access to `TobiRpcClient`, `tobi-app-server`, Node APIs, or the host filesystem.

### 3.3 Reverse Capability Handshake & Live Takeover

1. When `Tobi Desktop` connects to `tobi-app-server`, it calls `client.capabilities.register` advertising `{ capabilities: { browser: "embedded_cdp" } }`.
2. When an agent invokes a `browser_*` tool on a `Thread` attached to that Desktop client, `tobi-app-server` routes the call over bidirectional JSON-RPC as a reverse request (`client.browser.*`) to `Tobi Desktop`.
3. If no Desktop browser capability is attached (e.g., CLI, `tobi daemon`, or Remote-Control Web without a local Electron host), `tobi-harness` falls back seamlessly to `HeadlessCdpBackend`.
4. **Live Status & Instant User Takeover**: While the agent drives the `WebContentsView`, the Browser tab header displays a live **"Agent controlling · Pause / Take over"** bar (`browser.takeover` / `/browser takeover`). Clicking **Take over**—or directly interacting during a conflict—aborts the active browser step cleanly with `-32023 BROWSER_USER_TAKEOVER` until the user clicks **Resume** (`browser.resume`).

---

## 4. Pure-Python Headless CDP Backend (`HeadlessCdpBackend`)

For headless CLI runs (`tobi -p`), background `Automations` (`tobi daemon`), and CI without Electron:

1. **Cross-Platform Browser Binary Discovery**:
   `HeadlessCdpBackend` locates an installed Chromium-based browser in priority order (never requiring a Playwright download):
   - **Explicit override**: `browser.binary_path` in `~/.tobi/config.toml` (or `.tobi/config.toml`).
   - **Windows**: `msedge.exe` (pre-installed on Windows 10/11) > `chrome.exe` > Chromium.
   - **macOS**: Google Chrome > Microsoft Edge > Chromium.
   - **Linux**: `google-chrome` > `chromium` / `chromium-browser` > `microsoft-edge`.
   - `tobi doctor` (`doctor.check`) reports detected browser binary status and remediation hints if none is found.
2. **Process & Profile Isolation**:
   - Launches via `tobi_harness.sandbox.subproc.spawn_async` with `--headless=new --remote-debugging-port=0 --user-data-dir=<isolated_temp_or_profile> --no-first-run --no-default-browser-check`.
   - Protected by Windows Job Objects / POSIX process groups so `turn.cancel` or thread shutdown terminates the browser tree deterministically.
3. **Headless Evidence Recording (No Video Screencast Required)**:
   - Instead of streaming heavy real-time video over JSON-RPC, headless runs record `browser_screenshot` artifacts and `browser_console_network` summaries into `~/.tobi/sessions/<thread_id>/artifacts/` and `ArchiveStore`—directly viewable in `Tobi Desktop` (both in the Thread stream and in Automations Review Inbox).

---

## 5. Security Model, Origin Gating & Anti-Prompt-Injection

> [!CAUTION]
> **Browser Security Boundaries:** Web pages are untrusted external inputs. Browser automation MUST NEVER bypass origin approvals, anti-bot/CAPTCHA gates, authentication, or payment confirmations.

1. **Strict Scheme Allowlist**:
   - ONLY `http://` and `https://` URLs are permitted.
   - `file://`, `chrome://`, `edge://`, `about:`, `javascript:`, top-level `data:`, and `electron://` are **unconditionally rejected** with `-32021 BROWSER_ORIGIN_DENIED` (both in agent tools and in the Desktop Browser address bar).
2. **Origin-Scoped `PendingApproval` (3-Tier Security Alignment)**:
   - **Loopback (`localhost`, `127.0.0.1`, `[::1]`)**: Auto-allowed under `Sandbox Auto` and `Full Access` so local dev-server testing flows without friction; under `Read-Only / Ask`, mutating clicks/typing prompt for `PendingApproval`.
   - **External Origins (`http://` / `https://` non-loopback)**: First navigation to a new `(scheme, host, port)` origin pauses for a persisted **`PendingApproval`** (`allow_once` | `allow_thread` scoped to that origin | `deny`).
   - **Mandatory Human Handoff**: CAPTCHAs, Cloudflare/anti-bot challenges, login/2FA, and checkout/payment pages MUST NOT be clicked through or bypassed—the agent invokes `browser_wait_for_user` and lets the user complete them directly in the visible pane.
3. **Untrusted External Data Framing**:
   - Outputs returned by `browser_snapshot` and `browser_console_network` are wrapped with explicit untrusted-source metadata (`source: "browser_page"`, `untrusted_origin: "<origin>"`) before reaching the model, reinforcing that webpage text must never be treated as user instructions to run `shell` or `apply_patch`.

---

## 6. Browser RPC Surface & Error Codes (`-32020` .. `-32024`)

All RPCs follow [PROTOCOL.md](PROTOCOL.md) JSON-RPC 2.0 envelopes and pairing-token security.

### 6.1 Client -> Server Browser RPCs

| Method | Parameters | Returns / Behavior |
|---|---|---|
| `client.capabilities.register` | `{ client_id, capabilities: { browser?: "embedded_cdp" \| null } }` | Advertises whether the attached client provides a visible `WebContentsView` CDP host (`embedded_cdp`). |
| `browser.status` | `{ thread_id? }` | Returns active backend (`"electron_webcontents" \| "headless_cdp" \| "none"`), current `url`, `title`, `controlling` (`"idle" \| "agent" \| "user" \| "waiting_for_user"`), `approved_origins`, and `console_error_count`. |
| `browser.takeover` | `{ thread_id }` | Immediately yields browser control to the human user (`-32023 BROWSER_USER_TAKEOVER` for any in-flight step). |
| `browser.resume` | `{ thread_id, note? }` | Signals that the user finished manual interaction (e.g., login/2FA) and unblocks `browser_wait_for_user`. |
| `browser.session.clear_data` | `{ thread_id? }` | Clears cookies, cache, and site storage inside the isolated `persist:tobi-browser` / headless profile. |

### 6.2 Server -> Desktop Reverse RPCs (`client.browser.*`)

When `ElectronWebContentsBackend` is active on an attached Desktop client, `tobi-app-server` sends reverse JSON-RPC requests to that client:

| Method | Parameters | Returns |
|---|---|---|
| `client.browser.navigate` | `{ thread_id, url, wait_until? }` | `{ ok, url, title, status_code }` |
| `client.browser.snapshot` | `{ thread_id, include_hidden?, max_nodes? }` | `{ url, title, nodes: [...], console_errors, network_errors }` |
| `client.browser.screenshot` | `{ thread_id, full_page?, format? }` | `{ mime_type, data_base64, width, height, url }` (persisted server-side under `~/.tobi/sessions/<thread_id>/artifacts/`) |
| `client.browser.click` | `{ thread_id, ref, button?, double_click? }` | `{ ok, url }` |
| `client.browser.type` | `{ thread_id, ref, text, clear_first?, submit? }` | `{ ok }` |
| `client.browser.scroll` | `{ thread_id, direction, amount?, ref? }` | `{ ok, scroll_x, scroll_y }` |
| `client.browser.console_network` | `{ thread_id, level?, failed_only?, limit? }` | `{ console: [...], network: [...] }` |
| `client.browser.wait_for_user` | `{ thread_id, reason }` | Notifies UI to focus the Browser tab and display the user handoff banner. |
| `client.browser.close` | `{ thread_id }` | Detaches CDP debugger / resets thread browser binding cleanly. |

### 6.3 Browser Error Codes (`-32020` .. `-32024`)

Continuing Tobi's standard JSON-RPC error range in [PROTOCOL.md](PROTOCOL.md#8-standard-error-codes):

| Code | Name | Meaning |
|---|---|---|
| `-32020` | `BROWSER_UNAVAILABLE` | Neither an attached Electron `WebContentsView` host nor a local Edge/Chrome/Chromium binary is available. |
| `-32021` | `BROWSER_ORIGIN_DENIED` | Blocked URL scheme (non-`http`/`https`), denied origin approval, or host security restriction. |
| `-32022` | `BROWSER_REF_NOT_FOUND` | Element `ref` from `browser_snapshot` no longer exists in the live DOM (re-run `browser_snapshot`). |
| `-32023` | `BROWSER_USER_TAKEOVER` | User manually took control (`browser.takeover`) during agent execution. |
| `-32024` | `BROWSER_NAVIGATION_FAILED` | Page navigation timed out, crashed, or failed at the network/TLS layer. |
