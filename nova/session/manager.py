import asyncio
import json
import time
from contextvars import ContextVar
from typing import Any

from novakit.session.models import Message, MessageFilter, NewMessage, SessionContext
from novakit.session.protocol import SessionProtocol

from nova.constants import DEFAULT_AGENT_KEY
from nova.db import get_default_data_source
from nova.db.repository import NovaRepository


def default_session_title(user_message: str | None = None) -> str:
    """Derive a session's starting title from its first user message.

    The title is written synchronously at creation so a session is always
    named, even if the background rewrite never runs. It is never truncated:
    the sidebar reveals the full text on hover instead of hiding it.
    """
    if user_message:
        return user_message.strip()
    return "New Session"


_current_session: ContextVar[SessionContext | None] = ContextVar(
    "current_session", default=None
)


class SessionManager(SessionProtocol):
    def __init__(self, data_source: NovaRepository | None = None) -> None:
        self._lock = asyncio.Lock()
        self._data_source = data_source

    async def _get_data_source(self) -> NovaRepository:
        if self._data_source is None:
            self._data_source = await get_default_data_source()
        return self._data_source

    def get_current_session(self) -> SessionContext | None:
        return _current_session.get()

    def set_current_session(self, session: SessionContext | None) -> None:
        _current_session.set(session)

    async def create_session(
        self,
        metadata: dict[str, Any] | None = None,
        persist: bool = True,
        first_message: str | None = None,
        agent_key: str = DEFAULT_AGENT_KEY,
        parent_id: str | None = None,
        workspace_dir: str | None = None,
        project_id: str | None = None,
    ) -> SessionContext:
        session = SessionContext.create(agent_key=agent_key)
        session.metadata = metadata or {}
        session.title = self._generate_title(first_message)
        session.parent_id = parent_id
        session.workspace_dir = workspace_dir
        session.project_id = project_id
        self.set_current_session(session)
        if persist:
            await self.save_session(session)
        return session

    async def create_child_session(
        self,
        parent_session_id: str,
        agent_key: str = DEFAULT_AGENT_KEY,
        metadata: dict[str, Any] | None = None,
        first_message: str | None = None,
    ) -> SessionContext:
        """Create a child session linked to a parent session."""
        return await self.create_session(
            metadata=metadata,
            persist=True,
            first_message=first_message,
            agent_key=agent_key,
            parent_id=parent_session_id,
        )

    def _generate_title(self, user_message: str | None = None) -> str:
        """Generate a session title from the user's message."""
        return default_session_title(user_message)

    async def update_session_title(self, session_id: str, title: str) -> None:
        """Update the session title."""
        session = self.get_current_session()
        if session and session.id == session_id:
            session.title = title
            await self.save_session(session)

    async def apply_generated_title(
        self, session_id: str, title: str, expected_title: str
    ) -> bool:
        """Store a background-generated title unless the user renamed first.

        Args:
            session_id: Session the title belongs to.
            title: The freshly generated title.
            expected_title: The auto-derived title the session was created
                with. The write only lands while the stored title still equals
                it, so a user rename always wins.

        Returns:
            True when the title was written, False when the user had already
            renamed the session or it no longer exists.
        """
        async with self._lock:
            data_source = await self._get_data_source()
            updated = await data_source.update_session_title_if_matches(
                session_id, title, expected_title
            )
        if not updated:
            return False
        # Keep the cached context in step, otherwise a later save_session of
        # this context would write the stale title back.
        session = self.get_current_session()
        if session and session.id == session_id:
            session.title = title
        return True

    async def save_session(self, session: SessionContext) -> None:
        async with self._lock:
            data_source = await self._get_data_source()
            await data_source.save_session(session)

    async def load_session(self, session_id: str) -> SessionContext | None:
        async with self._lock:
            data_source = await self._get_data_source()
            session_data = await data_source.get_session(session_id)
            if session_data:
                ctx = SessionContext(
                    id=session_data["id"],
                    agent_key=session_data.get("agent_key", DEFAULT_AGENT_KEY),
                    title=session_data.get("title"),
                    created_at=session_data["created_at"],
                    updated_at=session_data["updated_at"],
                    metadata=json.loads(session_data["metadata"])
                    if session_data.get("metadata")
                    else {},
                    parent_id=session_data.get("parent_id"),
                    workspace_dir=session_data.get("workspace_dir"),
                    project_id=session_data.get("project_id"),
                    summary_goal=session_data.get("summary_goal"),
                    summary_accomplished=session_data.get("summary_accomplished"),
                    summary_remaining=session_data.get("summary_remaining"),
                    compacted_at=session_data.get("compacted_at"),
                    message_count=session_data.get("message_count", 0),
                    # DB column stays turn_count (no schema migration) -> new field user_turn_count;
                    # reads accept the legacy key, writes emit the new key (matches novakit from_dict).
                    user_turn_count=session_data.get(
                        "user_turn_count", session_data.get("turn_count", 0)
                    ),
                )
                self.set_current_session(ctx)
                return ctx
            return None

    async def add_message(
        self,
        role: str,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        images: list[str] | None = None,
        reasoning_content: str | None = None,
        group_id: str | None = None,
        reasoning_elapsed_ms: int | None = None,
        error: str | None = None,
        tokens_input: int | None = None,
        tokens_output: int | None = None,
        cache_read_tokens: int | None = None,
        cost: float | None = None,
        provider_meta: dict[str, Any] | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        variant: str | None = None,
        data: str | None = None,
    ) -> Message:
        session = self.get_current_session()
        if not session:
            raise RuntimeError("No active session")

        async with self._lock:
            data_source = await self._get_data_source()
            msg = await data_source.add_message(
                NewMessage(
                    session_id=session.id,
                    role=role,
                    content=content,
                    tool_calls=tool_calls,
                    tool_call_id=tool_call_id,
                    images=images,
                    reasoning_content=reasoning_content,
                    group_id=group_id,
                    reasoning_elapsed_ms=reasoning_elapsed_ms,
                    error=error,
                    tokens_input=tokens_input,
                    tokens_output=tokens_output,
                    cache_read_tokens=cache_read_tokens,
                    cost=cost,
                    provider_meta=provider_meta,
                    model=model,
                    reasoning_effort=reasoning_effort,
                    variant=variant,
                    data=data,
                )
            )
            session.updated_at = int(time.time() * 1000)
            # user_turn_count counts user turns only (approved 0.2 semantic):
            # assistant/tool/system rows bump message_count, never turns.
            if role == "user":
                session.user_turn_count += 1
            return msg

    async def rollback_messages(
        self,
        message_ids: list[str],
        session_id: str | None = None,
    ) -> int:
        current = self.get_current_session()
        sid = session_id or (current.id if current else None)
        if not sid or not message_ids:
            return 0

        async with self._lock:
            data_source = await self._get_data_source()
            # delete_messages reports only how many rows went away, so the
            # user-role share is counted up front from the stored roles.
            # include_compacted: a compacted row still counts as a turn until
            # it is actually deleted.
            wanted = set(message_ids)
            user_deleted = sum(
                1
                for message in await data_source.get_messages(
                    sid, MessageFilter(include_compacted=True)
                )
                if message.id in wanted and message.role == "user"
            )
            deleted_count = await data_source.delete_messages(sid, message_ids)
            session = self.get_current_session()
            if session and session.id == sid and deleted_count:
                session.updated_at = int(time.time() * 1000)
                # user_turn_count counts user turns only (approved 0.2 semantic).
                session.user_turn_count = max(0, session.user_turn_count - user_deleted)
            return deleted_count

    async def get_messages(
        self,
        session_id: str | None = None,
        limit: int | None = None,
        last_n: int | None = None,
    ) -> list[Message]:
        current = self.get_current_session()
        sid = session_id or (current.id if current else None)
        if not sid:
            return []
        async with self._lock:
            data_source = await self._get_data_source()
            messages = await data_source.get_messages(
                sid, MessageFilter(limit=None if last_n else limit)
            )
            return messages[-last_n:] if last_n else messages

    async def get_child_sessions(
        self,
        parent_session_id: str,
    ) -> list[SessionContext]:
        """Get all child sessions of a parent session."""
        async with self._lock:
            data_source = await self._get_data_source()
            sessions = await data_source.get_sessions_by_parent_id(parent_session_id)
            child_sessions = []
            for session_data in sessions:
                ctx = SessionContext(
                    id=session_data["id"],
                    agent_key=session_data.get("agent_key", DEFAULT_AGENT_KEY),
                    title=session_data.get("title"),
                    created_at=session_data["created_at"],
                    updated_at=session_data["updated_at"],
                    metadata=json.loads(session_data["metadata"])
                    if session_data.get("metadata")
                    else {},
                    parent_id=session_data.get("parent_id"),
                    workspace_dir=session_data.get("workspace_dir"),
                    project_id=session_data.get("project_id"),
                    summary_goal=session_data.get("summary_goal"),
                    summary_accomplished=session_data.get("summary_accomplished"),
                    summary_remaining=session_data.get("summary_remaining"),
                    compacted_at=session_data.get("compacted_at"),
                    message_count=session_data.get("message_count", 0),
                    # DB column stays turn_count (no schema migration) -> new field user_turn_count;
                    # reads accept the legacy key, writes emit the new key (matches novakit from_dict).
                    user_turn_count=session_data.get(
                        "user_turn_count", session_data.get("turn_count", 0)
                    ),
                )
                child_sessions.append(ctx)
            return child_sessions

    async def compress_history(self, target_count: int = 50) -> None:
        session = self.get_current_session()
        if not session:
            return
        async with self._lock:
            data_source = await self._get_data_source()
            await data_source.compress_messages(session.id, target_count)


_manager: SessionManager | None = None


def get_session_manager() -> SessionManager:
    global _manager
    if _manager is None:
        _manager = SessionManager()
    return _manager


async def close_session_manager() -> None:
    global _manager
    if _manager is not None:
        from nova.db.database import close_db

        await close_db()
        _manager = None
