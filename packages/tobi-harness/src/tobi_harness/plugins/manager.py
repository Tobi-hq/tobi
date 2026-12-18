"""Runtime plugin discovery & LIFO hot-reload manager.

Discovers both packaged Python entry points (``tobi.plugins``) and file-based
plugins under ``~/.tobi/plugins/`` (or a caller-provided directory). Every plugin
executes inside its own :class:`PluginScope` backed by an ``AsyncExitStack`` so
``reload_all()`` can tear down old hooks, providers, and async resources in
LIFO order before re-importing and re-applying updated modules.

Frozen Toolset per Thread (AGENTS.md #2) is strictly preserved: reloading
plugins updates global hooks and future ``thread.create`` toolsets without
mutating active threads.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.metadata
import importlib.util
import sys
from pathlib import Path
from typing import Any

from ..hooks import HookRegistry
from ..paths import plugins_dir
from .scope import PluginScope, apply_plugin


class PluginManager:
    """Manages loading, unloading, and hot-reloading native Python plugins."""

    def __init__(self, hook_registry: HookRegistry | None = None) -> None:
        self.hook_registry = hook_registry
        self.scopes: list[PluginScope] = []
        self.initialized: bool = False
        self._generation: int = 0
        self._reload_lock: asyncio.Lock = asyncio.Lock()

    async def aclose_all(self) -> None:
        """Close all active plugin scopes in reverse (LIFO) order."""
        for scope in reversed(self.scopes):
            try:
                await scope.aclose()
            except Exception:  # noqa: BLE001
                pass
        self.scopes.clear()

    def _discover_file_plugins(self, directory: Path) -> list[tuple[str, Path]]:
        if not directory.exists() or not directory.is_dir():
            return []
        found: list[tuple[str, Path]] = []
        for entry in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith("_") or entry.name.startswith("."):
                continue
            if entry.is_file() and entry.suffix == ".py":
                found.append((entry.stem, entry))
            elif entry.is_dir() and (entry / "__init__.py").is_file():
                found.append((entry.name, entry / "__init__.py"))
        return found

    def _load_file_module(self, name: str, path: Path) -> Any:
        importlib.invalidate_caches()
        mod_name = f"tobi_user_plugin_{name}"
        sys.modules.pop(mod_name, None)
        spec = importlib.util.spec_from_file_location(mod_name, str(path))
        if spec is None or spec.loader is None:
            raise ImportError(f"Unable to load plugin spec from {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise
        return mod

    def _discover_entry_points(
        self, *, reload_modules: bool
    ) -> tuple[list[tuple[str, Any]], list[dict[str, str]]]:
        loaded: list[tuple[str, Any]] = []
        errors: list[dict[str, str]] = []
        eps = importlib.metadata.entry_points(group="tobi.plugins")
        for ep in sorted(eps, key=lambda e: e.name.lower()):
            try:
                obj = ep.load()
                if reload_modules:
                    importlib.invalidate_caches()
                    mod_name = (
                        obj.__name__
                        if hasattr(obj, "__file__")
                        else getattr(obj, "__module__", None)
                    )
                    if isinstance(mod_name, str) and mod_name in sys.modules:
                        reloaded_mod = importlib.reload(sys.modules[mod_name])
                        attr = getattr(ep, "attr", None)
                        obj = getattr(reloaded_mod, attr) if attr else reloaded_mod
                loaded.append((ep.name, obj))
            except Exception as exc:  # noqa: BLE001
                errors.append({"plugin": ep.name, "error": str(exc)})
        return loaded, errors

    def _bridge_scope_hooks(self, scope: PluginScope) -> None:
        if self.hook_registry is None:
            return
        for event, fns in list(scope.hooks.items()):
            for fn in list(fns):
                self.hook_registry.add(event, fn)

                def _remove(ev: str = event, cb: Any = fn) -> None:
                    if self.hook_registry is not None:
                        self.hook_registry.remove(ev, cb)

                scope._push_sync(_remove, f"registry_hook:{event}")

    async def load_all(
        self,
        *,
        reload_modules: bool = False,
        extra_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Tear down existing plugin scopes and load/reload all plugins."""
        async with self._reload_lock:
            await self.aclose_all()
            self._generation += 1
            errors: list[dict[str, str]] = []
            candidates: list[tuple[str, Any]] = []

            ep_plugins, ep_errors = self._discover_entry_points(reload_modules=reload_modules)
            candidates.extend(ep_plugins)
            errors.extend(ep_errors)

            dirs: list[Path] = [plugins_dir()]
            if extra_dir:
                p_extra = Path(extra_dir)
                if p_extra not in dirs:
                    dirs.append(p_extra)

            seen_names = {name for name, _ in candidates}
            for d in dirs:
                for name, path in self._discover_file_plugins(d):
                    if name in seen_names:
                        continue
                    try:
                        mod = self._load_file_module(name, path)
                        candidates.append((name, mod))
                        seen_names.add(name)
                    except Exception as exc:  # noqa: BLE001
                        errors.append({"plugin": name, "error": str(exc)})

            for name, mod in candidates:
                scope = PluginScope(plugin_name=name)
                try:
                    await apply_plugin(mod, scope)
                    self._bridge_scope_hooks(scope)
                    self.scopes.append(scope)
                except Exception as exc:  # noqa: BLE001
                    await scope.aclose()
                    errors.append({"plugin": name, "error": str(exc)})

            self.initialized = True
            return {
                "plugins": [s.health() for s in self.scopes],
                "count": len(self.scopes),
                "errors": errors,
                "generation": self._generation,
                "requires_new_thread": True,
            }

    async def reload_all(self, *, extra_dir: str | Path | None = None) -> dict[str, Any]:
        """Hot-reload all plugins by closing old scopes LIFO and re-applying."""
        return await self.load_all(reload_modules=True, extra_dir=extra_dir)


__all__ = ["PluginManager"]
