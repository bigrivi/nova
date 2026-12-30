"""Messages for the sqlite repository."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Sequence
from typing import Any

import aiosqlite
from novakit.session.models import (
    Message,
    MessageFilter,
    NewMessage,
    decode_display_text,
)

from nova.db.repository import MAX_RECENT_MESSAGES, MessageStore


def _legacy_content(data: str | None) -> str:
    """Content of a row written before messages had a `content` column.

    Older rows kept the text in `data`; newer ones use `data` for metadata such
    as the display text, which must not be mistaken for the message body.
    """
    if not data:
        return ""
    return "" if decode_display_text(data) is not None else data


def _parse_tool_calls(raw: str | None) -> list[dict[str, Any]] | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _serialize_tool_calls(tool_calls: list[Any] | None) -> str | None:
    if not tool_calls:
        return None
    items: list[Any] = []
    for tool_call in tool_calls:
        if hasattr(tool_call, "model_dump"):
            items.append(tool_call.model_dump())
        elif isinstance(tool_call, dict):
            items.append(tool_call)
        else:
            items.append(str(tool_call))
    return json.dumps(items, ensure_ascii=False)


def _parse_provider_meta(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _row_to_message(row_dict: dict[str, Any]) -> Message:
    images_data = row_dict.get("images")
    images = json.loads(images_data) if images_data else None
    return Message(
        id=row_dict["id"],
        session_id=row_dict["session_id"],
        role=row_dict["role"],
        content=str(
            row_dict.get("content")
            if row_dict.get("content") is not None
            else _legacy_content(row_dict.get("data"))
        ),
        tool_calls=_parse_tool_calls(row_dict.get("tool_calls")),
        tool_call_id=row_dict.get("tool_call_id"),
        time_created=row_dict["time_created"],
        summary=row_dict.get("summary", 0),
        compacted=row_dict.get("compacted", 0),
        images=images,
        reasoning_content=row_dict.get("reasoning_content"),
        group_id=row_dict.get("group_id"),
        reasoning_elapsed_ms=row_dict.get("reasoning_elapsed_ms"),
        error=row_dict.get("error"),
        provider_meta=_parse_provider_meta(row_dict.get("provider_meta")),
        model=row_dict.get("model"),
        tokens_input=row_dict.get("tokens_input"),
        tokens_output=row_dict.get("tokens_output"),
        cache_read_tokens=row_dict.get("cache_read_tokens"),
        cost=row_dict.get("cost"),
        variant=row_dict.get("variant"),
        reasoning_effort=row_dict.get("reasoning_effort"),
        data=row_dict.get("data"),
    )


class SqliteMessageMixin(MessageStore):
    """Message access for ``SqliteRepository``."""

    _db: aiosqlite.Connection
    _lock: asyncio.Lock

    async def _ensure_connected(self) -> None:
        raise NotImplementedError

    async def _fetch_messages(
        self, sql: str, params: tuple[object, ...]
    ) -> list[Message]:
        cursor = await self._db.execute(sql, params)
        rows = await cursor.fetchall()
        return [_row_to_message(dict(row)) for row in rows]

    async def add_message(self, message: NewMessage) -> Message:
        await self._ensure_connected()
        msg_id = str(uuid.uuid4())
        now = int(time.time() * 1000)
        # A summary row describes the history it replaces, so it is stamped at
        # that position instead of at insertion time. That keeps the prompt in
        # chronological order and lets the next compaction fold the summary in
        # rather than keeping it alongside a freshly written one. The session's
        # updated_at deliberately stays at `now`, so sidebar ordering does not
        # move backwards.
        stamp = now if message.time_created is None else message.time_created

        images_json = json.dumps(message.images) if message.images else None
        provider_meta_json = (
            json.dumps(message.provider_meta, ensure_ascii=False)
            if message.provider_meta
            else None
        )

        async with self._lock:
            await self._db.execute(
                """INSERT INTO messages
                (id, session_id, role, content, data, tool_calls, tool_call_id, time_created, summary, images, reasoning_content, group_id, reasoning_elapsed_ms, tokens_input, tokens_output, cache_read_tokens, cost, provider_meta, model, error, variant, reasoning_effort)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    msg_id,
                    message.session_id,
                    message.role,
                    message.content,
                    message.data,
                    _serialize_tool_calls(message.tool_calls),
                    message.tool_call_id,
                    stamp,
                    1 if message.summary else 0,
                    images_json,
                    message.reasoning_content,
                    message.group_id,
                    message.reasoning_elapsed_ms,
                    message.tokens_input,
                    message.tokens_output,
                    message.cache_read_tokens,
                    message.cost,
                    provider_meta_json,
                    message.model,
                    message.error,
                    message.variant,
                    message.reasoning_effort,
                ),
            )
            # user_turn_count counts user turns only (approved 0.2 semantic):
            # every row bumps message_count, only a user row bumps turns.
            # NOTE: DB column turn_count maps to SessionContext.user_turn_count
            # (no schema migration; column name unchanged).
            await self._db.execute(
                """UPDATE sessions SET updated_at = ?,
                    message_count = message_count + 1,
                    turn_count = turn_count + ?
                WHERE id = ?""",
                (now, 1 if message.role == "user" else 0, message.session_id),
            )
            await self._db.commit()

        return Message(
            id=msg_id,
            session_id=message.session_id,
            role=message.role,
            content=message.content,
            tool_calls=message.tool_calls,
            tool_call_id=message.tool_call_id,
            time_created=stamp,
            summary=1 if message.summary else 0,
            reasoning_content=message.reasoning_content,
            group_id=message.group_id,
            reasoning_elapsed_ms=message.reasoning_elapsed_ms,
            error=message.error,
            provider_meta=message.provider_meta,
            model=message.model,
            reasoning_effort=message.reasoning_effort,
            data=message.data,
            tokens_input=message.tokens_input,
            tokens_output=message.tokens_output,
            cache_read_tokens=message.cache_read_tokens,
            variant=message.variant,
        )

    async def get_messages(
        self,
        session_id: str,
        msg_filter: MessageFilter | None = None,
    ) -> list[Message]:
        await self._ensure_connected()
        filter_value = msg_filter or MessageFilter()

        conditions = ["session_id = ?"]
        params: list[object] = [session_id]

        if not filter_value.include_compacted:
            conditions.append("compacted = 0")

        if filter_value.exclude_tool_role:
            conditions.append("role != 'tool'")

        if filter_value.only_non_summary:
            conditions.append("summary = 0")

        sql = f"SELECT * FROM messages WHERE {' AND '.join(conditions)} ORDER BY time_created ASC"
        if filter_value.limit is not None:
            sql += " LIMIT ?"
            params.append(filter_value.limit)

        return await self._fetch_messages(sql, tuple(params))

    async def get_recent_messages(
        self, session_id: str, limit: int = 50, *, role: str | None = None
    ) -> list[Message]:
        """Most recent messages of a session, oldest first.

        Args:
            session_id: Session to read.
            limit: Maximum rows returned; ``<= 0`` returns ``[]`` and values
                above ``MAX_RECENT_MESSAGES`` (1000) are clamped to it.
            role: Keep only this role when non-empty.

        Returns:
            Up to ``limit`` messages in the same ascending order as
            ``get_messages``, compacted rows excluded. Equal
            ``time_created`` values keep insertion order via ``rowid``
            (``id`` is a random UUID, useless as a tie-break).
        """
        await self._ensure_connected()
        if limit <= 0:
            return []
        conditions = ["session_id = ?", "compacted = 0"]
        params: list[object] = [session_id]
        if role:
            conditions.append("role = ?")
            params.append(role)
        params.append(min(limit, MAX_RECENT_MESSAGES))
        sql = (
            f"SELECT * FROM messages WHERE {' AND '.join(conditions)}"
            " ORDER BY time_created DESC, rowid DESC LIMIT ?"
        )
        messages = await self._fetch_messages(sql, tuple(params))
        messages.reverse()
        return messages

    async def get_messages_page(
        self,
        session_id: str,
        *,
        before_id: str | None = None,
        limit: int = 50,
        msg_filter: MessageFilter | None = None,
    ) -> tuple[list[Message], bool]:
        """Turn-aligned page of a session's messages; see the protocol.

        The cursor key is ``(time_created, rowid)``: ``id`` is a random
        UUID, useless as a tie-break.
        """
        await self._ensure_connected()
        filter_value = msg_filter or MessageFilter()
        conditions = ["session_id = ?"]
        params: list[object] = [session_id]
        if not filter_value.include_compacted:
            conditions.append("compacted = 0")
        if filter_value.exclude_tool_role:
            conditions.append("role != 'tool'")
        if filter_value.only_non_summary:
            conditions.append("summary = 0")
        base = " AND ".join(conditions)

        if before_id is not None:
            cursor = await self._db.execute(
                f"SELECT time_created, rowid FROM messages WHERE {base} AND id = ?",
                (*params, before_id),
            )
            row = await cursor.fetchone()
            if row is None:
                raise ValueError(
                    f"Message {before_id} not found in session {session_id}"
                )
            conditions.append("(time_created, rowid) < (?, ?)")
            params.extend((int(row[0]), int(row[1])))
        if limit <= 0:
            return [], False
        candidate = " AND ".join(conditions)
        candidate_params = tuple(params)

        # The limit-th newest candidate decides the alignment: the page
        # starts at that row when it is a user record, else at the newest
        # user record older than it, else at the very beginning.
        cursor = await self._db.execute(
            f"SELECT time_created, rowid, role FROM messages WHERE {candidate}"
            " ORDER BY time_created DESC, rowid DESC LIMIT 1 OFFSET ?",
            (*candidate_params, limit - 1),
        )
        kth = await cursor.fetchone()
        if kth is None:
            page = await self._fetch_messages(
                f"SELECT * FROM messages WHERE {candidate}"
                " ORDER BY time_created ASC, rowid ASC",
                candidate_params,
            )
            return page, False

        kth_key: tuple[int, int] = (int(kth[0]), int(kth[1]))
        start_key: tuple[int, int] | None = kth_key
        if kth[2] != "user":
            cursor = await self._db.execute(
                f"SELECT time_created, rowid FROM messages WHERE {candidate}"
                " AND role = 'user' AND (time_created, rowid) < (?, ?)"
                " ORDER BY time_created DESC, rowid DESC LIMIT 1",
                (*candidate_params, *kth_key),
            )
            user_row = await cursor.fetchone()
            start_key = (
                (int(user_row[0]), int(user_row[1])) if user_row is not None else None
            )
        if start_key is None:
            page = await self._fetch_messages(
                f"SELECT * FROM messages WHERE {candidate}"
                " ORDER BY time_created ASC, rowid ASC",
                candidate_params,
            )
            return page, False

        page = await self._fetch_messages(
            f"SELECT * FROM messages WHERE {candidate}"
            " AND (time_created, rowid) >= (?, ?)"
            " ORDER BY time_created ASC, rowid ASC",
            (*candidate_params, *start_key),
        )
        cursor = await self._db.execute(
            f"SELECT 1 FROM messages WHERE {candidate}"
            " AND (time_created, rowid) < (?, ?) LIMIT 1",
            (*candidate_params, *start_key),
        )
        has_more = await cursor.fetchone() is not None
        return page, has_more

    async def get_latest_messages_by_session(
        self, session_ids: Sequence[str], *, role: str = "user"
    ) -> dict[str, Message]:
        """Latest message of *role* per session; see the protocol.

        Requires SQLite >= 3.25 for window functions.
        """
        ids = list(session_ids)
        if not ids:
            return {}
        await self._ensure_connected()
        conditions = ["compacted = 0"]
        params: list[object] = []
        if role:
            conditions.append("role = ?")
            params.append(role)
        placeholders = ",".join("?" * len(ids))
        conditions.append(f"session_id IN ({placeholders})")
        params.extend(ids)
        sql = (
            "SELECT * FROM ("
            "SELECT *, ROW_NUMBER() OVER ("
            "PARTITION BY session_id ORDER BY time_created DESC, rowid DESC"
            ") AS _rn FROM messages WHERE "
            + " AND ".join(conditions)
            + ") WHERE _rn = 1"
        )
        messages = await self._fetch_messages(sql, tuple(params))
        return {message.session_id: message for message in messages}

    async def get_messages_since(
        self, session_id: str, since_ms: int, *, include_compacted: bool = False
    ) -> list[Message]:
        """Messages after *since_ms*, oldest first; see the protocol."""
        await self._ensure_connected()
        conditions = ["session_id = ?"]
        if not include_compacted:
            conditions.append("compacted = 0")
        params: list[object] = [session_id]
        if since_ms > 0:
            conditions.append("time_created > ?")
            params.append(since_ms)
        sql = (
            f"SELECT * FROM messages WHERE {' AND '.join(conditions)}"
            " ORDER BY time_created ASC"
        )
        return await self._fetch_messages(sql, tuple(params))

    async def compress_messages(self, session_id: str, target_count: int = 50) -> None:
        await self._ensure_connected()
        async with self._lock:
            cursor = await self._db.execute(
                "SELECT COUNT(*) FROM messages WHERE session_id = ?",
                (session_id,),
            )
            row = await cursor.fetchone()
            count = int(row[0]) if row else 0
            if count <= target_count:
                return

            delete_count = count - target_count
            await self._db.execute(
                """UPDATE messages SET summary = 1
                WHERE id IN (
                    SELECT id FROM messages
                    WHERE session_id = ? AND summary = 0
                    ORDER BY time_created ASC
                    LIMIT ?
                )""",
                (session_id, delete_count),
            )
            await self._db.execute(
                "UPDATE sessions SET compacted_at = ? WHERE id = ?",
                (int(time.time() * 1000), session_id),
            )
            await self._db.commit()

    async def mark_messages_compacted(self, session_id: str) -> None:
        await self._ensure_connected()
        async with self._lock:
            await self._db.execute(
                "UPDATE messages SET compacted = 1 WHERE session_id = ? AND compacted = 0 AND summary = 0",
                (session_id,),
            )
            await self._db.commit()

    async def mark_messages_compacted_by_ids(
        self, session_id: str, message_ids: list[str]
    ) -> None:
        await self._ensure_connected()
        if not message_ids:
            return
        placeholders = ",".join("?" * len(message_ids))
        async with self._lock:
            await self._db.execute(
                f"UPDATE messages SET compacted = 1 WHERE session_id = ? AND id IN ({placeholders})",
                (session_id, *message_ids),
            )
            await self._db.commit()

    async def update_message_content(self, message_id: str, content: str) -> None:
        await self._ensure_connected()
        async with self._lock:
            await self._db.execute(
                "UPDATE messages SET content = ?, data = ? WHERE id = ?",
                (content, content, message_id),
            )
            await self._db.commit()

    async def usage_by_model(
        self,
        session_id: str | None = None,
        since: int | None = None,
    ) -> list[dict[str, Any]]:
        """Token totals per model, for one session or every session.

        Only assistant messages count: they are the ones that name a model and
        carry the tokens the provider charged for a reply.

        Args:
            session_id: Restrict to this session; None counts them all.
            since: Only messages created after this epoch millisecond.

        Returns:
            One row per model, largest first: ``model``, ``input``,
            ``output``, ``cache_read``, ``messages``. Messages that recorded no
            model are grouped under ``""``.
        """
        await self._ensure_connected()
        conditions = ["role = 'assistant'"]
        params: list[object] = []
        if session_id is not None:
            conditions.append("session_id = ?")
            params.append(session_id)
        if since is not None:
            conditions.append("time_created >= ?")
            params.append(since)
        sql = (
            "SELECT coalesce(model, '') AS model,"
            " count(*) AS messages,"
            " coalesce(sum(tokens_input), 0) AS input,"
            " coalesce(sum(tokens_output), 0) AS output,"
            " coalesce(sum(cache_read_tokens), 0) AS cache_read"
            " FROM messages WHERE "
            + " AND ".join(conditions)
            + " GROUP BY coalesce(model, '')"
            " ORDER BY (coalesce(sum(tokens_input), 0) + coalesce(sum(tokens_output), 0)) DESC"
        )
        cursor = await self._db.execute(sql, tuple(params))
        return [dict(row) for row in await cursor.fetchall()]

    async def delete_messages(self, session_id: str, message_ids: list[str]) -> int:
        await self._ensure_connected()
        if not message_ids:
            return 0

        placeholders = ",".join("?" * len(message_ids))
        async with self._lock:
            # user_turn_count counts user turns only (approved 0.2 semantic), so
            # the roles of the doomed rows are read before they are deleted:
            # afterwards only the total is knowable.
            # NOTE: DB column turn_count maps to SessionContext.user_turn_count
            # (no schema migration; column name unchanged).
            role_cursor = await self._db.execute(
                f"SELECT role FROM messages WHERE session_id = ? AND id IN ({placeholders})",
                (session_id, *message_ids),
            )
            roles = [row[0] for row in await role_cursor.fetchall()]
            deleted_count = len(roles)
            if deleted_count == 0:
                return 0
            user_deleted = sum(1 for role in roles if role == "user")

            await self._db.execute(
                f"DELETE FROM messages WHERE session_id = ? AND id IN ({placeholders})",
                (session_id, *message_ids),
            )
            await self._db.execute(
                """UPDATE sessions
                SET updated_at = ?,
                    message_count = CASE
                        WHEN message_count >= ? THEN message_count - ?
                        ELSE 0
                    END,
                    turn_count = CASE
                        WHEN turn_count >= ? THEN turn_count - ?
                        ELSE 0
                    END
                WHERE id = ?""",
                (
                    int(time.time() * 1000),
                    deleted_count,
                    deleted_count,
                    user_deleted,
                    user_deleted,
                    session_id,
                ),
            )
            await self._db.commit()
            return deleted_count
