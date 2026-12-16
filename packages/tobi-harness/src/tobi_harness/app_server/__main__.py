"""`tobi-app-server` bootstrap: HTTP/WS + stdio, CLI entry point.

Usage:
    tobi-app-server                     # HTTP+WS on 127.0.0.1 (random port)
    tobi-app-server --port 8765         # explicit port
    tobi-app-server --stdio             # stdio JSONL (headless / CI)
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

from .. import __version__
from ..kernel import ServerKernel
from ..tls import configure_tls
from ..transport.http_ws import HttpWsServer, remove_server_info_if_owned, write_server_info
from .router import Router, serve_stdio


def build_kernel(**kwargs: Any) -> ServerKernel:
    """Construct a :class:`ServerKernel` instance for ``tobi-app-server``."""
    return ServerKernel(**kwargs)


async def _run_http(
    kernel: ServerKernel,
    host: str,
    port: int,
    version: str,
    *,
    daemon: bool = False,
) -> None:
    # Shared router used for one-shot POST /rpc (stateless request/response).
    router = Router(kernel, authenticated=True)

    async def handler(env: dict[str, Any]) -> dict[str, Any] | None:
        return await router.handle(env)

    # Each WebSocket connection gets its OWN Router so thread.attach installs a
    # live kernel subscription whose notifications bind to that socket's sender.
    server = HttpWsServer(
        handler,
        host=host,
        port=port,
        version=version,
        ws_session_factory=lambda: Router(kernel, authenticated=True),
        kernel=kernel,
    )
    bound = server.start()
    if daemon and hasattr(kernel, "automations"):
        await kernel.automations.start_scheduler()
    # Route per-connection send through the HTTP/WS server by wiring notifications
    # to each WS session's sender. For simplicity notifications are delivered via
    # the WS session's own event loop; here we attach a generic sender.
    info_path = write_server_info(host, bound, server.token, version)
    print(
        f"tobi-app-server listening on http://{host}:{bound} (token written to {info_path})",
        file=sys.stderr,
    )
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        remove_server_info_if_owned(os.getpid())
        server.stop()
        if hasattr(kernel, "aclose"):
            await kernel.aclose()


async def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    workspace_root: str | None = None,
    version: str = __version__,
    kernel: ServerKernel | None = None,
    daemon: bool = False,
) -> None:
    """Start the HTTP/WS ``tobi-app-server`` asynchronously until cancelled."""
    resolved_ws = workspace_root or os.environ.get("TOBI_WORKSPACE_ROOT")
    resolved_kernel = kernel if kernel is not None else build_kernel(workspace_root=resolved_ws)
    if daemon:
        await _run_http(resolved_kernel, host, port, version, daemon=True)
    else:
        await _run_http(resolved_kernel, host, port, version)


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and start ``tobi-app-server`` over HTTP/WS or stdio."""
    configure_tls()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "--plugin-host":
        from tobi_plugin_sdk.runner import main as plugin_host_main

        plugin_host_main()
        return 0

    parser = argparse.ArgumentParser(prog="tobi-app-server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument(
        "--stdio",
        "--stdio-rpc",
        dest="stdio",
        action="store_true",
        help="serve JSONL over stdio (alias: --stdio-rpc)",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="run with the background automation scheduler enabled",
    )
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--version", default=__version__)
    args = parser.parse_args(raw_argv)

    kernel = build_kernel(workspace_root=args.workspace)

    if args.stdio:
        try:
            asyncio.run(serve_stdio(kernel, authenticated=True))
        except KeyboardInterrupt:
            pass
        return 0

    try:
        asyncio.run(_run_http(kernel, args.host, args.port, args.version, daemon=bool(args.daemon)))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
