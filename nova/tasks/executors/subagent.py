"""Sub-agent executor: a delegated child agent as a background task."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from novakit.agent.protocol import ChatAgent

from nova.agent.spawn import SPAWN_DEPTH
from nova.server.service_ref import get_chat_service
from nova.tasks.models import (
    TaskExecutionContext,
    TaskExecutionResult,
    TaskExecutor,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _ChildTurn:
    """Everything needed to run one delegated child turn."""

    target: str
    task_message: str
    workspace: str | None
    depth: int
    provider: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None


async def _parent_route(
    parent_session_id: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Return the parent's persisted provider, model and reasoning effort."""
    if not parent_session_id:
        return None, None, None
    try:
        from nova.db import get_default_data_source

        source = await get_default_data_source()
        row = await source.get_session(parent_session_id)
    except Exception:
        log.debug("sub-agent could not read parent route", exc_info=True)
        return None, None, None
    if not isinstance(row, Mapping):
        return None, None, None
    provider = str(row.get("provider") or "").strip() or None
    model = str(row.get("model") or "").strip() or None
    effort = str(row.get("reasoning_effort") or "").strip() or None
    return provider, model, effort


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
        provider, model, effort = await _parent_route(parent_session_id)
        turn = _ChildTurn(
            target=target,
            task_message=task_message,
            workspace=workspace,
            depth=depth,
            provider=provider,
            model=model,
            reasoning_effort=effort,
        )

        chat_service = get_chat_service()
        if chat_service is not None:
            return await _execute_via_chat_service(chat_service, session, turn)
        return await _execute_direct(session, turn)


async def _execute_direct(
    session: Any,
    turn: _ChildTurn,
) -> TaskExecutionResult:
    """Run the child without the ChatService turn path (unbound fallback)."""
    from nova.app.runtime import build_agent

    agent_kwargs: dict[str, Any] = {
        "agent_key": turn.target,
        "is_sub_agent": True,
        "depth": turn.depth,
        "workspace_dir": turn.workspace,
    }
    if turn.provider:
        agent_kwargs["provider"] = turn.provider
    if turn.model:
        agent_kwargs["model"] = turn.model
    if turn.reasoning_effort:
        agent_kwargs["reasoning_effort"] = turn.reasoning_effort
    sub_agent: ChatAgent = await build_agent(**agent_kwargs)
    result = ""
    async for event, data in sub_agent.chat_stream(
        user_input=turn.task_message,
        session_id=session.id,
        workspace_dir=turn.workspace,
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
    turn: _ChildTurn,
) -> TaskExecutionResult:
    """Run the child as a normal ChatService turn so resume works on it.

    Args:
        chat_service: The process ChatService (registry, buffer, event bus).
        session: The child session created for this task.
        turn: Child turn arguments and inherited parent route.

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
        message=turn.task_message,
        agent_key=turn.target,
        workspace_dir=turn.workspace,
        provider=turn.provider,
        model=turn.model,
        reasoning_effort=turn.reasoning_effort,
    )
    result = ""
    saw_input_required = False
    input_message = ""
    try:
        async for part in iter_parts(
            chat_service.chat_stream_ai_sdk(
                request, is_sub_agent=True, spawn_depth=turn.depth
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
