"""Goal rows for the sqlite repository."""

from __future__ import annotations

import asyncio
from typing import Any

import aiosqlite

from nova.db.repository import GoalStore


def _row_to_goal(row: aiosqlite.Row) -> dict[str, Any]:
    """Map a session_goals row to the goal record shape."""
    return {
        "root_session_id": row["root_session_id"],
        "goal_id": row["goal_id"],
        "objective": row["objective"],
        "status": row["status"],
        "reason": row["reason"],
        "rounds": row["rounds"],
        "max_rounds": row["max_rounds"],
        "stalls": row["stalls"],
        "boot": row["boot"],
        "last_turn_at": row["last_turn_at"],
        "updated_at": row["updated_at"],
    }


class SqliteGoalMixin(GoalStore):
    """Goal access for ``SqliteRepository``."""

    _db: aiosqlite.Connection
    _lock: asyncio.Lock

    async def _ensure_connected(self) -> None:
        raise NotImplementedError

    async def get_goal(self, root_session_id: str) -> dict[str, Any] | None:
        """Return the goal row for *root_session_id*, or None."""
        await self._ensure_connected()
        cursor = await self._db.execute(
            """SELECT root_session_id, goal_id, objective, status, reason,
                      rounds, max_rounds, stalls, boot, last_turn_at, updated_at
               FROM session_goals WHERE root_session_id = ?""",
            (root_session_id,),
        )
        row = await cursor.fetchone()
        return _row_to_goal(row) if row is not None else None

    async def save_goal(self, record: dict[str, Any]) -> None:
        """Insert or replace the goal row for its root session."""
        await self._ensure_connected()
        async with self._lock:
            await self._db.execute(
                """INSERT INTO session_goals
                   (root_session_id, goal_id, objective, status, reason,
                    rounds, max_rounds, stalls, boot, last_turn_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(root_session_id) DO UPDATE SET
                   goal_id=excluded.goal_id, objective=excluded.objective,
                   status=excluded.status, reason=excluded.reason,
                   rounds=excluded.rounds, max_rounds=excluded.max_rounds,
                   stalls=excluded.stalls, boot=excluded.boot,
                   last_turn_at=excluded.last_turn_at,
                   updated_at=excluded.updated_at""",
                (
                    record["root_session_id"],
                    record["goal_id"],
                    record["objective"],
                    record["status"],
                    record.get("reason", ""),
                    record.get("rounds", 0),
                    record.get("max_rounds", 50),
                    record.get("stalls", 0),
                    record.get("boot", ""),
                    record.get("last_turn_at", 0),
                    record["updated_at"],
                ),
            )
            await self._db.commit()

    async def delete_goal(self, root_session_id: str) -> bool:
        """Delete the goal row; False when there was none."""
        await self._ensure_connected()
        async with self._lock:
            cursor = await self._db.execute(
                "DELETE FROM session_goals WHERE root_session_id = ?",
                (root_session_id,),
            )
            await self._db.commit()
            return cursor.rowcount > 0

    async def list_active_goals(self) -> list[dict[str, Any]]:
        """Return every row whose status is still active."""
        await self._ensure_connected()
        cursor = await self._db.execute(
            """SELECT root_session_id, goal_id, objective, status, reason,
                      rounds, max_rounds, stalls, boot, last_turn_at, updated_at
               FROM session_goals WHERE status = 'active'"""
        )
        return [_row_to_goal(row) for row in await cursor.fetchall()]
