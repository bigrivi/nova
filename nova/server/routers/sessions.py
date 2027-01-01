"""Session listing, history, metadata, and lifecycle routes.

``PUT /api/sessions/{id}/project`` lives here (not projects.py): it is a session
mutation keyed by the session URL, so colocating it keeps projects.py purely
``/api/projects*``.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from novakit.llm.provider import Message

from nova.server.deps import get_session_service
from nova.server.export import (
    export_filename,
    format_session_jsonl,
    format_session_markdown,
)
from nova.server.schemas import (
    BtwRequest,
    BtwResponse,
    ForkSessionRequest,
    MessageEditRequest,
    MessageListResponse,
    MessageRecord,
    RenameSessionRequest,
    SessionActionResponse,
    SessionArchiveRequest,
    SessionListResponse,
    SessionPlanResponse,
    SessionRouteResponse,
    SessionSearchResponse,
    UpdateSessionPinnedRequest,
    UpdateSessionProjectRequest,
    UpdateSessionRouteRequest,
    UpdateSessionWorkspaceRequest,
)
from nova.server.session_service import SessionService

log = logging.getLogger(__name__)

router = APIRouter()

_BTW_HISTORY_CHAR_BUDGET = 120_000
_BTW_TIMEOUT_SECONDS = 120.0
_BTW_SYSTEM_PROMPT = (
    'You are answering a side question ("by the way") about the conversation '
    "so far. Answer concisely from the conversation context. You have no "
    "tools and must not claim to have run any tool or taken any action."
)


def _btw_history(records: Sequence[MessageRecord]) -> list[Message]:
    """Visible user/assistant text, newest-first under the char budget, restored to order."""
    texts = [
        Message(role=record.role, content=record.content)
        for record in records
        if record.role in ("user", "assistant")
        and isinstance(record.content, str)
        and record.content.strip()
    ]
    kept: list[Message] = []
    total = 0
    for message in reversed(texts):
        length = len(message.content)
        if total + length > _BTW_HISTORY_CHAR_BUDGET:
            if not kept:
                # Keep the newest turn (truncated) rather than answering blind.
                kept.append(
                    Message(
                        role=message.role,
                        content=message.content[:_BTW_HISTORY_CHAR_BUDGET],
                    )
                )
            break
        kept.append(message)
        total += length
    kept.reverse()
    return kept


async def _answer_btw(
    messages: list[Message],
    provider: str,
    model: str,
    session_id: str,
) -> str | None:
    """Answer a side question with one tool-less model call.

    Args:
        messages: System prompt, trimmed history, and the question last.
        provider: The session's provider, or "" to fall back to the first
            configured provider (the same fallback ``get_context`` ends on;
            the session route exposes no agent key, so the agent-default
            step of that chain is not reachable here).
        model: The session's model, or "" for the provider's first model.
        session_id: Owning session, so request hooks resolve the same identity.

    Returns:
        The model's text, or ``None`` when it reported an error, timed out,
        or no provider/model could be resolved.
    """
    from novakit.llm.oneshot import stream_text_once

    from nova.app.runtime import build_llm
    from nova.settings import get_settings

    settings = get_settings()
    resolved_provider = provider.strip() or next(iter(settings.providers), "")
    resolved_model = model.strip()
    if not resolved_model and resolved_provider in settings.providers:
        resolved_model = next(iter(settings.providers[resolved_provider].models), "")
    if not resolved_provider or not resolved_model:
        return None
    llm = build_llm(resolved_provider, resolved_model)
    return await stream_text_once(
        llm,
        messages=messages,
        model=resolved_model,
        session_id=session_id,
        timeout=_BTW_TIMEOUT_SECONDS,
        label="btw",
    )


@router.get("/api/sessions", response_model=SessionListResponse)
async def sessions(
    sessions: SessionService = Depends(get_session_service),
    agent_key: str | None = None,
    workspace_dir: str | None = None,
    archived: Literal["exclude", "include", "only"] = "exclude",
) -> SessionListResponse:
    """List sessions, excluding archived ones by default.

    Args:
        agent_key: Restrict to sessions of this agent.
        workspace_dir: Restrict to sessions working in this directory.
        archived: ``exclude`` (default) hides archived sessions, ``only``
            returns just archived ones, ``include`` returns both.

    Returns:
        Session summaries ordered newest first.
    """
    return await sessions.list_sessions(
        agent_key=agent_key,
        workspace_dir=workspace_dir,
        archived=archived,
    )


@router.get("/api/sessions/search", response_model=SessionSearchResponse)
async def search_sessions(
    sessions: SessionService = Depends(get_session_service),
    q: str = "",
    limit: int = Query(default=20, ge=1, le=50),
) -> SessionSearchResponse:
    """Full-text search over indexed session text, best hit per session.

    Registered before the ``/{session_id}`` routes so ``search`` can never
    be captured as a session id. The index is built incrementally by the
    learning loop, so older history may be missing from results.

    Args:
        q: Raw search text. It is sanitized server-side into quoted AND
            terms (FTS operators and punctuation become separators), so
            arbitrary input cannot break the MATCH expression.
        limit: Maximum number of distinct sessions (1-50).

    Returns:
        Hits ranked best first, each with the session's title, updated
        timestamp, and an FTS snippet; empty for a blank or term-less
        query.

    Raises:
        HTTPException: 422 (FastAPI validation) when *limit* is outside
            1-50.
    """
    return await sessions.search_sessions(q, limit=limit)


@router.get("/api/sessions/{session_id}/messages", response_model=MessageListResponse)
async def session_messages(
    session_id: str,
    sessions: SessionService = Depends(get_session_service),
    limit: int | None = Query(default=None, ge=1, le=200),
    before: str | None = None,
) -> MessageListResponse:
    """Visible history, optionally one turn-aligned page from the end.

    Without parameters this is the legacy full history, ascending, with a
    null cursor. ``?limit=N`` returns the newest page (extended backwards
    to a user record, so a page may hold more than N records but never
    splits a turn); ``?limit=N&before=<message-id>`` returns the page
    immediately older than that message. In page mode the response cursor
    names the page's first record in ``previous`` when an older page
    exists, else null; ``next`` is always null.

    Raises:
        HTTPException: 400 when *before* is not a message in this
            session's visible history (unknown id or another session).
    """
    try:
        # No params: single-arg call keeps legacy-signature services working.
        if limit is None and before is None:
            return await sessions.list_messages(session_id)
        return await sessions.list_messages(session_id, limit=limit, before=before)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get(
    "/api/sessions/{session_id}/export",
    responses={
        200: {
            "content": {
                "text/markdown; charset=utf-8": {},
                "application/x-ndjson": {},
            }
        }
    },
)
async def export_session(
    session_id: str,
    sessions: SessionService = Depends(get_session_service),
    export_format: str = Query(default="md", alias="format"),
) -> Response:
    """Download the whole visible history as markdown (default) or JSONL."""
    if export_format not in ("md", "jsonl"):
        raise HTTPException(
            status_code=400, detail=f"Unknown export format '{export_format}'"
        )
    listing = await sessions.list_sessions()
    summary = next((item for item in listing.items if item.id == session_id), None)
    if summary is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    history = await sessions.list_messages(session_id)
    records = [item.model_dump() for item in history.items]
    filename = export_filename(summary.title, session_id, export_format)
    if export_format == "md":
        body = format_session_markdown(summary.title, records, session_id=session_id)
        media_type = "text/markdown; charset=utf-8"
    else:
        body = format_session_jsonl(records)
        media_type = "application/x-ndjson"
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/api/sessions/{session_id}/fork")
async def fork_session(
    session_id: str,
    body: ForkSessionRequest | None = None,
    sessions: SessionService = Depends(get_session_service),
) -> dict[str, object]:
    """Copy the conversation into a new session and return its id."""
    from nova.session.errors import SessionBusy
    from nova.session.fork import ForkPointNotFound

    request = body or ForkSessionRequest()
    try:
        return await sessions.fork_session(
            session_id,
            message_id=request.message_id,
            title=request.title,
        )
    except SessionBusy as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ForkPointNotFound as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/api/sessions/{session_id}/btw", response_model=BtwResponse)
async def answer_btw(
    session_id: str,
    body: BtwRequest,
    sessions: SessionService = Depends(get_session_service),
) -> BtwResponse:
    """Answer a side question about a session without touching its history."""
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question must not be empty")
    route = await sessions.get_session_route(session_id)
    if route is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    history = await sessions.list_messages(session_id)
    messages = [
        Message(role="system", content=_BTW_SYSTEM_PROMPT),
        *_btw_history(history.items),
        Message(role="user", content=question),
    ]
    try:
        answer = await _answer_btw(
            messages,
            route.get("provider") or "",
            route.get("model") or "",
            session_id,
        )
    except Exception as error:
        log.warning(
            "btw answer failed for session %s (%s)", session_id, type(error).__name__
        )
        raise HTTPException(
            status_code=502,
            detail="The side question could not be answered. Please try again.",
        ) from error
    if not answer or not answer.strip():
        raise HTTPException(
            status_code=502,
            detail="The side question could not be answered. Please try again.",
        )
    return BtwResponse(answer=answer)


@router.get("/api/sessions/{session_id}/checkpoints")
async def session_checkpoints(
    session_id: str, sessions: SessionService = Depends(get_session_service)
) -> dict[str, object]:
    """Rewind points of a session: the turns that changed files on disk."""
    from nova import checkpoints as checkpoint_store

    items = checkpoint_store.list_checkpoints(session_id)
    return {
        "items": [
            {
                "checkpoint_id": item.checkpoint_id,
                "label": item.label,
                "created_at": item.created_at,
                "files": item.files,
                "skipped": item.skipped,
            }
            for item in items
        ]
    }


@router.post("/api/sessions/{session_id}/checkpoints/{checkpoint_id}/restore")
async def restore_checkpoint(
    session_id: str,
    checkpoint_id: str,
    sessions: SessionService = Depends(get_session_service),
    force: bool = False,
    keep_chat: bool = False,
) -> dict[str, object]:
    """Put the files back and drop the turns after *checkpoint_id*."""
    from nova.session.errors import SessionBusy

    try:
        return await sessions.rewind(
            session_id,
            checkpoint_id,
            force=force,
            keep_chat=keep_chat,
        )
    except SessionBusy as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/api/sessions/{session_id}/messages/{message_id}/edit")
async def edit_message(
    session_id: str,
    message_id: str,
    body: MessageEditRequest,
    sessions: SessionService = Depends(get_session_service),
) -> dict[str, object]:
    """Replace a question and answer it again.

    The messages after it are dropped and the files the agent changed are put
    back, so the turn that follows answers the new question from the state the
    old question left behind.
    """
    from nova.session.errors import SessionBusy

    try:
        return await sessions.edit_message(
            session_id,
            message_id,
            body.text,
            force=body.force,
        )
    except SessionBusy as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/api/stats")
async def stats(
    session_id: str | None = None,
    days: int | None = None,
    sessions: SessionService = Depends(get_session_service),
) -> dict[str, object]:
    """Token and cost totals: one session by default, every session on request.

    Cost is an estimate priced from the catalogue, and a model the catalogue
    cannot price is reported as unknown rather than free.
    """
    try:
        return await sessions.usage(session_id, days)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/api/sessions/{session_id}/plan", response_model=SessionPlanResponse)
async def session_plan(
    session_id: str,
    sessions: SessionService = Depends(get_session_service),
) -> SessionPlanResponse:
    """Read the execution plan of this session's root.

    A subagent session id resolves to its root's plan.

    Args:
        session_id: Root or subagent session id.

    Returns:
        The root session id, goal, and steps (empty when no plan exists).

    Raises:
        HTTPException: 404 when the session does not exist.
    """
    try:
        return await sessions.plan(session_id)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/api/sessions/{session_id}/context")
async def session_context(
    session_id: str,
    sessions: SessionService = Depends(get_session_service),
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, object]:
    return await sessions.get_context(session_id, provider=provider, model=model)


@router.patch("/api/sessions/{session_id}", response_model=SessionActionResponse)
async def rename_session(
    session_id: str,
    body: RenameSessionRequest,
    sessions: SessionService = Depends(get_session_service),
) -> SessionActionResponse:
    renamed = await sessions.rename_session(session_id, body.title)
    if not renamed:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="renamed", session_id=session_id)


@router.put(
    "/api/sessions/{session_id}/workspace", response_model=SessionActionResponse
)
async def set_session_workspace(
    session_id: str,
    body: UpdateSessionWorkspaceRequest,
    sessions: SessionService = Depends(get_session_service),
) -> SessionActionResponse:
    updated = await sessions.set_session_workspace(session_id, body.workspace_dir)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="workspace_updated", session_id=session_id)


@router.get("/api/sessions/{session_id}/route", response_model=SessionRouteResponse)
async def get_session_route(
    session_id: str,
    sessions: SessionService = Depends(get_session_service),
) -> SessionRouteResponse:
    route = await sessions.get_session_route(session_id)
    if route is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionRouteResponse(**route)


@router.put("/api/sessions/{session_id}/route", response_model=SessionActionResponse)
async def set_session_route(
    session_id: str,
    body: UpdateSessionRouteRequest,
    sessions: SessionService = Depends(get_session_service),
) -> SessionActionResponse:
    updated = await sessions.set_session_route(
        session_id, body.provider, body.model, body.reasoning_effort
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="route_updated", session_id=session_id)


@router.put("/api/sessions/{session_id}/pinned", response_model=SessionActionResponse)
async def set_session_pinned(
    session_id: str,
    body: UpdateSessionPinnedRequest,
    sessions: SessionService = Depends(get_session_service),
) -> SessionActionResponse:
    updated = await sessions.set_session_pinned(session_id, body.pinned)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="pinned_updated", session_id=session_id)


@router.put("/api/sessions/{session_id}/archived", response_model=SessionActionResponse)
async def set_session_archived(
    session_id: str,
    body: SessionArchiveRequest,
    sessions: SessionService = Depends(get_session_service),
) -> SessionActionResponse:
    """Archive or unarchive a session.

    Args:
        session_id: Session to update.
        body: Desired archived state.

    Returns:
        Action response with status ``archived_updated``.

    Raises:
        HTTPException: 404 when the session does not exist.
    """
    updated = await sessions.set_session_archived(session_id, body.archived)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="archived_updated", session_id=session_id)


@router.put("/api/sessions/{session_id}/project", response_model=SessionActionResponse)
async def set_session_project(
    session_id: str,
    body: UpdateSessionProjectRequest,
    sessions: SessionService = Depends(get_session_service),
) -> SessionActionResponse:
    try:
        updated = await sessions.set_session_project(session_id, body.project_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="project_updated", session_id=session_id)


@router.delete("/api/sessions/{session_id}", response_model=SessionActionResponse)
async def delete_session(
    session_id: str,
    sessions: SessionService = Depends(get_session_service),
    delete_memories: bool = False,
) -> SessionActionResponse:
    deleted = await sessions.delete_session(session_id, delete_memories=delete_memories)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return SessionActionResponse(status="deleted", session_id=session_id)
