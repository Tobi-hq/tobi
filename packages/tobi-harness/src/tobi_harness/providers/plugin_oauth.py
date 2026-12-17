"""OAuth PKCE loopback server, Device Code polling, and single-flight refresh mixin."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from typing import Any

from .oauth_callback_page import prefers_zh, render_oauth_callback_html
from .store import (
    delete_oauth_tokens,
    load_oauth_tokens,
    save_oauth_tokens,
    summarize_oauth_state,
)

_REFRESH_SKEW_S = 60


@dataclass
class _AuthFlow:
    flow_id: str
    plugin_id: str
    provider_id: str
    mode: str
    kind: str
    state: str | None = None
    callback_url: str | None = None
    callback_path: str = "/auth/callback"
    flow_state: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    error: str | None = None
    auth_state: dict[str, Any] | None = None
    interval_s: int = 5
    expires_at: float = 0.0
    loopback_servers: list[asyncio.AbstractServer] = field(default_factory=list)
    expiry_task: asyncio.Task[Any] | None = None


def _tokens_from_dict(
    raw: dict[str, Any] | None, *, fallback_mode: str = "oauth_pkce"
) -> dict[str, Any]:
    data = dict(raw or {})
    if "auth_mode" not in data:
        data["auth_mode"] = fallback_mode
    data.pop("needs_reauth", None)
    return data


class PluginOAuthMixin:
    """Mixin implementing OAuth PKCE loopback, Device Code polling, and single-flight refresh."""

    kernel: Any
    _flows: dict[str, _AuthFlow]
    _refresh_locks: dict[str, asyncio.Lock]

    # ------------------------------------------------------------------
    # Single-Flight Refresh & Token Access
    # ------------------------------------------------------------------
    def _refresh_lock_for(self, provider_id: str) -> asyncio.Lock:
        key = provider_id.strip().lower()
        lock = self._refresh_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._refresh_locks[key] = lock
        return lock

    async def ensure_fresh_tokens(
        self, provider_id: str, *, force_refresh: bool = False
    ) -> dict[str, Any] | None:
        self._capture_loop()
        tokens = load_oauth_tokens(provider_id)
        if tokens is None:
            return None
        expires_at = tokens.get("expires_at")
        now = time.time()
        needs_refresh = force_refresh or (
            isinstance(expires_at, (int, float)) and now >= float(expires_at) - _REFRESH_SKEW_S
        )
        if not needs_refresh:
            return tokens

        lock = self._refresh_lock_for(provider_id)
        async with lock:
            # Double-check after acquiring lock so concurrent callers reuse refreshed tokens.
            latest = load_oauth_tokens(provider_id)
            if latest is None:
                return None
            exp2 = latest.get("expires_at")
            if not force_refresh and (
                not isinstance(exp2, (int, float)) or time.time() < float(exp2) - _REFRESH_SKEW_S
            ):
                return latest
            meta = self.kernel.plugin_host.get_provider_meta(provider_id)
            if meta is None:
                return latest
            if not latest.get("refresh_token"):
                if force_refresh:
                    self.mark_needs_reauth(provider_id)
                return latest
            plugin_id = str(meta.get("plugin_id") or "")
            settings = self._plugin_settings_for(plugin_id)
            refreshed = await self.kernel.plugin_host.provider_auth_refresh(
                provider_id,
                latest,
                settings=settings,
            )
            merged = _tokens_from_dict(
                refreshed, fallback_mode=str(latest.get("auth_mode") or "oauth_pkce")
            )
            if not merged.get("refresh_token") and latest.get("refresh_token"):
                merged["refresh_token"] = latest["refresh_token"]
            save_oauth_tokens(provider_id, merged)
            self.invalidate_cache(provider_id)
            return merged

    # ------------------------------------------------------------------
    # OAuth / Device-Code Loopback Flows
    # ------------------------------------------------------------------
    async def _finish_oauth_callback(
        self,
        flow: _AuthFlow,
        *,
        code: str | None = None,
        state: str | None = None,
        redirect_url: str | None = None,
        defer_server_close: bool = False,
    ) -> dict[str, Any]:
        if (
            flow.state is not None
            and state is not None
            and not hmac.compare_digest(flow.state, state)
        ):
            raise ValueError("OAuth state parameter mismatch")
        settings = self._plugin_settings_for(flow.plugin_id)
        raw_tokens = await self.kernel.plugin_host.provider_auth_complete(
            flow.provider_id,
            mode=flow.mode,
            code=code,
            state=state if state is not None else flow.state,
            redirect_url=redirect_url,
            callback_url=flow.callback_url,
            flow_state=flow.flow_state,
            settings=settings,
        )
        saved = _tokens_from_dict(raw_tokens, fallback_mode=flow.mode)
        save_oauth_tokens(flow.provider_id, saved)
        self.invalidate_cache(flow.provider_id)
        flow.auth_state = summarize_oauth_state(saved)
        flow.status = "completed"
        flow.error = None
        if not defer_server_close:
            await self._cleanup_flow(flow)
        return dict(flow.auth_state)

    async def _start_loopback_server(
        self,
        flow: _AuthFlow,
        *,
        port: int,
        callback_path: str,
        callback_host: str = "127.0.0.1",
    ) -> tuple[list[asyncio.AbstractServer], str]:
        target_path = callback_path if callback_path.startswith("/") else f"/{callback_path}"

        async def _handle_conn(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            accept_lang: str | None = None
            is_zh = False
            try:
                raw_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if not raw_line:
                    return
                # Drain headers until empty line while capturing Accept-Language.
                while True:
                    hdr = await asyncio.wait_for(reader.readline(), timeout=2.0)
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                    hdr_text = hdr.decode("latin-1", errors="replace").strip()
                    if ":" in hdr_text:
                        hname, _, hval = hdr_text.partition(":")
                        if hname.strip().lower() == "accept-language":
                            accept_lang = hval.strip()
                is_zh = prefers_zh(accept_lang)
                line = raw_line.decode("ascii", errors="replace").strip()
                parts = line.split(" ")
                if len(parts) < 2 or parts[0].upper() != "GET":
                    await self._write_http(
                        writer,
                        405,
                        "Method Not Allowed",
                        "回调路径或请求方法无效，请返回 Tobi 重试。"
                        if is_zh
                        else "Invalid HTTP method.",
                        heading="请求无效" if is_zh else "Method Not Allowed",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
                    return
                parsed = urllib.parse.urlparse(parts[1])
                if parsed.path != target_path:
                    await self._write_http(
                        writer,
                        404,
                        "Not Found",
                        "回调路径或请求方法无效，请返回 Tobi 重试。"
                        if is_zh
                        else "Callback path not found.",
                        heading="请求无效" if is_zh else "Not Found",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
                    return
                if flow.status == "completed":
                    await self._write_http(
                        writer,
                        200,
                        "Authorized",
                        "此前已完成授权，你可以关闭此窗口并返回 Tobi。"
                        if is_zh
                        else "Authorization already completed. You may close this window and return to Tobi.",
                        heading="授权已完成" if is_zh else "Authorized",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
                    return
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                err_param = qs.get("error", [None])[0]
                if err_param:
                    desc = qs.get("error_description", [err_param])[0] or err_param
                    flow.status = "failed"
                    flow.error = str(desc)
                    await self._write_http(
                        writer,
                        400,
                        "Authorization Failed",
                        f"授权失败：{desc}" if is_zh else f"Authorization failed: {desc}",
                        heading="授权未完成" if is_zh else "Authorization Failed",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
                    asyncio.create_task(self._cleanup_flow(flow))
                    return
                cb_state = qs.get("state", [None])[0]
                if flow.state is not None and (
                    not cb_state or not hmac.compare_digest(flow.state, str(cb_state))
                ):
                    await self._write_http(
                        writer,
                        400,
                        "Invalid State",
                        "OAuth 状态参数不匹配，请返回 Tobi 重试。"
                        if is_zh
                        else "OAuth state mismatch. Please retry from Tobi.",
                        heading="状态校验失败" if is_zh else "Invalid State",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
                    return
                code = qs.get("code", [None])[0]
                full_url = (
                    f"{flow.callback_url}?{parsed.query}"
                    if parsed.query
                    else (flow.callback_url or "")
                )
                try:
                    await self._finish_oauth_callback(
                        flow,
                        code=str(code) if code is not None else None,
                        state=str(cb_state) if cb_state is not None else None,
                        redirect_url=full_url,
                        defer_server_close=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    flow.status = "failed"
                    flow.error = str(exc)
                    await self._write_http(
                        writer,
                        500,
                        "Completion Error",
                        f"完成授权时出现错误：{exc}"
                        if is_zh
                        else f"Failed to complete authorization: {exc}",
                        heading="授权处理出错" if is_zh else "Completion Error",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
                    return
                await self._write_http(
                    writer,
                    200,
                    "Authorized",
                    "授权成功，你可以关闭此窗口并返回 Tobi。"
                    if is_zh
                    else "Authorization complete. You may close this window and return to Tobi.",
                    heading="授权已完成" if is_zh else "Authorized",
                    provider_id=flow.provider_id,
                    zh=is_zh,
                )
            except Exception:  # noqa: BLE001
                with contextlib.suppress(Exception):
                    await self._write_http(
                        writer,
                        500,
                        "Error",
                        "处理回调时发生未知错误，请返回 Tobi 重试。"
                        if is_zh
                        else "Unexpected callback error.",
                        heading="授权处理出错" if is_zh else "Error",
                        provider_id=flow.provider_id,
                        zh=is_zh,
                    )
            finally:
                with contextlib.suppress(Exception):
                    writer.close()
                if flow.status != "pending":
                    asyncio.create_task(self._cleanup_flow(flow))

        host_label = (
            "localhost" if str(callback_host or "").strip().lower() == "localhost" else "127.0.0.1"
        )
        srv_v4 = await asyncio.start_server(_handle_conn, "127.0.0.1", port)
        sock = srv_v4.sockets[0]
        bound_port = int(sock.getsockname()[1])
        servers: list[asyncio.AbstractServer] = [srv_v4]
        if host_label == "localhost":
            try:
                srv_v6 = await asyncio.start_server(_handle_conn, "::1", bound_port)
            except OSError:
                pass
            else:
                servers.append(srv_v6)
        return servers, f"http://{host_label}:{bound_port}{target_path}"

    @staticmethod
    async def _write_http(
        writer: asyncio.StreamWriter,
        status: int,
        reason: str,
        message: str,
        *,
        heading: str | None = None,
        provider_id: str = "",
        zh: bool = False,
    ) -> None:
        doc = render_oauth_callback_html(
            status=status,
            title=heading or reason,
            heading=heading or reason,
            message=message,
            provider_id=provider_id,
            zh=zh,
        )
        head = (
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: text/html; charset=utf-8\r\n"
            "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src data:\r\n"
            "Referrer-Policy: no-referrer\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "Cache-Control: no-store\r\n"
            f"Content-Length: {len(doc)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(head + doc)
        await writer.drain()

    async def auth_start(self, provider_id: str, *, mode: str | None = None) -> dict[str, Any]:
        self._capture_loop()
        await self.kernel._ensure_stable_plugins_loaded()
        meta = self.kernel.plugin_host.get_provider_meta(provider_id)
        if meta is None:
            raise ValueError(f"Unknown plugin provider: {provider_id!r}")
        plugin_id = str(meta.get("plugin_id") or "")
        allowed_modes = [str(m) for m in (meta.get("auth_modes") or ["oauth_pkce"])]
        chosen_mode = (mode or allowed_modes[0]).strip()
        if chosen_mode not in allowed_modes:
            raise ValueError(f"Auth mode {chosen_mode!r} is not supported by {provider_id!r}")
        settings = self._plugin_settings_for(plugin_id)

        # Cancel any prior pending flow for the same provider so ports aren't held open.
        for old_fid, old_flow in list(self._flows.items()):
            if old_flow.provider_id == provider_id and old_flow.status == "pending":
                self._flows.pop(old_fid, None)
                await self._cleanup_flow(old_flow)

        if chosen_mode == "external_cli":
            status_res = await self.kernel.plugin_host.provider_auth_status(
                provider_id, settings=settings
            )
            return {
                "flow_id": f"cli_{uuid.uuid4().hex[:12]}",
                "provider_id": provider_id,
                "kind": "external_cli",
                "status": "completed" if status_res.get("authenticated") else "pending",
                "auth_state": status_res,
            }

        res = await self.kernel.plugin_host.provider_auth_start(
            provider_id,
            mode=chosen_mode,
            settings=settings,
        )
        kind = str(res.get("kind") or chosen_mode)
        flow_id = f"auth_{uuid.uuid4().hex[:16]}"
        expires_in_s = max(30, int(res.get("expires_in_s") or 600))
        callback_mode = str(res.get("callback_mode") or "both")
        cb_path = str(res.get("callback_path") or "/auth/callback")
        req_port = res.get("callback_port")
        flow_state = dict(res.get("flow_state") or {})
        state_val = res.get("state")

        flow = _AuthFlow(
            flow_id=flow_id,
            plugin_id=plugin_id,
            provider_id=provider_id,
            mode=chosen_mode,
            kind=kind,
            state=str(state_val) if state_val is not None else None,
            callback_path=cb_path,
            flow_state=flow_state,
            interval_s=max(1, int(res.get("interval_s") or 5)),
            expires_at=time.time() + expires_in_s,
        )

        auth_url = res.get("auth_url")
        if kind == "oauth_pkce" and callback_mode in ("loopback", "both"):
            port = 0
            if isinstance(req_port, int) and 1024 <= req_port <= 65535:
                port = req_port
            cb_host = str(res.get("callback_host") or "127.0.0.1").strip().lower()
            try:
                srvs, cb_url = await self._start_loopback_server(
                    flow, port=port, callback_path=cb_path, callback_host=cb_host
                )
                flow.loopback_servers = srvs
                flow.callback_url = cb_url
                # If the plugin asked Core to allocate the loopback URL first, notify auth_start once if needed
                if auth_url is None:
                    res2 = await self.kernel.plugin_host.provider_auth_start(
                        provider_id,
                        mode=chosen_mode,
                        callback_url=cb_url,
                        settings=settings,
                    )
                    auth_url = res2.get("auth_url")
                    if res2.get("state") is not None:
                        flow.state = str(res2["state"])
                    if isinstance(res2.get("flow_state"), dict):
                        flow.flow_state = dict(res2["flow_state"])
            except OSError as exc:
                if callback_mode == "loopback":
                    raise RuntimeError(f"Failed to bind local OAuth callback port: {exc}") from exc

        async def _expire_after() -> None:
            try:
                await asyncio.sleep(expires_in_s)
                if flow.status == "pending":
                    flow.status = "expired"
                    flow.error = "Authorization timed out"
                    await self._cleanup_flow(flow)
            except asyncio.CancelledError:
                pass

        flow.expiry_task = asyncio.create_task(_expire_after())
        self._flows[flow_id] = flow

        return {
            "flow_id": flow_id,
            "provider_id": provider_id,
            "kind": kind,
            "status": flow.status,
            "auth_url": auth_url,
            "callback_mode": callback_mode,
            "callback_url": flow.callback_url,
            "verification_uri": res.get("verification_uri"),
            "user_code": res.get("user_code"),
            "interval_s": flow.interval_s,
            "expires_in_s": expires_in_s,
            "cli_hint": res.get("cli_hint"),
        }

    async def auth_poll(self, flow_id: str) -> dict[str, Any]:
        flow = self._flows.get(flow_id)
        if flow is None:
            raise KeyError(f"Unknown auth flow: {flow_id!r}")
        if flow.status == "pending" and time.time() >= flow.expires_at:
            flow.status = "expired"
            flow.error = "Authorization timed out"
            await self._cleanup_flow(flow)

        if flow.status == "pending" and flow.kind == "device_code":
            settings = self._plugin_settings_for(flow.plugin_id)
            try:
                poll_res = await self.kernel.plugin_host.provider_auth_poll(
                    flow.provider_id,
                    flow_state=flow.flow_state,
                    settings=settings,
                )
            except Exception as exc:  # noqa: BLE001
                flow.status = "failed"
                flow.error = str(exc)
                await self._cleanup_flow(flow)
            else:
                st = str(poll_res.get("status") or "pending")
                if poll_res.get("interval_s"):
                    flow.interval_s = max(1, int(poll_res["interval_s"]))
                if st == "completed" and isinstance(poll_res.get("tokens"), dict):
                    saved = _tokens_from_dict(poll_res["tokens"], fallback_mode=flow.mode)
                    save_oauth_tokens(flow.provider_id, saved)
                    self.invalidate_cache(flow.provider_id)
                    flow.auth_state = summarize_oauth_state(saved)
                    flow.status = "completed"
                    flow.error = None
                    await self._cleanup_flow(flow)
                elif st in ("failed", "expired"):
                    flow.status = st
                    flow.error = poll_res.get("error") or f"Authorization {st}"
                    await self._cleanup_flow(flow)

        return {
            "flow_id": flow.flow_id,
            "provider_id": flow.provider_id,
            "status": flow.status,
            "auth_state": flow.auth_state,
            "error": flow.error,
            "interval_s": flow.interval_s,
        }

    async def auth_complete(
        self,
        flow_id: str,
        *,
        code: str | None = None,
        redirect_url: str | None = None,
    ) -> dict[str, Any]:
        flow = self._flows.get(flow_id)
        if flow is None:
            raise KeyError(f"Unknown auth flow: {flow_id!r}")
        if flow.status == "completed" and flow.auth_state is not None:
            return {"status": "completed", "auth_state": flow.auth_state}
        if flow.status in ("expired", "failed"):
            raise RuntimeError(flow.error or f"Auth flow is {flow.status}")

        parsed_code = code
        parsed_state: str | None = None
        if redirect_url:
            raw_input = redirect_url.strip()
            if "://" in raw_input or "?" in raw_input or "=" in raw_input:
                u = urllib.parse.urlparse(
                    raw_input
                    if "://" in raw_input
                    else f"http://127.0.0.1/?{raw_input.lstrip('?')}"
                )
                qs = urllib.parse.parse_qs(u.query, keep_blank_values=True)
                if qs.get("error"):
                    err = qs["error"][0]
                    desc = qs.get("error_description", [err])[0] or err
                    flow.status = "failed"
                    flow.error = str(desc)
                    await self._cleanup_flow(flow)
                    raise RuntimeError(flow.error)
                if not parsed_code and qs.get("code"):
                    parsed_code = str(qs["code"][0])
                if qs.get("state"):
                    parsed_state = str(qs["state"][0])
            elif not parsed_code:
                parsed_code = raw_input

        auth_state = await self._finish_oauth_callback(
            flow,
            code=parsed_code,
            state=parsed_state,
            redirect_url=redirect_url,
        )
        return {"status": "completed", "auth_state": auth_state}

    async def auth_cancel(self, flow_id: str) -> dict[str, Any]:
        flow = self._flows.pop(flow_id, None)
        if flow is not None:
            flow.status = "failed"
            flow.error = "Cancelled"
            await self._cleanup_flow(flow)
            return {"cancelled": True, "flow_id": flow_id}
        return {"cancelled": False, "flow_id": flow_id}

    async def auth_logout(self, provider_id: str) -> dict[str, Any]:
        tokens = load_oauth_tokens(provider_id)
        await self.kernel._ensure_stable_plugins_loaded()
        meta = self.kernel.plugin_host.get_provider_meta(provider_id)
        if meta is not None and tokens is not None:
            plugin_id = str(meta.get("plugin_id") or "")
            with contextlib.suppress(Exception):
                await self.kernel.plugin_host.provider_auth_revoke(
                    provider_id,
                    tokens=tokens,
                    settings=self._plugin_settings_for(plugin_id),
                )
        delete_oauth_tokens(provider_id)
        self.invalidate_cache(provider_id)
        return {"logged_out": True, "provider_id": provider_id}

    async def auth_status(self, provider_id: str) -> dict[str, Any]:
        await self.kernel._ensure_stable_plugins_loaded()
        meta = self.kernel.plugin_host.get_provider_meta(provider_id)
        tokens = load_oauth_tokens(provider_id)
        summary = summarize_oauth_state(tokens)
        if meta is not None and "external_cli" in (meta.get("auth_modes") or []):
            plugin_id = str(meta.get("plugin_id") or "")
            with contextlib.suppress(Exception):
                ext = await self.kernel.plugin_host.provider_auth_status(
                    provider_id, settings=self._plugin_settings_for(plugin_id)
                )
                if isinstance(ext, dict) and ext:
                    return {"provider_id": provider_id, **ext}
        return {"provider_id": provider_id, **summary}
