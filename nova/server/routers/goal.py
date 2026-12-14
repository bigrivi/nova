"""HTTP endpoints for the session goal loop."""

from __future__ import annotations

import asyncio
import logging
from typing import Literal, Protocol

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from nova.goal.service import MAX_OBJECTIVE, Goal
from nova.server.deps import get_chat_service, get_session_event_bus

log = logging.getLogger(__name__)

router = APIRouter()


class _GoalRunner(Protocol):
    """The slice of ``GoalRunner`` the endpoints drive."""

    def arm(self, session_id: str) -> None: ...

    def disarm(self, session_id: str) -> None: ...

    async def start_kickoff(self, session_id: str) -> bool: ...

    async def start_resume(self, session_id: str) -> bool: ...


class _NoopRunner:
    """Stands in when a host built its chat service without a goal runner."""

    def arm(self, session_id: str) -> None:
        return

    def disarm(self, session_id: str) -> None:
        return

    async def start_kickoff(self, session_id: str) -> bool:
        return False

    async def start_resume(self, session_id: str) -> bool:
        return False


class GoalActionRequest(BaseModel):
    action: Literal["set", "pause", "resume", "clear"]
    objective: str | None = None
    max_rounds: int | None = None


def _payload(goal: Goal | None) -> dict[str, object | None]:
    return {"goal": goal.to_dict() if goal is not None else None}


@router.get("/api/sessions/{session_id}/goal")
async def read_goal(session_id: str) -> dict[str, object | None]:
    """Return the session tree's goal, or null when it has none."""
    from nova.db import get_default_data_source
    from nova.goal.service import GoalService

    repository = await get_default_data_source()
    if await repository.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return _payload(await GoalService(repository).get(session_id))


@router.post("/api/sessions/{session_id}/goal")
async def write_goal(
    session_id: str, body: GoalActionRequest, request: Request
) -> dict[str, object | None]:
    """Set, pause, resume, or clear the session tree's goal."""
    from nova.db import get_default_data_source
    from nova.goal.service import GoalService

    repository = await get_default_data_source()
    if await repository.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    service = GoalService(repository)
    chat_service = get_chat_service(request)

    if body.action == "set":
        if body.objective is None or not body.objective.strip():
            raise HTTPException(status_code=400, detail="A goal needs an objective.")
        if len(body.objective.strip()) > MAX_OBJECTIVE:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"A goal objective is limited to {MAX_OBJECTIVE} characters "
                    f"(got {len(body.objective.strip())})."
                ),
            )
        if body.max_rounds is not None and (
            not isinstance(body.max_rounds, int)
            or isinstance(body.max_rounds, bool)
            or body.max_rounds < 1
        ):
            raise HTTPException(
                status_code=400, detail="max_rounds must be a positive integer."
            )
        goal = await service.set_objective(session_id, body.objective, body.max_rounds)
        get_session_event_bus(request).publish_goal(session_id, goal.to_dict())
        task = asyncio.create_task(_kickoff(chat_service, session_id))
        task.add_done_callback(_log_kickoff_failure)
        return _payload(goal)

    if body.action == "pause":
        current = await service.get(session_id)
        if current is None or current.status != "active":
            raise HTTPException(status_code=409, detail="No active goal to pause.")
        await service.pause(session_id, "Paused by the user")
        _runner(chat_service).disarm(session_id)
        fresh = await service.get(session_id)
        get_session_event_bus(request).publish_goal(
            session_id, fresh.to_dict() if fresh is not None else None
        )
        return _payload(fresh)

    if body.action == "resume":
        current = await service.get(session_id)
        if current is None or current.status != "paused":
            raise HTTPException(status_code=409, detail="No paused goal to resume.")
        await service.resume(session_id)
        runner = _runner(chat_service)
        task = asyncio.create_task(_resume_quietly(runner, session_id))
        task.add_done_callback(_log_kickoff_failure)
        fresh = await service.get(session_id)
        get_session_event_bus(request).publish_goal(
            session_id, fresh.to_dict() if fresh is not None else None
        )
        return _payload(fresh)

    current = await service.get(session_id)
    if current is None:
        raise HTTPException(status_code=409, detail="No goal is set.")
    await service.clear(session_id)
    _runner(chat_service).disarm(session_id)
    get_session_event_bus(request).publish_goal(session_id, None)
    return {"goal": None}


def _runner(chat_service: object) -> _GoalRunner:
    """Return the service's goal runner, or a no-op stub without one.

    Tests and embedded hosts may build a chat service without a runner; the
    endpoints still have to work, so a missing runner only means no turn is
    started and no session is armed.

    Args:
        chat_service: The service the endpoint was reached through.

    Returns:
        The service's runner, or a stub that does nothing.
    """
    runner = getattr(chat_service, "goal_runner", None)
    return runner if runner is not None else _NoopRunner()


async def _kickoff(chat_service: object, session_id: str) -> None:
    """Start the first headless turn for a freshly set goal."""
    await _runner(chat_service).start_kickoff(session_id)


async def _resume_quietly(runner: _GoalRunner, session_id: str) -> None:
    """Start the continuation turn for a resumed goal, logging any failure.

    The endpoint has already answered by the time this runs, so a failed turn
    must not surface as a request error; the goal stays active and the next
    turn end picks it up.

    Args:
        runner: The service's goal runner.
        session_id: Session whose goal was resumed.
    """
    try:
        await runner.start_resume(session_id)
    except Exception:
        log.exception("goal resume turn failed")


def _log_kickoff_failure(task: asyncio.Task[None]) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception:
        log.exception("goal kickoff turn failed")
