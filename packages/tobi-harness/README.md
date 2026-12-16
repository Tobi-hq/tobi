# tobi-harness

Python `asyncio` microkernel and `tobi-app-server` for Tobi (`packages/tobi-harness`).

Builds against `tobi-core` service seams. Runtime uses **stdlib + pydantic**;
`websockets` and `psutil` are optional (graceful `ImportError` fallbacks). A
pure-stdlib RFC 6455 WebSocket text-frame handler powers the HTTP+WS transport,
so the server works without third-party network packages.

## Layout

```
src/tobi_harness/
  kernel.py              ServerKernel (thread/turn lifecycle, seq events, turn loop)
  hooks.py               HookRegistry / HookWaterfall (tools/pre-execute, llm/*)
  errors.py              JSON-RPC error codes -32001..-32008
  paths.py               ~/.tobi locations (TOBI_HOME overridable)
  doctor.py              run_doctor() cross-platform diagnostics
  plugins/scope.py       PluginScope (AsyncExitStack) + PluginContext
  tools/core.py          pure-Python read_file/apply_patch/grep/glob/archive
  tools/registry.py      ToolRegistry (frozen schema + sha256 canonical-JSON digest)
  stores/session_store.py SQLite WAL, gapless seq_id, PendingApproval CAS
  stores/archive_store.py steps/step_<N>.txt
  sandbox/               shell resolver, process-tree cleanup, SandboxLauncher
  transport/             jsonrpc envelopes, stdio JSONL, HTTP+WS + websocket codec
  app_server/            Router, RPC methods, commands, __main__ (tobi-app-server)
```

## Public API (for `tobi-cli` / `tobi acp`)

```python
from tobi_harness.kernel import ServerKernel

kernel = ServerKernel(
    workspace_root="<default ws>",       # optional
    store=None,                          # SessionStore (~/.tobi/state.sqlite)
    archive=None,                        # ArchiveStore
    agent_runner=None,                   # optional async callable producing a turn
    extra_tools=None,                    # list[ToolSpec] frozen into every thread
)

# Drive RPCs in-process (no sockets):
result = await kernel.handle_rpc(method: str, params: dict) -> Any

# Full JSON-RPC envelope (returns a response envelope; handles errors):
resp = await kernel.handle_envelope(env: dict) -> dict | None

# Live event subscription (fan-out after seq_id is persisted):
unsub = kernel.subscribe(thread_id: str, callback: (envelope: dict) -> None)

# stdin/stdout JSONL loop (headless / ACP):
from tobi_harness.app_server.router import serve_stdio
await serve_stdio(kernel, authenticated=True)
```

`agent_runner` contract (optional; used by the CLI/ACP layer or tests). When
set, it replaces the deterministic echo fallback:

```python
async def agent_runner(*, thread, turn_id, prompt, rendered, tools, registry, kernel):
    return {
        "assistant_text": "...",
        "tool_calls": [{"name": "read_file", "args": {"path": "x"}}],  # result optional
        "usage": {
            "prompt_tokens": ...,
            "cached_tokens": ...,
            "uncached_tokens": ...,
            "cache_write_tokens": ...,
            "completion_tokens": ...,
        },
    }
```

`thread.create` freezes the ToolRegistry (sha256 canonical-JSON digest), loads
`AGENTS.md` / `.tobi/rules/` / memory index into a static prefix, persists the
thread, and returns `{thread_id, head_seq, frozen_toolset_digest}`. `turn.start`
captures a best-effort git checkpoint, runs the turn, assigns gapless `seq_id`s
in SQLite **before** broadcasting to subscribers, records structural `TurnMeta`,
feeds the `CompactContextEngine`, emits honest `TelemetryItem`s, and honors
`ApprovalPolicy` via `PendingApproval` (first-writer-wins CAS).

## Run tests

```powershell
$env:PYTHONPATH = "packages/tobi-core/src;packages/tobi-harness/src"
& $py -m pytest packages/tobi-harness -q -p no:cacheprovider -p no:tmpdir
```
