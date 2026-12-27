"""Closed learning loop service."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from nova.learning.session_search import SessionSearch
from nova.learning.skill_extractor import SkillExtractor, TurnContext
from nova.learning.user_model import UserModel
from nova.settings import nova_home

if TYPE_CHECKING:
    from novakit.llm.provider import LLMProvider

    from nova.db.repository import LearningStore
    from nova.settings import LearningSettings

log = logging.getLogger(__name__)

#: One loop per agent key, for the life of the process: the background work it
#: owns (session indexing, skill extraction, the user model) is agent-scoped, and
#: a new Agent is built per request, so a loop held on the agent would be
#: recreated every turn. The memory nudge is *not* here: it is derived from the
#: session's own history (see nova/agent/messaging.py), because a counter shared
#: by every session using this agent delivered one conversation's reminder into
#: another.
_loops: dict[str, LearningLoop] = {}


def get_learning_loop(
    agent_key: str,
    settings: LearningSettings,
    skills_dir: Path | str,
    db_path: str = "",
    llm: LLMProvider | None = None,
    model: str = "",
    data_source: LearningStore | None = None,
) -> LearningLoop:
    """Return the process-wide loop for *agent_key*, creating it on first use.

    The provider and model are refreshed on every call: they can change
    between turns, and the loop uses them for its background work.
    """
    loop = _loops.get(agent_key)
    if loop is None:
        loop = LearningLoop(
            settings=settings,
            skills_dir=skills_dir,
            db_path=db_path,
            llm=llm,
            model=model,
            data_source=data_source,
        )
        _loops[agent_key] = loop
    else:
        loop.settings = settings
        loop.llm = llm
        loop.model = model
        loop._user_model.llm = llm
        loop._user_model.model = model
        loop._skill_extractor.llm = llm
        loop._skill_extractor.model = model
        if data_source is not None:
            loop.bind_data_source(data_source)
    return loop


class LearningLoop:
    def __init__(
        self,
        settings: LearningSettings,
        skills_dir: Path | str,
        db_path: str = "",
        llm: LLMProvider | None = None,
        model: str = "",
        data_source: LearningStore | None = None,
    ) -> None:
        self.settings = settings
        self.skills_dir = skills_dir
        self.db_path = db_path
        self.llm = llm
        self.model = model
        self.data_source = data_source
        self._bg_tasks: set[asyncio.Task] = set()
        self._session_search = SessionSearch(db_path, data_source=data_source)
        self._user_model = UserModel(
            db_path,
            llm,
            model,
            taste_md_path=str(nova_home() / "taste.md"),
            data_source=data_source,
        )
        self._skill_extractor = SkillExtractor(
            skills_dir, settings.skill_extraction_min_tool_calls, llm, model
        )
        self._started = False

    def bind_data_source(self, data_source: LearningStore | None) -> None:
        """Point both collaborators at *data_source* (None restores db_path)."""
        self.data_source = data_source
        self._session_search.data_source = data_source
        self._user_model.data_source = data_source

    async def start(self) -> None:
        await self._session_search.connect()
        await self._user_model.connect()
        self._started = True

    async def stop(self) -> None:
        await self._session_search.close()
        await self._user_model.close()
        self._started = False

    async def on_turn_completed(self, turn: TurnContext) -> None:
        """Non-blocking entry point."""
        if not self.settings.enabled:
            return
        # Schedule background work, never await
        task = asyncio.create_task(self._background_work(turn))
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _background_work(self, turn: TurnContext) -> None:
        try:
            if self.settings.session_search_enabled:
                await self._session_search.index_turn(turn.session_id, turn.messages)
            if turn.tool_call_count >= self.settings.skill_extraction_min_tool_calls:
                await self._skill_extractor.maybe_extract(turn)
            if self.settings.user_model_enabled and turn.user_id:
                await self._user_model.update(turn.user_id, turn)
        except Exception as e:
            log.warning("learning loop background work failed: %s", e)

    async def search_sessions(
        self, query: str, limit: int = 5, session_id: str = ""
    ) -> str:
        hits = await self._session_search.search(query, limit)
        if not hits:
            return "No matching sessions found."
        if self.llm is not None:
            return await self._session_search.summarize(
                hits, query, self.llm, self.model, session_id
            )
        return "\n".join(f"[{h.session_id}] {h.snippet}" for h in hits)

    async def get_user_model_text(self, user_id: str) -> str:
        """Render the user's learned preferences for the prompt.

        Preferences are extracted from file diffs, so the text is untrusted by
        construction: a repo that taught the model a preference could have
        taught it an instruction. A hit is dropped rather than shown, matching
        how the prompt builder treats memory.

        Args:
            user_id: User whose profile should be rendered.

        Returns:
            The rendered preferences, or "" when disabled, absent, or flagged.
        """
        if not self.settings.user_model_enabled or not user_id:
            return ""
        from nova.prompt.threat_patterns import has_threats

        profile = await self._user_model.load(user_id)
        text = self._user_model.render(profile)
        if text and has_threats(text):
            log.warning("user model text flagged as potential injection; omitted")
            return ""
        return text
