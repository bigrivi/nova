"""Delegate tool - hand parallel lanes to several sub-agents at once.

Like ``delegate_to_agent`` but for independent work: each lane runs as its own
child agent inside one ``orchestration`` background task, concurrently. Lanes
must not overlap in ``write_scope``; overlapping lanes are refused before
anything is dispatched.
"""

import logging

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.agent.spawn import MAX_SPAWN_DEPTH, SPAWN_DEPTH
from nova.constants import DEFAULT_AGENT_KEY
from nova.tasks.executors.orchestration import find_write_conflict

log = logging.getLogger(__name__)


@tool(
    name="delegate_lanes",
    description=(
        "Delegate independent units of work to several of your sub-agents in "
        "parallel. Each entry in `lanes` runs as its own sub-agent inside one "
        "background orchestration task: `target` must be the key of a sub-agent "
        "you own, `task` the self-contained work for that lane, and "
        "`write_scope` the file paths that lane may edit (omit it for "
        "read-only lanes). Lanes whose write scopes overlap are refused, so "
        "keep each lane to its own directory or files. This returns immediately "
        "with a job handle; the aggregated result is injected back into this "
        "conversation as an automatic follow-up turn (auto-wake). Do NOT block "
        "on it."
    ),
    parameters={
        "type": "object",
        "properties": {
            "lanes": {
                "type": "array",
                "description": "The parallel lanes to run, one sub-agent each",
                "items": {
                    "type": "object",
                    "properties": {
                        "target": {
                            "type": "string",
                            "description": "The key of the sub-agent for this lane",
                        },
                        "task": {
                            "type": "string",
                            "description": "The self-contained task for this lane",
                        },
                        "write_scope": {
                            "type": "array",
                            "description": "File paths this lane may edit",
                            "items": {"type": "string"},
                        },
                    },
                    "required": ["target", "task"],
                },
            }
        },
        "required": ["lanes"],
    },
)
async def delegate_lanes(lanes: list[dict]) -> ToolResult:
    """Fan *lanes* out to sub-agents in one background orchestration task."""
    try:
        from nova.db import get_default_data_source
        from nova.session.manager import get_session_manager
        from nova.tasks.manager import get_background_task_manager

        # Root agent is depth 0; refuse a spawn that would recurse past the ceiling.
        child_depth = SPAWN_DEPTH.get() + 1
        if child_depth > MAX_SPAWN_DEPTH:
            return ToolResult(
                success=False,
                content=(
                    f"Delegation refused: spawn depth limit ({MAX_SPAWN_DEPTH}) reached. "
                    "Do the work directly."
                ),
            )

        if not lanes:
            return ToolResult(success=False, content="No lanes to delegate.")

        data_source = await get_default_data_source()
        session_manager = get_session_manager()
        current_session = session_manager.get_current_session()
        parent_session_id = current_session.id if current_session else None
        parent_workspace = current_session.workspace_dir if current_session else None
        if not parent_session_id:
            return ToolResult(
                success=False,
                content="Cannot delegate without an active session.",
            )

        parent_key = (
            current_session.agent_key if current_session else None
        ) or DEFAULT_AGENT_KEY
        children = {
            child.get("key") for child in await data_source.get_child_agents(parent_key)
        }
        for index, lane in enumerate(lanes):
            target = str(lane.get("target", ""))
            if await data_source.get_agent(target) is None:
                return ToolResult(
                    success=False,
                    content=(
                        f"Unknown delegation target '{target}' in lane {index + 1}. "
                        "It must be the key of an existing sub-agent."
                    ),
                )
            if target not in children:
                return ToolResult(
                    success=False,
                    content=(
                        f"'{target}' in lane {index + 1} is not one of your sub-agents. "
                        "Delegate only to a key listed in the 'Available Sub-Agents' "
                        "section of your system prompt."
                    ),
                )

        conflict = find_write_conflict(lanes)
        if conflict is not None:
            return ToolResult(success=False, content=conflict)

        record = get_background_task_manager().submit(
            "orchestration",
            {
                "lanes": [
                    {
                        "target": str(lane.get("target", "")),
                        "task_message": str(lane.get("task", "")),
                        "write_scope": lane.get("write_scope"),
                    }
                    for lane in lanes
                ],
                "depth": child_depth,
                "workspace": parent_workspace,
                "parent_session_id": parent_session_id,
            },
            session_id=parent_session_id,
            label=f"lanes:{len(lanes)}",
            timeout_seconds=None,
            background=True,
        )
        log.info(
            "Orchestration of %d lanes started as task %s", len(lanes), record.task_id
        )
        return ToolResult(
            success=True,
            content=(
                f"{len(lanes)} sub-agents started in the background "
                f"(task {record.task_id}). You will be notified with their "
                "aggregated result as a later message. "
                "Do not wait or poll; continue with other work or end your response."
            ),
        )

    except Exception as e:
        log.error("Failed to delegate %d lanes: %s", len(lanes), e)
        return ToolResult(success=False, content=f"Failed to delegate lanes: {e!s}")


TOOL = delegate_lanes
