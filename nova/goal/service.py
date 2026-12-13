"""Goal state machine with persistence, no network calls."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nova.db import DataSourceProtocol

log = logging.getLogger(__name__)

MAX_OBJECTIVE = 4000
DEFAULT_MAX_ROUNDS = 50

RESTART_REASON = "The server restarted while the goal was active"

_boot_id: str | None = None


def get_boot_id() -> str:
    """Return the id of this server process, creating it on first use."""
    global _boot_id
    if _boot_id is None:
        _boot_id = uuid.uuid4().hex
    return _boot_id


@dataclass(frozen=True)
class Goal:
    """One session's goal; ``root_session_id`` stays internal."""

    root_session_id: str
    id: str
    objective: str
    status: str
    reason: str
    rounds: int
    max_rounds: int
    stalls: int
    boot: str
    last_turn_at: int
    updated_at: int

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON shape the HTTP and frontend lanes share."""
        return {
            "id": self.id,
            "objective": self.objective,
            "status": self.status,
            "reason": self.reason,
            "rounds": self.rounds,
            "max_rounds": self.max_rounds,
            "stalls": self.stalls,
            "updated_at": self.updated_at,
        }


def _from_record(record: dict[str, Any]) -> Goal:
    """Build a Goal from a repository row."""
    return Goal(
        root_session_id=str(record["root_session_id"]),
        id=str(record["goal_id"]),
        objective=str(record["objective"]),
        status=str(record["status"]),
        reason=str(record.get("reason", "")),
        rounds=int(record.get("rounds", 0)),
        max_rounds=int(record.get("max_rounds", DEFAULT_MAX_ROUNDS)),
        stalls=int(record.get("stalls", 0)),
        boot=str(record.get("boot", "")),
        last_turn_at=int(record.get("last_turn_at", 0)),
        updated_at=int(record["updated_at"]),
    )


def _to_record(goal: Goal) -> dict[str, Any]:
    """Build a repository row from a Goal."""
    return {
        "root_session_id": goal.root_session_id,
        "goal_id": goal.id,
        "objective": goal.objective,
        "status": goal.status,
        "reason": goal.reason,
        "rounds": goal.rounds,
        "max_rounds": goal.max_rounds,
        "stalls": goal.stalls,
        "boot": goal.boot,
        "last_turn_at": goal.last_turn_at,
        "updated_at": goal.updated_at,
    }


async def _resolve_root(data_source: DataSourceProtocol, session_id: str) -> str:
    """Walk the ``parent_id`` chain to the root session id.

    Children share their root's goal. A broken link or a cycle stops the
    walk at the last id seen.
    """
    root_id = session_id
    seen = {root_id}
    parent_id: str | None = None
    try:
        row = await data_source.get_session(session_id)
    except Exception:
        log.warning("goal root walk could not read session", exc_info=True)
        return root_id
    if row is None:
        return root_id
    parent_id = row.get("parent_id")
    while parent_id and parent_id not in seen:
        seen.add(parent_id)
        try:
            row = await data_source.get_session(parent_id)
        except Exception:
            log.warning("goal root walk could not read parent", exc_info=True)
            break
        if row is None:
            break
        root_id = row["id"]
        parent_id = row.get("parent_id")
    return root_id


class GoalService:
    """Persisted goal state machine for sessions."""

    def __init__(self, data_source: DataSourceProtocol) -> None:
        self._data_source = data_source

    async def get(self, session_id: str) -> Goal | None:
        """Return the goal for *session_id*'s tree, or None.

        Args:
            session_id: Any session in the tree; children read the root's goal.

        Returns:
            The goal, or None when the tree has none.
        """
        root_id = await _resolve_root(self._data_source, session_id)
        record = await self._data_source.get_goal(root_id)
        return _from_record(record) if record is not None else None

    async def set_objective(
        self, session_id: str, objective: str, max_rounds: int | None = None
    ) -> Goal:
        """Replace the tree's goal with a fresh active one.

        Args:
            session_id: Any session in the tree.
            objective: What the loop works toward; limited to 4000 characters.
            max_rounds: Round budget; defaults to 50.

        Returns:
            The new goal.

        Raises:
            ValueError: When the objective is empty or over the limit.
        """
        text = objective.strip()
        if not text:
            raise ValueError("A goal objective must not be empty.")
        if len(text) > MAX_OBJECTIVE:
            raise ValueError(
                f"A goal objective is limited to {MAX_OBJECTIVE} characters "
                f"(got {len(text)})."
            )
        root_id = await _resolve_root(self._data_source, session_id)
        now = int(time.time() * 1000)
        goal = Goal(
            root_session_id=root_id,
            id=uuid.uuid4().hex,
            objective=text,
            status="active",
            reason="",
            rounds=0,
            max_rounds=max_rounds or DEFAULT_MAX_ROUNDS,
            stalls=0,
            boot=get_boot_id(),
            last_turn_at=0,
            updated_at=now,
        )
        await self._data_source.save_goal(_to_record(goal))
        return goal

    async def pause(self, session_id: str, reason: str) -> bool:
        """Pause an active goal; False when there is none to pause."""
        goal = await self.get(session_id)
        if goal is None or goal.status != "active":
            return False
        return await self.settle(session_id, goal, "paused", reason)

    async def resume(self, session_id: str) -> bool:
        """Reactivate a paused goal with a fresh round budget start.

        Args:
            session_id: Any session in the tree.

        Returns:
            True when a paused goal was resumed.
        """
        goal = await self.get(session_id)
        if goal is None or goal.status != "paused":
            return False
        now = int(time.time() * 1000)
        resumed = Goal(
            root_session_id=goal.root_session_id,
            id=goal.id,
            objective=goal.objective,
            status="active",
            reason=goal.reason,
            rounds=1,
            max_rounds=goal.max_rounds,
            stalls=0,
            boot=get_boot_id(),
            last_turn_at=goal.last_turn_at,
            updated_at=now,
        )
        return await self._replace(goal, resumed)

    async def clear(self, session_id: str) -> bool:
        """Drop the tree's goal; False when there was none."""
        root_id = await _resolve_root(self._data_source, session_id)
        return await self._data_source.delete_goal(root_id)

    async def settle(
        self, session_id: str, goal: Goal, status: str, reason: str
    ) -> bool:
        """Move *goal* to a terminal-adjacent status with a guard.

        The row is re-read before writing: a user pause, clear, or new goal
        that landed after *goal* was read wins, and this write is dropped.

        Args:
            session_id: Any session in the tree.
            goal: The goal as last seen by the caller.
            status: The status to move to ("paused" or "complete").
            reason: Why the goal settled.

        Returns:
            True when the write landed, False when the goal moved meanwhile.
        """
        current = await self.get(session_id)
        if current is None:
            return False
        if (
            current.id != goal.id
            or current.updated_at != goal.updated_at
            or current.status != goal.status
        ):
            return False
        settled = Goal(
            root_session_id=current.root_session_id,
            id=current.id,
            objective=current.objective,
            status=status,
            reason=reason,
            rounds=current.rounds,
            max_rounds=current.max_rounds,
            stalls=current.stalls,
            boot=current.boot,
            last_turn_at=current.last_turn_at,
            updated_at=int(time.time() * 1000),
        )
        await self._data_source.save_goal(_to_record(settled))
        return True

    async def advance(
        self, session_id: str, goal: Goal, rounds: int, stalls: int, reason: str
    ) -> Goal | None:
        """Record one more round with the loop's guard; None when stale.

        Same compare-and-set as ``settle``: the user's write always wins.
        """
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != goal.id
            or current.updated_at != goal.updated_at
            or current.status != goal.status
        ):
            return None
        now = int(time.time() * 1000)
        advanced = Goal(
            root_session_id=current.root_session_id,
            id=current.id,
            objective=current.objective,
            status=current.status,
            reason=reason,
            rounds=rounds,
            max_rounds=current.max_rounds,
            stalls=stalls,
            boot=current.boot,
            last_turn_at=now,
            updated_at=now,
        )
        await self._data_source.save_goal(_to_record(advanced))
        return advanced

    async def _replace(self, expected: Goal, goal: Goal) -> bool:
        """Write *goal* only when the row still matches *expected*."""
        current = await self.get(expected.root_session_id)
        if current is None:
            return False
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return False
        await self._data_source.save_goal(_to_record(goal))
        return True

    async def pause_stale_boots(self) -> int:
        """Pause active goals armed by an earlier process.

        Returns:
            How many goals were paused.
        """
        boot = get_boot_id()
        paused = 0
        for record in await self._data_source.list_active_goals():
            if record.get("boot") == boot:
                continue
            goal = _from_record(record)
            if await self.settle(goal.root_session_id, goal, "paused", RESTART_REASON):
                paused += 1
        return paused


async def _service() -> GoalService:
    """Build a GoalService on the default data source."""
    from nova.db import get_default_data_source

    return GoalService(await get_default_data_source())


async def get(session_id: str) -> Goal | None:
    """Return the goal for *session_id*'s tree, or None."""
    return await (await _service()).get(session_id)


async def set_objective(
    session_id: str, objective: str, max_rounds: int | None = None
) -> Goal:
    """Replace the tree's goal with a fresh active one."""
    return await (await _service()).set_objective(session_id, objective, max_rounds)


async def pause(session_id: str, reason: str) -> bool:
    """Pause an active goal; False when there is none to pause."""
    return await (await _service()).pause(session_id, reason)


async def resume(session_id: str) -> bool:
    """Reactivate a paused goal; False when there is none to resume."""
    return await (await _service()).resume(session_id)


async def clear(session_id: str) -> bool:
    """Drop the tree's goal; False when there was none."""
    return await (await _service()).clear(session_id)


async def settle(session_id: str, goal: Goal, status: str, reason: str) -> bool:
    """Move *goal* to *status* unless the user moved it first."""
    return await (await _service()).settle(session_id, goal, status, reason)


async def pause_stale_boots() -> int:
    """Pause active goals armed by an earlier process."""
    return await (await _service()).pause_stale_boots()
