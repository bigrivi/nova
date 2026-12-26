"""Nova agent hierarchy: live links plus a catalog-derived roster."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from novakit.agent.hierarchy import AgentNode, InMemoryHierarchy

if TYPE_CHECKING:
    from nova.agent.core import Agent
    from nova.db import DataSourceProtocol


class AgentHierarchy:
    """Parent/child links for one agent, in memory; records come from the catalog."""

    def __init__(
        self,
        agent_key: str,
        data_source: DataSourceProtocol | None = None,
        parent_agent: Agent | None = None,
        workspace_dir: str | Path | None = None,
    ) -> None:
        """Initialize the hierarchy.

        Args:
            agent_key: Stable agent identity.
            data_source: Accepted for call compatibility; no longer read.
            parent_agent: In-memory parent used by hierarchy lookups.
            workspace_dir: Workspace used for catalog project-scope discovery.
        """
        self.agent_key = agent_key
        self.workspace_dir = workspace_dir
        self.parent_agent = parent_agent
        self._memory = InMemoryHierarchy(
            agent_key, cast("AgentNode | None", parent_agent)
        )

    def add_sub_agent(self, owner: Agent, sub_agent: Agent) -> None:
        """Attach a live child without touching persisted agent records."""
        self._memory.add_sub_agent(
            cast("AgentNode", owner), cast("AgentNode", sub_agent)
        )

    def sub_agents(self) -> list[Agent]:
        """Return a snapshot of the currently attached child agents."""
        return cast(list[Agent], self._memory.sub_agents())

    async def child_agent_records(self) -> list[dict[str, Any]]:
        """Return catalog sub-agent records for the prompt roster."""
        from nova.agent.catalog import subagent_definitions

        return [
            definition.to_record()
            for definition in subagent_definitions(self.workspace_dir)
        ]

    async def parent_agent_records(self) -> list[dict[str, Any]]:
        """Return parent records; file-based agents have no parents."""
        return []

    async def first_parent_agent_record(self) -> dict[str, Any] | None:
        """Return the first parent record, or None: there are no parents."""
        return None
