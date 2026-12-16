# Tobi Native C++20 TUI (`tobi-official/tui-native-cpp`)

Zero-external-dependency C++20 native TUI frontend speaking `tobi-app-server` JSON-RPC 2.0 over WebSocket (shared local server for live TUI/Desktop sync) and `stdio` (isolated/fallback).

## Features

- **Zero runtime dependencies**: Standard C++20 + OS APIs (`Win32` on Windows, `termios`/`POSIX` on Linux/macOS), statically linked on Windows (`-static -static-libgcc -static-libstdc++` for MinGW or `/MT` for MSVC).
- **Sub-10ms cold start**: Launches directly from `tobi --tui-frontend native` without importing Python/Textual/Rich into the UI process.
- **Shared-server WebSocket + `stdio` dual transport**: Built-in RFC 6455 loopback WebSocket client auto-discovers `~/.tobi/run/server.json` (and launches a shared `tobi-app-server` on demand) so sessions, messages, and approvals mirror live across C++ TUI, Python TUI, and Tobi Desktop; falls back cleanly to a private `stdio` child server (or when `--stdio` / `--isolated` / `--server-cmd` is used).
- **Fullscreen & Inline modes**:
  - `fullscreen`: Alternate-screen VT100 interface with status header (model, thread, sandbox, KV hit rate, honest USD cost reporting), TrueColor Markdown (GFM box-drawn tables, inline formatting, syntax-highlighted code blocks), scrollable transcript viewport with mouse scrollbar hover/drag, viewport text selection & clipboard copy, and composer prompt.
  - `inline`: Clean streaming output that works identically in interactive terminals and non-TTY pipes/CI.
- **Full `tobi-app-server` protocol support**: `thread.create`, `thread.list`, `thread.attach` (with `since_seq` replay), `turn.start`, `turn.cancel`, `command.list`, `command.execute`, live `item.delta` / `item.completed` / `telemetry` / `folded_segment` events, and `approval.requested` -> `approval.resolve`.

## Build

Using the zero-dependency Python build helper:

```bash
python plugins/tui-native-cpp/build.py
```

Select a specific compiler backend if desired:

```bash
python plugins/tui-native-cpp/build.py --compiler g++
python plugins/tui-native-cpp/build.py --compiler msvc
python plugins/tui-native-cpp/build.py --compiler clang++
```

Or with CMake:

```bash
cmake -S plugins/tui-native-cpp -B plugins/tui-native-cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build plugins/tui-native-cpp/build --config Release
```

## Usage

```bash
# Discover via Tobi CLI
tobi tui list
tobi tui probe native-cpp

# Launch Tobi with the native C++ TUI (attaches to shared local WebSocket server by default)
tobi --tui-frontend native-cpp
tobi --tui-frontend native
tobi --tui-frontend native --isolated   # Force isolated private stdio session

# Direct standalone invocation
plugins/tui-native-cpp/bin/tobi-tui-native --version
plugins/tui-native-cpp/bin/tobi-tui-native --probe
plugins/tui-native-cpp/bin/tobi-tui-native --workspace . --mode inline --prompt "hello"
plugins/tui-native-cpp/bin/tobi-tui-native --workspace . --stdio
plugins/tui-native-cpp/bin/tobi-tui-native --workspace . --ws-url ws://127.0.0.1:8765/ws --ws-token <token>
```
