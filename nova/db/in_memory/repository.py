from __future__ import annotations

from typing import TYPE_CHECKING, Any

from novakit.session.models import Message

from nova.db.in_memory.goal import InMemoryGoalMixin
from nova.db.in_memory.learning import InMemoryLearningMixin
from nova.db.in_memory.memory import InMemoryMemoryMixin
from nova.db.in_memory.message import InMemoryMessageMixin
from nova.db.in_memory.plan import InMemoryPlanMixin
from nova.db.in_memory.project import InMemoryProjectMixin
from nova.db.in_memory.schedule import InMemoryScheduleMixin
from nova.db.in_memory.session import InMemorySessionMixin
from nova.db.repository import NovaRepository
from nova.scheduler.models import ScheduledJob

if TYPE_CHECKING:
    pass


class InMemoryRepository(
    InMemoryMemoryMixin,
    InMemoryScheduleMixin,
    InMemoryProjectMixin,
    InMemoryMessageMixin,
    InMemorySessionMixin,
    InMemoryPlanMixin,
    InMemoryGoalMixin,
    InMemoryLearningMixin,
    NovaRepository,
):
    def __init__(self) -> None:
        self._sessions: dict[str, dict[str, Any]] = {}
        self._projects: dict[str, dict[str, Any]] = {}
        self._messages: dict[str, Message] = {}
        self._schedules: dict[str, ScheduledJob] = {}
        self._leases: dict[str, dict[str, Any]] = {}
        self._plans: dict[str, dict[str, Any]] = {}
        self._goals: dict[str, dict[str, Any]] = {}
        self._memories: dict[str, dict[str, Any]] = {}
        self._user_profiles: dict[str, str] = {}
        self._session_fts: list[dict[str, str]] = []
        self._connected = False

    async def connect(self) -> None:
        self._connected = True

    async def close(self) -> None:
        self._connected = False
