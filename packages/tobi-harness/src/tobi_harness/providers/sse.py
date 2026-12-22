"""Shared stdlib SSE (Server-Sent Events) reader and thread-to-async bridge."""

from __future__ import annotations

import asyncio
import codecs
import inspect
import threading
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any

from .retry import RequestCancelScope
from .types import ProviderResponse


def is_json_content_type(resp: Any) -> bool:
    """Return True if an HTTP response returned JSON instead of an SSE stream."""
    headers = getattr(resp, "headers", None)
    ctype = ""
    if headers is not None and hasattr(headers, "get"):
        ctype = str(headers.get("Content-Type") or "")
    low = ctype.lower()
    return "application/json" in low and "text/event-stream" not in low


def iter_sse_events(resp: Any) -> Iterator[tuple[str | None, str]]:
    """Yield ``(event_name, data_str)`` tuples from an HTTP SSE byte/text stream."""
    event_name: str | None = None
    data_lines: list[str] = []
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    buf = ""

    def _process_line(raw_line: str) -> tuple[str | None, str] | None:
        nonlocal event_name
        line = raw_line.rstrip("\r\n")
        if not line:
            if data_lines or event_name is not None:
                payload = (event_name, "\n".join(data_lines))
                event_name = None
                data_lines.clear()
                return payload
            return None

        if line.startswith(":"):
            return None

        field, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field == "event":
            event_name = value
        elif field == "data":
            data_lines.append(value)
        return None

    for raw in resp:
        if isinstance(raw, (bytes, bytearray)):
            buf += decoder.decode(bytes(raw), final=False)
        else:
            buf += str(raw)

        while True:
            nl = buf.find("\n")
            if nl < 0:
                break
            line_chunk = buf[: nl + 1]
            buf = buf[nl + 1 :]
            item = _process_line(line_chunk)
            if item is not None:
                yield item

    buf += decoder.decode(b"", final=True)
    if buf:
        item = _process_line(buf)
        if item is not None:
            yield item

    if data_lines or event_name is not None:
        yield event_name, "\n".join(data_lines)


async def bridge_sync_stream(
    sync_fn: Callable[[Callable[[str], None] | None], ProviderResponse],
    on_delta: Callable[[str], Any] | None = None,
) -> ProviderResponse:
    """Run a blocking SSE stream reader on a worker thread and deliver deltas live."""
    if on_delta is None:
        return await asyncio.to_thread(sync_fn, None)

    loop = asyncio.get_running_loop()
    pending: deque[str] = deque()
    wakeup_scheduled = False
    finished: tuple[str, Any] | None = None
    notify_event = asyncio.Event()
    lock = threading.Lock()

    def _wakeup() -> None:
        notify_event.set()

    def _emit_from_thread(chunk: str) -> None:
        nonlocal wakeup_scheduled
        if not chunk:
            return
        need_wake = False
        with lock:
            pending.append(chunk)
            if not wakeup_scheduled:
                wakeup_scheduled = True
                need_wake = True
        if need_wake:
            try:
                loop.call_soon_threadsafe(_wakeup)
            except RuntimeError:
                pass

    cancel_scope = RequestCancelScope()

    def _worker() -> ProviderResponse:
        nonlocal finished, wakeup_scheduled
        token = cancel_scope.bind()
        try:
            resp = sync_fn(_emit_from_thread)
        except BaseException as exc:  # noqa: BLE001
            with lock:
                finished = ("error", exc)
                need_wake = not wakeup_scheduled
                wakeup_scheduled = True
            if need_wake:
                try:
                    loop.call_soon_threadsafe(_wakeup)
                except RuntimeError:
                    pass
            raise
        finally:
            RequestCancelScope.reset(token)
        with lock:
            finished = ("done", resp)
            need_wake = not wakeup_scheduled
            wakeup_scheduled = True
        if need_wake:
            try:
                loop.call_soon_threadsafe(_wakeup)
            except RuntimeError:
                pass
        return resp

    worker_task = asyncio.create_task(asyncio.to_thread(_worker))
    try:
        while True:
            await notify_event.wait()
            with lock:
                notify_event.clear()
                wakeup_scheduled = False
                chunks = list(pending)
                pending.clear()
                fin = finished
            if chunks:
                is_coro_fn = inspect.iscoroutinefunction(on_delta)
                for chunk in chunks:
                    res = on_delta(chunk)
                    if is_coro_fn or inspect.isawaitable(res):
                        await res
            if fin is not None:
                kind, val = fin
                if kind == "error":
                    await worker_task
                    raise val
                await worker_task
                return val
    except BaseException:
        cancel_scope.cancel()
        if not worker_task.done():
            worker_task.cancel()
        raise


async def bridge_dual_sync_stream(
    sync_fn: Callable[
        [Callable[[str], None] | None, Callable[[str], None] | None], ProviderResponse
    ],
    on_delta: Callable[[str], Any] | None = None,
    on_reasoning_delta: Callable[[str], Any] | None = None,
) -> ProviderResponse:
    """Run a blocking SSE stream reader on a worker thread, bridging text & reasoning deltas."""
    if on_delta is None and on_reasoning_delta is None:
        return await asyncio.to_thread(sync_fn, None, None)

    loop = asyncio.get_running_loop()
    pending: deque[tuple[str, str]] = deque()
    wakeup_scheduled = False
    finished: tuple[str, Any] | None = None
    notify_event = asyncio.Event()
    lock = threading.Lock()

    def _wakeup() -> None:
        notify_event.set()

    def _enqueue(kind: str, chunk: str) -> None:
        nonlocal wakeup_scheduled
        if not chunk:
            return
        need_wake = False
        with lock:
            pending.append((kind, chunk))
            if not wakeup_scheduled:
                wakeup_scheduled = True
                need_wake = True
        if need_wake:
            try:
                loop.call_soon_threadsafe(_wakeup)
            except RuntimeError:
                pass

    emit_text = (lambda c: _enqueue("text", c)) if on_delta is not None else None
    emit_reasoning = (
        (lambda c: _enqueue("reasoning", c)) if on_reasoning_delta is not None else None
    )

    cancel_scope = RequestCancelScope()

    def _worker() -> ProviderResponse:
        nonlocal finished, wakeup_scheduled
        token = cancel_scope.bind()
        try:
            resp = sync_fn(emit_text, emit_reasoning)
        except BaseException as exc:  # noqa: BLE001
            with lock:
                finished = ("error", exc)
                need_wake = not wakeup_scheduled
                wakeup_scheduled = True
            if need_wake:
                try:
                    loop.call_soon_threadsafe(_wakeup)
                except RuntimeError:
                    pass
            raise
        finally:
            RequestCancelScope.reset(token)
        with lock:
            finished = ("done", resp)
            need_wake = not wakeup_scheduled
            wakeup_scheduled = True
        if need_wake:
            try:
                loop.call_soon_threadsafe(_wakeup)
            except RuntimeError:
                pass
        return resp

    worker_task = asyncio.create_task(asyncio.to_thread(_worker))
    try:
        while True:
            await notify_event.wait()
            with lock:
                notify_event.clear()
                wakeup_scheduled = False
                items = list(pending)
                pending.clear()
                fin = finished
            for kind, chunk in items:
                cb = on_reasoning_delta if kind == "reasoning" else on_delta
                if cb is not None:
                    res = cb(chunk)
                    if inspect.isawaitable(res):
                        await res
            if fin is not None:
                kind, val = fin
                if kind == "error":
                    await worker_task
                    raise val
                await worker_task
                return val
    except BaseException:
        cancel_scope.cancel()
        if not worker_task.done():
            worker_task.cancel()
        raise


__all__ = [
    "bridge_dual_sync_stream",
    "bridge_sync_stream",
    "is_json_content_type",
    "iter_sse_events",
]
