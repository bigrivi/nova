"""The permission policy currently in force, read-only.

Read-only on purpose: remembered grants are still scoped to a session and held
in memory, so there is nothing here a client could write that would survive the
process. What a client *can* do is show the user which mode and which rules are
answering a command, instead of sending them to `~/.nova/permissions.json`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from nova.policy import get_policy_provider
from nova.server.schemas import (
    PermissionPolicy,
    PermissionRuleRecord,
    SavedGrantRecord,
    ToolEffectRecord,
)
from nova.tools.permissions import permissions_path

router = APIRouter()


@router.get("/api/permissions", response_model=PermissionPolicy)
async def get_permissions(workspace: str | None = None) -> PermissionPolicy:
    """Return the mode and rules a tool call would be judged by.

    ``workspace`` is optional: remembered approvals are per workspace, so without
    one there is nothing to list.
    """
    path = permissions_path()
    provider = get_policy_provider()
    payload = provider.permissions()
    shell = payload.get("shell")
    shell_block = shell if isinstance(shell, dict) else {}

    return PermissionPolicy(
        mode=provider.permission_mode(),
        path=str(path),
        configured=path.is_file(),
        block_reads_outside_workspace=bool(
            payload.get("block_reads_outside_workspace", False)
        ),
        shell_allow=[str(item) for item in shell_block.get("allow") or []],
        shell_ask=[
            PermissionRuleRecord(
                description=str(entry.get("description", "")),
                match=str(entry.get("match", "")),
            )
            for entry in shell_block.get("ask") or []
            if isinstance(entry, dict)
        ],
        shell_disable=[str(item) for item in shell_block.get("disable") or []],
        tools=_tool_effects(payload.get("tools")),
        saved_grants=_saved_grants(workspace),
    )


def _saved_grants(workspace: str | None) -> list[SavedGrantRecord]:
    """Remembered approvals for *workspace*, newest first."""
    if not workspace:
        return []
    from nova.tools.grants import entries

    return [
        SavedGrantRecord(
            rule=str(entry.get("rule") or ""),
            family=str(entry.get("family") or ""),
            digest=str(entry.get("digest") or ""),
            created_at=int(entry.get("created_at") or 0),
        )
        for entry in entries(workspace)
        if entry.get("rule")
    ]


def _tool_effects(value: Any) -> list[ToolEffectRecord]:
    """Render the `tools` map, skipping the `_readme` key and unknown effects."""
    if not isinstance(value, dict):
        return []
    allowed = {"allow", "ask", "deny"}
    return [
        ToolEffectRecord(name=str(name), effect=str(effect))
        for name, effect in value.items()
        if not str(name).startswith("_") and str(effect) in allowed
    ]
