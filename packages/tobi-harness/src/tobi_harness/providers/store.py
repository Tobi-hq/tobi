"""Persistent multi-provider configuration and OS-backed credentials store.

Stores non-secret provider metadata in ``~/.tobi/config.toml`` (plus optional
workspace overrides in ``<workspace>/.tobi/config.toml``) via stdlib ``tomllib``
and stores API keys separately using the strongest zero-dependency OS secret
storage backend available:

* **Windows**: DPAPI (``CryptProtectData`` / ``CryptUnprotectData`` via ``ctypes``)
  encrypted envelope in ``~/.tobi/credentials.json`` (no raw plaintext keys on disk).
* **macOS**: Keychain (``/usr/bin/security`` via ``tobi_harness.sandbox.subproc``)
  with a secret-free index manifest in ``~/.tobi/credentials.json``.
* **Linux**: Secret Service (``secret-tool`` via ``tobi_harness.sandbox.subproc``)
  when a D-Bus keyring daemon is available.
* **Fallback**: ``0o600`` ``~/.tobi/credentials.json`` (headless/CI safe).

Legacy plaintext ``credentials.json`` files are read transparently and migrated
on write (or via :func:`migrate_credentials`). Zero external dependencies are
required so ``tobi`` works even in zero-install ``PYTHONPATH`` setups.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tobi_core.types import BillingMode, ProfileName, ProviderProtocol

from ..paths import config_path, credentials_path
from ..sandbox import subproc

_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_VALID_PROTOCOLS = frozenset({"openai_chat", "openai_responses", "anthropic_messages", "gemini"})
_OAUTH_KEY_PREFIX = "__oauth__:"
_OAUTH_VALUE_PREFIX = "oauth_b64:"

CREDENTIAL_BACKENDS = (
    "windows_dpapi",
    "macos_keychain",
    "linux_secret_service",
    "file_0600",
)

_DPAPI_PREFIX = "dpapi:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_KEYCHAIN_TIMEOUT_S = 5.0
_RESERVED_CREDS_KEYS = frozenset(
    {
        "version",
        "credential_backend",
        "keychain_service",
        "providers",
        "providers_encrypted",
        "providers_index",
        "plugins",
    }
)


@dataclass(frozen=True)
class ProviderPreset:
    name: str
    label: str
    protocol: ProviderProtocol
    api_base: str
    default_model: str
    profile: ProfileName
    billing_mode: BillingMode
    env_vars: tuple[str, ...] = ()
    requires_key: bool = True
    #: Public documentation page for this provider's models. Maintained here,
    #: in the open-source tree, so clients never hard-code provider metadata.
    docs_url: str = ""


PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "anthropic": ProviderPreset(
        name="anthropic",
        label="Anthropic (Claude)",
        protocol="anthropic_messages",
        api_base="https://api.anthropic.com",
        default_model="claude-sonnet-4-5",
        profile="frontier-cloud",
        billing_mode="pay_as_you_go",
        env_vars=("ANTHROPIC_API_KEY",),
        requires_key=True,
        docs_url="https://docs.anthropic.com/en/docs/about-claude/models",
    ),
    "openai": ProviderPreset(
        name="openai",
        label="OpenAI (GPT / Codex)",
        protocol="openai_responses",
        api_base="https://api.openai.com/v1",
        default_model="gpt-5",
        profile="frontier-cloud",
        billing_mode="pay_as_you_go",
        env_vars=("OPENAI_API_KEY",),
        requires_key=True,
        docs_url="https://platform.openai.com/docs/models",
    ),
    "deepseek": ProviderPreset(
        name="deepseek",
        label="DeepSeek",
        protocol="openai_chat",
        api_base="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        profile="midtier-fast",
        billing_mode="pay_as_you_go",
        env_vars=("DEEPSEEK_API_KEY",),
        requires_key=True,
        docs_url="https://api-docs.deepseek.com/quick_start/pricing",
    ),
    "gemini": ProviderPreset(
        name="gemini",
        label="Google Gemini",
        protocol="gemini",
        api_base="https://generativelanguage.googleapis.com/v1beta",
        default_model="gemini-2.5-pro",
        profile="frontier-cloud",
        billing_mode="pay_as_you_go",
        env_vars=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        requires_key=True,
        docs_url="https://ai.google.dev/gemini-api/docs/models",
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        label="OpenRouter (Multi-model)",
        protocol="openai_chat",
        api_base="https://openrouter.ai/api/v1",
        default_model="anthropic/claude-sonnet-4-5",
        profile="frontier-cloud",
        billing_mode="pay_as_you_go",
        env_vars=("OPENROUTER_API_KEY",),
        requires_key=True,
        docs_url="https://openrouter.ai/models",
    ),
    "opencode-go": ProviderPreset(
        name="opencode-go",
        label="OpenCode Go (Subscription)",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/go/v1",
        default_model="deepseek-v4.1-flash",
        profile="frontier-cloud",
        billing_mode="subscription",
        env_vars=("OPENCODE_API_KEY",),
        requires_key=True,
        docs_url="https://opencode.ai/docs",
    ),
    "opencode": ProviderPreset(
        name="opencode",
        label="OpenCode Inference (Pay-as-you-go)",
        protocol="openai_chat",
        api_base="https://opencode.ai/inference/v1",
        default_model="deepseek-v4.1-flash-free",
        profile="frontier-cloud",
        billing_mode="pay_as_you_go",
        env_vars=("OPENCODE_API_KEY",),
        requires_key=True,
        docs_url="https://opencode.ai/docs",
    ),
    "local-vllm": ProviderPreset(
        name="local-vllm",
        label="Local vLLM / SGLang / Ollama",
        protocol="openai_chat",
        api_base="http://127.0.0.1:8000/v1",
        default_model="Qwen/Qwen3.8-27B",
        profile="local-vllm",
        billing_mode="self_hosted",
        env_vars=(),
        requires_key=False,
        docs_url="https://docs.vllm.ai/en/latest/models/supported_models.html",
    ),
}


def mask_secret(secret: str) -> str:
    """Return a masked preview of an API key (never exposing the full secret)."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "***"
    return f"{secret[:4]}...{secret[-4:]}"


def _format_toml_key(key: str) -> str:
    if _BARE_KEY_RE.match(key):
        return key
    return json.dumps(key)


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        items = [_format_toml_value(item) for item in value if item is not None]
        return "[" + ", ".join(items) + "]"
    return json.dumps(value, ensure_ascii=False)


def dumps_toml(data: dict[str, Any]) -> str:
    """Serialize a nested dict into valid TOML (round-trippable by ``tomllib``)."""
    lines: list[str] = []

    def _emit_table(tbl: dict[str, Any], path: tuple[str, ...]) -> None:
        scalars: list[tuple[str, Any]] = []
        subtables: list[tuple[str, dict[str, Any]]] = []
        for k, v in tbl.items():
            if v is None:
                continue
            if isinstance(v, dict):
                subtables.append((str(k), v))
            else:
                scalars.append((str(k), v))

        if path and scalars:
            if lines:
                lines.append("")
            header = ".".join(_format_toml_key(p) for p in path)
            lines.append(f"[{header}]")
        for k, v in scalars:
            lines.append(f"{_format_toml_key(k)} = {_format_toml_value(v)}")
        for k, sub in subtables:
            _emit_table(sub, (*path, k))

    _emit_table(data, ())
    return ("\n".join(lines) + "\n") if lines else ""


def read_toml_file(path: Path) -> dict[str, Any]:
    """Read and parse a TOML file, returning ``{}`` when absent or unreadable."""
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _deep_merge_config(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in overlay.items():
        if k == "providers" and isinstance(v, dict):
            provs = dict(merged.get("providers") or {})
            for pname, pentry in v.items():
                if isinstance(pentry, dict) and isinstance(provs.get(pname), dict):
                    provs[pname] = {**provs[pname], **pentry}
                else:
                    provs[pname] = pentry
            merged["providers"] = provs
        elif isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = {**merged[k], **v}
        else:
            merged[k] = v
    return merged


def load_config(workspace_root: str | None = None, scope: str = "effective") -> dict[str, Any]:
    """Load Tobi TOML configuration from user and/or workspace scope."""
    if scope == "user":
        return read_toml_file(config_path("user"))
    if scope == "workspace":
        if not workspace_root:
            return {}
        return read_toml_file(config_path("workspace", workspace_root))
    user_cfg = read_toml_file(config_path("user"))
    if workspace_root:
        ws_cfg = read_toml_file(config_path("workspace", workspace_root))
        if ws_cfg:
            return _deep_merge_config(user_cfg, ws_cfg)
    return user_cfg


# ---------------------------------------------------------------------------
# OS-backed credential storage backends (Windows DPAPI, macOS Keychain, Linux)
# ---------------------------------------------------------------------------


class _DPAPIDataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_dlls() -> tuple[Any, Any] | None:
    if sys.platform != "win32":
        return None
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    try:
        crypt32 = windll.crypt32
        kernel32 = windll.kernel32
    except (AttributeError, OSError):
        return None
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DPAPIDataBlob),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DPAPIDataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DPAPIDataBlob),
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int

    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DPAPIDataBlob),
        ctypes.c_void_p,
        ctypes.POINTER(_DPAPIDataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DPAPIDataBlob),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int

    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def _dpapi_protect(secret: str) -> str:
    """Encrypt ``secret`` with Windows DPAPI (current user) and return ``dpapi:<b64>``."""
    dlls = _dpapi_dlls()
    if dlls is None:
        raise OSError("Windows DPAPI unavailable on this platform")
    crypt32, kernel32 = dlls
    raw = secret.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DPAPIDataBlob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DPAPIDataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "tobi-credentials",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        cipher = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
    return _DPAPI_PREFIX + base64.b64encode(cipher).decode("ascii")


def _dpapi_unprotect(token: str) -> str:
    """Decrypt a ``dpapi:<b64>`` envelope using Windows DPAPI."""
    dlls = _dpapi_dlls()
    if dlls is None:
        raise OSError("Windows DPAPI unavailable on this platform")
    crypt32, kernel32 = dlls
    b64 = token[len(_DPAPI_PREFIX) :] if token.startswith(_DPAPI_PREFIX) else token
    cipher = base64.b64decode(b64.encode("ascii"))
    buf = ctypes.create_string_buffer(cipher, len(cipher))
    in_blob = _DPAPIDataBlob(len(cipher), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DPAPIDataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed")
    try:
        plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)
    return plain.decode("utf-8")


def _windows_dpapi_available() -> bool:
    if sys.platform != "win32":
        return False
    return _dpapi_dlls() is not None


def _keychain_service_name(creds_file: Path) -> str:
    """Scope keychain entries by credentials path so isolated TOBI_HOME dirs never collide."""
    default_path = (Path.home() / ".tobi" / "credentials.json").resolve(strict=False)
    resolved = creds_file.resolve(strict=False)
    if resolved == default_path:
        return "tobi.credentials"
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    return f"tobi.credentials.{digest}"


def _macos_security_bin() -> str | None:
    if sys.platform != "darwin":
        return None
    sec = Path("/usr/bin/security")
    if sec.is_file():
        return str(sec)
    return shutil.which("security")


def _macos_keychain_set(service: str, account: str, secret: str) -> None:
    sec = _macos_security_bin() or "/usr/bin/security"
    proc = subproc.run_sync(
        [sec, "add-generic-password", "-U", "-s", service, "-a", account, "-w", secret],
        timeout=_KEYCHAIN_TIMEOUT_S,
        text=True,
    )
    if proc.returncode != 0:
        raise OSError(f"macOS security add-generic-password failed ({proc.returncode})")


def _macos_keychain_get(service: str, account: str) -> str | None:
    sec = _macos_security_bin() or "/usr/bin/security"
    try:
        proc = subproc.run_sync(
            [sec, "find-generic-password", "-s", service, "-a", account, "-w"],
            timeout=_KEYCHAIN_TIMEOUT_S,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    val = (proc.stdout or "").rstrip("\r\n")
    return val or None


def _macos_keychain_delete(service: str, account: str) -> bool:
    sec = _macos_security_bin() or "/usr/bin/security"
    try:
        proc = subproc.run_sync(
            [sec, "delete-generic-password", "-s", service, "-a", account],
            timeout=_KEYCHAIN_TIMEOUT_S,
            text=True,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _linux_secret_tool_bin() -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return None
    return shutil.which("secret-tool")


def _linux_secret_set(service: str, account: str, secret: str) -> None:
    tool = _linux_secret_tool_bin() or shutil.which("secret-tool") or "secret-tool"
    with tempfile.TemporaryFile(mode="w+b") as stdin_buf:
        stdin_buf.write(secret.encode("utf-8"))
        stdin_buf.flush()
        stdin_buf.seek(0)
        proc = subproc.run_sync(
            [
                tool,
                "store",
                f"--label=Tobi API Key ({account})",
                "application",
                "tobi",
                "service",
                service,
                "provider",
                account,
            ],
            timeout=_KEYCHAIN_TIMEOUT_S,
            text=True,
            stdin=stdin_buf,
        )
    if proc.returncode != 0:
        raise OSError(f"secret-tool store failed ({proc.returncode})")


def _linux_secret_get(service: str, account: str) -> str | None:
    tool = _linux_secret_tool_bin() or shutil.which("secret-tool")
    if not tool:
        return None
    try:
        proc = subproc.run_sync(
            [tool, "lookup", "application", "tobi", "service", service, "provider", account],
            timeout=_KEYCHAIN_TIMEOUT_S,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    val = (proc.stdout or "").rstrip("\r\n")
    return val or None


def _linux_secret_delete(service: str, account: str) -> bool:
    tool = _linux_secret_tool_bin() or shutil.which("secret-tool")
    if not tool:
        return False
    try:
        proc = subproc.run_sync(
            [tool, "clear", "application", "tobi", "service", service, "provider", account],
            timeout=_KEYCHAIN_TIMEOUT_S,
            text=True,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def active_credential_backend() -> str:
    """Return the active credential backend name for the current OS/environment."""
    override = (os.environ.get("TOBI_CREDENTIAL_BACKEND") or "").strip().lower()
    if override and override != "auto":
        if override in CREDENTIAL_BACKENDS:
            return override
    if sys.platform == "win32":
        return "windows_dpapi" if _windows_dpapi_available() else "file_0600"
    if sys.platform == "darwin":
        return "macos_keychain" if _macos_security_bin() else "file_0600"
    if sys.platform.startswith("linux"):
        return "linux_secret_service" if _linux_secret_tool_bin() else "file_0600"
    return "file_0600"


def credential_backend_status() -> dict[str, Any]:
    """Return diagnostic metadata describing the active credential storage backend."""
    backend = active_credential_backend()
    return {
        "backend": backend,
        "platform": sys.platform,
        "encrypted_at_rest": backend != "file_0600",
        "credentials_path": str(credentials_path()),
    }


def _read_raw_credentials_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_raw_credentials_file(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.write_text(payload, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _load_all_credential_strings() -> dict[str, str]:
    """Load all raw string entries (API keys and encoded OAuth bundles) from active backend."""
    path = credentials_path()
    raw = _read_raw_credentials_file(path)
    if not raw:
        return {}

    out: dict[str, str] = {}

    # 1. Legacy flat format (e.g. {"deepseek": "sk-..."} without "providers" wrapper)
    has_structured = any(k in raw for k in ("providers", "providers_encrypted", "providers_index"))
    if not has_structured:
        for k, v in raw.items():
            if k in _RESERVED_CREDS_KEYS:
                continue
            if isinstance(k, str) and isinstance(v, str) and v:
                out[k] = v

    # 2. Standard plaintext "providers" bucket (file_0600 or legacy plaintext)
    plain_provs = raw.get("providers")
    if isinstance(plain_provs, dict):
        for k, v in plain_provs.items():
            if isinstance(k, str) and isinstance(v, str) and v:
                if v.startswith(_DPAPI_PREFIX):
                    try:
                        dec = _dpapi_unprotect(v)
                        if dec:
                            out[k] = dec
                    except (OSError, ValueError):
                        continue
                else:
                    out[k] = v

    # 3. Windows DPAPI encrypted envelope ("providers_encrypted")
    enc_provs = raw.get("providers_encrypted")
    if isinstance(enc_provs, dict):
        for k, v in enc_provs.items():
            if isinstance(k, str) and isinstance(v, str) and v:
                try:
                    dec = _dpapi_unprotect(v)
                    if dec:
                        out[k] = dec
                except (OSError, ValueError):
                    continue

    # 4. OS keychain index manifest (macOS Keychain / Linux Secret Service)
    stored_backend = raw.get("credential_backend")
    index = raw.get("providers_index")
    if isinstance(index, list) and stored_backend in ("macos_keychain", "linux_secret_service"):
        service = str(raw.get("keychain_service") or _keychain_service_name(path))
        getter = _macos_keychain_get if stored_backend == "macos_keychain" else _linux_secret_get
        for name in index:
            if not isinstance(name, str) or not name:
                continue
            val = getter(service, name)
            if val:
                out[name] = val

    return out


def load_credentials() -> dict[str, str]:
    """Load per-provider API keys from the active OS credential backend or ``credentials.json``.

    Transparently decodes DPAPI encrypted envelopes, OS keychain manifests, and
    legacy plaintext ``credentials.json`` files. Structured OAuth token bundles
    stored under ``__oauth__:<provider>`` are excluded.
    """
    return {
        k: v
        for k, v in _load_all_credential_strings().items()
        if not k.startswith(_OAUTH_KEY_PREFIX)
    }


def _save_all_credential_strings(provs: dict[str, str]) -> Path:
    """Persist raw credential string entries using the active OS credential backend."""
    path = credentials_path()
    existing = _read_raw_credentials_file(path)

    clean_provs: dict[str, str] = {
        str(k): str(v)
        for k, v in provs.items()
        if isinstance(k, str) and k and isinstance(v, str) and v
    }

    # Preserve unrelated top-level keys (e.g., "plugins" from PluginSecretStore)
    preserved: dict[str, Any] = {
        k: v
        for k, v in existing.items()
        if k in ("plugins",) or (k not in _RESERVED_CREDS_KEYS and not isinstance(v, str))
    }

    prev_backend = existing.get("credential_backend")
    prev_service = str(existing.get("keychain_service") or _keychain_service_name(path))
    prev_index = (
        [str(x) for x in existing.get("providers_index", []) if isinstance(x, str)]
        if isinstance(existing.get("providers_index"), list)
        else []
    )

    backend = active_credential_backend()
    service = _keychain_service_name(path)

    if backend == "windows_dpapi":
        try:
            encrypted = {k: _dpapi_protect(v) for k, v in clean_provs.items()}
            payload: dict[str, Any] = {
                **preserved,
                "version": 2,
                "credential_backend": "windows_dpapi",
                "providers_encrypted": encrypted,
            }
            return _write_raw_credentials_file(path, payload)
        except (OSError, ValueError):
            backend = "file_0600"

    if backend == "macos_keychain":
        try:
            for k, v in clean_provs.items():
                _macos_keychain_set(service, k, v)
            for stale in set(prev_index) - set(clean_provs):
                _macos_keychain_delete(prev_service, stale)
            payload = {
                **preserved,
                "version": 2,
                "credential_backend": "macos_keychain",
                "keychain_service": service,
                "providers_index": sorted(clean_provs),
            }
            return _write_raw_credentials_file(path, payload)
        except (OSError, subprocess.SubprocessError):
            backend = "file_0600"

    if backend == "linux_secret_service":
        try:
            for k, v in clean_provs.items():
                _linux_secret_set(service, k, v)
            for stale in set(prev_index) - set(clean_provs):
                _linux_secret_delete(prev_service, stale)
            payload = {
                **preserved,
                "version": 2,
                "credential_backend": "linux_secret_service",
                "keychain_service": service,
                "providers_index": sorted(clean_provs),
            }
            return _write_raw_credentials_file(path, payload)
        except (OSError, subprocess.SubprocessError):
            backend = "file_0600"

    # Clean up stale OS keychain items if switching down to file_0600
    if prev_backend == "macos_keychain":
        for stale in set(prev_index) - set(clean_provs):
            _macos_keychain_delete(prev_service, stale)
    elif prev_backend == "linux_secret_service":
        for stale in set(prev_index) - set(clean_provs):
            _linux_secret_delete(prev_service, stale)

    payload = {
        **preserved,
        "version": 2,
        "credential_backend": "file_0600",
        "providers": clean_provs,
    }
    return _write_raw_credentials_file(path, payload)


def save_credentials(provs: dict[str, str]) -> Path:
    """Persist per-provider API keys while preserving encrypted OAuth bundles."""
    merged = {
        k: v for k, v in _load_all_credential_strings().items() if k.startswith(_OAUTH_KEY_PREFIX)
    }
    for k, v in provs.items():
        if (
            isinstance(k, str)
            and k
            and not k.startswith(_OAUTH_KEY_PREFIX)
            and isinstance(v, str)
            and v
        ):
            merged[k] = v
    return _save_all_credential_strings(merged)


def _encode_oauth_bundle(tokens: dict[str, Any]) -> str:
    raw_json = json.dumps(tokens, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _OAUTH_VALUE_PREFIX + base64.b64encode(raw_json).decode("ascii")


def _decode_oauth_bundle(encoded: str) -> dict[str, Any] | None:
    if not isinstance(encoded, str) or not encoded:
        return None
    payload = (
        encoded[len(_OAUTH_VALUE_PREFIX) :] if encoded.startswith(_OAUTH_VALUE_PREFIX) else encoded
    )
    try:
        raw_bytes = (
            base64.b64decode(payload.encode("ascii"))
            if encoded.startswith(_OAUTH_VALUE_PREFIX)
            else payload.encode("utf-8")
        )
        parsed = json.loads(raw_bytes.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None


def load_all_oauth_tokens() -> dict[str, dict[str, Any]]:
    """Load all persisted OAuth token bundles keyed by ``provider_name``."""
    out: dict[str, dict[str, Any]] = {}
    for k, v in _load_all_credential_strings().items():
        if not k.startswith(_OAUTH_KEY_PREFIX):
            continue
        prov = k[len(_OAUTH_KEY_PREFIX) :]
        decoded = _decode_oauth_bundle(v)
        if prov and decoded is not None:
            out[prov] = decoded
    return out


def load_oauth_tokens(provider_name: str) -> dict[str, Any] | None:
    """Load the OAuth token bundle for ``provider_name`` if present."""
    clean = validate_provider_name(provider_name)
    encoded = _load_all_credential_strings().get(f"{_OAUTH_KEY_PREFIX}{clean}")
    return _decode_oauth_bundle(encoded) if encoded else None


def save_oauth_tokens(provider_name: str, tokens: dict[str, Any]) -> Path:
    """Persist an OAuth token bundle via the active OS-backed credential store."""
    clean = validate_provider_name(provider_name)
    if not isinstance(tokens, dict):
        raise ValueError("tokens must be a dict")
    all_entries = _load_all_credential_strings()
    all_entries[f"{_OAUTH_KEY_PREFIX}{clean}"] = _encode_oauth_bundle(dict(tokens))
    return _save_all_credential_strings(all_entries)


def delete_oauth_tokens(provider_name: str) -> bool:
    """Delete any persisted OAuth token bundle for ``provider_name``."""
    clean = validate_provider_name(provider_name)
    key = f"{_OAUTH_KEY_PREFIX}{clean}"
    all_entries = _load_all_credential_strings()
    if key not in all_entries:
        return False
    all_entries.pop(key, None)
    _save_all_credential_strings(all_entries)
    return True


def summarize_oauth_state(tokens: dict[str, Any] | None) -> dict[str, Any]:
    """Return a secret-free summary dictionary for ``provider.list`` / ``provider.auth.status``."""
    if not isinstance(tokens, dict) or not tokens.get("access_token"):
        return {
            "authenticated": False,
            "mode": None,
            "account_id": None,
            "account_label": None,
            "expires_at": None,
            "needs_reauth": bool(tokens.get("needs_reauth")) if isinstance(tokens, dict) else False,
        }
    return {
        "authenticated": True,
        "mode": tokens.get("auth_mode") or "oauth_pkce",
        "account_id": tokens.get("account_id"),
        "account_label": tokens.get("account_label"),
        "expires_at": tokens.get("expires_at"),
        "needs_reauth": bool(tokens.get("needs_reauth", False)),
    }


def _write_credentials(provs: dict[str, str]) -> Path:
    return save_credentials(provs)


def migrate_credentials() -> dict[str, Any]:
    """Migrate any legacy plaintext credentials into the active OS-backed credential store."""
    path = credentials_path()
    raw = _read_raw_credentials_file(path)
    target_backend = active_credential_backend()
    if not raw:
        return {"migrated": False, "backend": target_backend, "count": 0}
    has_legacy_plain = bool(raw.get("providers")) or any(
        isinstance(v, str) and k not in _RESERVED_CREDS_KEYS for k, v in raw.items()
    )
    already_target = raw.get("credential_backend") == target_backend and (
        target_backend == "file_0600" or not has_legacy_plain
    )
    if already_target:
        creds = load_credentials()
        return {"migrated": False, "backend": target_backend, "count": len(creds)}
    creds = load_credentials()
    save_credentials(creds)
    stored = _read_raw_credentials_file(path)
    return {
        "migrated": True,
        "backend": str(stored.get("credential_backend") or target_backend),
        "count": len(creds),
    }


def set_credential(provider_name: str, api_key: str) -> Path:
    """Persist an API key for ``provider_name`` using the active credential backend."""
    clean = validate_provider_name(provider_name)
    provs = load_credentials()
    provs[clean] = api_key
    return save_credentials(provs)


def delete_credential(provider_name: str | None = None) -> bool:
    """Remove one or all provider API keys from the credential store."""
    path = credentials_path()
    if not path.exists():
        return False
    if provider_name is None:
        oauth_entries = {
            k: v
            for k, v in _load_all_credential_strings().items()
            if k.startswith(_OAUTH_KEY_PREFIX)
        }
        _save_all_credential_strings(oauth_entries)
        return True
    provs = load_credentials()
    if provider_name not in provs:
        return False
    provs.pop(provider_name, None)
    save_credentials(provs)
    return True


def validate_provider_name(name: str) -> str:
    clean = (name or "").strip()
    if not clean or "/" in clean or any(ch.isspace() for ch in clean):
        raise ValueError(f"invalid provider name: {name!r}")
    return clean


def save_provider_config(
    name: str,
    *,
    protocol: str,
    api_base: str,
    default_model: str = "",
    profile: str | None = None,
    billing_mode: str | None = None,
    api_key_env: str | None = None,
    api_key: str | None = None,
    set_default: bool = False,
    scope: str = "user",
    workspace_root: str | None = None,
    allowed_protocols: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Persist a ``[providers.<name>]`` entry and optional credential."""
    clean_name = validate_provider_name(name)
    valid_protocols = set(_VALID_PROTOCOLS)
    if allowed_protocols:
        valid_protocols.update(
            str(p).strip().lower() for p in allowed_protocols if isinstance(p, str) and p.strip()
        )
    if protocol not in valid_protocols:
        raise ValueError(f"unsupported protocol: {protocol!r}")
    base = (api_base or "").strip().rstrip("/")
    if not base:
        raise ValueError("api_base must not be empty")

    target = config_path(scope, workspace_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    cfg = read_toml_file(target)
    providers = dict(cfg.get("providers") or {})

    entry: dict[str, Any] = {
        "protocol": protocol,
        "api_base": base,
    }
    if default_model:
        entry["default_model"] = default_model.strip()
    if profile:
        entry["profile"] = profile
    if billing_mode:
        entry["billing_mode"] = billing_mode
    if api_key_env:
        entry["api_key_env"] = api_key_env.strip()

    providers[clean_name] = entry
    cfg["providers"] = providers

    if set_default:
        cfg["default_provider"] = clean_name
        if default_model:
            cfg["default_model"] = default_model.strip()

    target.write_text(dumps_toml(cfg), encoding="utf-8")

    if api_key:
        # Secrets ALWAYS go into the OS-backed user credential store, never workspace config.toml.
        set_credential(clean_name, api_key)

    return {
        "name": clean_name,
        "config_path": str(target),
        "credentials_path": str(credentials_path()),
        "credential_backend": active_credential_backend(),
        "set_default": set_default,
        **entry,
    }


def remove_provider_config(
    name: str,
    *,
    remove_credential: bool = False,
    scope: str = "user",
    workspace_root: str | None = None,
) -> bool:
    """Delete ``[providers.<name>]`` and orphaned provider state from config.toml."""
    clean_name = validate_provider_name(name)
    removed = False

    candidates: list[Path]
    if scope == "all":
        candidates = [config_path("user")]
        if workspace_root:
            candidates.append(config_path("workspace", workspace_root))
    else:
        candidates = [config_path(scope, workspace_root)]

    targets: list[Path] = []
    seen_paths: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen_paths:
            seen_paths.add(resolved)
            targets.append(path)

    model_prefix = f"{clean_name} / "
    for target in targets:
        if not target.exists():
            continue
        cfg = read_toml_file(target)
        dirty = False

        provs = cfg.get("providers")
        if isinstance(provs, dict) and clean_name in provs:
            provs.pop(clean_name, None)
            if not provs:
                cfg.pop("providers", None)
            dirty = True

        if cfg.get("default_provider") == clean_name:
            cfg.pop("default_provider", None)
            cfg.pop("default_model", None)
            dirty = True

        for table_key in ("provider_models", "hidden_models"):
            tbl = cfg.get(table_key)
            if isinstance(tbl, dict) and clean_name in tbl:
                tbl.pop(clean_name, None)
                if not tbl:
                    cfg.pop(table_key, None)
                dirty = True

        for setting_key in (
            "models.default",
            "models.fold",
            "models.subagent",
            "models.approver",
        ):
            val = cfg.get(setting_key)
            if isinstance(val, str) and val.startswith(model_prefix):
                cfg.pop(setting_key, None)
                dirty = True

        if dirty:
            target.write_text(dumps_toml(cfg), encoding="utf-8")
            removed = True

    if remove_credential:
        removed = delete_credential(clean_name) or removed
    return removed


def _disabled_provider_set(cfg: dict[str, Any]) -> set[str]:
    raw = cfg.get("disabled_providers")
    if not isinstance(raw, list):
        return set()
    return {str(item).strip() for item in raw if isinstance(item, str) and item.strip()}


def list_configured_providers(workspace_root: str | None = None) -> dict[str, Any]:
    """Return a redacted summary of all configured, credentialed, or env providers."""
    cfg = load_config(workspace_root=workspace_root, scope="effective")
    creds = load_credentials()
    disabled_set = _disabled_provider_set(cfg)
    toml_providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    raw_default = cfg.get("default_provider")
    default_provider = (
        raw_default
        if isinstance(raw_default, str) and raw_default and raw_default not in disabled_set
        else None
    )
    default_model = cfg.get("default_model")

    seen: list[str] = []
    for name in toml_providers:
        if name not in seen:
            seen.append(name)
    for name in creds:
        if name not in seen:
            seen.append(name)
    for name, preset in PROVIDER_PRESETS.items():
        if name not in seen and any(os.environ.get(v) for v in preset.env_vars):
            seen.append(name)

    items: list[dict[str, Any]] = []
    for name in seen:
        entry = toml_providers.get(name) if isinstance(toml_providers.get(name), dict) else {}
        preset = PROVIDER_PRESETS.get(name)
        protocol = entry.get("protocol") or (preset.protocol if preset else "openai_chat")
        api_base = entry.get("api_base") or (preset.api_base if preset else "")
        d_model = entry.get("default_model") or (preset.default_model if preset else "")
        profile = entry.get("profile") or (preset.profile if preset else "frontier-cloud")
        billing_mode = entry.get("billing_mode") or (
            preset.billing_mode if preset else "pay_as_you_go"
        )

        key_val = ""
        key_source = "none"
        if creds.get(name):
            key_val = creds[name]
            key_source = "credentials.json"
        elif isinstance(entry.get("api_key"), str) and entry["api_key"]:
            key_val = entry["api_key"]
            key_source = "config.toml"
        else:
            env_candidates: list[str] = []
            if entry.get("api_key_env"):
                env_candidates.append(str(entry["api_key_env"]))
            if preset:
                env_candidates.extend(preset.env_vars)
            for var in env_candidates:
                if os.environ.get(var):
                    key_val = os.environ[var]
                    key_source = f"env:{var}"
                    break

        items.append(
            {
                "name": name,
                "protocol": protocol,
                "api_base": api_base,
                "default_model": d_model,
                "profile": profile,
                "billing_mode": billing_mode,
                "is_default": default_provider == name,
                "disabled": name in disabled_set,
                "in_config": name in toml_providers,
                "has_key": bool(key_val),
                "key_source": key_source,
                "key_masked": mask_secret(key_val),
            }
        )

    return {
        "default_provider": default_provider,
        "default_model": default_model,
        "disabled_providers": sorted(disabled_set),
        "config_path": str(config_path("user")),
        "credentials_path": str(credentials_path()),
        "credential_backend": active_credential_backend(),
        "providers": items,
        # Full preset catalogue, maintained in this module, so clients can show
        # every supported provider (with its docs URL) without hard-coding it.
        "presets": [
            {
                "name": p.name,
                "label": p.label,
                "protocol": p.protocol,
                "api_base": p.api_base,
                "default_model": p.default_model,
                "profile": p.profile,
                "billing_mode": p.billing_mode,
                "requires_key": p.requires_key,
                "docs_url": p.docs_url,
            }
            for p in PROVIDER_PRESETS.values()
        ],
    }


__all__ = [
    "CREDENTIAL_BACKENDS",
    "PROVIDER_PRESETS",
    "ProviderPreset",
    "active_credential_backend",
    "credential_backend_status",
    "delete_credential",
    "delete_oauth_tokens",
    "dumps_toml",
    "list_configured_providers",
    "load_all_oauth_tokens",
    "load_config",
    "load_credentials",
    "load_oauth_tokens",
    "mask_secret",
    "migrate_credentials",
    "read_toml_file",
    "remove_provider_config",
    "save_credentials",
    "save_oauth_tokens",
    "save_provider_config",
    "set_credential",
    "summarize_oauth_state",
    "validate_provider_name",
]
