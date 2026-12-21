"""Layered concurrent Programmatic Tool Calling (PTC) runtime for Tobi.

Aligned with MiniMax Code's proven layered PTC architecture:
- Top-level control tools stay direct-only (never proxied inside ``ptc_exec``).
- High-frequency tools (``read_file``, ``grep``, ``glob``, ``apply_patch``,
  ``shell``, deferred/MCP tools, and trusted ``.tobi/tools/``) are exposed via
  an async ``tobi`` SDK inside an isolated, AST-restricted Python worker
  subprocess with sanitized environment variables (zero host secrets, zero
  direct ``open``/``os``/``subprocess``/``socket`` access—all I/O routes
  through ``kernel._execute_tool``).
- Read-only concurrency-safe calls run up to 4-way parallel
  (``asyncio.Semaphore(4)`` + ``_OFFLOAD_SYNC_TOOLS=True``); mutating/sequential
  calls (``apply_patch``, ``shell``, approval-gated calls) are strictly
  serialized by the host scheduler even inside ``asyncio.gather``.
- ``PtcBatchClock`` registers on ``st._active_ptc_clocks`` so
  ``KernelApprovalsMixin._request_approval`` pauses wall-clock accounting only
  while awaiting user decisions (including nested approvals).
- Wide inside (8 MiB per child call) / narrow outside (64 KiB structured
  compression in ``agent_loop_tools`` + full verbatim ``ArchiveStore`` spill).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..sandbox.process_tree import kill_process_tree
from ..sandbox.subproc import spawn_async
from .core import ToolResult
from .registry import _OFFLOAD_SYNC_TOOLS
from .structured_compress import PTC_INNER_MAX_BYTES

PTC_DEFAULT_TIMEOUT_S = 120.0
PTC_MAX_TIMEOUT_S = 600.0
PTC_READ_CONCURRENCY = 4
PTC_MAX_CHILD_CALLS = 128
PTC_MAX_RECURSION_DEPTH = 1  # ptc_exec (0) -> project_tool (1); deeper recursion blocked
_STDERR_CAP_BYTES = 16 * 1024

_PTC_DEPTH_CV: contextvars.ContextVar[int] = contextvars.ContextVar("_PTC_DEPTH_CV", default=0)

# Control-plane tools stay top-level only (never callable as PTC children).
PTC_DIRECT_ONLY_TOOLS = frozenset(
    {
        "ptc_exec",
        "ask_user_question",
        "enter_plan_mode",
        "exit_plan_mode",
        "update_plan",
        "subagent",
        "plugin",
        "automation",
        "context",
        "render_widget",
        "search_marketplace",
        "view_image",
    }
)

_SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "LANG",
    "LC_ALL",
)


def _sanitized_worker_env() -> dict[str, str]:
    """Build a minimal environment for the PTC worker with zero host API keys/tokens."""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONSAFEPATH"] = "1"
    return env


@dataclass(eq=False)
class PtcBatchClock:
    """Wall-clock budget for one PTC execution that pauses during user approvals."""

    timeout_s: float = PTC_DEFAULT_TIMEOUT_S
    started_at: float = field(default_factory=time.monotonic)
    paused_total_s: float = 0.0
    _pause_depth: int = 0
    _pause_started_at: float | None = None

    def pause(self) -> None:
        if self._pause_depth == 0:
            self._pause_started_at = time.monotonic()
        self._pause_depth += 1

    def resume(self) -> None:
        if self._pause_depth <= 0:
            return
        self._pause_depth -= 1
        if self._pause_depth == 0 and self._pause_started_at is not None:
            self.paused_total_s += max(0.0, time.monotonic() - self._pause_started_at)
            self._pause_started_at = None

    @property
    def active_elapsed_s(self) -> float:
        now = time.monotonic()
        extra_pause = (
            max(0.0, now - self._pause_started_at)
            if self._pause_depth > 0 and self._pause_started_at is not None
            else 0.0
        )
        return max(0.0, (now - self.started_at) - self.paused_total_s - extra_pause)

    @property
    def remaining_s(self) -> float:
        return max(0.0, self.timeout_s - self.active_elapsed_s)

    @property
    def is_expired(self) -> bool:
        return self._pause_depth == 0 and self.active_elapsed_s >= self.timeout_s


_PTC_WORKER_SCRIPT = r"""
import ast
import asyncio
import contextlib
import inspect
import io
import json
import sys
import threading
import traceback

_RAW_IN = sys.stdin.buffer
_RAW_OUT = sys.stdout.buffer
_OUT_LOCK = threading.Lock()
_MAX_DONE_BYTES = 8 * 1024 * 1024

_ALLOWED_IMPORTS = frozenset({
    "base64", "bisect", "collections", "copy", "csv",
    "datetime", "decimal", "difflib", "fractions", "functools",
    "hashlib", "heapq", "itertools", "json", "math", "re",
    "statistics", "textwrap",
})


class _SafeAsyncio:
    @staticmethod
    async def gather(*coros):
        return list(await asyncio.gather(*coros))

    @staticmethod
    async def sleep(delay, result=None):
        return await asyncio.sleep(delay, result=result)

    @staticmethod
    async def wait_for(aw, timeout):
        return await asyncio.wait_for(aw, timeout=timeout)


class _SafeJson:
    loads = staticmethod(json.loads)
    dumps = staticmethod(json.dumps)
    JSONDecodeError = json.JSONDecodeError


_BLOCKED_AUDIT_PREFIXES = (
    "subprocess.",
    "socket.",
    "urllib.",
    "http.client.",
    "ftplib.",
    "smtplib.",
    "ctypes.",
    "winreg.",
    "shutil.",
    "webbrowser.",
    "os.system",
    "os.spawn",
    "os.posix_spawn",
    "os.exec",
    "os.remove",
    "os.unlink",
    "os.rmdir",
    "os.rename",
    "os.replace",
    "os.mkdir",
    "os.chmod",
    "os.chown",
    "os.symlink",
    "os.link",
    "os.truncate",
    "os.listdir",
    "os.scandir",
    "os.putenv",
    "os.unsetenv",
    "os.kill",
    "os.startfile",
    "os.chdir",
)
_AUDIT_ACTIVE = False


def _audit_guard(event, _args):
    if not _AUDIT_ACTIVE:
        return
    if event == "open" or event.startswith(_BLOCKED_AUDIT_PREFIXES):
        raise PermissionError(
            f"Direct host operation {event!r} is blocked by PTC sandbox; use await tobi.* SDK."
        )


sys.addaudithook(_audit_guard)


def _send(obj):
    line = (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")
    with _OUT_LOCK:
        _RAW_OUT.write(line)
        _RAW_OUT.flush()


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("Relative imports are not allowed in PTC sandbox")
    if name == "asyncio":
        return _SafeAsyncio
    if name == "json":
        return _SafeJson
    if name in _ALLOWED_IMPORTS:
        return __import__(name, globals, locals, fromlist, 0)
    if name == "fnmatch":
        import fnmatch as _fm
        class _SafeFnmatch:
            fnmatch = staticmethod(_fm.fnmatch)
            fnmatchcase = staticmethod(_fm.fnmatchcase)
            filter = staticmethod(_fm.filter)
            translate = staticmethod(_fm.translate)
        return _SafeFnmatch
    if name in ("urllib", "urllib.parse"):
        import urllib.parse as _up
        class _SafeUrlparse:
            urlparse = staticmethod(_up.urlparse)
            urlunparse = staticmethod(_up.urlunparse)
            urljoin = staticmethod(_up.urljoin)
            quote = staticmethod(_up.quote)
            unquote = staticmethod(_up.unquote)
            parse_qs = staticmethod(_up.parse_qs)
            parse_qsl = staticmethod(_up.parse_qsl)
            urlencode = staticmethod(_up.urlencode)
        if name == "urllib":
            class _SafeUrllib:
                parse = _SafeUrlparse
            return _SafeUrllib
        return _SafeUrlparse
    if name == "pathlib":
        import pathlib as _pl
        allowed_attrs = {"PurePath", "PurePosixPath", "PureWindowsPath"}
        if fromlist and not set(fromlist).issubset(allowed_attrs):
            raise ImportError(
                "Direct filesystem pathlib.Path is blocked in PTC; use await tobi.read_file/glob/grep"
            )
        class _SafePathlib:
            PurePath = _pl.PurePath
            PurePosixPath = _pl.PurePosixPath
            PureWindowsPath = _pl.PureWindowsPath
        return _SafePathlib
    raise ImportError(
        f"Import of {name!r} is blocked in PTC sandbox; use await tobi.* SDK for I/O or shell."
    )


def _validate_user_ast(tree):
    _EXTRA_FACADE_MODS = ("asyncio", "fnmatch", "urllib", "urllib.parse", "pathlib")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise PermissionError(f"Access to dunder attribute {node.attr!r} is blocked in PTC sandbox")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise PermissionError(f"Access to dunder name {node.id!r} is blocked in PTC sandbox")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _ALLOWED_IMPORTS and alias.name not in _EXTRA_FACADE_MODS:
                    raise PermissionError(
                        f"Import {alias.name!r} is blocked in PTC sandbox; use await tobi.* SDK."
                    )
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level != 0 or (mod not in _ALLOWED_IMPORTS and mod not in _EXTRA_FACADE_MODS):
                raise PermissionError(
                    f"Import from {mod!r} is blocked in PTC sandbox; use await tobi.* SDK."
                )


def _make_safe_builtins():
    return {
        "__import__": _safe_import,
        "None": None, "True": True, "False": False,
        "abs": abs, "all": all, "any": any, "ascii": ascii, "bin": bin,
        "bool": bool, "bytearray": bytearray, "bytes": bytes, "callable": callable,
        "chr": chr, "complex": complex, "dict": dict, "divmod": divmod,
        "enumerate": enumerate, "filter": filter, "float": float, "format": format,
        "frozenset": frozenset, "hash": hash, "hex": hex, "id": id, "int": int,
        "isinstance": isinstance, "issubclass": issubclass, "iter": iter,
        "len": len, "list": list, "map": map, "max": max, "min": min,
        "next": next, "oct": oct, "ord": ord, "pow": pow, "print": print,
        "range": range, "repr": repr, "reversed": reversed, "round": round,
        "set": set, "slice": slice, "sorted": sorted, "str": str, "sum": sum,
        "tuple": tuple, "zip": zip,
        "Exception": Exception, "ValueError": ValueError, "TypeError": TypeError,
        "KeyError": KeyError, "IndexError": IndexError, "RuntimeError": RuntimeError,
        "StopIteration": StopIteration, "ZeroDivisionError": ZeroDivisionError,
        "AssertionError": AssertionError, "AttributeError": AttributeError,
        "LookupError": LookupError, "PermissionError": PermissionError,
        "ImportError": ImportError, "NotImplementedError": NotImplementedError,
    }


def _make_tobi_sdk(loop, pending):
    seq = [0]

    async def call_tool(name, arguments=None):
        seq[0] += 1
        req_id = f"c{seq[0]}"
        fut = loop.create_future()
        pending[req_id] = fut
        _send({"type": "call", "id": req_id, "tool": str(name), "args": arguments or {}})
        return await fut

    async def call(name, **kwargs):
        return await call_tool(name, kwargs)

    async def read_file(path, **kwargs):
        return await call_tool("read_file", {"path": path, **kwargs})

    async def grep(pattern, **kwargs):
        return await call_tool("grep", {"pattern": pattern, **kwargs})

    async def glob(pattern, **kwargs):
        return await call_tool("glob", {"pattern": pattern, **kwargs})

    async def apply_patch(path=None, patch=None, **kwargs):
        args = dict(kwargs)
        if path is not None:
            args.setdefault("path", path)
        if patch is not None:
            args.setdefault("patch", patch)
        return await call_tool("apply_patch", args)

    async def shell(command, description="", **kwargs):
        return await call_tool("shell", {"command": command, "description": description, **kwargs})

    async def project_tool(name, args=None):
        return await call_tool("project_tool", {"action": "run", "name": name, "args": args or {}})

    async def gather(*coros):
        return list(await asyncio.gather(*coros))

    class _TobiSDK:
        pass

    sdk = _TobiSDK()
    sdk.call_tool = call_tool
    sdk.call = call
    sdk.read_file = read_file
    sdk.grep = grep
    sdk.glob = glob
    sdk.apply_patch = apply_patch
    sdk.shell = shell
    sdk.project_tool = project_tool
    sdk.gather = gather
    return sdk


def _indent_code(code):
    lines = code.splitlines() or ["pass"]
    return "\n".join(("    " + ln) if ln.strip() else "" for ln in lines)


def _bound_str(s, limit):
    raw = s.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return s
    return raw[:limit].decode("utf-8", errors="ignore") + f"\n... [ptc worker cap {limit} bytes]"


async def _run_job(job, tobi, buf):
    global _AUDIT_ACTIVE
    mode = job.get("mode", "script")
    safe_builtins = _make_safe_builtins()
    with contextlib.redirect_stdout(buf):
        if mode == "project_tool":
            src = str(job.get("code") or "")
            tool_label = str(job.get("tool_path") or "<project_tool>")
            tree = ast.parse(src, filename=tool_label)
            _validate_user_ast(tree)
            ns = {"__builtins__": safe_builtins, "asyncio": _SafeAsyncio, "json": _SafeJson}
            _AUDIT_ACTIVE = True
            try:
                exec(compile(tree, tool_label, "exec"), ns)
                fn = ns.get("run")
                if not callable(fn):
                    raise RuntimeError(
                        f"Project tool {tool_label!r} does not define callable run(args, tobi)"
                    )
                args = job.get("args") if isinstance(job.get("args"), dict) else {}
                sig = inspect.signature(fn)
                params = list(sig.parameters.values())
                if len(params) >= 2:
                    res = fn(args, tobi)
                elif len(params) == 1:
                    res = fn(args)
                else:
                    res = fn()
                if inspect.isawaitable(res):
                    res = await res
                return res
            finally:
                _AUDIT_ACTIVE = False
        else:
            code = str(job.get("code") or "")
            user_tree = ast.parse(code, filename="<ptc_exec>")
            _validate_user_ast(user_tree)
            wrapped = "async def __ptc_main__(tobi):\n" + _indent_code(code) + "\n"
            ns = {"__builtins__": safe_builtins, "asyncio": _SafeAsyncio, "json": _SafeJson}
            _AUDIT_ACTIVE = True
            try:
                exec(compile(wrapped, "<ptc_exec>", "exec"), ns)
                return await ns["__ptc_main__"](tobi)
            finally:
                _AUDIT_ACTIVE = False


async def _main():
    loop = asyncio.get_running_loop()
    pending = {}
    job_fut = loop.create_future()

    def _fail_all(exc):
        if not job_fut.done():
            loop.call_soon_threadsafe(job_fut.set_exception, exc)
        for fut in list(pending.values()):
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_exception, exc)

    def _reader():
        try:
            for raw in _RAW_IN:
                if not raw:
                    break
                msg = json.loads(raw.decode("utf-8", errors="replace"))
                mtype = msg.get("type")
                if mtype == "exec" and not job_fut.done():
                    loop.call_soon_threadsafe(job_fut.set_result, msg)
                elif mtype == "res":
                    req_id = msg.get("id")
                    fut = pending.pop(req_id, None)
                    if fut is not None and not fut.done():
                        loop.call_soon_threadsafe(fut.set_result, msg.get("payload"))
            _fail_all(EOFError("Host closed PTC control pipe"))
        except Exception as exc:
            _fail_all(exc)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()

    buf = io.StringIO()
    try:
        job = await job_fut
        tobi = _make_tobi_sdk(loop, pending)
        result = await _run_job(job, tobi, buf)
        stdout_text = _bound_str(buf.getvalue(), _MAX_DONE_BYTES // 2)
        if result is not None:
            encoded_res = json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")
            if len(encoded_res) > _MAX_DONE_BYTES // 2:
                result = _bound_str(encoded_res.decode("utf-8", errors="ignore"), _MAX_DONE_BYTES // 2)
        _send({"type": "done", "ok": True, "result": result, "stdout": stdout_text})
    except Exception:
        stdout_text = _bound_str(buf.getvalue(), _MAX_DONE_BYTES // 2)
        _send({"type": "done", "ok": False, "error": traceback.format_exc(), "stdout": stdout_text})


if __name__ == "__main__":
    asyncio.run(_main())
"""


def _cap_inner_payload(
    payload: dict[str, Any], max_bytes: int = PTC_INNER_MAX_BYTES
) -> dict[str, Any]:
    """Enforce the 8 MiB wide-inside cap on a single child tool return payload."""
    out = payload.get("output")
    if isinstance(out, str):
        raw = out.encode("utf-8", errors="replace")
        if len(raw) > max_bytes:
            trimmed = raw[:max_bytes].decode("utf-8", errors="ignore")
            payload = dict(payload)
            payload["output"] = trimmed + f"\n... [ptc inner cap {max_bytes} bytes reached]"
            payload["truncated"] = True
    return payload


async def _drain_stderr(stream: asyncio.StreamReader, cap: int = _STDERR_CAP_BYTES) -> str:
    """Concurrently drain worker stderr into a bounded buffer to prevent pipe deadlocks."""
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            data = await stream.read(4096)
            if not data:
                break
            if total < cap:
                take = data[: cap - total]
                chunks.append(take)
                total += len(take)
    except Exception:  # noqa: BLE001
        pass
    return b"".join(chunks).decode("utf-8", errors="replace").strip()


async def run_ptc_worker(
    *,
    kernel: Any,
    st: Any,
    turn_id: str,
    mode: str,
    code: str = "",
    tool_path: str = "",
    tool_args: dict[str, Any] | None = None,
    timeout_s: float = PTC_DEFAULT_TIMEOUT_S,
    max_read_concurrency: int = PTC_READ_CONCURRENCY,
) -> ToolResult:
    """Execute a PTC script or verified ``.tobi/tools/*.py`` inside an isolated worker.

    Child tool calls are dispatched back to ``kernel._execute_tool`` under the
    thread's real sandbox, plan mode, approval, and hook pipeline.
    """
    tool_label = "ptc_exec" if mode == "script" else f"project_tool:{Path(tool_path).stem}"
    cur_depth = _PTC_DEPTH_CV.get()
    if cur_depth > PTC_MAX_RECURSION_DEPTH:
        return ToolResult(
            ok=False,
            output=f"[PTC Recursion Blocked] Max nesting depth ({PTC_MAX_RECURSION_DEPTH}) exceeded.",
            error="max PTC recursion depth exceeded",
            exit_code=126,
            tool_name=tool_label,
        )

    eff_timeout = max(5.0, min(float(timeout_s or PTC_DEFAULT_TIMEOUT_S), PTC_MAX_TIMEOUT_S))
    clock = PtcBatchClock(timeout_s=eff_timeout)
    read_sem = asyncio.Semaphore(max(1, int(max_read_concurrency)))
    seq_lock = asyncio.Lock()
    write_lock = asyncio.Lock()

    child_calls: list[dict[str, Any]] = []
    agg_file_paths: list[str] = []
    agg_is_edit = False
    call_count = 0

    clocks_set = getattr(st, "_active_ptc_clocks", None)
    if not isinstance(clocks_set, set):
        clocks_set = set()
        st._active_ptc_clocks = clocks_set
    clocks_set.add(clock)

    depth_tok = _PTC_DEPTH_CV.set(cur_depth + 1)
    proc: asyncio.subprocess.Process | None = None
    stderr_task: asyncio.Task[str] | None = None
    in_flight: set[asyncio.Task[Any]] = set()
    done_msg: dict[str, Any] | None = None
    timed_out = False
    stderr_text = ""

    try:
        proc = await spawn_async(
            [sys.executable, "-I", "-u", "-c", _PTC_WORKER_SCRIPT],
            cwd=st.workspace_root,
            env=_sanitized_worker_env(),
            stdin=asyncio.subprocess.PIPE,
            limit=PTC_INNER_MAX_BYTES * 2,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        stderr_task = asyncio.create_task(_drain_stderr(proc.stderr))

        async def _send_host(obj: dict[str, Any]) -> None:
            raw = (json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")
            async with write_lock:
                if proc is None or proc.stdin is None or proc.stdin.is_closing():
                    return
                proc.stdin.write(raw)
                await proc.stdin.drain()

        is_safe_fn = getattr(st.registry, "is_concurrency_safe", None)
        needs_approval_fn = getattr(kernel, "_needs_approval", None)

        async def _handle_child_call(req_id: str, tool_name: str, args: dict[str, Any]) -> None:
            nonlocal agg_is_edit, call_count
            call_count += 1
            if call_count > PTC_MAX_CHILD_CALLS:
                await _send_host(
                    {
                        "type": "res",
                        "id": req_id,
                        "payload": {
                            "ok": False,
                            "error": f"PTC child call limit ({PTC_MAX_CHILD_CALLS}) exceeded",
                            "output": "",
                        },
                    }
                )
                return

            if tool_name in PTC_DIRECT_ONLY_TOOLS:
                await _send_host(
                    {
                        "type": "res",
                        "id": req_id,
                        "payload": {
                            "ok": False,
                            "error": (
                                f"Tool {tool_name!r} is a top-level control tool and cannot be "
                                "called inside ptc_exec; call it directly instead."
                            ),
                            "output": "",
                        },
                    }
                )
                return

            if tool_name == "project_tool":
                act = str(args.get("action") or "").strip().lower()
                if act in ("save", "delete", "trust"):
                    await _send_host(
                        {
                            "type": "res",
                            "id": req_id,
                            "payload": {
                                "ok": False,
                                "error": (
                                    f"project_tool(action={act!r}) must be called directly "
                                    "at top level, not inside ptc_exec."
                                ),
                                "output": "",
                            },
                        }
                    )
                    return

            needs_app = bool(
                callable(needs_approval_fn) and needs_approval_fn(st, tool_name, args)[0]
            )
            can_parallel = (
                not needs_app and callable(is_safe_fn) and bool(is_safe_fn(tool_name, args))
            )

            async def _invoke(*, offload_sync: bool) -> dict[str, Any]:
                nonlocal agg_is_edit
                offload_tok = _OFFLOAD_SYNC_TOOLS.set(offload_sync)
                try:
                    res = await kernel._execute_tool(st, turn_id, tool_name, args)
                    res_dict = res.to_dict() if hasattr(res, "to_dict") else dict(res)
                except Exception as exc:  # noqa: BLE001
                    res_dict = {
                        "ok": False,
                        "exit_code": 1,
                        "error": str(exc),
                        "output": str(exc),
                    }
                finally:
                    _OFFLOAD_SYNC_TOOLS.reset(offload_tok)

                if res_dict.get("is_edit"):
                    agg_is_edit = True
                for fp in res_dict.get("file_paths") or []:
                    s_fp = str(fp)
                    if s_fp and s_fp not in agg_file_paths:
                        agg_file_paths.append(s_fp)
                child_calls.append(
                    {
                        "tool": tool_name,
                        "ok": bool(res_dict.get("ok", True)),
                        "exit_code": int(res_dict.get("exit_code", 0) or 0),
                        **(
                            {"file_paths": res_dict["file_paths"]}
                            if res_dict.get("file_paths")
                            else {}
                        ),
                    }
                )
                return _cap_inner_payload(res_dict)

            if can_parallel:
                async with read_sem:
                    payload = await _invoke(offload_sync=True)
            else:
                async with seq_lock:
                    payload = await _invoke(offload_sync=False)

            await _send_host({"type": "res", "id": req_id, "payload": payload})

        await _send_host(
            {
                "type": "exec",
                "mode": mode,
                "code": code,
                "tool_path": tool_path,
                "args": tool_args or {},
            }
        )

        while True:
            if clock.is_expired:
                timed_out = True
                break
            poll_wait = min(0.5, max(0.05, clock.remaining_s)) if clock._pause_depth == 0 else 0.5
            try:
                raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=poll_wait)
            except TimeoutError:
                continue
            except ValueError as exc:
                done_msg = {"ok": False, "error": f"PTC output line exceeded frame limit: {exc}"}
                break
            if not raw_line:
                break
            try:
                msg = json.loads(raw_line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            mtype = msg.get("type")
            if mtype == "call":
                task = asyncio.create_task(
                    _handle_child_call(
                        str(msg.get("id") or ""),
                        str(msg.get("tool") or ""),
                        msg.get("args") if isinstance(msg.get("args"), dict) else {},
                    )
                )
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)
            elif mtype == "done":
                done_msg = msg
                break
    finally:
        clocks_set.discard(clock)
        _PTC_DEPTH_CV.reset(depth_tok)
        # Cancel all child tasks synchronously BEFORE any await so a second
        # CancelledError can never leave orphaned in_flight or stderr tasks.
        for t in list(in_flight):
            t.cancel()
        if proc is not None:
            with contextlib.suppress(Exception):
                if proc.stdin and not proc.stdin.is_closing():
                    proc.stdin.close()
            if proc.returncode is None and proc.pid:
                with contextlib.suppress(BaseException):
                    await asyncio.shield(asyncio.to_thread(kill_process_tree, proc.pid))
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
        if in_flight:
            with contextlib.suppress(BaseException):
                await asyncio.gather(*in_flight, return_exceptions=True)
        if stderr_task is not None:
            if not stderr_task.done():
                stderr_task.cancel()
            with contextlib.suppress(BaseException):
                stderr_text = await asyncio.wait_for(stderr_task, timeout=1.0)

    if timed_out:
        summary = (
            f"[PTC Timeout] Execution exceeded {eff_timeout:.0f}s active wall-clock "
            f"(paused {clock.paused_total_s:.1f}s for approvals; {len(child_calls)} child calls ran)."
        )
        return ToolResult(
            ok=False,
            output=summary,
            error=summary,
            exit_code=124,
            tool_name=tool_label,
            is_edit=agg_is_edit,
            file_paths=agg_file_paths,
        )

    if done_msg is None:
        rc = proc.returncode if proc is not None else 1
        err = stderr_text or f"PTC worker exited unexpectedly (code={rc})"
        return ToolResult(
            ok=False,
            output=f"[PTC Worker Error] {err}",
            error=err,
            exit_code=int(rc or 1),
            tool_name=tool_label,
            is_edit=agg_is_edit,
            file_paths=agg_file_paths,
        )

    ok = bool(done_msg.get("ok"))
    stdout_text = str(done_msg.get("stdout") or "").strip()
    result_val = done_msg.get("result")
    err_text = str(done_msg.get("error") or "").strip()

    # Keep structured dict/list returns as pure valid JSON so BOTH downstream
    # structured JSON compression and `json.loads(res["output"])` inside
    # `tobi.project_tool(...)` parse cleanly without trailing footer corruption.
    if ok and isinstance(result_val, (dict, list)):
        if stdout_text:
            final_output = json.dumps(
                {"stdout": stdout_text, "result": result_val},
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        else:
            final_output = json.dumps(result_val, ensure_ascii=False, indent=2, default=str)
    else:
        sections: list[str] = []
        if stdout_text:
            sections.append(stdout_text)
        if result_val is not None:
            sections.append(
                result_val
                if isinstance(result_val, str)
                else json.dumps(result_val, ensure_ascii=False, indent=2, default=str)
            )
        if not ok and err_text:
            sections.append(f"[Error]\n{err_text}")
        if not sections:
            sections.append("(no output)")
        final_output = "\n\n".join(sections)

    return ToolResult(
        ok=ok,
        output=final_output,
        error=err_text if not ok else None,
        exit_code=0 if ok else 1,
        tool_name=tool_label,
        is_edit=agg_is_edit,
        file_paths=agg_file_paths,
    )
