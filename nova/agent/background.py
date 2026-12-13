"""Background-task helpers for the Agent: title generation, memory review, learning loop."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable

from nova.agent.context import BackgroundContext
from nova.agent.title_generator import generate_session_title
from nova.session.manager import SessionContext, default_session_title

log = logging.getLogger(__name__)


class AgentBackground:
    """Composed service: fire-and-forget work reachable from a turn."""

    def __init__(self, ctx: BackgroundContext) -> None:
        self.ctx = ctx

    def _spawn(self, coro: Awaitable[None]) -> None:
        """Run *coro* in the background, holding it until it finishes."""
        task = asyncio.ensure_future(coro)
        self.ctx.background_tasks.add(task)
        task.add_done_callback(self.ctx.background_tasks.discard)

    def maybe_schedule_title_generation(
        self, session: SessionContext, first_message: str
    ) -> None:
        """Schedule title generation when this agent has a title callback.

        Args:
            session: Newly created session.
            first_message: First user message used to derive the title.
        """
        if self.ctx.is_sub_agent or self.ctx.on_title_updated is None:
            return
        self._spawn(self.generate_title_in_background(session, first_message))

    async def generate_title_in_background(
        self, session: SessionContext, first_message: str
    ) -> None:
        """Generate and apply a session title without blocking the turn.

        Args:
            session: Newly created session.
            first_message: First user message used to derive the title.
        """
        if self.ctx.llm is None or self.ctx.on_title_updated is None:
            return
        session_id = session.id
        try:
            tool_schemas = (
                self.ctx.tool_registry.get_schema()
                if self.ctx.tool_registry.tools
                else None
            )
            title = await generate_session_title(
                self.ctx.llm,
                first_message,
                self.ctx.config.model,
                session.id,
                tool_schemas,
            )
            if title is None:
                return
            applied = await self.ctx.session.apply_generated_title(
                session_id,
                title,
                default_session_title(first_message),
            )
            if not applied:
                log.info(
                    "[Session %s] Title left alone; the user renamed it", session_id
                )
                return
            log.info("[Session %s] Title regenerated: %r", session_id, title)
            self.ctx.on_title_updated(session_id, title)
        except Exception as exception:
            log.warning(
                "[Session %s] Title generation task failed: %s", session_id, exception
            )

    def maybe_schedule_memory_review(self, turn_count: int) -> None:
        """Review memory every ``memory_review_interval`` user turns.

        The turn count is passed in from the conversation's own history rather
        than latched on the agent: an Agent is rebuilt for every request, so a
        counter kept in its state would reset before the interval was ever
        reached. Compaction folds old turns out of that history, so the count
        restarts there -- review then fires sooner than the interval, never later.

        Args:
            turn_count: Number of user turns in the current conversation.
        """
        interval = self.ctx.config.memory_review_interval
        if interval <= 0 or turn_count % interval:
            return
        self._spawn(self.run_memory_review())

    async def run_memory_review(self) -> None:
        """Review durable memory using the current session and tool schemas."""
        if self.ctx.llm is None:
            return
        from nova.agent.memory_review import MemoryReviewer

        await MemoryReviewer(
            llm=self.ctx.llm,
            session=self.ctx.session,
            model=self.ctx.config.model,
            data_source=self.ctx.data_source,
            tools=(
                self.ctx.tool_registry.get_schema()
                if self.ctx.tool_registry.tools
                else None
            ),
        ).run()

    async def schedule_request_learning(
        self, tool_call_count: int, messages_before: int
    ) -> None:
        """Review one finished user request with the learning loop.

        Called once per request, after the agent loop ends, so a request that
        ran several tool rounds is reviewed once instead of once per round.
        """
        from nova.tools import checkpoints

        edits = checkpoints.take_pending_edits()
        await self._run_stop_hooks(messages_before)
        if self.ctx.learning_loop is None:
            return
        log.info("learning: reviewing request tool_calls=%d", tool_call_count)
        try:
            msgs = await self.ctx.session.get_messages()
            _sess = self.ctx.session.get_current_session()
            session_id = getattr(_sess, "id", "") or ""
            user_id = getattr(_sess, "user_id", "") or self.ctx.agent_key
            await self._schedule_learning_loop(
                tool_call_count, msgs[messages_before:], session_id, user_id, edits
            )
        except Exception as e:
            log.warning("learning loop scheduling failed: %s", e)

    async def _run_stop_hooks(self, messages_before: int) -> None:
        """Run Stop scripts for the finished turn, storing any context.

        The note waits in a per-session slot for the next turn to consume
        once; it never continues this one, so a chatty hook cannot loop.
        Hooks stay silent when disabled, which is also what keeps this free
        while nobody configures them.
        """
        from nova.hooks.runner import run_stop_hooks, store_stop_note
        from nova.settings import get_settings

        try:
            hooks = get_settings().hooks
            if not hooks.enabled:
                return
            msgs = await self.ctx.session.get_messages()
            _sess = self.ctx.session.get_current_session()
            session_id = getattr(_sess, "id", "") or ""
            if not session_id:
                return
            tail: list[dict[str, object]] = [
                {"role": m.role, "content": m.content} for m in msgs[messages_before:]
            ]
            context = await run_stop_hooks(
                hooks, session_id=session_id, messages_tail=tail
            )
        except Exception:
            log.warning("Stop hooks failed", exc_info=True)
            return
        store_stop_note(session_id, context)

    async def _schedule_learning_loop(
        self,
        tool_call_count: int,
        msgs: list,
        session_id: str,
        user_id: str,
        edits: list[tuple[str, str | None, str]],
    ) -> None:
        """Build the turn context and hand it to the learning loop.

        Args:
            tool_call_count: Tool calls made during the finished request.
            msgs: Session messages appended by the finished request.
            session_id: Owning session identifier.
            user_id: User the model update is attributed to.
            edits: Buffered `(path, old_text, new_text)` writes, oldest
                first; drained by the caller so they reach exactly one turn.
        """
        loop = self.ctx.learning_loop
        if loop is None:
            return
        try:
            from nova.learning.skill_extractor import EditSignal, TurnContext

            ctx = TurnContext(
                session_id=session_id,
                messages=[{"role": m.role, "content": m.content} for m in msgs],
                tool_call_count=tool_call_count,
                user_id=user_id,
                edits=[
                    EditSignal(path=path, old_text=old, new_text=new)
                    for path, old, new in edits
                ],
            )
            task = asyncio.create_task(loop.on_turn_completed(ctx))
            self.ctx.background_tasks.add(task)
            task.add_done_callback(self.ctx.background_tasks.discard)
        except Exception as e:
            log.warning("learning loop scheduling failed: %s", e)
