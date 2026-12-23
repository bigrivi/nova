"""Message a running sub-agent: append an instruction before its next step.

``delegate_to_agent`` returns immediately with a task handle; the child runs in
the background. When the user adds or corrects a requirement mid-flight, this
tool drops the follow-up into the child session's steer inbox, so the
sub-agent reads it before its next step without restarting.
"""

from __future__ import annotations

import logging

from novakit.llm import ToolResult
from novakit.tools.registry import tool

log = logging.getLogger(__name__)


@tool(
    name="message_subagent",
    concurrent_safe=False,
    description=(
        "Send an additional instruction to a sub-agent task that is still running. "
        "The sub-agent receives it before its next step, without restarting: use "
        "it when the user adds or corrects a requirement after delegation. "
        "The task id is the one delegate_to_agent returned."
    ),
    parameters={
        "type": "object",
        "properties": {
            "task_id": {
                "type": "string",
                "description": "Sub-agent task id from delegate_to_agent",
            },
            "message": {
                "type": "string",
                "description": "Instruction to deliver to the running sub-agent",
            },
        },
        "required": ["task_id", "message"],
    },
)
async def message_subagent(
    task_id: str, message: str, session_id: str = ""
) -> ToolResult:
    """Deliver *message* to a still-running sub-agent task in this session."""
    from nova.server.service_ref import get_chat_service
    from nova.server.steer_inbox import SteerInboxFull, SteerItem
    from nova.tasks.manager import get_background_task_manager

    text = message.strip()
    if not text:
        return ToolResult(success=False, content="message must not be empty")
    manager = get_background_task_manager()
    task = manager.get(task_id, session_id)
    if task is None:
        return ToolResult(
            success=False, content="No such sub-agent task in this conversation"
        )
    if task.kind != "subagent":
        return ToolResult(
            success=False, content=f"Task {task_id} is not a sub-agent task"
        )
    child = task.metadata.get("child_session_id")
    if not isinstance(child, str) or not child:
        return ToolResult(
            success=False,
            content="Sub-agent session is not ready yet; try again in a moment",
        )
    if task.status not in {"queued", "running"}:
        return ToolResult(
            success=False,
            content=(
                f"Sub-agent task already {task.status}; delegate again with "
                "the extra instruction instead"
            ),
        )
    service = get_chat_service()
    if service is None:
        return ToolResult(
            success=False,
            content="Sub-agent messaging is unavailable in this process",
        )
    try:
        await service.steer(child, SteerItem(message=text, display_text=text))
    except SteerInboxFull:
        return ToolResult(
            success=False, content="Sub-agent inbox is full; wait for it to catch up"
        )
    target = task.metadata.get("target")
    name = str(target) if target else "sub-agent"
    return ToolResult(
        success=True,
        content=(
            f"Delivered to {name}: the sub-agent will apply it before its next step."
        ),
    )


TOOL = message_subagent
