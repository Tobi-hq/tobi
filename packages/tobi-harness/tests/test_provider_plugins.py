"""End-to-end tests for Provider Plugins (Tier A native_adapter, Tier B custom_transport,
Tier C agent_bridge reservation, OAuth PKCE loopback, Device Code, token store isolation,
single-flight refresh, 401 retry, and host collision guards).

Compatible with both ``pytest`` and ``python -m unittest``.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _rel in (
    "packages/tobi-core/src",
    "packages/tobi-harness/src",
    "packages/tobi-plugin-sdk/src",
):
    _p = str((_REPO_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tobi_harness.errors import RpcError  # noqa: E402
from tobi_harness.kernel import ServerKernel  # noqa: E402
from tobi_harness.plugins.manifest import load_manifest, parse_manifest  # noqa: E402
from tobi_harness.providers import store as provider_store  # noqa: E402
from tobi_harness.providers.retry import ProviderError  # noqa: E402
from tobi_harness.providers.types import ProviderRequest  # noqa: E402
from tobi_harness.stores.archive_store import ArchiveStore  # noqa: E402
from tobi_harness.stores.session_store import SessionStore  # noqa: E402

_CASE_COUNTER = 0


def _new_temp_dir(label: str) -> Path:
    global _CASE_COUNTER
    _CASE_COUNTER += 1
    root = _REPO_ROOT / ".pytest_work" / f"provider_plugins_{os.getpid()}_{_CASE_COUNTER}_{label}"
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _write_tier_a_provider_plugin(
    plug_dir: Path,
    *,
    state_file: Path,
    provider_id: str = "mock-oauth",
    plugin_id: str = "acme/mock-oauth-provider",
) -> None:
    pkg_dir = plug_dir / "mock_oauth_prov"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (plug_dir / "tobi-plugin.toml").write_text(
        f"""[plugin]
id = "{plugin_id}"
name = "Mock OAuth Provider"
version = "1.0.0"
description = "Mock Tier A native_adapter provider plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.providers]]
entry = "mock_oauth_prov.plugin:MockOAuthProvider"
provider_id = "{provider_id}"
label = "Mock OAuth Chat"
mode = "native_adapter"
protocol = "openai_responses"
billing_mode = "subscription"
profile = "frontier-cloud"
auth_modes = ["oauth_pkce", "device_code"]
default_model = "mock-gpt-pro"
default_api_base = "https://mock.example/v1"
requires_api_key = false
supports_model_discovery = true

[permissions]
provider_register = true

[settings.server_url]
type = "string"
title = "Mock API Base"
default = "http://127.0.0.1:0/v1"
""",
        encoding="utf-8",
    )
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    state_literal = json.dumps(str(state_file))
    (pkg_dir / "plugin.py").write_text(
        f"""from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from tobi_plugin_sdk import (
    AuthCompleteRequest,
    AuthPollRequest,
    AuthPollResult,
    AuthRefreshRequest,
    AuthRevokeRequest,
    AuthStartRequest,
    AuthStartResult,
    AuthStatusRequest,
    AuthStatusResult,
    AuthTokens,
    ProviderModelInfo,
    ProviderPlugin,
    ProviderResolveRequest,
    ResolvedProviderRequest,
)

STATE_PATH = Path({state_literal})


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {{
            "refresh_count": 0,
            "device_polls": 0,
            "revoked": 0,
            "resolve_keys": [],
            "start_callbacks": [],
        }}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def _save_state(data: dict[str, Any]) -> None:
    STATE_PATH.write_text(json.dumps(data), encoding="utf-8")


class MockOAuthProvider(ProviderPlugin):
    async def auth_start(self, req: AuthStartRequest) -> AuthStartResult:
        st = _load_state()
        if req.callback_url:
            st["start_callbacks"].append(req.callback_url)
        _save_state(st)
        if req.mode == "device_code":
            return AuthStartResult(
                kind="device_code",
                verification_uri="https://auth.example/device",
                user_code="ABCD-EFGH",
                interval_s=1,
                expires_in_s=120,
                flow_state={{"device_code": "dc-123"}},
            )
        return AuthStartResult(
            kind="oauth_pkce",
            auth_url="https://auth.example/authorize?client_id=mock",
            state="expected-state-42",
            callback_mode="loopback",
            callback_port=0,
            callback_path="/auth/callback",
            expires_in_s=120,
            flow_state={{"verifier": "pkce-ver-1"}},
        )

    async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens:
        code = req.code or ""
        if not code and req.redirect_url:
            code = f"from_url:{{req.redirect_url}}"
        return AuthTokens(
            access_token=f"access-{{code}}",
            refresh_token=f"refresh-{{code}}",
            expires_in_s=3600,
            account_id="acct_42",
            account_email="alice@example.com",
            account_label="Alice Sub",
        )

    async def auth_poll(self, req: AuthPollRequest) -> AuthPollResult:
        st = _load_state()
        polls = int(st.get("device_polls", 0)) + 1
        st["device_polls"] = polls
        _save_state(st)
        if polls < 2:
            return AuthPollResult(status="pending", interval_s=1)
        return AuthPollResult(
            status="completed",
            tokens=AuthTokens(
                access_token="access-device-ok",
                refresh_token="refresh-device-ok",
                expires_in_s=3600,
                account_email="dev@example.com",
                account_label="Device Account",
            ),
        )

    async def auth_refresh(self, req: AuthRefreshRequest) -> AuthTokens:
        await asyncio.sleep(0.05)
        st = _load_state()
        cnt = int(st.get("refresh_count", 0)) + 1
        st["refresh_count"] = cnt
        _save_state(st)
        return AuthTokens(
            access_token=f"refreshed-access-{{cnt}}",
            refresh_token=f"refreshed-refresh-{{cnt}}",
            expires_in_s=3600,
            account_email="alice@example.com",
            account_label="Alice Sub",
        )

    async def auth_revoke(self, req: AuthRevokeRequest) -> None:
        st = _load_state()
        st["revoked"] = int(st.get("revoked", 0)) + 1
        _save_state(st)

    async def auth_status(self, req: AuthStatusRequest) -> AuthStatusResult:
        return AuthStatusResult(
            authenticated=bool(req.tokens and req.tokens.access_token),
            account_label=(req.tokens.account_label if req.tokens else None),
        )

    async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest:
        st = _load_state()
        st["resolve_keys"] = sorted(req.model_dump().keys())
        _save_state(st)
        server_url = str(self.settings.get("server_url") or "https://mock.example/v1")
        token = req.tokens.access_token if req.tokens else ""
        return ResolvedProviderRequest(
            protocol="openai_responses",
            api_base=server_url,
            headers={{
                "Authorization": f"Bearer {{token}}",
                "X-Plugin-Auth": "tier-a-ok",
            }},
            extra_body={{"plugin_injected": "yes"}},
            protocol_options={{
                "force_stream": True,
                "force_store_false": True,
                "strip_body_keys": ["temperature"],
                "endpoint_path": "/custom/responses",
            }},
            cache_ttl_s=0,
        )

    async def list_models(self, req: Any) -> list[ProviderModelInfo]:
        return [
            ProviderModelInfo(
                id="mock-gpt-pro",
                name="Mock GPT Pro",
                context_window=200000,
                supports_reasoning=True,
                supports_tools=True,
            ),
            ProviderModelInfo(
                id="mock-gpt-mini",
                name="Mock GPT Mini",
                context_window=128000,
            ),
        ]
""",
        encoding="utf-8",
    )


def _write_tier_b_custom_plugin(plug_dir: Path) -> None:
    pkg_dir = plug_dir / "mock_wire_prov"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (plug_dir / "tobi-plugin.toml").write_text(
        """[plugin]
id = "acme/mock-wire-provider"
name = "Mock Custom Wire Format"
version = "1.0.0"
description = "Mock Tier B custom_transport provider plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.providers]]
entry = "mock_wire_prov.plugin:MockWireProtocol"
protocol_id = "mock_wire_v1"
protocol_label = "Mock Wire Protocol v1"
register_wire_format = true
mode = "custom_transport"
billing_mode = "pay_as_you_go"
auth_modes = ["api_key"]
default_model = "wire-model-1"
default_api_base = "https://mock-wire.example/v1"
requires_api_key = false

[permissions]
provider_register = true
""",
        encoding="utf-8",
    )
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "plugin.py").write_text(
        """from __future__ import annotations

from tobi_plugin_sdk import (
    CustomTransportRequest,
    CustomTransportResponse,
    ProviderModelInfo,
    ProviderPlugin,
)


class MockWireProtocol(ProviderPlugin):
    async def list_models(self, req) -> list[ProviderModelInfo]:
        return [ProviderModelInfo(id="wire-model-1", name="Wire Model 1")]

    async def stream_complete(self, req: CustomTransportRequest) -> CustomTransportResponse:
        await self.emit_reasoning_delta(req.request_id, "step-1 ")
        await self.emit_text_delta(req.request_id, "Hello ")
        await self.emit_text_delta(req.request_id, "Custom World")
        return CustomTransportResponse(
            text="Hello Custom World",
            reasoning_content="step-1 ",
            tool_calls=[
                {
                    "id": "call_mock_1",
                    "name": "ping_tool",
                    "arguments": {"target": req.api_base},
                }
            ],
            stop_reason="tool_calls",
            prompt_tokens=18,
            completion_tokens=6,
            cached_tokens=4,
        )
""",
        encoding="utf-8",
    )


def _write_tier_c_bridge_plugin(plug_dir: Path) -> None:
    pkg_dir = plug_dir / "mock_bridge_prov"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (plug_dir / "tobi-plugin.toml").write_text(
        """[plugin]
id = "acme/mock-agent-bridge"
name = "Mock Agent Bridge"
version = "1.0.0"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.providers]]
entry = "mock_bridge_prov.plugin:MockBridgeProvider"
provider_id = "mock-cli-bridge"
label = "Mock CLI Bridge"
mode = "agent_bridge"
auth_modes = ["external_cli"]
default_model = "bridge-default"
requires_api_key = false

[permissions]
provider_register = true
""",
        encoding="utf-8",
    )
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "plugin.py").write_text(
        """from __future__ import annotations

from tobi_plugin_sdk import ProviderPlugin


class MockBridgeProvider(ProviderPlugin):
    pass
""",
        encoding="utf-8",
    )


class _MockResponsesServer:
    """Tiny local HTTP server asserting injected headers/body + triggering one 401 retry."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self._fail_first_401 = True
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8") if length else "{}"
                parsed_body = json.loads(raw_body)
                parent.requests.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "plugin_header": self.headers.get("X-Plugin-Auth"),
                        "body": parsed_body,
                    }
                )
                if parent._fail_first_401:
                    parent._fail_first_401 = False
                    err = json.dumps({"error": {"message": "token expired"}}).encode("utf-8")
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return

                events = [
                    {"type": "response.output_text.delta", "delta": "Tier A "},
                    {"type": "response.output_text.delta", "delta": "OK"},
                    {
                        "type": "response.completed",
                        "response": {
                            "status": "completed",
                            "usage": {
                                "input_tokens": 20,
                                "output_tokens": 5,
                                "input_tokens_details": {"cached_tokens": 8},
                            },
                            "output": [
                                {
                                    "type": "message",
                                    "content": [{"type": "output_text", "text": "Tier A OK"}],
                                }
                            ],
                        },
                    },
                ]
                sse = "".join(f"data: {json.dumps(ev)}\n\n" for ev in events) + "data: [DONE]\n\n"
                raw_sse = sse.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(raw_sse)))
                self.end_headers()
                self.wfile.write(raw_sse)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._srv = HTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._srv.server_port
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()
        self._thread.join(timeout=2)


class ProviderManifestAndStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_home = os.environ.get("TOBI_HOME")
        self.tmp = _new_temp_dir("unit")
        self.home = self.tmp / "dot-tobi"
        self.home.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_manifest_validation_and_capability_names(self) -> None:
        plug_dir = self.tmp / "plug-valid"
        state_file = self.tmp / "state.json"
        _write_tier_a_provider_plugin(plug_dir, state_file=state_file)
        m = load_manifest(plug_dir)
        self.assertEqual(m.capability_names(), ["providers"])
        self.assertTrue(m.permissions.provider_register)
        self.assertEqual(m.capabilities.providers[0].provider_id, "mock-oauth")
        self.assertEqual(m.capabilities.providers[0].mode, "native_adapter")

        # Must declare provider_id or protocol_id
        with self.assertRaises(RpcError):
            parse_manifest(
                {
                    "plugin": {"id": "acme/bad1", "name": "Bad1", "version": "1.0.0"},
                    "capabilities": {"providers": [{"entry": "x:Y"}]},
                    "permissions": {"provider_register": True},
                }
            )

        # custom_transport + register_wire_format=true requires protocol_id
        with self.assertRaises(RpcError):
            parse_manifest(
                {
                    "plugin": {"id": "acme/bad2", "name": "Bad2", "version": "1.0.0"},
                    "capabilities": {
                        "providers": [
                            {
                                "entry": "x:Y",
                                "provider_id": "only-prov",
                                "mode": "custom_transport",
                                "register_wire_format": True,
                            }
                        ]
                    },
                    "permissions": {"provider_register": True},
                }
            )

        # Missing provider_register permission is rejected when inspecting/parsing? Check parse_manifest:
        # Either parse_manifest or load_manifest enforces provider_id / protocol_id rules cleanly.
        m_perm = parse_manifest(
            {
                "plugin": {"id": "acme/no-perm", "name": "NoPerm", "version": "1.0.0"},
                "capabilities": {"providers": [{"entry": "x:Y", "provider_id": "p1"}]},
                "permissions": {"provider_register": False},
            }
        )
        self.assertFalse(m_perm.permissions.provider_register)

    def test_oauth_token_store_isolation_and_ascii_encoding(self) -> None:
        provider_store.set_credential("openai", "sk-ordinary-key")
        tokens_in = {
            "auth_mode": "oauth_pkce",
            "access_token": "tok-中文-secret",
            "refresh_token": "ref-secret",
            "expires_at": time.time() + 3600,
            "account_email": "alice@example.com",
            "account_label": "Alice Pro",
        }
        cred_path = provider_store.save_oauth_tokens("mock-oauth", tokens_in)
        raw_json = json.loads(cred_path.read_text(encoding="utf-8"))

        # Check raw secret storage format: either file or OS keychain fallback stores oauth_b64 ASCII.
        if "providers" in raw_json and "__oauth__:mock-oauth" in raw_json["providers"]:
            encoded = raw_json["providers"]["__oauth__:mock-oauth"]
            self.assertTrue(encoded.startswith("oauth_b64:"))
            self.assertTrue(encoded.isascii())

        # Ordinary load_credentials MUST NEVER leak __oauth__:* synthetic keys
        ordinary = provider_store.load_credentials()
        self.assertEqual(ordinary.get("openai"), "sk-ordinary-key")
        self.assertFalse(any(k.startswith("__oauth__:") for k in ordinary))

        # Saving/deleting ordinary API keys MUST preserve OAuth bundles
        provider_store.set_credential("anthropic", "sk-ant-123")
        provider_store.delete_credential("openai")
        loaded = provider_store.load_oauth_tokens("mock-oauth")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["access_token"], "tok-中文-secret")
        self.assertEqual(loaded["account_email"], "alice@example.com")

        all_oauth = provider_store.load_all_oauth_tokens()
        self.assertIn("mock-oauth", all_oauth)

        summary = provider_store.summarize_oauth_state(loaded)
        self.assertTrue(summary["authenticated"])
        self.assertEqual(summary["account_label"], "Alice Pro")
        self.assertFalse(summary["needs_reauth"])

        self.assertTrue(provider_store.delete_oauth_tokens("mock-oauth"))
        self.assertIsNone(provider_store.load_oauth_tokens("mock-oauth"))
        self.assertFalse(provider_store.delete_oauth_tokens("mock-oauth"))


class ProviderPluginE2ETests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._old_home = os.environ.get("TOBI_HOME")
        self.tmp = _new_temp_dir("e2e")
        self.home = self.tmp / "dot-tobi"
        self.ws = self.tmp / "workspace"
        self.home.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        os.environ["TOBI_HOME"] = str(self.home)
        self.store = SessionStore(self.home / "state.sqlite")
        self.archive = ArchiveStore(self.home / "sessions")
        self.kernel = ServerKernel(
            store=self.store,
            archive=self.archive,
            workspace_root=str(self.ws),
        )
        self.mock_server = _MockResponsesServer()

    async def asyncTearDown(self) -> None:
        self.mock_server.close()
        await self.kernel.aclose()
        self.store.close()
        if self._old_home is None:
            os.environ.pop("TOBI_HOME", None)
        else:
            os.environ["TOBI_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def _install_and_enable(
        self, plug_dir: Path, *, settings: dict[str, Any] | None = None
    ) -> str:
        res = await self.kernel.handle_rpc(
            "plugin.install",
            {
                "local_path": str(plug_dir),
                "accepted_permissions": True,
            },
        )
        plugin_id = res["plugin_id"]
        if settings:
            await self.kernel.handle_rpc(
                "plugin.configure",
                {"plugin_id": plugin_id, "settings": settings},
            )
        return plugin_id

    async def test_collision_guards_reject_builtin_provider_and_protocol(self) -> None:
        from tobi_harness.plugins.host import PluginLoadSpec

        # 1. Colliding provider_id with built-in PROVIDER_PRESETS ("openai")
        p_prov = self.tmp / "collide-prov"
        _write_tier_a_provider_plugin(
            p_prov,
            state_file=self.tmp / "collide_state.json",
            provider_id="openai",
            plugin_id="acme/collide-openai",
        )
        await self._install_and_enable(p_prov)
        self.assertTrue(
            any(
                e.get("plugin_id") == "acme/collide-openai" for e in self.kernel._stable_load_errors
            )
        )
        self.assertIsNone(self.kernel.plugin_host.get_provider_meta("openai"))

        spec_prov = PluginLoadSpec.from_manifest(load_manifest(p_prov), p_prov)
        with self.assertRaises(RpcError):
            await self.kernel.plugin_host.load_plugin(spec_prov)

        # 2. Colliding protocol_id with built-in _VALID_PROTOCOLS ("openai_chat")
        p_proto = self.tmp / "collide-proto"
        _write_tier_b_custom_plugin(p_proto)
        toml_p = p_proto / "tobi-plugin.toml"
        toml_p.write_text(
            toml_p.read_text(encoding="utf-8").replace("mock_wire_v1", "openai_chat"),
            encoding="utf-8",
        )
        spec_proto = PluginLoadSpec.from_manifest(load_manifest(p_proto), p_proto)
        with self.assertRaises(RpcError):
            await self.kernel.plugin_host.load_plugin(spec_proto)

    async def test_tier_a_oauth_pkce_device_refresh_401_retry_and_lifecycle(self) -> None:
        plug_dir = self.tmp / "tier-a-plug"
        state_file = self.tmp / "tier_a_state.json"
        _write_tier_a_provider_plugin(plug_dir, state_file=state_file)
        plugin_id = await self._install_and_enable(
            plug_dir, settings={"server_url": self.mock_server.base_url}
        )

        # 1. provider.list & plugin.list reflect plugin provider metadata
        plist = await self.kernel.handle_rpc("provider.list", {})
        prov_entry = next(p for p in plist["providers"] if p["name"] == "mock-oauth")
        self.assertEqual(prov_entry["source"], "plugin")
        self.assertEqual(prov_entry["plugin_id"], plugin_id)
        self.assertEqual(prov_entry["billing_mode"], "subscription")

        # 2. OAuth PKCE loopback HTTP callback: invalid state -> 400; valid state -> 200 & completed
        started = await self.kernel.handle_rpc(
            "provider.auth.start",
            {"provider": "mock-oauth", "mode": "oauth_pkce"},
        )
        self.assertEqual(started["kind"], "oauth_pkce")
        cb_url = started["callback_url"]
        self.assertTrue(cb_url.startswith("http://127.0.0.1:"))

        bad_url = f"{cb_url}?{urllib.parse.urlencode({'code': 'bad', 'state': 'wrong-state'})}"
        with self.assertRaises(urllib.error.HTTPError) as http_err:
            await asyncio.to_thread(urllib.request.urlopen, bad_url, timeout=5)
        self.assertEqual(http_err.exception.code, 400)
        http_err.exception.close()

        good_url = (
            f"{cb_url}?{urllib.parse.urlencode({'code': 'pkce123', 'state': 'expected-state-42'})}"
        )
        resp_body, status_code = await asyncio.to_thread(
            lambda: (lambda r: (r.read().decode("utf-8"), r.status))(
                urllib.request.urlopen(good_url, timeout=5)
            )
        )
        self.assertEqual(status_code, 200)
        self.assertIn("complete", resp_body.lower())

        polled = await self.kernel.handle_rpc("provider.auth.poll", {"flow_id": started["flow_id"]})
        self.assertEqual(polled["status"], "completed")
        self.assertTrue(polled["auth_state"]["authenticated"])
        stored = provider_store.load_oauth_tokens("mock-oauth")
        self.assertEqual(stored["access_token"], "access-pkce123")

        # 3. Manual completion fallback
        manual_start = await self.kernel.handle_rpc(
            "provider.auth.start",
            {"provider": "mock-oauth", "mode": "oauth_pkce"},
        )
        manual_done = await self.kernel.handle_rpc(
            "provider.auth.complete",
            {
                "flow_id": manual_start["flow_id"],
                "redirect_url": f"{manual_start['callback_url']}?code=manual99&state=expected-state-42",
            },
        )
        self.assertEqual(manual_done["status"], "completed")
        self.assertEqual(
            provider_store.load_oauth_tokens("mock-oauth")["access_token"], "access-manual99"
        )

        # 4. Device code flow: pending -> completed
        dev_start = await self.kernel.handle_rpc(
            "provider.auth.start",
            {"provider": "mock-oauth", "mode": "device_code"},
        )
        self.assertEqual(dev_start["kind"], "device_code")
        self.assertEqual(dev_start["user_code"], "ABCD-EFGH")
        p1 = await self.kernel.handle_rpc("provider.auth.poll", {"flow_id": dev_start["flow_id"]})
        self.assertEqual(p1["status"], "pending")
        p2 = await self.kernel.handle_rpc("provider.auth.poll", {"flow_id": dev_start["flow_id"]})
        self.assertEqual(p2["status"], "completed")
        self.assertEqual(
            provider_store.load_oauth_tokens("mock-oauth")["access_token"], "access-device-ok"
        )

        # 5. Concurrent single-flight refresh on expiring token runs auth_refresh exactly ONCE
        expiring = provider_store.load_oauth_tokens("mock-oauth")
        expiring["expires_at"] = time.time() - 10
        provider_store.save_oauth_tokens("mock-oauth", expiring)

        r1, r2, r3 = await asyncio.gather(
            self.kernel.provider_plugins.ensure_fresh_tokens("mock-oauth"),
            self.kernel.provider_plugins.ensure_fresh_tokens("mock-oauth"),
            self.kernel.provider_plugins.ensure_fresh_tokens("mock-oauth"),
        )
        self.assertEqual(r1["access_token"], "refreshed-access-1")
        self.assertEqual(r2["access_token"], "refreshed-access-1")
        self.assertEqual(r3["access_token"], "refreshed-access-1")
        st_disk = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(st_disk["refresh_count"], 1)

        # 6. resolve_provider_and_transport: metadata-only resolve_request + extra_headers/body/protocol_options + 401 retry
        resolved = await self.kernel.resolve_provider_and_transport(
            provider="mock-oauth",
            model="mock-gpt-pro",
        )
        self.assertIsNotNone(resolved)
        _cfg, transport = resolved
        st_disk = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertNotIn("messages", st_disk["resolve_keys"])

        deltas: list[str] = []
        resp = await transport.complete_stream(
            ProviderRequest(
                model="mock-gpt-pro",
                messages=[{"role": "user", "content": "hi"}],
                temperature=0.7,
            ),
            on_delta=lambda d: deltas.append(d),
        )
        self.assertEqual(resp.text, "Tier A OK")
        self.assertEqual("".join(deltas), "Tier A OK")
        # First request hit 401 -> refreshed once (refresh_count becomes 2) -> second request succeeded
        self.assertEqual(len(self.mock_server.requests), 2)
        second_req = self.mock_server.requests[1]
        self.assertEqual(second_req["path"], "/v1/custom/responses")
        self.assertEqual(second_req["auth"], "Bearer refreshed-access-2")
        self.assertEqual(second_req["plugin_header"], "tier-a-ok")
        self.assertEqual(second_req["body"]["plugin_injected"], "yes")
        self.assertTrue(second_req["body"]["stream"])
        self.assertFalse(second_req["body"]["store"])
        self.assertNotIn("temperature", second_req["body"])

        # 7. provider.models, provider.auth.status, plugin.list, disable (keeps tokens), logout & uninstall (deletes tokens)
        models_res = await self.kernel.handle_rpc("provider.models", {"provider": "mock-oauth"})
        self.assertEqual([m["id"] for m in models_res["models"]], ["mock-gpt-pro", "mock-gpt-mini"])

        auth_status = await self.kernel.handle_rpc(
            "provider.auth.status", {"provider": "mock-oauth"}
        )
        self.assertTrue(auth_status["authenticated"])

        plug_list = await self.kernel.handle_rpc("plugin.list", {})
        plug_info = next(p for p in plug_list["plugins"] if p["plugin_id"] == plugin_id)
        self.assertTrue(plug_info["provider_auth_states"]["mock-oauth"]["authenticated"])

        # Disable preserves OAuth tokens
        await self.kernel.handle_rpc("plugin.disable", {"plugin_id": plugin_id})
        self.assertIsNotNone(provider_store.load_oauth_tokens("mock-oauth"))

        # Re-enable, logout revokes & deletes
        await self.kernel.handle_rpc("plugin.enable", {"plugin_id": plugin_id})
        await self.kernel.handle_rpc("provider.auth.logout", {"provider": "mock-oauth"})
        self.assertIsNone(provider_store.load_oauth_tokens("mock-oauth"))
        st_disk = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(st_disk["revoked"], 1)

        # Save fresh OAuth token again and uninstall -> tokens MUST be deleted
        provider_store.save_oauth_tokens("mock-oauth", {"access_token": "temp-tok"})
        await self.kernel.handle_rpc("plugin.uninstall", {"plugin_id": plugin_id})
        self.assertIsNone(provider_store.load_oauth_tokens("mock-oauth"))

    async def test_tier_b_custom_transport_wire_format_and_disable_behavior(self) -> None:
        plug_dir = self.tmp / "tier-b-plug"
        _write_tier_b_custom_plugin(plug_dir)
        plugin_id = await self._install_and_enable(plug_dir)

        # 1. Dynamically registered wire format appears in provider.list()["protocols"]
        plist = await self.kernel.handle_rpc("provider.list", {})
        protos = {p["id"]: p for p in plist["protocols"]}
        self.assertIn("mock_wire_v1", protos)
        self.assertEqual(protos["mock_wire_v1"]["source"], "plugin")
        self.assertEqual(protos["mock_wire_v1"]["plugin_id"], plugin_id)

        # 2. User can configure a custom provider using "mock_wire_v1"
        await self.kernel.handle_rpc(
            "provider.set",
            {
                "name": "my-custom",
                "protocol": "mock_wire_v1",
                "api_base": "https://mock-wire.example/v1",
                "default_model": "wire-model-1",
            },
        )

        # 3. Resolve & stream deltas + reasoning + tool calls + usage via PluginCustomTransport
        resolved = await self.kernel.resolve_provider_and_transport(
            provider="my-custom",
            model="wire-model-1",
        )
        self.assertIsNotNone(resolved)
        _cfg, transport = resolved
        text_deltas: list[str] = []
        reasoning_deltas: list[str] = []
        resp = await transport.complete_stream(
            ProviderRequest(
                model="wire-model-1",
                messages=[{"role": "user", "content": "ping"}],
            ),
            on_delta=lambda d: text_deltas.append(d),
            on_reasoning_delta=lambda r: reasoning_deltas.append(r),
        )
        self.assertEqual(resp.text, "Hello Custom World")
        self.assertEqual(resp.reasoning_content, "step-1 ")
        self.assertEqual("".join(text_deltas), "Hello Custom World")
        self.assertEqual("".join(reasoning_deltas), "step-1 ")
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].name, "ping_tool")
        self.assertEqual(resp.prompt_tokens, 18)
        self.assertEqual(resp.cached_tokens, 4)

        # 4. Disabling plugin marks missing_protocol_plugin=True and fails loudly when resolved
        await self.kernel.handle_rpc("plugin.disable", {"plugin_id": plugin_id})
        plist2 = await self.kernel.handle_rpc("provider.list", {})
        custom_entry = next(p for p in plist2["providers"] if p["name"] == "my-custom")
        self.assertTrue(custom_entry["missing_protocol_plugin"])

        with self.assertRaises(ProviderError):
            await self.kernel.resolve_provider_and_transport(
                provider="my-custom",
                model="wire-model-1",
            )

    async def test_tier_c_agent_bridge_reservation(self) -> None:
        plug_dir = self.tmp / "tier-c-plug"
        _write_tier_c_bridge_plugin(plug_dir)
        await self._install_and_enable(plug_dir)

        plist = await self.kernel.handle_rpc("provider.list", {})
        entry = next(p for p in plist["providers"] if p["name"] == "mock-cli-bridge")
        self.assertEqual(entry["mode"], "agent_bridge")

        with self.assertRaises(ProviderError) as ctx:
            await self.kernel.resolve_provider_and_transport(
                provider="mock-cli-bridge",
                model="bridge-default",
            )
        self.assertEqual(ctx.exception.status_code, 501)

    async def test_oauth_localhost_callback_host_dual_stack_and_idempotency(self) -> None:
        plug_dir = self.tmp / "localhost-oauth-plug"
        pkg_dir = plug_dir / "localhost_oauth"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        state_file = self.tmp / "localhost_state.json"
        (plug_dir / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/localhost-oauth"
name = "Localhost OAuth"
version = "1.0.0"
description = "Provider requiring http://localhost:<port>/auth/callback"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.providers]]
entry = "localhost_oauth.plugin:LocalhostOAuthProvider"
provider_id = "mock-localhost"
label = "Mock Localhost"
mode = "native_adapter"
protocol = "openai_responses"
billing_mode = "subscription"
auth_modes = ["oauth_pkce"]
requires_api_key = false

[permissions]
provider_register = true
""",
            encoding="utf-8",
        )
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        (pkg_dir / "plugin.py").write_text(
            f"""from __future__ import annotations

import json
from pathlib import Path
from tobi_plugin_sdk import (
    AuthCompleteRequest,
    AuthStartRequest,
    AuthStartResult,
    AuthTokens,
    ProviderPlugin,
)

STATE_PATH = Path({json.dumps(str(state_file))})


class LocalhostOAuthProvider(ProviderPlugin):
    async def auth_start(self, req: AuthStartRequest) -> AuthStartResult:
        return AuthStartResult(
            kind="oauth_pkce",
            auth_url="https://auth.example/authorize?client_id=localhost-client",
            state="localhost-state-1",
            callback_mode="loopback",
            callback_host="localhost",
            callback_port=0,
            callback_path="/auth/callback",
            expires_in_s=120,
        )

    async def auth_complete(self, req: AuthCompleteRequest) -> AuthTokens:
        cnt = 0
        if STATE_PATH.exists():
            cnt = int(json.loads(STATE_PATH.read_text(encoding="utf-8")).get("complete_calls", 0))
        STATE_PATH.write_text(json.dumps({{"complete_calls": cnt + 1}}), encoding="utf-8")
        return AuthTokens(
            access_token=f"lh-access-{{req.code or 'none'}}",
            refresh_token="lh-refresh",
            account_label="Localhost User",
        )
""",
            encoding="utf-8",
        )
        await self._install_and_enable(plug_dir)

        started = await self.kernel.handle_rpc(
            "provider.auth.start",
            {"provider": "mock-localhost", "mode": "oauth_pkce"},
        )
        cb_url = started["callback_url"]
        parsed_cb = urllib.parse.urlparse(cb_url)
        self.assertEqual(parsed_cb.scheme, "http")
        self.assertEqual(parsed_cb.hostname, "localhost")
        self.assertIsNotNone(parsed_cb.port)
        self.assertEqual(parsed_cb.path, "/auth/callback")

        flow = self.kernel.provider_plugins._flows[started["flow_id"]]
        captured_servers = list(flow.loopback_servers)
        self.assertGreaterEqual(len(captured_servers), 1)

        # Pre-open a second connection so the idempotent HTTP 200 path can be tested
        # before _cleanup_flow closes the listening sockets.
        reader2, writer2 = await asyncio.open_connection("127.0.0.1", parsed_cb.port)
        try:
            query = urllib.parse.urlencode({"code": "lh123", "state": "localhost-state-1"})
            good_url = f"{cb_url}?{query}"
            resp1_body, status1 = await asyncio.to_thread(
                lambda: (lambda r: (r.read().decode("utf-8"), r.status))(
                    urllib.request.urlopen(good_url, timeout=5)
                )
            )
            self.assertEqual(status1, 200)
            self.assertIn("complete", resp1_body.lower())

            writer2.write(
                f"GET {parsed_cb.path}?{query} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode("ascii")
            )
            await writer2.drain()
            raw_second = await asyncio.wait_for(reader2.read(), timeout=5.0)
        finally:
            writer2.close()

        second_text = raw_second.decode("utf-8", errors="replace")
        self.assertTrue(second_text.startswith("HTTP/1.1 200 Authorized"))
        self.assertIn("already completed", second_text.lower())

        stored = provider_store.load_oauth_tokens("mock-localhost")
        self.assertIsNotNone(stored)
        self.assertEqual(stored["access_token"], "lh-access-lh123")
        disk = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(disk["complete_calls"], 1)

        await asyncio.sleep(0.05)
        self.assertEqual(flow.loopback_servers, [])
        for srv in captured_servers:
            self.assertFalse(srv.is_serving())

    def test_sdk_locator_curated_roots_and_builtin_skill_reference(self) -> None:
        from unittest import mock

        from tobi_harness.plugins.sdk_locate import locate_plugin_sdk_src, plugin_sdk_info
        from tobi_harness.runtime.lazy_context import (
            builtin_skills_dir,
            curated_readonly_context_roots,
        )

        # 1. Source checkout detection
        sdk_root = locate_plugin_sdk_src()
        self.assertIsNotNone(sdk_root)
        self.assertTrue((sdk_root / "tobi_plugin_sdk" / "provider.py").is_file())
        info = plugin_sdk_info()
        self.assertEqual(Path(info["pythonpath"]), sdk_root)
        self.assertIn("provider.py", info["files"])

        # 2. Frozen _MEIPASS bundle detection
        fake_meipass = self.tmp / "fake_meipass"
        fake_pkg = fake_meipass / "tobi_plugin_sdk_src" / "tobi_plugin_sdk"
        fake_pkg.mkdir(parents=True, exist_ok=True)
        (fake_pkg / "__init__.py").write_text("", encoding="utf-8")
        (fake_pkg / "provider.py").write_text("", encoding="utf-8")
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "_MEIPASS", str(fake_meipass), create=True),
        ):
            frozen_root = locate_plugin_sdk_src()
        self.assertEqual(frozen_root, (fake_meipass / "tobi_plugin_sdk_src").resolve())

        # 3. Curated read-only roots expose tobi_plugin_sdk/ for read_file
        allowed_dirs, _ = curated_readonly_context_roots()
        self.assertIn(sdk_root / "tobi_plugin_sdk", allowed_dirs)

        # 4. Self-contained provider-api.md exists next to SKILL.md with key APIs
        ref_doc = builtin_skills_dir() / "tobi-plugin-dev" / "references" / "provider-api.md"
        self.assertTrue(ref_doc.is_file())
        ref_text = ref_doc.read_text(encoding="utf-8")
        for token in (
            "AuthStartResult",
            "callback_host",
            "ResolvedProviderRequest",
            "force_store_false",
            "instructions_from_system",
            "strip_body_keys",
            "tobi plugin sdk-path",
        ):
            self.assertIn(token, ref_text)

    async def test_oauth_callback_page_l10n_escaping_and_security_headers(self) -> None:
        from tobi_harness.providers.oauth_callback_page import (
            prefers_zh,
            render_oauth_callback_html,
        )

        self.assertTrue(prefers_zh("zh-CN,zh;q=0.9,en;q=0.8"))
        self.assertFalse(prefers_zh("en-US,en;q=0.9,zh-CN;q=0.5"))
        self.assertFalse(prefers_zh(None))

        rendered = render_oauth_callback_html(
            status=400,
            title="Err <tag>",
            heading="Heading <tag>",
            message="Bad <script>alert(1)</script> input",
            provider_id="chatgpt-codex",
            zh=True,
        ).decode("utf-8")
        self.assertIn("prefers-color-scheme: dark", rendered)
        self.assertIn('viewBox="0 0 512 512"', rendered)
        self.assertIn("chatgpt-codex", rendered)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertNotIn("&amp;lt;script&amp;gt;", rendered)

        plug_dir = self.tmp / "zh-cb-plug"
        state_file = self.tmp / "zh_cb_state.json"
        _write_tier_a_provider_plugin(
            plug_dir,
            state_file=state_file,
            provider_id="zh-mock-oauth",
            plugin_id="acme/zh-mock-oauth",
        )
        await self._install_and_enable(plug_dir)

        started = await self.kernel.handle_rpc(
            "provider.auth.start",
            {"provider": "zh-mock-oauth", "mode": "oauth_pkce"},
        )
        good_url = f"{started['callback_url']}?" + urllib.parse.urlencode(
            {"code": "zh99", "state": "expected-state-42"}
        )

        def _fetch_zh() -> tuple[int, dict[str, str], str]:
            req = urllib.request.Request(good_url, headers={"Accept-Language": "zh-CN,zh;q=0.9"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                return (
                    resp.status,
                    {k.lower(): v for k, v in resp.headers.items()},
                    resp.read().decode("utf-8"),
                )

        status_code, hdrs, body = await asyncio.to_thread(_fetch_zh)
        self.assertEqual(status_code, 200)
        self.assertIn("授权已完成", body)
        self.assertIn("zh-mock-oauth", body)
        self.assertIn("default-src 'none'", hdrs.get("content-security-policy", ""))
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("cache-control"), "no-store")

    async def test_provider_quota_headers_passive_capture_and_plugin_override(self) -> None:
        from tobi_harness.providers.openai_responses import OpenAIResponsesTransport
        from tobi_harness.providers.quota import (
            clear_provider_response_headers,
            parse_quota_from_headers,
        )
        from tobi_harness.providers.types import ProviderConfig

        clear_provider_response_headers()

        # 1. Pure header parsing: Codex headers + standard rate-limit headers
        codex_q = parse_quota_from_headers(
            {
                "x-codex-plan-type": "pro",
                "x-codex-credits-balance": "42.5",
                "x-codex-primary-used-percent": "25",
                "x-codex-primary-window-minutes": "300",
                "x-codex-primary-reset-after-seconds": "1800",
                "x-codex-secondary-used-percent": "10",
                "x-codex-secondary-window-minutes": "10080",
            },
            provider="codex-test",
            fetched_at=1_700_000_000.0,
        )
        self.assertIsNotNone(codex_q)
        self.assertEqual(codex_q["plan_label"], "pro")
        self.assertEqual(codex_q["note"], "Credits: 42.5")
        self.assertEqual([w["label"] for w in codex_q["windows"]], ["5h", "7d"])
        self.assertEqual(codex_q["windows"][0]["remaining_percent"], 75.0)
        self.assertEqual(codex_q["windows"][0]["reset_at"], 1_700_001_800.0)
        self.assertEqual(codex_q["windows"][1]["remaining_percent"], 90.0)

        rl_q = parse_quota_from_headers(
            {
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": "60",
                "x-ratelimit-reset-requests": "30s",
            },
            provider="std-test",
            fetched_at=1_700_000_000.0,
        )
        self.assertIsNotNone(rl_q)
        self.assertEqual(rl_q["windows"][0]["label"], "Requests")
        self.assertEqual(rl_q["windows"][0]["remaining_percent"], 60.0)
        self.assertEqual(rl_q["windows"][0]["reset_at"], 1_700_000_030.0)

        # 2. Passive header capture during OpenAIResponsesTransport stream + fallback provider.quota
        class _QuotaHeaderHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return None

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                _ = self.rfile.read(length)
                body = (
                    b"event: response.completed\n"
                    b'data: {"type":"response.completed","response":{"id":"r1","status":"completed",'
                    b'"output":[{"type":"message","content":[{"type":"output_text","text":"ok"}]}],'
                    b'"usage":{"input_tokens":5,"output_tokens":2}}}\n\n'
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("x-codex-plan-type", "plus")
                self.send_header("x-codex-primary-used-percent", "20")
                self.send_header("x-codex-primary-window-minutes", "300")
                self.send_header("x-codex-secondary-used-percent", "5")
                self.send_header("x-codex-secondary-window-minutes", "10080")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), _QuotaHeaderHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            tr = OpenAIResponsesTransport(
                ProviderConfig(
                    protocol="openai_responses",
                    model="gpt-6.3-astra",
                    api_base=f"http://127.0.0.1:{srv.server_port}/v1",
                    provider="passive-codex",
                )
            )
            resp = await tr.complete_stream(
                ProviderRequest(model="gpt-6.3-astra", messages=[{"role": "user", "content": "hi"}])
            )
            self.assertEqual(resp.text, "ok")
        finally:
            srv.shutdown()
            srv.server_close()

        passive_res = await self.kernel.handle_rpc("provider.quota", {"provider": "passive-codex"})
        self.assertTrue(passive_res["supported"])
        self.assertEqual(passive_res["source"], "response_headers")
        self.assertEqual(passive_res["plan_label"], "plus")
        self.assertEqual([w["label"] for w in passive_res["windows"]], ["5h", "7d"])
        self.assertEqual(passive_res["windows"][0]["remaining_percent"], 80.0)

        # 3. Plugin ProviderPlugin.get_quota() override + cache + force_refresh + received headers
        plug_dir = self.tmp / "quota-plug"
        pkg_dir = plug_dir / "quota_prov"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        state_file = self.tmp / "quota_state.json"
        (plug_dir / "tobi-plugin.toml").write_text(
            """[plugin]
id = "acme/quota-provider"
name = "Quota Provider"
version = "1.0.0"
description = "Provider plugin testing get_quota"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[[capabilities.providers]]
entry = "quota_prov.plugin:QuotaMockProvider"
provider_id = "passive-codex"
label = "Quota Mock"
mode = "native_adapter"
protocol = "openai_responses"
billing_mode = "subscription"
auth_modes = ["api_key"]
requires_api_key = false

[permissions]
provider_register = true
""",
            encoding="utf-8",
        )
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        (pkg_dir / "plugin.py").write_text(
            f"""from __future__ import annotations

import json
from pathlib import Path
from tobi_plugin_sdk import (
    ProviderPlugin,
    ProviderQuotaRequest,
    ProviderQuotaResult,
    ProviderResolveRequest,
    QuotaWindow,
    ResolvedProviderRequest,
)

STATE_PATH = Path({json.dumps(str(state_file))})


class QuotaMockProvider(ProviderPlugin):
    async def resolve_request(self, req: ProviderResolveRequest) -> ResolvedProviderRequest:
        return ResolvedProviderRequest(protocol="openai_responses", api_base="https://mock.example/v1")

    async def get_quota(self, req: ProviderQuotaRequest) -> ProviderQuotaResult:
        cnt = 0
        if STATE_PATH.exists():
            cnt = int(json.loads(STATE_PATH.read_text(encoding="utf-8")).get("calls", 0))
        cnt += 1
        STATE_PATH.write_text(
            json.dumps({{"calls": cnt, "headers": req.response_headers}}),
            encoding="utf-8",
        )
        return ProviderQuotaResult(
            supported=True,
            plan_label="Plugin Pro",
            windows=[QuotaWindow(label="Monthly", used_percent=30.0)],
            note=f"calls={{cnt}}",
            cache_ttl_s=60,
        )
""",
            encoding="utf-8",
        )
        await self._install_and_enable(plug_dir)

        q1 = await self.kernel.handle_rpc("provider.quota", {"provider": "passive-codex"})
        self.assertTrue(q1["supported"])
        self.assertEqual(q1["source"], "plugin")
        self.assertEqual(q1["plan_label"], "Plugin Pro")
        self.assertEqual(q1["windows"][0]["remaining_percent"], 70.0)
        self.assertEqual(q1["note"], "calls=1")

        # Plugin received the passively captured Codex headers
        state_disk = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(state_disk["headers"].get("x-codex-plan-type"), "plus")

        # Cached hit does not re-invoke plugin
        q2 = await self.kernel.handle_rpc("provider.quota", {"provider": "passive-codex"})
        self.assertEqual(q2["note"], "calls=1")

        # force_refresh=True bypasses cache
        q3 = await self.kernel.handle_rpc(
            "provider.quota", {"provider": "passive-codex", "force_refresh": True}
        )
        self.assertEqual(q3["note"], "calls=2")


if __name__ == "__main__":
    unittest.main()
