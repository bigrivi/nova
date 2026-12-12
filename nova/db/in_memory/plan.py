"""Per-step execution plans for the in-memory repository."""

from __future__ import annotations

import time
from typing import Any

from nova.db.repository import PlanStore


def _copy_step(step: dict[str, Any]) -> dict[str, Any]:
    """Copy a stored step so callers cannot mutate repository state."""
    copied = dict(step)
    copied["deps"] = list(step.get("deps") or [])
    copied["write_scope"] = list(step.get("write_scope") or [])
    return copied


class InMemoryPlanMixin(PlanStore):
    """Plan access for ``InMemoryRepository``."""

    _plans: dict[str, dict[str, Any]]

    async def save_plan(
        self, root_session_id: str, goal: str, steps: list[dict[str, Any]]
    ) -> None:
        now = int(time.time() * 1000)
        self._plans[root_session_id] = {
            "goal": goal,
            "updated_at": now,
            "steps": [
                {
                    "id": step.get("id", ""),
                    "content": step.get("content", ""),
                    "status": step.get("status", "pending"),
                    "deps": list(step.get("deps") or []),
                    "owner": step.get("owner"),
                    "write_scope": list(step.get("write_scope") or []),
                    "verify": step.get("verify"),
                    "note": step.get("note"),
                    "updated_at": now,
                }
                for step in steps
            ],
        }

    async def get_plan(self, root_session_id: str) -> dict[str, Any]:
        stored = self._plans.get(root_session_id)
        if stored is None:
            return {"goal": "", "steps": []}
        return {
            "goal": stored["goal"],
            "steps": [_copy_step(step) for step in stored["steps"]],
        }

    async def update_plan_step(
        self,
        root_session_id: str,
        step_id: str,
        status: str | None = None,
        note: str | None = None,
        owner: str | None = None,
    ) -> bool:
        stored = self._plans.get(root_session_id)
        if stored is None:
            return False
        for step in stored["steps"]:
            if step.get("id") != step_id:
                continue
            if status is not None:
                step["status"] = status
            if note is not None:
                step["note"] = note
            if owner is not None:
                step["owner"] = owner
            step["updated_at"] = int(time.time() * 1000)
            return True
        return False
