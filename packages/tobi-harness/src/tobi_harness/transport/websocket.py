"""Minimal pure-stdlib RFC 6455 WebSocket text-frame codec.

Only what Tobi needs: server-side handshake accept-key, reading/writing text
frames, ping/pong, and close. No third-party dependency (``websockets`` is
optional and never required). Supports fragmentation on read; writes are
unfragmented.
"""

from __future__ import annotations

import base64
import hashlib
import struct
from typing import Any

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WsClosed(Exception):
    """Raised when the underlying WebSocket byte stream reaches EOF unexpectedly."""


def accept_key(client_key: str) -> str:
    """Compute the RFC 6455 ``Sec-WebSocket-Accept`` header value."""
    sha1 = hashlib.sha1((client_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(sha1).decode("ascii")


def build_frame(payload: bytes, opcode: int = OP_TEXT, fin: bool = True) -> bytes:
    """Encode an unmasked server-to-client RFC 6455 WebSocket frame."""
    b0 = (0x80 if fin else 0) | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", b0, length)
    elif length < (1 << 16):
        header = struct.pack("!BBH", b0, 126, length)
    else:
        header = struct.pack("!BBQ", b0, 127, length)
    return header + payload


def build_close(code: int = 1000, reason: str = "") -> bytes:
    """Build a WebSocket CLOSE control frame with status code and UTF-8 reason."""
    return build_frame(struct.pack("!H", code) + reason.encode("utf-8"), OP_CLOSE)


def build_pong(payload: bytes = b"") -> bytes:
    """Build a WebSocket PONG control frame echoing ``payload``."""
    return build_frame(payload, OP_PONG)


_XOR_CHUNK_SIZE = 32768


def _xor_mask(payload: bytes, mask: bytes) -> bytes:
    """Apply RFC 6455 4-byte XOR mask in 32 KiB chunks via C-level int XOR."""
    n = len(payload)
    if n == 0:
        return b""
    if n <= _XOR_CHUNK_SIZE:
        full_mask = (mask * ((n >> 2) + 1))[:n]
        return (int.from_bytes(payload, "little") ^ int.from_bytes(full_mask, "little")).to_bytes(
            n, "little"
        )
    mask_int = int.from_bytes(mask * (_XOR_CHUNK_SIZE >> 2), "little")
    mv = memoryview(payload)
    out = bytearray(n)
    out_mv = memoryview(out)
    pos = 0
    while pos + _XOR_CHUNK_SIZE <= n:
        v = int.from_bytes(mv[pos : pos + _XOR_CHUNK_SIZE], "little") ^ mask_int
        out_mv[pos : pos + _XOR_CHUNK_SIZE] = v.to_bytes(_XOR_CHUNK_SIZE, "little")
        pos += _XOR_CHUNK_SIZE
    rem = n - pos
    if rem:
        rem_mask = (mask * ((rem >> 2) + 1))[:rem]
        v = int.from_bytes(mv[pos:], "little") ^ int.from_bytes(rem_mask, "little")
        out_mv[pos:] = v.to_bytes(rem, "little")
    return bytes(out)


def read_exact(stream_reader: Any, n: int) -> bytes:
    """Read exactly ``n`` bytes from a file-like object (blocking)."""
    if n <= 0:
        return b""
    first = stream_reader.read(n)
    if not first:
        raise WsClosed("stream ended")
    got = len(first)
    if got == n:
        return first
    buf = bytearray(n)
    mv = memoryview(buf)
    mv[:got] = first
    while got < n:
        chunk = stream_reader.read(n - got)
        if not chunk:
            raise WsClosed("stream ended")
        clen = len(chunk)
        mv[got : got + clen] = chunk
        got += clen
    return bytes(buf)


def read_frame(rfile: Any, *, mask_required_from_client: bool = True) -> tuple[int, bytes, bool]:
    """Read one RFC 6455 frame and return ``(opcode, payload, fin)``.

    Fragment reassembly is left to the caller so control frames can be interleaved.
    """
    header = read_exact(rfile, 2)
    b0, b1 = header[0], header[1]
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        length = struct.unpack("!H", read_exact(rfile, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", read_exact(rfile, 8))[0]
    mask = read_exact(rfile, 4) if masked else None
    payload = read_exact(rfile, length) if length else b""
    if mask:
        payload = _xor_mask(payload, mask)
    return opcode, payload, fin


def read_message(rfile: Any) -> str | None:
    """Read a full (possibly fragmented) text message. Returns None on close."""
    parts: list[bytes] = []
    while True:
        opcode, payload, fin = read_frame(rfile)
        if opcode == OP_CLOSE:
            return None
        if opcode == OP_PING:
            # Caller should pong; poke back on best effort via return sentinel.
            # We surface ping as a no-op control frame (payload is empty text).
            continue
        if opcode == OP_PONG:
            continue
        if opcode in (OP_TEXT, OP_BINARY):
            parts.append(payload)
        elif opcode == OP_CONT:
            parts.append(payload)
        else:
            continue
        if fin:
            data = b"".join(parts)
            return data.decode("utf-8", errors="replace")


__all__ = [
    "OP_CLOSE",
    "OP_PING",
    "OP_PONG",
    "OP_TEXT",
    "WsClosed",
    "accept_key",
    "build_close",
    "build_frame",
    "build_pong",
    "read_exact",
    "read_frame",
    "read_message",
]
