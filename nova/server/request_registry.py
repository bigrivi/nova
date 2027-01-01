"""Per-session request registry for parallel SSE streams.

Bounds (Wave2 Task2 contract):
- One slot per session_id; overlapping turn on the same session is refused
  with 409 (see ``try_register``). Detached slots still hold the slot, so a
  reconnecting client also gets 409 until reattach/eviction.
- Slot record: {owner, stream_sequence, state active|detached|done, last_access}.
  ``owner`` is the live Agent, or the ``_RESERVED`` marker while a stream
  reserves the session before its Agent exists.
- Concurrency: short-held global ``_map_lock`` only for dict ops, plus a
  per-session ``asyncio.Lock`` serialising same-session operations
  (serial same-session turns, independent cross-session turns).
- TTL + reaper: idle slots (no touch) older than 30 min are evicted;
  terminal (done) slots older than 10 min are evicted; global cap ~1000
  slots enforced LRU (least-recently-used first). The reaper ticks every
  60 s and is started/stopped via app lifespan hooks (``start_reaper`` /
  ``stop_reaper``); see ``nova.server.app.create_app`` lifespan.
- ``interrupt`` works on both active and detached slots and unregisters
  the slot on success (delete path terminates via ``terminate()`` in
  ``ChatService.delete_session`` before unregistering).
- No SSE shape changes, no DB changes, no new dependencies.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from novakit.agent.protocol import InterruptibleAgent

if TYPE_CHECKING:
    from nova.server.stream_buffer import StreamBuffer

log = logging.getLogger(__name__)

# Reservation marker placed by try_register while a stream reserves a session
# before its Agent exists. Approve treats it as "no active agent" (clean 404).
_RESERVED: object = object()

# TTL / reaper bounds (seconds).
IDLE_TTL = 30 * 60  # evict slots idle (no touch) longer than this
TERMINAL_TTL = 10 * 60  # evict done slots older than this
REAP_INTERVAL = 60.0  # reaper tick period
MAX_SLOTS = 1000  # global cap, enforced LRU

# Slot states.
ACTIVE = "active"
DETACHED = "detached"
DONE = "done"


@dataclass
class _Slot:
    owner: object | None = None
    stream_sequence: int = 0
    state: str = ACTIVE
    last_access: float = field(default_factory=time.monotonic)
    # Who started the turn holding this slot: "user" (user message, steer
    # kick) or "headless" (auto-wake / scheduled / goal resume). A user turn
    # may preempt a headless one, never the reverse.
    origin: str = "user"


class RequestRegistry:
    def __init__(self) -> None:
        self._map_lock = asyncio.Lock()
        self._slots: dict[str, _Slot] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._reaper_task: asyncio.Task[None] | None = None
        self._reaper_interval = REAP_INTERVAL
        self._stream_buffer: StreamBuffer | None = None
        # Per-session "slot is free for try_register" signal. Set when a slot
        # becomes DONE or is removed; cleared when a slot goes ACTIVE. The
        # auto-wake drain awaits this instead of polling slot_state, and the
        # set-on-free / clear-on-active ordering closes the lost-wakeup race.
        self._free_events: dict[str, asyncio.Event] = {}
        self._state_listener: Callable[[str, str], None] | None = None
        # Sessions whose stream has reserved a slot but has no Agent yet, and
        # where a cancel arrived in that window. Consumed by the stream as soon
        # as its Agent is live (see ``take_pending_interrupt``).
        self._interrupt_pending: set[str] = set()

    def set_state_listener(self, listener: Callable[[str, str], None] | None) -> None:
        """Register a callback fired on active/idle transitions (push, not poll)."""
        self._state_listener = listener

    def _notify_state(self, session_id: str, state: str) -> None:
        listener = self._state_listener
        if listener is not None:
            try:
                listener(session_id, state)
            except Exception:
                log.exception("session state listener failed for %s", session_id)

    def _free_event_locked(self, session_id: str) -> asyncio.Event:
        event = self._free_events.get(session_id)
        if event is None:
            event = asyncio.Event()
            self._free_events[session_id] = event
        return event

    def _mark_active_locked(self, session_id: str) -> None:
        self._free_event_locked(session_id).clear()
        self._notify_state(session_id, "active")

    def _mark_free_locked(self, session_id: str) -> None:
        self._free_event_locked(session_id).set()
        self._notify_state(session_id, "idle")

    def _is_free_locked(self, session_id: str) -> bool:
        slot = self._slots.get(session_id)
        return slot is None or slot.state == DONE

    def _evict_free_locked(self, session_id: str) -> None:
        event = self._free_events.pop(session_id, None)
        if event is not None:
            event.set()
        self._notify_state(session_id, "idle")

    async def wait_free(self, session_id: str) -> None:
        """Resolve once *session_id* has no ACTIVE/DETACHED slot.

        Returns immediately if the slot is already free; otherwise awaits the
        free signal set when the current turn reaches DONE or is removed.
        """
        async with self._map_lock:
            if self._is_free_locked(session_id):
                return
            event = self._free_event_locked(session_id)
        await event.wait()

    async def is_free(self, session_id: str) -> bool:
        async with self._map_lock:
            return self._is_free_locked(session_id)

    def note_activity(self, session_id: str) -> None:
        """Refresh an ACTIVE slot's idle clock without taking the locks.

        `last_access` is the only thing between a live turn and the reaper. A
        stream produces no touch of its own -- the registry only learns about a
        session when it is registered, resumed, or asked about -- so a turn that
        keeps running past IDLE_TTL looked abandoned and had its entry and buffer
        discarded underneath it. That is what made `interrupt` silently fail for
        a long session, and what let a second message start a turn alongside the
        first.

        A DETACHED slot is deliberately not refreshed: its client is gone, so
        "still producing frames" is not evidence that anyone will read them. That
        turn is the one the reaper must eventually stop -- a prompt nobody can
        answer keeps heartbeating forever otherwise.

        Deliberately unlocked: it writes one float on a slot that already
        exists, and a reader seeing a timestamp one frame old is harmless when
        the margin is a 30-minute TTL.

        Args:
            session_id: The session whose turn is still making progress.
        """
        slot = self._slots.get(session_id)
        if slot is not None and slot.state == ACTIVE:
            slot.last_access = time.monotonic()

    # ── internal helpers (map ops only, short-held global lock) ──

    async def _session_lock(self, session_id: str) -> asyncio.Lock:
        async with self._map_lock:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = asyncio.Lock()
                self._session_locks[session_id] = lock
            return lock

    def _touch_locked(self, session_id: str, now: float | None = None) -> None:
        slot = self._slots.get(session_id)
        if slot is not None:
            slot.last_access = now if now is not None else time.monotonic()

    # ── registration ──

    async def register(
        self,
        session_id: str,
        agent: InterruptibleAgent,
        origin: str | None = None,
    ) -> None:
        """Bind *agent* to *session_id* (active state, touch, bump sequence).

        Args:
            session_id: Session to bind.
            agent: Live agent owning the turn.
            origin: Turn source ("user" or "headless"). None keeps the slot's
                current origin, so a reservation made by ``try_register`` is
                not overwritten with the default when the agent binds later.
        """
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            sequence_number = (slot.stream_sequence + 1) if slot is not None else 0
            resolved = origin
            if resolved is None:
                resolved = slot.origin if slot is not None else "user"
            self._slots[session_id] = _Slot(
                owner=agent,
                stream_sequence=sequence_number,
                state=ACTIVE,
                last_access=time.monotonic(),
                origin=resolved,
            )
            self._mark_active_locked(session_id)
            self._enforce_cap_locked()

    async def acquire_user_slot(self, session_id: str) -> bool:
        """Reserve *session_id* for a user turn, preempting a headless turn.

        A user message wins over an auto-wake/scheduled/goal headless turn
        nobody is watching; a colliding user turn is refused so the caller can
        surface its own busy response.

        Returns:
            True when the slot is reserved for the user turn.
        """
        if await self.try_register(session_id, _RESERVED, origin="user"):
            return True
        if not await self.interrupt_if_headless(session_id):
            return False
        await self.wait_free(session_id)
        return await self.try_register(session_id, _RESERVED, origin="user")

    async def try_register(
        self, session_id: str, agent: object, origin: str = "user"
    ) -> bool:
        """Atomically reserve a session slot; False if already held.

        The stream endpoint uses this with _RESERVED to refuse overlapping
        turns on one session with 409 instead of silently overwriting the
        entry, which used to orphan live approvals (approve → 404).
        Detached slots still hold the slot (409); done slots are free.

        Args:
            session_id: Session to reserve.
            agent: Reservation owner (usually _RESERVED until the agent binds).
            origin: Turn source ("user" or "headless"), recorded on the slot.
        """
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            if slot is not None and slot.state in (ACTIVE, DETACHED):
                return False
            sequence_number = (slot.stream_sequence + 1) if slot is not None else 0
            self._slots[session_id] = _Slot(
                owner=agent,
                stream_sequence=sequence_number,
                state=ACTIVE,
                last_access=time.monotonic(),
                origin=origin,
            )
            # A cancel recorded against a turn that never got an Agent must not
            # outlive it; the next turn on this session starts clean.
            self._interrupt_pending.discard(session_id)
            self._mark_active_locked(session_id)
            self._enforce_cap_locked()
            return True

    async def unregister_if_current(self, session_id: str, agent: object) -> bool:
        """Remove the entry only if it still belongs to *agent*.

        A stream that ends must not delete a newer reservation made after
        delete_session or a concurrent request took the slot.
        """
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            if slot is not None and slot.owner is agent:
                del self._slots[session_id]
                self._mark_free_locked(session_id)
                return True
            return False

    async def unregister(self, session_id: str) -> None:
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            self._slots.pop(session_id, None)
            self._mark_free_locked(session_id)

    async def get(self, session_id: str) -> object | None:
        """Return the slot owner (Agent or _RESERVED), touching the slot."""
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            if slot is None:
                return None
            slot.last_access = time.monotonic()
            return slot.owner

    async def interrupt(self, session_id: str) -> bool:
        """Interrupt the slot owner; works on active and detached slots.

        On success the slot is unregistered (terminal), so a later
        try_register on the session succeeds instead of 409.

        A slot that only holds a reservation is answered True and remembered:
        the stream has the session but the Agent is still being built, so there
        is nothing to set yet. ``take_pending_interrupt`` is what applies it
        once the Agent exists -- answering False here instead was a cancel the
        client believed in and the server silently ignored.
        """
        lock = await self._session_lock(session_id)
        async with lock:
            async with self._map_lock:
                slot = self._slots.get(session_id)
                owner = slot.owner if slot is not None else None
                if owner is _RESERVED:
                    self._interrupt_pending.add(session_id)
            if owner is None:
                return False
            if owner is _RESERVED:
                return True
            if not await self._interrupt_owner(session_id, owner):
                return False
            async with self._map_lock:
                current = self._slots.get(session_id)
                if current is not None and current.owner is owner:
                    del self._slots[session_id]
                    self._mark_free_locked(session_id)
            return True

    async def interrupt_if_headless(self, session_id: str) -> bool:
        """Interrupt the slot only when its turn is headless.

        A user message must win over a background turn (auto-wake, scheduled,
        goal resume) that nobody is watching; a user turn is never preempted
        this way and still gets the 409 path.

        Returns:
            True when the headless slot was interrupted, False otherwise --
                including when there is no slot or the owner has no
                interruptible hook.
        """
        async with self._map_lock:
            slot = self._slots.get(session_id)
            if slot is None or slot.origin != "headless":
                return False
        return await self.interrupt(session_id)

    async def _interrupt_owner(self, session_id: str, owner: object) -> bool:
        """Call an owner's interrupt hook, reporting False when it has none.

        The hook may be sync or a coroutine. ``owner`` stays object-typed because
        reservations and test doubles also occupy slots; ``register`` is the
        point where a live owner must satisfy ``InterruptibleAgent``.

        Args:
            session_id: Slot being interrupted.
            owner: Current slot owner.

        Returns:
            True when an interrupt hook ran without raising.
        """
        interrupt_fn = getattr(owner, "interrupt", None)
        if interrupt_fn is None:
            return False
        try:
            result = interrupt_fn()
            if inspect.isawaitable(result):
                await result
        except Exception:
            log.exception("registry interrupt failed for %s", session_id)
            return False
        return True

    async def take_pending_interrupt(self, session_id: str) -> bool:
        """Consume a cancel that arrived while the session had no Agent.

        The stream calls this once its Agent is live and its turn has begun:
        the turn's start resets the abort event, so an interrupt set any earlier
        would be erased by that reset rather than acted on.

        Returns:
            True when a pending interrupt was waiting, and it is now consumed.
        """
        async with self._map_lock:
            if session_id not in self._interrupt_pending:
                return False
            self._interrupt_pending.discard(session_id)
            return True

    # ── detach / reattach / touch ──

    async def detach(self, session_id: str) -> bool:
        """Mark an active slot detached (client gone, stream parked).

        Detached slots keep holding the slot: try_register → False (409).
        """
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            if slot is None or slot.state != ACTIVE:
                return False
            slot.state = DETACHED
            slot.last_access = time.monotonic()
            return True

    async def reattach(self, session_id: str, agent: object) -> bool:
        """Rebind a detached slot to a resumed stream agent."""
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            if slot is None or slot.state != DETACHED:
                return False
            slot.owner = agent
            slot.state = ACTIVE
            slot.stream_sequence += 1
            slot.last_access = time.monotonic()
            self._mark_active_locked(session_id)
            return True

    async def touch(self, session_id: str) -> bool:
        """Refresh last_access; False if no slot."""
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            if session_id not in self._slots:
                return False
            self._touch_locked(session_id)
            return True

    async def mark_done(self, session_id: str) -> bool:
        """Mark a slot terminal (done) while keeping it for resume/status.

        Done slots are free for ``try_register`` and are evicted by the
        reaper after TERMINAL_TTL; the attached stream buffer is retained
        until then so ``replay_since`` and ``/stream/status`` keep working.
        """
        lock = await self._session_lock(session_id)
        async with lock, self._map_lock:
            slot = self._slots.get(session_id)
            if slot is None:
                return False
            slot.state = DONE
            slot.last_access = time.monotonic()
            self._mark_free_locked(session_id)
            return True

    def attach_buffer(self, buffer: StreamBuffer | None) -> None:
        """Bind a StreamBuffer whose lifetime tracks slot eviction.

        Evicted sessions are discarded from the buffer on the same reaper
        tick, and orphan buffers (slot already gone) are swept by the
        buffer's own idle TTL.
        """
        self._stream_buffer = buffer

    def is_watched(self, session_id: str) -> bool:
        """Whether a live client currently follows this session's turn.

        True only for an ACTIVE slot whose origin is "headless": the turn runs
        without an HTTP request of its own, so the only way someone watches
        it is a client tailing it (the TUI reattaches to the slot, which puts
        the state back to ACTIVE -- exactly the signal the approval wait
        needs). A user turn's slot is ACTIVE too, but nobody asks this about
        user sessions: attended approvals wait forever either way.

        DETACHED (client gone, stream parked) and missing slots answer False:
        nothing is watching, so an approval must count down. DONE answers
        False for the same reason -- the turn is over.

        Deliberately unlocked like ``note_activity``: the approval wait polls
        this every heartbeat, and a read that is one tick stale only moves the
        countdown by one tick.

        Args:
            session_id: The session whose turn may be watched.

        Returns:
            True when the session holds an ACTIVE headless slot.
        """
        slot = self._slots.get(session_id)
        return slot is not None and slot.state == ACTIVE and slot.origin == "headless"

    # ── TTL eviction + reaper ──

    def _enforce_cap_locked(self) -> list[str]:
        """Drop LRU slots while over MAX_SLOTS (call with map lock held)."""
        overflow = len(self._slots) - MAX_SLOTS
        if overflow <= 0:
            return []
        # Terminal slots first, then oldest last_access.
        ordered = sorted(
            self._slots.items(),
            key=lambda kv: (0 if kv[1].state == DONE else 1, kv[1].last_access),
        )
        evicted = [session_id for session_id, _ in ordered[:overflow]]
        for session_id in evicted:
            self._slots.pop(session_id, None)
            self._evict_free_locked(session_id)
        buffer = self._stream_buffer
        if buffer is not None:
            discard = getattr(buffer, "discard", None)
            if discard is not None:
                for session_id in evicted:
                    try:
                        discard(session_id)
                    except Exception:
                        log.exception(
                            "cap-eviction buffer discard failed for %s", session_id
                        )
        return evicted

    async def evict_idle(self, now: float | None = None) -> list[str]:
        """Evict idle>30min + terminal>10min slots; enforce LRU cap.

        *now* is injectable for time-mocked unit tests (monotonic clock).
        Returns the evicted session ids.
        """
        current = now if now is not None else time.monotonic()
        evicted: list[str] = []
        # Snapshot under the map lock, mutate under per-session locks to keep
        # the global lock short-held.
        async with self._map_lock:
            candidates = list(self._slots.items())
        buffer = self._stream_buffer
        for session_id, slot in candidates:
            stale_idle = (current - slot.last_access) > IDLE_TTL
            stale_done = (
                slot.state == DONE and (current - slot.last_access) > TERMINAL_TTL
            )
            if not (stale_idle or stale_done):
                continue
            lock = await self._session_lock(session_id)
            async with lock:
                discarded = False
                abandoned_owner: object | None = None
                async with self._map_lock:
                    live = self._slots.get(session_id)
                    if live is None:
                        continue
                    if (current - live.last_access) > IDLE_TTL or (
                        live.state == DONE
                        and (current - live.last_access) > TERMINAL_TTL
                    ):
                        del self._slots[session_id]
                        self._evict_free_locked(session_id)
                        evicted.append(session_id)
                        discarded = True
                        # A detached owner is a turn nobody is watching: its
                        # client is gone and, once the buffer goes, it can never
                        # reattach. Left alone it waits forever on whatever it
                        # was doing -- a pending approval is the usual case --
                        # and a later message on the session starts a second
                        # turn alongside it.
                        #
                        # An ACTIVE owner is deliberately left running: nothing
                        # touches a slot while its stream is flowing, so a
                        # legitimately long turn also looks stale here, and
                        # interrupting it would kill live work.
                        if live.state == DETACHED and live.owner is not _RESERVED:
                            abandoned_owner = live.owner
                if abandoned_owner is not None:
                    await self._interrupt_owner(session_id, abandoned_owner)
                # P1: discard the buffer while still holding the per-session
                # lock. A concurrent try_register for the same session blocks
                # on this lock, so its fresh frames can no longer slip in
                # between the slot delete and a deferred post-loop discard.
                if discarded and buffer is not None:
                    discard = getattr(buffer, "discard", None)
                    if discard is not None:
                        try:
                            discard(session_id)
                        except Exception:
                            log.exception(
                                "eviction buffer discard failed for %s", session_id
                            )
        if buffer is not None:
            sweep = getattr(buffer, "evict_idle", None)
            if sweep is not None:
                try:
                    sweep(now=current)
                except Exception:
                    log.exception("stream-buffer sweep failed")
        async with self._map_lock:
            self._enforce_cap_locked()
        return evicted

    async def _reaper_loop(self, interval: float) -> None:
        try:
            while True:
                await asyncio.sleep(interval)
                try:
                    await self.evict_idle()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("request-registry reaper tick failed")
        except asyncio.CancelledError:
            pass

    def start_reaper(self, interval: float = REAP_INTERVAL) -> None:
        """Start the 60s background reaper (idempotent; lifespan hook)."""
        if self._reaper_task is not None and not self._reaper_task.done():
            return
        self._reaper_interval = interval
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("request-registry reaper not started: no running loop")
            return
        self._reaper_task = loop.create_task(self._reaper_loop(interval))

    async def stop_reaper(self) -> None:
        """Stop the background reaper (idempotent; lifespan hook)."""
        task, self._reaper_task = self._reaper_task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("request-registry reaper stop failed")

    # ── introspection (tests/diagnostics) ──

    async def slot_state(self, session_id: str) -> str | None:
        async with self._map_lock:
            slot = self._slots.get(session_id)
            return slot.state if slot is not None else None

    async def slot_origin(self, session_id: str) -> str | None:
        """Return the origin ("user"/"headless") recorded on the slot.

        Returns:
            The slot's origin, or None when there is no slot.
        """
        async with self._map_lock:
            slot = self._slots.get(session_id)
            return slot.origin if slot is not None else None

    async def active_stream_states(self) -> dict[str, str]:
        """Snapshot session_id -> state for in-flight streams.

        Only ``active``/``detached`` slots are reported; ``done`` slots and
        unknown sessions are omitted. The sidebar polls this to mark running
        threads after a reload.
        """
        async with self._map_lock:
            return {
                session_id: slot.state
                for session_id, slot in self._slots.items()
                if slot.state in (ACTIVE, DETACHED)
            }

    async def size(self) -> int:
        async with self._map_lock:
            return len(self._slots)
