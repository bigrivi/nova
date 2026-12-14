"""Drive an active session goal across headless turns.

One ``GoalRunner`` lives on the ``ChatService``. A finished turn calls
``on_turn_end``; when the session holds an active goal and no background task
is still running, the runner judges the evidence and either settles the goal
or starts one headless continuation turn. The next turn end re-arms the loop,
so the loop itself is a single coroutine per session, never recursion.

An oversized reviewer request ("overflow" in the reference design) is treated
as plain ``continue`` here: Nova compacts histories automatically, so there is
no second compaction pass to schedule before retrying.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from nova.goal.prompts import (
    build_continuation_text,
    build_judge_prompt,
    build_kickoff_text,
)

if TYPE_CHECKING:
    from nova.db import DataSourceProtocol
    from nova.goal.service import Goal, GoalService
    from nova.server.chat_service import ChatService

log = logging.getLogger(__name__)

BOOKKEEPING_TOOLS = frozenset({"todo_write", "plan_write", "plan_update"})

_STALL_LIMIT = 3


def _seed_text(objective: str, kickoff: bool) -> str:
    """Return the user-facing seed for a goal turn.

    Args:
        objective: The goal's objective text.
        kickoff: True for the first turn, False after a resume.

    Returns:
        The text the headless turn starts from.
    """
    if kickoff:
        return build_kickoff_text(objective)
    return build_continuation_text(objective, "用户刚刚恢复了目标。")


@dataclass(frozen=True)
class Verdict:
    """The reviewer's judgment on one goal round."""

    verdict: str
    reason: str
    next_step: str | None = None


def same_reason(previous: str | None, current: str) -> bool:
    """Whether two reasons match after whitespace and case are ignored."""
    if previous is None:
        return False

    def _normalize(text: str) -> str:
        return " ".join(text.strip().lower().split())

    return _normalize(previous) == _normalize(current)


def parse_verdict(text: str | None) -> Verdict | None:
    """Parse reviewer output tolerantly; None when it carries no verdict.

    Fences and surrounding prose are stripped by taking the outermost braces;
    anything that is not a JSON object with a known verdict is rejected.
    """
    if not text or not text.strip():
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end < start:
        return None
    try:
        payload = json.loads(cleaned[start : end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    verdict = payload.get("verdict")
    reason = payload.get("reason")
    if verdict not in ("done", "continue", "blocked", "paused"):
        return None
    if not isinstance(reason, str) or not reason.strip():
        return None
    next_step = payload.get("next_step")
    return Verdict(
        verdict=verdict,
        reason=reason.strip(),
        next_step=next_step if isinstance(next_step, str) else None,
    )


def _tool_names(calls: object) -> list[str]:
    """Extract tool names from a persisted ``tool_calls`` payload."""
    names: list[str] = []
    if not isinstance(calls, list):
        return names
    for call in calls:
        if isinstance(call, dict):
            name = call.get("name")
            if isinstance(name, str) and name:
                names.append(name)
    return names


#: A tool result's verdict line ("3270 passed") sits at the end, so clipping
#: only the head hides exactly the evidence the reviewer is asked to trust.
_TOOL_HEAD_CHARS = 300
_TOOL_TAIL_CHARS = 500
_MESSAGE_CHARS = 500


def _clip_for_judge(role: str, content: str) -> str:
    """Keep the part of *content* the reviewer can use as evidence.

    Args:
        role: Message role; tool results keep their tail as well as their head.
        content: Raw message text.

    Returns:
        The text, shortened with a marker when it did not fit.
    """
    if role == "tool" and len(content) > _TOOL_HEAD_CHARS + _TOOL_TAIL_CHARS:
        return (
            f"{content[:_TOOL_HEAD_CHARS]}\n…\n"
            f"{content[-_TOOL_TAIL_CHARS:]}"
        )
    if len(content) > _MESSAGE_CHARS:
        return content[:_MESSAGE_CHARS]
    return content


class GoalRunner:
    """Turn-end driver for session goals."""

    def __init__(
        self,
        chat_service: ChatService,
        data_source: DataSourceProtocol | None = None,
        judge: Callable[[str, Goal], Awaitable[Verdict]] | None = None,
        start_turn: (
            Callable[[str, str, dict[str, str]], Awaitable[bool]] | None
        ) = None,
    ) -> None:
        self._chat_service = chat_service
        self._data_source = data_source
        self._judge = judge or self._judge_with_llm
        self._start_turn = start_turn or self._default_start_turn
        self._running: set[str] = set()
        # Sessions known to hold an active goal. `on_turn_end` runs on every
        # finished turn, so it must not touch the database to find out that
        # most sessions have no goal: the endpoint arms this when a goal is
        # set or resumed, and the loop disarms it once the goal settles.
        self._armed: set[str] = set()

    def arm(self, session_id: str) -> None:
        """Mark *session_id* as holding a goal the loop should drive."""
        self._armed.add(session_id)

    def disarm(self, session_id: str) -> None:
        """Stop driving *session_id*; its goal is settled or gone."""
        self._armed.discard(session_id)

    async def _repository(self) -> DataSourceProtocol:
        if self._data_source is not None:
            return self._data_source
        # Prefer the service's own data source: the process-wide default may
        # point at a different database (tests, embedded hosts) and outlive it.
        getter = getattr(self._chat_service, "_get_data_source", None)
        if getter is not None:
            return await getter()
        from nova.db import get_default_data_source

        return await get_default_data_source()

    def _service(self, data_source: DataSourceProtocol) -> GoalService:
        from nova.goal.service import GoalService

        return GoalService(data_source)

    def on_turn_end(self, session_id: str, origin: str) -> None:
        """Arm the goal loop for *session_id* without blocking the turn.

        Only user and headless turns drive goals; sub-agent turns belong to
        another session's loop. A session that already has a loop running is
        left alone, and a session with no armed goal returns without touching
        the database.
        """
        if origin not in ("user", "headless"):
            return
        if session_id not in self._armed:
            return
        if session_id in self._running:
            return
        self._running.add(session_id)
        task = asyncio.create_task(self._loop(session_id))
        task.add_done_callback(lambda _task: self._running.discard(session_id))

    async def start_kickoff(self, session_id: str) -> bool:
        """Start the first headless turn for a freshly set goal.

        Setting a goal while another one's loop still holds the slot would
        otherwise leave the new goal active and undriven: the old loop exits on
        the goal id change, and nothing starts this one. A busy slot is waited
        out once and retried, re-reading the goal because the user may have
        paused or replaced it in the meantime.
        """
        return await self._start_with_retry(session_id, kickoff=True)

    async def start_resume(self, session_id: str) -> bool:
        """Start a continuation turn for a goal the user just resumed."""
        return await self._start_with_retry(session_id, kickoff=False)

    async def _start_with_retry(self, session_id: str, *, kickoff: bool) -> bool:
        """Run the goal's next turn, waiting out one busy slot.

        Args:
            session_id: Session whose goal should advance.
            kickoff: True for a freshly set goal, False for a resumed one.

        Returns:
            True when a turn was started.
        """
        repository = await self._repository()
        service = self._service(repository)
        goal = await service.get(session_id)
        if goal is None or goal.status != "active":
            return False
        self.arm(session_id)
        started = await self._start_turn(
            session_id,
            _seed_text(goal.objective, kickoff),
            {"source": "goal", "goal_id": goal.id},
        )
        if started:
            return True
        registry = getattr(self._chat_service, "request_registry", None)
        if registry is None:
            return False
        await registry.wait_free(session_id)
        goal = await service.get(session_id)
        if goal is None or goal.status != "active":
            return False
        return await self._start_turn(
            session_id,
            _seed_text(goal.objective, kickoff),
            {"source": "goal", "goal_id": goal.id},
        )

    async def _loop(self, session_id: str) -> None:
        """Run continuation rounds until the goal settles or goes quiet."""
        try:
            await self._drive(session_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("goal loop failed for %s", session_id)
            try:
                repository = await self._repository()
                service = self._service(repository)
                goal = await service.get(session_id)
                if (
                    goal is not None
                    and goal.status == "active"
                    and await service.settle(
                        session_id,
                        goal,
                        "paused",
                        "The goal stopped after an error",
                    )
                ):
                    await self._notify_goal_changed(session_id)
            except Exception:
                log.exception("goal error-path settle failed for %s", session_id)
        finally:
            await self._disarm_if_settled(session_id)

    async def _disarm_if_settled(self, session_id: str) -> None:
        """Drop the armed mark once the goal is no longer active.

        A loop that returned because a background task is still running leaves
        the session armed: that task's completion wakes the session, and
        ``on_turn_end`` must pick the goal back up.
        """
        try:
            repository = await self._repository()
            goal = await self._service(repository).get(session_id)
        except Exception:
            log.warning("goal disarm check failed for %s", session_id, exc_info=True)
            return
        if goal is None or goal.status != "active":
            self.disarm(session_id)

    async def _notify_goal_changed(self, session_id: str) -> None:
        """Push the fresh goal state to SSE clients, when anyone listens.

        The callback lives on the chat service so the runner stays usable
        with the bare namespaces tests and embedded hosts build; a failing
        push only warns and never breaks the loop.
        """
        callback = getattr(self._chat_service, "_on_goal_changed", None)
        if callback is None:
            return
        try:
            repository = await self._repository()
            goal = await self._service(repository).get(session_id)
            callback(session_id, goal.to_dict() if goal is not None else None)
        except Exception:
            log.warning("goal change push failed for %s", session_id, exc_info=True)

    async def _drive(self, session_id: str) -> None:
        from nova.goal.service import get_boot_id
        from nova.tasks.manager import has_running

        repository = await self._repository()
        service = self._service(repository)
        while True:
            goal = await service.get(session_id)
            if goal is None or goal.status != "active":
                return
            if goal.boot != get_boot_id():
                if await service.settle(
                    session_id,
                    goal,
                    "paused",
                    "The server restarted while the goal was active",
                ):
                    await self._notify_goal_changed(session_id)
                return
            if has_running(session_id):
                return
            if goal.rounds >= goal.max_rounds:
                if await service.settle(
                    session_id,
                    goal,
                    "paused",
                    f"Reached the limit of {goal.max_rounds} rounds",
                ):
                    await self._notify_goal_changed(session_id)
                return
            try:
                verdict = await self._judge(session_id, goal)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("goal judge failed for %s", session_id)
                verdict = Verdict(
                    verdict="continue",
                    reason="reviewer gave no usable verdict",
                )
            latest = await service.get(session_id)
            if (
                latest is None
                or latest.id != goal.id
                or latest.status != "active"
                or latest.updated_at != goal.updated_at
            ):
                return
            if verdict.verdict == "done":
                if await service.settle(session_id, latest, "complete", verdict.reason):
                    await self._notify_goal_changed(session_id)
                return
            if verdict.verdict in ("paused", "blocked"):
                if await service.settle(session_id, latest, "paused", verdict.reason):
                    await self._notify_goal_changed(session_id)
                return
            if verdict.verdict != "continue":
                if await service.settle(
                    session_id,
                    latest,
                    "paused",
                    "reviewer gave no usable verdict",
                ):
                    await self._notify_goal_changed(session_id)
                return
            stalled = same_reason(latest.reason, verdict.reason) or not (
                await self._used_tools(session_id, latest)
            )
            stalls = latest.stalls + 1 if stalled else 0
            if stalls >= _STALL_LIMIT:
                if await service.settle(
                    session_id,
                    latest,
                    "paused",
                    f"Not making progress: {verdict.reason}",
                ):
                    await self._notify_goal_changed(session_id)
                return
            advanced = await service.advance(
                session_id,
                latest,
                latest.rounds + 1,
                stalls,
                verdict.reason,
            )
            if advanced is None:
                return
            await self._notify_goal_changed(session_id)
            feedback = verdict.reason
            if verdict.next_step:
                feedback += f"\nNext step: {verdict.next_step}"
            started = await self._start_turn(
                session_id,
                build_continuation_text(advanced.objective, feedback),
                {"source": "goal", "goal_id": advanced.id},
            )
            if not started:
                if await service.settle(
                    advanced.root_session_id,
                    advanced,
                    "paused",
                    "Paused while you were typing",
                ):
                    await self._notify_goal_changed(advanced.root_session_id)
                return

    async def _used_tools(self, session_id: str, goal: Goal) -> bool:
        """Whether the round since ``last_turn_at`` called a real tool.

        Assistant tool calls are the evidence; bookkeeping tools
        (``todo_write``, ``plan_write``, ``plan_update``) never count. An
        unreadable history counts as progress so a compaction cannot stall
        a goal that may have done work.
        """
        repository = await self._repository()
        try:
            messages = await repository.get_messages(session_id)
        except Exception:
            log.warning("goal progress check could not read messages", exc_info=True)
            return True
        if not messages:
            return True
        for message in messages:
            created_at = getattr(message, "time_created", 0) or 0
            if created_at <= goal.last_turn_at:
                continue
            if getattr(message, "role", "") != "assistant":
                continue
            names = _tool_names(getattr(message, "tool_calls", None))
            if any(name not in BOOKKEEPING_TOOLS for name in names):
                return True
        return False

    async def _judge_with_llm(self, session_id: str, goal: Goal) -> Verdict:
        """Ask the session's model for a verdict on the goal round."""
        from novakit.llm import Message as LLMMessage
        from novakit.llm.oneshot import stream_text_once

        from nova.app.runtime import build_llm

        repository = await self._repository()
        try:
            session = await repository.get_session(session_id)
        except Exception:
            log.warning("goal judge could not read the session", exc_info=True)
            session = None
        provider = ""
        model = ""
        if isinstance(session, dict):
            raw_provider = session.get("provider")
            raw_model = session.get("model")
            provider = raw_provider if isinstance(raw_provider, str) else ""
            model = raw_model if isinstance(raw_model, str) else ""
        try:
            llm = build_llm(provider or None, model or None)
        except Exception:
            log.warning("goal judge could not build an LLM", exc_info=True)
            return Verdict(verdict="continue", reason="reviewer gave no usable verdict")
        transcript = await self._transcript(session_id)
        prompt = build_judge_prompt(goal.objective, transcript)
        try:
            text = await stream_text_once(
                llm,
                messages=[LLMMessage(role="user", content=prompt)],
                model=model,
                session_id=session_id,
                label="goal review",
            )
        except Exception:
            log.warning("goal judge call failed", exc_info=True)
            return Verdict(verdict="continue", reason="reviewer gave no usable verdict")
        verdict = parse_verdict(text)
        if verdict is None:
            return Verdict(verdict="continue", reason="reviewer gave no usable verdict")
        return verdict

    async def _transcript(self, session_id: str) -> str:
        """Render recent messages as evidence for the reviewer."""
        repository = await self._repository()
        try:
            messages = await repository.get_messages(session_id)
        except Exception:
            log.warning("goal judge could not read messages", exc_info=True)
            return "(no conversation history available)"
        tail = messages[-30:]
        lines: list[str] = []
        for message in tail:
            role = str(getattr(message, "role", "unknown"))
            content = _clip_for_judge(
                role, str(getattr(message, "content", "") or "")
            )
            names = _tool_names(getattr(message, "tool_calls", None))
            suffix = f" [tools: {', '.join(names)}]" if names else ""
            lines.append(f"{role}: {content}{suffix}")
        return "\n".join(lines) if lines else "(no conversation history available)"

    async def _default_start_turn(
        self, session_id: str, text: str, metadata: dict[str, str]
    ) -> bool:
        """Start one headless continuation turn to completion."""
        from nova.server.headless_turn import start_headless_turn

        return await start_headless_turn(
            self._chat_service,
            session_id,
            text,
            dict(metadata),
            # Not dontAsk: the tools must actually ask, so a watched goal
            # turn pops the approval dialog and only a truly unwatched one
            # is refused by the heartbeat countdown.
            permission_mode=None,
        )
