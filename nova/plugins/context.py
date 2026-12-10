"""Plugin-declared specs: agents, skills and prompt sections."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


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


class PluginContext:
    """Collects what a plugin declares. Registration only stores data, no IO."""

    def __init__(self) -> None:
        self.agents: list[AgentSpec] = []
        self.skills: list[SkillSpec] = []
        self.sections: list[PromptSection] = []

    def register_agent(self, spec: AgentSpec) -> None:
        self.agents.append(spec)

    def register_skill(self, spec: SkillSpec) -> None:
        self.skills.append(spec)

    def register_prompt_section(self, section: PromptSection) -> None:
        self.sections.append(section)
