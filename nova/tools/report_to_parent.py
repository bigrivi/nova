"""Report a milestone or blocker to the parent session.

A delegated sub-agent calls this mid-run; the text is steered into the parent
session's inbox, so the parent reads it on its next step (or as a fresh turn
when idle) without the child needing to finish first.
"""

from __future__ import annotations

import logging

from novakit.llm import ToolResult
from novakit.tools.registry import tool

log = logging.getLogger(__name__)


def _find_task_title(session_id: str) -> str:
    """Return the whitespace-collapsed task title for *session_id*, or ""."""
    try:
        from nova.tasks.manager import get_background_task_manager

        for record in get_background_task_manager().list_all():
            metadata = getattr(record, "metadata", None) or {}
            if metadata.get("child_session_id") == session_id:
                title = metadata.get("task_title")
                return " ".join(title.split()) if isinstance(title, str) else ""
    except Exception as exc:
        log.warning("task title lookup failed for %s: %s", session_id, exc)
    return ""


@tool(
    name="report_to_parent",
    description=(
        "Report a milestone or blocker to the parent session. "
        "Only a delegated sub-agent has a parent; call it when you reach a "
        "milestone, get blocked, or need a decision, instead of waiting "
        "until the end. The parent receives the message before its next step."
    ),
    parameters={
        "type": "object",
        "properties": {
            "message": {
                "type": "string",
                "description": "Milestone or blocker summary for the parent",
            },
        },
        "required": ["message"],
    },
)
async def report_to_parent(message: str) -> ToolResult:
    """Deliver *message* to the parent session via its steer inbox."""
    from nova.server.service_ref import get_chat_service
    from nova.server.steer_inbox import SteerInboxFull, SteerItem
    from nova.session.manager import get_session_manager

    # shortcut: reuse the steer inbox, not a separate channel; a busy parent
    # hit often enough refuses at 20 queued steers (SteerInboxFull).
    text = message.strip()
    if not text:
        return ToolResult(success=False, content="message must not be empty")
    current = get_session_manager().get_current_session()
    if current is None or not current.parent_id:
        return ToolResult(
            success=False,
            content="report_to_parent has no parent session "
            "(only a delegated sub-agent can report)",
        )
    service = get_chat_service()
    if service is None:
        return ToolResult(
            success=False, content="cannot reach the parent: no chat service"
        )
    target_value = getattr(current, "agent_key", None)
    target = target_value if isinstance(target_value, str) and target_value else ""
    header_tokens = f"{target} {current.id[:8]}" if target else current.id[:8]
    header = f"[subagent-report {header_tokens}]"
    title = _find_task_title(current.id)
    if title:
        header = f"{header} {title}"
    tagged = f"{header}\n{text}"
    try:
        await service.steer(
            current.parent_id, SteerItem(message=tagged, display_text=tagged)
        )
    except SteerInboxFull:
        return ToolResult(
            success=False, content="parent inbox is full; slow down or wait"
        )
    except Exception as exc:
        return ToolResult(success=False, content=f"report failed: {exc}")
    return ToolResult(success=True, content="reported to parent")


TOOL = report_to_parent
