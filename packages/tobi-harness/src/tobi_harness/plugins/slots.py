"""Hierarchical UI Slot Tree registry, normalization, and conflict resolution.

Implements:
  * Canonical dotted slot paths (``workbench.*``, ``conversation.*``,
    ``inspector.tabs``, ``settings.sections``, ``settings.section``,
    ``status_bar.*``, and plugin-owned ``ext.<pub>.<name>.*``) alongside
    short-alias normalization (:func:`normalize_slot_path`).
  * Protected Core Slot enforcement (``core.*`` rejected with
    ``-32012 PLUGIN_PERMISSION_DENIED``).
  * Four safe composition modes: ``list``, ``keyed``, ``single``, ``chain``.
  * Deterministic conflict resolution for ``single`` and ``(keyed, slot_key)``
    entries with structured ``conflicts`` diagnostics.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal

from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError
from .manifest import (
    CANONICAL_SLOTS,
    PROTECTED_CORE_SLOTS,
    SLOT_ALIASES,
    PluginManifest,
    is_protected_core_slot,
    normalize_slot_path,
)

PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

SlotMode = Literal["list", "keyed", "single", "chain"]
SlotEntryKind = Literal["declarative", "webview"]


@dataclass
class SlotEntry:
    """Normalized declarative or sandboxed-webview UI contribution bound to a slot."""

    plugin_id: str
    view_id: str
    canonical_slot: str
    raw_slot: str
    slot_mode: SlotMode = "list"
    slot_key: str | None = None
    order: int = 100
    kind: SlotEntryKind = "declarative"
    title: str = ""
    icon: str | None = None
    default_pinned: bool = False
    settings_group: str = "plugins"
    has_action_handler: bool = False
    entry_html: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _check_ext_slot_ownership(plugin_id: str, canonical_slot: str) -> None:
    if not canonical_slot.startswith("ext."):
        return
    if "/" not in plugin_id:
        raise RpcError(
            PLUGIN_PERMISSION_DENIED,
            f"Plugin {plugin_id!r} cannot own extension slot {canonical_slot!r}",
            {"plugin_id": plugin_id, "slot": canonical_slot},
        )
    pub, name = plugin_id.split("/", 1)
    expected_prefix = f"ext.{pub}.{name}."
    if not canonical_slot.startswith(expected_prefix):
        raise RpcError(
            PLUGIN_PERMISSION_DENIED,
            f"Plugin {plugin_id!r} cannot register slot {canonical_slot!r} outside {expected_prefix}*",
            {"plugin_id": plugin_id, "slot": canonical_slot},
        )


def _validate_slot_and_mode(
    plugin_id: str,
    raw_slot: str,
    slot_mode: str,
    slot_key: str | None,
) -> tuple[str, SlotMode]:
    if is_protected_core_slot(raw_slot):
        raise RpcError(
            PLUGIN_PERMISSION_DENIED,
            f"Slot {raw_slot!r} is a Protected Core Slot and cannot be targeted by plugins",
            {"plugin_id": plugin_id, "slot": raw_slot},
        )
    try:
        canonical = normalize_slot_path(raw_slot)
    except ValueError as exc:
        raise RpcError(INVALID_PARAMS, str(exc), {"slot": raw_slot}) from None
    _check_ext_slot_ownership(plugin_id, canonical)

    if slot_mode not in ("list", "keyed", "single", "chain"):
        raise RpcError(
            INVALID_PARAMS,
            f"Invalid slot_mode {slot_mode!r}; expected 'list', 'keyed', 'single', or 'chain'",
        )
    if slot_mode == "keyed" and not (slot_key and slot_key.strip()):
        raise RpcError(
            INVALID_PARAMS,
            "slot_mode='keyed' requires a non-empty slot_key",
            {"plugin_id": plugin_id, "slot": raw_slot},
        )
    return canonical, slot_mode  # type: ignore[return-value]


class SlotRegistry:
    """Authoritative server-side UI slot registry with conflict diagnostics."""

    def __init__(self, *, winner_overrides: Mapping[str, str] | None = None) -> None:
        self._entries: list[SlotEntry] = []
        self._winner_overrides: dict[str, str] = dict(winner_overrides or {})

    def set_winner_overrides(self, overrides: Mapping[str, str]) -> None:
        self._winner_overrides = dict(overrides)

    def clear(self) -> None:
        self._entries.clear()

    def unregister_plugin(self, plugin_id: str) -> None:
        self._entries = [e for e in self._entries if e.plugin_id != plugin_id]

    def register_entry(
        self,
        *,
        plugin_id: str,
        view_id: str,
        slot: str,
        slot_mode: SlotMode = "list",
        slot_key: str | None = None,
        order: int = 100,
        kind: SlotEntryKind = "declarative",
        title: str = "",
        icon: str | None = None,
        default_pinned: bool = False,
        settings_group: str = "plugins",
        has_action_handler: bool = False,
        entry_html: str | None = None,
    ) -> SlotEntry:
        canonical, mode = _validate_slot_and_mode(plugin_id, slot, slot_mode, slot_key)
        entry = SlotEntry(
            plugin_id=plugin_id,
            view_id=view_id,
            canonical_slot=canonical,
            raw_slot=slot.strip(),
            slot_mode=mode,
            slot_key=slot_key.strip() if isinstance(slot_key, str) and slot_key.strip() else None,
            order=int(order),
            kind=kind,
            title=title or view_id,
            icon=icon,
            default_pinned=bool(default_pinned),
            settings_group=settings_group or "plugins",
            has_action_handler=bool(has_action_handler),
            entry_html=entry_html,
        )
        # Replace any duplicate (plugin_id, view_id) deterministically.
        self._entries = [
            e
            for e in self._entries
            if not (e.plugin_id == entry.plugin_id and e.view_id == entry.view_id)
        ]
        self._entries.append(entry)
        return entry

    def register_plugin_manifest(self, manifest: PluginManifest) -> list[SlotEntry]:
        """Register all ``declarative_views`` and ``webview_slots`` from ``manifest``."""
        self.unregister_plugin(manifest.plugin_id)
        frontend = manifest.capabilities.frontend
        if frontend is None:
            return []
        registered: list[SlotEntry] = []
        for dv in frontend.declarative_views:
            registered.append(
                self.register_entry(
                    plugin_id=manifest.plugin_id,
                    view_id=dv.id,
                    slot=dv.slot,
                    slot_mode=dv.slot_mode,
                    slot_key=dv.slot_key,
                    order=dv.order,
                    kind="declarative",
                    title=dv.title or dv.id,
                    icon=dv.icon,
                    default_pinned=dv.default_pinned,
                    settings_group=dv.settings_group,
                )
            )
        for wv in frontend.webview_slots:
            registered.append(
                self.register_entry(
                    plugin_id=manifest.plugin_id,
                    view_id=wv.id,
                    slot=wv.slot,
                    slot_mode=wv.slot_mode,
                    slot_key=wv.slot_key,
                    order=wv.order,
                    kind="webview",
                    title=wv.title or wv.id,
                    icon=wv.icon,
                    default_pinned=wv.default_pinned,
                    settings_group=wv.settings_group,
                    entry_html=wv.entry_html,
                )
            )
        return registered

    def sync_from_plugins(
        self,
        installed_entries: Iterable[PluginManifest | Mapping[str, Any]] = (),
        *,
        supervisor_views: Iterable[Mapping[str, Any]] = (),
    ) -> None:
        """Rebuild registry from enabled plugin manifests and runtime SDK views."""
        self.clear()
        for item in installed_entries:
            if isinstance(item, PluginManifest):
                self.register_plugin_manifest(item)
            elif isinstance(item, Mapping):
                if item.get("enabled", True) is False:
                    continue
                manifest = item.get("manifest")
                if isinstance(manifest, PluginManifest):
                    self.register_plugin_manifest(manifest)

        existing = {(e.plugin_id, e.view_id): e for e in self._entries}
        for view in supervisor_views:
            pid = str(view.get("plugin_id", ""))
            vid = str(view.get("view_id") or view.get("id") or "")
            if not pid or not vid:
                continue
            if (pid, vid) in existing:
                # Enrich action handler flag from runtime SDK introspection.
                if view.get("has_action_handler"):
                    existing[(pid, vid)].has_action_handler = True
                continue
            self.register_entry(
                plugin_id=pid,
                view_id=vid,
                slot=str(view.get("slot", "inspector_tab")),
                slot_mode=str(view.get("slot_mode", "list")),  # type: ignore[arg-type]
                slot_key=view.get("slot_key"),
                order=int(view.get("order", 100)),
                kind="declarative",
                title=str(view.get("title") or vid),
                icon=view.get("icon"),
                default_pinned=bool(view.get("default_pinned", False)),
                settings_group=str(view.get("settings_group", "plugins")),
                has_action_handler=bool(view.get("has_action_handler", False)),
            )

    def _resolve_active_and_conflicts(
        self, entries: list[SlotEntry]
    ) -> tuple[list[SlotEntry], list[dict[str, Any]]]:
        """Resolve ``single`` and ``(keyed, slot_key)`` conflicts deterministically."""
        single_buckets: dict[str, list[SlotEntry]] = {}
        keyed_buckets: dict[tuple[str, str], list[SlotEntry]] = {}
        passthrough: list[SlotEntry] = []

        for e in entries:
            if e.slot_mode == "single":
                single_buckets.setdefault(e.canonical_slot, []).append(e)
            elif e.slot_mode == "keyed" and e.slot_key:
                keyed_buckets.setdefault((e.canonical_slot, e.slot_key), []).append(e)
            else:
                passthrough.append(e)

        active: list[SlotEntry] = list(passthrough)
        conflicts: list[dict[str, Any]] = []

        def _pick_winner(
            bucket: list[SlotEntry], override_key: str, *, mode: str, slot_key: str | None
        ) -> None:
            if len(bucket) == 1:
                active.append(bucket[0])
                return
            preferred = self._winner_overrides.get(override_key)
            winner = bucket[0]
            if preferred:
                for cand in bucket:
                    if (
                        f"{cand.plugin_id}:{cand.view_id}" == preferred
                        or cand.plugin_id == preferred
                    ):
                        winner = cand
                        break
            suppressed = [c for c in bucket if c is not winner]
            active.append(winner)
            conflicts.append(
                {
                    "slot": winner.canonical_slot,
                    "slot_mode": mode,
                    "slot_key": slot_key,
                    "winner": {"plugin_id": winner.plugin_id, "view_id": winner.view_id},
                    "suppressed": [
                        {"plugin_id": s.plugin_id, "view_id": s.view_id} for s in suppressed
                    ],
                    "reason": (
                        f"Multiple plugins registered {mode} slot "
                        f"{winner.canonical_slot!r}" + (f" (key={slot_key!r})" if slot_key else "")
                    ),
                }
            )

        for slot_name, bucket in single_buckets.items():
            _pick_winner(bucket, slot_name, mode="single", slot_key=None)

        for (slot_name, skey), bucket in keyed_buckets.items():
            _pick_winner(bucket, f"{slot_name}:{skey}", mode="keyed", slot_key=skey)

        active.sort(key=lambda e: (e.canonical_slot, e.order, e.plugin_id, e.view_id))
        return active, conflicts

    def list_entries(
        self,
        *,
        slot: str | None = None,
        slot_key: str | None = None,
        include_suppressed: bool = False,
    ) -> dict[str, Any]:
        """Return resolved slot entries and any ``single``/``keyed`` conflict diagnostics."""
        canonical_filter: str | None = None
        if slot is not None and slot.strip():
            if is_protected_core_slot(slot):
                raise RpcError(
                    PLUGIN_PERMISSION_DENIED,
                    f"Slot {slot!r} is a Protected Core Slot",
                    {"slot": slot},
                )
            try:
                canonical_filter = normalize_slot_path(slot)
            except ValueError as exc:
                raise RpcError(INVALID_PARAMS, str(exc), {"slot": slot}) from None

        filtered = [
            e
            for e in self._entries
            if (canonical_filter is None or e.canonical_slot == canonical_filter)
            and (slot_key is None or e.slot_key == slot_key)
        ]
        active, conflicts = self._resolve_active_and_conflicts(filtered)
        result_entries = (
            sorted(filtered, key=lambda e: (e.canonical_slot, e.order, e.plugin_id, e.view_id))
            if include_suppressed
            else active
        )
        return {
            "entries": [e.to_dict() for e in result_entries],
            "conflicts": conflicts,
        }


__all__ = [
    "CANONICAL_SLOTS",
    "SLOT_ALIASES",
    "PROTECTED_CORE_SLOTS",
    "SlotMode",
    "SlotEntryKind",
    "SlotEntry",
    "SlotRegistry",
    "is_protected_core_slot",
    "normalize_slot_path",
]
