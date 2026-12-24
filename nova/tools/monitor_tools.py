"""Monitor tools: run a shell command detached and wake the session to check it.

``monitor_command`` starts a shell task in the background and, after
``check_after_ms``, wakes the owning session with a short prompt to inspect
the task -- so the model waits for a check-in instead of polling. The wake
text carries only the task id and the inspection hint, never output content;
reading output stays with ``background_task_output`` / ``monitor_events``.
When the monitored task itself finishes, the usual background completion
auto-wake delivers its result (see ``nova.server.context``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tasks.manager import get_background_task_manager
from nova.tasks.models import TERMINAL_STATUSES
from nova.tools.background_task_tools import background_task_output

log = logging.getLogger(__name__)

_MAX_TIMEOUT_SECONDS = 86_400
_pending_wakes: set[asyncio.Task[None]] = set()


async def _wake_session(session_id: str, text: str) -> bool:
    """Start a headless wake turn on *session_id* seeded with *text*.

    Reuses the completion auto-wake path (``start_headless_turn``) via the
    process-wide ChatService from ``service_ref``. Returns False when no chat
    service is bound (non-server process) or the session is busy; callers log
    and move on either way -- a missed check-in wake is not fatal because the
    task's own completion wake still fires when it ends.
    """
    from nova.server.headless_turn import start_headless_turn
    from nova.server.service_ref import get_chat_service

    chat_service = get_chat_service()
    if chat_service is None:
        log.warning("Monitor wake dropped: no chat service bound for %s", session_id)
        return False
    return await start_headless_turn(
        chat_service, session_id, text, {"from_monitor": True}
    )


async def _check_wake(task_id: str, session_id: str, check_after_ms: int) -> None:
    """Wake *session_id* once *check_after_ms* elapses if the task still runs."""
    try:
        await asyncio.sleep(check_after_ms / 1000)
    except asyncio.CancelledError:
        return
    try:
        task = get_background_task_manager().get(task_id, session_id)
        if task is None or task.status in TERMINAL_STATUSES:
            return
        text = (
            f"[monitor check] task_id={task_id} status={task.status}: the "
            "monitored command is still running. Call background_task_output "
            "or monitor_events to inspect its output."
        )
        if not await _wake_session(session_id, text):
            log.warning("Monitor check wake not delivered for task %s", task_id)
    except Exception:
        log.warning("Monitor check wake failed for task %s", task_id, exc_info=True)


def _schedule_check_wake(task_id: str, session_id: str, check_after_ms: int) -> None:
    """Arm the timed wake for a freshly submitted monitor task."""
    wake = asyncio.create_task(_check_wake(task_id, session_id, check_after_ms))
    _pending_wakes.add(wake)
    wake.add_done_callback(_pending_wakes.discard)


@tool(
    name="monitor_command",
    description=(
        "Start a shell command as a monitored background task. Unlike shell "
        "with run_in_background, the session is woken after check_after_ms "
        "(default 45s) with a prompt to inspect this task, and again when the "
        "command finishes -- so start long-running commands here instead of "
        "polling. The wake text contains no output; read it with "
        "background_task_output or monitor_events."
    ),
    parameters={
        "type": "object",
        "properties": {
            "command": {"type": "string"},
            "description": {"type": "string", "default": ""},
            "check_after_ms": {"type": "integer", "minimum": 0, "default": 45000},
            "max_duration_ms": {"type": "integer", "minimum": 1},
        },
        "required": ["command"],
    },
)
async def monitor_command(
    command: str,
    description: str = "",
    check_after_ms: int = 45000,
    max_duration_ms: int | None = None,
    session_id: str = "",
) -> ToolResult:
    """Start *command* as a monitored background shell task.

    Args:
        command: Shell command to run detached. Must not be empty.
        description: Human-readable label; defaults to the command prefix.
        check_after_ms: Delay before the timed check-in wake, clamped to >= 0.
        max_duration_ms: Hard runtime bound converted to the task timeout
            (seconds, clamped to <= 86400); ``None`` means unbounded.
        session_id: Owning session, injected by the tool invoker.

    Returns:
        JSON identifying the monitor task and the effective check delay.
    """
    if not command or not command.strip():
        return ToolResult(success=False, content="command must not be empty")
    check_after_ms = max(0, int(check_after_ms))
    timeout_seconds: int | None = None
    if max_duration_ms is not None:
        timeout_seconds = max(
            1, min(_MAX_TIMEOUT_SECONDS, math.ceil(max_duration_ms / 1000))
        )
    label = (description or "").strip() or command.strip()[:80]
    try:
        record = get_background_task_manager().submit(
            "shell",
            {"command": command, "monitor": True},
            session_id=session_id,
            label=label,
            timeout_seconds=timeout_seconds,
            background=True,
        )
    except Exception as exc:
        return ToolResult(success=False, content=f"Failed to start monitor: {exc}")
    _schedule_check_wake(record.task_id, session_id, check_after_ms)
    return ToolResult(
        success=True,
        content=json.dumps(
            {
                "task_id": record.task_id,
                "status": record.status,
                "kind": "monitor",
                "check_after_ms": check_after_ms,
            },
            ensure_ascii=False,
        ),
    )


@tool(
    name="monitor_events",
    description=(
        "Read a monitored task's retained output so far (non-blocking). "
        "Equivalent to background_task_output with wait=none; offset indexes "
        "the retained tail so pass the previous output length to read only "
        "the new delta."
    ),
    parameters={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "offset": {"type": "integer", "minimum": 0},
            "max_chars": {
                "type": "integer",
                "minimum": 1,
                "maximum": 160000,
                "default": 8192,
            },
        },
        "required": ["task_id"],
    },
)
async def monitor_events(
    task_id: str,
    offset: int | None = None,
    max_chars: int = 8192,
    session_id: str = "",
) -> ToolResult:
    """Return a monitor task's retained output slice without waiting."""
    return await background_task_output(
        task_id,
        wait="none",
        offset=offset,
        max_chars=max_chars,
        session_id=session_id,
    )


TOOL_COMMAND = monitor_command
TOOL_EVENTS = monitor_events
