"""Per-session steer inbox: user messages that chase a running turn.

A steer arrives while a turn may already be running. When the session is idle
the service starts a fresh turn with the queued items; when it is busy the
agent loop picks them up through ``poll_inbox`` between turns. Both paths drain
the same deque, so no steer is delivered twice.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass, field

from novakit.agent.messages import build_user_message
from novakit.agent.ports import InjectedMessage

from nova.server.schemas import AttachmentData

#: How many steers one session may hold before new ones are refused with 409.
MAX_STEERS_PER_SESSION = 20


class SteerInboxFull(ValueError):
    """A session already holds the maximum number of queued steers."""


@dataclass
class SteerItem:
    """One queued steer: what the model reads and what the transcript shows."""

    message: str
    display_text: str | None = None
    attachments: list[AttachmentData] = field(default_factory=list)
    #: Stable handle the client uses to cancel this item before delivery.
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


class SteerInbox:
    """FIFO queues of steers, keyed by session id. Not a singleton."""

    def __init__(self, max_per_session: int = MAX_STEERS_PER_SESSION) -> None:
        self._max_per_session = max_per_session
        self._queues: dict[str, deque[SteerItem]] = {}

    def enqueue(self, session_id: str, item: SteerItem) -> int:
        """Append *item* to the session queue.

        Args:
            session_id: Session the steer belongs to.
            item: The queued steer.

        Returns:
            The 1-based queue length after appending.

        Raises:
            SteerInboxFull: When the session already holds the maximum.
        """
        queue = self._queues.setdefault(session_id, deque())
        if len(queue) >= self._max_per_session:
            raise SteerInboxFull(
                f"session '{session_id}' already holds {len(queue)} steers"
            )
        queue.append(item)
        return len(queue)

    def pop_all(self, session_id: str) -> list[SteerItem]:
        """Remove and return every queued steer for *session_id*, oldest first."""
        queue = self._queues.get(session_id)
        if not queue:
            return []
        items = list(queue)
        queue.clear()
        return items

    async def drain(self, session_id: str) -> list[InjectedMessage]:
        """Remove every queued steer and convert it for the agent loop.

        Image extraction reuses ``build_user_message`` and keeps only its
        image payload, so the busy-turn path reads the same bytes the idle
        path (which goes through ``ChatRequest.attachments``) reads.
        """
        items = self.pop_all(session_id)
        injected: list[InjectedMessage] = []
        for item in items:
            attachments = [att.model_dump() for att in item.attachments]
            _, images, _ = build_user_message(item.message, attachments)
            injected.append(
                InjectedMessage(
                    content=item.message,
                    display_text=item.display_text,
                    images=images,
                )
            )
        return injected

    def has_pending(self, session_id: str) -> bool:
        """Whether *session_id* holds any undelivered steer."""
        return bool(self._queues.get(session_id))

    def remove(self, session_id: str, item_id: str) -> bool:
        """Drop one undelivered steer by its client-facing id.

        Args:
            session_id: Session the steer belongs to.
            item_id: The id returned when the steer was enqueued.

        Returns:
            True when an item was found and removed; False when it was already
            delivered or never existed.
        """
        queue = self._queues.get(session_id)
        if not queue:
            return False
        for item in queue:
            if item.id == item_id:
                queue.remove(item)
                if not queue:
                    self._queues.pop(session_id, None)
                return True
        return False

    def __len__(self) -> int:
        """Total queued steers across all sessions."""
        return sum(len(queue) for queue in self._queues.values())
