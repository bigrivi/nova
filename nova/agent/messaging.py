"""Messaging helpers for the Agent: prompt building and message conversion."""

from __future__ import annotations

import logging
from pathlib import Path

from novakit.agent.messages import convert_to_llm_messages, count_user_turns
from novakit.agent.state import TurnState
from novakit.llm import Message as LLMMessage
from novakit.llm.images import bound_images

from nova.agent.context import MessagingContext
from nova.hooks.runner import take_stop_note
from nova.learning.nudges import build_nudge_reminder, should_nudge
from nova.prompt import session_cache
from nova.prompt.project_instructions import discover_project_instructions
from nova.prompt.threat_patterns import has_threats
from nova.session.manager import SessionContext

log = logging.getLogger(__name__)


class AgentMessaging:
    """Composed service: system prompt construction and LLM message conversion.

    Receives the context and the turn state it operates on, never the agent
    that created it, so it can be built with a mock context in tests.
    """

    def __init__(self, ctx: MessagingContext, state: TurnState) -> None:
        if ctx.prompt_builder is None:
            raise ValueError("AgentMessaging requires ctx.prompt_builder")
        self.ctx = ctx
        self.state = state
        self.builder = ctx.prompt_builder

    @staticmethod
    def _scratchpad_owner(session_ctx: object | None) -> str | None:
        """Session id owning the scratchpad: a sub-agent child shares its parent's."""
        if session_ctx is None:
            return None
        owner = getattr(session_ctx, "parent_id", None) or getattr(
            session_ctx, "id", None
        )
        return str(owner) if owner else None

    def build_system_prompt(self, session_ctx: SessionContext | None = None) -> str:
        ctx = self.ctx
        workspace = self.state.workspace or str(ctx.agent_dir)
        owner = self._scratchpad_owner(session_ctx)
        if owner is None:
            try:
                owner = self._scratchpad_owner(ctx.session.get_current_session())
            except Exception:
                owner = None
        return self.builder.build(
            available_skills=ctx.skill_service.list_skills(),
            workspace_override=self.state.workspace,
            project_instructions=discover_project_instructions(workspace),
            session_id=owner,
        )

    def apply_active_workspace(self, session_ctx: SessionContext | None = None) -> None:
        from nova.tools.workspace_context import (
            set_active_additional_directories,
            set_active_workspace,
        )

        override = getattr(session_ctx, "workspace_dir", None) if session_ctx else None
        if override:
            resolved = Path(override).expanduser()
            try:
                resolved = resolved.resolve()
            except OSError:
                pass
            try:
                resolved.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            effective = str(resolved)
        else:
            effective = str(self.ctx.agent_dir)

        if effective != self.state.workspace:
            self.state.workspace = effective
            self.state.base_system_prompt = None
        set_active_workspace(effective)
        session_id = getattr(session_ctx, "id", None) if session_ctx else None
        if not session_id:
            try:
                current = self.ctx.session.get_current_session()
                session_id = getattr(current, "id", None) if current else None
            except Exception:
                session_id = None
        if session_id:
            from nova.session.additional_dirs import (
                get_session_additional_directories,
            )

            set_active_additional_directories(
                get_session_additional_directories(str(session_id))
            )
        else:
            set_active_additional_directories(())
        try:
            from nova.scratchpad import ensure_scratchpad, set_current_scratchpad

            owner = self._scratchpad_owner(session_ctx)
            if owner is None:
                try:
                    owner = self._scratchpad_owner(
                        self.ctx.session.get_current_session()
                    )
                except Exception:
                    owner = None
            set_current_scratchpad(owner)
            if owner:
                ensure_scratchpad(owner)
        except Exception:
            log.warning(
                "scratchpad setup failed; continuing without one", exc_info=True
            )

    def convert_to_llm_messages(self, loaded_messages: list) -> list:
        return convert_to_llm_messages(loaded_messages)

    async def build_messages(self, loaded_messages: list | None = None) -> list:
        ctx = self.ctx
        session = ctx.session.get_current_session()

        if self.state.base_system_prompt is None:
            # Frozen per session: this text is the cached prefix every provider
            # matches, so rebuilding it per request (a new Agent is built for
            # each one) meant a memory write or a new sub-agent invalidated the
            # whole conversation. See nova/prompt/session_cache.py.
            key = session_cache.prompt_key(
                session.id if session else "",
                ctx.agent_key,
                self.state.workspace or "",
                session_cache.identity_fingerprint(
                    self.builder.config.identity_content
                ),
            )
            cached_prompt = session_cache.get_session_prompt(key)
            if cached_prompt is None:
                await self.builder.refresh_indexes()
                cached_prompt = self.build_system_prompt(session)
                session_cache.remember_session_prompt(key, cached_prompt)
            self.state.base_system_prompt = cached_prompt

        if loaded_messages is None:
            loaded_messages = await ctx.session.get_messages()

        system_content = self.state.base_system_prompt or ""
        # Standing learning context rides at the END of the request, never in the
        # system prompt: that prompt is the cached prefix, so anything present on
        # only some turns would invalidate every token behind it -- the nudge
        # appears once every N turns, and the user model changes whenever the
        # learning loop writes it.
        #
        # A trailing user turn is the portable place for it: OpenAI-compatible
        # endpoints take any role order, Ollama passes roles through, and the
        # Anthropic converter merges a trailing user turn into the last one with
        # tool_result blocks first, which is the shape its API requires.
        notes: list[str] = []
        if ctx.learning_loop is not None:
            try:
                if not ctx.learning_loop._started:
                    await ctx.learning_loop.start()
            except Exception:
                log.debug("learning loop did not start", exc_info=True)
            try:
                _sess = ctx.session.get_current_session()
                user_model_text = await ctx.learning_loop.get_user_model_text(
                    getattr(_sess, "user_id", "") or ctx.agent_key
                )
                if user_model_text:
                    notes.append("## User Model\n\n" + user_model_text)
            except Exception:
                log.debug("user model could not be rendered", exc_info=True)
            # Derived, not latched: the reminder belongs to *this* conversation,
            # so the turn count comes from its own history. A counter on the
            # agent-wide loop was shared by every session using that agent, which
            # delivered one conversation's reminder into another (and reset on
            # every restart).
            if should_nudge(
                count_user_turns(loaded_messages),
                ctx.learning_loop.settings.nudge_interval_turns,
            ):
                notes.append(build_nudge_reminder())

        # A Stop hook speaks at turn end but means the *next* turn, so its
        # note waits in a per-session slot. Consumed once here: taking pops
        # it, and a trailing user turn is context, never a new round, so a
        # hook cannot keep the conversation going by itself. The text is a
        # script's output, so it gets the same screening as any other
        # untrusted content before it becomes context.
        stop_note = take_stop_note(session.id if session else "")
        if stop_note:
            if has_threats(stop_note):
                log.warning("Stop hook note flagged as potential injection; omitted")
            else:
                notes.append("## Stop Hook\n\n" + stop_note)

        messages = [
            LLMMessage(role="system", content=system_content),
            *self.convert_to_llm_messages(loaded_messages),
        ]
        for note in notes:
            messages.append(LLMMessage(role="user", content=note))
        await self._maybe_insert_goal_reminder(messages)
        # Every provider reads this one list, so the image budget belongs here
        # rather than in four separate request builders.
        return bound_images(messages)

    async def _maybe_insert_goal_reminder(self, messages: list) -> None:
        """Insert the active goal reminder after the first message.

        The prompt cache pins the leading system message, so the reminder
        goes at index 1 instead of the tail, where it would move the cache
        point every round. The reminder is rebuilt every turn (never stored),
        so a goal whose text matches the user message still gets its
        reviewer guidance. A lookup failure only warns; the turn runs on.
        """
        try:
            session = self.ctx.session.get_current_session()
        except Exception:
            return
        session_id = session.id if session else ""
        if not session_id:
            return
        try:
            from nova.db import get_default_data_source
            from nova.goal.service import GoalService

            repository = await get_default_data_source()
            goal = await GoalService(repository).get(session_id)
        except Exception:
            log.warning("goal reminder lookup failed", exc_info=True)
            return
        if goal is None or goal.status != "active":
            return
        from nova.goal.prompts import build_reminder_text

        messages.insert(
            min(1, len(messages)),
            LLMMessage(
                role="user",
                content=build_reminder_text(goal.objective, goal.contract),
            ),
        )
