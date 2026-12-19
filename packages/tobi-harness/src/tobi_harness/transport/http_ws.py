"""HTTP + WebSocket transport bound to ``127.0.0.1``.

Endpoints:
  * ``GET  /health``  — liveness + version (no auth)
  * ``POST /rpc``     — single JSON-RPC request/response (Bearer auth)
  * ``GET  /ws``      — WebSocket upgrade; JSON-RPC over WS text frames.
                        Auth via ``Authorization: Bearer <token>`` header, or an
                        initial ``session.authenticate`` frame within 5s.

A pairing token is generated on start and persisted with ``0600`` at
``~/.tobi/run/server.json``. The server refuses to bind non-loopback hosts.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import inspect
import json
import mimetypes
import os
import re
import secrets
import socketserver
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .. import __version__, paths
from . import jsonrpc, websocket

Handler = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]
PluginUiHandler = Callable[[str, str, str, str, str], Any]
WebhookHandler = Callable[[str, bytes, dict[str, str]], Awaitable[dict[str, Any]]]


def build_plugin_ui_csp(origin: str | None = None) -> str:
    """Build strict CSP for sandboxed (opaque ``null``-origin) plugin WebViews.

    Because ``<iframe sandbox="allow-scripts">`` has an opaque ``null`` origin,
    ``'self'`` does not match the local plugin-ui server. Passing ``origin``
    (e.g. ``http://127.0.0.1:<port>``) allows the iframe to load its own static
    assets from that server while keeping ``connect-src 'none'`` and strict
    ``frame-ancestors`` (no ``https://*`` wildcard).
    """
    src = origin.rstrip("/") if origin else "'self'"
    return (
        f"default-src {src}; "
        f"script-src {src}; "
        f"style-src {src} 'unsafe-inline'; "
        f"img-src {src} data: blob:; "
        f"media-src {src} blob: data:; "
        f"font-src {src} data:; "
        "connect-src 'none'; "
        "object-src 'none'; "
        "frame-ancestors 'self' http://127.0.0.1:* http://localhost:* file:"
    )


PLUGIN_UI_CSP = build_plugin_ui_csp()
_SLUG_RE = re.compile(r"^[a-z0-9-]+$")


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


class PluginUiTokenManager:
    """Mints and verifies short-lived, plugin- and view-scoped capability tokens.

    Tokens are HMAC-SHA256 signed with an ephemeral per-server secret so they
    are completely independent of the master pairing token.
    """

    def __init__(self, secret: bytes | None = None, *, default_ttl_s: float = 300.0) -> None:
        self._secret = secret or secrets.token_bytes(32)
        self.default_ttl_s = default_ttl_s

    def mint(
        self,
        plugin_id: str,
        view_id: str,
        *,
        ttl_s: float | None = None,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        ttl = float(self.default_ttl_s if ttl_s is None else ttl_s)
        now = time.time()
        exp = now + ttl
        payload = {
            "plugin_id": plugin_id,
            "view_id": view_id,
            "thread_id": thread_id,
            "iat": int(now),
            "exp": exp,
            "jti": secrets.token_urlsafe(12),
        }
        body = _b64u_encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        sig = _b64u_encode(hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest())
        token = f"pui_{body}.{sig}"
        return {
            "token": token,
            "plugin_id": plugin_id,
            "view_id": view_id,
            "expires_at": exp,
            "expires_in": ttl,
        }

    def verify(self, token: str, *, plugin_id: str, view_id: str) -> dict[str, Any] | None:
        if not token or not token.startswith("pui_") or "." not in token:
            return None
        raw = token[4:]
        body, _, sig = raw.partition(".")
        if not body or not sig:
            return None
        expected_sig = _b64u_encode(
            hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig, expected_sig):
            return None
        try:
            payload = json.loads(_b64u_decode(body).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        if float(payload.get("exp", 0)) <= time.time():
            return None
        if payload.get("plugin_id") != plugin_id or payload.get("view_id") != view_id:
            return None
        return payload


def guess_plugin_asset_mime(path: str) -> str:
    """Return a UTF-8 MIME type string for a static plugin UI asset path."""
    lower = path.lower()
    if lower.endswith(".html") or lower.endswith(".htm"):
        return "text/html; charset=utf-8"
    if lower.endswith(".js") or lower.endswith(".mjs"):
        return "application/javascript; charset=utf-8"
    if lower.endswith(".css"):
        return "text/css; charset=utf-8"
    if lower.endswith(".json"):
        return "application/json; charset=utf-8"
    if lower.endswith(".svg"):
        return "image/svg+xml"
    mime, _ = mimetypes.guess_type(path)
    return mime or "application/octet-stream"


def generate_pairing_token() -> str:
    """Generate a high-entropy URL-safe pairing token for local RPC auth."""
    return secrets.token_urlsafe(32)


def write_server_info(host: str, port: int, token: str, version: str = __version__) -> str:
    """Atomically write ``~/.tobi/run/server.json`` with ``0o600`` permissions."""
    exe_path = Path(sys.executable).resolve(strict=False)
    exe_mtime_ms: int | None = None
    exe_size: int | None = None
    try:
        st = exe_path.stat()
        exe_mtime_ms = int(st.st_mtime_ns // 1_000_000)
        exe_size = int(st.st_size)
    except OSError:
        pass

    info: dict[str, Any] = {
        "host": host,
        "port": port,
        "url": f"http://{host}:{port}",
        "token": token,
        "version": version,
        "pid": os.getpid(),
        "executable": str(exe_path),
        "frozen": bool(getattr(sys, "frozen", False)),
    }
    if exe_mtime_ms is not None:
        info["executable_mtime_ms"] = exe_mtime_ms
    if exe_size is not None:
        info["executable_size"] = exe_size
    payload_text = json.dumps(info, indent=2)
    run_dir = paths.ensure_dir(paths.run_dir())
    path = run_dir / "server.json"
    tmp_path = run_dir / f"server.json.tmp.{os.getpid()}"
    tmp_path.write_text(payload_text, encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except (OSError, NotImplementedError):
        pass

    # Retry atomic rename briefly on Windows where antivirus or concurrent readers
    # can momentarily hold a handle on server.json.
    replaced = False
    for attempt in range(10):
        try:
            os.replace(tmp_path, path)
            replaced = True
            break
        except PermissionError:
            if attempt < 9:
                time.sleep(0.025)
        except OSError:
            if attempt < 9:
                time.sleep(0.025)

    if not replaced:
        try:
            path.write_text(payload_text, encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except (OSError, NotImplementedError):
                pass
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return str(path)


def remove_server_info_if_owned(pid: int | None = None) -> None:
    """Remove ``~/.tobi/run/server.json`` only if its recorded PID matches."""
    owner_pid = os.getpid() if pid is None else int(pid)
    p = paths.server_info_path()
    try:
        if not p.exists():
            return
        info = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(info, dict) and info.get("pid") == owner_pid:
            p.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def read_server_info() -> dict[str, Any] | None:
    """Read and parse ``~/.tobi/run/server.json``, returning ``None`` if absent or invalid."""
    p = paths.server_info_path()
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class HttpWsServer:
    """Threaded stdlib HTTP server that embeds an asyncio loop for WS sessions."""

    def __init__(
        self,
        handler: Handler,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str | None = None,
        version: str = __version__,
        ws_session_factory: Callable[[], Any] | None = None,
        plugin_ui_handler: PluginUiHandler | None = None,
        webhook_handler: WebhookHandler | None = None,
        kernel: Any = None,
    ) -> None:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("tobi-app-server refuses to bind non-loopback host without TLS/tunnel")
        self.handler = handler
        # Optional per-connection factory. When provided, each WS connection gets
        # its OWN handler object exposing ``.handle(env)`` and ``.bind_send(send)``
        # so live ``thread.event`` notifications route to the right client.
        self.ws_session_factory = ws_session_factory
        self.kernel = kernel
        if plugin_ui_handler is not None:
            self.plugin_ui_handler = plugin_ui_handler
        elif kernel is not None and hasattr(kernel, "serve_plugin_ui_asset"):
            self.plugin_ui_handler = kernel.serve_plugin_ui_asset
        else:
            self.plugin_ui_handler = None
        if webhook_handler is not None:
            self.webhook_handler = webhook_handler
        elif kernel is not None and hasattr(kernel, "handle_automation_webhook"):
            self.webhook_handler = kernel.handle_automation_webhook
        else:
            self.webhook_handler = None
        self.host = host
        self.port = port
        self.token = token or generate_pairing_token()
        self.version = version
        self._server: Any = None
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._sockets: set[Any] = set()
        self._ready = threading.Event()

    @property
    def origin(self) -> str:
        """Return the HTTP origin (``http://<host>:<port>``) of this server."""
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"http://{host}:{self.port}"

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _check_auth(self, auth_header: str | None) -> bool:
        if not auth_header:
            return False
        parts = auth_header.split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return secrets.compare_digest(parts[1], self.token)
        return False

    def start(self) -> int:
        """Start the HTTP server in a background thread; returns the bound port."""
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:  # silence
                return

            def _send_json(self, code: int, obj: dict[str, Any]) -> None:
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                if parsed.path == "/health":
                    self._send_json(200, {"status": "ok", "version": outer.version})
                    return
                if parsed.path == "/ws":
                    self._handle_ws()
                    return
                if parsed.path.startswith("/plugin-ui/"):
                    self._handle_plugin_ui(parsed)
                    return
                if parsed.path.startswith("/theme-wallpaper/"):
                    self._handle_theme_wallpaper(parsed)
                    return
                if parsed.path.startswith("/plugins/themes/"):
                    self._handle_theme_wallpaper_alias(parsed)
                    return
                self._send_json(404, {"error": "not found"})

            def _handle_theme_wallpaper_alias(self, parsed: Any) -> None:
                # Alias: /plugins/themes/<encoded_id>/wallpaper[/<idx>]
                rest = parsed.path[len("/plugins/themes/") :]
                parts = [p for p in rest.split("/") if p]
                if len(parts) not in (2, 3) or parts[1] != "wallpaper":
                    self._send_json(404, {"error": "not found"})
                    return
                raw_id = parts[0]
                raw_idx = parts[2] if len(parts) == 3 else None
                self._serve_theme_wallpaper(raw_id, raw_idx)

            def _handle_theme_wallpaper(self, parsed: Any) -> None:
                rest = parsed.path[len("/theme-wallpaper/") :]
                parts = rest.split("/")
                if len(parts) == 1:
                    raw_id, raw_idx = parts[0], None
                elif len(parts) == 2 and parts[1] != "":
                    raw_id, raw_idx = parts[0], parts[1]
                else:
                    self._send_json(400, {"error": "invalid theme wallpaper path"})
                    return
                self._serve_theme_wallpaper(raw_id, raw_idx)

            def _serve_theme_wallpaper(self, raw_id: str, raw_idx: str | None) -> None:
                theme_id = unquote(raw_id).strip()
                if not theme_id or "/" in raw_id or "\\" in theme_id or "\x00" in theme_id:
                    self._send_json(400, {"error": "invalid theme_id"})
                    return
                idx: int | None = None
                if raw_idx is not None:
                    if not raw_idx.isdigit():
                        self._send_json(400, {"error": "invalid wallpaper index"})
                        return
                    idx = int(raw_idx)
                reg = getattr(outer.kernel, "theme_registry", None)
                if reg is None:
                    self._send_json(404, {"error": "theme registry unavailable"})
                    return
                resolved = reg.get_wallpaper_file(theme_id, index=idx)
                if resolved is None and hasattr(outer.kernel, "_sync_themes"):
                    with contextlib.suppress(Exception):
                        outer.kernel._sync_themes()
                    resolved = reg.get_wallpaper_file(theme_id, index=idx)
                if resolved is None:
                    self._send_json(404, {"error": "wallpaper not found"})
                    return
                target, mime_type = resolved
                try:
                    data = target.read_bytes()
                except OSError:
                    self._send_json(404, {"error": "wallpaper unreadable"})
                    return
                total = len(data)
                range_hdr = self.headers.get("Range") if self.headers else None
                if range_hdr and range_hdr.startswith("bytes=") and total > 0:
                    spec = range_hdr[len("bytes=") :].split(",", 1)[0].strip()
                    start_s, _, end_s = spec.partition("-")
                    try:
                        if start_s == "":
                            suffix = int(end_s)
                            start = max(0, total - suffix)
                            end = total - 1
                        else:
                            start = int(start_s)
                            end = int(end_s) if end_s else total - 1
                        if 0 <= start <= end < total:
                            chunk = data[start : end + 1]
                            self.send_response(206)
                            self.send_header("Content-Type", mime_type)
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                            self.send_header("Content-Length", str(len(chunk)))
                            self.send_header("X-Content-Type-Options", "nosniff")
                            self.send_header("Cache-Control", "private, max-age=300")
                            self.send_header("Access-Control-Allow-Origin", "*")
                            self.end_headers()
                            self.wfile.write(chunk)
                            return
                    except ValueError:
                        pass
                self.send_response(200)
                self.send_header("Content-Type", mime_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(total))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "private, max-age=300")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)

            def _extract_plugin_ui_token(self, parsed: Any) -> str | None:
                qs = parse_qs(parsed.query, keep_blank_values=False)
                tok_list = qs.get("token")
                if tok_list and tok_list[0]:
                    return tok_list[0]
                hdr_tok = self.headers.get("X-Tobi-Plugin-Token")
                if hdr_tok:
                    return hdr_tok.strip()
                auth_hdr = self.headers.get("Authorization")
                if auth_hdr:
                    parts = auth_hdr.split(None, 1)
                    if len(parts) == 2 and parts[0].lower() == "bearer":
                        return parts[1].strip()
                return None

            def _handle_plugin_ui(self, parsed: Any) -> None:
                raw_rel = parsed.path[len("/plugin-ui/") :]
                if "\\" in raw_rel or "\x00" in raw_rel:
                    self._send_json(403, {"error": "forbidden path"})
                    return
                parts = raw_rel.split("/")

                # Support capability token in URL path prefix:
                #   /plugin-ui/<token>/<pub>/<name>/<view>/<asset...>
                # so relative subresources (bridge.js, styles.css) naturally carry
                # the token without query parameters, while retaining query/header
                # fallback for legacy callers.
                first_seg = unquote(parts[0]) if parts else ""
                if len(parts) >= 4 and (
                    first_seg.startswith("pui_") or secrets.compare_digest(first_seg, outer.token)
                ):
                    tok: str | None = first_seg
                    route_parts = parts[1:]
                else:
                    tok = self._extract_plugin_ui_token(parsed)
                    route_parts = parts

                if not tok:
                    self._send_json(401, {"error": "missing plugin ui capability token"})
                    return
                if secrets.compare_digest(tok, outer.token):
                    self._send_json(
                        401,
                        {"error": "master pairing token cannot be used for /plugin-ui"},
                    )
                    return

                if len(route_parts) < 3:
                    self._send_json(404, {"error": "invalid plugin-ui path"})
                    return
                publisher = unquote(route_parts[0])
                name = unquote(route_parts[1])
                view_id = unquote(route_parts[2])
                if (
                    not _SLUG_RE.match(publisher)
                    or not _SLUG_RE.match(name)
                    or not view_id
                    or any(ch in view_id for ch in ("/", "\\", "\x00"))
                    or view_id in (".", "..")
                ):
                    self._send_json(403, {"error": "forbidden plugin-ui identifier"})
                    return

                asset_parts = [unquote(p) for p in route_parts[3:] if p]
                for seg in asset_parts:
                    if seg in (".", "..") or "/" in seg or "\\" in seg or "\x00" in seg:
                        self._send_json(403, {"error": "path traversal blocked"})
                        return
                asset_path = "/".join(asset_parts)

                if outer.plugin_ui_handler is None:
                    self._send_json(404, {"error": "plugin ui handler unavailable"})
                    return

                res = outer.plugin_ui_handler(publisher, name, view_id, asset_path, tok)
                if inspect.isawaitable(res):
                    res = outer._run_coro(res)
                status, extra_headers, body = res
                csp = build_plugin_ui_csp(outer.origin)
                self.send_response(int(status))
                headers_out = {
                    "Content-Security-Policy": csp,
                    "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer",
                    "Cache-Control": "no-store",
                }
                if extra_headers:
                    headers_out.update(extra_headers)
                # Always enforce our strict CSP even if handler supplied headers.
                headers_out["Content-Security-Policy"] = csp
                headers_out["X-Content-Type-Options"] = "nosniff"
                for hk, hv in headers_out.items():
                    self.send_header(hk, hv)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                parsed_path = urlsplit(self.path).path
                if parsed_path.startswith("/automations/webhook/"):
                    self._handle_automation_webhook(parsed_path)
                    return
                if parsed_path != "/rpc":
                    self._send_json(404, {"error": "not found"})
                    return
                if not outer._check_auth(self.headers.get("Authorization")):
                    self._send_json(401, {"error": "unauthorized"})
                    return
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length) if length else b""
                try:
                    env = jsonrpc.parse(raw.decode("utf-8"))
                except Exception as exc:  # noqa: BLE001
                    from ..errors import PARSE_ERROR

                    self._send_json(200, jsonrpc.error(None, PARSE_ERROR, str(exc)))
                    return
                result = outer._run_coro(outer._dispatch(env))
                self._send_json(200, result)

            def _handle_automation_webhook(self, parsed_path: str) -> None:
                raw_id = parsed_path[len("/automations/webhook/") :].strip("/")
                if not raw_id or "/" in raw_id or "\\" in raw_id or "\x00" in raw_id:
                    self._send_json(404, {"error": "invalid webhook path"})
                    return
                automation_id = unquote(raw_id)
                if outer.webhook_handler is None:
                    self._send_json(404, {"error": "webhook handler unavailable"})
                    return
                length = int(self.headers.get("Content-Length", 0))
                raw_body = self.rfile.read(length) if length else b""
                headers_dict = {str(k): str(v) for k, v in self.headers.items()}
                from ..errors import (
                    AUTOMATION_ALREADY_RUNNING,
                    AUTOMATION_BUDGET_EXCEEDED,
                    AUTOMATION_NOT_FOUND,
                    AUTOMATION_UNTRUSTED,
                    PLUGIN_PERMISSION_DENIED,
                    UNAUTHORIZED,
                    RpcError,
                )

                try:
                    res = outer._run_coro(
                        outer.webhook_handler(automation_id, raw_body, headers_dict)
                    )
                except RpcError as exc:
                    if exc.code == UNAUTHORIZED:
                        status = 401
                    elif exc.code in (PLUGIN_PERMISSION_DENIED, AUTOMATION_UNTRUSTED):
                        status = 403
                    elif exc.code == AUTOMATION_NOT_FOUND:
                        status = 404
                    elif exc.code in (AUTOMATION_ALREADY_RUNNING, AUTOMATION_BUDGET_EXCEEDED):
                        status = 429
                    else:
                        status = 400
                    self._send_json(
                        status,
                        {"error": exc.message, "code": exc.code, "data": exc.data},
                    )
                    return
                payload = res if isinstance(res, dict) else {"result": res}
                self._send_json(202, {"accepted": True, **payload})

            def _handle_ws(self) -> None:
                key = self.headers.get("Sec-WebSocket-Key")
                if not key:
                    self._send_json(400, {"error": "missing websocket key"})
                    return
                authed = outer._check_auth(self.headers.get("Authorization"))
                accept = websocket.accept_key(key)
                self.send_response(101, "Switching Protocols")
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.wfile.flush()
                try:
                    outer._ws_session(self.rfile, self.wfile, pre_authed=authed)
                except Exception:  # noqa: BLE001
                    pass

        class _ThreadedServer(socketserver.ThreadingMixIn, HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _ThreadedServer((self.host, self.port), _Handler)
        self.port = self._server.server_address[1]
        self._loop_thread.start()
        t = threading.Thread(target=self._server.serve_forever, daemon=True)
        t.start()
        self._ready.set()
        return self.port

    def _run_coro(self, coro: Awaitable[Any]) -> Any:
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result()

    async def _dispatch(self, env: dict[str, Any]) -> dict[str, Any]:
        req_id = env.get("id")
        try:
            result = await self.handler(env)
        except Exception as exc:  # noqa: BLE001
            return jsonrpc.error_from_exception(req_id, exc)
        if req_id is not None and result is not None:
            return result
        return jsonrpc.success(req_id, None)

    # -- WebSocket session -------------------------------------------------
    def _ws_session(self, rfile: Any, wfile: Any, *, pre_authed: bool) -> None:
        authed = pre_authed
        wfile_lock = threading.Lock()

        def send(env: dict[str, Any]) -> None:
            with wfile_lock:
                try:
                    wfile.write(websocket.build_frame(jsonrpc.dumps(env).encode("utf-8")))
                    wfile.flush()
                except (OSError, ValueError):
                    pass

        # Per-connection router so subscriptions bind to THIS socket's sender.
        session = self.ws_session_factory() if self.ws_session_factory else None
        if session is not None:
            # Bind an async-capable send that marshals back onto this thread's
            # socket under the write lock (and gates notifications on auth).
            async def _async_send(env: dict[str, Any]) -> None:
                if authed:
                    send(env)

            session.bind_send(_async_send)
        dispatch_handler = session.handle if session is not None else self.handler

        async def _dispatch_session(env: dict[str, Any]) -> dict[str, Any] | None:
            req_id = env.get("id")
            try:
                result = await dispatch_handler(env)
            except Exception as exc:  # noqa: BLE001
                return jsonrpc.error_from_exception(req_id, exc)
            if req_id is not None and result is not None:
                return result
            return jsonrpc.success(req_id, None)

        try:
            while True:
                try:
                    msg = websocket.read_message(rfile)
                except websocket.WsClosed:
                    break
                if msg is None:
                    break
                try:
                    env = jsonrpc.parse(msg)
                except Exception:  # noqa: BLE001
                    send(jsonrpc.error(None, -32700, "parse error"))
                    continue
                method = env.get("method")
                if not authed:
                    if method == "session.authenticate":
                        params = env.get("params") or {}
                        tok = params.get("token")
                        if tok and secrets.compare_digest(str(tok), self.token):
                            authed = True
                            send(jsonrpc.success(env.get("id"), {"authenticated": True}))
                        else:
                            send(jsonrpc.error(env.get("id"), -32001, "unauthorized"))
                    else:
                        send(jsonrpc.error(env.get("id"), -32001, "unauthorized"))
                    continue
                result = self._run_coro(_dispatch_session(env))
                if env.get("id") is not None:
                    send(result)
        finally:
            if session is not None and hasattr(session, "close"):
                if self._loop.is_running():
                    self._loop.call_soon_threadsafe(session.close)
                else:
                    session.close()

    def _dispatch_session_fallback(self, env: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        self._loop.call_soon_threadsafe(self._loop.stop)


__all__ = [
    "HttpWsServer",
    "PLUGIN_UI_CSP",
    "PluginUiHandler",
    "PluginUiTokenManager",
    "WebhookHandler",
    "generate_pairing_token",
    "guess_plugin_asset_mime",
    "write_server_info",
    "read_server_info",
    "remove_server_info_if_owned",
    "Handler",
]
