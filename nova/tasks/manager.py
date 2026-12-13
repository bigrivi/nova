"""Nova process-wide task manager over novakit's portable runtime."""

from __future__ import annotations

from novakit.tasks.manager import (
    DEFAULT_FOREGROUND_WAIT_SECONDS,
    DEFAULT_MAX_CONCURRENT,
    DEFAULT_MAX_FOREGROUND_CONCURRENT,
    DEFAULT_MAX_OUTPUT_CHARS,
    DEFAULT_MAX_PER_SESSION,
    DEFAULT_MAX_RETAINED_TASKS,
    DEFAULT_RETENTION_SECONDS,
    BackgroundTaskManager,
    TaskLimitError,
    resolve_foreground_wait,
)
from novakit.tasks.models import (
    TERMINAL_STATUSES,
    TaskExecutionContext,
    TaskExecutionResult,
    TaskExecutor,
    TaskRecord,
    TaskStatus,
)

_manager: BackgroundTaskManager | None = None


def get_background_task_manager() -> BackgroundTaskManager:
    """Return the process-wide manager with Nova's built-in executors."""
    global _manager
    if _manager is None:
        from nova.tasks.executors import BUILTIN_EXECUTORS

        manager = BackgroundTaskManager()
        for executor in BUILTIN_EXECUTORS:
            manager.register_executor(executor)
        _manager = manager
    return _manager


def has_running(session_id: str) -> bool:
    """Whether *session_id* still owns a non-terminal background task.

    The goal loop consults this before judging or continuing: a task that is
    still running may produce the evidence the next round needs, and its
    completion wakes the session on its own.
    """
    from novakit.tasks.models import TERMINAL_STATUSES

    manager = get_background_task_manager()
    try:
        tasks = manager.list_for_session(session_id)
    except Exception:
        return False
    return any(task.status not in TERMINAL_STATUSES for task in tasks)


async def shutdown_background_task_manager() -> None:
    """Stop active work managed by the process-wide runtime."""
    global _manager
    manager = _manager
    if manager is None:
        return
    await manager.shutdown()
    if _manager is manager:
        _manager = None


__all__ = [
    "DEFAULT_FOREGROUND_WAIT_SECONDS",
    "DEFAULT_MAX_CONCURRENT",
    "DEFAULT_MAX_FOREGROUND_CONCURRENT",
    "DEFAULT_MAX_OUTPUT_CHARS",
    "DEFAULT_MAX_PER_SESSION",
    "DEFAULT_MAX_RETAINED_TASKS",
    "DEFAULT_RETENTION_SECONDS",
    "TERMINAL_STATUSES",
    "BackgroundTaskManager",
    "TaskExecutionContext",
    "TaskExecutionResult",
    "TaskExecutor",
    "TaskLimitError",
    "TaskRecord",
    "TaskStatus",
    "get_background_task_manager",
    "has_running",
    "resolve_foreground_wait",
    "shutdown_background_task_manager",
]
