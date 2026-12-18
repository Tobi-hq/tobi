"""Typed ``Protocol`` service seams for the Tobi microkernel.

These structural interfaces decouple the agent loop from any single
implementation. Native plugins and alternative backends implement them without
inheriting from (and thus being locked to) ``tobi-core``."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .types import (
    CloudCostRates,
    CompactionPlan,
    ContextSegment,
    FileSyncDirection,
    FileSyncStatus,
    ProviderProtocol,
    SandboxBackendInfo,
    SandboxFsMode,
    SandboxPolicy,
    SandboxSessionStatus,
    TokenUsage,
    TurnMeta,
)


@runtime_checkable
class ContextEngine(Protocol):
    """Maintains an append-only turn ledger and renders a prompt view."""

    @property
    def horizon_step(self) -> int: ...

    def append_turn(self, turn: dict[str, Any], meta: TurnMeta) -> None: ...

    def render(self) -> list[dict[str, Any]]:
        """Return the projected message list for the next LLM request.

        MUST NOT mutate the canonical ledger."""
        ...

    def on_turn(self, meta: TurnMeta) -> CompactionPlan | None: ...

    def decide(self, *, force: bool = False, instructions: str | None = None) -> CompactionPlan: ...

    def commit_fold(self, plan: CompactionPlan) -> None: ...

    def segments(self) -> list[ContextSegment]: ...


@runtime_checkable
class GoalSignalProvider(Protocol):
    """Emits goal boundaries and status hints into the ContextEngine."""

    def signals(self) -> list[dict[str, Any]]: ...


@runtime_checkable
class CostModel(Protocol):
    """Computes turn cost, cache savings, recompute penalty, and TTL state."""

    def rates(self, model: str) -> CloudCostRates: ...

    def turn_cost(self, usage: TokenUsage, model: str) -> float | None: ...

    def savings(self, usage: TokenUsage, model: str) -> float | None: ...

    def ttl_expired(self, now_ts: float) -> bool: ...

    def record_llm_call(self, ts: float) -> None: ...


@runtime_checkable
class ModelCapabilityProfile(Protocol):
    name: str
    provider_protocol: ProviderProtocol
    supports_prefill: bool
    supports_cache_control: bool
    context_window: int

    def annotate_request(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


@runtime_checkable
class ProviderTransport(Protocol):
    protocol: ProviderProtocol

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], **opts: Any
    ) -> dict[str, Any]: ...


@runtime_checkable
class ToolRegistry(Protocol):
    def schema(self) -> list[dict[str, Any]]: ...

    def digest(self) -> str: ...

    async def dispatch(self, name: str, args: dict[str, Any]) -> dict[str, Any]: ...


@runtime_checkable
class SandboxLauncher(Protocol):
    async def run(
        self, argv: list[str], *, cwd: str | None = None, timeout: float | None = None
    ) -> dict[str, Any]: ...

    async def cleanup(self) -> None: ...


@runtime_checkable
class SandboxSession(Protocol):
    """Thread-bound execution, filesystem proxy, git, and checkpoint session."""

    session_id: str
    backend_id: str
    fs_mode: SandboxFsMode
    policy: SandboxPolicy

    # Lifecycle
    async def status(self) -> SandboxSessionStatus: ...

    async def suspend(self) -> SandboxSessionStatus: ...

    async def resume(self) -> SandboxSessionStatus: ...

    async def destroy(self) -> None: ...

    async def health(self) -> dict[str, Any]: ...

    # Command execution
    async def exec(
        self,
        command: str | list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_s: float | None = None,
        stream: bool = False,
        on_chunk: Any = None,
        exec_id: str | None = None,
    ) -> dict[str, Any]: ...

    async def cancel(self, exec_id: str | None = None) -> bool: ...

    async def cleanup(self) -> None: ...

    # Filesystem proxy
    async def fs_list(
        self, path: str = ".", *, include_hidden: bool = False, max_depth: int = 4
    ) -> dict[str, Any]: ...

    async def fs_stat(self, path: str) -> dict[str, Any]: ...

    async def fs_read(
        self,
        path: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        max_bytes: int = 2_000_000,
        encoding: str = "text",
    ) -> dict[str, Any]: ...

    async def fs_write(
        self, path: str, content: str | bytes, *, encoding: str = "text"
    ) -> dict[str, Any]: ...

    async def fs_delete(self, path: str) -> dict[str, Any]: ...

    async def fs_apply_patch(
        self, path: str, patch: str, *, encoding: str = "text"
    ) -> dict[str, Any]: ...

    async def fs_grep(
        self,
        pattern: str,
        *,
        path: str = ".",
        include: str | None = None,
        ignore_case: bool = False,
        max_matches: int = 500,
        regex: bool = True,
    ) -> dict[str, Any]: ...

    async def fs_glob(
        self, pattern: str, *, path: str = ".", max_results: int = 1000
    ) -> dict[str, Any]: ...

    # Git & turn checkpoints
    async def git_status(self) -> dict[str, Any]: ...

    async def git_diff(
        self,
        *,
        staged: bool = False,
        base_ref: str | None = None,
        target_ref: str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]: ...

    async def checkpoint_create(self, turn_id: str) -> str: ...

    async def checkpoint_restore(self, checkpoint_id: str) -> bool: ...


@runtime_checkable
class SandboxFileSyncSession(Protocol):
    """Optional real-time workspace synchronization extension for ``SandboxSession``."""

    async def sync_start(
        self,
        *,
        local_path: str | None = None,
        remote_path: str = ".",
        direction: FileSyncDirection = "bidirectional",
        watch: bool = True,
        ignore: list[str] | None = None,
        delete: bool = False,
        interval_ms: int = 1000,
        conflict: str = "newer",
    ) -> FileSyncStatus | dict[str, Any]: ...

    async def sync_stop(self, sync_id: str | None = None) -> bool: ...

    async def sync_now(
        self,
        sync_id: str | None = None,
        *,
        direction: FileSyncDirection | None = None,
    ) -> FileSyncStatus | dict[str, Any]: ...

    async def sync_status(self) -> FileSyncStatus | dict[str, Any]: ...


@runtime_checkable
class SandboxBackend(Protocol):
    """Global descriptor and session factory for local OS, container, or remote sandboxes."""

    backend_id: str
    info: SandboxBackendInfo

    async def create_session(
        self,
        thread_id: str,
        workspace_root: str,
        policy: SandboxPolicy,
        config: dict[str, Any] | None = None,
    ) -> SandboxSession: ...


@runtime_checkable
class ArchiveStore(Protocol):
    def archive_step(self, thread_id: str, meta: TurnMeta, raw: str) -> str: ...

    def get_steps(self, thread_id: str, step_ids: list[int]) -> list[dict[str, Any]]: ...


@runtime_checkable
class SessionStore(Protocol):
    def next_seq(self, thread_id: str) -> int: ...

    def append_event(self, thread_id: str, event: str, payload: dict[str, Any]) -> int: ...

    def events_since(self, thread_id: str, since_seq: int) -> list[dict[str, Any]]: ...


@runtime_checkable
class PinEvaluator(Protocol):
    """Resolves manual pin overrides to keep segments uncompacted."""

    def is_pinned(self, segment: ContextSegment) -> bool: ...
