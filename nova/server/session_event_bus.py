"""Process-level session event bus for push-based UI updates.

Replaces the frontend's periodic ``/active`` poll: the RequestRegistry pushes
active/idle transitions here, and each connected client holds one SSE
subscription that receives a snapshot on connect followed by live deltas. A
sub-agent auto-wake flips its parent session to ``active`` the instant the
headless turn registers, so the client learns immediately instead of up to one
poll interval late.

The bus also carries one-shot data events (a regenerated session title, a
background task state change) that are not state transitions, so they skip the
active-set de-duplication.

Fan-out mirrors StreamBuffer: one bounded ``asyncio.Queue`` per connection,
published with ``put_nowait`` so a slow client drops events rather than
blocking the registry's turn path.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from typing import Any

log = logging.getLogger(__name__)

CONNECTION_QUEUE_MAXSIZE = 256
# Retained plugin frames are capped per (session_id, plugin_id) pair.
RETAINED_PLUGIN_KINDS_PER_SESSION_PLUGIN = 32


class SessionEventBus:
    def __init__(self) -> None:
        self._active: set[str] = set()
        self._subscribers: list[asyncio.Queue] = []
        # (session_id, plugin_id, kind) -> frame, in least-recently-used order.
        self._retained_plugins: OrderedDict[
            tuple[str | None, str, str], dict[str, Any]
        ] = OrderedDict()

    def publish(self, session_id: str, state: str) -> None:
        """Record an active/idle transition and broadcast it to subscribers.

        On an actual active->idle transition the session's retained plugin
        frames are dropped: a session that finished its turn no longer
        needs them replayed into the snapshot. Retained plugin frames are
        session-scoped UI state, so this is the cleanup point for session
        close; DETACHED slot expiry funnels through the same idle path
        wherever the registry reports it, and ``clear_retained`` covers
        explicit cleanup.
        """
        if state == "active":
            if session_id in self._active:
                return
            self._active.add(session_id)
        else:
            if session_id not in self._active:
                return
            self._active.discard(session_id)
            self.clear_retained(session_id=session_id)
        self._broadcast({"type": "state", "session_id": session_id, "state": state})

    def publish_title(self, session_id: str, title: str) -> None:
        """Broadcast a regenerated session title.

        Not a transition, so it is emitted even when the session is idle and
        must not be folded into the active-set de-duplication.
        """
        self._broadcast({"type": "title", "session_id": session_id, "title": title})

    def publish_task(self, task: dict) -> None:
        """Broadcast a background task snapshot after it was created or changed.

        Tasks are pushed rather than polled: the client renders status from
        these frames plus the connect snapshot, so no ``/api/tasks`` loop is
        needed to notice a task appearing or finishing.
        """
        self._broadcast({"type": "task", "task": task})

    def publish_goal(self, session_id: str, goal: dict[str, object] | None) -> None:
        """Broadcast a session goal state change.

        A ``goal`` frame means the goal itself changed (set, advanced a
        round, settled, cleared); a ``state`` frame only means a turn started
        or finished. Clients render round progress from these frames.
        """
        self._broadcast({"type": "goal", "session_id": session_id, "goal": goal})

    def publish_loop(self, session_id: str, loop: dict | None) -> None:
        """Broadcast a session loop state change (set, tick, settle, stop)."""
        self._broadcast({"type": "loop", "session_id": session_id, "loop": loop})

    def publish_plan(self, session_id: str, plan: dict) -> None:
        """Broadcast a session plan change.

        One-shot like ``publish_goal``/``publish_loop``: every call is
        emitted, even for an idle session, and the active snapshot is
        left untouched. ``plan`` carries the stored shape (``goal`` plus
        ``steps`` with snake_case keys).
        """
        self._broadcast({"type": "plan", "session_id": session_id, "plan": plan})

    def publish_plugin(
        self,
        plugin_id: str,
        kind: str,
        data: Any,
        *,
        session_id: str | None = None,
        retained: bool = False,
    ) -> None:
        """Broadcast one plugin frame and optionally retain it for snapshots.

        Frame shape: ``{"type": "plugin", "plugin_id", "kind",
        "session_id", "data"}``. When ``retained`` is true the frame is
        stored under ``(session_id, plugin_id, kind)`` so clients that
        connect later receive it in the snapshot; republishing a kind
        replaces its frame and refreshes its recency.
        """
        frame: dict[str, Any] = {
            "type": "plugin",
            "plugin_id": plugin_id,
            "kind": kind,
            "session_id": session_id,
            "data": data,
        }
        if retained:
            self._retain_plugin_frame(frame)
        self._broadcast(frame)

    def _retain_plugin_frame(self, frame: dict[str, Any]) -> None:
        key = (frame["session_id"], frame["plugin_id"], frame["kind"])
        retained = self._retained_plugins
        if key in retained:
            retained[key] = dict(frame)
            retained.move_to_end(key)
            return
        siblings = [
            existing
            for existing in retained
            if existing[0] == key[0] and existing[1] == key[1]
        ]
        while len(siblings) >= RETAINED_PLUGIN_KINDS_PER_SESSION_PLUGIN:
            oldest = siblings.pop(0)
            del retained[oldest]
            log.debug(
                "Evicting retained plugin frame %r: over the %d-kind cap "
                "for session %r / plugin %r",
                oldest[2],
                RETAINED_PLUGIN_KINDS_PER_SESSION_PLUGIN,
                oldest[0],
                oldest[1],
            )
        retained[key] = dict(frame)

    def plugin_snapshot(self) -> list[dict[str, Any]]:
        """Copies of the retained plugin frames, oldest retained first."""
        return [dict(frame) for frame in self._retained_plugins.values()]

    def clear_retained(
        self, session_id: str | None = None, plugin_id: str | None = None
    ) -> None:
        """Drop retained plugin frames matching the given filters.

        ``None`` matches any session/plugin, so calling with no arguments
        clears every retained plugin frame.
        """
        for key in list(self._retained_plugins):
            if session_id is not None and key[0] != session_id:
                continue
            if plugin_id is not None and key[1] != plugin_id:
                continue
            del self._retained_plugins[key]

    def clear_plugin_retained(self, plugin_id: str) -> None:
        """Drop every retained plugin frame belonging to ``plugin_id``."""
        self.clear_retained(plugin_id=plugin_id)

    def _broadcast(self, frame: dict) -> None:
        for queue in self._subscribers:
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                continue

    def snapshot(self) -> list[str]:
        """The currently-active session ids, for a client connecting mid-flight."""
        return sorted(self._active)

    def subscribe(self, maxsize: int = CONNECTION_QUEUE_MAXSIZE) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        try:
            self._subscribers.remove(queue)
        except ValueError:
            pass

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def close_all(self) -> None:
        """Wake every subscriber with a close sentinel so SSE handlers exit.

        Called on server shutdown: without this, permanently-open event streams
        hold their HTTP connections and the server cannot finish graceful
        shutdown (Ctrl+C appears to do nothing).
        """
        for queue in self._subscribers:
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:
                continue
        self._subscribers.clear()
