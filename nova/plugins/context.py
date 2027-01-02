"""Plugin-declared specs: agents, skills, prompt sections and tools."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

log = logging.getLogger(__name__)

ROUTE_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
ACTION_SCOPES = frozenset({"item", "panel"})

# Publisher signature: (kind, data, session_id, retained) -> None. The
# manager binds a closure per plugin that supplies the plugin id.
PluginPublisher = Callable[[str, Any, str | None, bool], None]


def is_plugin_relative_route(route: object) -> bool:
    """Whether *route* is a safe plugin-relative path.

    Plugin-relative means a ``/``-led path with no scheme/netloc (no
    absolute URLs), no query/fragment, no backslashes, no ``/api``
    prefix (the host mounts routes under ``/api/plugins/<plugin>``),
    and no ``..`` segment after URL-decoding. Path-parameter segments
    such as ``{item_id}`` are ordinary non-empty segments here.
    """
    if not isinstance(route, str) or not route or route.strip() != route:
        return False
    if "\\" in route or any(ord(char) < 0x20 for char in route):
        return False
    parsed = urlsplit(route)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        return False
    if not route.startswith("/") or route.startswith("//"):
        return False
    if route == "/api" or route.startswith("/api/"):
        return False
    return all(unquote(segment) != ".." for segment in route.split("/"))


def sanitize_panel_data(raw: Any, label: str = "") -> dict[str, Any] | None:
    """Validate a panel ``data`` table ({route, refresh_on?}).

    Returns a normalized dict, or None (with a warning) when *raw* is
    present but its ``route`` is not a valid plugin-relative path.
    An invalid ``refresh_on`` is dropped, keeping the route.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict) or not is_plugin_relative_route(raw.get("route")):
        log.warning(
            "Plugin UI panel %s: dropping invalid data %r (route must be a "
            "plugin-relative path)",
            label,
            raw,
        )
        return None
    cleaned: dict[str, Any] = {"route": raw["route"]}
    refresh_on = raw.get("refresh_on")
    if isinstance(refresh_on, str) and refresh_on.strip():
        cleaned["refresh_on"] = refresh_on
    elif refresh_on is not None:
        log.warning(
            "Plugin UI panel %s: dropping invalid data.refresh_on %r",
            label,
            refresh_on,
        )
    return cleaned


def sanitize_panel_actions(raw: Any, label: str = "") -> list[dict[str, Any]] | None:
    """Validate panel ``actions`` entries; invalid entries are dropped.

    Each kept entry is normalized to ``{id, label, route, method,
    scope}`` with an uppercased method and ``scope`` defaulting to
    ``panel``. Returns None when nothing valid remains.
    """
    if raw is None:
        return None
    if not isinstance(raw, list):
        log.warning("Plugin UI panel %s: dropping invalid actions %r", label, raw)
        return None
    cleaned_actions: list[dict[str, Any]] = []
    for entry in raw:
        action_id = entry.get("id") if isinstance(entry, dict) else None
        action_label = entry.get("label") if isinstance(entry, dict) else None
        action_route = entry.get("route") if isinstance(entry, dict) else None
        method = entry.get("method") if isinstance(entry, dict) else None
        scope = entry.get("scope", "panel") if isinstance(entry, dict) else None
        if (
            not isinstance(entry, dict)
            or not isinstance(action_id, str)
            or not action_id.strip()
            or not isinstance(action_label, str)
            or not action_label.strip()
            or not is_plugin_relative_route(action_route)
            or not isinstance(method, str)
            or method.upper() not in ROUTE_METHODS
            or scope not in ACTION_SCOPES
        ):
            log.warning("Plugin UI panel %s: dropping invalid action %r", label, entry)
            continue
        cleaned_actions.append(
            {
                "id": action_id.strip(),
                "label": action_label.strip(),
                "route": action_route,
                "method": method.upper(),
                "scope": scope,
            }
        )
    return cleaned_actions or None


@dataclass
class RouteSpec:
    """One server route a plugin registers under ``/api/plugins/<plugin>/``."""

    method: str
    path: str
    handler: Callable[..., Any]


@dataclass
class AgentSpec:
    key: str
    name: str
    description: str = ""
    posture: str = "full"
    tools: list[str] | None = None
    identity_md: str = ""
    mode: str = "subagent"
    model: str | None = None
    reasoning_effort: str | None = None
    hidden: bool = False


def validate_agent_spec(spec: AgentSpec) -> None:
    """Validate the fields registration cannot postpone.

    Args:
        spec: The agent spec to validate.

    Raises:
        ValueError: When ``model`` is non-empty but does not parse as
            ``providerID/modelID`` (split on the first ``/``), or when
            ``hidden`` is not a bool.
    """
    if spec.model:
        provider, separator, model_id = spec.model.partition("/")
        if not separator or not provider.strip() or not model_id.strip():
            raise ValueError(
                f"AgentSpec model must be 'providerID/modelID', got {spec.model!r}"
            )
    if not isinstance(spec.hidden, bool):
        raise ValueError(f"AgentSpec hidden must be a bool, got {spec.hidden!r}")


@dataclass
class SkillSpec:
    name: str
    source_dir: Path | None = None
    skill_md: str = ""


@dataclass
class PromptSection:
    slot: str = "after_identity"
    markdown: str = ""
    order: int = 100


@dataclass
class ToolSpec:
    name: str
    description: str
    func: Callable[..., Any]
    params_schema: dict[str, Any] | None = None
    read_only: bool = False
    timeout: float | None = None
    requires_approval: bool = False
    sub_agent_visible: bool = False
    # Plugin tools are foreign code: serial by default, opt in explicitly.
    concurrent_safe: bool = False


@dataclass
class UiPanelSpec:
    """One declarative UI panel contribution, served as a descriptor dict.

    ``panel_id`` and ``id`` are two names for the same identifier (manifest
    entries call it ``id``); they are kept in sync so either spelling works.
    ``props`` is arbitrary JSON-serializable data. ``data`` is the panel's
    data-source table ``{route, refresh_on?}`` and ``actions`` its action
    entries; both are validated defensively here (invalid shapes are
    dropped with a warning, the panel is kept). Legacy callers that used
    ``data`` as the ``props`` alias (a value with no ``route`` /
    ``refresh_on`` keys) still land in ``props``.
    """

    panel_id: str = ""
    client: str = "both"
    slot: str = ""
    order: int = 100
    kind: str = ""
    props: Any = None
    id: str = ""
    data: dict[str, Any] | None = None
    actions: list[dict[str, Any]] | None = None

    def __post_init__(self) -> None:
        if not self.panel_id and self.id:
            self.panel_id = self.id
        if not self.id and self.panel_id:
            self.id = self.panel_id
        if not self.client:
            self.client = "both"
        label = repr(self.panel_id or self.id)
        if self.data is not None and self.props is None:
            is_data_table = isinstance(self.data, dict) and (
                "route" in self.data or "refresh_on" in self.data
            )
            if not is_data_table:
                self.props = self.data
                self.data = None
        self.data = sanitize_panel_data(self.data, label)
        self.actions = sanitize_panel_actions(self.actions, label)


@dataclass
class HookContext:
    """What a tool hook sees. ``args`` is a copy; mutate via the return value.

    ``session_id`` is the calling session and ``workspace_dir`` its effective
    workspace; either is empty when no session is bound.
    """

    tool_name: str
    args: dict
    session_id: str
    plugin_name: str
    content: str = ""
    workspace_dir: str = ""


@dataclass
class HookSpec:
    """A sync two-phase hook: ``tool.before`` rewrites/denies, ``tool.after``
    rewrites content. ``match`` is an fnmatch glob over registry tool names."""

    event: str  # "tool.before" | "tool.after"
    match: str
    func: Callable[[HookContext], object]
    sub_agent_visible: bool = False
    description: str = ""


class PluginContext:
    """Collects what a plugin declares. Registration only stores data, no IO."""

    def __init__(self, options: dict[str, object] | None = None) -> None:
        self.options: dict[str, object] = dict(options or {})
        self.agents: list[AgentSpec] = []
        self.skills: list[SkillSpec] = []
        self.sections: list[PromptSection] = []
        self.tools: list[ToolSpec] = []
        self.hooks: list[HookSpec] = []
        self.ui_panels: list[UiPanelSpec] = []
        self.cleanups: list[Callable[..., object]] = []
        self.routes: list[RouteSpec] = []
        # Best-effort publisher bound by the manager when a session event
        # bus can be resolved at seed time; None means publish is a no-op.
        self.plugin_publisher: PluginPublisher | None = None

    def register_agent(self, spec: AgentSpec) -> None:
        """Register one agent spec, validating it first.

        Args:
            spec: The agent spec to store.

        Raises:
            ValueError: When the spec fails :func:`validate_agent_spec`.
        """
        validate_agent_spec(spec)
        self.agents.append(spec)

    def register_skill(self, spec: SkillSpec) -> None:
        self.skills.append(spec)

    def register_prompt_section(self, section: PromptSection) -> None:
        self.sections.append(section)

    def register_tool(self, spec: ToolSpec) -> None:
        self.tools.append(spec)

    def register_hook(self, spec: HookSpec) -> None:
        self.hooks.append(spec)

    def register_ui_panel(
        self,
        client: str | UiPanelSpec = "both",
        slot: str = "",
        order: int = 100,
        kind: str = "",
        props: Any = None,
        panel_id: str = "",
        *,
        id: str = "",
        data: Any = None,
        actions: Any = None,
    ) -> UiPanelSpec:
        """Register a UI panel, validating ``props`` at registration time.

        Accepts either a ready ``UiPanelSpec`` as the first argument or the
        field values directly: ``register_ui_panel(client, slot, order,
        kind, props=None, panel_id=...)``. ``id`` aliases ``panel_id``.
        ``data`` is the panel data-source table ``{route, refresh_on?}``
        (a legacy value without ``route``/``refresh_on`` keys aliases
        ``props``, which wins when both are given); ``actions`` is the
        list of action entries. Invalid ``data``/``actions`` shapes are
        dropped with a warning instead of rejecting the panel.

        Returns:
            The stored ``UiPanelSpec``.

        Raises:
            ValueError: when the panel id, slot or kind is missing, when
                ``order`` is not an int, or when ``props`` is not
                JSON-serializable.
        """
        if isinstance(client, UiPanelSpec):
            spec = client
        else:
            effective_id = panel_id or id
            if not effective_id:
                raise ValueError("register_ui_panel requires a panel_id")
            if not slot:
                raise ValueError(
                    f"register_ui_panel panel {effective_id!r} requires a slot"
                )
            if not kind:
                raise ValueError(
                    f"register_ui_panel panel {effective_id!r} requires a kind"
                )
            if isinstance(order, bool) or not isinstance(order, int):
                raise ValueError(
                    f"register_ui_panel panel {effective_id!r} requires an "
                    f"integer order, got {order!r}"
                )
            spec = UiPanelSpec(
                panel_id=effective_id,
                client=client or "both",
                slot=slot,
                order=order,
                kind=kind,
                props=props,
                data=data,
                actions=actions,
            )
        try:
            json.dumps(spec.props)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"register_ui_panel panel {spec.panel_id or spec.id!r}: "
                f"props must be JSON-serializable ({exc})"
            ) from exc
        self.ui_panels.append(spec)
        return spec

    def on_shutdown(self, callback: Callable[..., object]) -> None:
        self.cleanups.append(callback)

    def register_route(
        self, method: str, path: str, handler: Callable[..., Any]
    ) -> RouteSpec:
        """Register a server route served under ``/api/plugins/<plugin>/``.

        Args:
            method: HTTP method, case-insensitive; stored uppercased.
            path: Route path starting with ``/`` (no ``/api`` prefix; the
                host mounts it under ``/api/plugins/<plugin_id>``).
            handler: Callable invoked as ``handler(request)`` when it accepts
                a request, else ``handler()``; awaited when awaitable.

        Returns:
            The stored ``RouteSpec``.

        Raises:
            ValueError: When the method is not a supported HTTP method, the
                path is empty or lacks a leading ``/`` (or carries an
                ``/api`` prefix), or the handler is not callable.
        """
        if not isinstance(method, str) or method.upper() not in ROUTE_METHODS:
            raise ValueError(
                f"register_route method must be one of "
                f"{sorted(ROUTE_METHODS)}, got {method!r}"
            )
        if not is_plugin_relative_route(path):
            raise ValueError(
                f"register_route path must be a plugin-relative path starting "
                f"with '/', carry no '/api' prefix, scheme/netloc or '..' "
                f"segment, got {path!r}"
            )
        if not callable(handler):
            raise ValueError(
                f"register_route handler must be callable, got {handler!r}"
            )
        spec = RouteSpec(method=method.upper(), path=path, handler=handler)
        self.routes.append(spec)
        return spec

    def publish_plugin(
        self,
        kind: str,
        data: Any,
        *,
        session_id: str | None = None,
        retained: bool = False,
    ) -> None:
        """Publish a plugin SSE frame via the manager-bound publisher.

        A no-op when no publisher is bound (the manager binds one
        best-effort at seed time when it can resolve a session event bus;
        CLI and other non-server processes leave it unset).

        Args:
            kind: Frame kind; retained frames are keyed by it.
            data: JSON-serializable payload carried by the frame.
            session_id: Session the frame belongs to, if any.
            retained: Keep the frame in the snapshot relayed to clients
                that connect later.
        """
        publisher = self.plugin_publisher
        if publisher is None:
            return
        publisher(kind, data, session_id, retained)
