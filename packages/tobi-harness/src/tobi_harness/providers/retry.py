"""HTTP error classification, pooled ``httpx`` client, and retry/backoff helpers for LLM transports.

Uses a shared pooled :class:`httpx.Client` (HTTP/1.1 connection pool for
thread-safe concurrent SSE streaming, HTTP/HTTPS/SOCKS proxies, and
process-wide TLS configuration via ``truststore`` / ``certifi`` / system CA),
while dynamically checking ``urllib.request.urlopen`` so unit tests that
monkeypatch ``urllib.request.urlopen`` continue to work seamlessly.
"""

from __future__ import annotations

import contextvars
import email.utils
import errno
import http.client
import json
import os
import random
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any, TypeVar

try:
    import httpx
except ImportError:  # pragma: no cover - optional fallback for stripped envs
    httpx = None  # type: ignore[assignment]

from .. import __version__

T = TypeVar("T")
DEFAULT_USER_AGENT = f"tobi-harness/{__version__}"

_CONTEXT_OVERFLOW_PATTERNS: tuple[str, ...] = (
    "context_length_exceeded",
    "prompt is too long",
    "maximum context length",
    "exceeds the maximum number of tokens",
    "too many tokens",
    "input is too long",
    "exceeds the context window",
    "context window",
    "token limit",
    "request too large",
    "max_tokens_exceeded",
    "token count exceeds",
    "payload too large",
    "content_too_large",
    "maximum token limit",
)

_RETRYABLE_SERVER_STATUSES = frozenset({500, 502, 503, 504, 520, 522, 524})

_ORIG_URLOPEN = urllib.request.urlopen

_RETRYABLE_OS_ERRNOS: frozenset[int] = frozenset(
    code
    for name in ("EAGAIN", "EWOULDBLOCK", "ECONNRESET", "EPIPE", "ETIMEDOUT")
    if (code := getattr(errno, name, None)) is not None
)

_TRANSPORT_EXCEPTIONS: tuple[type[BaseException], ...] = (
    urllib.error.HTTPError,
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    BlockingIOError,
    http.client.HTTPException,
    socket.gaierror,
    *((httpx.HTTPError,) if httpx is not None else ()),
)

_PROXY_TLS_ENV_VARS: tuple[str, ...] = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)

_CLIENT_LOCK = threading.Lock()
_CACHED_CLIENT: Any = None
_CACHED_CLIENT_KEY: tuple[Any, ...] | None = None
_ACTIVE_CANCEL_SCOPE: contextvars.ContextVar[RequestCancelScope | None] = contextvars.ContextVar(
    "tobi_request_cancel_scope", default=None
)


class RequestCancelScope:
    """Thread-safe cancellation scope that aborts in-flight HTTP/SSE streams immediately."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False
        self._closers: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def register(self, close_fn: Callable[[], None]) -> bool:
        with self._lock:
            if self._cancelled:
                should_close = True
            else:
                self._closers.append(close_fn)
                should_close = False
        if should_close:
            try:
                close_fn()
            except Exception:  # noqa: BLE001
                pass
            return False
        return True

    def unregister(self, close_fn: Callable[[], None]) -> None:
        with self._lock:
            try:
                self._closers.remove(close_fn)
            except ValueError:
                pass

    def cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            closers = list(self._closers)
            self._closers.clear()
        for fn in closers:
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def bind(self) -> contextvars.Token[RequestCancelScope | None]:
        return _ACTIVE_CANCEL_SCOPE.set(self)

    @staticmethod
    def reset(token: contextvars.Token[RequestCancelScope | None]) -> None:
        _ACTIVE_CANCEL_SCOPE.reset(token)


_TEST_TRANSPORT: Any = None


class ProviderError(RuntimeError):
    """Structured error raised by native LLM provider transports."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "unknown",
        status_code: int | None = None,
        retryable: bool = False,
        retry_after_s: float | None = None,
        body: str = "",
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after_s = retry_after_s
        self.body = body


def _get_header_ci(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    if hasattr(headers, "get"):
        val = headers.get(name)
        if val is not None:
            return str(val)
        val = headers.get(name.lower())
        if val is not None:
            return str(val)
    if isinstance(headers, dict):
        low = name.lower()
        for k, v in headers.items():
            if str(k).lower() == low and v is not None:
                return str(v)
    return None


def _parse_retry_after(headers: Any) -> float | None:
    """Parse ``Retry-After`` (seconds or HTTP-date) or ``retry-after-ms`` header."""
    raw = _get_header_ci(headers, "Retry-After")
    if raw is not None:
        s = raw.strip()
        if s:
            try:
                return max(0.0, float(s))
            except ValueError:
                pass
            try:
                dt = email.utils.parsedate_to_datetime(s)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                delta = (dt - datetime.now(UTC)).total_seconds()
                return max(0.0, delta)
            except (TypeError, ValueError, OverflowError):
                pass
    raw_ms = _get_header_ci(headers, "retry-after-ms")
    if raw_ms is not None:
        try:
            return max(0.0, float(raw_ms.strip()) / 1000.0)
        except ValueError:
            pass
    return None


def _extract_http_error_body(exc: urllib.error.HTTPError) -> str:
    cached = getattr(exc, "_tobi_cached_body", None)
    if isinstance(cached, str):
        return cached
    body = ""
    try:
        raw = exc.read()
        if isinstance(raw, (bytes, bytearray)):
            body = bytes(raw).decode("utf-8", errors="replace")
        elif raw is not None:
            body = str(raw)
    except Exception:  # noqa: BLE001
        body = ""
    if len(body) > 16384:
        body = body[:16384]
    try:
        exc._tobi_cached_body = body  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    return body


def _is_context_overflow_text(text: str) -> bool:
    low = text.lower()
    return any(pat in low for pat in _CONTEXT_OVERFLOW_PATTERNS)


def _classify_http_status(
    status: int | None,
    body: str,
    reason: str,
    headers: Any,
) -> ProviderError:
    """Classify an HTTP error status code + body into a structured :class:`ProviderError`."""
    retry_after = _parse_retry_after(headers)
    snippet = body.strip()[:300]
    detail = snippet or reason
    msg = f"HTTP {status}: {detail}" if status is not None else f"HTTP error: {detail}"

    if status == 429:
        return ProviderError(
            msg,
            kind="rate_limit",
            status_code=status,
            retryable=True,
            retry_after_s=retry_after,
            body=body,
        )
    if status == 529:
        return ProviderError(
            msg,
            kind="overloaded",
            status_code=status,
            retryable=True,
            retry_after_s=retry_after,
            body=body,
        )
    if status in _RETRYABLE_SERVER_STATUSES:
        return ProviderError(
            msg,
            kind="server_error",
            status_code=status,
            retryable=True,
            retry_after_s=retry_after,
            body=body,
        )
    if status is not None and 500 <= status < 600:
        return ProviderError(
            msg,
            kind="server_error",
            status_code=status,
            retryable=False,
            retry_after_s=retry_after,
            body=body,
        )
    if status == 408:
        return ProviderError(
            msg,
            kind="timeout",
            status_code=status,
            retryable=True,
            retry_after_s=retry_after,
            body=body,
        )
    if status in (401, 403):
        return ProviderError(
            msg,
            kind="auth",
            status_code=status,
            retryable=False,
            retry_after_s=retry_after,
            body=body,
        )
    if status in (400, 413, 422):
        combined = f"{reason} {body}"
        if _is_context_overflow_text(combined):
            return ProviderError(
                msg,
                kind="context_overflow",
                status_code=status,
                retryable=False,
                retry_after_s=retry_after,
                body=body,
            )
        return ProviderError(
            msg,
            kind="bad_request",
            status_code=status,
            retryable=False,
            retry_after_s=retry_after,
            body=body,
        )
    if status is not None and 400 <= status < 500:
        return ProviderError(
            msg,
            kind="bad_request",
            status_code=status,
            retryable=False,
            retry_after_s=retry_after,
            body=body,
        )
    return ProviderError(
        msg,
        kind="unknown",
        status_code=status,
        retryable=False,
        retry_after_s=retry_after,
        body=body,
    )


def classify_http_error(exc: Exception) -> ProviderError:
    """Classify an HTTP/httpx/urllib/socket exception into a structured :class:`ProviderError`."""
    if isinstance(exc, ProviderError):
        return exc

    if httpx is not None and isinstance(exc, httpx.HTTPStatusError):
        resp = exc.response
        status = int(resp.status_code) if getattr(resp, "status_code", None) is not None else None
        try:
            body = resp.text[:16384]
        except Exception:  # noqa: BLE001
            body = ""
        reason = str(getattr(resp, "reason_phrase", "") or "") or str(exc)
        return _classify_http_status(status, body, reason, getattr(resp, "headers", None))

    if httpx is not None and isinstance(exc, httpx.TimeoutException):
        return ProviderError(
            f"Provider request timed out: {exc}",
            kind="timeout",
            retryable=True,
        )

    if httpx is not None and isinstance(exc, httpx.TransportError):
        return ProviderError(
            f"Provider network error: {exc}",
            kind="network",
            retryable=True,
        )

    if isinstance(exc, urllib.error.HTTPError):
        status = int(exc.code) if exc.code is not None else None
        body = _extract_http_error_body(exc)
        reason = str(getattr(exc, "reason", "") or exc)
        return _classify_http_status(status, body, reason, getattr(exc, "headers", None))

    if isinstance(exc, TimeoutError):
        return ProviderError(
            f"Provider request timed out: {exc}",
            kind="timeout",
            retryable=True,
        )

    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError):
            return ProviderError(
                f"Provider request timed out: {reason}",
                kind="timeout",
                retryable=True,
            )
        return ProviderError(
            f"Provider network error: {reason or exc}",
            kind="network",
            retryable=True,
        )

    if isinstance(
        exc,
        (
            http.client.IncompleteRead,
            http.client.HTTPException,
            ConnectionError,
            BlockingIOError,
            socket.gaierror,
        ),
    ) or (isinstance(exc, OSError) and getattr(exc, "errno", None) in _RETRYABLE_OS_ERRNOS):
        return ProviderError(
            f"Provider network error: {exc}",
            kind="network",
            retryable=True,
        )

    return ProviderError(f"Provider error: {exc}", kind="unknown", retryable=False)


def classify_stream_error(err_obj: Any, *, raw_body: str = "") -> ProviderError:
    """Classify an HTTP-200 SSE/JSON error payload into a structured :class:`ProviderError`."""
    if isinstance(err_obj, ProviderError):
        return err_obj

    inner: Any = err_obj
    if isinstance(inner, dict) and isinstance(inner.get("error"), dict):
        inner = inner["error"]

    err_type = ""
    err_code = ""
    grpc_status = ""
    message = ""
    status_code: int | None = None

    if isinstance(inner, dict):
        err_type = str(inner.get("type") or "").strip().lower()
        code_raw = inner.get("code")
        err_code = str(code_raw or "").strip().lower()
        grpc_status = str(inner.get("status") or "").strip().upper()
        message = str(inner.get("message") or "").strip()
        if isinstance(code_raw, int) and 100 <= code_raw < 600:
            status_code = code_raw
        elif isinstance(code_raw, str) and code_raw.isdigit() and 100 <= int(code_raw) < 600:
            status_code = int(code_raw)
        elif isinstance(inner.get("status_code"), int):
            status_code = inner["status_code"]
    else:
        message = str(inner or "").strip()

    body = raw_body or (
        json.dumps(err_obj, ensure_ascii=False) if isinstance(err_obj, dict) else message
    )
    if len(body) > 16384:
        body = body[:16384]

    label = err_type or err_code or grpc_status or (str(status_code) if status_code else "error")
    detail = message or body[:300]
    display_msg = f"Stream error ({label}): {detail}" if detail else f"Stream error ({label})"
    combined = f"{err_type} {err_code} {grpc_status} {message}".lower()

    if (
        _is_context_overflow_text(combined)
        or err_code in ("context_length_exceeded", "max_tokens_exceeded", "string_above_max_length")
        or err_type == "request_too_large"
    ):
        return ProviderError(
            display_msg,
            kind="context_overflow",
            status_code=status_code,
            retryable=False,
            body=body,
        )

    if (
        status_code == 529
        or "overloaded" in err_type
        or "overloaded" in err_code
        or "overloaded" in message.lower()
    ):
        return ProviderError(
            display_msg,
            kind="overloaded",
            status_code=status_code,
            retryable=True,
            body=body,
        )

    if (
        status_code == 429
        or "rate_limit" in err_type
        or "rate_limit" in err_code
        or grpc_status == "RESOURCE_EXHAUSTED"
        or "rate limit" in message.lower()
        or "too many requests" in message.lower()
    ):
        return ProviderError(
            display_msg,
            kind="rate_limit",
            status_code=status_code,
            retryable=True,
            body=body,
        )

    if (
        status_code == 408
        or "timeout" in err_type
        or "timeout" in err_code
        or grpc_status == "DEADLINE_EXCEEDED"
    ):
        return ProviderError(
            display_msg,
            kind="timeout",
            status_code=status_code,
            retryable=True,
            body=body,
        )

    if (
        status_code in (401, 403)
        or err_type in ("authentication_error", "permission_error")
        or err_code in ("invalid_api_key", "authentication_error", "unauthorized")
        or grpc_status in ("UNAUTHENTICATED", "PERMISSION_DENIED")
    ):
        return ProviderError(
            display_msg,
            kind="auth",
            status_code=status_code,
            retryable=False,
            body=body,
        )

    if (
        status_code in _RETRYABLE_SERVER_STATUSES
        or err_type in ("api_error", "server_error", "internal_error")
        or err_code in ("server_error", "internal_error", "service_unavailable", "bad_gateway")
        or grpc_status in ("INTERNAL", "UNAVAILABLE")
    ):
        return ProviderError(
            display_msg,
            kind="server_error",
            status_code=status_code,
            retryable=True,
            body=body,
        )

    if status_code is not None and 500 <= status_code < 600:
        return ProviderError(
            display_msg,
            kind="server_error",
            status_code=status_code,
            retryable=False,
            body=body,
        )

    if (
        (status_code is not None and 400 <= status_code < 500)
        or err_type in ("invalid_request_error", "bad_request_error")
        or grpc_status == "INVALID_ARGUMENT"
    ):
        return ProviderError(
            display_msg,
            kind="bad_request",
            status_code=status_code,
            retryable=False,
            body=body,
        )

    return ProviderError(
        display_msg,
        kind="unknown",
        status_code=status_code,
        retryable=False,
        body=body,
    )


DEFAULT_REQUEST_TIMEOUT_S = 180.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BASE_DELAY_S = 0.5
DEFAULT_RETRY_MAX_DELAY_S = 8.0


def retry_kwargs_from_config(config: Any) -> dict[str, Any]:
    """Extract non-None retry parameters from a ProviderConfig-like object."""
    kwargs: dict[str, Any] = {}
    max_r = getattr(config, "max_retries", None)
    if isinstance(max_r, int) and not isinstance(max_r, bool) and max_r >= 0:
        kwargs["max_retries"] = max_r
    base_d = getattr(config, "retry_base_delay_s", None)
    if isinstance(base_d, (int, float)) and not isinstance(base_d, bool) and base_d >= 0:
        kwargs["base_delay_s"] = float(base_d)
    max_d = getattr(config, "retry_max_delay_s", None)
    if isinstance(max_d, (int, float)) and not isinstance(max_d, bool) and max_d >= 0:
        kwargs["max_delay_s"] = float(max_d)
    return kwargs


def resolve_timeout_s(req_timeout_s: float | None, config: Any) -> float:
    """Resolve effective request timeout, honoring ProviderConfig.timeout_s over default 180s."""
    cfg_timeout = getattr(config, "timeout_s", None)
    if (
        isinstance(cfg_timeout, (int, float))
        and not isinstance(cfg_timeout, bool)
        and cfg_timeout > 0
        and (req_timeout_s is None or float(req_timeout_s) == DEFAULT_REQUEST_TIMEOUT_S)
    ):
        return max(1.0, float(cfg_timeout))
    val = DEFAULT_REQUEST_TIMEOUT_S if req_timeout_s is None else float(req_timeout_s)
    return max(1.0, val)


def _compute_retry_delay(
    attempt: int,
    err: ProviderError,
    *,
    base_delay_s: float,
    max_delay_s: float,
) -> float:
    cap = max(0.0, float(max_delay_s))
    if err.retry_after_s is not None:
        return min(cap, max(0.0, float(err.retry_after_s)))
    exp_delay = min(cap, max(0.0, float(base_delay_s)) * (2**attempt))
    return exp_delay * (0.5 + random.random() * 0.5)


def _system_proxies_key() -> tuple[tuple[str, str], ...]:
    try:
        proxies = urllib.request.getproxies()
    except Exception:  # noqa: BLE001
        return ()
    if not isinstance(proxies, dict):
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in proxies.items()))


def _proxy_tls_env_key() -> tuple[Any, ...]:
    return (
        *(os.environ.get(k) for k in _PROXY_TLS_ENV_VARS),
        _system_proxies_key(),
        id(_TEST_TRANSPORT),
    )


def _get_httpx_client() -> Any:
    """Return a cached pooled :class:`httpx.Client` honoring proxy & TLS env.

    HTTP/2 multiplexing is intentionally disabled on the shared sync client:
    multiple concurrent subagent worker threads streaming SSE responses from the
    same host over a single multiplexed ``httpcore`` HTTP/2 SSLSocket can race
    and raise ``Errno 35`` (``EAGAIN``) on macOS. HTTP/1.1 gives each in-flight
    stream its own dedicated pooled connection.
    """
    from ..tls import configure_tls

    assert httpx is not None
    tls_strategy = configure_tls()
    key = (*_proxy_tls_env_key(), tls_strategy)
    with _CLIENT_LOCK:
        global _CACHED_CLIENT, _CACHED_CLIENT_KEY
        if _CACHED_CLIENT is not None and _CACHED_CLIENT_KEY == key:
            return _CACHED_CLIENT
        ssl_ctx = ssl.create_default_context()
        kwargs: dict[str, Any] = {
            "http2": False,
            "trust_env": True,
            "follow_redirects": True,
            "verify": ssl_ctx,
            "limits": httpx.Limits(
                max_connections=64,
                max_keepalive_connections=20,
                keepalive_expiry=30.0,
            ),
        }
        if _TEST_TRANSPORT is not None:
            kwargs["transport"] = _TEST_TRANSPORT
        client = httpx.Client(**kwargs)
        _CACHED_CLIENT = client
        _CACHED_CLIENT_KEY = key
        return client


def set_httpx_transport_for_tests(transport: Any | None) -> None:
    """Install (or clear) a custom ``httpx`` transport for unit tests."""
    global _TEST_TRANSPORT
    with _CLIENT_LOCK:
        _TEST_TRANSPORT = transport
        old_client = _CACHED_CLIENT
        globals()["_CACHED_CLIENT"] = None
        globals()["_CACHED_CLIENT_KEY"] = None
        if old_client is not None:
            try:
                old_client.close()
            except Exception:  # noqa: BLE001
                pass


def close_httpx_client() -> None:
    """Close and clear the cached pooled :class:`httpx.Client`, if open."""
    with _CLIENT_LOCK:
        global _CACHED_CLIENT, _CACHED_CLIENT_KEY
        old_client = _CACHED_CLIENT
        _CACHED_CLIENT = None
        _CACHED_CLIENT_KEY = None
        if old_client is not None:
            try:
                old_client.close()
            except Exception:  # noqa: BLE001
                pass


class _HttpxStreamAdapter:
    """File/iterator-compatible adapter over an open ``httpx.Client.stream`` response."""

    def __init__(self, cm: Any, resp: Any, cancel_scope: RequestCancelScope | None = None) -> None:
        self._cm = cm
        self._resp = resp
        self._closed = False
        self._cancel_scope = cancel_scope
        if cancel_scope is not None:
            if not cancel_scope.register(self.close):
                raise ConnectionAbortedError("HTTP request cancelled")

    @property
    def status(self) -> int:
        return int(self._resp.status_code)

    @property
    def status_code(self) -> int:
        return int(self._resp.status_code)

    @property
    def headers(self) -> Any:
        return self._resp.headers

    def read(self) -> bytes:
        try:
            return bytes(self._resp.read())
        finally:
            self.close()

    def __iter__(self) -> Iterator[bytes]:
        return self._resp.iter_bytes()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._cancel_scope is not None:
            self._cancel_scope.unregister(self.close)
        try:
            self._cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self) -> _HttpxStreamAdapter:
        return self

    def __exit__(self, *exc_info: Any) -> bool:
        if self._closed:
            return False
        self._closed = True
        if self._cancel_scope is not None:
            self._cancel_scope.unregister(self.close)
        try:
            return bool(self._cm.__exit__(*exc_info))
        except Exception:  # noqa: BLE001
            return False


def open_http_request(req: Any, *, timeout_s: float) -> Any:
    """Open an HTTP request using pooled ``httpx`` (or monkeypatched ``urllib``)."""
    from ..tls import configure_tls

    configure_tls()
    timeout = max(0.01, float(timeout_s))
    if isinstance(req, urllib.request.Request):
        has_ua = any(
            k.lower() == "user-agent" for k in (*req.headers.keys(), *req.unredirected_hdrs.keys())
        )
        if not has_ua:
            req.add_header("User-Agent", DEFAULT_USER_AGENT)

    # Preserve full compatibility for unit tests that monkeypatch urllib.request.urlopen.
    if (
        urllib.request.urlopen is not _ORIG_URLOPEN
        or httpx is None
        or not isinstance(req, urllib.request.Request)
    ):
        return urllib.request.urlopen(req, timeout=timeout)

    method = req.get_method()
    url = req.full_url
    headers = {k: str(v) for k, v in req.header_items()}
    content = req.data
    cancel_scope = _ACTIVE_CANCEL_SCOPE.get()
    if cancel_scope is not None and cancel_scope.cancelled:
        raise ConnectionAbortedError("HTTP request cancelled")
    client = _get_httpx_client()
    cm = client.stream(
        method,
        url,
        headers=headers,
        content=content,
        timeout=httpx.Timeout(timeout, connect=min(30.0, timeout)),
    )
    resp = cm.__enter__()
    if resp.status_code >= 400:
        try:
            resp.read()
        finally:
            try:
                cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        resp.raise_for_status()
    return _HttpxStreamAdapter(cm, resp, cancel_scope=cancel_scope)


def urlopen_with_retry(
    make_req: Callable[[], urllib.request.Request],
    *,
    timeout_s: float,
    max_retries: int = 3,
    base_delay_s: float = 0.5,
    max_delay_s: float = 8.0,
    sleep_fn: Callable[[float], Any] | None = None,
) -> Any:
    """Open an HTTP request with exponential backoff + jitter for retryable errors."""
    timeout = max(0.01, float(timeout_s))
    retries = max(0, int(max_retries))
    do_sleep = sleep_fn if sleep_fn is not None else time.sleep
    for attempt in range(retries + 1):
        try:
            req = make_req()
            return open_http_request(req, timeout_s=timeout)
        except (ProviderError, *_TRANSPORT_EXCEPTIONS) as exc:
            err = classify_http_error(exc)
            if not err.retryable or attempt >= retries:
                raise err from exc
            delay = _compute_retry_delay(
                attempt,
                err,
                base_delay_s=base_delay_s,
                max_delay_s=max_delay_s,
            )
            do_sleep(delay)
    raise ProviderError("Exhausted retries without response", kind="unknown", retryable=False)


def read_json_with_retry(
    make_req: Callable[[], urllib.request.Request],
    *,
    timeout_s: float,
    max_retries: int = 3,
    base_delay_s: float = 0.5,
    max_delay_s: float = 8.0,
    sleep_fn: Callable[[float], Any] | None = None,
    on_response: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    """Open an HTTP request and read its JSON response with retry on transport errors."""
    retries = max(0, int(max_retries))
    do_sleep = sleep_fn if sleep_fn is not None else time.sleep
    for attempt in range(retries + 1):
        try:
            with urlopen_with_retry(
                make_req,
                timeout_s=timeout_s,
                max_retries=0,
                sleep_fn=do_sleep,
            ) as resp:
                if on_response is not None:
                    on_response(resp)
                raw_bytes = resp.read()
            return json.loads(raw_bytes.decode("utf-8"))
        except (ProviderError, *_TRANSPORT_EXCEPTIONS) as exc:
            err = classify_http_error(exc)
            if not err.retryable or attempt >= retries:
                raise err from exc
            delay = _compute_retry_delay(
                attempt,
                err,
                base_delay_s=base_delay_s,
                max_delay_s=max_delay_s,
            )
            do_sleep(delay)
    raise ProviderError("Exhausted retries without response", kind="unknown", retryable=False)


class _TrackingResponse:
    """Proxy over a urllib HTTP response that records whether any stream chunks were yielded."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.chunks_yielded = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __enter__(self) -> _TrackingResponse:
        if hasattr(self._inner, "__enter__"):
            self._inner.__enter__()
        return self

    def __exit__(self, *exc_info: Any) -> Any:
        if hasattr(self._inner, "__exit__"):
            return self._inner.__exit__(*exc_info)
        return False

    def __iter__(self) -> Iterator[Any]:
        for chunk in self._inner:
            if chunk:
                self.chunks_yielded += 1
            yield chunk


def stream_with_retry(
    make_req: Callable[[], urllib.request.Request],
    consume_fn: Callable[
        [Any, Callable[[str], Any] | None, Callable[[str], Any] | None],
        T,
    ],
    *,
    timeout_s: float,
    on_delta: Callable[[str], Any] | None = None,
    on_reasoning_delta: Callable[[str], Any] | None = None,
    max_retries: int = 3,
    base_delay_s: float = 0.5,
    max_delay_s: float = 8.0,
    sleep_fn: Callable[[float], Any] | None = None,
) -> T:
    """Open and consume an SSE stream, retrying only if NO chunks/deltas have been emitted yet."""
    retries = max(0, int(max_retries))
    do_sleep = sleep_fn if sleep_fn is not None else time.sleep
    for attempt in range(retries + 1):
        emitted_any = False
        tracked: _TrackingResponse | None = None

        def _wrap_delta(chunk: str) -> Any:
            nonlocal emitted_any
            if chunk:
                emitted_any = True
            if on_delta is not None:
                return on_delta(chunk)
            return None

        def _wrap_reasoning(chunk: str) -> Any:
            nonlocal emitted_any
            if chunk:
                emitted_any = True
            if on_reasoning_delta is not None:
                return on_reasoning_delta(chunk)
            return None

        try:
            raw_resp = urlopen_with_retry(
                make_req,
                timeout_s=timeout_s,
                max_retries=0,
                sleep_fn=do_sleep,
            )
            tracked = _TrackingResponse(raw_resp)
            with tracked:
                return consume_fn(tracked, _wrap_delta, _wrap_reasoning)
        except (ProviderError, *_TRANSPORT_EXCEPTIONS) as exc:
            err = classify_http_error(exc)
            # For structured HTTP-200 SSE error events (ProviderError raised by the SSE
            # consumer), allow retry if no text/reasoning delta has been emitted yet.
            # For raw transport/socket drops (IncompleteRead/ConnectionError/URLError),
            # never retry once any stream chunk has been yielded.
            if isinstance(exc, ProviderError):
                already_emitted = emitted_any
            else:
                already_emitted = emitted_any or (
                    tracked is not None and tracked.chunks_yielded > 0
                )
            if already_emitted or not err.retryable or attempt >= retries:
                raise err from exc
            delay = _compute_retry_delay(
                attempt,
                err,
                base_delay_s=base_delay_s,
                max_delay_s=max_delay_s,
            )
            do_sleep(delay)
    raise ProviderError("Exhausted retries without response", kind="unknown", retryable=False)


__all__ = [
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_REQUEST_TIMEOUT_S",
    "DEFAULT_RETRY_BASE_DELAY_S",
    "DEFAULT_RETRY_MAX_DELAY_S",
    "DEFAULT_USER_AGENT",
    "ProviderError",
    "classify_http_error",
    "classify_stream_error",
    "close_httpx_client",
    "open_http_request",
    "read_json_with_retry",
    "resolve_timeout_s",
    "retry_kwargs_from_config",
    "set_httpx_transport_for_tests",
    "stream_with_retry",
    "urlopen_with_retry",
]
