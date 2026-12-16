"""Tests for headless ``-p`` print mode (text / json / stream-json)."""

from __future__ import annotations

import asyncio
import io
import json
from contextlib import redirect_stdout

from tobi_cli import _runtime, cli


def _run_print(argv, fake_kernel):
    _runtime._try_build_kernel = lambda: fake_kernel  # type: ignore[assignment]
    args = cli.build_parser().parse_args(argv)
    args.prompt = None
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = asyncio.run(asyncio.wait_for(_runtime.dispatch(args), timeout=15))
    return rc, buf.getvalue()


def test_print_json_shape(fake_kernel) -> None:
    rc, out = _run_print(["-p", "hello there", "--output-format", "json"], fake_kernel)
    assert rc == 0
    summary = json.loads(out.strip())
    assert summary["text"] == "echo:hello there"
    assert summary["thread_id"] == "thr_001"
    assert summary["telemetry"]["model"] == "claude-sonnet-4-5"


def test_print_text_default(fake_kernel) -> None:
    rc, out = _run_print(["-p", "ping"], fake_kernel)
    assert rc == 0
    assert "echo:ping" in out


def test_print_stream_json_emits_events(fake_kernel) -> None:
    rc, out = _run_print(["-p", "stream me", "--output-format", "stream-json"], fake_kernel)
    assert rc == 0
    events = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
    names = {e.get("event") for e in events}
    assert "turn.completed" in names
    # Each line is a valid {event, payload} record.
    for e in events:
        assert "event" in e and "payload" in e
