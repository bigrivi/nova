"""Plugin-declared specs: agents, skills, prompt sections and tools."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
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
    parents: list[str] = field(default_factory=list)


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
        self.cleanups: list[Callable[..., object]] = []

    def register_agent(self, spec: AgentSpec) -> None:
        self.agents.append(spec)

    def register_skill(self, spec: SkillSpec) -> None:
        self.skills.append(spec)

    def register_prompt_section(self, section: PromptSection) -> None:
        self.sections.append(section)

    def register_tool(self, spec: ToolSpec) -> None:
        self.tools.append(spec)

    def register_hook(self, spec: HookSpec) -> None:
        self.hooks.append(spec)

    def on_shutdown(self, callback: Callable[..., object]) -> None:
        self.cleanups.append(callback)
