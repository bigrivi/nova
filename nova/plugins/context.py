"""Plugin-declared specs: agents, skills, prompt sections and tools."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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
    ``props`` is arbitrary JSON-serializable data (also exposed as ``data``).
    """

    panel_id: str = ""
    client: str = "both"
    slot: str = ""
    order: int = 100
    kind: str = ""
    props: Any = None
    id: str = ""

    def __post_init__(self) -> None:
        if not self.panel_id and self.id:
            self.panel_id = self.id
        if not self.id and self.panel_id:
            self.id = self.panel_id
        if not self.client:
            self.client = "both"

    @property
    def data(self) -> Any:
        """Alias for ``props`` (manifest entries may spell it ``data``)."""
        return self.props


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
    ) -> UiPanelSpec:
        """Register a UI panel, validating ``props`` at registration time.

        Accepts either a ready ``UiPanelSpec`` as the first argument or the
        field values directly: ``register_ui_panel(client, slot, order,
        kind, props=None, panel_id=...)``. ``id`` aliases ``panel_id`` and
        ``data`` aliases ``props`` (props wins when both are given).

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
            effective_props = props if props is not None else data
            spec = UiPanelSpec(
                panel_id=effective_id,
                client=client or "both",
                slot=slot,
                order=order,
                kind=kind,
                props=effective_props,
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
