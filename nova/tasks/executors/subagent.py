"""Sub-agent executor: a delegated child agent as a background task."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from novakit.agent.protocol import ChatAgent

from nova.agent.spawn import SPAWN_DEPTH
from nova.server.service_ref import get_chat_service
from nova.tasks.models import (
    TaskExecutionContext,
    TaskExecutionResult,
    TaskExecutor,
)


class SubagentExecutor(TaskExecutor):
    """Runs a delegated sub-agent to completion as a background task.

    Unlimited by design: delegation is bounded by ``SPAWN_DEPTH`` rather than
    the shell/code_run concurrency budget, and a child may itself delegate.
    """

    kind = "subagent"
    unlimited = True

    async def execute(
        self,
        arguments: Mapping[str, object],
        context: TaskExecutionContext,
    ) -> TaskExecutionResult:
        """Run a delegated sub-agent to completion as a background task.

        The child runs in its own persisted session (isolated from the parent);
        its final content is the task result the parent is woken with. Spawn
        depth is set here so any tools the child delegates recurse under the
        ceiling.
        """
        from nova.session.manager import get_session_manager

        target = str(arguments.get("target", ""))
        task_message = str(arguments.get("task_message", ""))
        depth = int(str(arguments.get("depth", 1)))
        workspace = arguments.get("workspace")
        workspace = str(workspace) if workspace else None
        parent_session_id = arguments.get("parent_session_id")
        parent_session_id = str(parent_session_id) if parent_session_id else None
        resume_session_id = arguments.get("resume_session_id")
        resume_session_id = str(resume_session_id) if resume_session_id else None
        description = arguments.get("description")
        task_title = ""
        if isinstance(description, str) and description.strip():
            task_title = " ".join(description.split())[:80]
        if not task_title:
            task_title = " ".join(task_message.split())[:80]

        SPAWN_DEPTH.set(depth)
        context.set_metadata("target", target)

        session_manager = get_session_manager()
        if resume_session_id:
            session = await session_manager.load_session(resume_session_id)
            if session is None:
                return TaskExecutionResult(
                    success=False, error=f"Unknown session '{resume_session_id}'."
                )
            if parent_session_id and session.parent_id != parent_session_id:
                return TaskExecutionResult(
                    success=False,
                    error="Session does not belong to this conversation.",
                )
            if session.agent_key != target:
                return TaskExecutionResult(
                    success=False,
                    error="Session runs a different sub-agent.",
                )
            if (
                workspace
                and session.workspace_dir
                and workspace != session.workspace_dir
            ):
                return TaskExecutionResult(
                    success=False, error="Session belongs to another workspace."
                )
            workspace = session.workspace_dir or workspace
        else:
            session = await session_manager.create_session(
                persist=True,
                first_message=task_message,
                agent_key=target,
                parent_id=parent_session_id,
                workspace_dir=workspace,
            )
        context.set_metadata("child_session_id", session.id)
        context.set_metadata("task_title", task_title)

        chat_service = get_chat_service()
        if chat_service is not None:
            return await _execute_via_chat_service(
                chat_service, session, target, task_message, workspace, depth
            )
        return await _execute_direct(session, target, task_message, workspace, depth)


async def _execute_direct(
    session: Any,
    target: str,
    task_message: str,
    workspace: str | None,
    depth: int,
) -> TaskExecutionResult:
    """Run the child without the ChatService turn path (unbound fallback)."""
    from nova.app.runtime import build_agent

    sub_agent: ChatAgent = await build_agent(
        agent_key=target, is_sub_agent=True, depth=depth, workspace_dir=workspace
    )
    result = ""
    async for event, data in sub_agent.chat_stream(
        user_input=task_message, session_id=session.id, workspace_dir=workspace
    ):
        if event.value == "done":
            if isinstance(data, dict):
                result = data.get("content", "") or result
                reason = data.get("reason", "")
                if reason and reason != "completed":
                    return TaskExecutionResult(
                        success=False,
                        result=result,
                        error=f"Task ended with reason: {reason}",
                    )
            break
        if event.value == "error":
            return TaskExecutionResult(
                success=False, result=result, error=f"Agent error: {data}"
            )
        if event.value == "text_delta" and isinstance(data, str):
            result += data
    return TaskExecutionResult(success=True, result=result)


async def _execute_via_chat_service(
    chat_service: Any,
    session: Any,
    target: str,
    task_message: str,
    workspace: str | None,
    depth: int,
) -> TaskExecutionResult:
    """Run the child as a normal ChatService turn so resume works on it.

    Args:
        chat_service: The process ChatService (registry, buffer, event bus).
        session: The child session created for this task.
        target: Agent key the child runs as.
        task_message: User message starting the child turn.
        workspace: Workspace directory for the turn, if any.
        depth: Spawn depth the child delegates under.

    Returns:
        The terminal task result with accumulated text as the result.
    """
    from nova.server.ai_sdk_frames import iter_parts
    from nova.server.request_registry import _RESERVED
    from nova.server.schemas import ChatRequest

    registry = chat_service.request_registry
    if not await registry.try_register(session.id, _RESERVED):
        return TaskExecutionResult(
            success=False, error="child session already has a live turn"
        )
    request = ChatRequest(
        session_id=session.id,
        message=task_message,
        agent_key=target,
        workspace_dir=workspace,
    )
    result = ""
    saw_input_required = False
    input_message = ""
    try:
        async for part in iter_parts(
            chat_service.chat_stream_ai_sdk(
                request, is_sub_agent=True, spawn_depth=depth
            )
        ):
            kind = part.get("type")
            if kind == "text-delta":
                result += str(part.get("delta") or "")
            elif kind == "data-nova-input-required":
                saw_input_required = True
                data = part.get("data")
                if isinstance(data, dict):
                    input_message = str(data.get("message") or "")
            elif kind == "abort":
                return TaskExecutionResult(
                    success=False,
                    result=result,
                    error="Task ended with reason: stopped",
                )
            elif kind == "error":
                return TaskExecutionResult(
                    success=False,
                    result=result,
                    error=str(part.get("errorText") or "Agent error"),
                )
            elif kind == "finish":
                if saw_input_required:
                    suffix = f": {input_message}" if input_message else ""
                    return TaskExecutionResult(
                        success=False,
                        result=result,
                        error=f"Task ended with reason: requires_input{suffix}",
                    )
                return TaskExecutionResult(success=True, result=result)
    except Exception:
        await registry.mark_done(session.id)
        raise
    if saw_input_required:
        suffix = f": {input_message}" if input_message else ""
        return TaskExecutionResult(
            success=False,
            result=result,
            error=f"Task ended with reason: requires_input{suffix}",
        )
    return TaskExecutionResult(
        success=False, result=result, error="Task ended without a terminal event"
    )
