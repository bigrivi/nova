"""format_wake_message headers for background-task completions."""

from __future__ import annotations

from nova.tasks.models import TaskRecord
from nova.tasks.wake import format_wake_message


def _record(
    *,
    kind: str = "subagent",
    status: str = "succeeded",
    label: str = "delegate:explorer",
    metadata: dict[str, object] | None = None,
    result: str = "",
    error: str | None = None,
) -> TaskRecord:
    return TaskRecord(
        task_id="t1",
        kind=kind,
        session_id="p1",
        label=label,
        status=status,  # type: ignore[arg-type]
        background=True,
        result=result,
        error=error,
        metadata=metadata if metadata is not None else {"target": "explorer"},
    )


def test_subagent_succeeded_with_task_title() -> None:
    record = _record(
        metadata={"target": "explorer", "task_title": "Check docker"},
        result="body",
    )
    assert format_wake_message(record) == (
        "[subagent:explorer status=done] Check docker\nbody"
    )


def test_subagent_failed_with_task_title() -> None:
    record = _record(
        status="failed",
        metadata={"target": "explorer", "task_title": "Check docker"},
        error="boom",
    )
    assert format_wake_message(record) == (
        "[subagent:explorer status=error] Check docker\nboom"
    )


def test_subagent_task_title_whitespace_is_collapsed() -> None:
    record = _record(
        metadata={
            "target": "explorer",
            "task_title": "  Check\n  docker\t builds  ",
        },
        result="body",
    )
    assert format_wake_message(record) == (
        "[subagent:explorer status=done] Check docker builds\nbody"
    )


def test_subagent_missing_task_title_uses_legacy_header() -> None:
    record = _record(result="body")
    assert format_wake_message(record) == "[subagent:explorer status=done]\nbody"


def test_subagent_blank_task_title_uses_legacy_header() -> None:
    record = _record(
        metadata={"target": "explorer", "task_title": "  \n\t "},
        result="body",
    )
    assert format_wake_message(record) == "[subagent:explorer status=done]\nbody"


def test_non_subagent_kinds_unchanged() -> None:
    shell = _record(
        kind="shell",
        label="ls",
        metadata={"task_title": "ignored"},
        result="files",
    )
    assert format_wake_message(shell) == "[background ls status=succeeded]\nfiles"

    monitor = _record(
        kind="shell",
        label="watch",
        metadata={"monitor": True, "task_title": "ignored"},
        result="event",
    )
    assert format_wake_message(monitor) == (
        "[monitor task_id=t1 label=watch status=succeeded]\nevent"
    )
