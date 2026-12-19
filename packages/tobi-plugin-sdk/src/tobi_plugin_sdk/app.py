"""``PluginApp`` decorator surface for authoring Tobi Stable Tier plugins."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from .models import (
    LIFECYCLE_EVENTS,
    CommandContext,
    CommandDefinition,
    CommandResult,
    EventContext,
    MentionContent,
    MentionContext,
    MentionDefinition,
    MentionItem,
    PluginUiSlot,
    RpcContext,
    RunDeliveryPayload,
    SettingsGroup,
    SinkContext,
    SinkDefinition,
    SinkResult,
    SlotMode,
    ToolContext,
    ToolDefinition,
    ToolResult,
    TriggerDefinition,
    UiActionEvent,
    ViewContext,
    ViewDefinition,
    normalize_slot_path,
)
from .sandbox import SandboxBackend
from .ui import PluginUiTree, UiActionResponse

HandlerFn = Callable[..., Any]


@dataclass
class RegisteredTool:
    definition: ToolDefinition
    handler: HandlerFn


@dataclass
class RegisteredCommand:
    definition: CommandDefinition
    handler: HandlerFn


@dataclass
class RegisteredRpc:
    method: str
    handler: HandlerFn


@dataclass
class RegisteredView:
    definition: ViewDefinition
    render_handler: HandlerFn
    action_handler: HandlerFn | None = None


@dataclass
class RegisteredSandboxBackend:
    backend_id: str
    target: type[SandboxBackend] | SandboxBackend | Callable[..., SandboxBackend]


@dataclass
class RegisteredTrigger:
    definition: TriggerDefinition
    handler: HandlerFn | None = None


@dataclass
class RegisteredSink:
    definition: SinkDefinition
    handler: HandlerFn


@dataclass
class RegisteredMentionProvider:
    definition: MentionDefinition
    search_handler: HandlerFn
    resolve_handler: HandlerFn | None = None


def _normalize_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    if schema is None:
        return {"type": "object", "properties": {}}
    return dict(schema)


_MODE_TWO_ARGS = 0
_MODE_CTX_ONLY = 1
_MODE_PAYLOAD_ONLY = 2
_MODE_ZERO_ARGS = 3

_HANDLER_MODE_CACHE: WeakKeyDictionary[Any, int] = WeakKeyDictionary()
_SINK_DICT_CACHE: WeakKeyDictionary[Any, bool] = WeakKeyDictionary()


def _compute_handler_mode(fn: HandlerFn) -> int:
    sig = inspect.signature(fn)
    params = [
        p
        for p in sig.parameters.values()
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
    if len(params) >= 2 or has_varargs:
        return _MODE_TWO_ARGS
    if len(params) == 1:
        p0 = params[0]
        ann_name = getattr(p0.annotation, "__name__", str(p0.annotation))
        if p0.name in ("ctx", "context") or "Context" in ann_name:
            return _MODE_CTX_ONLY
        return _MODE_PAYLOAD_ONLY
    return _MODE_ZERO_ARGS


def _get_handler_mode(fn: HandlerFn) -> int:
    try:
        mode = _HANDLER_MODE_CACHE.get(fn)
    except TypeError:
        return _compute_handler_mode(fn)
    if mode is None:
        mode = _compute_handler_mode(fn)
        try:
            _HANDLER_MODE_CACHE[fn] = mode
        except TypeError:
            pass
    return mode


def _sink_wants_dict(fn: HandlerFn) -> bool:
    try:
        cached = _SINK_DICT_CACHE.get(fn)
    except TypeError:
        cached = None
    if cached is not None:
        return cached
    sig = inspect.signature(fn)
    params = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    target_param = params[1] if len(params) >= 2 else (params[0] if params else None)
    wants = False
    if target_param is not None:
        ann_str = str(target_param.annotation)
        if target_param.annotation is dict or "dict[" in ann_str or "Mapping" in ann_str:
            wants = True
    try:
        _SINK_DICT_CACHE[fn] = wants
    except TypeError:
        pass
    return wants


async def invoke_adapted(fn: HandlerFn, ctx: Any, payload: Any) -> Any:
    """Invoke a sync or async plugin handler supporting flexible signatures.

    Supported shapes:
      * ``(ctx, payload)`` — canonical SDK signature
      * ``(ctx)`` — context-only handlers
      * ``(payload)`` — payload-only handlers
      * ``()`` — zero-argument handlers
    """
    mode = _get_handler_mode(fn)
    if mode == _MODE_TWO_ARGS:
        res = fn(ctx, payload)
    elif mode == _MODE_CTX_ONLY:
        res = fn(ctx)
    elif mode == _MODE_PAYLOAD_ONLY:
        res = fn(payload)
    else:
        res = fn()

    if inspect.isawaitable(res):
        return await res
    return res


def coerce_tool_result(raw: Any) -> ToolResult:
    if isinstance(raw, ToolResult):
        return raw
    if isinstance(raw, dict):
        return ToolResult.model_validate(raw)
    if raw is None:
        return ToolResult(ok=True, output="")
    return ToolResult(ok=True, output=str(raw))


def coerce_command_result(raw: Any) -> CommandResult:
    if isinstance(raw, CommandResult):
        return raw
    if isinstance(raw, dict):
        return CommandResult.model_validate(raw)
    if raw is None:
        return CommandResult(ok=True, output="")
    return CommandResult(ok=True, output=str(raw))


def coerce_sink_result(raw: Any) -> SinkResult:
    if isinstance(raw, SinkResult):
        return raw
    if isinstance(raw, dict):
        return SinkResult.model_validate(raw)
    if isinstance(raw, bool):
        return SinkResult(ok=raw)
    if raw is None:
        return SinkResult(ok=True, message="delivered")
    return SinkResult(ok=True, message=str(raw))


def coerce_mention_items(raw: Any, *, prefix: str = "") -> list[MentionItem]:
    if raw is None:
        return []
    out: list[MentionItem] = []
    for entry in raw:
        if isinstance(entry, MentionItem):
            item = entry
        elif isinstance(entry, dict):
            item = MentionItem.model_validate(entry)
        else:
            item = MentionItem(id=str(entry), label=str(entry))
        if prefix and not item.prefix:
            item = item.model_copy(update={"prefix": prefix})
        out.append(item)
    return out


def coerce_mention_content(
    raw: Any, *, item_id: str = "", default_label: str = ""
) -> MentionContent:
    if isinstance(raw, MentionContent):
        return raw
    if isinstance(raw, dict):
        data = dict(raw)
        if item_id and not data.get("id"):
            data["id"] = item_id
        if not data.get("label"):
            data["label"] = default_label or data.get("id", "")
        if "text" not in data and "content" in data:
            data["text"] = str(data["content"])
        return MentionContent.model_validate(data)
    return MentionContent(
        id=item_id,
        label=default_label or item_id,
        text="" if raw is None else str(raw),
    )


def coerce_ui_tree(raw: Any, *, view_id: str = "") -> PluginUiTree:
    if isinstance(raw, PluginUiTree):
        if view_id and not raw.view_id:
            return raw.model_copy(update={"view_id": view_id})
        return raw
    if isinstance(raw, dict):
        data = dict(raw)
        if view_id and not data.get("view_id"):
            data["view_id"] = view_id
        return PluginUiTree.model_validate(data)
    raise TypeError(f"View handler must return PluginUiTree or dict, got {type(raw).__name__}")


def coerce_ui_action_response(raw: Any, *, view_id: str = "") -> UiActionResponse:
    if raw is None:
        return UiActionResponse(tree=None, effects=[])
    if isinstance(raw, UiActionResponse):
        return raw
    if isinstance(raw, PluginUiTree):
        return UiActionResponse(tree=coerce_ui_tree(raw, view_id=view_id), effects=[])
    if isinstance(raw, dict):
        if "root" in raw and "tree" not in raw:
            return UiActionResponse(tree=coerce_ui_tree(raw, view_id=view_id), effects=[])
        return UiActionResponse.model_validate(raw)
    raise TypeError(
        f"View on_action handler must return PluginUiTree, UiActionResponse, or None; got {type(raw).__name__}"
    )


class PluginApp:
    """Declarative plugin container registered via ``[capabilities.backend].entry``."""

    def __init__(
        self,
        plugin_id: str | None = None,
        *,
        name: str | None = None,
        version: str | None = None,
    ) -> None:
        self.plugin_id = plugin_id
        self.name = name
        self.version = version
        self.tools: dict[str, RegisteredTool] = {}
        self.commands: dict[str, RegisteredCommand] = {}
        self.command_aliases: dict[str, str] = {}
        self.rpcs: dict[str, RegisteredRpc] = {}
        self.sandbox_backends: dict[str, RegisteredSandboxBackend] = {}
        self.views: dict[str, RegisteredView] = {}
        self.triggers: dict[str, RegisteredTrigger] = {}
        self.sinks: dict[str, RegisteredSink] = {}
        self.mention_providers: dict[str, RegisteredMentionProvider] = {}
        self.event_handlers: dict[str, list[HandlerFn]] = {}
        self._startup_hooks: list[Callable[..., Any]] = []
        self._shutdown_hooks: list[Callable[..., Any]] = []

    # -- Decorators ----------------------------------------------------------

    def tool(
        self,
        name: str | None = None,
        description: str = "",
        input_schema: dict[str, Any] | None = None,
    ) -> Callable[[HandlerFn], HandlerFn]:
        """Register an async (or sync) tool handler."""

        def decorator(fn: HandlerFn) -> HandlerFn:
            tool_name = name or fn.__name__
            doc = description or (inspect.getdoc(fn) or "")
            defn = ToolDefinition(
                name=tool_name,
                description=doc,
                input_schema=_normalize_schema(input_schema),
            )
            self.tools[tool_name] = RegisteredTool(definition=defn, handler=fn)
            return fn

        return decorator

    def command(
        self,
        name: str | None = None,
        description: str = "",
        args_schema: dict[str, Any] | None = None,
        aliases: tuple[str, ...] | list[str] = (),
    ) -> Callable[[HandlerFn], HandlerFn]:
        """Register a server slash command surfaced via ``command.list`` / ``command.execute``."""

        def decorator(fn: HandlerFn) -> HandlerFn:
            cmd_name = (name or fn.__name__).lstrip("/")
            doc = description or (inspect.getdoc(fn) or "")
            clean_aliases = [a.lstrip("/") for a in aliases if a]
            defn = CommandDefinition(
                name=cmd_name,
                description=doc,
                args_schema=args_schema,
                aliases=clean_aliases,
            )
            self.commands[cmd_name] = RegisteredCommand(definition=defn, handler=fn)
            for alias in clean_aliases:
                self.command_aliases[alias] = cmd_name
            return fn

        return decorator

    def rpc(self, method: str | None = None) -> Callable[[HandlerFn], HandlerFn]:
        """Register a handler under ``ext.<publisher>.<name>.<method>``."""

        def decorator(fn: HandlerFn) -> HandlerFn:
            rpc_name = (method or fn.__name__).strip()
            self.rpcs[rpc_name] = RegisteredRpc(method=rpc_name, handler=fn)
            return fn

        return decorator

    def sandbox_backend(self, backend_id: str | None = None) -> Callable[[Any], Any]:
        """Register a :class:`SandboxBackend` class or factory."""

        def decorator(target: Any) -> Any:
            bid = backend_id or getattr(target, "backend_id", "") or getattr(target, "__name__", "")
            if not bid:
                raise ValueError("sandbox_backend requires a non-empty backend_id")
            if isinstance(target, type) and not getattr(target, "backend_id", ""):
                target.backend_id = bid
            self.sandbox_backends[bid] = RegisteredSandboxBackend(backend_id=bid, target=target)
            return target

        return decorator

    def view(
        self,
        view_id: str,
        slot: PluginUiSlot = "inspector_tab",
        *,
        title: str | None = None,
        icon: str | None = None,
        default_pinned: bool = False,
        settings_group: SettingsGroup = "plugins",
        slot_mode: SlotMode = "list",
        slot_key: str | None = None,
        order: int = 100,
    ) -> Callable[[Any], Any]:
        """Register a Declarative UI view (class with ``render``/``on_action`` or render function)."""
        normalize_slot_path(slot)

        def decorator(target: Any) -> Any:
            if isinstance(target, type):
                instance = target()
                render_fn = instance.render
                action_fn = getattr(instance, "on_action", None)
                defn = ViewDefinition(
                    view_id=view_id,
                    slot=slot,
                    title=title,
                    icon=icon,
                    has_action_handler=callable(action_fn),
                    default_pinned=default_pinned,
                    settings_group=settings_group,
                    slot_mode=slot_mode,
                    slot_key=slot_key,
                    order=order,
                )
                self.views[view_id] = RegisteredView(
                    definition=defn,
                    render_handler=render_fn,
                    action_handler=action_fn if callable(action_fn) else None,
                )
                return target

            defn = ViewDefinition(
                view_id=view_id,
                slot=slot,
                title=title,
                icon=icon,
                has_action_handler=False,
                default_pinned=default_pinned,
                settings_group=settings_group,
                slot_mode=slot_mode,
                slot_key=slot_key,
                order=order,
            )
            reg = RegisteredView(definition=defn, render_handler=target, action_handler=None)
            self.views[view_id] = reg

            def on_action(action_fn: HandlerFn) -> HandlerFn:
                reg.action_handler = action_fn
                reg.definition.has_action_handler = True
                return action_fn

            target.on_action = on_action  # type: ignore[attr-defined]
            return target

        return decorator

    def view_action(self, view_id: str) -> Callable[[HandlerFn], HandlerFn]:
        """Attach an ``on_action`` handler to a previously registered function view."""

        def decorator(fn: HandlerFn) -> HandlerFn:
            if view_id not in self.views:
                raise KeyError(f"Unknown view_id {view_id!r} for @app.view_action")
            reg = self.views[view_id]
            reg.action_handler = fn
            reg.definition.has_action_handler = True
            return fn

        return decorator

    def on_startup(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        self._startup_hooks.append(fn)
        return fn

    def on_shutdown(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        self._shutdown_hooks.append(fn)
        return fn

    def register_trigger(
        self,
        event_type: str,
        *,
        title: str = "",
        description: str = "",
        payload_schema: dict[str, Any] | None = None,
        handler: HandlerFn | None = None,
    ) -> TriggerDefinition:
        clean = event_type.strip()
        if not clean:
            raise ValueError("Trigger event_type must be non-empty")
        defn = TriggerDefinition(
            event_type=clean,
            title=title or clean,
            description=description,
            payload_schema=_normalize_schema(payload_schema),
        )
        self.triggers[clean] = RegisteredTrigger(definition=defn, handler=handler)
        return defn

    def trigger(
        self,
        event_type: str,
        *,
        title: str = "",
        description: str = "",
        payload_schema: dict[str, Any] | None = None,
    ) -> Callable[[HandlerFn], HandlerFn]:
        """Register an automation trigger event source."""

        def decorator(fn: HandlerFn) -> HandlerFn:
            doc = description or (inspect.getdoc(fn) or "")
            self.register_trigger(
                event_type,
                title=title or event_type,
                description=doc,
                payload_schema=payload_schema,
                handler=fn,
            )
            return fn

        return decorator

    def sink(
        self,
        sink_id: str | None = None,
        *,
        title: str = "",
        description: str = "",
        config_schema: dict[str, Any] | None = None,
    ) -> Callable[[HandlerFn], HandlerFn]:
        """Register an automation delivery sink handler."""

        def decorator(fn: HandlerFn) -> HandlerFn:
            sid = (sink_id or fn.__name__).strip()
            if not sid:
                raise ValueError("Sink sink_id must be non-empty")
            doc = description or (inspect.getdoc(fn) or "")
            defn = SinkDefinition(
                sink_id=sid,
                title=title or sid,
                description=doc,
                config_schema=_normalize_schema(config_schema),
            )
            self.sinks[sid] = RegisteredSink(definition=defn, handler=fn)
            return fn

        return decorator

    def mention_provider(
        self,
        prefix: str,
        *,
        title: str = "",
        description: str = "",
        icon: str = "alternate_email",
    ) -> Callable[[Any], Any]:
        """Register an ``@prefix:`` mention provider (class or search function)."""
        clean_prefix = prefix.strip().lstrip("@").lower()
        if not clean_prefix:
            raise ValueError("mention_provider requires a non-empty prefix")

        def decorator(target: Any) -> Any:
            if isinstance(target, type):
                instance = target()
                search_fn = instance.search
                resolve_fn = getattr(instance, "resolve", None)
                doc = description or (inspect.getdoc(target) or "")
                defn = MentionDefinition(
                    prefix=clean_prefix,
                    title=title or clean_prefix,
                    description=doc,
                    icon=icon,
                    has_resolver=callable(resolve_fn),
                )
                self.mention_providers[clean_prefix] = RegisteredMentionProvider(
                    definition=defn,
                    search_handler=search_fn,
                    resolve_handler=resolve_fn if callable(resolve_fn) else None,
                )
                return target

            doc = description or (inspect.getdoc(target) or "")
            defn = MentionDefinition(
                prefix=clean_prefix,
                title=title or clean_prefix,
                description=doc,
                icon=icon,
                has_resolver=False,
            )
            reg = RegisteredMentionProvider(
                definition=defn,
                search_handler=target,
                resolve_handler=None,
            )
            self.mention_providers[clean_prefix] = reg

            def on_resolve(resolve_fn: HandlerFn) -> HandlerFn:
                reg.resolve_handler = resolve_fn
                reg.definition.has_resolver = True
                return resolve_fn

            target.on_resolve = on_resolve  # type: ignore[attr-defined]
            return target

        return decorator

    def mention_resolver(self, prefix: str) -> Callable[[HandlerFn], HandlerFn]:
        """Attach a ``resolve`` handler to a previously registered function mention provider."""
        clean_prefix = prefix.strip().lstrip("@").lower()

        def decorator(fn: HandlerFn) -> HandlerFn:
            if clean_prefix not in self.mention_providers:
                raise KeyError(f"Unknown mention prefix {clean_prefix!r} for @app.mention_resolver")
            reg = self.mention_providers[clean_prefix]
            reg.resolve_handler = fn
            reg.definition.has_resolver = True
            return fn

        return decorator

    def on_event(self, *event_names: str) -> Callable[[HandlerFn], HandlerFn]:
        """Register a read-only lifecycle event listener on the plugin host bus.

        Supported event names (``LIFECYCLE_EVENTS``):
        ``turn.started``, ``turn.completed``, ``turn.error``,
        ``approval.requested``, ``question.requested``, ``tool.after``,
        or ``"*"`` (all supported lifecycle events).
        """
        targets = [str(e).strip() for e in event_names if str(e).strip()] or ["*"]
        for ev in targets:
            if ev != "*" and ev not in LIFECYCLE_EVENTS:
                allowed = ", ".join(sorted(LIFECYCLE_EVENTS))
                raise ValueError(
                    f"Unknown lifecycle event {ev!r}; expected '*' or one of: {allowed}"
                )

        def decorator(fn: HandlerFn) -> HandlerFn:
            for ev in targets:
                self.event_handlers.setdefault(ev, []).append(fn)
            return fn

        return decorator

    # -- Direct invocation helpers (for unit testing plugins directly) -------

    async def call_tool(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        ctx: ToolContext | None = None,
    ) -> ToolResult:
        if tool_name not in self.tools:
            raise KeyError(f"Unknown tool: {tool_name!r}")
        reg = self.tools[tool_name]
        call_ctx = ctx or ToolContext(plugin_id=self.plugin_id or "", tool_name=tool_name)
        raw = await invoke_adapted(reg.handler, call_ctx, dict(args or {}))
        return coerce_tool_result(raw)

    async def call_command(
        self,
        command: str,
        args: str | dict[str, Any] = "",
        ctx: CommandContext | None = None,
    ) -> CommandResult:
        cmd_name = self.command_aliases.get(command.lstrip("/"), command.lstrip("/"))
        if cmd_name not in self.commands:
            raise KeyError(f"Unknown command: {command!r}")
        reg = self.commands[cmd_name]
        call_ctx = ctx or CommandContext(
            plugin_id=self.plugin_id or "",
            command=cmd_name,
            args=args if isinstance(args, str) else "",
            parsed_args=args if isinstance(args, dict) else {},
        )
        raw = await invoke_adapted(reg.handler, call_ctx, args)
        return coerce_command_result(raw)

    async def call_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        ctx: RpcContext | None = None,
    ) -> Any:
        if method not in self.rpcs:
            raise KeyError(f"Unknown rpc method: {method!r}")
        reg = self.rpcs[method]
        call_ctx = ctx or RpcContext(plugin_id=self.plugin_id or "", method=method)
        return await invoke_adapted(reg.handler, call_ctx, dict(params or {}))

    async def render_view(self, view_id: str, ctx: ViewContext | None = None) -> PluginUiTree:
        if view_id not in self.views:
            raise KeyError(f"Unknown view_id: {view_id!r}")
        reg = self.views[view_id]
        call_ctx = ctx or ViewContext(
            plugin_id=self.plugin_id or "",
            view_id=view_id,
            slot=reg.definition.slot,
        )
        raw = await invoke_adapted(reg.render_handler, call_ctx, {})
        return coerce_ui_tree(raw, view_id=view_id)

    async def handle_view_action(
        self,
        view_id: str,
        action: UiActionEvent | dict[str, Any],
        ctx: ViewContext | None = None,
    ) -> UiActionResponse:
        if view_id not in self.views:
            raise KeyError(f"Unknown view_id: {view_id!r}")
        reg = self.views[view_id]
        ev = action if isinstance(action, UiActionEvent) else UiActionEvent.model_validate(action)
        call_ctx = ctx or ViewContext(
            plugin_id=self.plugin_id or "",
            view_id=view_id,
            slot=reg.definition.slot,
            thread_id=ev.thread_id,
        )
        if reg.action_handler is None:
            tree = await self.render_view(view_id, call_ctx)
            return UiActionResponse(tree=tree, effects=[])
        raw = await invoke_adapted(reg.action_handler, call_ctx, ev)
        return coerce_ui_action_response(raw, view_id=view_id)

    async def deliver_sink(
        self,
        sink_id: str,
        payload: RunDeliveryPayload | dict[str, Any],
        ctx: SinkContext | None = None,
        *,
        config: dict[str, Any] | None = None,
    ) -> SinkResult:
        if sink_id not in self.sinks:
            raise KeyError(f"Unknown sink_id: {sink_id!r}")
        reg = self.sinks[sink_id]
        delivery = (
            payload
            if isinstance(payload, RunDeliveryPayload)
            else RunDeliveryPayload.model_validate(payload)
        )
        merged_cfg = dict(delivery.config)
        if config:
            merged_cfg.update(config)
            delivery = delivery.model_copy(update={"config": merged_cfg})
        call_ctx = ctx or SinkContext(
            plugin_id=self.plugin_id or "",
            sink_id=sink_id,
            config=merged_cfg,
        )
        arg_payload: Any = delivery.model_dump() if _sink_wants_dict(reg.handler) else delivery
        raw = await invoke_adapted(reg.handler, call_ctx, arg_payload)
        return coerce_sink_result(raw)

    async def search_mentions(
        self,
        prefix: str,
        query: str = "",
        ctx: MentionContext | None = None,
    ) -> list[MentionItem]:
        clean_prefix = prefix.strip().lstrip("@").lower()
        if clean_prefix not in self.mention_providers:
            raise KeyError(f"Unknown mention prefix: {prefix!r}")
        reg = self.mention_providers[clean_prefix]
        call_ctx = ctx or MentionContext(
            plugin_id=self.plugin_id or "",
            prefix=clean_prefix,
        )
        raw = await invoke_adapted(reg.search_handler, call_ctx, query)
        return coerce_mention_items(raw, prefix=clean_prefix)

    async def resolve_mention(
        self,
        prefix: str,
        item_id: str,
        ctx: MentionContext | None = None,
    ) -> MentionContent:
        clean_prefix = prefix.strip().lstrip("@").lower()
        if clean_prefix not in self.mention_providers:
            raise KeyError(f"Unknown mention prefix: {prefix!r}")
        reg = self.mention_providers[clean_prefix]
        if reg.resolve_handler is None:
            raise KeyError(f"Mention provider {clean_prefix!r} has no resolve handler")
        call_ctx = ctx or MentionContext(
            plugin_id=self.plugin_id or "",
            prefix=clean_prefix,
        )
        raw = await invoke_adapted(reg.resolve_handler, call_ctx, item_id)
        return coerce_mention_content(raw, item_id=item_id)

    async def dispatch_event(
        self,
        event: str,
        payload: dict[str, Any] | None = None,
        ctx: EventContext | None = None,
    ) -> int:
        """Invoke all ``@app.on_event`` handlers subscribed to ``event`` or ``"*"``."""
        handlers = list(self.event_handlers.get(event, [])) + list(self.event_handlers.get("*", []))
        if not handlers:
            return 0
        data = dict(payload or {})
        call_ctx = ctx or EventContext(
            plugin_id=self.plugin_id or "",
            event=event,
            thread_id=str(data.get("thread_id") or ""),
            turn_id=str(data.get("turn_id") or ""),
            workspace_root=str(data.get("workspace") or data.get("workspace_root") or ""),
        )
        dispatched = 0
        for fn in handlers:
            await invoke_adapted(fn, call_ctx, dict(data))
            dispatched += 1
        return dispatched

    def describe(self, *, rpc_prefix: str = "") -> dict[str, Any]:
        return {
            "tools": [t.definition.model_dump() for t in self.tools.values()],
            "commands": [c.definition.model_dump() for c in self.commands.values()],
            "rpcs": [
                {
                    "method": r.method,
                    "full_method": f"{rpc_prefix}.{r.method}" if rpc_prefix else r.method,
                }
                for r in self.rpcs.values()
            ],
            "views": [v.definition.model_dump() for v in self.views.values()],
            "sandbox_backends": list(self.sandbox_backends.keys()),
            "triggers": [t.definition.model_dump() for t in self.triggers.values()],
            "sinks": [s.definition.model_dump() for s in self.sinks.values()],
            "mentions": [m.definition.model_dump() for m in self.mention_providers.values()],
            "event_subscriptions": sorted(self.event_handlers.keys()),
        }


__all__ = [
    "PluginApp",
    "RegisteredTool",
    "RegisteredCommand",
    "RegisteredRpc",
    "RegisteredView",
    "RegisteredSandboxBackend",
    "RegisteredTrigger",
    "RegisteredSink",
    "RegisteredMentionProvider",
    "invoke_adapted",
    "coerce_tool_result",
    "coerce_command_result",
    "coerce_sink_result",
    "coerce_mention_items",
    "coerce_mention_content",
    "coerce_ui_tree",
    "coerce_ui_action_response",
]
