"""Goal rows for the sqlite repository."""

from __future__ import annotations

import asyncio
from typing import Any

import aiosqlite

from nova.db.repository import GoalStore


def _row_to_goal(row: aiosqlite.Row) -> dict[str, Any]:
    """Map a session_goals row to the goal record shape."""
    cols = set(row.keys())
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
        "token_budget": row["token_budget"] if "token_budget" in cols else None,
        "tokens_used": row["tokens_used"]
        if "tokens_used" in cols and row["tokens_used"] is not None
        else 0,
        "parse_failures": row["parse_failures"]
        if "parse_failures" in cols and row["parse_failures"] is not None
        else 0,
        "transport_failures": row["transport_failures"]
        if "transport_failures" in cols and row["transport_failures"] is not None
        else 0,
        "gates": row["gates"]
        if "gates" in cols and row["gates"] is not None
        else "[]",
        "contract": row["contract"]
        if "contract" in cols and row["contract"] is not None
        else "{}",
        "waiting_on_pid": row["waiting_on_pid"]
        if "waiting_on_pid" in cols
        else None,
        "waiting_on_session": row["waiting_on_session"]
        if "waiting_on_session" in cols and row["waiting_on_session"] is not None
        else "",
        "waiting_until": row["waiting_until"]
        if "waiting_until" in cols and row["waiting_until"] is not None
        else 0,
        "waiting_reason": row["waiting_reason"]
        if "waiting_reason" in cols and row["waiting_reason"] is not None
        else "",
        "waiting_since": row["waiting_since"]
        if "waiting_since" in cols and row["waiting_since"] is not None
        else 0,
        "blocker_checks": row["blocker_checks"]
        if "blocker_checks" in cols and row["blocker_checks"] is not None
        else 0,
        "next_blocker_check_at": row["next_blocker_check_at"]
        if "next_blocker_check_at" in cols
        and row["next_blocker_check_at"] is not None
        else 0,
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
                      rounds, max_rounds, stalls, boot, last_turn_at, updated_at,
                      token_budget, tokens_used, parse_failures,
                      transport_failures, gates, contract,
                      waiting_on_pid, waiting_on_session, waiting_until,
                      waiting_reason, waiting_since, blocker_checks,
                      next_blocker_check_at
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
                    rounds, max_rounds, stalls, boot, last_turn_at, updated_at,
                    token_budget, tokens_used, parse_failures,
                    transport_failures, gates, contract,
                    waiting_on_pid, waiting_on_session, waiting_until,
                    waiting_reason, waiting_since, blocker_checks,
                    next_blocker_check_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(root_session_id) DO UPDATE SET
                   goal_id=excluded.goal_id, objective=excluded.objective,
                   status=excluded.status, reason=excluded.reason,
                   rounds=excluded.rounds, max_rounds=excluded.max_rounds,
                   stalls=excluded.stalls, boot=excluded.boot,
                   last_turn_at=excluded.last_turn_at,
                   updated_at=excluded.updated_at,
                   token_budget=excluded.token_budget,
                   tokens_used=excluded.tokens_used,
                   parse_failures=excluded.parse_failures,
                   transport_failures=excluded.transport_failures,
                   gates=excluded.gates, contract=excluded.contract,
                   waiting_on_pid=excluded.waiting_on_pid,
                   waiting_on_session=excluded.waiting_on_session,
                   waiting_until=excluded.waiting_until,
                   waiting_reason=excluded.waiting_reason,
                   waiting_since=excluded.waiting_since,
                   blocker_checks=excluded.blocker_checks,
                   next_blocker_check_at=excluded.next_blocker_check_at""",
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
                    record.get("token_budget"),
                    record.get("tokens_used", 0),
                    record.get("parse_failures", 0),
                    record.get("transport_failures", 0),
                    record.get("gates", "[]"),
                    record.get("contract", "{}"),
                    record.get("waiting_on_pid"),
                    record.get("waiting_on_session", ""),
                    record.get("waiting_until", 0),
                    record.get("waiting_reason", ""),
                    record.get("waiting_since", 0),
                    record.get("blocker_checks", 0),
                    record.get("next_blocker_check_at", 0),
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
                      rounds, max_rounds, stalls, boot, last_turn_at, updated_at,
                      token_budget, tokens_used, parse_failures,
                      transport_failures, gates, contract,
                      waiting_on_pid, waiting_on_session, waiting_until,
                      waiting_reason, waiting_since, blocker_checks,
                      next_blocker_check_at
               FROM session_goals WHERE status = 'active'"""
        )
        return [_row_to_goal(row) for row in await cursor.fetchall()]
