"""LLM-facing controls for generic background tasks."""

from __future__ import annotations

import asyncio
import json

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tasks.manager import get_background_task_manager
from nova.tasks.models import TERMINAL_STATUSES, TaskRecord

_POLL_INTERVAL_SECONDS = 0.1
_MAX_TIMEOUT_MS = 600_000
_MAX_OUTPUT_CHARS = 160_000
_WAITS = ("none", "output", "exit")


def _output_payload(
    task: TaskRecord,
    waited: str,
    offset: int | None,
    max_chars: int,
) -> dict[str, object]:
    """Slice a task's retained output tail into the tool response payload.

    ``offset`` indexes the retained tail (the only output the runtime keeps),
    not the task's total ``output_bytes``: when earlier output was dropped,
    slicing starts at the oldest retained character and
    ``output_truncated`` says so.
    """
    retained = task.output_tail or ""
    if offset is None:
        sliced = retained
    else:
        start = max(0, offset)
        sliced = retained[start:] if start <= len(retained) else ""
    return {
        "task_id": task.task_id,
        "status": task.status,
        "exit_code": task.exit_code,
        "output": sliced[:max_chars],
        "output_truncated": task.output_truncated,
        "output_bytes": task.output_bytes,
        "waited": waited,
    }


def _not_found(task_id: str) -> ToolResult:
    return ToolResult(
        success=False,
        content=(
            f"Background task '{task_id}' not found in this session; "
            "call background_task_list to see its tasks."
        ),
    )


@tool(
    name="background_task_list",
    description="List background tasks in the current conversation session.",
    parameters={"type": "object", "properties": {}},
)
async def background_task_list(session_id: str = "") -> ToolResult:
    """List background tasks owned by the current session."""
    tasks = get_background_task_manager().list_for_session(session_id)
    return ToolResult(
        success=True,
        content=json.dumps(
            [task.to_dict(include_output=False) for task in tasks],
            ensure_ascii=False,
        ),
    )


@tool(
    name="background_task_status",
    description="Get the current state and output preview for a background task.",
    parameters={
        "type": "object",
        "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"],
    },
)
async def background_task_status(task_id: str, session_id: str = "") -> ToolResult:
    """Return a task's state when it belongs to the current session."""
    task = get_background_task_manager().get(task_id, session_id)
    if task is None:
        return ToolResult(success=False, content="Background task not found")
    return ToolResult(
        success=True,
        content=json.dumps(task.to_dict(), ensure_ascii=False),
    )


@tool(
    name="background_task_logs",
    description="Read the retained output tail for a background task.",
    parameters={
        "type": "object",
        "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"],
    },
)
async def background_task_logs(task_id: str, session_id: str = "") -> ToolResult:
    """Return bounded output and state for an owned task."""
    task = get_background_task_manager().get(task_id, session_id)
    if task is None:
        return ToolResult(success=False, content="Background task not found")
    return ToolResult(
        success=True,
        content=json.dumps(
            {
                "task_id": task.task_id,
                "status": task.status,
                "output_tail": task.output_tail,
                "output_truncated": task.output_truncated,
            },
            ensure_ascii=False,
        ),
    )


@tool(
    name="background_task_cancel",
    description="Cancel a background task owned by the current conversation.",
    parameters={
        "type": "object",
        "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"],
    },
)
async def background_task_cancel(task_id: str, session_id: str = "") -> ToolResult:
    """Cancel an active task if it belongs to the current session."""
    cancelled = await get_background_task_manager().cancel(task_id, session_id)
    if not cancelled:
        return ToolResult(
            success=False,
            content="Background task not found or is already finished",
        )
    return ToolResult(
        success=True,
        content=json.dumps(
            {"task_id": task_id, "status": "cancelled"},
            ensure_ascii=False,
        ),
    )


@tool(
    name="background_task_output",
    description=(
        "Read a background task's retained output, optionally blocking until "
        "the task exits (wait=exit), new output arrives (wait=output), or the "
        "timeout elapses. Prefer this over polling background_task_logs in a "
        "loop: a timeout is a normal result (waited=timeout), not an error. "
        "Output is the bounded retained tail only; offset indexes that tail, "
        "and output_truncated reports whether earlier output was dropped."
    ),
    parameters={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "wait": {
                "type": "string",
                "enum": ["none", "output", "exit"],
                "default": "none",
            },
            "timeout_ms": {
                "type": "integer",
                "minimum": 0,
                "maximum": 600000,
                "default": 30000,
            },
            "offset": {"type": "integer", "minimum": 0},
            "max_chars": {
                "type": "integer",
                "minimum": 1,
                "maximum": 160000,
                "default": 30000,
            },
        },
        "required": ["task_id"],
    },
)
async def background_task_output(
    task_id: str,
    wait: str = "none",
    timeout_ms: int = 30000,
    offset: int | None = None,
    max_chars: int = 30000,
    session_id: str = "",
) -> ToolResult:
    """Return a task's retained output, blocking as requested.

    Args:
        task_id: Background task owned by the current session.
        wait: "none" to return immediately, "exit" to block until the task
            reaches a terminal state, "output" to block until the output
            grows or the task ends.
        timeout_ms: Blocking budget in milliseconds, clamped to 0..600000.
            Expiry is reported as ``waited="timeout"``, not an error.
        offset: Character offset into the retained output tail. ``None``
            returns the whole retained tail; beyond its end returns "".
        max_chars: Maximum characters returned, clamped to 1..160000.
        session_id: Owning session, injected by the tool invoker.

    Returns:
        JSON with task state, the output slice, and ``waited`` naming what
        actually ended the wait ("exit", "output", "timeout", "immediate").
    """
    if wait not in _WAITS:
        return ToolResult(
            success=False,
            content=f"wait must be one of {', '.join(_WAITS)}; got '{wait}'",
        )
    timeout_seconds = max(0, min(_MAX_TIMEOUT_MS, timeout_ms)) / 1000
    max_chars = max(1, min(_MAX_OUTPUT_CHARS, max_chars))
    manager = get_background_task_manager()
    task = manager.get(task_id, session_id)
    if task is None:
        return _not_found(task_id)

    waited = "immediate"
    if wait == "exit":
        waited_record = await manager.wait(task_id, session_id, timeout_seconds)
        if waited_record is not None:
            task = waited_record
            waited = "exit"
        else:
            latest = manager.get(task_id, session_id)
            if latest is None:
                return _not_found(task_id)
            task = latest
            waited = "timeout"
    elif wait == "output":
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        initial_bytes = task.output_bytes
        waited = "timeout"
        while True:
            current = manager.get(task_id, session_id)
            if current is None:
                return _not_found(task_id)
            task = current
            if current.output_bytes != initial_bytes:
                waited = "output"
                break
            if current.status in TERMINAL_STATUSES:
                waited = "exit"
                break
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(_POLL_INTERVAL_SECONDS, remaining))

    return ToolResult(
        success=True,
        content=json.dumps(
            _output_payload(task, waited, offset, max_chars),
            ensure_ascii=False,
        ),
    )


TOOL_LIST = background_task_list
TOOL_STATUS = background_task_status
TOOL_LOGS = background_task_logs
TOOL_CANCEL = background_task_cancel
TOOL_OUTPUT = background_task_output
