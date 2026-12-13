"""Goal rows for the in-memory repository."""

from __future__ import annotations

from typing import Any

from nova.db.repository import GoalStore


def _copy_goal(record: dict[str, Any]) -> dict[str, Any]:
    """Copy a stored row so callers cannot mutate repository state."""
    return dict(record)


class InMemoryGoalMixin(GoalStore):
    """Goal access for ``InMemoryRepository``."""

    _goals: dict[str, dict[str, Any]]

    async def get_goal(self, root_session_id: str) -> dict[str, Any] | None:
        stored = self._goals.get(root_session_id)
        return _copy_goal(stored) if stored is not None else None

    async def save_goal(self, record: dict[str, Any]) -> None:
        self._goals[record["root_session_id"]] = _copy_goal(record)

    async def delete_goal(self, root_session_id: str) -> bool:
        return self._goals.pop(root_session_id, None) is not None

    async def list_active_goals(self) -> list[dict[str, Any]]:
        return [
            _copy_goal(record)
            for record in self._goals.values()
            if record.get("status") == "active"
        ]
