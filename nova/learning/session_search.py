"""FTS5-backed session search with LLM summarization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import aiosqlite
from novakit.llm.provider import Done, Error, TextDelta

if TYPE_CHECKING:
    from novakit.llm.provider import LLMProvider

    from nova.db.repository import LearningStore


@dataclass
class SearchHit:
    session_id: str
    snippet: str
    rank: float


class SessionSearch:
    """Incremental FTS5 index over session messages."""

    def __init__(
        self, db_path: str = "", *, data_source: LearningStore | None = None
    ) -> None:
        self.db_path = db_path
        self.data_source = data_source
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        if self.data_source is not None:
            return
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS session_fts "
            "USING fts5(session_id UNINDEXED, content, tokenize='unicode61')"
        )
        await self._conn.commit()

    async def _connection(self) -> aiosqlite.Connection:
        if self._conn is None:
            await self.connect()
        assert self._conn is not None
        return self._conn

    async def close(self) -> None:
        if self.data_source is not None:
            return
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def index_turn(self, session_id: str, messages: list[dict]) -> None:
        content = "\n".join(m.get("content", "") for m in messages if m.get("content"))
        if not content.strip():
            return
        if self.data_source is not None:
            await self.data_source.index_session_text(session_id, content)
            return
        connection = await self._connection()
        await connection.execute(
            "INSERT INTO session_fts(session_id, content) VALUES (?, ?)",
            (session_id, content),
        )
        await connection.commit()

    async def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        if not query.strip():
            return []
        if self.data_source is not None:
            try:
                store_rows = await self.data_source.search_session_text(query, limit)
                return [
                    SearchHit(
                        session_id=str(row["session_id"]),
                        snippet=str(row["snippet"]),
                        rank=float(row["rank"]),
                    )
                    for row in store_rows
                ]
            except Exception:
                return []
        connection = await self._connection()
        try:
            cursor = await connection.execute(
                "SELECT session_id, snippet(session_fts, 1, '', '', '...', 20) AS snip, "
                "bm25(session_fts) AS rnk FROM session_fts WHERE session_fts MATCH ? "
                "ORDER BY rnk LIMIT ?",
                (query, limit),
            )
            rows = await cursor.fetchall()
        except Exception:
            return []
        return [
            SearchHit(session_id=r["session_id"], snippet=r["snip"], rank=r["rnk"])
            for r in rows
        ]

    async def summarize(
        self,
        hits: list[SearchHit],
        query: str,
        llm: LLMProvider,
        model: str = "",
        session_id: str = "",
    ) -> str:
        if not hits:
            return "No matching sessions found."
        context = "\n\n".join(f"[{h.session_id}] {h.snippet}" for h in hits)
        prompt = (
            f"Summarize the following past session snippets relevant to: {query}\n\n"
            f"{context}\n\nProvide a concise summary."
        )
        try:
            chunks = []
            final = ""
            async for ev in llm.chat_stream(
                [{"role": "user", "content": prompt}],
                model=model or "gpt-4o",
                session_id=session_id,
                reasoning_effort="high",
            ):
                if isinstance(ev, TextDelta):
                    chunks.append(ev.content)
                elif isinstance(ev, Done):
                    final = ev.content or ""
                    break
                elif isinstance(ev, Error):
                    raise RuntimeError(ev.message)
            return ("".join(chunks) or final) or context
        except Exception:
            return context
