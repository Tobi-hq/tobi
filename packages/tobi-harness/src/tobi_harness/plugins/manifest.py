"""``tobi-plugin.toml`` loader, validator, permission diff, and API compat checks."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from .. import errors as _errors
from ..errors import INVALID_PARAMS, RpcError

PLUGIN_API_INCOMPATIBLE = getattr(_errors, "PLUGIN_API_INCOMPATIBLE", -32010)
_PLUGIN_PERMISSION_DENIED = getattr(_errors, "PLUGIN_PERMISSION_DENIED", -32012)

SUPPORTED_PLUGIN_API = "1"
PLUGIN_ID_RE = re.compile(r"^[a-z0-9-]+/[a-z0-9-]+$")
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")


class _ManifestModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class PluginMeta(_ManifestModel):
    id: str
    name: str = ""
    version: str
    description: str = ""
    license: str = "Apache-2.0"
    homepage: str | None = None
    repository: str | None = None
    tier: Literal["stable", "kernel"] = "stable"
    plugin_api: str = SUPPORTED_PLUGIN_API
    min_tobi_version: str | None = None
    tobi_core_requires: str | None = None
    python_requires: str = ">=3.11"
    dependencies: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        clean = value.strip()
        if not PLUGIN_ID_RE.match(clean):
            raise ValueError(
                f"Invalid plugin id {value!r}: expected '<publisher>/<name>' using [a-z0-9-]"
            )
        return clean

    @field_validator("version")
    @classmethod
    def _validate_version(cls, value: str) -> str:
        clean = value.strip()
        if not _SEMVER_RE.match(clean):
            raise ValueError(f"Invalid SemVer version {value!r}: expected MAJOR.MINOR.PATCH")
        return clean

    @property
    def publisher(self) -> str:
        return self.id.split("/", 1)[0]

    @property
    def short_name(self) -> str:
        return self.id.split("/", 1)[1]


class BackendCapSpec(_ManifestModel):
    entry: str
    tools: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    rpc_namespace: str | None = None


class SandboxCapSpec(_ManifestModel):
    entry: str
    backend_id: str
    kind: Literal["local_os", "local_container", "remote_cloud"] = "remote_cloud"
    fs_mode: Literal["host_shared", "proxied"] = "proxied"
    supported_policies: list[Literal["read-only", "workspace-write", "danger-full-access"]] = Field(
        default_factory=lambda: ["workspace-write"]
    )
    supports_network_isolation: bool = False
    supports_ro_git: bool = False
    supports_native_checkpoint: bool = False
    supports_suspend_resume: bool = False


CANONICAL_SLOTS: frozenset[str] = frozenset(
    {
        "workbench.left_rail",
        "workbench.right_rail",
        "workbench.side_panel",
        "workbench.header.actions",
        "workbench.overlay",
        "workbench.companion_window",
        "conversation.header",
        "conversation.composer.above",
        "conversation.composer.actions",
        "conversation.item",
        "conversation.tool_call",
        "inspector.tabs",
        "settings.sections",
        "settings.section",
        "status_bar.left",
        "status_bar.right",
    }
)

SLOT_ALIASES: dict[str, str] = {
    "left_rail_view": "workbench.left_rail",
    "side_panel": "workbench.side_panel",
    "inspector_tab": "inspector.tabs",
    "thread_item": "conversation.item",
    "status_hud": "status_bar.right",
    "settings_panel": "settings.sections",
    "settings_section": "settings.section",
    "composer_companion": "conversation.composer.above",
    "floating_widget": "workbench.overlay",
    "companion_window": "workbench.companion_window",
}

PROTECTED_CORE_SLOTS: frozenset[str] = frozenset(
    {
        "core.approval_modal",
        "core.permission_dialog",
        "core.secrets_input",
        "core.auth_prompt",
    }
)

_EXT_SLOT_RE = re.compile(r"^ext\.[a-z0-9-]+\.[a-z0-9-]+\.[a-z0-9_.-]+$")


def is_protected_core_slot(slot: str) -> bool:
    clean = (slot or "").strip().lower()
    return clean == "core" or clean.startswith("core.") or clean in PROTECTED_CORE_SLOTS


def normalize_slot_path(slot: str) -> str:
    clean = (slot or "").strip()
    if not clean:
        raise ValueError("UI slot must be a non-empty string")
    if is_protected_core_slot(clean):
        raise RpcError(
            _PLUGIN_PERMISSION_DENIED,
            f"Slot {clean!r} is a Protected Core Slot and cannot be targeted by plugins",
            {"slot": clean},
        )
    canonical = SLOT_ALIASES.get(clean, clean)
    if canonical in CANONICAL_SLOTS or _EXT_SLOT_RE.match(canonical):
        return canonical
    raise ValueError(f"Unknown UI slot: {slot!r}")


def _validate_slot_spec(value: str) -> str:
    normalize_slot_path(value)
    return value.strip()


PluginUiSlotSpec = Annotated[str, AfterValidator(_validate_slot_spec)]
SettingsGroupSpec = Literal["plugins", "appearance", "sandbox"]
SlotModeSpec = Literal["list", "keyed", "single", "chain"]


class DeclarativeViewSpec(_ManifestModel):
    id: str
    slot: PluginUiSlotSpec = "inspector_tab"
    title: str = ""
    icon: str | None = None
    default_pinned: bool = False
    settings_group: SettingsGroupSpec = "plugins"
    slot_mode: SlotModeSpec = "list"
    slot_key: str | None = None
    order: int = 100


class WebviewSlotSpec(_ManifestModel):
    id: str
    slot: PluginUiSlotSpec = "inspector_tab"
    title: str = ""
    icon: str | None = None
    assets_dir: str = "ui_dist"
    entry_html: str = "index.html"
    default_pinned: bool = False
    settings_group: SettingsGroupSpec = "plugins"
    slot_mode: SlotModeSpec = "list"
    slot_key: str | None = None
    order: int = 100


_TUI_FRONTEND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _validate_relative_exec_command(argv: list[str], *, field_name: str) -> list[str]:
    if not argv:
        return argv
    exe = argv[0].strip()
    if not exe:
        raise ValueError(f"{field_name}[0] must be a non-empty relative executable path")
    if (
        exe.startswith(("/", "\\"))
        or (len(exe) >= 2 and exe[1] == ":")
        or PurePosixPath(exe).is_absolute()
        or PureWindowsPath(exe).is_absolute()
    ):
        raise ValueError(
            f"{field_name}[0] must be a relative path inside the plugin directory, got {argv[0]!r}"
        )
    parts = [p for p in exe.replace("\\", "/").split("/") if p]
    if ".." in parts:
        raise ValueError(f"{field_name}[0] must not contain '..' path traversal, got {argv[0]!r}")
    return list(argv)


class TuiFrontendSpec(_ManifestModel):
    id: str
    name: str = ""
    description: str = ""
    runtime: Literal["python", "native"] = "python"
    modes: list[Literal["fullscreen", "inline"]] = Field(
        default_factory=lambda: ["fullscreen", "inline"]
    )
    priority: int = 50
    entry: str = ""
    command: list[str] = Field(default_factory=list)
    platform_commands: dict[str, list[str]] = Field(default_factory=dict)
    transports: list[Literal["stdio", "ws"]] = Field(default_factory=lambda: ["stdio"])

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        clean = value.strip()
        if not _TUI_FRONTEND_ID_RE.match(clean):
            raise ValueError(f"Invalid tui_frontend id {value!r}: expected ^[a-z0-9][a-z0-9_-]*$")
        return clean

    @field_validator("command")
    @classmethod
    def _validate_command(cls, value: list[str]) -> list[str]:
        return _validate_relative_exec_command(value, field_name="command")

    @field_validator("platform_commands")
    @classmethod
    def _validate_platform_commands(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        return {
            plat: _validate_relative_exec_command(argv, field_name=f"platform_commands[{plat!r}]")
            for plat, argv in value.items()
        }


class FrontendCapSpec(_ManifestModel):
    declarative_views: list[DeclarativeViewSpec] = Field(default_factory=list)
    webview_slots: list[WebviewSlotSpec] = Field(default_factory=list)
    tui_frontends: list[TuiFrontendSpec] = Field(default_factory=list)


class ThemeContributionSpec(_ManifestModel):
    id: str
    name: str = ""
    appearance: Literal["light", "dark"] = "dark"
    file: str
    description: str = ""


class TriggerContributionSpec(_ManifestModel):
    event_type: str
    title: str = ""
    description: str = ""
    payload_schema: dict[str, Any] = Field(default_factory=dict)


class SinkContributionSpec(_ManifestModel):
    sink_id: str
    title: str = ""
    description: str = ""
    config_schema: dict[str, Any] = Field(default_factory=dict)


class MentionContributionSpec(_ManifestModel):
    prefix: str
    title: str = ""
    description: str = ""
    icon: str = "alternate_email"

    @field_validator("prefix")
    @classmethod
    def _validate_prefix(cls, value: str) -> str:
        clean = value.strip().lstrip("@").lower()
        if not clean or not re.match(r"^[a-z0-9][a-z0-9_-]*$", clean):
            raise ValueError(f"Invalid mention prefix {value!r}")
        return clean


class SkillsCapSpec(_ManifestModel):
    paths: list[str] = Field(default_factory=list)


class CapabilitiesSpec(_ManifestModel):
    backend: BackendCapSpec | None = None
    sandbox: SandboxCapSpec | None = None
    frontend: FrontendCapSpec | None = None
    skills: SkillsCapSpec | None = None
    themes: list[ThemeContributionSpec] = Field(default_factory=list)
    triggers: list[TriggerContributionSpec] = Field(default_factory=list)
    sinks: list[SinkContributionSpec] = Field(default_factory=list)
    mentions: list[MentionContributionSpec] = Field(default_factory=list)


class PermissionsSpec(_ManifestModel):
    fs_read: bool = False
    fs_write: bool = False
    network_hosts: list[str] = Field(default_factory=list)
    spawn_subprocesses: bool = False
    sandbox_exec: bool = False
    rpc_read_thread: bool = False
    rpc_write_thread: bool = False
    kernel_in_process: bool = False
    theme_override: bool = False


class SettingFieldSpec(_ManifestModel):
    type: str = "string"
    title: str = ""
    description: str = ""
    default: Any = None
    enum: list[Any] | None = None
    minimum: float | None = None
    maximum: float | None = None


class SecretFieldSpec(_ManifestModel):
    title: str = ""
    description: str = ""
    required: bool = False
    env_hint: str | None = None


class PluginManifest(_ManifestModel):
    plugin: PluginMeta
    capabilities: CapabilitiesSpec = Field(default_factory=CapabilitiesSpec)
    permissions: PermissionsSpec = Field(default_factory=PermissionsSpec)
    settings: dict[str, SettingFieldSpec] = Field(default_factory=dict)
    secrets: dict[str, SecretFieldSpec] = Field(default_factory=dict)

    @property
    def plugin_id(self) -> str:
        return self.plugin.id

    @property
    def version(self) -> str:
        return self.plugin.version

    @property
    def tier(self) -> str:
        return self.plugin.tier

    @property
    def plugin_api(self) -> str:
        return self.plugin.plugin_api

    @property
    def rpc_prefix(self) -> str:
        if self.capabilities.backend and self.capabilities.backend.rpc_namespace:
            return self.capabilities.backend.rpc_namespace
        return f"ext.{self.plugin.publisher}.{self.plugin.short_name}"

    def capability_names(self) -> list[str]:
        names: list[str] = []
        if self.capabilities.backend is not None:
            names.append("backend")
        if self.capabilities.sandbox is not None:
            names.append("sandbox")
        if self.capabilities.frontend is not None:
            names.append("frontend")
        if self.capabilities.skills is not None:
            names.append("skills")
        if self.capabilities.themes:
            names.append("themes")
        if self.capabilities.triggers:
            names.append("triggers")
        if self.capabilities.sinks:
            names.append("sinks")
        if self.capabilities.mentions:
            names.append("mentions")
        return names


def parse_manifest(data: dict[str, Any]) -> PluginManifest:
    """Validate a raw manifest mapping into a :class:`PluginManifest`."""
    try:
        return PluginManifest.model_validate(data)
    except RpcError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RpcError(INVALID_PARAMS, f"Invalid tobi-plugin.toml manifest: {exc}") from None


def load_manifest(path: str | Path) -> PluginManifest:
    """Load and validate ``tobi-plugin.toml`` from a file or plugin directory."""
    target = Path(path)
    if target.is_dir():
        target = target / "tobi-plugin.toml"
    if not target.is_file():
        raise RpcError(INVALID_PARAMS, f"Manifest not found: {target}")
    try:
        raw = tomllib.loads(target.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RpcError(INVALID_PARAMS, f"Failed to parse {target}: {exc}") from None
    return parse_manifest(raw)


def _parse_ver_tuple(ver: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(ver.strip())
    if not m:
        raise ValueError(f"Invalid version {ver!r}")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _satisfies_specifier(version_str: str, spec_expr: str) -> bool:
    cur = _parse_ver_tuple(version_str)
    for part in [p.strip() for p in spec_expr.split(",") if p.strip()]:
        m = re.match(r"^(>=|<=|!=|==|>|<)\s*(.+)$", part)
        if not m:
            continue
        op, rhs_raw = m.group(1), m.group(2)
        rhs = _parse_ver_tuple(rhs_raw)
        ok = {
            ">=": cur >= rhs,
            "<=": cur <= rhs,
            ">": cur > rhs,
            "<": cur < rhs,
            "==": cur == rhs,
            "!=": cur != rhs,
        }[op]
        if not ok:
            return False
    return True


def check_plugin_api_compatibility(
    manifest: PluginManifest,
    *,
    supported_api: str = SUPPORTED_PLUGIN_API,
    tobi_core_version: str = "0.1.0",
    tobi_version: str | None = None,
) -> None:
    """Verify ``plugin_api`` (Stable Tier) or ``tobi_core_requires`` (Kernel Tier)."""
    if manifest.plugin.tier == "stable":
        if manifest.plugin.plugin_api != supported_api:
            raise RpcError(
                PLUGIN_API_INCOMPATIBLE,
                f"Plugin {manifest.plugin_id!r} requires plugin_api={manifest.plugin.plugin_api!r}, "
                f"but server supports {supported_api!r}",
                {
                    "plugin_id": manifest.plugin_id,
                    "required_plugin_api": manifest.plugin.plugin_api,
                    "supported_plugin_api": supported_api,
                },
            )
    elif manifest.plugin.tier == "kernel" and manifest.plugin.tobi_core_requires:
        try:
            ok = _satisfies_specifier(tobi_core_version, manifest.plugin.tobi_core_requires)
        except ValueError:
            ok = False
        if not ok:
            raise RpcError(
                PLUGIN_API_INCOMPATIBLE,
                f"Kernel plugin {manifest.plugin_id!r} requires tobi-core {manifest.plugin.tobi_core_requires}, "
                f"installed {tobi_core_version}",
                {
                    "plugin_id": manifest.plugin_id,
                    "tobi_core_requires": manifest.plugin.tobi_core_requires,
                    "tobi_core_version": tobi_core_version,
                },
            )

    if tobi_version and manifest.plugin.min_tobi_version:
        try:
            if _parse_ver_tuple(tobi_version) < _parse_ver_tuple(manifest.plugin.min_tobi_version):
                raise RpcError(
                    PLUGIN_API_INCOMPATIBLE,
                    f"Plugin {manifest.plugin_id!r} requires Tobi >= {manifest.plugin.min_tobi_version}",
                    {
                        "plugin_id": manifest.plugin_id,
                        "min_tobi_version": manifest.plugin.min_tobi_version,
                        "tobi_version": tobi_version,
                    },
                )
        except ValueError:
            pass


@dataclass
class PermissionDiff:
    added: dict[str, Any] = field(default_factory=dict)
    removed: dict[str, Any] = field(default_factory=dict)
    unchanged: dict[str, Any] = field(default_factory=dict)
    has_escalation: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": dict(self.added),
            "removed": dict(self.removed),
            "unchanged": dict(self.unchanged),
            "has_escalation": self.has_escalation,
        }


def _normalize_perms(perms: PermissionsSpec | dict[str, Any] | None) -> dict[str, Any]:
    if perms is None:
        return PermissionsSpec().model_dump()
    if isinstance(perms, PermissionsSpec):
        return perms.model_dump()
    return PermissionsSpec.model_validate(perms).model_dump()


def diff_permissions(
    old_perms: PermissionsSpec | dict[str, Any] | None,
    new_perms: PermissionsSpec | dict[str, Any],
) -> PermissionDiff:
    """Compute added, removed, and unchanged permissions between two versions."""
    old_d = _normalize_perms(old_perms)
    new_d = _normalize_perms(new_perms)
    added: dict[str, Any] = {}
    removed: dict[str, Any] = {}
    unchanged: dict[str, Any] = {}
    escalation = False

    for key, new_val in new_d.items():
        old_val = old_d.get(key)
        if isinstance(new_val, bool):
            old_b = bool(old_val)
            if new_val and not old_b:
                added[key] = True
                escalation = True
            elif old_b and not new_val:
                removed[key] = True
            elif new_val and old_b:
                unchanged[key] = True
        elif isinstance(new_val, list):
            old_set = {str(x) for x in (old_val or [])}
            new_set = {str(x) for x in new_val}
            add_items = sorted(new_set - old_set)
            rem_items = sorted(old_set - new_set)
            same_items = sorted(old_set & new_set)
            if add_items:
                added[key] = add_items
                escalation = True
            if rem_items:
                removed[key] = rem_items
            if same_items:
                unchanged[key] = same_items

    return PermissionDiff(
        added=added,
        removed=removed,
        unchanged=unchanged,
        has_escalation=escalation,
    )


def default_settings_for_manifest(manifest: PluginManifest) -> dict[str, Any]:
    return {
        key: spec.default for key, spec in manifest.settings.items() if spec.default is not None
    }


def validate_settings_values(manifest: PluginManifest, values: dict[str, Any]) -> dict[str, Any]:
    """Validate user-provided settings against ``[settings.*]`` declarations."""
    if not isinstance(values, dict):
        raise RpcError(INVALID_PARAMS, "settings must be a JSON object")

    result = default_settings_for_manifest(manifest)
    for key, val in values.items():
        if key not in manifest.settings:
            raise RpcError(
                INVALID_PARAMS,
                f"Unknown setting {key!r} for plugin {manifest.plugin_id!r}",
            )
        spec = manifest.settings[key]
        expected = spec.type
        if expected == "string" and not isinstance(val, str):
            raise RpcError(INVALID_PARAMS, f"Setting {key!r} must be a string")
        if expected == "boolean" and not isinstance(val, bool):
            raise RpcError(INVALID_PARAMS, f"Setting {key!r} must be a boolean")
        if expected == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
            raise RpcError(INVALID_PARAMS, f"Setting {key!r} must be an integer")
        if expected == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
            raise RpcError(INVALID_PARAMS, f"Setting {key!r} must be a number")
        if spec.enum is not None and val not in spec.enum:
            raise RpcError(
                INVALID_PARAMS,
                f"Setting {key!r} must be one of {spec.enum!r}",
            )
        if spec.minimum is not None and isinstance(val, (int, float)) and val < spec.minimum:
            raise RpcError(
                INVALID_PARAMS,
                f"Setting {key!r} must be >= {spec.minimum}",
            )
        if spec.maximum is not None and isinstance(val, (int, float)) and val > spec.maximum:
            raise RpcError(
                INVALID_PARAMS,
                f"Setting {key!r} must be <= {spec.maximum}",
            )
        result[key] = val
    return result


__all__ = [
    "SUPPORTED_PLUGIN_API",
    "PLUGIN_ID_RE",
    "PluginMeta",
    "BackendCapSpec",
    "SandboxCapSpec",
    "DeclarativeViewSpec",
    "WebviewSlotSpec",
    "TuiFrontendSpec",
    "CANONICAL_SLOTS",
    "SLOT_ALIASES",
    "PROTECTED_CORE_SLOTS",
    "is_protected_core_slot",
    "normalize_slot_path",
    "FrontendCapSpec",
    "ThemeContributionSpec",
    "TriggerContributionSpec",
    "SinkContributionSpec",
    "MentionContributionSpec",
    "PluginUiSlotSpec",
    "SettingsGroupSpec",
    "SlotModeSpec",
    "SkillsCapSpec",
    "CapabilitiesSpec",
    "PermissionsSpec",
    "SettingFieldSpec",
    "SecretFieldSpec",
    "PluginManifest",
    "PermissionDiff",
    "parse_manifest",
    "load_manifest",
    "check_plugin_api_compatibility",
    "diff_permissions",
    "default_settings_for_manifest",
    "validate_settings_values",
]
