"""Drive a parent turn with no incoming HTTP request (sub-agent auto-wake).

When a background sub-agent finishes, its result is injected as a new turn on
the parent session. This reuses ``ChatService.chat_stream_ai_sdk`` (which
registers the agent, buffers every frame, and marks the slot done), so the
frontend picks the turn up through the same running-lights / resume path a
normal turn uses. The only extra work here is the atomic ``try_register`` gate
that serializes the wake against a live user turn, and a spawn-depth clamp so a
completion turn cannot itself trigger another wake->spawn->wake cycle.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from nova.agent.spawn import MAX_SPAWN_DEPTH, SPAWN_DEPTH
from nova.server.ai_sdk_frames import iter_parts
from nova.server.request_registry import _RESERVED
from nova.server.schemas import ChatRequest

if TYPE_CHECKING:
    from nova.server.chat_service import ChatService

log = logging.getLogger(__name__)

PartCallback = Callable[[dict[str, Any]], Awaitable[None]]


async def start_headless_turn(
    chat_service: ChatService,
    parent_id: str,
    text: str,
    metadata: dict,
    permission_mode: str | None = None,
    *,
    on_part: PartCallback | None = None,
) -> bool:
    """Start a parent turn seeded with *text*. Return False if the parent is busy.

    Args:
        chat_service: Service driving the turn.
        parent_id: Session to wake.
        text: User message seeded into the turn.
        metadata: Request metadata for the wake turn.
        permission_mode: Optional permission mode override.
        on_part: Optional observer invoked for every parsed stream part, so a
            surface can forward a headless turn to its client.
    """
    registry = chat_service.request_registry
    data_source = await chat_service._get_data_source()

    session = await data_source.get_session(parent_id)
    if session is None:
        log.info("Auto-wake dropped: parent session %s no longer exists", parent_id)
        return True

    if registry is not None and not await registry.try_register(
        parent_id, _RESERVED, origin="headless"
    ):
        return False

    agent_key = session.get("agent_key") or "main"
    request = ChatRequest(
        session_id=parent_id,
        message=text,
        agent_key=agent_key,
        metadata=metadata or {},
        permission_mode=permission_mode,
    )
    # Clamp spawn depth for the whole wake turn so a completion report cannot
    # re-delegate and loop; the existing depth ceiling refuses the spawn.
    depth_token = SPAWN_DEPTH.set(MAX_SPAWN_DEPTH)
    try:
        stream = chat_service.chat_stream_ai_sdk(request, origin="headless")
        if on_part is None:
            async for _ in stream:
                pass
        else:
            async for part in iter_parts(stream):
                await on_part(part)
    except Exception:
        log.exception("Auto-wake turn failed for parent %s", parent_id)
        if registry is not None:
            try:
                await registry.mark_done(parent_id)
            except Exception:
                log.exception("Auto-wake cleanup mark_done failed for %s", parent_id)
    finally:
        SPAWN_DEPTH.reset(depth_token)
    return True
