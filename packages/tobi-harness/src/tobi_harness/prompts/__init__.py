"""Zero-dependency pure-Markdown prompt loader for ``tobi-harness``."""

from __future__ import annotations

import platform
from pathlib import Path

_PROMPTS_DIR = Path(__file__).resolve().parent

_PROFILE_GUIDANCE = {
    "frontier-cloud": (
        "Full multi-tool reasoning; use Plan Mode (`plugins/plan-mode`) and Subagents "
        "(`plugins/subagent`) proactively on complex multi-file tasks."
    ),
    "midtier-fast": (
        "Prefer concise tool batches and avoid redundant re-reads of unmodified files."
    ),
    "local-vllm": ("Keep turns concise and concrete; call one focused tool or batch per step."),
}


def load_prompt(name: str) -> str:
    """Load a pure ``.md`` prompt template by stem (e.g. ``base`` -> ``base.md``)."""
    stem = name[:-3] if name.endswith(".md") else name
    path = _PROMPTS_DIR / f"{stem}.md"
    if not path.exists():
        raise FileNotFoundError(f"Unknown prompt template: {path}")
    return path.read_text(encoding="utf-8").strip()


def render_base_system_prompt(
    *,
    workspace_root: str,
    shell_kind: str,
    sandbox_policy: str,
    approval_policy: str,
    profile_name: str,
    model: str | None = None,
    provider: str | None = None,
    reasoning_effort: str | None = None,
) -> str:
    """Render the frozen base + environment system prompt for a Thread."""
    base = load_prompt("base")
    env_tpl = load_prompt("env")
    clean_model = str(model or "").strip()
    clean_provider = str(provider or "").strip()
    if clean_provider and clean_model:
        model_identity = f"{clean_provider} / {clean_model}"
    else:
        model_identity = clean_model or clean_provider or "unknown"
    effort_label = str(reasoning_effort or "").strip() or "default"
    env_block = env_tpl.format(
        os_name=f"{platform.system()} ({platform.machine() or 'unknown'})",
        workspace_root=workspace_root,
        shell_kind=shell_kind or "none detected (pure-Python core tools only)",
        sandbox_policy=sandbox_policy,
        approval_policy=approval_policy,
        model_identity=model_identity,
        reasoning_effort=effort_label,
        profile_name=profile_name,
        profile_guidance=_PROFILE_GUIDANCE.get(profile_name, _PROFILE_GUIDANCE["frontier-cloud"]),
    )
    return f"{base}\n\n{env_block}".strip()


def render_memory_prompt(*, project_memory_dir: str, global_memory_dir: str) -> str:
    """Render persistent memory guidance from ``memory.md``."""
    tpl = load_prompt("memory")
    return tpl.format(
        project_memory_dir=project_memory_dir,
        global_memory_dir=global_memory_dir,
    ).strip()


class _DefaultEmpty(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return ""


def render_command_prompt(name: str, **kwargs: str) -> str:
    """Render a command prompt template (``cmd_init`` / ``cmd_review`` / ``cmd_grill_me``)."""
    tpl = load_prompt(name)
    return tpl.format_map(_DefaultEmpty(**kwargs)).strip()


__all__ = [
    "load_prompt",
    "render_base_system_prompt",
    "render_command_prompt",
    "render_memory_prompt",
]
