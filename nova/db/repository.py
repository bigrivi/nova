from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from novakit.session.models import Message, MessageFilter, NewMessage

    from nova.memory.models import MemoryRecord, MemorySearchFilters
    from nova.project.models import Project
    from nova.scheduler.models import ScheduledJob
    from nova.session.manager import SessionContext


# Hard cap for ``get_recent_messages``: implementations clamp ``limit`` to it.
MAX_RECENT_MESSAGES = 1000


class SessionStore(Protocol):
    async def save_session(self, session: SessionContext) -> None: ...
    async def get_session(self, session_id: str) -> dict[str, Any] | None: ...
    async def update_session_title(self, session_id: str, title: str) -> bool: ...
    async def update_session_title_if_matches(
        self, session_id: str, title: str, expected_title: str
    ) -> bool: ...
    async def set_session_workspace(
        self, session_id: str, workspace_dir: str | None
    ) -> bool: ...
    async def set_session_pinned(self, session_id: str, pinned: bool) -> bool: ...
    async def set_session_archived(self, session_id: str, archived: bool) -> bool: ...
    async def set_session_project(
        self, session_id: str, project_id: str | None
    ) -> bool: ...
    async def delete_session(self, session_id: str) -> bool: ...
    async def get_all_sessions(
        self,
        limit: int | None = None,
        agent_key: str | None = None,
        columns: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]: ...
    async def get_sessions_by_parent_id(
        self, parent_id: str, limit: int = 50
    ) -> list[dict[str, Any]]: ...
    async def set_session_route(
        self,
        session_id: str,
        provider: str | None,
        model: str | None,
        reasoning_effort: str | None,
    ) -> bool: ...
    async def update_session_route_if_changed(
        self,
        session_id: str,
        provider: str | None,
        model: str | None,
        reasoning_effort: str | None,
    ) -> bool: ...
    async def update_session_compacted_at(
        self, session_id: str, timestamp: int
    ) -> None: ...


class MessageStore(Protocol):
    async def add_message(self, message: NewMessage) -> Message: ...

    async def get_messages(
        self, session_id: str, msg_filter: MessageFilter | None = None
    ) -> list[Message]: ...
    async def get_recent_messages(
        self, session_id: str, limit: int = 50, *, role: str | None = None
    ) -> list[Message]:
        """Most recent messages of a session, oldest first.

        At most ``limit`` rows (``limit <= 0`` yields ``[]``, values above
        1000 are clamped to 1000 by the implementations); ``role`` keeps
        only that role when non-empty. Compacted rows are excluded, as in
        the default ``get_messages`` view.
        """
        ...

    async def get_messages_page(
        self,
        session_id: str,
        *,
        before_id: str | None = None,
        limit: int = 50,
        msg_filter: MessageFilter | None = None,
    ) -> tuple[list[Message], bool]:
        """One turn-aligned page of a session's messages, oldest first.

        Args:
            session_id: Session to read.
            before_id: Page ends just before this message (resolved inside
                the filtered view); ``None`` pages from the newest message.
            limit: Page size before turn alignment; ``<= 0`` yields an
                empty page. The returned page may exceed it by less than
                one turn (see Returns).
            msg_filter: View filter as in ``get_messages``; a ``limit`` on
                the filter is ignored in favour of the *limit* argument.

        Returns:
            ``(page, has_more)``: *page* ascending, and *has_more* whether
            a record older than the page's first record exists in the
            filtered view. The page starts at a ``user`` record -- after
            taking up to *limit* records it is extended backwards until
            its oldest record is a user record -- unless it starts at the
            very first record of the filtered view. Order is
            ``(time_created, insertion order)``.

        Raises:
            ValueError: *before_id* is not a message of this session in
                the filtered view.
        """
        ...

    async def get_latest_messages_by_session(
        self, session_ids: Sequence[str], *, role: str = "user"
    ) -> dict[str, Message]:
        """Latest message of *role* per session, in one batch.

        Args:
            session_ids: Sessions to read; empty yields ``{}``.
            role: Role to keep; empty keeps any role.

        Returns:
            ``{session_id: message}`` with, per session, the newest
            non-compacted row of that role by ``time_created`` (insertion
            order breaks ties) — the same row ``get_recent_messages`` with
            ``limit=1`` and the same ``role`` would return. Sessions with
            no matching row are absent from the dict.
        """
        ...

    async def get_messages_since(
        self, session_id: str, since_ms: int, *, include_compacted: bool = False
    ) -> list[Message]:
        """Messages of a session created after *since_ms*.

        Args:
            session_id: Session to read.
            since_ms: Exclusive lower bound on ``time_created``;
                ``<= 0`` disables the bound.
            include_compacted: Keep compacted rows too; the default
                matches the default ``get_messages`` view.

        Returns:
            Messages in ascending ``time_created`` order.
        """
        ...

    async def compress_messages(
        self, session_id: str, target_count: int = 50
    ) -> None: ...
    async def mark_messages_compacted(self, session_id: str) -> None: ...
    async def mark_messages_compacted_by_ids(
        self, session_id: str, message_ids: list[str]
    ) -> None: ...
    async def update_message_content(self, message_id: str, content: str) -> None: ...
    async def delete_messages(self, session_id: str, message_ids: list[str]) -> int: ...
    async def usage_by_model(
        self, session_id: str | None = None, since: int | None = None
    ) -> list[dict[str, Any]]: ...


class ProjectStore(Protocol):
    async def save_project(self, project: Project) -> None: ...
    async def get_project(self, project_id: str) -> dict[str, Any] | None: ...
    async def list_projects(self) -> list[dict[str, Any]]: ...
    async def find_projects_by_path(self, path: str) -> list[dict[str, Any]]: ...
    async def delete_project(self, project_id: str) -> bool: ...


class MemoryStore(Protocol):
    async def save_memory(self, record: MemoryRecord) -> None: ...
    async def get_memory_by_key(
        self,
        key: str,
        scope: str,
        session_id: str | None = None,
        owner_agent_key: str | None = None,
    ) -> dict[str, Any] | None: ...
    async def list_memories(
        self, filters: MemorySearchFilters
    ) -> list[dict[str, Any]]: ...
    async def delete_memory_by_id(self, memory_id: str) -> int: ...
    async def delete_memories_by_session(self, session_id: str) -> int: ...
    async def list_memories_by_session(
        self, session_id: str
    ) -> list[dict[str, Any]]: ...
    async def delete_memory_by_key(
        self,
        key: str,
        scope: str,
        session_id: str | None = None,
        owner_agent_key: str | None = None,
    ) -> int: ...


class ScheduleStore(Protocol):
    async def create_schedule(
        self, job: ScheduledJob | dict[str, Any]
    ) -> ScheduledJob: ...
    async def get_schedule(self, job_id: str) -> ScheduledJob | None: ...
    async def list_schedules(
        self, enabled_only: bool = False
    ) -> list[ScheduledJob]: ...
    async def update_schedule(self, job: ScheduledJob | dict[str, Any]) -> bool: ...
    async def delete_schedule(self, job_id: str) -> bool: ...
    async def due_schedules(
        self, now_ms: int, limit: int = 100
    ) -> list[ScheduledJob]: ...
    async def get_scheduler_lease(
        self, lease_id: str = "primary"
    ) -> dict[str, Any] | None: ...
    async def acquire_scheduler_lease(
        self, lease_id: str, owner: str, expires_at_ms: int, now_ms: int
    ) -> bool: ...
    async def release_scheduler_lease(
        self, lease_id: str, owner: str, now_ms: int
    ) -> bool: ...


class PlanStore(Protocol):
    async def save_plan(
        self, root_session_id: str, goal: str, steps: list[dict[str, Any]]
    ) -> None: ...
    async def get_plan(self, root_session_id: str) -> dict[str, Any]: ...
    async def update_plan_step(
        self,
        root_session_id: str,
        step_id: str,
        status: str | None = None,
        note: str | None = None,
        owner: str | None = None,
    ) -> bool: ...


class GoalStore(Protocol):
    async def get_goal(self, root_session_id: str) -> dict[str, Any] | None: ...
    async def save_goal(self, record: dict[str, Any]) -> None: ...
    async def delete_goal(self, root_session_id: str) -> bool: ...
    async def list_active_goals(self) -> list[dict[str, Any]]: ...


class LearningStore(Protocol):
    async def get_user_profile(self, user_id: str) -> str | None: ...
    async def save_user_profile(
        self, user_id: str, profile_json: str, updated_at: str
    ) -> None: ...
    async def index_session_text(self, session_id: str, content: str) -> None: ...
    async def search_session_text(
        self, query: str, limit: int = 5
    ) -> list[dict[str, Any]]: ...


@runtime_checkable
class NovaRepository(
    SessionStore,
    MessageStore,
    ProjectStore,
    MemoryStore,
    ScheduleStore,
    PlanStore,
    GoalStore,
    LearningStore,
    Protocol,
):
    async def connect(self) -> None: ...
    async def close(self) -> None: ...


DataSourceProtocol = NovaRepository

__all__ = [
    "DataSourceProtocol",
    "GoalStore",
    "LearningStore",
    "MemoryStore",
    "MessageStore",
    "NovaRepository",
    "PlanStore",
    "ProjectStore",
    "ScheduleStore",
    "SessionStore",
]
