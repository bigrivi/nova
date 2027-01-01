"""Shared background-task completion wake helpers."""

from __future__ import annotations

from nova.tasks.models import TERMINAL_STATUSES, TaskRecord


def should_wake_parent(record: TaskRecord) -> bool:
    """Whether a finished background task should cause a parent-session wake."""
    if not record.background or record.status not in TERMINAL_STATUSES:
        return False
    if not record.session_id:
        return False
    # A scheduled turn already ran inside its session via start_headless_turn;
    # waking it again would inject a second, redundant turn narrating itself.
    return record.kind != "scheduled_run"


def format_wake_message(record: TaskRecord) -> str:
    """Format the injected wake message for a completed background task.

    Sub-agent wakes append the task title after the legacy
    ``[subagent:<target> status=...]`` header when one is stored, so
    concurrent reports from the same target stay distinguishable.
    """
    done = record.status == "succeeded"
    body = (
        (record.output_tail or record.result or "").strip()
        if done
        else (record.error or "")
    )
    if record.kind == "subagent":
        target = record.metadata.get("target", "?")
        header = f"[subagent:{target} status={'done' if done else 'error'}]"
        title_value = record.metadata.get("task_title")
        if isinstance(title_value, str):
            title = " ".join(title_value.split())
            if title:
                header = f"{header} {title}"
        return f"{header}\n{body}"
    exit_note = f" exit={record.exit_code}" if record.exit_code is not None else ""
    if record.metadata.get("monitor"):
        return (
            f"[monitor task_id={record.task_id} label={record.label} "
            f"status={record.status}{exit_note}]\n{body}"
        )
    return f"[background {record.label} status={record.status}{exit_note}]\n{body}"
