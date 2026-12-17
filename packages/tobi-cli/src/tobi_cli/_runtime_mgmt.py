"""CLI management, auth, plugin scaffold, and onboarding handlers."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from . import _runtime as _rt


def _parse_kv_pairs(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        if "=" not in item:
            continue
        k, _, raw_v = item.partition("=")
        k = k.strip()
        if not k:
            continue
        v_str = raw_v.strip()
        try:
            out[k] = json.loads(v_str)
        except ValueError:
            out[k] = v_str
    return out


def _init_plugin_scaffold(target_name: str) -> dict[str, Any]:
    from pathlib import Path

    root = Path(target_name).resolve()
    slug = root.name.lower().replace("_", "-").replace(" ", "-")
    pkg = slug.replace("-", "_")
    root.mkdir(parents=True, exist_ok=True)
    pkg_dir = root / pkg
    pkg_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = root / "tobi-plugin.toml"
    init_path = pkg_dir / "__init__.py"
    plugin_path = pkg_dir / "plugin.py"

    if not manifest_path.exists():
        manifest_path.write_text(
            f"""[plugin]
id = "local/{slug}"
name = "{root.name}"
version = "0.1.0"
description = "Starter Tobi plugin"
license = "Apache-2.0"
tier = "stable"
plugin_api = "1"
python_requires = ">=3.11"
dependencies = ["tobi-plugin-sdk>=1.0,<2.0"]

[capabilities.backend]
entry = "{pkg}.plugin:app"
tools = ["hello"]
commands = ["hello"]

[permissions]
fs_read = false
fs_write = false
network_hosts = []
spawn_subprocesses = false
sandbox_exec = false
rpc_read_thread = false
rpc_write_thread = false
kernel_in_process = false
""",
            encoding="utf-8",
        )
    if not init_path.exists():
        init_path.write_text('"""Starter Tobi plugin package."""\n', encoding="utf-8")
    if not plugin_path.exists():
        plugin_path.write_text(
            f'''"""Starter Stable Tier plugin for Tobi."""

from __future__ import annotations

from tobi_plugin_sdk import PluginApp, ToolResult

app = PluginApp()


@app.tool(
    name="hello",
    description="Say hello from the {slug} plugin.",
    input_schema={{"type": "object", "properties": {{"name": {{"type": "string"}}}}}},
)
async def hello_tool(ctx, args: dict) -> ToolResult:
    target = args.get("name") or "world"
    return ToolResult(ok=True, output=f"Hello, {{target}}!")


@app.command(name="hello", description="Run the starter /hello plugin command.")
async def hello_cmd(ctx, args: str = "") -> dict:
    target = args.strip() or "world"
    return {{"kind": "message", "output": f"Hello from {slug}, {{target}}!"}}
''',
            encoding="utf-8",
        )
    return {
        "initialized": True,
        "path": str(root),
        "plugin_id": f"local/{slug}",
        "files": [str(manifest_path), str(init_path), str(plugin_path)],
    }


async def _cmd_management(args: argparse.Namespace) -> int:
    action = getattr(args, "action", "list")
    rest = list(getattr(args, "rest", []) or [])

    if args.command == "plugin" and action == "init":
        target = rest[0] if rest else "tobi-starter-plugin"
        result = _init_plugin_scaffold(target)
        sys.stdout.write(json.dumps(result, indent=2, default=str) + "\n")
        return 0

    if args.command == "plugin" and action == "sdk-path":
        from tobi_harness.plugins.sdk_locate import plugin_sdk_info

        try:
            info = plugin_sdk_info()
        except FileNotFoundError as exc:
            sys.stderr.write(f"{exc}\n")
            return 1
        if getattr(args, "json", False):
            sys.stdout.write(json.dumps(info, indent=2) + "\n")
        else:
            sys.stdout.write(f"{info['pythonpath']}\n")
        return 0

    if args.command == "daemon" and action == "logs":
        from pathlib import Path

        try:
            from tobi_harness.paths import daemon_log_path

            log_file = daemon_log_path()
        except Exception:  # noqa: BLE001
            log_file = Path.home() / ".tobi" / "run" / "daemon.log"
        n_lines = max(1, int(getattr(args, "lines", 100) or 100))
        if log_file.exists():
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-n_lines:]
        else:
            lines = []
        if getattr(args, "json", False):
            sys.stdout.write(
                json.dumps({"log_path": str(log_file), "lines": lines}, indent=2) + "\n"
            )
        else:
            sys.stdout.write("\n".join(lines) + ("\n" if lines else "(no daemon logs)\n"))
        return 0

    client, _ = await _rt._open_client(args)
    try:
        if args.command == "mcp":
            method = {"list": "mcp.list", "status": "mcp.list"}.get(action, "command.execute")
            if method == "command.execute":
                result = await client.call(
                    "command.execute",
                    {"command": "mcp", "args": f"{action} {' '.join(rest)}".strip()},
                )
            else:
                result = await client.call(method, {})
        elif args.command == "plugin":
            if action == "list":
                result = await client.call("plugin.list", {})
            elif action == "reload":
                result = await client.call("plugin.reload", {})
            elif action == "install":
                params: dict[str, Any] = {
                    "accepted_permissions": bool(getattr(args, "accepted_permissions", False)),
                }
                if getattr(args, "local_path", None):
                    params["local_path"] = args.local_path
                elif getattr(args, "url", None):
                    params["url"] = args.url
                elif rest:
                    target = rest[0]
                    if (
                        target.startswith((".", "/", "~"))
                        or (len(target) > 1 and target[1] == ":")
                        or os.path.exists(target)
                    ):
                        params["local_path"] = target
                    elif "://" in target:
                        params["url"] = target
                    else:
                        params["plugin_id"] = target
                if getattr(args, "source", None):
                    params["source"] = args.source
                if getattr(args, "version", None):
                    params["version"] = args.version
                result = await client.call("plugin.install", params)
            elif action in ("uninstall", "enable", "disable"):
                if not rest:
                    sys.stderr.write(f"usage: tobi plugin {action} <plugin_id>\n")
                    return 2
                result = await client.call(f"plugin.{action}", {"plugin_id": rest[0]})
            elif action == "configure":
                if not rest:
                    sys.stderr.write("usage: tobi plugin configure <plugin_id> key=value ...\n")
                    return 2
                kv_items = list(getattr(args, "settings_kv", []) or []) + rest[1:]
                result = await client.call(
                    "plugin.configure",
                    {"plugin_id": rest[0], "settings": _parse_kv_pairs(kv_items)},
                )
            else:
                result = {}
        elif args.command == "marketplace":
            if action == "sources":
                result = await client.call("marketplace.source.list", {})
            elif action == "add":
                if len(rest) < 2:
                    sys.stderr.write(
                        "usage: tobi marketplace add <alias> <url> [--branch <branch>]\n"
                    )
                    return 2
                result = await client.call(
                    "marketplace.source.add",
                    {
                        "alias": rest[0],
                        "url": rest[1],
                        "branch": getattr(args, "branch", "main"),
                    },
                )
            elif action == "remove":
                if not rest:
                    sys.stderr.write("usage: tobi marketplace remove <alias>\n")
                    return 2
                result = await client.call("marketplace.source.remove", {"alias": rest[0]})
            elif action == "sync":
                sync_params: dict[str, Any] = {}
                if rest:
                    sync_params["alias"] = rest[0]
                result = await client.call("marketplace.sync", sync_params)
            elif action == "search":
                search_params: dict[str, Any] = {"limit": int(getattr(args, "limit", 20) or 20)}
                if rest:
                    search_params["query"] = " ".join(rest)
                if getattr(args, "capability", None):
                    search_params["capability"] = args.capability
                if getattr(args, "trust_tier", None):
                    search_params["trust_tier"] = args.trust_tier
                if getattr(args, "source", None):
                    search_params["source"] = args.source
                result = await client.call("marketplace.search", search_params)
            elif action == "detail":
                if not rest:
                    sys.stderr.write("usage: tobi marketplace detail <plugin_id>\n")
                    return 2
                detail_params: dict[str, Any] = {"plugin_id": rest[0]}
                if getattr(args, "source", None):
                    detail_params["source"] = args.source
                result = await client.call("marketplace.detail", detail_params)
            else:
                result = {}
        elif args.command in ("automation", "automations"):
            ws_arg = getattr(args, "workspace", None)
            if action == "list":
                p: dict[str, Any] = {}
                if ws_arg:
                    p["workspace_root"] = ws_arg
                result = await client.call("automation.list", p)
            elif action == "run":
                if not rest:
                    sys.stderr.write("usage: tobi automation run <automation_id>\n")
                    return 2
                p = {"automation_id": rest[0], "trigger_type": "manual"}
                if ws_arg:
                    p["workspace_root"] = ws_arg
                if getattr(args, "mode", None):
                    p["mode"] = args.mode
                result = await client.call("automation.run.trigger", p)
            elif action in ("enable", "disable"):
                if not rest:
                    sys.stderr.write(f"usage: tobi automation {action} <automation_id>\n")
                    return 2
                p = {"automation_id": rest[0]}
                if ws_arg:
                    p["workspace_root"] = ws_arg
                result = await client.call(f"automation.{action}", p)
            elif action == "trust":
                if not rest:
                    sys.stderr.write(
                        "usage: tobi automation trust <automation_id> [--sha256 <hash>]\n"
                    )
                    return 2
                sha_val = getattr(args, "sha256", None)
                if not sha_val:
                    get_params: dict[str, Any] = {"automation_id": rest[0]}
                    if ws_arg:
                        get_params["workspace_root"] = ws_arg
                    info = await client.call("automation.get", get_params)
                    auto_obj = info.get("automation") if isinstance(info, dict) else {}
                    sha_val = (auto_obj or {}).get("sha256") or ""
                p = {"automation_id": rest[0], "sha256": sha_val}
                if ws_arg:
                    p["workspace_root"] = ws_arg
                result = await client.call("automation.trust", p)
            elif action == "runs":
                p = {}
                if rest:
                    p["automation_id"] = rest[0]
                if getattr(args, "status", None):
                    p["status"] = args.status
                if ws_arg:
                    p["workspace_root"] = ws_arg
                result = await client.call("automation.run.list", p)
            elif action == "apply":
                if not rest:
                    sys.stderr.write(
                        "usage: tobi automation apply <run_id> [--policy merge|patch|cherry_pick]\n"
                    )
                    return 2
                result = await client.call(
                    "automation.run.apply",
                    {"run_id": rest[0], "policy": getattr(args, "policy", "merge")},
                )
            elif action == "discard":
                if not rest:
                    sys.stderr.write("usage: tobi automation discard <run_id>\n")
                    return 2
                result = await client.call("automation.run.discard", {"run_id": rest[0]})
            elif action == "logs":
                if not rest:
                    sys.stderr.write("usage: tobi automation logs <run_id>\n")
                    return 2
                run_detail = await client.call("automation.run.get", {"run_id": rest[0]})
                n_lines = max(1, int(getattr(args, "lines", 100) or 100))
                if not getattr(args, "json", False) and isinstance(run_detail, dict):
                    logs_list = run_detail.get("logs") or run_detail.get("items") or []
                    if isinstance(logs_list, list) and logs_list:
                        for entry in logs_list[-n_lines:]:
                            sys.stdout.write(
                                (
                                    entry
                                    if isinstance(entry, str)
                                    else json.dumps(entry, default=str)
                                )
                                + "\n"
                            )
                        return 0
                result = run_detail
            else:
                result = {}
        elif args.command == "daemon":
            if action == "install":
                result = await client.call(
                    "daemon.install",
                    {"auto_start": bool(getattr(args, "auto_start", True))},
                )
            elif action in ("uninstall", "start", "stop", "status"):
                result = await client.call(f"daemon.{action}", {})
            else:
                result = {}
        else:
            result = {}
        sys.stdout.write(json.dumps(result, indent=2, default=str) + "\n")
        return 0
    finally:
        await client.close()


async def _cmd_auth(args: argparse.Namespace) -> int:
    from tobi_harness.providers import (
        PROVIDER_PRESETS,
        delete_credential,
        list_configured_providers,
        remove_provider_config,
        save_provider_config,
    )

    from .wizard import format_provider_status, run_provider_wizard

    action = "login" if args.command == "connect" else getattr(args, "action", "status")
    ws = _rt._workspace_root()
    as_json = bool(getattr(args, "json", False))

    if action == "status":
        status = list_configured_providers(workspace_root=ws)
        if as_json:
            sys.stdout.write(json.dumps(status, indent=2, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(format_provider_status(status) + "\n")
        return 0

    if action == "models":
        from dataclasses import asdict

        from tobi_harness.providers import (
            fetch_provider_models,
            load_config,
            load_credentials,
        )

        cfg = load_config(workspace_root=ws, scope="effective")
        creds = load_credentials()
        target_p = getattr(args, "provider", None) or cfg.get("default_provider")
        provs = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
        entry = provs.get(target_p) if target_p and isinstance(provs.get(target_p), dict) else {}
        preset = PROVIDER_PRESETS.get(target_p) if target_p else None
        proto = (
            getattr(args, "protocol", None)
            or entry.get("protocol")
            or (preset.protocol if preset else "openai_chat")
        )
        base = (
            getattr(args, "api_base", None)
            or entry.get("api_base")
            or (preset.api_base if preset else "")
        )
        key = (
            getattr(args, "api_key", None)
            or (creds.get(target_p, "") if target_p else "")
            or str(entry.get("api_key") or "")
        )
        models, err = fetch_provider_models(protocol=proto, api_base=base, api_key=key)
        if as_json:
            sys.stdout.write(
                json.dumps(
                    {
                        "provider": target_p,
                        "protocol": proto,
                        "api_base": base,
                        "models": [asdict(m) for m in models],
                        "error": err,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
                + "\n"
            )
        elif models:
            sys.stdout.write(f"Models from {target_p or base} ({len(models)}):\n")
            for m in models:
                sys.stdout.write(f"  - {m.id}\n")
        else:
            sys.stderr.write(f"Failed to fetch models ({err or 'empty list'}).\n")
            return 1
        return 0

    if action == "pricing":
        from tobi_harness.providers import (
            load_config,
            refresh_pricing_cache,
            resolve_or_fetch_pricing,
        )

        cfg = load_config(workspace_root=ws, scope="effective")
        target_model = (
            getattr(args, "provider", None)
            or getattr(args, "model", None)
            or cfg.get("default_model")
        )
        count, info = refresh_pricing_cache()
        payload: dict[str, Any] = {"entries_refreshed": count, "info": info}
        if target_model:
            rates, src, _ = resolve_or_fetch_pricing(
                target_model, fetch_remote=False, workspace_root=ws
            )
            payload["model"] = target_model
            payload["source"] = src
            payload["rates"] = rates.model_dump()
        if as_json:
            sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(f"Pricing cache refresh: {count} models ({info})\n")
            if target_model:
                r = payload["rates"]
                sys.stdout.write(
                    f"Model {target_model} [{payload['source']}]: "
                    f"uncached=${r['p_uncached']}/M cached=${r['p_cached']}/M "
                    f"write=${r['p_cache_write']}/M output=${r['p_output']}/M\n"
                )
        return 0

    if action == "logout":
        provider = getattr(args, "provider", None)
        clear_all = bool(getattr(args, "all", False))
        remove_cfg = bool(getattr(args, "remove_config", False))
        if not provider and not clear_all:
            sys.stderr.write("usage: tobi auth logout <provider> [--remove-config] | --all\n")
            return 2
        if remove_cfg and provider:
            removed = remove_provider_config(provider, remove_credential=True, workspace_root=ws)
        else:
            removed = delete_credential(None if clear_all else provider)
        payload = {"action": "logout", "provider": provider or "all", "removed": removed}
        if as_json:
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        else:
            sys.stdout.write(
                f"Removed credentials for {payload['provider']} (removed={removed}).\n"
            )
        return 0

    # login / connect
    provider = getattr(args, "provider", None)
    api_key = getattr(args, "api_key", None)
    api_base = getattr(args, "api_base", None)
    protocol = getattr(args, "protocol", None)
    model = getattr(args, "model", None)
    profile = getattr(args, "profile", None)
    billing_mode = getattr(args, "billing_mode", None)
    set_default = bool(getattr(args, "set_default", True))

    if api_key is not None or api_base is not None or protocol is not None:
        if not provider:
            sys.stderr.write(
                "usage: tobi auth login <provider> --api-key <key> [--api-base <url>] [--protocol <proto>]\n"
            )
            return 2
        preset = PROVIDER_PRESETS.get(provider)
        eff_proto = protocol or (preset.protocol if preset else "openai_chat")
        eff_base = api_base or (preset.api_base if preset else "")
        if not eff_base:
            sys.stderr.write(f"error: --api-base is required for custom provider {provider!r}\n")
            return 2
        saved = save_provider_config(
            provider,
            protocol=eff_proto,
            api_base=eff_base,
            default_model=model or (preset.default_model if preset else ""),
            profile=profile or (preset.profile if preset else None),
            billing_mode=billing_mode or (preset.billing_mode if preset else None),
            api_key=api_key,
            set_default=set_default,
            scope="user",
            workspace_root=ws,
        )
        if as_json:
            sys.stdout.write(json.dumps({"action": "login", "saved": saved}, indent=2) + "\n")
        else:
            sys.stdout.write(
                f"Saved provider '{saved['name']}' (protocol={saved['protocol']}, "
                f"api_base={saved['api_base']}, default={set_default}).\n"
            )
        return 0

    if not sys.stdin.isatty() and as_json:
        sys.stderr.write("error: pass --api-key/--api-base for non-interactive login\n")
        return 2

    saved_wizard = run_provider_wizard(preset=provider, workspace_root=ws)
    if saved_wizard is None:
        return 1
    if as_json:
        sys.stdout.write(json.dumps({"action": "login", "saved": saved_wizard}, indent=2) + "\n")
    return 0


def _maybe_first_run_onboarding(args: argparse.Namespace) -> None:
    """Offer interactive provider setup on a clean TTY start when nothing is configured."""
    if (
        getattr(args, "print_prompt", None) is not None
        or getattr(args, "bare", False)
        or getattr(args, "stdio_rpc", False)
        or getattr(args, "continue_session", False)
        or getattr(args, "resume", None) is not None
        or os.environ.get("TOBI_SKIP_ONBOARDING")
    ):
        return
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return
    except Exception:  # noqa: BLE001
        return
    try:
        from tobi_harness.providers import resolve_provider_config

        if (
            resolve_provider_config(
                model=getattr(args, "model", None) or "",
                provider=getattr(args, "provider", None),
                workspace_root=_rt._workspace_root(),
            )
            is not None
        ):
            return
        sys.stdout.write(
            "\nNo LLM provider configured yet. Launch guided provider setup now? [Y/n] "
        )
        sys.stdout.flush()
        ans = input().strip().lower()
        if ans in ("", "y", "yes"):
            from .wizard import run_provider_wizard

            run_provider_wizard(
                preset=getattr(args, "provider", None),
                workspace_root=_rt._workspace_root(),
            )
    except (EOFError, KeyboardInterrupt, ImportError):
        return
