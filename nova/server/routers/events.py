"""Server-sent session-state events (push replacement for the /active poll).

One SSE connection per client: on connect it emits a ``snapshot`` frame with the
currently-active session ids plus the retained background tasks, then streams
``state`` frames (active/idle) as the RequestRegistry reports transitions
through the SessionEventBus, plus ``title`` frames when a background job
regenerates a session title, ``task`` frames when a background task is
created or changes status, and ``goal`` frames when a session goal is set,
advances a round, settles, or is cleared (``goal`` is null then). A periodic
ping after 15 seconds without traffic keeps the connection alive through
idle proxies while a shorter poll timeout still checks shutdown and client
disconnect promptly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from nova.server.deps import get_session_event_bus, is_server_stopping
from nova.server.session_event_bus import SessionEventBus

log = logging.getLogger(__name__)

router = APIRouter()

_POLL_INTERVAL_SECONDS = 2.0
_PING_INTERVAL_SECONDS = 15.0


def _frame(payload: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(payload).encode("utf-8") + b"\n\n"


@router.get("/api/events")
async def session_events(
    http_request: Request, bus: SessionEventBus = Depends(get_session_event_bus)
) -> StreamingResponse:
    queue = bus.subscribe()

    def task_snapshot() -> list[dict[str, object]]:
        context = getattr(http_request.app.state, "context", None)
        manager = getattr(context, "background_task_manager", None)
        if manager is None:
            return []
        from nova.tasks.models import TERMINAL_STATUSES

        # Terminal tasks carry their output so a tool card mounted from history
        # shows the final result, not the stale "still running" handle.
        return [
            record.to_dict(include_output=record.status in TERMINAL_STATUSES)
            for record in manager.list_all()
        ]

    async def event_stream() -> AsyncIterator[bytes]:
        try:
            yield _frame(
                {
                    "type": "snapshot",
                    "active": bus.snapshot(),
                    "tasks": task_snapshot(),
                    "plugins": bus.plugin_snapshot(),
                }
            )
            last_write = time.monotonic()
            while True:
                if is_server_stopping(http_request):
                    break
                try:
                    item = await asyncio.wait_for(
                        queue.get(), timeout=_POLL_INTERVAL_SECONDS
                    )
                except TimeoutError:
                    if (
                        is_server_stopping(http_request)
                        or await http_request.is_disconnected()
                    ):
                        break
                    now = time.monotonic()
                    if now - last_write >= _PING_INTERVAL_SECONDS:
                        yield b": ping\n\n"
                        last_write = now
                    continue
                if item is None:
                    break
                yield _frame(item)
                last_write = time.monotonic()
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
