"""Learning tools exposed to the agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.constants import DEFAULT_AGENT_KEY

if TYPE_CHECKING:
    from nova.learning.loop import LearningLoop


class LearningTools:
    def __init__(
        self,
        learning_loop: LearningLoop | None = None,
        agent_key: str = "",
    ) -> None:
        self._loop = learning_loop
        # No turn/session context reaches these tools (``session_search``
        # holds none either): the profile key is baked in at construction,
        # mirroring the prompt side, which falls back to the agent key when
        # the session carries no user_id.
        self._agent_key = agent_key or DEFAULT_AGENT_KEY

    @tool(
        name="session_search",
        description=(
            "Search past conversation sessions by keyword and return a concise summary. "
            "Use when the user asks about something discussed in a previous session."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query (keywords).",
                },
            },
            "required": ["query"],
        },
    )
    async def session_search(self, query: str) -> ToolResult:
        if self._loop is None:
            return ToolResult(success=False, content="", error="learning loop disabled")
        try:
            text = await self._loop.search_sessions(query)
            return ToolResult(success=True, content=text)
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))

    @tool(
        name="record_preference",
        description=(
            "Record a durable preference the user explicitly stated, so it "
            "shapes future turns. Use when the user instructs how they want "
            "work done (style, workflow, tools), not for task facts."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instruction": {
                    "type": "string",
                    "description": "The preference as a short statement.",
                },
            },
            "required": ["instruction"],
        },
    )
    async def record_preference(self, instruction: str) -> ToolResult:
        if self._loop is None:
            return ToolResult(success=False, content="", error="learning loop disabled")
        if not self._loop.settings.user_model_enabled:
            return ToolResult(
                success=False,
                content="",
                error=(
                    "user model disabled: set learning.user_model_enabled=true "
                    "in config to record preferences"
                ),
            )
        if not instruction.strip():
            return ToolResult(
                success=False, content="", error="instruction must not be empty"
            )
        try:
            pref = await self._loop._user_model.record_preference(
                self._agent_key, instruction
            )
            return ToolResult(
                success=True,
                content=(
                    f"Recorded preference: {pref.text} "
                    f"(confidence: {pref.confidence:.2f}, "
                    f"evidence: {pref.evidence}, category: {pref.category})"
                ),
            )
        except Exception as e:
            return ToolResult(success=False, content="", error=str(e))
