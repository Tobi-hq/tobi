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
    sandbox_backend: str = "local-os",
    sandbox_kind: str = "local_os",
    sandbox_fs_mode: str = "host_shared",
    sandbox_workspace: str | None = None,
    inline_glossary: bool = True,
    ptc_enabled: bool = True,
) -> str:
    """Render the frozen base + environment system prompt for a Thread."""
    base = load_prompt("base")
    if ptc_enabled:
        base = (
            f"{base}\n\n"
            "<programmatic_tool_calling>\n"
            "- **Layered PTC (`ptc_exec`)**: For multi-file exploration, cross-file audits, or batching 3+ reads/searches with in-memory filtering/aggregation, prefer a single `ptc_exec(code, description)` call using `await tobi.gather(...)` (up to 4 concurrent read-only calls; mutating calls like `tobi.apply_patch` / `tobi.shell` are serialized under normal approvals). Return only the concise distilled result—full child data up to 8 MiB stays inside the worker.\n"
            "- **Do NOT over-use PTC**: For simple 1–2 step reads, edits, or shell commands—and for top-level control tools (`update_plan`, `ask_user_question`, `subagent`, `render_widget`, `plugin`, `automation`)—call native tools directly.\n"
            '- **Project Tools (`.tobi/tools/`)**: When a `ptc_exec` workflow proves reusable across future tasks in this repository (or the user asks to save it), crystallize it via `project_tool(action="save", name=..., description=..., code=...)`. Saved tools are indexed at thread start and runnable in BOTH normal mode (`project_tool(action="run", ...)`) and inside `ptc_exec` (`await tobi.project_tool(...)`).\n'
            "</programmatic_tool_calling>"
        )
    if inline_glossary:
        base = (
            f"{base}\n\n"
            "<inline_glossary>\n"
            "- When mentioning technical acronyms, jargon, or domain-specific terms that a reader may want a quick definition for (e.g. `PPI`, `FRC`, `KV Cache`, `gRPC`), you may annotate up to 2–4 key terms per reply using `[Term](term:One-sentence plain-language explanation)`.\n"
            "- Keep explanations concise (under 25 words) and never annotate inside code blocks, URLs, or headings.\n"
            "</inline_glossary>"
        )
    env_tpl = load_prompt("env")
    clean_model = str(model or "").strip()
    clean_provider = str(provider or "").strip()
    if clean_provider and clean_model:
        model_identity = f"{clean_provider} / {clean_model}"
    else:
        model_identity = clean_model or clean_provider or "unknown"
    effort_label = str(reasoning_effort or "").strip() or "default"
    host_os = f"{platform.system()} ({platform.machine() or 'unknown'})"
    backend = str(sandbox_backend or "local-os").strip() or "local-os"
    kind = str(sandbox_kind or "local_os").strip() or "local_os"
    fs_mode = str(sandbox_fs_mode or "host_shared").strip() or "host_shared"
    remote_ws = str(sandbox_workspace or "").strip()

    if backend == "local-os" and kind == "local_os" and fs_mode == "host_shared":
        eff_os_name = host_os
        eff_shell_kind = shell_kind or "none detected (pure-Python core tools only)"
        sandbox_env = "`local-os` (local host, `fs_mode=host_shared`)"
    elif fs_mode == "proxied":
        eff_os_name = f"Remote / Cloud Sandbox (`{backend}`, host UI: {host_os})"
        eff_shell_kind = f"remote sandbox shell inside `{backend}` (NOT local host shell)"
        ws_note = f", remote workspace: `{remote_ws}`" if remote_ws else ""
        sandbox_env = (
            f"`{backend}` ({kind}, `fs_mode=proxied`{ws_note}) — "
            "`shell`, `read_file`, `view_image`, `apply_patch`, `grep`, and `glob` execute inside this "
            f"remote sandbox, NOT on the local host (`{workspace_root}` is synced only when "
            "File Sync is active)."
        )
    else:
        eff_os_name = f"Isolated Sandbox (`{backend}`, host UI: {host_os})"
        eff_shell_kind = f"isolated sandbox shell inside `{backend}` (NOT local host shell)"
        ws_note = f", sandbox workspace: `{remote_ws}`" if remote_ws else ""
        sandbox_env = (
            f"`{backend}` ({kind}, `fs_mode={fs_mode}`{ws_note}) — "
            "`shell` commands execute inside this isolated sandbox container."
        )

    env_block = env_tpl.format(
        os_name=eff_os_name,
        workspace_root=workspace_root,
        sandbox_env=sandbox_env,
        shell_kind=eff_shell_kind,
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
