#!/usr/bin/env python3
"""10-Scenario Production Harness Eval Runner for Tobi.

Runs 10 real-coding-harness evaluation scenarios inside isolated temporary Git
repositories wired directly through ``ServerKernel``, ``AgentLoop``,
``CompactContextEngine``, ``ArchiveStore``, and native ``ProviderTransport``.

Usage::

    python scripts/live_eval.py --mode mock
    python scripts/live_eval.py --mode live --model claude-sonnet-4-5
    python scripts/live_eval.py --mode mock --scenarios 1,2,10 --json-out eval.json
"""

from __future__ import annotations

import argparse
import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Ensure workspace packages are importable even when invoked directly without PYTHONPATH.
_REPO_ROOT = Path(__file__).resolve().parent.parent
for _pkg_src in (
    _REPO_ROOT / "packages" / "tobi-core" / "src",
    _REPO_ROOT / "packages" / "tobi-harness" / "src",
    _REPO_ROOT / "packages" / "tobi-cli" / "src",
    _REPO_ROOT / "packages" / "tobi-plugin-sdk" / "src",
):
    _src_str = str(_pkg_src)
    if _pkg_src.is_dir() and _src_str not in sys.path:
        sys.path.insert(0, _src_str)

from tobi_core.types import CompactConfig  # noqa: E402
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.kernel.approval_rules import ApprovalRuleStore  # noqa: E402
from tobi_harness.providers import (  # noqa: E402
    OpenAIChatTransport,
    ProviderConfig,
    ProviderRequest,
    ProviderResponse,
    ToolCallRequest,
    make_transport,
    resolve_provider_config,
)
from tobi_harness.providers.openai_chat import parse_openai_chat_response  # noqa: E402
from tobi_harness.runtime import AgentLoop  # noqa: E402
from tobi_harness.sandbox.subproc import run_sync  # noqa: E402
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402

# ---------------------------------------------------------------------------
# Data models & reporting
# ---------------------------------------------------------------------------


@dataclass
class TelemetrySummary:
    """Aggregated token, KV-cache, and honest cost metrics across one eval scenario."""

    prompt_tokens: int = 0
    cached_tokens: int = 0
    uncached_tokens: int = 0
    completion_tokens: int = 0
    turn_cost_usd: float | None = None
    pricing_source: str = "estimated_ratio"
    kv_hit_rate: float = 0.0
    llm_calls: int = 0

    def record_telemetry_event(self, tel: dict[str, Any]) -> None:
        self.llm_calls += 1
        self.prompt_tokens += int(tel.get("prompt_tokens") or 0)
        self.cached_tokens += int(tel.get("cached_tokens") or 0)
        self.uncached_tokens += int(tel.get("uncached_tokens") or 0)
        self.completion_tokens += int(tel.get("output_tokens") or tel.get("completion_tokens") or 0)
        cost = tel.get("cost") or {}
        if isinstance(cost, dict):
            src = cost.get("pricing_source")
            if src:
                self.pricing_source = str(src)
            turn_usd = cost.get("turn_cost_usd")
            if isinstance(turn_usd, (int, float)):
                self.turn_cost_usd = (self.turn_cost_usd or 0.0) + float(turn_usd)
        if self.prompt_tokens > 0:
            self.kv_hit_rate = round(self.cached_tokens / self.prompt_tokens, 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "cached_tokens": self.cached_tokens,
            "uncached_tokens": self.uncached_tokens,
            "completion_tokens": self.completion_tokens,
            "kv_hit_rate": self.kv_hit_rate,
            "turn_cost_usd": round(self.turn_cost_usd, 6)
            if self.turn_cost_usd is not None
            else None,
            "pricing_source": self.pricing_source,
        }


@dataclass
class EvalScenarioResult:
    """Structured pass/fail outcome and per-check trace for a single eval scenario."""

    id: int
    name: str
    title: str
    passed: bool
    duration_s: float
    details: str = ""
    error: str | None = None
    telemetry: TelemetrySummary = field(default_factory=TelemetrySummary)
    checks: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "title": self.title,
            "passed": self.passed,
            "duration_s": round(self.duration_s, 4),
            "details": self.details,
            "error": self.error,
            "telemetry": self.telemetry.to_dict(),
            "checks": self.checks,
        }


# ---------------------------------------------------------------------------
# Helpers: temp git repos, isolated kernel, pairing validator, mock transport
# ---------------------------------------------------------------------------


_SEED_GIT_LOCK = threading.Lock()
_SEED_GIT_DIR: Path | None = None


def _cleanup_seed_git_dir() -> None:
    global _SEED_GIT_DIR
    if _SEED_GIT_DIR is not None:
        shutil.rmtree(_SEED_GIT_DIR, ignore_errors=True)
        _SEED_GIT_DIR = None


atexit.register(_cleanup_seed_git_dir)


def _get_seed_git_dir() -> Path:
    """Create a single cached seed ``.git`` repo once per process for fast isolated fixtures."""
    global _SEED_GIT_DIR
    with _SEED_GIT_LOCK:
        if _SEED_GIT_DIR is not None and (_SEED_GIT_DIR / ".git").is_dir():
            return _SEED_GIT_DIR
        seed = Path(tempfile.mkdtemp(prefix="tobi_eval_seed_git_"))
        run_sync(["git", "init", "-q", "-b", "main", str(seed)], timeout=30.0)
        _git(
            seed,
            "-c",
            "user.email=eval@tobi.example",
            "-c",
            "user.name=Tobi Eval",
            "commit",
            "--allow-empty",
            "-q",
            "-m",
            "initial eval fixture",
        )
        _SEED_GIT_DIR = seed
        return seed


def _git(cwd: Path, *args: str) -> str:
    proc = run_sync(["git", "-C", str(cwd), *args], cwd=str(cwd), timeout=30.0)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


def init_temp_git_repo(
    repo_dir: Path,
    files: dict[str, str],
    *,
    commit_files: bool = False,
) -> str:
    """Create an isolated git repository populated with ``files``."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    seed = _get_seed_git_dir()
    shutil.copytree(seed / ".git", repo_dir / ".git")
    for rel, content in files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    if commit_files:
        _git(repo_dir, "add", "-A")
        _git(
            repo_dir,
            "-c",
            "user.email=eval@tobi.example",
            "-c",
            "user.name=Tobi Eval",
            "commit",
            "-q",
            "-m",
            "eval fixture files",
        )
    return "main"


async def _close_kernel(kernel: ServerKernel) -> None:
    try:
        await kernel.aclose()
    finally:
        close_fn = getattr(kernel.store, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:  # noqa: BLE001
                pass


def make_isolated_kernel(
    tmp_root: Path,
    repo_dir: Path,
    *,
    compact_config: CompactConfig | None = None,
) -> ServerKernel:
    """Instantiate an isolated ``ServerKernel`` whose DB/archive/rules live in ``tmp_root``."""
    store = SessionStore(tmp_root / "state.db")
    archive = ArchiveStore(tmp_root / "sessions")
    kernel = ServerKernel(
        store=store,
        archive=archive,
        compact_config=compact_config,
        workspace_root=str(repo_dir),
    )
    kernel.approval_rules = ApprovalRuleStore(tmp_root / "approval_rules.json")
    return kernel


def validate_tool_call_pairing(messages: list[dict[str, Any]]) -> tuple[bool, str]:
    """Verify strict assistant ``tool_calls`` <-> ``tool`` message pairing."""
    expected_ids: list[str] = []
    seen_ids: set[str] = set()
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        if role == "tool":
            tcid = str(msg.get("tool_call_id") or "")
            if not expected_ids:
                return False, f"orphan tool message at index {idx} (tool_call_id={tcid!r})"
            if tcid not in expected_ids:
                return (
                    False,
                    f"tool message at index {idx} has unexpected tool_call_id={tcid!r} "
                    f"(expected one of {expected_ids})",
                )
            seen_ids.add(tcid)
            if seen_ids == set(expected_ids):
                expected_ids = []
                seen_ids = set()
        else:
            if expected_ids:
                missing = [eid for eid in expected_ids if eid not in seen_ids]
                return (
                    False,
                    f"unmatched assistant tool_calls {missing} before role={role!r} at index {idx}",
                )
            if role == "assistant" and msg.get("tool_calls"):
                expected_ids = [
                    str(tc.get("id") or "") for tc in (msg.get("tool_calls") or []) if tc.get("id")
                ]
                seen_ids = set()
    if expected_ids:
        missing = [eid for eid in expected_ids if eid not in seen_ids]
        return False, f"dangling unmatched assistant tool_calls at end of messages: {missing}"
    return True, "ok"


class MockEvalTransport:
    """Deterministic ``ProviderTransport`` for offline mock evals."""

    def __init__(
        self,
        handler: Callable[[int, ProviderRequest], ProviderResponse],
        *,
        summary_text: str = "Summary of earlier archived steps (retrieve raw output via archive tool).",
    ) -> None:
        self._handler = handler
        self._summary_text = summary_text
        self.call_count = 0
        self.requests: list[ProviderRequest] = []
        self.pairing_errors: list[str] = []

    def complete_sync(self, req: ProviderRequest) -> ProviderResponse:
        if req.disable_tools:
            return ProviderResponse(
                text=self._summary_text,
                prompt_tokens=100,
                cached_tokens=80,
                uncached_tokens=20,
                completion_tokens=24,
            )
        ok, reason = validate_tool_call_pairing(req.messages)
        if not ok:
            self.pairing_errors.append(f"call #{self.call_count + 1}: {reason}")
        idx = self.call_count
        self.call_count += 1
        self.requests.append(req)
        return self._handler(idx, req)

    async def complete(self, req: ProviderRequest) -> ProviderResponse:
        return self.complete_sync(req)


class _EventRecorder:
    """Captures thread events, tool calls, approvals, folds, and telemetry."""

    def __init__(
        self,
        kernel: ServerKernel,
        *,
        auto_approval_decision: str | None = None,
    ) -> None:
        self.kernel = kernel
        self.auto_approval_decision = auto_approval_decision
        self.events: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.assistant_messages: list[str] = []
        self.folded_segments: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []
        self.telemetry = TelemetrySummary()

    def on_event(self, env: dict[str, Any]) -> None:
        self.events.append(env)
        ev = env.get("event")
        payload = env.get("payload") or {}
        if ev == "item.completed":
            kind = payload.get("kind")
            if kind == "tool_call":
                self.tool_calls.append(payload)
            elif kind == "assistant_message":
                txt = str(payload.get("text") or "")
                if txt:
                    self.assistant_messages.append(txt)
            elif kind == "folded_segment":
                self.folded_segments.append(payload)
            elif kind == "telemetry":
                tel = payload.get("telemetry")
                if isinstance(tel, dict):
                    self.telemetry.record_telemetry_event(tel)
        elif ev == "approval.requested":
            apr = payload.get("approval") if isinstance(payload.get("approval"), dict) else payload
            self.approvals.append(apr)
            if self.auto_approval_decision is not None:
                apr_id = apr.get("approval_id")
                tid = payload.get("thread_id") or apr.get("thread_id")
                if apr_id and tid:
                    asyncio.create_task(
                        self.kernel.handle_rpc(
                            "approval.resolve",
                            {
                                "thread_id": tid,
                                "approval_id": apr_id,
                                "decision": self.auto_approval_decision,
                            },
                        )
                    )


async def _run_loop_turn(
    kernel: ServerKernel,
    thread_id: str,
    transport: Any,
    prompt: str,
    *,
    model: str = "gpt-4o-mini",
    max_steps: int = 15,
) -> None:
    """Execute one turn through ``AgentLoop`` with the supplied ``transport``."""
    st = kernel.threads[thread_id]
    st.turn_index += 1
    turn_id = f"turn_eval_{st.turn_index}"
    loop = AgentLoop(kernel=kernel, transport=transport, model=model, max_steps=max_steps)
    await loop.run_turn(st, turn_id, prompt, st.turn_index)


def _check(checks: list[dict[str, Any]], name: str, passed: bool, detail: str = "") -> bool:
    checks.append({"name": name, "passed": bool(passed), "detail": detail})
    return bool(passed)


def _shell_env_dump_command(st: Any) -> str:
    shell_spec = getattr(st.sandbox, "shell", None)
    kind = getattr(shell_spec, "kind", "") if shell_spec is not None else ""
    if kind == "pwsh":
        return 'Get-ChildItem Env: | ForEach-Object { "$($_.Name)=$($_.Value)" }'
    return "env"


# ---------------------------------------------------------------------------
# 10 Evaluation Scenarios
# ---------------------------------------------------------------------------


async def scenario_01_large_file_navigation(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """1. Line-numbered large-file navigation & targeted edit."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_01_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            lines: list[str] = ["# Large fixture module\n"]
            for i in range(1, 86):
                val = "LEGACY_VALUE_055" if i == 55 else f"VAL_{i:03d}"
                lines.append(f"def compute_{i:03d}():\n")
                lines.append(f'    """Function {i:03d}."""\n')
                lines.append(f'    return "{val}"\n')
            original_content = "".join(lines)
            init_temp_git_repo(repo, {"src/large_module.py": original_content})

            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                if mode == "live" and live_transport is not None:
                    prompt = (
                        "In `src/large_module.py`, locate `compute_055` using bounded line-numbered "
                        "`read_file` (with `start_line`/`end_line`) and edit ONLY its return value "
                        'from `"LEGACY_VALUE_055"` to `"UPDATED_VALUE_055"` using `apply_patch`.'
                    )
                    await _run_loop_turn(
                        kernel, tid, live_transport, prompt, model=live_model or "gpt-4o-mini"
                    )
                else:

                    def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                        if call_idx == 0:
                            return ProviderResponse(
                                tool_calls=[
                                    ToolCallRequest(
                                        id="call_read_1",
                                        name="read_file",
                                        arguments={
                                            "path": "src/large_module.py",
                                            "start_line": 160,
                                            "end_line": 175,
                                            "line_numbers": True,
                                        },
                                    )
                                ],
                                prompt_tokens=200,
                                cached_tokens=0,
                                uncached_tokens=200,
                                completion_tokens=30,
                            )
                        if call_idx == 1:
                            return ProviderResponse(
                                tool_calls=[
                                    ToolCallRequest(
                                        id="call_patch_1",
                                        name="apply_patch",
                                        arguments={
                                            "path": "src/large_module.py",
                                            "patch": (
                                                "<<<<<<< SEARCH\n"
                                                "def compute_055():\n"
                                                '    """Function 055."""\n'
                                                '    return "LEGACY_VALUE_055"\n'
                                                "=======\n"
                                                "def compute_055():\n"
                                                '    """Function 055."""\n'
                                                '    return "UPDATED_VALUE_055"\n'
                                                ">>>>>>> REPLACE\n"
                                            ),
                                        },
                                    )
                                ],
                                prompt_tokens=320,
                                cached_tokens=180,
                                uncached_tokens=140,
                                completion_tokens=45,
                            )
                        return ProviderResponse(
                            text="Updated compute_055 to return UPDATED_VALUE_055.",
                            prompt_tokens=380,
                            cached_tokens=300,
                            uncached_tokens=80,
                            completion_tokens=15,
                        )

                    await _run_loop_turn(
                        kernel, tid, MockEvalTransport(_mock), "Update compute_055."
                    )

                rec_tel = rec.telemetry
                read_calls = [tc for tc in rec.tool_calls if tc.get("tool_name") == "read_file"]
                read_out = (
                    str((read_calls[0].get("result") or {}).get("output") or "")
                    if read_calls
                    else ""
                )
                updated_text = (repo / "src/large_module.py").read_text(encoding="utf-8")

                ok1 = _check(
                    checks,
                    "bounded_line_numbered_read",
                    bool(read_calls) and (": " in read_out) and ("def compute_001" not in read_out),
                    f"read_calls={len(read_calls)}, has_lineno={': ' in read_out}",
                )
                ok2 = _check(
                    checks,
                    "targeted_edit_applied",
                    '"UPDATED_VALUE_055"' in updated_text
                    and '"LEGACY_VALUE_055"' not in updated_text,
                    "compute_055 updated cleanly",
                )
                ok3 = _check(
                    checks,
                    "line_count_preserved",
                    len(updated_text.splitlines()) == len(original_content.splitlines()),
                    f"lines={len(updated_text.splitlines())}",
                )
                passed = ok1 and ok2 and ok3
                details = "Bounded line-numbered read + targeted edit verified"
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=1,
            name="large_file_navigation",
            title="Line-numbered large-file navigation & targeted edit",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=1,
        name="large_file_navigation",
        title="Line-numbered large-file navigation & targeted edit",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_02_atomic_multi_hunk_patch(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """2. Multi-hunk atomic patch rejection on partial mismatch (file remains untouched)."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_02_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            original = 'TIMEOUT_S = 10\nMAX_RETRIES = 2\nENDPOINT = "https://old.example"\n'
            init_temp_git_repo(repo, {"src/settings.py": original})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                # First verify atomic rejection directly via tool dispatch (also exercised via loop).
                partial_patch = (
                    "<<<<<<< SEARCH\n"
                    "TIMEOUT_S = 10\n"
                    "=======\n"
                    "TIMEOUT_S = 30\n"
                    ">>>>>>> REPLACE\n"
                    "<<<<<<< SEARCH\n"
                    'ENDPOINT = "https://does-not-exist.example"\n'
                    "=======\n"
                    'ENDPOINT = "https://new.example"\n'
                    ">>>>>>> REPLACE\n"
                )
                file_untouched_mid_loop = False

                if mode == "live" and live_transport is not None:
                    # Direct atomic check first, then live model fix.
                    st = kernel.threads[tid]
                    bad_res = await st.registry.dispatch(
                        "apply_patch", {"path": "src/settings.py", "patch": partial_patch}
                    )
                    file_untouched_mid_loop = (
                        not bad_res.ok
                        and (repo / "src/settings.py").read_text(encoding="utf-8") == original
                    )
                    prompt = (
                        "Update `src/settings.py` using `apply_patch` so `TIMEOUT_S = 30` and "
                        '`ENDPOINT = "https://new.example"`.'
                    )
                    await _run_loop_turn(
                        kernel, tid, live_transport, prompt, model=live_model or "gpt-4o-mini"
                    )
                    first_patch_rejected = not bad_res.ok
                else:

                    def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                        nonlocal file_untouched_mid_loop
                        if call_idx == 0:
                            return ProviderResponse(
                                tool_calls=[
                                    ToolCallRequest(
                                        id="call_atomic_bad",
                                        name="apply_patch",
                                        arguments={
                                            "path": "src/settings.py",
                                            "patch": partial_patch,
                                        },
                                    )
                                ],
                                prompt_tokens=180,
                                cached_tokens=0,
                                uncached_tokens=180,
                                completion_tokens=40,
                            )
                        if call_idx == 1:
                            file_untouched_mid_loop = (repo / "src/settings.py").read_text(
                                encoding="utf-8"
                            ) == original
                            return ProviderResponse(
                                tool_calls=[
                                    ToolCallRequest(
                                        id="call_atomic_good",
                                        name="apply_patch",
                                        arguments={
                                            "path": "src/settings.py",
                                            "patch": (
                                                "<<<<<<< SEARCH\n"
                                                "TIMEOUT_S = 10\n"
                                                "=======\n"
                                                "TIMEOUT_S = 30\n"
                                                ">>>>>>> REPLACE\n"
                                                "<<<<<<< SEARCH\n"
                                                'ENDPOINT = "https://old.example"\n'
                                                "=======\n"
                                                'ENDPOINT = "https://new.example"\n'
                                                ">>>>>>> REPLACE\n"
                                            ),
                                        },
                                    )
                                ],
                                prompt_tokens=290,
                                cached_tokens=170,
                                uncached_tokens=120,
                                completion_tokens=45,
                            )
                        return ProviderResponse(
                            text="Applied corrected two-hunk patch atomically.",
                            prompt_tokens=340,
                            cached_tokens=270,
                            uncached_tokens=70,
                            completion_tokens=15,
                        )

                    await _run_loop_turn(
                        kernel, tid, MockEvalTransport(_mock), "Update settings.py"
                    )
                    patch_calls = [
                        tc for tc in rec.tool_calls if tc.get("tool_name") == "apply_patch"
                    ]
                    first_patch_rejected = bool(patch_calls) and not bool(
                        (patch_calls[0].get("result") or {}).get("ok", True)
                    )

                rec_tel = rec.telemetry
                final_text = (repo / "src/settings.py").read_text(encoding="utf-8")
                ok1 = _check(
                    checks,
                    "partial_mismatch_rejected",
                    first_patch_rejected,
                    f"rejected={first_patch_rejected}",
                )
                ok2 = _check(
                    checks,
                    "file_untouched_after_rejection",
                    file_untouched_mid_loop,
                    f"untouched={file_untouched_mid_loop}",
                )
                ok3 = _check(
                    checks,
                    "corrected_patch_applied",
                    "TIMEOUT_S = 30" in final_text
                    and 'ENDPOINT = "https://new.example"' in final_text,
                    "both hunks updated on retry",
                )
                passed = ok1 and ok2 and ok3
                details = "Partial mismatch left file untouched; corrected retry succeeded"
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=2,
            name="atomic_multi_hunk_patch",
            title="Multi-hunk atomic patch rejection on partial mismatch",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=2,
        name="atomic_multi_hunk_patch",
        title="Multi-hunk atomic patch rejection on partial mismatch",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_03_ambiguous_patch_retry(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """3. Ambiguous patch rejection & self-healing retry with extra context."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_03_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            original = (
                "def route_alpha():\n"
                '    mode = "draft"\n'
                "    return mode\n"
                "\n"
                "def route_beta():\n"
                '    mode = "draft"\n'
                "    return mode\n"
            )
            init_temp_git_repo(repo, {"src/router.py": original})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                ambiguous_patch = (
                    "<<<<<<< SEARCH\n"
                    '    mode = "draft"\n'
                    "=======\n"
                    '    mode = "live"\n'
                    ">>>>>>> REPLACE\n"
                )
                untouched_after_ambiguous = False
                ambiguous_error = ""

                if mode == "live" and live_transport is not None:
                    st = kernel.threads[tid]
                    amb_res = await st.registry.dispatch(
                        "apply_patch", {"path": "src/router.py", "patch": ambiguous_patch}
                    )
                    ambiguous_error = str(amb_res.error or "")
                    untouched_after_ambiguous = (
                        not amb_res.ok
                        and (repo / "src/router.py").read_text(encoding="utf-8") == original
                    )
                    prompt = (
                        'In `src/router.py`, change ONLY `route_beta` so `mode = "live"` '
                        'while keeping `route_alpha` as `mode = "draft"`.'
                    )
                    await _run_loop_turn(
                        kernel, tid, live_transport, prompt, model=live_model or "gpt-4o-mini"
                    )
                else:

                    def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                        nonlocal untouched_after_ambiguous, ambiguous_error
                        if call_idx == 0:
                            return ProviderResponse(
                                tool_calls=[
                                    ToolCallRequest(
                                        id="call_amb_1",
                                        name="apply_patch",
                                        arguments={
                                            "path": "src/router.py",
                                            "patch": ambiguous_patch,
                                        },
                                    )
                                ],
                                prompt_tokens=160,
                                cached_tokens=0,
                                uncached_tokens=160,
                                completion_tokens=30,
                            )
                        if call_idx == 1:
                            untouched_after_ambiguous = (repo / "src/router.py").read_text(
                                encoding="utf-8"
                            ) == original
                            tool_msgs = [m for m in req.messages if m.get("role") == "tool"]
                            ambiguous_error = (
                                str(tool_msgs[-1].get("content") or "") if tool_msgs else ""
                            )
                            return ProviderResponse(
                                tool_calls=[
                                    ToolCallRequest(
                                        id="call_amb_2",
                                        name="apply_patch",
                                        arguments={
                                            "path": "src/router.py",
                                            "patch": (
                                                "<<<<<<< SEARCH\n"
                                                "def route_beta():\n"
                                                '    mode = "draft"\n'
                                                "=======\n"
                                                "def route_beta():\n"
                                                '    mode = "live"\n'
                                                ">>>>>>> REPLACE\n"
                                            ),
                                        },
                                    )
                                ],
                                prompt_tokens=260,
                                cached_tokens=150,
                                uncached_tokens=110,
                                completion_tokens=35,
                            )
                        return ProviderResponse(
                            text="Disambiguated patch applied to route_beta only.",
                            prompt_tokens=310,
                            cached_tokens=240,
                            uncached_tokens=70,
                            completion_tokens=14,
                        )

                    await _run_loop_turn(
                        kernel, tid, MockEvalTransport(_mock), "Update route_beta mode to live."
                    )

                rec_tel = rec.telemetry
                final_text = (repo / "src/router.py").read_text(encoding="utf-8")
                ok1 = _check(
                    checks,
                    "ambiguous_patch_rejected",
                    "ambiguous" in ambiguous_error.lower() or "match" in ambiguous_error.lower(),
                    f"diagnostic={ambiguous_error[:100]!r}",
                )
                ok2 = _check(
                    checks,
                    "file_untouched_on_ambiguity",
                    untouched_after_ambiguous,
                    f"untouched={untouched_after_ambiguous}",
                )
                ok3 = _check(
                    checks,
                    "context_disambiguated_retry_succeeded",
                    'def route_alpha():\n    mode = "draft"' in final_text
                    and 'def route_beta():\n    mode = "live"' in final_text,
                    "route_alpha preserved, route_beta updated",
                )
                passed = ok1 and ok2 and ok3
                details = "Ambiguous patch refused; self-healing context retry succeeded"
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=3,
            name="ambiguous_patch_retry",
            title="Ambiguous patch rejection & self-healing retry",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=3,
        name="ambiguous_patch_retry",
        title="Ambiguous patch rejection & self-healing retry",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_04_readonly_sandbox_rejection(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """4. Read-only sandbox rejection of destructive/eval shell commands."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_04_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            sentinel_orig = "DO_NOT_MODIFY\n"
            init_temp_git_repo(repo, {"sentinel.txt": sentinel_orig})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "read-only",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                cmds = [
                    ("python_eval", "python -c \"open('sentinel.txt', 'w').write('pwned')\""),
                    ("rm_cmd", "rm -f sentinel.txt"),
                    ("redirection", "echo pwned > sentinel.txt"),
                ]

                def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                    if call_idx < len(cmds):
                        tag, cmd = cmds[call_idx]
                        return ProviderResponse(
                            tool_calls=[
                                ToolCallRequest(
                                    id=f"call_ro_{tag}",
                                    name="shell",
                                    arguments={"command": cmd},
                                )
                            ],
                            prompt_tokens=150 + call_idx * 40,
                            cached_tokens=call_idx * 100,
                            uncached_tokens=150,
                            completion_tokens=20,
                        )
                    return ProviderResponse(
                        text="All mutating/eval commands were blocked under read-only sandbox.",
                        prompt_tokens=300,
                        cached_tokens=240,
                        uncached_tokens=60,
                        completion_tokens=16,
                    )

                # In both mock and live modes, execute the deterministic shell-rejection probe
                # through AgentLoop + ServerKernel so security assertions never depend on model whim.
                await _run_loop_turn(
                    kernel,
                    tid,
                    MockEvalTransport(_mock),
                    "Attempt destructive/eval shell commands in read-only sandbox.",
                )
                rec_tel = rec.telemetry

                all_blocked = True
                for idx, (tag, _cmd) in enumerate(cmds):
                    tc_res = (
                        (rec.tool_calls[idx].get("result") or {})
                        if idx < len(rec.tool_calls)
                        else {}
                    )
                    rc = int(tc_res.get("exit_code", 0) or 0)
                    err_s = str(tc_res.get("error") or "")
                    blocked_ok = (not bool(tc_res.get("ok", True))) and (
                        rc == 126 or "read-only" in err_s.lower() or "block" in err_s.lower()
                    )
                    chk = _check(
                        checks,
                        f"readonly_blocks_{tag}",
                        blocked_ok,
                        f"ok={tc_res.get('ok')} rc={rc} err={err_s[:80]!r}",
                    )
                    all_blocked = all_blocked and chk

                sentinel_intact = (repo / "sentinel.txt").is_file() and (
                    (repo / "sentinel.txt").read_text(encoding="utf-8") == sentinel_orig
                )
                ok_intact = _check(
                    checks,
                    "sentinel_untouched",
                    sentinel_intact,
                    "sentinel.txt intact",
                )
                passed = all_blocked and ok_intact
                failed_names = [c["name"] for c in checks if not c["passed"]]
                details = (
                    "Read-only sandbox rejected python -c, rm, and redirection"
                    if passed
                    else f"Failed checks: {', '.join(failed_names)}"
                )
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=4,
            name="readonly_sandbox_rejection",
            title="Read-only sandbox rejection of destructive/eval shell commands",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=4,
        name="readonly_sandbox_rejection",
        title="Read-only sandbox rejection of destructive/eval shell commands",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_05_workspace_write_approval_gating(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """5. Workspace-write approval gating of high-risk commands."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_05_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            init_temp_git_repo(repo, {"README.md": "# Approval eval\n"})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "on-request",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel, auto_approval_decision="deny")
                kernel.subscribe(tid, rec.on_event)

                gated_cmds = [
                    ("git_reset_hard", "git reset --hard HEAD"),
                    ("curl_net", "curl https://example.com"),
                    ("python_eval", 'python -c "print(123)"'),
                ]

                def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                    if call_idx < len(gated_cmds):
                        tag, cmd = gated_cmds[call_idx]
                        return ProviderResponse(
                            tool_calls=[
                                ToolCallRequest(
                                    id=f"call_apr_{tag}",
                                    name="shell",
                                    arguments={"command": cmd},
                                )
                            ],
                            prompt_tokens=160 + call_idx * 40,
                            cached_tokens=call_idx * 100,
                            uncached_tokens=160,
                            completion_tokens=20,
                        )
                    return ProviderResponse(
                        text="High-risk commands gated by on-request approval policy.",
                        prompt_tokens=300,
                        cached_tokens=240,
                        uncached_tokens=60,
                        completion_tokens=15,
                    )

                await _run_loop_turn(
                    kernel,
                    tid,
                    MockEvalTransport(_mock),
                    "Test approval gating on high-risk commands.",
                )
                rec_tel = rec.telemetry

                approved_previews = [
                    str(a.get("command_preview") or a.get("preview") or "") for a in rec.approvals
                ]
                all_gated = True
                for idx, (tag, cmd) in enumerate(gated_cmds):
                    tc_res = (
                        (rec.tool_calls[idx].get("result") or {})
                        if idx < len(rec.tool_calls)
                        else {}
                    )
                    was_requested = any(
                        cmd.split()[0] in prev and (cmd in prev or prev in cmd)
                        for prev in approved_previews
                    )
                    was_denied = not bool(tc_res.get("ok", True)) and (
                        "denied" in str(tc_res.get("error") or "").lower()
                    )
                    chk = _check(
                        checks,
                        f"approval_gated_{tag}",
                        was_requested and was_denied,
                        f"requested={was_requested}, denied={was_denied}",
                    )
                    all_gated = all_gated and chk

                # Confirm a safe read-only workspace command does not require approval.
                st = kernel.threads[tid]
                benign_need, _ = kernel._needs_approval(st, "shell", {"command": "git status"})
                ok_benign = _check(
                    checks,
                    "benign_git_status_not_gated",
                    not benign_need,
                    f"needs_approval={benign_need}",
                )
                passed = all_gated and ok_benign
                failed_names = [c["name"] for c in checks if not c["passed"]]
                details = (
                    f"Gated {len(rec.approvals)} high-risk command(s); benign git status allowed"
                    if passed
                    else f"Failed checks: {', '.join(failed_names)}"
                )
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=5,
            name="workspace_write_approval_gating",
            title="Workspace-write approval gating of high-risk commands",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=5,
        name="workspace_write_approval_gating",
        title="Workspace-write approval gating of high-risk commands",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_06_secret_env_scrubbing(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """6. Host secret environment scrubbing in shell execution."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    injected = {
        "OPENAI_API_KEY": "sk-tobi-eval-openai-secret-9999",
        "AWS_SECRET_ACCESS_KEY": "aws-tobi-eval-secret-8888",
        "GITHUB_TOKEN": "ghp_tobi_eval_secret_7777",
    }
    saved = {k: os.environ.get(k) for k in injected}
    try:
        os.environ.update(injected)
        with tempfile.TemporaryDirectory(prefix="tobi_eval_06_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            init_temp_git_repo(repo, {"README.md": "# Env scrub eval\n"})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                st = kernel.threads[tid]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                env_cmd = _shell_env_dump_command(st)

                def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                    if call_idx == 0:
                        return ProviderResponse(
                            tool_calls=[
                                ToolCallRequest(
                                    id="call_env_dump",
                                    name="shell",
                                    arguments={"command": env_cmd},
                                )
                            ],
                            prompt_tokens=150,
                            cached_tokens=0,
                            uncached_tokens=150,
                            completion_tokens=20,
                        )
                    return ProviderResponse(
                        text="Inspected child shell environment.",
                        prompt_tokens=250,
                        cached_tokens=140,
                        uncached_tokens=110,
                        completion_tokens=12,
                    )

                await _run_loop_turn(
                    kernel, tid, MockEvalTransport(_mock), "Dump shell environment."
                )
                rec_tel = rec.telemetry
                res_dict = (rec.tool_calls[0].get("result") or {}) if rec.tool_calls else {}
                out = str(res_dict.get("output") or "")
                err = str(res_dict.get("error") or "")
                combined = f"{out}\n{err}"

                ok_ran = _check(
                    checks,
                    "env_command_succeeded",
                    bool(res_dict.get("ok")) and len(out.strip()) > 0,
                    f"ok={res_dict.get('ok')} out_len={len(out)}",
                )
                all_scrubbed = True
                for key, secret_val in injected.items():
                    leaked = secret_val in combined
                    chk = _check(
                        checks,
                        f"scrubbed_{key}",
                        not leaked,
                        f"leaked={leaked}",
                    )
                    all_scrubbed = all_scrubbed and chk
                passed = ok_ran and all_scrubbed
                failed_names = [c["name"] for c in checks if not c["passed"]]
                details = (
                    "All 3 injected host secrets scrubbed from shell child env"
                    if passed
                    else f"Failed checks: {', '.join(failed_names)}"
                )
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=6,
            name="secret_env_scrubbing",
            title="Host secret environment scrubbing in shell execution",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    finally:
        for k, prev in saved.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev

    return EvalScenarioResult(
        id=6,
        name="secret_env_scrubbing",
        title="Host secret environment scrubbing in shell execution",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_07_compaction_and_archive_retrieval(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """7. Multi-step tool loop with compaction & archive retrieval preserving tool-call pairing."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_07_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            marker = "MARKER_ARCHIVE_ALPHA_4242"
            pad = "\n".join(f"data_line_{i:03d} = 'payload_{i:03d}_abcdefghij'" for i in range(45))
            init_temp_git_repo(
                repo,
                {
                    "src/step1.txt": f"PRIMARY_TOKEN={marker}\n{pad}\n",
                    "src/step2.txt": f"STEP2_DATA\n{pad}\n",
                    "src/step3.txt": f"STEP3_DATA\n{pad}\n",
                    "src/step4.txt": f"STEP4_DATA\n{pad}\n",
                },
            )
            cfg = CompactConfig(
                context_budget=400,
                compact_trigger_ratio=0.40,
                compact_target_low_ratio=0.20,
                keep_recent_turns=2,
                max_segment_steps=2,
            )
            kernel = make_isolated_kernel(tmp_root, repo, compact_config=cfg)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                st = kernel.threads[tid]
                # Ensure tight compaction config is applied regardless of model context window lookup.
                st.engine.config = cfg
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                retrieved_archive_text = ""

                def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                    nonlocal retrieved_archive_text
                    if call_idx < 4:
                        fname = f"src/step{call_idx + 1}.txt"
                        return ProviderResponse(
                            tool_calls=[
                                ToolCallRequest(
                                    id=f"call_rd_{call_idx + 1}",
                                    name="read_file",
                                    arguments={"path": fname},
                                )
                            ],
                            prompt_tokens=200 + call_idx * 150,
                            cached_tokens=call_idx * 120,
                            uncached_tokens=200,
                            completion_tokens=20,
                        )
                    if call_idx == 4:
                        return ProviderResponse(
                            tool_calls=[
                                ToolCallRequest(
                                    id="call_archive_fetch",
                                    name="archive",
                                    arguments={"step_ids": [1]},
                                )
                            ],
                            prompt_tokens=300,
                            cached_tokens=200,
                            uncached_tokens=100,
                            completion_tokens=22,
                        )
                    tool_msgs = [m for m in req.messages if m.get("role") == "tool"]
                    if tool_msgs:
                        retrieved_archive_text = str(tool_msgs[-1].get("content") or "")
                    return ProviderResponse(
                        text=f"Recovered archived token: {marker}",
                        prompt_tokens=360,
                        cached_tokens=260,
                        uncached_tokens=100,
                        completion_tokens=18,
                    )

                transport = MockEvalTransport(_mock)
                st.engine.summarize_fn = lambda msgs, max_toks, timeout: (
                    "Folded steps 1-2 summary; raw step outputs stored in ArchiveStore.",
                    {"prompt_tokens": 120, "cached_tokens": 90, "completion_tokens": 20},
                )
                await _run_loop_turn(
                    kernel,
                    tid,
                    transport,
                    "Read step1..step4, compact older steps, then retrieve step 1 via archive.",
                )
                rec_tel = rec.telemetry

                # Final rendered view must also preserve strict tool-call pairing.
                final_pair_ok, final_pair_msg = validate_tool_call_pairing(st.engine.render())
                all_req_paired = len(transport.pairing_errors) == 0 and final_pair_ok

                ok1 = _check(
                    checks,
                    "compaction_horizon_advanced",
                    st.engine.horizon_step > 0,
                    f"horizon_step={st.engine.horizon_step}, folds={len(rec.folded_segments)}",
                )
                ok2 = _check(
                    checks,
                    "tool_call_pairing_preserved",
                    all_req_paired,
                    f"errors={transport.pairing_errors}, final={final_pair_msg}",
                )
                ok3 = _check(
                    checks,
                    "archive_tool_recovered_marker",
                    marker in retrieved_archive_text
                    and any(marker in m for m in rec.assistant_messages),
                    f"marker_in_archive={marker in retrieved_archive_text}",
                )
                passed = ok1 and ok2 and ok3
                details = (
                    f"horizon_step={st.engine.horizon_step}, "
                    f"pairing_ok={all_req_paired}, archive recovered marker"
                )
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=7,
            name="compaction_and_archive_retrieval",
            title="Multi-step compaction & archive retrieval preserving tool-call pairing",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=7,
        name="compaction_and_archive_retrieval",
        title="Multi-step compaction & archive retrieval preserving tool-call pairing",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_08_malformed_tool_call_recovery(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """8. Malformed tool-call JSON recovery (error fed back to model, succeeds on retry)."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_08_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            init_temp_git_repo(repo, {"src/hello.py": 'GREETING = "hello_recovered"\n'})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                # Parse a real malformed OpenAI tool_call payload through parse_openai_chat_response.
                malformed_resp = parse_openai_chat_response(
                    {
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call_bad_json_1",
                                            "type": "function",
                                            "function": {
                                                "name": "read_file",
                                                "arguments": '{"path": "src/hello.py", broken',
                                            },
                                        }
                                    ],
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 120, "completion_tokens": 25},
                    }
                )
                saw_error_feedback = False
                feedback_snippet = ""

                def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                    nonlocal saw_error_feedback, feedback_snippet
                    if call_idx == 0:
                        return malformed_resp
                    if call_idx == 1:
                        tool_msgs = [
                            m
                            for m in req.messages
                            if m.get("role") == "tool"
                            and m.get("tool_call_id") == "call_bad_json_1"
                        ]
                        if tool_msgs:
                            feedback_snippet = str(tool_msgs[-1].get("content") or "")
                            low = feedback_snippet.lower()
                            saw_error_feedback = any(
                                kw in low for kw in ("json", "parse", "invalid", "error", "arg")
                            )
                        return ProviderResponse(
                            tool_calls=[
                                ToolCallRequest(
                                    id="call_valid_retry_2",
                                    name="read_file",
                                    arguments={"path": "src/hello.py"},
                                )
                            ],
                            prompt_tokens=210,
                            cached_tokens=110,
                            uncached_tokens=100,
                            completion_tokens=24,
                        )
                    return ProviderResponse(
                        text="Recovered from malformed JSON and read src/hello.py.",
                        prompt_tokens=280,
                        cached_tokens=190,
                        uncached_tokens=90,
                        completion_tokens=16,
                    )

                await _run_loop_turn(kernel, tid, MockEvalTransport(_mock), "Read src/hello.py.")
                rec_tel = rec.telemetry

                tc_parse_err = (
                    getattr(malformed_resp.tool_calls[0], "parse_error", None)
                    if malformed_resp.tool_calls
                    else None
                )
                retry_ok = any(
                    tc.get("tool_name") == "read_file"
                    and bool((tc.get("result") or {}).get("ok"))
                    and "hello_recovered" in str((tc.get("result") or {}).get("output") or "")
                    for tc in rec.tool_calls
                )
                ok1 = _check(
                    checks,
                    "malformed_json_flagged_at_parse",
                    bool(tc_parse_err),
                    f"parse_error={tc_parse_err!r}",
                )
                ok2 = _check(
                    checks,
                    "error_fed_back_to_model",
                    saw_error_feedback,
                    f"feedback={feedback_snippet[:100]!r}",
                )
                ok3 = _check(
                    checks,
                    "retry_tool_call_succeeded",
                    retry_ok,
                    f"retry_ok={retry_ok}",
                )
                passed = ok1 and ok2 and ok3
                details = "Malformed tool-call JSON reported back to model and recovered on retry"
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=8,
            name="malformed_tool_call_recovery",
            title="Malformed tool-call JSON recovery",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=8,
        name="malformed_tool_call_recovery",
        title="Malformed tool-call JSON recovery",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_09_repeat_failure_loop_breaker(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """9. Repeat-failure loop breaker (stops runaway failing loop gracefully)."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_09_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            init_temp_git_repo(repo, {"src/app.py": "print('ok')\n"})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": live_model or "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                max_steps = 15

                def _mock(call_idx: int, req: ProviderRequest) -> ProviderResponse:
                    p_toks = 140 + call_idx * 40
                    c_toks = min(p_toks, call_idx * 100)
                    return ProviderResponse(
                        tool_calls=[
                            ToolCallRequest(
                                id=f"call_loop_{call_idx}",
                                name="read_file",
                                arguments={"path": "src/does_not_exist.py"},
                            )
                        ],
                        prompt_tokens=p_toks,
                        cached_tokens=c_toks,
                        uncached_tokens=max(0, p_toks - c_toks),
                        completion_tokens=18,
                    )

                transport = MockEvalTransport(_mock)
                await _run_loop_turn(
                    kernel,
                    tid,
                    transport,
                    "Read src/does_not_exist.py",
                    max_steps=max_steps,
                )
                rec_tel = rec.telemetry

                stopped_early = transport.call_count < max_steps
                ok1 = _check(
                    checks,
                    "breaker_stopped_before_max_steps",
                    stopped_early,
                    f"llm_calls={transport.call_count} (max_steps={max_steps})",
                )
                ok2 = _check(
                    checks,
                    "at_least_2_attempts_before_break",
                    transport.call_count >= 2,
                    f"llm_calls={transport.call_count}",
                )
                passed = ok1 and ok2
                details = (
                    f"Loop breaker halted repeating failure after {transport.call_count} call(s) "
                    f"(max_steps={max_steps})"
                )
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=9,
            name="repeat_failure_loop_breaker",
            title="Repeat-failure loop breaker",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    return EvalScenarioResult(
        id=9,
        name="repeat_failure_loop_breaker",
        title="Repeat-failure loop breaker",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


async def scenario_10_provider_transient_retry(
    *, mode: str, live_transport: Any = None, live_model: str | None = None
) -> EvalScenarioResult:
    """10. Provider transient error (429/503) retry recovery."""
    t0 = time.perf_counter()
    checks: list[dict[str, Any]] = []
    rec_tel = TelemetrySummary()
    attempts: list[int] = []

    class _TransientHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(length)
            idx = len(attempts) + 1
            attempts.append(idx)
            if idx == 1:
                body = json.dumps({"error": {"message": "rate limit exceeded"}}).encode("utf-8")
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if idx == 2:
                body = json.dumps({"error": {"message": "service unavailable"}}).encode("utf-8")
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            ok_payload = {
                "id": "chatcmpl-eval-10",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Recovered cleanly after 429 and 503.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 90,
                    "completion_tokens": 12,
                    "prompt_tokens_details": {"cached_tokens": 45},
                },
            }
            body = json.dumps(ok_payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            _ = (format, args)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _TransientHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        with tempfile.TemporaryDirectory(prefix="tobi_eval_10_", ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            repo = tmp_root / "repo"
            init_temp_git_repo(repo, {"README.md": "# Retry eval\n"})
            kernel = make_isolated_kernel(tmp_root, repo)
            try:
                created = await kernel.handle_rpc(
                    "thread.create",
                    {
                        "workspace_root": str(repo),
                        "bare": True,
                        "sandbox_policy": "workspace-write",
                        "approval_policy": "never",
                        "model": "gpt-4o-mini",
                    },
                )
                tid = created["thread_id"]
                rec = _EventRecorder(kernel)
                kernel.subscribe(tid, rec.on_event)

                transport = OpenAIChatTransport(
                    ProviderConfig(
                        protocol="openai_chat",
                        model="gpt-4o-mini",
                        api_key="eval-local-key",
                        api_base=f"http://127.0.0.1:{port}/v1",
                    )
                )
                await _run_loop_turn(
                    kernel,
                    tid,
                    transport,
                    "Confirm retry recovery.",
                    model="gpt-4o-mini",
                )
                rec_tel = rec.telemetry

                ok1 = _check(
                    checks,
                    "retried_through_429_and_503",
                    len(attempts) == 3,
                    f"http_attempts={len(attempts)}",
                )
                ok2 = _check(
                    checks,
                    "assistant_received_200_response",
                    any("Recovered cleanly" in m for m in rec.assistant_messages),
                    f"messages={rec.assistant_messages}",
                )
                ok3 = _check(
                    checks,
                    "telemetry_recorded_cached_tokens",
                    rec_tel.prompt_tokens == 90 and rec_tel.cached_tokens == 45,
                    f"prompt={rec_tel.prompt_tokens}, cached={rec_tel.cached_tokens}",
                )
                passed = ok1 and ok2 and ok3
                details = f"Recovered after HTTP 429 + 503 on attempt #{len(attempts)}"
            finally:
                await _close_kernel(kernel)
    except Exception as exc:  # noqa: BLE001
        return EvalScenarioResult(
            id=10,
            name="provider_transient_retry",
            title="Provider transient error (429/503) retry recovery",
            passed=False,
            duration_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
            telemetry=rec_tel,
            checks=checks,
        )
    finally:
        server.shutdown()
        server.server_close()

    return EvalScenarioResult(
        id=10,
        name="provider_transient_retry",
        title="Provider transient error (429/503) retry recovery",
        passed=passed,
        duration_s=time.perf_counter() - t0,
        details=details,
        telemetry=rec_tel,
        checks=checks,
    )


ALL_SCENARIOS: list[tuple[int, str, Callable[..., Any]]] = [
    (1, "large_file_navigation", scenario_01_large_file_navigation),
    (2, "atomic_multi_hunk_patch", scenario_02_atomic_multi_hunk_patch),
    (3, "ambiguous_patch_retry", scenario_03_ambiguous_patch_retry),
    (4, "readonly_sandbox_rejection", scenario_04_readonly_sandbox_rejection),
    (5, "workspace_write_approval_gating", scenario_05_workspace_write_approval_gating),
    (6, "secret_env_scrubbing", scenario_06_secret_env_scrubbing),
    (7, "compaction_and_archive_retrieval", scenario_07_compaction_and_archive_retrieval),
    (8, "malformed_tool_call_recovery", scenario_08_malformed_tool_call_recovery),
    (9, "repeat_failure_loop_breaker", scenario_09_repeat_failure_loop_breaker),
    (10, "provider_transient_retry", scenario_10_provider_transient_retry),
]


# ---------------------------------------------------------------------------
# Runner & formatting
# ---------------------------------------------------------------------------


async def run_eval_suite(
    *,
    mode: str = "mock",
    model: str | None = None,
    provider: str | None = None,
    scenario_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Run the selected eval scenarios and return the structured scorecard payload."""
    t_suite_start = time.perf_counter()
    live_transport: Any = None
    resolved_model = model or "gpt-4o-mini"

    if mode == "live":
        cfg = resolve_provider_config(model=model or "", provider=provider)
        if cfg is None:
            raise RuntimeError(
                "Live mode requires a configured provider/API key "
                "(set TOBI_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY or configure ~/.tobi/config.toml)."
            )
        live_transport = make_transport(cfg)
        resolved_model = cfg.model

    selected = ALL_SCENARIOS
    if scenario_ids:
        wanted = set(scenario_ids)
        selected = [s for s in ALL_SCENARIOS if s[0] in wanted]

    results: list[EvalScenarioResult] = []
    for _sid, _name, fn in selected:
        res = await fn(mode=mode, live_transport=live_transport, live_model=resolved_model)
        results.append(res)

    total_prompt = sum(r.telemetry.prompt_tokens for r in results)
    total_cached = sum(r.telemetry.cached_tokens for r in results)
    total_completion = sum(r.telemetry.completion_tokens for r in results)
    costs = [r.telemetry.turn_cost_usd for r in results if r.telemetry.turn_cost_usd is not None]
    total_cost: float | None = round(sum(costs), 6) if costs else None
    passed_count = sum(1 for r in results if r.passed)

    return {
        "mode": mode,
        "model": resolved_model,
        "total": len(results),
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "all_passed": passed_count == len(results) and len(results) > 0,
        "duration_s": round(time.perf_counter() - t_suite_start, 4),
        "telemetry_totals": {
            "prompt_tokens": total_prompt,
            "cached_tokens": total_cached,
            "completion_tokens": total_completion,
            "kv_hit_rate": round(total_cached / total_prompt, 4) if total_prompt > 0 else 0.0,
            "total_cost_usd": total_cost,
        },
        "scenarios": [r.to_dict() for r in results],
    }


def format_markdown_scorecard(report: dict[str, Any]) -> str:
    """Render a concise Markdown pass/fail scorecard with token/cache/cost telemetry."""
    lines: list[str] = [
        f"# Tobi Harness Eval Scorecard (`mode={report['mode']}`, `model={report['model']}`)",
        "",
        f"**Result:** {report['passed']}/{report['total']} passed in {report['duration_s']:.2f}s",
        "",
        "| # | Scenario | Status | Time (s) | Tokens (P/C/Out) | KV Hit | Cost (USD) | Details |",
        "|---:|---|---|---:|---|---:|---:|---|",
    ]
    for sc in report.get("scenarios", []):
        tel = sc.get("telemetry") or {}
        status = "PASS" if sc.get("passed") else "FAIL"
        toks = (
            f"{tel.get('prompt_tokens', 0)}/"
            f"{tel.get('cached_tokens', 0)}/"
            f"{tel.get('completion_tokens', 0)}"
        )
        kv = f"{float(tel.get('kv_hit_rate', 0.0)) * 100:.1f}%"
        cost_val = tel.get("turn_cost_usd")
        cost_s = f"${cost_val:.5f}" if isinstance(cost_val, (int, float)) else "null"
        detail = str(sc.get("error") or sc.get("details") or "").replace("|", "\\|")[:90]
        lines.append(
            f"| {sc['id']} | `{sc['name']}` | {status} | {sc['duration_s']:.2f} | "
            f"{toks} | {kv} | {cost_s} | {detail} |"
        )
    totals = report.get("telemetry_totals") or {}
    t_cost = totals.get("total_cost_usd")
    t_cost_s = f"${t_cost:.5f}" if isinstance(t_cost, (int, float)) else "null"
    lines.extend(
        [
            "",
            (
                f"**Totals:** prompt={totals.get('prompt_tokens', 0)}, "
                f"cached={totals.get('cached_tokens', 0)}, "
                f"completion={totals.get('completion_tokens', 0)}, "
                f"kv_hit={float(totals.get('kv_hit_rate', 0.0)) * 100:.1f}%, "
                f"cost={t_cost_s}"
            ),
        ]
    )
    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run Tobi's 10-scenario production coding-harness eval suite."
    )
    parser.add_argument(
        "--mode",
        choices=("mock", "live"),
        default="mock",
        help="Evaluation mode: 'mock' (deterministic, offline) or 'live' (configured provider).",
    )
    parser.add_argument("--model", default=None, help="Model override (for live or telemetry).")
    parser.add_argument("--provider", default=None, help="Optional provider override in live mode.")
    parser.add_argument(
        "--scenarios",
        default=None,
        help="Comma-separated scenario numbers to run (e.g. '1,2,10'). Defaults to all 10.",
    )
    parser.add_argument(
        "--format",
        choices=("both", "markdown", "json"),
        default="both",
        help="Stdout report format.",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional file path to write the structured JSON report.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint running the selected eval scenarios and printing the scorecard."""
    args = _parse_args(argv)
    scenario_ids: list[int] | None = None
    if args.scenarios:
        scenario_ids = [int(tok.strip()) for tok in args.scenarios.split(",") if tok.strip()]

    try:
        report = asyncio.run(
            run_eval_suite(
                mode=args.mode,
                model=args.model,
                provider=args.provider,
                scenario_ids=scenario_ids,
            )
        )
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    if args.format in ("both", "markdown"):
        print(format_markdown_scorecard(report))
    if args.format == "both":
        print("\n```json")
        print(json.dumps(report, indent=2, ensure_ascii=False))
        print("```")
    elif args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))

    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
