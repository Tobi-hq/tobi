"""Pydantic v2 schema and TOML loader for ``tobi-plugin.toml`` manifests."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from pydantic import Field, field_validator

from .models import (
    PLUGIN_API_VERSION,
    PluginTier,
    PluginUiSlot,
    SandboxFsMode,
    SandboxKind,
    SandboxPolicy,
    SdkModel,
    SettingsGroup,
    SlotMode,
    ThemeAppearance,
)
from .provider import ProviderAuthMode, ProviderMode

PLUGIN_ID_RE = re.compile(r"^[a-z0-9-]+/[a-z0-9-]+$")


class PluginIdentity(SdkModel):
    id: str
    name: str = ""
    version: str
    description: str = ""
    license: str = "Apache-2.0"
    homepage: str | None = None
    repository: str | None = None
    tier: PluginTier = "stable"
    plugin_api: str = PLUGIN_API_VERSION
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

    @property
    def publisher(self) -> str:
        return self.id.split("/", 1)[0]

    @property
    def short_name(self) -> str:
        return self.id.split("/", 1)[1]


class BackendCapability(SdkModel):
    entry: str
    tools: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    rpc_namespace: str | None = None


class SandboxCapability(SdkModel):
    entry: str
    backend_id: str
    kind: SandboxKind = "remote_cloud"
    fs_mode: SandboxFsMode = "proxied"
    supported_policies: list[SandboxPolicy] = Field(default_factory=lambda: ["workspace-write"])
    supports_network_isolation: bool = False
    supports_ro_git: bool = False
    supports_native_checkpoint: bool = False
    supports_suspend_resume: bool = False
    supports_port_forward: bool = False
    supports_file_sync: bool = False


class DeclarativeViewDecl(SdkModel):
    id: str
    slot: PluginUiSlot = "inspector_tab"
    title: str = ""
    icon: str | None = None
    default_pinned: bool = False
    settings_group: SettingsGroup = "plugins"
    slot_mode: SlotMode = "list"
    slot_key: str | None = None
    order: int = 100


class WebviewSlotDecl(SdkModel):
    id: str
    slot: PluginUiSlot = "inspector_tab"
    title: str = ""
    icon: str | None = None
    assets_dir: str = "ui_dist"
    entry_html: str = "index.html"
    default_pinned: bool = False
    settings_group: SettingsGroup = "plugins"
    slot_mode: SlotMode = "list"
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


class TuiFrontendDecl(SdkModel):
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


PluginShortcutScope = Literal["global", "thread", "webview"]


class KeybindingDecl(SdkModel):
    """Additive ``plugin_api = "1"`` declaration for a controlled plugin shortcut.

    Core desktop keybindings always take priority; conflicting accelerators are
    rejected at registration time (`reason: "conflict"`), and users may rebind or
    disable registered shortcuts from Settings -> Keybindings.
    """

    id: str
    accelerator: str
    label: str = ""
    scope: PluginShortcutScope = "global"


class FrontendCapability(SdkModel):
    declarative_views: list[DeclarativeViewDecl] = Field(default_factory=list)
    webview_slots: list[WebviewSlotDecl] = Field(default_factory=list)
    tui_frontends: list[TuiFrontendDecl] = Field(default_factory=list)
    keybindings: list[KeybindingDecl] = Field(default_factory=list)


class ThemeContribution(SdkModel):
    id: str
    name: str = ""
    appearance: ThemeAppearance = "dark"
    file: str
    description: str = ""


class TriggerContribution(SdkModel):
    event_type: str
    title: str = ""
    description: str = ""
    payload_schema: dict[str, Any] = Field(default_factory=dict)


class SinkContribution(SdkModel):
    sink_id: str
    title: str = ""
    description: str = ""
    config_schema: dict[str, Any] = Field(default_factory=dict)


class MentionContribution(SdkModel):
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


class SkillsCapability(SdkModel):
    paths: list[str] = Field(default_factory=list)


_PROVIDER_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class ProviderContribution(SdkModel):
    entry: str
    provider_id: str = ""
    label: str = ""
    mode: ProviderMode = "native_adapter"
    protocol: str = "openai_responses"
    protocol_id: str | None = None
    protocol_label: str = ""
    register_wire_format: bool = False
    billing_mode: Literal["subscription", "pay_as_you_go", "self_hosted"] = "pay_as_you_go"
    profile: Literal["frontier-cloud", "midtier-fast", "local-vllm"] = "frontier-cloud"
    auth_modes: list[ProviderAuthMode] = Field(default_factory=lambda: ["oauth_pkce"])
    default_model: str = ""
    default_api_base: str = ""
    requires_api_key: bool = True
    docs_url: str = ""
    supports_model_discovery: bool = True
    supports_custom_transport: bool = False

    @field_validator("provider_id")
    @classmethod
    def _validate_provider_id(cls, value: str) -> str:
        clean = value.strip().lower()
        if clean and not _PROVIDER_SLUG_RE.match(clean):
            raise ValueError(f"Invalid provider_id {value!r}: expected ^[a-z0-9][a-z0-9_-]*$")
        return clean

    @field_validator("protocol_id")
    @classmethod
    def _validate_protocol_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip().lower()
        if not clean:
            return None
        if not _PROVIDER_SLUG_RE.match(clean):
            raise ValueError(f"Invalid protocol_id {value!r}: expected ^[a-z0-9][a-z0-9_-]*$")
        return clean

    def model_post_init(self, __context: Any) -> None:
        if not self.provider_id and not self.protocol_id:
            raise ValueError("Provider contribution must declare provider_id or protocol_id")
        if self.mode == "custom_transport" and self.register_wire_format and not self.protocol_id:
            raise ValueError(
                "register_wire_format=True requires protocol_id on custom_transport provider"
            )


class CapabilitiesSection(SdkModel):
    backend: BackendCapability | None = None
    sandbox: SandboxCapability | None = None
    frontend: FrontendCapability | None = None
    skills: SkillsCapability | None = None
    themes: list[ThemeContribution] = Field(default_factory=list)
    triggers: list[TriggerContribution] = Field(default_factory=list)
    sinks: list[SinkContribution] = Field(default_factory=list)
    mentions: list[MentionContribution] = Field(default_factory=list)
    providers: list[ProviderContribution] = Field(default_factory=list)


class PermissionsSection(SdkModel):
    fs_read: bool = False
    fs_write: bool = False
    network_hosts: list[str] = Field(default_factory=list)
    spawn_subprocesses: bool = False
    sandbox_exec: bool = False
    rpc_read_thread: bool = False
    rpc_write_thread: bool = False
    kernel_in_process: bool = False
    theme_override: bool = False
    provider_register: bool = False


class SettingSchema(SdkModel):
    type: str = "string"
    title: str = ""
    description: str = ""
    default: Any = None
    enum: list[Any] | None = None
    minimum: float | None = None
    maximum: float | None = None


class SecretDecl(SdkModel):
    title: str = ""
    description: str = ""
    required: bool = False
    env_hint: str | None = None


class PluginManifest(SdkModel):
    """Canonical representation of ``tobi-plugin.toml``."""

    plugin: PluginIdentity
    capabilities: CapabilitiesSection = Field(default_factory=CapabilitiesSection)
    permissions: PermissionsSection = Field(default_factory=PermissionsSection)
    settings: dict[str, SettingSchema] = Field(default_factory=dict)
    secrets: dict[str, SecretDecl] = Field(default_factory=dict)

    @property
    def plugin_id(self) -> str:
        return self.plugin.id

    @property
    def rpc_prefix(self) -> str:
        if self.capabilities.backend and self.capabilities.backend.rpc_namespace:
            return self.capabilities.backend.rpc_namespace
        pub, name = self.plugin.id.split("/", 1)
        return f"ext.{pub}.{name}"


def parse_manifest_dict(data: dict[str, Any]) -> PluginManifest:
    return PluginManifest.model_validate(data)


def load_manifest_file(path: str | Path) -> PluginManifest:
    target = Path(path)
    if target.is_dir():
        target = target / "tobi-plugin.toml"
    raw = tomllib.loads(target.read_text(encoding="utf-8"))
    return PluginManifest.model_validate(raw)


__all__ = [
    "PLUGIN_ID_RE",
    "PluginIdentity",
    "BackendCapability",
    "SandboxCapability",
    "DeclarativeViewDecl",
    "WebviewSlotDecl",
    "TuiFrontendDecl",
    "FrontendCapability",
    "ThemeContribution",
    "TriggerContribution",
    "SinkContribution",
    "MentionContribution",
    "ProviderContribution",
    "SkillsCapability",
    "CapabilitiesSection",
    "PermissionsSection",
    "SettingSchema",
    "SecretDecl",
    "PluginManifest",
    "parse_manifest_dict",
    "load_manifest_file",
]
