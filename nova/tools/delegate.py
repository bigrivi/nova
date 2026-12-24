"""Delegate tool - hand a task to one of your sub-agents, asynchronously.

The tool returns immediately with a task handle: the sub-agent runs in the
background (as a ``subagent`` task on the shared BackgroundTaskManager) and its
result is delivered back to this conversation as a later turn (auto-wake). The
model must not wait or poll.
"""

import logging

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.agent.spawn import MAX_SPAWN_DEPTH, SPAWN_DEPTH
from nova.constants import DEFAULT_AGENT_KEY

log = logging.getLogger(__name__)


@tool(
    name="delegate_to_agent",
    concurrent_safe=False,
    description=(
        "Delegate a focused task to one of your sub-agents. `target` must be "
        "the key of a sub-agent you own — see the 'Available Sub-Agents' "
        "section of your system prompt for the exact keys; never invent a "
        "target. The sub-agent runs in the BACKGROUND and starts "
        "fresh with no memory of this conversation, so put everything it needs in "
        "`task`. This returns immediately with a job handle; its result is "
        "injected back into this conversation as an automatic follow-up turn "
        "(auto-wake), so you do not have to stay on the same turn to receive it "
        "— end your response and the result will arrive on its own. Do NOT block "
        "on it: if you or the user needs to know whether it has finished, "
        "`subagent_status` reports it. Delegate a self-contained unit of work; "
        "do it yourself for a single lookup or a trivial edit. While a "
        "sub-agent task is still running, `message_subagent` (with its task_id) "
        "appends an extra instruction instead of delegating again."
    ),
    parameters={
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": "The key of the sub-agent to delegate to",
            },
            "task": {
                "type": "string",
                "description": "The self-contained task for the sub-agent to execute",
            },
            "context": {
                "type": "string",
                "description": "Additional context or instructions (optional)",
            },
            "child_session_id": {
                "type": "string",
                "description": (
                    "Continue the task on this child session instead of "
                    "starting a new one; it must be one of your sub-agent "
                    "sessions (optional)"
                ),
            },
            "description": {
                "type": "string",
                "description": (
                    "A short 3-5 word label for the task, "
                    "displayed to the user (optional)"
                ),
            },
        },
        "required": ["target", "task"],
    },
)
async def delegate_to_agent(
    target: str,
    task: str,
    context: str | None = None,
    child_session_id: str | None = None,
    description: str | None = None,
) -> ToolResult:
    """Fire *task* to sub-agent *target* in the background and return a handle.

    Args:
        target: Key of the sub-agent to delegate to.
        task: Self-contained task for the sub-agent to execute.
        context: Additional context or instructions (optional).
        child_session_id: Existing child session to continue on instead of
            starting a new one (optional).
        description: Short 3-5 word label displayed to the user (optional).

    Returns:
        A tool result with the background task handle, or a refusal.
    """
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

        data_source = await get_default_data_source()
        if await data_source.get_agent(target) is None:
            return ToolResult(
                success=False,
                content=(
                    f"Unknown delegation target '{target}'. It must be the key of "
                    "an existing sub-agent."
                ),
            )

        session_manager = get_session_manager()
        current_session = session_manager.get_current_session()
        parent_session_id = current_session.id if current_session else None
        parent_workspace = current_session.workspace_dir if current_session else None
        if not parent_session_id:
            return ToolResult(
                success=False,
                content="Cannot delegate without an active session.",
            )

        # The roster in the system prompt is the offer; this is the enforcement.
        # A model that recalled another agent's child key from history must not
        # be able to call it, or the parent/child table only describes intent.
        parent_key = (
            current_session.agent_key if current_session else None
        ) or DEFAULT_AGENT_KEY
        children = {
            child.get("key") for child in await data_source.get_child_agents(parent_key)
        }
        if target not in children:
            return ToolResult(
                success=False,
                content=(
                    f"'{target}' is not one of your sub-agents. Delegate only to a key "
                    "listed in the 'Available Sub-Agents' section of your system prompt."
                ),
            )

        task_message = task
        if context:
            task_message = f"{task}\n\nAdditional context:\n{context}"

        record = get_background_task_manager().submit(
            "subagent",
            {
                "target": target,
                "task_message": task_message,
                "depth": child_depth,
                "workspace": parent_workspace,
                "parent_session_id": parent_session_id,
                "resume_session_id": child_session_id,
                "description": (description or "").strip(),
            },
            session_id=parent_session_id,
            label=f"delegate:{target}",
            timeout_seconds=None,
            background=True,
        )
        log.info("Delegation to '%s' started as task %s", target, record.task_id)
        return ToolResult(
            success=True,
            content=(
                f"Sub-agent '{target}' started in the background (task {record.task_id}). "
                "You will be notified with its result as a later message. "
                "Do not wait or poll; continue with other work or end your response."
            ),
        )

    except Exception as e:
        log.error("Failed to delegate task to '%s': %s", target, e)
        return ToolResult(success=False, content=f"Failed to delegate task: {e!s}")


TOOL = delegate_to_agent
