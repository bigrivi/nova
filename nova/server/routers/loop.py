"""HTTP endpoints for session loops (``/loop`` and the ``/api/loops`` overview)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from nova.server.chat_service import ChatService
from nova.server.deps import context_of, get_chat_service
from nova.server.loop_handler import LoopHandler, loop_payload

log = logging.getLogger(__name__)

router = APIRouter()

_MAX_PROMPT_CHARS = 4000
_MAX_UNTIL_CHARS = 2000


async def _handler(request: Request, chat_service: ChatService) -> LoopHandler:
    """Return the app's loop handler, building it when lifespan has not run."""
    context = context_of(request)
    if isinstance(context.loop_handler, LoopHandler):
        return context.loop_handler
    repository = await chat_service._get_data_source()
    handler = LoopHandler(
        repository,
        chat_service,
        context.settings,
        publish_loop=context.session_event_bus.publish_loop,
    )
    context.loop_handler = handler
    return handler


async def _require_session(chat_service: ChatService, session_id: str) -> None:
    """404 unless *session_id* names a live session."""
    repository = await chat_service._get_data_source()
    if await repository.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found")


def _validate_set(body: dict[str, Any], minimum_interval: int) -> dict[str, Any]:
    """Validate a ``set`` body; every failure here is a 400.

    Returns:
        The normalized fields ``LoopHandler.set_loop`` consumes.
    """
    prompt = body.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="prompt must be a string")
    prompt = (prompt or "").strip()
    if len(prompt) > _MAX_PROMPT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"prompt must be at most {_MAX_PROMPT_CHARS} characters",
        )
    interval = body.get("interval_seconds")
    if interval is not None and (
        isinstance(interval, bool)
        or not isinstance(interval, int)
        or interval < minimum_interval
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "interval_seconds must be null or an integer >= "
                f"{minimum_interval}"
            ),
        )
    times_limit = body.get("times_limit")
    if times_limit is not None and (
        isinstance(times_limit, bool)
        or not isinstance(times_limit, int)
        or times_limit <= 0
    ):
        raise HTTPException(
            status_code=400, detail="times_limit must be null or a positive integer"
        )
    until_command = body.get("until_command", "")
    if not isinstance(until_command, str) or len(until_command.strip()) > 2000:
        raise HTTPException(
            status_code=400,
            detail="until_command must be a string of at most 2000 characters",
        )
    until_command = until_command.strip()
    until = body.get("until_condition", "")
    if not isinstance(until, str) or len(until) > _MAX_UNTIL_CHARS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"until_condition must be a string of at most "
                f"{_MAX_UNTIL_CHARS} characters"
            ),
        )
    forever = body.get("forever", False)
    if not isinstance(forever, bool):
        raise HTTPException(status_code=400, detail="forever must be a boolean")
    later = body.get("later", False)
    if not isinstance(later, bool):
        raise HTTPException(status_code=400, detail="later must be a boolean")
    return {
        "prompt": prompt,
        "interval_seconds": interval,
        "times_limit": times_limit,
        "until_condition": until,
        "until_command": until_command,
        "forever": forever,
        "later": later,
    }


@router.get("/api/sessions/{session_id}/loop")
async def get_session_loop(
    session_id: str,
    request: Request,
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    """Return the session's current loop, terminal states included."""
    await _require_session(chat_service, session_id)
    handler = await _handler(request, chat_service)
    job = await handler.get_loop(session_id)
    return {"loop": loop_payload(job) if job is not None else None}


@router.get("/api/loops")
async def list_all_loops(
    request: Request,
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    """List every session's loop, most recently updated first."""
    handler = await _handler(request, chat_service)
    return {"loops": [loop_payload(job) for job in await handler.all_loops()]}


@router.post("/api/sessions/{session_id}/loop")
async def act_on_session_loop(
    session_id: str,
    body: dict[str, Any],
    request: Request,
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    """Set, pause, resume, or stop the session's loop."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Request body must be an object")
    await _require_session(chat_service, session_id)
    handler = await _handler(request, chat_service)
    action = body.get("action")
    if action == "set":
        fields = _validate_set(
            body, context_of(request).settings.loops.min_interval_seconds
        )
        job = await handler.set_loop(session_id, **fields)
        return {"loop": loop_payload(job)}
    if action not in ("pause", "resume", "stop"):
        raise HTTPException(status_code=400, detail=f"Unknown action {action!r}")
    current = await handler.get_loop(session_id)
    if action == "pause":
        if current is None or current.loop_status != "active":
            raise HTTPException(status_code=409, detail="No active loop to pause")
        return {"loop": loop_payload(await handler.pause_loop(current))}
    if action == "resume":
        if current is None or current.loop_status != "paused":
            raise HTTPException(status_code=409, detail="No paused loop to resume")
        return {"loop": loop_payload(await handler.resume_loop(current))}
    if current is None:
        raise HTTPException(status_code=409, detail="No loop to stop")
    await handler.stop_loop(session_id, current)
    return {"loop": None}
