"""Shared background-task auto-wake runtime for Nova surfaces.

A surface that owns a ``ChatService`` installs ``TaskAutoWake`` to turn
completed detached background tasks into coalesced headless turns on the parent
session. ``WakeScheduler`` serializes per parent and respects the request
registry's one-turn-per-session gate; an optional ``on_part`` observer receives
each parsed stream part so the surface can forward auto-woken turns to its
client.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from nova.server.headless_turn import start_headless_turn
from nova.server.wake_scheduler import WakeScheduler
from nova.tasks.manager import get_background_task_manager
from nova.tasks.models import TaskRecord
from nova.tasks.wake import format_wake_message, should_wake_parent

if TYPE_CHECKING:
    from nova.server.chat_service import ChatService
    from nova.tasks.manager import BackgroundTaskManager

log = logging.getLogger(__name__)

PartObserver = Callable[[str, dict[str, Any]], Awaitable[None]]


class TaskAutoWake:
    """Wire background task completions to headless parent-session turns."""

    def __init__(
        self,
        chat_service: ChatService,
        *,
        task_manager: BackgroundTaskManager | None = None,
        on_part: PartObserver | None = None,
        should_wake: Callable[[TaskRecord], bool] = should_wake_parent,
        can_start: Callable[[str], bool] | None = None,
    ) -> None:
        """Create the runtime around one ChatService.

        Args:
            chat_service: Turn runtime whose registry gates and scheduler wake.
            task_manager: Process task manager; resolved lazily when omitted.
            on_part: Optional observer for every parsed part of wake turns.
            should_wake: Predicate deciding whether a completed task wakes.
            can_start: Optional guard checked before starting a queued wake.
        """
        self._chat_service = chat_service
        self._task_manager = task_manager
        self._on_part = on_part
        self._should_wake = should_wake
        self._can_start = can_start
        self._started = False
        registry = chat_service.request_registry
        self._scheduler = WakeScheduler(
            start_turn=self._start_turn,
            wait_free=registry.wait_free,
        )

    @property
    def scheduler(self) -> WakeScheduler:
        """The wake scheduler draining completions for this runtime."""
        return self._scheduler

    def start(self) -> None:
        """Install the task manager completion listener."""
        if self._started:
            return
        manager = self._task_manager or get_background_task_manager()
        self._task_manager = manager
        manager.set_completion_listener(self._on_complete)
        self._started = True

    async def close(self) -> None:
        """Detach the listener and cancel queued wake drains."""
        if not self._started:
            return
        self._started = False
        if self._task_manager is not None:
            self._task_manager.set_completion_listener(None)
        await self._scheduler.close()

    def discard_session(self, session_id: str) -> None:
        """Drop queued wakes for a session that is no longer served."""
        self._scheduler.discard_parent(session_id)

    async def _start_turn(
        self, parent_id: str, text: str, metadata: dict[str, Any]
    ) -> bool:
        if self._can_start is not None and not self._can_start(parent_id):
            return True
        observer = self._on_part

        async def _observe(part: dict[str, Any]) -> None:
            if observer is not None:
                await observer(parent_id, part)

        return await start_headless_turn(
            self._chat_service,
            parent_id,
            text,
            metadata,
            on_part=_observe if observer is not None else None,
        )

    def _on_complete(self, record: TaskRecord) -> None:
        if not self._should_wake(record):
            return
        self._scheduler.enqueue(
            record.session_id,
            record.task_id,
            format_wake_message(record),
        )
