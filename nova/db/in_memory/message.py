"""Messages for the in-memory repository."""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from typing import Any

from novakit.session.models import Message, MessageFilter, NewMessage

from nova.db.repository import MAX_RECENT_MESSAGES, MessageStore


class InMemoryMessageMixin(MessageStore):
    """Message access for ``InMemoryRepository``."""

    _messages: dict[str, Message]
    _sessions: dict[str, dict[str, Any]]

    async def add_message(self, message: NewMessage) -> Message:
        now = int(time.time() * 1000)
        record = Message(
            id=str(uuid.uuid4()),
            session_id=message.session_id,
            role=message.role,
            content=message.content,
            tool_calls=message.tool_calls,
            tool_call_id=message.tool_call_id,
            summary=1 if message.summary else 0,
            images=message.images,
            reasoning_content=message.reasoning_content,
            group_id=message.group_id,
            reasoning_elapsed_ms=message.reasoning_elapsed_ms,
            error=message.error,
            provider_meta=message.provider_meta,
            model=message.model,
            reasoning_effort=message.reasoning_effort,
            tokens_input=message.tokens_input,
            tokens_output=message.tokens_output,
            cache_read_tokens=message.cache_read_tokens,
            variant=message.variant,
            data=message.data,
            # A caller may place a row at an earlier point in time (compaction
            # summaries do); updated_at below still tracks insertion order so
            # sidebar ordering is unaffected.
            time_created=now if message.time_created is None else message.time_created,
        )
        self._messages[record.id] = record
        session = self._sessions.get(message.session_id)
        if session:
            session["updated_at"] = now
            session["message_count"] += 1
            # user_turn_count counts user turns only (approved 0.2 semantic).
            # NOTE: internal storage key turn_count maps to the new field
            # user_turn_count (no DB schema migration); both keys stay in sync.
            if message.role == "user":
                turns = (
                    int(
                        session.get("user_turn_count", session.get("turn_count", 0))
                        or 0
                    )
                    + 1
                )
                session["turn_count"] = turns
                session["user_turn_count"] = turns
        return record

    async def get_messages(
        self, session_id: str, msg_filter: MessageFilter | None = None
    ) -> list[Message]:
        filter_value = msg_filter or MessageFilter()
        messages = [m for m in self._messages.values() if m.session_id == session_id]
        messages.sort(key=lambda message: message.time_created)
        if not filter_value.include_compacted:
            messages = [m for m in messages if m.compacted == 0]
        if filter_value.exclude_tool_role:
            messages = [m for m in messages if m.role != "tool"]
        if filter_value.only_non_summary:
            messages = [m for m in messages if m.summary == 0]
        if filter_value.limit is not None:
            messages = messages[: filter_value.limit]
        return messages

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
            ``get_messages``, compacted rows excluded. The sort is stable,
            so equal ``time_created`` values keep dict insertion order.
        """
        if limit <= 0:
            return []
        messages = [
            m
            for m in self._messages.values()
            if m.session_id == session_id
            and m.compacted == 0
            and (not role or m.role == role)
        ]
        messages.sort(key=lambda message: message.time_created)
        return messages[-min(limit, MAX_RECENT_MESSAGES) :]

    async def get_messages_page(
        self,
        session_id: str,
        *,
        before_id: str | None = None,
        limit: int = 50,
        msg_filter: MessageFilter | None = None,
    ) -> tuple[list[Message], bool]:
        """Turn-aligned page of a session's messages; see the protocol."""
        filter_value = msg_filter or MessageFilter()
        # (time_created, insertion seq): the dict keeps insertion order and
        # the sort is stable, so enumerate index breaks timestamp ties.
        messages = sorted(
            (
                m
                for m in self._messages.values()
                if m.session_id == session_id
                and (filter_value.include_compacted or m.compacted == 0)
                and (not filter_value.exclude_tool_role or m.role != "tool")
                and (not filter_value.only_non_summary or m.summary == 0)
            ),
            key=lambda message: message.time_created,
        )
        if before_id is not None:
            index = next((i for i, m in enumerate(messages) if m.id == before_id), None)
            if index is None:
                raise ValueError(
                    f"Message {before_id} not found in session {session_id}"
                )
            messages = messages[:index]
        if limit <= 0:
            return [], False
        if len(messages) < limit:
            return messages, False
        # messages[-limit] decides the alignment, as the limit-th newest
        # candidate does in the sqlite implementation.
        start = len(messages) - limit
        if messages[start].role != "user":
            user_index = next(
                (i for i in range(start, -1, -1) if messages[i].role == "user"),
                None,
            )
            start = user_index if user_index is not None else 0
        return messages[start:], start > 0

    async def get_latest_messages_by_session(
        self, session_ids: Sequence[str], *, role: str = "user"
    ) -> dict[str, Message]:
        """Latest message of *role* per session; see the protocol."""
        wanted = set(session_ids)
        if not wanted:
            return {}
        best: dict[str, tuple[tuple[int, int], Message]] = {}
        for seq, message in enumerate(self._messages.values()):
            if (
                message.session_id not in wanted
                or message.compacted != 0
                or (role and message.role != role)
            ):
                continue
            key = (message.time_created, seq)
            current = best.get(message.session_id)
            if current is None or key > current[0]:
                best[message.session_id] = (key, message)
        return {sid: msg for sid, (_, msg) in best.items()}

    async def get_messages_since(
        self, session_id: str, since_ms: int, *, include_compacted: bool = False
    ) -> list[Message]:
        """Messages after *since_ms*, oldest first; see the protocol."""
        messages = [
            m
            for m in self._messages.values()
            if m.session_id == session_id
            and (include_compacted or m.compacted == 0)
            and (since_ms <= 0 or m.time_created > since_ms)
        ]
        messages.sort(key=lambda message: message.time_created)
        return messages

    async def usage_by_model(
        self,
        session_id: str | None = None,
        since: int | None = None,
    ) -> list[dict[str, Any]]:
        """Token totals per model, for one session or every session."""
        rows: dict[str, dict[str, Any]] = {}
        for message in self._messages.values():
            if message.role != "assistant":
                continue
            if session_id is not None and message.session_id != session_id:
                continue
            if since is not None and message.time_created < since:
                continue
            key = message.model or ""
            row = rows.setdefault(
                key,
                {"model": key, "input": 0, "output": 0, "cache_read": 0, "messages": 0},
            )
            row["messages"] += 1
            row["input"] += message.tokens_input or 0
            row["output"] += message.tokens_output or 0
            row["cache_read"] += message.cache_read_tokens or 0
        return sorted(
            rows.values(), key=lambda row: row["input"] + row["output"], reverse=True
        )

    async def compress_messages(self, session_id: str, target_count: int = 50) -> None:
        messages = await self.get_messages(
            session_id, MessageFilter(include_compacted=True)
        )
        if len(messages) <= target_count:
            return
        delete_count = len(messages) - target_count
        for message in [m for m in messages if m.summary == 0][:delete_count]:
            message.summary = 1
        session = self._sessions.get(session_id)
        if session:
            session["compacted_at"] = int(time.time() * 1000)

    async def mark_messages_compacted(self, session_id: str) -> None:
        for message in self._messages.values():
            if (
                message.session_id == session_id
                and message.compacted == 0
                and message.summary == 0
            ):
                message.compacted = 1

    async def mark_messages_compacted_by_ids(
        self, session_id: str, message_ids: list[str]
    ) -> None:
        for message_id in message_ids:
            message = self._messages.get(message_id)
            if message and message.session_id == session_id:
                message.compacted = 1

    async def update_message_content(self, message_id: str, content: str) -> None:
        message = self._messages.get(message_id)
        if message:
            message.content = content
            message.data = content

    async def delete_messages(self, session_id: str, message_ids: list[str]) -> int:
        selected = [
            m
            for m in self._messages.values()
            if m.session_id == session_id and m.id in message_ids
        ]
        for message in selected:
            del self._messages[message.id]
        session = self._sessions.get(session_id)
        if session:
            # user_turn_count counts user turns only (approved 0.2 semantic).
            # NOTE: internal storage key turn_count maps to the new field
            # user_turn_count (no DB schema migration); both keys stay in sync.
            user_deleted = sum(1 for m in selected if m.role == "user")
            session["message_count"] = max(0, session["message_count"] - len(selected))
            turns = max(
                0,
                int(session.get("user_turn_count", session.get("turn_count", 0)) or 0)
                - user_deleted,
            )
            session["turn_count"] = turns
            session["user_turn_count"] = turns
            session["updated_at"] = int(time.time() * 1000)
        return len(selected)
