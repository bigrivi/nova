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


class PluginContext:
    """Collects what a plugin declares. Registration only stores data, no IO."""

    def __init__(self) -> None:
        self.agents: list[AgentSpec] = []
        self.skills: list[SkillSpec] = []
        self.sections: list[PromptSection] = []
        self.tools: list[ToolSpec] = []

    def register_agent(self, spec: AgentSpec) -> None:
        self.agents.append(spec)

    def register_skill(self, spec: SkillSpec) -> None:
        self.skills.append(spec)

    def register_prompt_section(self, section: PromptSection) -> None:
        self.sections.append(section)

    def register_tool(self, spec: ToolSpec) -> None:
        self.tools.append(spec)
