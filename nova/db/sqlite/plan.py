"""Per-step execution plans for the sqlite repository."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import aiosqlite

from nova.db.repository import PlanStore


def _loads_list(raw: Any) -> list[str]:
    """Parse a JSON list column; malformed or missing values read as empty."""
    if not raw:
        return []
    try:
        values = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(value) for value in values] if isinstance(values, list) else []


def _row_to_step(row: aiosqlite.Row) -> dict[str, Any]:
    """Map a session_plan_steps row to the plan step shape tools return."""
    return {
        "id": row["step_id"],
        "content": row["content"],
        "status": row["status"],
        "deps": _loads_list(row["deps_json"]),
        "owner": row["owner"],
        "write_scope": _loads_list(row["write_scope_json"]),
        "verify": row["verify"],
        "note": row["note"],
        "updated_at": row["updated_at"],
    }


class SqlitePlanMixin(PlanStore):
    """Plan access for ``SqliteRepository``."""

    _db: aiosqlite.Connection
    _lock: asyncio.Lock

    async def _ensure_connected(self) -> None:
        raise NotImplementedError

    async def save_plan(
        self, root_session_id: str, goal: str, steps: list[dict[str, Any]]
    ) -> None:
        """Merge *steps* into the stored plan, preserving step progress.

        Replanning (a second ``plan_write``) reuses step ids: same-id steps
        keep their old ``status``/``owner``/``note`` unless the new step
        carries that key explicitly, while ``content``/``deps``/``write_scope``/
        ``verify`` are always overwritten. New ids start ``pending`` (or the
        explicit status); ids missing from *steps* are deleted.
        """
        await self._ensure_connected()
        now = int(time.time() * 1000)
        async with self._lock:
            await self._db.execute(
                """INSERT INTO session_plans (root_session_id, goal, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(root_session_id) DO UPDATE SET
                goal=excluded.goal, updated_at=excluded.updated_at""",
                (root_session_id, goal, now),
            )
            cursor = await self._db.execute(
                """SELECT step_id, status, owner, note FROM session_plan_steps
                WHERE root_session_id = ?""",
                (root_session_id,),
            )
            old = {row["step_id"]: row for row in await cursor.fetchall()}

            def _kept(step_id: str, field: str, default: Any) -> Any:
                row = old.get(step_id)
                return row[field] if row is not None else default

            merged = [
                (
                    root_session_id,
                    step.get("id", ""),
                    step.get("content", ""),
                    step["status"]
                    if step.get("status") is not None
                    else _kept(step.get("id", ""), "status", "pending"),
                    json.dumps(step.get("deps") or []),
                    step["owner"]
                    if step.get("owner") is not None
                    else _kept(step.get("id", ""), "owner", None),
                    json.dumps(step.get("write_scope") or []),
                    step.get("verify"),
                    step["note"]
                    if step.get("note") is not None
                    else _kept(step.get("id", ""), "note", None),
                    now,
                )
                for step in steps
            ]
            await self._db.execute(
                "DELETE FROM session_plan_steps WHERE root_session_id = ?",
                (root_session_id,),
            )
            for row in merged:
                await self._db.execute(
                    """INSERT INTO session_plan_steps
                    (root_session_id, step_id, content, status, deps_json,
                     owner, write_scope_json, verify, note, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    row,
                )
            await self._db.commit()

    async def get_plan(self, root_session_id: str) -> dict[str, Any]:
        """Return ``{"goal": ..., "steps": [...]}``; unknown roots read empty."""
        await self._ensure_connected()
        cursor = await self._db.execute(
            "SELECT goal FROM session_plans WHERE root_session_id = ?",
            (root_session_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return {"goal": "", "steps": []}
        cursor = await self._db.execute(
            """SELECT step_id, content, status, deps_json, owner,
                      write_scope_json, verify, note, updated_at
               FROM session_plan_steps
               WHERE root_session_id = ? ORDER BY rowid""",
            (root_session_id,),
        )
        return {
            "goal": row["goal"],
            "steps": [_row_to_step(r) for r in await cursor.fetchall()],
        }

    async def update_plan_step(
        self,
        root_session_id: str,
        step_id: str,
        status: str | None = None,
        note: str | None = None,
        owner: str | None = None,
    ) -> bool:
        """Update one step row atomically; False when the step does not exist."""
        await self._ensure_connected()
        assignments: list[str] = []
        params: list[Any] = []
        if status is not None:
            assignments.append("status = ?")
            params.append(status)
        if note is not None:
            assignments.append("note = ?")
            params.append(note)
        if owner is not None:
            assignments.append("owner = ?")
            params.append(owner)
        assignments.append("updated_at = ?")
        params.append(int(time.time() * 1000))
        params.extend([root_session_id, step_id])
        async with self._lock:
            cursor = await self._db.execute(
                f"UPDATE session_plan_steps SET {', '.join(assignments)} "
                "WHERE root_session_id = ? AND step_id = ?",
                tuple(params),
            )
            await self._db.commit()
            return cursor.rowcount > 0
