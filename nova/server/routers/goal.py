"""HTTP endpoints for the session goal loop."""

from __future__ import annotations

import asyncio
import logging
from typing import Literal, Protocol

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from nova.goal.service import MAX_OBJECTIVE, Goal
from nova.server.deps import get_chat_service, get_session_event_bus
from nova.settings import get_settings

log = logging.getLogger(__name__)

router = APIRouter()


class _GoalRunner(Protocol):
    """The slice of ``GoalRunner`` the endpoints drive."""

    def arm(self, session_id: str) -> None: ...

    def disarm(self, session_id: str) -> None: ...

    def ensure_wait_loop(self, session_id: str) -> None: ...

    async def start_resume(self, session_id: str) -> bool: ...


class _NoopRunner:
    """Stands in when a host built its chat service without a goal runner."""

    def arm(self, session_id: str) -> None:
        return

    def disarm(self, session_id: str) -> None:
        return

    def ensure_wait_loop(self, session_id: str) -> None:
        return

    async def start_resume(self, session_id: str) -> bool:
        return False


class GoalActionRequest(BaseModel):
    action: Literal[
        "set",
        "pause",
        "resume",
        "clear",
        "gate_add",
        "gate_remove",
        "gate_clear",
        "wait",
        "unwait",
    ]
    objective: str | None = None
    max_rounds: int | None = None
    token_budget: int | None = None
    gates: list[str] | None = None
    gate: str | None = None
    gate_index: int | None = None
    contract: dict[str, object] | None = None
    wait_pid: int | None = None
    wait_seconds: int | None = None


def _payload(goal: Goal | None) -> dict[str, object | None]:
    return {"goal": goal.to_dict() if goal is not None else None}


def _clamp_token_budget(token_budget: int | None) -> int | None:
    """Apply the configured ceiling to a requested token budget.

    Without a request the ceiling becomes the budget; above it the request
    is clamped down. A non-positive ceiling means unlimited and changes
    nothing.
    """
    cap = get_settings().goals.max_token_budget
    if cap <= 0:
        return token_budget
    if token_budget is None:
        return cap
    return min(token_budget, cap)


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
    """Set, pause, resume, or clear the session tree's goal, or manage gates."""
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
        if body.token_budget is not None and (
            not isinstance(body.token_budget, int)
            or isinstance(body.token_budget, bool)
            or body.token_budget < 1
        ):
            raise HTTPException(
                status_code=400,
                detail="token_budget must be a positive integer.",
            )
        try:
            goal = await service.set_objective(
                session_id,
                body.objective,
                body.max_rounds,
                _clamp_token_budget(body.token_budget),
                body.gates,
                body.contract,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _runner(chat_service).arm(session_id)
        get_session_event_bus(request).publish_goal(session_id, goal.to_dict())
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
        if current is None or current.status not in (
            "paused",
            "blocked",
            "budget_limited",
            "usage_limited",
        ):
            raise HTTPException(status_code=409, detail="No resumable goal to resume.")
        await service.resume(session_id)
        runner = _runner(chat_service)
        task = asyncio.create_task(_resume_quietly(runner, session_id))
        task.add_done_callback(_log_resume_failure)
        fresh = await service.get(session_id)
        get_session_event_bus(request).publish_goal(
            session_id, fresh.to_dict() if fresh is not None else None
        )
        return _payload(fresh)

    if body.action == "wait":
        import time

        from nova.server.goal_runner import is_pid_alive

        current = await service.get(session_id)
        if current is None or current.status != "active":
            raise HTTPException(status_code=409, detail="No active goal to wait on.")
        if body.wait_pid is not None and (
            isinstance(body.wait_pid, bool)
            or not isinstance(body.wait_pid, int)
            or body.wait_pid <= 0
        ):
            raise HTTPException(status_code=400, detail="wait_pid must be a pid.")
        if body.wait_pid is not None and not is_pid_alive(body.wait_pid):
            raise HTTPException(
                status_code=400, detail="pid is not alive on this host"
            )
        if body.wait_seconds is not None and (
            isinstance(body.wait_seconds, bool)
            or not isinstance(body.wait_seconds, int)
            or body.wait_seconds <= 0
        ):
            raise HTTPException(
                status_code=400, detail="wait_seconds must be positive."
            )
        if body.wait_pid is None and body.wait_seconds is None:
            raise HTTPException(
                status_code=400, detail="A wait needs a pid or a duration."
            )
        until_ms = (
            int(time.time() * 1000) + body.wait_seconds * 1000
            if body.wait_seconds is not None
            else 0
        )
        parked = await service.park_wait(
            session_id,
            current,
            pid=body.wait_pid,
            until_ms=until_ms,
            reason=(
                f"Manual wait on process {body.wait_pid}"
                if body.wait_pid is not None
                else "Manual timed wait"
            ),
        )
        if parked is None:
            raise HTTPException(status_code=409, detail="The goal moved; retry.")
        _runner(chat_service).ensure_wait_loop(session_id)
        fresh = await service.get(session_id)
        get_session_event_bus(request).publish_goal(
            session_id, fresh.to_dict() if fresh is not None else None
        )
        return _payload(fresh)

    if body.action == "unwait":
        current = await service.get(session_id)
        if current is None or current.waiting_since == 0:
            raise HTTPException(status_code=409, detail="No wait barrier to lift.")
        cleared = await service.clear_wait(session_id, current)
        if cleared is None:
            raise HTTPException(status_code=409, detail="The goal moved; retry.")
        fresh = await service.get(session_id)
        get_session_event_bus(request).publish_goal(
            session_id, fresh.to_dict() if fresh is not None else None
        )
        if fresh is not None and fresh.status == "active":
            runner = _runner(chat_service)
            task = asyncio.create_task(_resume_quietly(runner, session_id))
            task.add_done_callback(_log_resume_failure)
        return _payload(fresh)

    if body.action == "gate_add":
        if body.gate is None or not body.gate.strip():
            raise HTTPException(status_code=400, detail="A gate needs a command.")
        current = await service.get(session_id)
        if current is None:
            raise HTTPException(status_code=409, detail="No goal is set.")
        try:
            updated = await service.set_gates(
                session_id,
                current,
                [gate.command for gate in current.gates] + [body.gate],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=409, detail="The goal moved; retry.")
        get_session_event_bus(request).publish_goal(session_id, updated.to_dict())
        return _payload(updated)

    if body.action == "gate_remove":
        current = await service.get(session_id)
        if (
            current is None
            or body.gate_index is None
            or isinstance(body.gate_index, bool)
            or not isinstance(body.gate_index, int)
            or body.gate_index < 0
            or body.gate_index >= len(current.gates)
        ):
            raise HTTPException(
                status_code=409, detail="Gate index out of range."
            )
        remaining = [
            gate.command
            for index, gate in enumerate(current.gates)
            if index != body.gate_index
        ]
        updated = await service.set_gates(session_id, current, remaining)
        if updated is None:
            raise HTTPException(status_code=409, detail="The goal moved; retry.")
        get_session_event_bus(request).publish_goal(session_id, updated.to_dict())
        return _payload(updated)

    if body.action == "gate_clear":
        current = await service.get(session_id)
        if current is None:
            raise HTTPException(status_code=409, detail="No goal is set.")
        updated = await service.set_gates(session_id, current, [])
        if updated is None:
            raise HTTPException(status_code=409, detail="The goal moved; retry.")
        get_session_event_bus(request).publish_goal(session_id, updated.to_dict())
        return _payload(updated)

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


def _log_resume_failure(task: asyncio.Task[None]) -> None:
    """Log a failed resume turn without surfacing it as a request error."""
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception:
        log.exception("goal resume turn failed")
