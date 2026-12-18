"""Pure helpers, defaults, settings resolution, and summarization for :mod:`agent_loop`."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from tobi_core.compact import SummarizeFn

from ..providers import ProviderRequest, ProviderTransport

DEFAULT_MAX_STEPS = 0  # 0 = unlimited (guarded by repeat-loop breaker & user cancel)
DEFAULT_GOAL_MAX_STEPS = 0
DEFAULT_MAX_TOKENS = 16384
DEFAULT_WRAP_UP_MAX_TOKENS = 2048
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_TRUNCATION_CONTINUATIONS = 2
DEFAULT_MAX_GOAL_CONTINUATIONS = 3
DEFAULT_MAX_EMERGENCY_COMPACTIONS = 2
DEFAULT_REPEAT_WARN_THRESHOLD = 3
DEFAULT_REPEAT_BREAK_THRESHOLD = 5
DEFAULT_MAX_PARALLEL_TOOLS = 8

_GOAL_DONE_MARKERS = (
    "[goal_complete]",
    "<goal_complete/>",
    "[goal_blocked]",
    "<goal_blocked/>",
)

_EMERGENCY_COMPACT_INSTRUCTIONS = "Emergency compaction due to context length limit"


def _load_agent_section(workspace_root: str | None = None) -> dict[str, Any]:
    try:
        from ..providers import load_config

        cfg = load_config(workspace_root=workspace_root, scope="effective")
    except Exception:  # noqa: BLE001
        return {}
    agent = cfg.get("agent")
    return dict(agent) if isinstance(agent, dict) else {}


def _opt_int(raw: Any, *, minimum: int = 0) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = int(raw)
        if val >= minimum:
            return val
    return None


def _opt_float(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


def _resolve_model_max_output(
    model: str | None,
    *,
    provider: str | None = None,
    workspace_root: str | None = None,
) -> int | None:
    if not model:
        return None
    try:
        from ..providers import resolve_model_limits

        limits = resolve_model_limits(model, provider=provider, workspace_root=workspace_root)
    except Exception:  # noqa: BLE001
        return None
    return _opt_int(limits.get("max_output_tokens"), minimum=1)


def resolve_agent_settings(
    st: Any | None,
    *,
    model: str | None = None,
    explicit_max_steps: int | None = None,
    explicit_max_tokens: int | None = None,
    explicit_wrap_up_max_tokens: int | None = None,
    explicit_temperature: float | None = None,
    explicit_max_truncation_continuations: int | None = None,
    explicit_max_emergency_compactions: int | None = None,
    explicit_repeat_warn_threshold: int | None = None,
    explicit_repeat_break_threshold: int | None = None,
    explicit_max_parallel_tools: int | None = None,
) -> dict[str, Any]:
    """Resolve effective loop settings from explicit overrides, thread model, and ``tobi.toml``."""
    ws_root = getattr(st, "workspace_root", None) if st is not None else None
    agent_cfg = _load_agent_section(ws_root)

    cfg_max_steps = _opt_int(agent_cfg.get("max_steps"), minimum=0)
    max_steps = (
        max(0, int(explicit_max_steps))
        if explicit_max_steps is not None
        else (cfg_max_steps if cfg_max_steps is not None else DEFAULT_MAX_STEPS)
    )

    if explicit_max_tokens is not None:
        max_tokens = max(1, int(explicit_max_tokens))
    else:
        cfg_max_tokens = _opt_int(agent_cfg.get("max_tokens"), minimum=1)
        if cfg_max_tokens is not None:
            max_tokens = cfg_max_tokens
        else:
            eff_model = model or (getattr(st, "model", None) if st is not None else None)
            eff_provider = getattr(st, "provider", None) if st is not None else None
            model_out = _resolve_model_max_output(
                eff_model, provider=eff_provider, workspace_root=ws_root
            )
            max_tokens = model_out if model_out is not None else DEFAULT_MAX_TOKENS

    if explicit_wrap_up_max_tokens is not None:
        wrap_up_max_tokens = max(1, int(explicit_wrap_up_max_tokens))
    else:
        cfg_wrap = _opt_int(agent_cfg.get("wrap_up_max_tokens"), minimum=1)
        wrap_up_max_tokens = (
            cfg_wrap if cfg_wrap is not None else min(DEFAULT_WRAP_UP_MAX_TOKENS, max_tokens)
        )

    if explicit_temperature is not None:
        temperature = float(explicit_temperature)
    else:
        cfg_temp = _opt_float(agent_cfg.get("temperature"))
        temperature = cfg_temp if cfg_temp is not None else DEFAULT_TEMPERATURE

    if explicit_max_truncation_continuations is not None:
        max_trunc = max(0, int(explicit_max_truncation_continuations))
    else:
        cfg_trunc = _opt_int(agent_cfg.get("max_truncation_continuations"), minimum=0)
        max_trunc = cfg_trunc if cfg_trunc is not None else DEFAULT_MAX_TRUNCATION_CONTINUATIONS

    if explicit_max_emergency_compactions is not None:
        max_emerg = max(0, int(explicit_max_emergency_compactions))
    else:
        cfg_emerg = _opt_int(agent_cfg.get("max_emergency_compactions"), minimum=0)
        max_emerg = cfg_emerg if cfg_emerg is not None else DEFAULT_MAX_EMERGENCY_COMPACTIONS

    if explicit_repeat_warn_threshold is not None:
        repeat_warn = max(2, int(explicit_repeat_warn_threshold))
    else:
        cfg_warn = _opt_int(agent_cfg.get("repeat_warn_threshold"), minimum=2)
        repeat_warn = cfg_warn if cfg_warn is not None else DEFAULT_REPEAT_WARN_THRESHOLD

    if explicit_repeat_break_threshold is not None:
        repeat_break = max(repeat_warn + 1, int(explicit_repeat_break_threshold))
    else:
        cfg_break = _opt_int(agent_cfg.get("repeat_break_threshold"), minimum=3)
        repeat_break = max(
            repeat_warn + 1,
            cfg_break if cfg_break is not None else DEFAULT_REPEAT_BREAK_THRESHOLD,
        )

    cfg_goal_steps = _opt_int(agent_cfg.get("goal_max_steps"), minimum=0)
    if cfg_goal_steps is not None:
        goal_max_steps = cfg_goal_steps
    elif max_steps <= 0 or DEFAULT_GOAL_MAX_STEPS <= 0:
        goal_max_steps = 0
    else:
        goal_max_steps = max(max_steps, DEFAULT_GOAL_MAX_STEPS)
    cfg_goal_cont = _opt_int(agent_cfg.get("max_goal_continuations"), minimum=0)
    max_goal_cont = cfg_goal_cont if cfg_goal_cont is not None else DEFAULT_MAX_GOAL_CONTINUATIONS

    if explicit_max_parallel_tools is not None:
        max_parallel = max(1, int(explicit_max_parallel_tools))
    else:
        cfg_parallel = _opt_int(agent_cfg.get("max_parallel_tools"), minimum=1)
        max_parallel = cfg_parallel if cfg_parallel is not None else DEFAULT_MAX_PARALLEL_TOOLS

    return {
        "max_steps": max_steps,
        "goal_max_steps": goal_max_steps,
        "max_tokens": max_tokens,
        "wrap_up_max_tokens": wrap_up_max_tokens,
        "temperature": temperature,
        "max_truncation_continuations": max_trunc,
        "max_goal_continuations": max_goal_cont,
        "max_emergency_compactions": max_emerg,
        "repeat_warn_threshold": repeat_warn,
        "repeat_break_threshold": repeat_break,
        "max_parallel_tools": max_parallel,
    }


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


def _content_char_count(content: Any) -> int:
    if isinstance(content, list):
        total = 0
        for blk in content:
            if not isinstance(blk, dict):
                total += len(str(blk))
            elif blk.get("type") == "image":
                total += 4000
            else:
                total += len(str(blk.get("text") or ""))
        return total
    return len(str(content or ""))


def build_user_message_content(
    prompt: str,
    image_blocks: list[dict[str, Any]] | None = None,
) -> str | list[dict[str, Any]]:
    """Build string or multimodal user message content preserving canonical blocks."""
    if not image_blocks:
        return prompt
    blocks: list[dict[str, Any]] = []
    if prompt:
        blocks.append({"type": "text", "text": prompt})
    blocks.extend(image_blocks)
    return blocks


def _resolve_horizon_msg_idx(engine: Any, msg_count: int) -> int | None:
    """Resolve the rendered message index of the compaction horizon safely."""
    fn = getattr(engine, "rendered_horizon_index", None)
    if not callable(fn):
        return None
    idx = fn()
    if isinstance(idx, int) and 0 <= idx < msg_count:
        return idx
    return None


def _infer_horizon_msg_idx(messages: list[dict[str, Any]]) -> int | None:
    """Infer the last compacted horizon message index from ``_compacted_of`` markers."""
    for idx in range(len(messages) - 1, -1, -1):
        msg = messages[idx]
        if isinstance(msg, dict) and msg.get("_compacted_of"):
            return idx
    return None


def _estimate_overhead_tokens(
    static_prefix: str | None,
    tools_schema: list[dict[str, Any]] | None,
) -> int:
    """Estimate token overhead for the frozen static prefix and tool schemas."""
    from tobi_core.compact.engine import _estimate_tokens

    total = _estimate_tokens(static_prefix or "")
    if tools_schema:
        try:
            tools_json = json.dumps(tools_schema, ensure_ascii=False)
        except (TypeError, ValueError):
            tools_json = str(tools_schema)
        total += _estimate_tokens(tools_json)
    return total


def _is_context_overflow(exc: BaseException) -> bool:
    return getattr(exc, "kind", None) == "context_overflow"


def _is_response_truncated(resp: Any) -> bool:
    if hasattr(resp, "truncated"):
        return bool(getattr(resp, "truncated", False))
    stop_reason = str(getattr(resp, "stop_reason", "") or "").strip().lower()
    return stop_reason in ("max_tokens", "length", "max_output_tokens")


def _canonical_tool_call_key(tc: Any) -> tuple[str, str]:
    parse_error = getattr(tc, "parse_error", None)
    if parse_error:
        raw = str(getattr(tc, "raw_arguments", None) or "")
        return (str(tc.name), f"__parse_error__:{raw[:200]}")
    try:
        canon = json.dumps(tc.arguments, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        canon = repr(tc.arguments)
    return (str(tc.name), canon)


def _normalize_error_sig(tool_name: str, text: str) -> tuple[str, str] | None:
    compact = " ".join(str(text or "").strip().split())
    if not compact:
        return None
    return (str(tool_name), compact[:240])


def _format_malformed_args_error(tc: Any, *, truncated: bool) -> str:
    parse_error = str(getattr(tc, "parse_error", None) or "invalid JSON")
    raw_args = getattr(tc, "raw_arguments", None)
    if raw_args is None:
        snippet = "<none>"
    else:
        raw_str = str(raw_args)
        snippet = raw_str[:500] + ("...[truncated]" if len(raw_str) > 500 else "")
    if truncated:
        return (
            f"Error: Tool call '{tc.name}' was NOT executed because the model response was "
            f"truncated at max_tokens, leaving incomplete/invalid JSON arguments "
            f"({parse_error}). Raw arguments snippet: {snippet!r}. "
            "Retry with smaller edits or chunks so the tool call fits within max_tokens."
        )
    return (
        f"Error: Tool call '{tc.name}' was NOT executed because its JSON arguments could not "
        f"be parsed ({parse_error}). Raw arguments snippet: {snippet!r}. "
        "Please retry the tool call with valid JSON arguments."
    )


def _partition_tool_calls(
    tool_calls: list[Any],
    is_parallel_fn: Callable[[int, Any], bool],
) -> list[tuple[bool, list[tuple[int, Any]]]]:
    """Group contiguous concurrency-safe tool calls into parallel waves while
    preserving serial ordering barriers for mutating or approval-gated calls.
    """
    waves: list[tuple[bool, list[tuple[int, Any]]]] = []
    current_parallel: list[tuple[int, Any]] = []
    for idx, tc in enumerate(tool_calls):
        if is_parallel_fn(idx, tc):
            current_parallel.append((idx, tc))
        else:
            if current_parallel:
                waves.append((True, current_parallel))
                current_parallel = []
            waves.append((False, [(idx, tc)]))
    if current_parallel:
        waves.append((True, current_parallel))
    return waves


def make_summarize_fn(
    *,
    transport: ProviderTransport,
    model: str,
    system_prompt: str,
    tools: list[dict[str, Any]],
    cache_key: str | None = None,
    effort: str | None = None,
    get_effort: Callable[[], str | None] | None = None,
    get_horizon_msg_idx: Callable[[int], int | None] | None = None,
    temperature: float | None = None,
) -> SummarizeFn:
    """Create a synchronous KV-warm compaction ``SummarizeFn`` backed by ``ProviderTransport``."""
    runtime_ctx: dict[str, Any] = {
        "effort": effort,
        "engine": None,
        "thread_temperature": None,
    }

    def _summarize(
        messages: list[dict[str, Any]], max_tokens: int, timeout_s: float
    ) -> tuple[str | None, dict[str, Any]]:
        eff = get_effort() if callable(get_effort) else runtime_ctx.get("effort")
        eff_str = str(eff).strip() if eff else None

        h_idx: int | None = None
        if callable(get_horizon_msg_idx):
            raw_idx = get_horizon_msg_idx(len(messages))
            if isinstance(raw_idx, int) and 0 <= raw_idx < len(messages):
                h_idx = raw_idx
        elif runtime_ctx.get("engine") is not None:
            h_idx = _resolve_horizon_msg_idx(runtime_ctx["engine"], len(messages))
        if h_idx is None:
            h_idx = _infer_horizon_msg_idx(messages)

        # Preserve the thread's effort & temperature when thinking/effort is active
        # (never force temperature=0.0 alongside Anthropic thinking, which invalidates
        # the prompt cache).
        if eff_str:
            thread_temp = runtime_ctx.get("thread_temperature")
            if temperature is not None:
                req_temp = float(temperature)
            elif thread_temp is not None:
                req_temp = float(thread_temp)
            else:
                req_temp = DEFAULT_TEMPERATURE
        else:
            req_temp = float(temperature) if temperature is not None else 0.0

        try:
            resp = transport.complete_sync(
                ProviderRequest(
                    model=model,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                    temperature=req_temp,
                    timeout_s=timeout_s,
                    cache_key=cache_key,
                    horizon_msg_idx=h_idx,
                    disable_tools=True,
                    effort=eff_str,
                )
            )
            prompt_toks = int(getattr(resp, "prompt_tokens", 0) or 0)
            cached_toks = int(getattr(resp, "cached_tokens", 0) or 0)
            cache_write_toks = int(getattr(resp, "cache_write_tokens", 0) or 0)
            raw_uncached = getattr(resp, "uncached_tokens", None)
            if raw_uncached is not None:
                uncached_toks = int(raw_uncached or 0)
            else:
                uncached_toks = max(0, prompt_toks - cached_toks - cache_write_toks)
            completion_toks = int(getattr(resp, "completion_tokens", 0) or 0)
            return resp.text, {
                "prompt_tokens": prompt_toks,
                "cached_tokens": cached_toks,
                "uncached_tokens": uncached_toks,
                "cache_write_tokens": cache_write_toks,
                "completion_tokens": completion_toks,
            }
        except Exception as exc:  # noqa: BLE001
            return None, {"error": str(exc)}

    def _bind_runtime_context(
        *,
        effort: str | None = None,
        engine: Any = None,
        temperature: float | None = None,
    ) -> None:
        runtime_ctx["effort"] = effort
        if engine is not None:
            runtime_ctx["engine"] = engine
        if temperature is not None:
            runtime_ctx["thread_temperature"] = temperature

    _summarize._bind_runtime_context = _bind_runtime_context  # type: ignore[attr-defined]
    return _summarize
