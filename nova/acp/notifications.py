"""Out-of-band ACP session updates: history, plans and slash commands."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from acp.schema import (
    AgentPlanUpdate,
    AvailableCommand,
    AvailableCommandsUpdate,
    PlanEntry,
)

from nova.acp.base import AcpAgentBase
from nova.acp.history import replay_updates

log = logging.getLogger(__name__)


class NotificationsMixin(AcpAgentBase):
    """Emit ACP history replay, plan updates and command advertisements."""

    async def _emit_history(self, session_id: str, workspace: str) -> None:
        """Replay persisted conversation history to the ACP client."""
        try:
            history = await self._session_service().list_messages(session_id)
        except Exception:
            log.warning(
                "ACP history lookup failed for session %s", session_id, exc_info=True
            )
            return
        for update in replay_updates(workspace, history.items):
            await self._send_update(session_id, update)

    async def _emit_plan(self, session_id: str) -> None:
        """Send the current Nova plan to the ACP client when one exists."""
        if self._conn is None:
            return
        try:
            from nova.db import get_default_data_source

            data_source = await get_default_data_source()
            plan = await data_source.get_plan(session_id)
        except Exception:
            log.debug(
                "ACP plan lookup failed for session %s", session_id, exc_info=True
            )
            return
        steps = plan.get("steps") if isinstance(plan, dict) else None
        if not steps:
            return
        await self._send_update(
            session_id,
            AgentPlanUpdate(entries=_plan_entries(steps)),
        )

    async def _emit_commands(self, session_id: str, workspace: str) -> None:
        """Advertise Nova custom slash commands to the ACP client."""
        if self._conn is None:
            return
        try:
            from nova.server.routers.slash_commands import discover_commands
            from nova.settings import nova_home

            commands = discover_commands(Path(workspace), nova_home())
        except Exception:
            log.debug("ACP slash command discovery failed", exc_info=True)
            return
        available = [
            AvailableCommand(
                name=str(item.get("name") or ""),
                description=str(item.get("description") or ""),
            )
            for item in commands
            if str(item.get("name") or "").strip()
        ]
        if not available:
            return
        await self._send_update(
            session_id,
            AvailableCommandsUpdate(available_commands=available),
        )


def _plan_entries(steps: list[Any]) -> list[PlanEntry]:
    entries: list[PlanEntry] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        raw_status = str(step.get("status") or "pending")
        status = (
            "completed"
            if raw_status in ("done", "cancelled")
            else "in_progress"
            if raw_status == "in_progress"
            else "pending"
        )
        entries.append(
            PlanEntry(
                content=str(step.get("content") or step.get("id") or ""),
                priority="medium",
                status=status,  # type: ignore[arg-type]
            )
        )
    return entries
