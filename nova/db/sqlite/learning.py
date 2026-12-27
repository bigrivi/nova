"""Learning rows for the sqlite repository."""

from __future__ import annotations

import asyncio
from typing import Any

import aiosqlite

from nova.db.repository import LearningStore


class SqliteLearningMixin(LearningStore):
    """Learning-loop access for ``SqliteRepository``."""

    _db: aiosqlite.Connection
    _lock: asyncio.Lock

    async def _ensure_connected(self) -> None:
        raise NotImplementedError

    async def get_user_profile(self, user_id: str) -> str | None:
        """Return the stored profile JSON for *user_id*, or None."""
        await self._ensure_connected()
        cursor = await self._db.execute(
            "SELECT profile_json FROM user_profiles WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        return row["profile_json"] if row is not None else None

    async def save_user_profile(
        self, user_id: str, profile_json: str, updated_at: str
    ) -> None:
        """Upsert the profile JSON for *user_id*."""
        await self._ensure_connected()
        async with self._lock:
            await self._db.execute(
                "INSERT INTO user_profiles(user_id, profile_json, updated_at) "
                "VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
                "profile_json=excluded.profile_json, updated_at=excluded.updated_at",
                (user_id, profile_json, updated_at),
            )
            await self._db.commit()

    async def index_session_text(self, session_id: str, content: str) -> None:
        """Append *content* to the session full-text index."""
        await self._ensure_connected()
        async with self._lock:
            await self._db.execute(
                "INSERT INTO session_fts(session_id, content) VALUES (?, ?)",
                (session_id, content),
            )
            await self._db.commit()

    async def search_session_text(
        self, query: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """Full-text search sessions; ``[]`` for blank or invalid queries."""
        if not query.strip():
            return []
        await self._ensure_connected()
        try:
            cursor = await self._db.execute(
                "SELECT session_id, snippet(session_fts, 1, '', '', '...', 20) AS snip, "
                "bm25(session_fts) AS rnk FROM session_fts WHERE session_fts MATCH ? "
                "ORDER BY rnk LIMIT ?",
                (query, limit),
            )
            rows = await cursor.fetchall()
        except Exception:
            return []
        return [
            {
                "session_id": row["session_id"],
                "snippet": row["snip"],
                "rank": float(row["rnk"]),
            }
            for row in rows
        ]
