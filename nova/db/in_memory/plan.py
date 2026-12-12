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
        """Merge *steps* into the stored plan, preserving step progress.

        Same-id steps keep their old ``status``/``owner``/``note`` unless the
        new step sets that key explicitly; new ids start ``pending``. Ids
        missing from *steps* are deleted.
        """
        now = int(time.time() * 1000)
        old = {
            step["id"]: step
            for step in self._plans.get(root_session_id, {}).get("steps", [])
        }
        merged = []
        for step in steps:
            previous = old.get(step.get("id", ""))
            merged.append(
                {
                    "id": step.get("id", ""),
                    "content": step.get("content", ""),
                    "status": step["status"]
                    if step.get("status") is not None
                    else (previous["status"] if previous else "pending"),
                    "deps": list(step.get("deps") or []),
                    "owner": step["owner"]
                    if step.get("owner") is not None
                    else (previous["owner"] if previous else None),
                    "write_scope": list(step.get("write_scope") or []),
                    "verify": step.get("verify"),
                    "note": step["note"]
                    if step.get("note") is not None
                    else (previous["note"] if previous else None),
                    "updated_at": now,
                }
            )
        self._plans[root_session_id] = {
            "goal": goal,
            "updated_at": now,
            "steps": merged,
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
