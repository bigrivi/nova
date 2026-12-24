"""LLM-facing scheduling tools, scoped to the current session."""

from __future__ import annotations

import json
import logging
import time
import uuid

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.db.data_source import DataSourceProtocol
from nova.scheduler.models import ScheduledJob
from nova.scheduler.schedule import next_fire_time

log = logging.getLogger(__name__)

_MAX_PROMPT_CHARS = 4000
_PREVIEW_CHARS = 80
_NO_SESSION = "cron tools require a session context (no session_id was injected)"


async def _repository() -> DataSourceProtocol:
    """Return the process-wide data source, like the schedules router."""
    from nova.db import get_default_data_source

    return await get_default_data_source()


def _fail(content: str) -> ToolResult:
    return ToolResult(success=False, content=content)


def _preview(prompt: str) -> str:
    return prompt[:_PREVIEW_CHARS]


@tool(
    name="cron_create",
    description=(
        "Create a scheduled task in the current session that runs "
        "`prompt` as a headless turn when it fires. Provide exactly one of: "
        "`cron_expr` (5-field cron expression), `interval_minutes` (positive "
        "integer, repeat every N minutes), or `delay_seconds` (positive, run "
        "once after N seconds). The task is scoped to this session only, is "
        "stored in Nova's scheduler, and is resumed by the scheduler after a "
        "restart -- Nova imposes no expiry cap on it. Use cron_list to see "
        "tasks and cron_delete to remove one; recurring loops managed by "
        "/loop are not visible or deletable here."
    ),
    parameters={
        "type": "object",
        "properties": {
            "prompt": {"type": "string"},
            "cron_expr": {"type": "string"},
            "interval_minutes": {"type": "integer", "minimum": 1},
            "delay_seconds": {"type": "number", "exclusiveMinimum": 0},
            "agent_key": {"type": "string", "default": "main"},
        },
        "required": ["prompt"],
    },
)
async def cron_create(
    prompt: str,
    cron_expr: str = "",
    interval_minutes: int | None = None,
    delay_seconds: float | None = None,
    agent_key: str = "main",
    session_id: str = "",
) -> ToolResult:
    """Create a session-scoped scheduled task.

    Args:
        prompt: Text executed as a headless turn at fire time (1..4000 chars).
        cron_expr: 5-field cron expression; mutually exclusive with the others.
        interval_minutes: Repeat interval in minutes; mutually exclusive.
        delay_seconds: One-shot delay in seconds; mutually exclusive.
        agent_key: Agent that runs the prompt; defaults to "main".
        session_id: Owning session, injected by the tool invoker.

    Returns:
        JSON with ``id``, ``kind``, ``next_run_at`` and ``prompt_preview``.
    """
    if not session_id.strip():
        return _fail(_NO_SESSION)
    if not isinstance(prompt, str) or not prompt.strip():
        return _fail("prompt must not be empty")
    prompt = prompt.strip()
    if len(prompt) > _MAX_PROMPT_CHARS:
        return _fail(f"prompt must be at most {_MAX_PROMPT_CHARS} characters")

    cron_text = cron_expr.strip() if isinstance(cron_expr, str) else ""
    choices = [
        cron_text != "",
        interval_minutes is not None,
        delay_seconds is not None,
    ]
    if sum(choices) != 1:
        return _fail(
            "provide exactly one of cron_expr, interval_minutes, or delay_seconds"
        )
    if interval_minutes is not None and (
        isinstance(interval_minutes, bool)
        or not isinstance(interval_minutes, int)
        or interval_minutes <= 0
    ):
        return _fail("interval_minutes must be a positive integer")
    if delay_seconds is not None and (
        isinstance(delay_seconds, bool)
        or not isinstance(delay_seconds, (int, float))
        or delay_seconds <= 0
    ):
        return _fail("delay_seconds must be positive")

    now_ms = int(time.time() * 1000)
    agent = agent_key.strip() if isinstance(agent_key, str) else ""
    run_at = now_ms + int(delay_seconds * 1000) if delay_seconds is not None else None
    job = ScheduledJob(
        id=uuid.uuid4().hex,
        name="agent-cron",
        prompt=prompt,
        kind="cron" if cron_text else "interval" if choices[1] else "once",
        session_id=session_id,
        cron_expr=cron_text,
        interval_minutes=interval_minutes if choices[1] else None,
        run_at=run_at,
        enabled=True,
        agent_key=agent or "main",
        created_at=now_ms,
        updated_at=now_ms,
    )
    try:
        next_run_at = next_fire_time(job, now_ms)
    except ValueError as exc:
        return _fail(f"invalid schedule: {exc}")
    if next_run_at is None:
        return _fail("scheduled time is not in the future")
    job.next_run_at = next_run_at
    try:
        stored = await (await _repository()).create_schedule(job)
    except Exception:
        log.exception("cron_create failed for session %s", session_id)
        return _fail("failed to create the scheduled task")
    return ToolResult(
        success=True,
        content=json.dumps(
            {
                "id": stored.id,
                "kind": stored.kind,
                "next_run_at": stored.next_run_at,
                "prompt_preview": _preview(stored.prompt),
            },
            ensure_ascii=False,
        ),
    )


@tool(
    name="cron_list",
    description=(
        "List the scheduled tasks (cron, interval and one-shot) owned by the "
        "current session, with their next run time. Recurring loops managed "
        "by /loop are not included here."
    ),
    parameters={"type": "object", "properties": {}},
)
async def cron_list(session_id: str = "") -> ToolResult:
    """List this session's non-loop scheduled tasks."""
    if not session_id.strip():
        return _fail(_NO_SESSION)
    try:
        jobs = await (await _repository()).list_schedules()
    except Exception:
        log.exception("cron_list failed for session %s", session_id)
        return _fail("failed to list scheduled tasks")
    items = [
        {
            "id": job.id,
            "kind": job.kind,
            "cron_expr": job.cron_expr,
            "interval_minutes": job.interval_minutes,
            "run_at": job.run_at,
            "next_run_at": job.next_run_at,
            "enabled": bool(job.enabled),
            "prompt_preview": _preview(job.prompt),
        }
        for job in jobs
        if job.session_id == session_id and job.kind != "loop"
    ]
    return ToolResult(success=True, content=json.dumps(items, ensure_ascii=False))


@tool(
    name="cron_delete",
    description=(
        "Delete one scheduled task (by the id returned from cron_create) "
        "owned by the current session. Tasks from other sessions and "
        "recurring loops managed by /loop cannot be deleted here -- loops "
        "are stopped with /loop stop -- and are reported as not found."
    ),
    parameters={
        "type": "object",
        "properties": {"schedule_id": {"type": "string"}},
        "required": ["schedule_id"],
    },
)
async def cron_delete(schedule_id: str, session_id: str = "") -> ToolResult:
    """Delete a session-owned, non-loop scheduled task by id."""
    if not session_id.strip():
        return _fail(_NO_SESSION)
    if not schedule_id or not schedule_id.strip():
        return _fail("schedule_id must not be empty")
    try:
        repository = await _repository()
        job = await repository.get_schedule(schedule_id.strip())
        if job is None or job.session_id != session_id:
            return _fail(
                f"scheduled task '{schedule_id}' not found in this session; "
                "call cron_list to see its tasks"
            )
        if job.kind == "loop":
            return _fail("this is a loop task; stop it with /loop stop instead")
        deleted = await repository.delete_schedule(job.id)
    except Exception:
        log.exception("cron_delete failed for session %s", session_id)
        return _fail("failed to delete the scheduled task")
    if not deleted:
        return _fail(f"scheduled task '{schedule_id}' not found in this session")
    return ToolResult(
        success=True,
        content=json.dumps({"id": schedule_id.strip(), "deleted": True}),
    )


TOOL_CREATE = cron_create
TOOL_LIST = cron_list
TOOL_DELETE = cron_delete
