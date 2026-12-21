"""Project-local reusable toolset (``.tobi/tools/*.py``) with SHA-256 trust pinning.

Crystallized PTC scripts or user-authored Python helpers live under
``<workspace>/.tobi/tools/<name>.py`` with a static ``TOOL_META`` dict and a
``run(args, tobi)`` (sync or async) entry point.

Security invariants:
- Startup discovery uses ``ast.parse`` + ``ast.literal_eval`` only—never
  imports or executes untrusted workspace code.
- Execution requires SHA-256 trust pinning in ``~/.tobi/trusted_project_tools.json``
  (invalidated on any 1-byte modification) or explicit user approval via
  ``PendingApproval``—models can never self-trust repo-shared tools.
- Callable both directly in non-PTC mode (``project_tool(action="run", ...)``)
  and inside ``ptc_exec`` (``await tobi.project_tool(...)``).
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..paths import tobi_home

PROJECT_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PROJECT_TOOLS_REL_DIR = Path(".tobi") / "tools"
MAX_PROJECT_TOOL_BYTES = 256 * 1024  # 256 KiB per saved tool script


@dataclass(frozen=True)
class ProjectToolSpec:
    """Static metadata parsed safely via AST from ``.tobi/tools/<name>.py``."""

    name: str
    path: Path
    description: str
    parameters: dict[str, Any]
    sha256: str
    trusted: bool
    has_run_entry: bool

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": str(self.path),
            "description": self.description,
            "parameters": self.parameters,
            "sha256": self.sha256[:12],
            "trusted": self.trusted,
            "has_run_entry": self.has_run_entry,
        }


def _trust_store_path() -> Path:
    return tobi_home() / "trusted_project_tools.json"


def _load_trust_store() -> dict[str, dict[str, Any]]:
    path = _trust_store_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def _save_trust_store(store: dict[str, dict[str, Any]]) -> None:
    path = _trust_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _canonical_path_key(path: Path) -> str:
    try:
        return str(path.resolve())
    except OSError:
        return str(path)


def is_trusted_project_tool(path: Path, sha256: str) -> bool:
    """Return True iff ``path`` is pinned to the exact ``sha256`` digest."""
    store = _load_trust_store()
    entry = store.get(_canonical_path_key(path))
    if not isinstance(entry, dict):
        return False
    return str(entry.get("sha256") or "") == sha256


def trust_project_tool(path: Path, sha256: str, *, name: str = "") -> None:
    """Pin ``path`` to ``sha256`` in ``~/.tobi/trusted_project_tools.json``."""
    store = _load_trust_store()
    store[_canonical_path_key(path)] = {
        "sha256": sha256,
        "name": name or path.stem,
        "trusted_at": datetime.now(UTC).isoformat(),
    }
    _save_trust_store(store)


def untrust_project_tool(path: Path) -> None:
    """Remove any trust pin for ``path``."""
    store = _load_trust_store()
    key = _canonical_path_key(path)
    if key in store:
        del store[key]
        _save_trust_store(store)


def validate_project_tool_name(name: str) -> str:
    clean = str(name or "").strip()
    if not PROJECT_TOOL_NAME_RE.match(clean):
        raise ValueError(
            f"Invalid project tool name {name!r}: must match ^[A-Za-z0-9][A-Za-z0-9_-]{{0,63}}$"
        )
    return clean


def project_tools_dir(workspace_root: str | Path) -> Path:
    return Path(workspace_root) / PROJECT_TOOLS_REL_DIR


def _assert_no_symlink_components(workspace_root: Path, *parts: str) -> None:
    """Reject any symlink along ``workspace_root / parts`` before resolving."""
    cur = workspace_root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Symlink not allowed in project tools path: {cur}")


def _resolve_tool_path(workspace_root: str | Path, name: str) -> Path:
    clean = validate_project_tool_name(name)
    root = Path(workspace_root).resolve()
    _assert_no_symlink_components(root, ".tobi", "tools", f"{clean}.py")
    tools_dir = (root / PROJECT_TOOLS_REL_DIR).resolve()
    if not tools_dir.is_relative_to(root):
        raise ValueError(f"Project tools directory escapes workspace: {tools_dir}")
    target = (tools_dir / f"{clean}.py").resolve()
    if target.parent != tools_dir or not target.is_relative_to(root):
        raise ValueError(f"Project tool path escapes .tobi/tools: {name!r}")
    return target


def _parse_tool_file_ast(path: Path) -> ProjectToolSpec | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) > MAX_PROJECT_TOOL_BYTES:
        return None
    sha256 = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8")
        tree = ast.parse(text, filename=str(path))
    except (UnicodeDecodeError, SyntaxError):
        return None

    meta: dict[str, Any] = {}
    has_run = False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run":
            has_run = True
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TOOL_META":
                    try:
                        val = ast.literal_eval(node.value)
                        if isinstance(val, dict):
                            meta = val
                    except (ValueError, TypeError):
                        pass

    doc = ast.get_docstring(tree) or ""
    raw_name = str(meta.get("name") or path.stem).strip() or path.stem
    if not PROJECT_TOOL_NAME_RE.match(raw_name):
        raw_name = path.stem
    desc = str(meta.get("description") or "").strip()
    if not desc and doc:
        desc = doc.splitlines()[0].strip()
    if not desc:
        desc = f"Project tool `{raw_name}`"
    params = meta.get("parameters")
    if not isinstance(params, dict):
        params = {"type": "object", "properties": {}}

    return ProjectToolSpec(
        name=raw_name,
        path=path,
        description=desc[:400],
        parameters=params,
        sha256=sha256,
        trusted=is_trusted_project_tool(path, sha256),
        has_run_entry=has_run,
    )


def discover_project_tools(workspace_root: str | Path) -> list[ProjectToolSpec]:
    """Safely discover all ``.tobi/tools/*.py`` specs via AST without executing code."""
    root = Path(workspace_root).resolve()
    try:
        _assert_no_symlink_components(root, ".tobi", "tools")
    except ValueError:
        return []
    tdir = root / PROJECT_TOOLS_REL_DIR
    if not tdir.is_dir():
        return []
    resolved_dir = tdir.resolve()
    if not resolved_dir.is_relative_to(root):
        return []
    specs: list[ProjectToolSpec] = []
    for entry in sorted(tdir.glob("*.py")):
        if entry.is_symlink() or not entry.is_file():
            continue
        if not entry.resolve().is_relative_to(resolved_dir):
            continue
        spec = _parse_tool_file_ast(entry)
        if spec is not None and spec.has_run_entry:
            specs.append(spec)
    return specs


def get_project_tool(workspace_root: str | Path, name: str) -> ProjectToolSpec | None:
    try:
        path = _resolve_tool_path(workspace_root, name)
    except ValueError:
        return None
    if not path.is_file() or path.is_symlink():
        return None
    return _parse_tool_file_ast(path)


def save_project_tool(
    workspace_root: str | Path,
    *,
    name: str,
    description: str,
    code: str,
    parameters: dict[str, Any] | None = None,
    overwrite: bool = False,
) -> ProjectToolSpec:
    """Validate and write ``<workspace>/.tobi/tools/<name>.py``."""
    clean_name = validate_project_tool_name(name)
    clean_desc = str(description or "").strip()
    if not clean_desc:
        raise ValueError("description is required when saving a project tool")
    clean_code = str(code or "").strip()
    if not clean_code:
        raise ValueError("code is required when saving a project tool")

    target = _resolve_tool_path(workspace_root, clean_name)
    if target.exists() and not overwrite:
        raise FileExistsError(
            f"Project tool {clean_name!r} already exists at {target}. "
            "Pass overwrite=true to replace it."
        )

    # Validate syntax and presence of `run` entry point before writing.
    try:
        tree = ast.parse(clean_code, filename=str(target))
    except SyntaxError as exc:
        raise ValueError(f"Invalid Python syntax in project tool code: {exc}") from exc

    has_run = any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "run"
        for n in tree.body
    )
    if not has_run:
        raise ValueError(
            "Project tool code must define `def run(args, tobi):` or `async def run(args, tobi):`"
        )

    has_meta = any(
        isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "TOOL_META" for t in n.targets)
        for n in tree.body
    )
    if not has_meta:
        meta_obj = {
            "name": clean_name,
            "description": clean_desc[:400],
            "parameters": parameters
            if isinstance(parameters, dict)
            else {"type": "object", "properties": {}},
        }
        header = f"TOOL_META = {json.dumps(meta_obj, ensure_ascii=False, indent=2)}\n\n"
        final_code = header + clean_code + "\n"
    else:
        final_code = clean_code + "\n"

    raw = final_code.encode("utf-8")
    if len(raw) > MAX_PROJECT_TOOL_BYTES:
        raise ValueError(f"Project tool exceeds {MAX_PROJECT_TOOL_BYTES} bytes limit")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    spec = _parse_tool_file_ast(target)
    if spec is None:
        raise ValueError("Failed to parse saved project tool file")
    return spec


def delete_project_tool(workspace_root: str | Path, name: str) -> bool:
    """Delete ``<workspace>/.tobi/tools/<name>.py`` and revoke its trust pin."""
    target = _resolve_tool_path(workspace_root, name)
    if not target.exists():
        return False
    target.unlink()
    untrust_project_tool(target)
    return True


def render_project_tools_index(workspace_root: str | Path) -> str:
    """Render a compact static-prefix index of ``.tobi/tools/*.py`` for the LLM."""
    specs = discover_project_tools(workspace_root)
    if not specs:
        return ""
    lines = [
        "# Project Tools (`.tobi/tools/`)",
        "Reusable project-specific Python tools discovered in this workspace. "
        'Invoke directly with `project_tool(action="run", name="...", args={...})` '
        "(works in both normal and PTC modes) or inside `ptc_exec` via `await tobi.project_tool(name, args)`.",
    ]
    for sp in specs[:50]:
        trust_tag = "trusted" if sp.trusted else "untrusted (requires approval)"
        props = sp.parameters.get("properties") if isinstance(sp.parameters, dict) else None
        arg_keys = (
            ", ".join(str(k).replace("\n", " ")[:40] for k in list(props.keys())[:6])
            if isinstance(props, dict)
            else ""
        )
        arg_note = f" args=({arg_keys})" if arg_keys else ""
        safe_desc = (
            sp.description.replace("\r", " ")
            .replace("\n", " ")
            .replace("<", "(")
            .replace(">", ")")
            .strip()
        )
        max_desc = 200 if sp.trusted else 120
        lines.append(f"- `{sp.name}` [{trust_tag}]{arg_note}: {safe_desc[:max_desc]}")
    return "\n".join(lines)
