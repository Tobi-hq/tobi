# `@tobi-hq/desktop` — Tobi Desktop

**Tobi Desktop** is the official Electron + React + Vite + Tailwind client for
[`tobi-app-server`](../../docs/PROTOCOL.md). The black-eared kite mascot.

> **Read this first — the Pure-RPC Desktop invariant** (AGENTS.md #3,
> ARCHITECTURE.md §1, PROTOCOL.md §6):
>
> `apps/desktop` is a **pure JSON-RPC 2.0 client**. It **never** reads workspace
> files, runs `git`, reads diffs, or reads `~/.tobi/sessions/<id>/steps/` via
> Node `fs`, `child_process`, or Electron file APIs. Every file tree, file read,
> diff, archived-step expansion, approval, and rollback flows through
> `tobi-app-server` RPCs (`fs.list`, `fs.read`, `git.status`, `git.diff`,
> `archive.get`, `turn.rollback`, `thread.*`, `turn.*`, `context.*`,
> `approval.resolve`, `command.list`/`command.execute`). This guarantees local
> Desktop sessions and Remote-Control / Web clients behave identically.

This is enforced two ways:

1. **Architecturally** — the renderer runs with `contextIsolation: true` and
   `nodeIntegration: false`; it can only reach the narrow typed `window.tobi`
   bridge exposed by the preload. There is simply no `fs`/`child_process`
   primitive reachable from renderer code.
2. **Automatically** — `scripts/check-invariant.mjs` greps the renderer source
   (everything under `src/` except the Electron `src/main` + `src/preload` Node
   context) for forbidden imports and fails loudly.

## Layout

```
apps/desktop/
├── index.html                 # CSP connect-src 'none' — renderer never sockets
├── package.json               # @tobi-hq/desktop
├── vite.config.ts             # Vite renderer build
├── tailwind.config.js         # Harness Client design-system tokens (light/dark via CSS vars)
├── postcss.config.js
├── tsconfig.json              # renderer (DOM) typecheck
├── tsconfig.node.json         # electron main/preload + rpc (Node) build
├── scripts/
│   ├── dev.mjs                # one-command dev loop (tsc --watch + vite + electron)
│   ├── start.mjs              # electron launcher (sanitises ELECTRON_RUN_AS_NODE)
│   ├── check-invariant.mjs    # dependency-free Pure-RPC guard (grep)
│   └── check-schema.mjs       # dependency-free thread.event schema check
└── src/
    ├── rpc/
    │   ├── protocol.ts        # TS types mirroring docs/PROTOCOL.md exactly
    │   ├── parse.mjs          # dependency-free, pure schema parser (runtime)
    │   ├── parse.d.mts        # types for parse.mjs
    │   ├── client.ts          # typed TobiRpcClient (call/attach/event stream)
    │   ├── ipc-channels.ts    # shared IPC channel constants (RPC + window chrome)
    │   └── index.ts           # barrel
    ├── main/main.ts           # Electron main: shared HTTP+WS attach / stdio fallback + frameless window
    ├── main/ws-client.ts      # Loopback WebSocket transport client
    ├── preload/preload.mts    # typed window.tobi bridge (contextBridge)
    └── renderer/
        ├── main.tsx           # React entry
        ├── styles.css         # design tokens, bundled fonts/icons, Tailwind layers
        ├── state/stream.ts    # thread.event -> ordered stream reducer
        └── components/
            ├── App.tsx            # shell: connect, thread attach, view routing
            ├── ui.tsx             # design-system primitives (Button/Switch/Modal/…)
            ├── LeftRail.tsx       # 216px navigation rail
            ├── ThreadView.tsx     # centre pane: header + stream + composer
            ├── Composer.tsx       # prompt input, exec env + security tier popover
            ├── NewConversationView.tsx
            ├── Inspector.tsx      # Diff / Terminal / Preview + turn.rollback
            ├── StreamView.tsx     # assistant / tool summary / folded / telemetry / error
            ├── FoldedChip.tsx     # "[Folded: goal · N steps]" + archive.get expand
            ├── ApprovalModal.tsx  # allow_once / allow_thread / deny
            ├── TelemetryDrawer.tsx# kv hit, tokens, null-safe USD, TTL, cliff
            ├── CommandPalette.tsx # command.list + client-local commands
            ├── settings/          # SettingsView + declarative settings model
            ├── plugins/           # marketplace / installed / detail / install flow
            ├── automations/       # schedule / new-automation modal / run inspector
            └── onboarding/        # 4-step first-run flow
```

## Transport model

```
React renderer  ──window.tobi.call(method, params)──▶  preload (contextBridge)
                                                          │ ipcRenderer.invoke
                                                          ▼
Electron main  ── ipcMain.handle(RPC_CALL) ──▶ AppServerTransport (HTTP+WS default / stdio fallback)
                                                   │ WebSocket (/ws, ~/.tobi/run/server.json)
                                                   │   or newline-delimited stdio JSONL
                                                   ▼
                                            tobi-app-server
```

- **Main** (`src/main/main.ts` + `src/main/ws-client.ts`) is *only* a transport multiplexer. By default it probes `~/.tobi/run/server.json` (`GET /health`)—launching a shared background `tobi-app-server` on `127.0.0.1` if none is running—and attaches over **HTTP + WebSocket** so `Tobi Desktop` and interactive `tobi` TUI clients mirror live streams and approvals. When shared server discovery is unavailable (or when a managed `--stdio` command is explicitly requested), it falls back cleanly to spawning `tobi-app-server --stdio`. It contains **zero** workspace / git / archive logic, and also owns the frameless window chrome (minimize / maximize / close IPC).
- **Preload** exposes the typed `TobiBridge`: `call`, `onNotification`,
  `getStatus`, `connect`, `disconnect`.
- **Renderer** uses `TobiRpcClient`, which:
  - sends typed `call<M>(method, params)` (JSON-RPC errors become `TobiRpcError`),
  - `attachThread(thread_id, since_seq)` for **lossless replay + live handoff**
    (PROTOCOL.md §3.3), and
  - de-duplicates / orders `thread.event` by per-thread `seq_id`.

## Feature coverage

| Feature | Source of truth |
|---|---|
| Thread/Turn/Item stream (`assistant_message`, `tool_call`, `folded_segment`, `telemetry`, `approval_request`, `error`) | `thread.event` notifications |
| `seq_id` replay | `thread.attach { since_seq }` |
| Progressive context compaction disclosure (compact chip → expand) | `folded_segment` + `archive.get` |
| Approvals (broadcast-safe, first-writer-wins server-side) | `PendingApproval` + `approval.resolve` |
| Telemetry drawer (kv hit, tokens, **null-safe USD**, TTL countdown, long-context cliff) | `TelemetryItem` |
| File tree / viewer / diff / rewind | `fs.list` / `fs.read` / `git.diff` / `turn.rollback` |
| Command palette | `command.list` + client-local `/help /copy /theme /vim /exit` |
| Pin / fold context | `context.pin` / `context.fold` |

### Honest cost / telemetry

`TelemetryItem.cost.pricing_source` is rendered verbatim. When it is
`estimated_ratio` (or any USD field is `null`), the drawer shows **`n/a`** rather
than a fabricated dollar amount — see `formatUsd` in `src/rpc/parse.mjs`
(PROTOCOL.md §5.2, AGENTS.md #10).

### Client-local command boundary

Only pure UI actions run client-side (`CommandPalette.tsx`,
`CLIENT_LOCAL_COMMANDS`): `/help`, `/copy`, `/theme`, `/vim`, `/exit`. **Every
other** `/command` dispatches to `tobi-app-server` via `command.execute` (or a
dedicated typed RPC), matching COMMANDS.md §1.2.

## Develop / build

```bash
# install
npm install

# dev — ONE command: tsc --watch (main/preload) + vite (renderer) + electron
npm run dev

# the individual pieces, if you need them separately
npm run dev:renderer                      # vite only
npm run dev:main                          # tsc --watch only
TOBI_DESKTOP_DEV_URL=http://127.0.0.1:5273 node scripts/start.mjs

# production build (tsc for main/preload + vite for renderer), then run it
npm run build
npm start
```

`npm run dev` waits until Vite is actually serving, then launches Electron with
`TOBI_DESKTOP_DEV_URL` set to the port Vite *chose* (it picks another port when
5273 is taken), and stops everything when the app window closes. Editing
`src/main/**` or `src/preload/**` recompiles automatically; renderer edits hot
reload. `npm start` runs the built app from `dist/`.

> **Gotcha — `ELECTRON_RUN_AS_NODE`:** if your terminal was spawned by an
> Electron-based host (some IDEs, agent runtimes, CI images), that variable may
> be exported, which makes the Electron binary behave like plain Node and crash
> with `Cannot read properties of undefined (reading 'exports')`. `scripts/dev.mjs`
> and `scripts/start.mjs` strip it; if you invoke `electron .` by hand, unset it
> first.

By default, the main process probes `~/.tobi/run/server.json` (`GET /health`) and attaches to the shared local `tobi-app-server` over loopback **HTTP + WebSocket** (launching a background `127.0.0.1` server automatically via `tobi-app-server` / `pythonw.exe` if none is running). When attaching to a remote or custom HTTP+WS server explicitly, pass `connect({ endpoint, pairingToken })`; when falling back to a private subprocess, it spawns `tobi-app-server --stdio` (configurable via `TOBI_APP_SERVER_BIN` or `connect({ command })`, PROTOCOL.md §2.1).

## Verification (dependency-free — no `npm install` needed)

These plain `node` scripts validate the two hard requirements of this package:

```bash
node scripts/check-invariant.mjs   # Pure-RPC guard: no fs/child_process in renderer
node scripts/check-schema.mjs      # parses sample thread.event JSON via the real parser
# or both:
npm run verify
```

- `check-invariant.mjs` scans `src/{rpc,renderer,shared}` (the renderer +
  shared code) for `node:fs`, `fs`, `node:child_process`, `child_process`,
  `execSync`, `spawnSync`, and direct `electron` imports (comments are stripped
  first, so prose that merely *mentions* `node:fs` is not a false positive). It
  fails loudly on any hit. The Electron `src/main` + `src/preload` Node context
  is intentionally out of scope — that is where the app-server child is spawned
  and IPC is wired, and it contains no workspace-read logic.
- `check-schema.mjs` imports the **same** `src/rpc/parse.mjs` parser the
  renderer uses and drives representative `thread.event` payloads (item.delta,
  folded_segment, telemetry null-USD, PendingApproval, formatUsd, malformed
  rejection) through it — proving schema handling without the TS toolchain.

> **Note on `npm build`:** in an offline / registry-restricted environment,
> `npm install` and therefore `npm run build` (`tsc` + `vite`) cannot be run.
> The source is written to be correct and buildable, and the dependency-free
> `scripts/*.mjs` verification above is what was actually executed and passes.

## License

Apache-2.0 — see the repository root `LICENSE` / `NOTICE`.
