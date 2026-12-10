"""Orchestration executor: run several child agents in parallel as one task."""

from __future__ import annotations

import asyncio
import os
import posixpath
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath

from nova.tasks.executors.subagent import run_child_agent
from nova.tasks.models import (
    TaskExecutionContext,
    TaskExecutionResult,
    TaskExecutor,
)


def _normalize_scope(path: object) -> str | None:
    if not isinstance(path, str):
        return None
    expanded = os.path.expanduser(path.strip())
    if not expanded:
        return None
    return posixpath.normpath(PurePosixPath(expanded).as_posix())


def find_write_conflict(lanes: Sequence[Mapping[str, object]]) -> str | None:
    """Return a human-readable write-scope overlap, or None when disjoint.

    Two lanes conflict when a normalized path in one equals, or is nested
    under, a normalized path in another.
    """
    scopes: list[tuple[str, str]] = []
    for lane in lanes:
        target = str(lane.get("target", ""))
        raw = lane.get("write_scope")
        paths: list[object] = list(raw) if isinstance(raw, list) else []
        for path in paths:
            normalized = _normalize_scope(path)
            if normalized is not None:
                scopes.append((target, normalized))
    for i in range(len(scopes)):
        for j in range(i + 1, len(scopes)):
            first_target, first = scopes[i]
            second_target, second = scopes[j]
            if (
                first == second
                or first.startswith(second + "/")
                or second.startswith(first + "/")
            ):
                overlap = first if len(first) >= len(second) else second
                return (
                    f"write scope conflict: lane '{first_target}' and lane "
                    f"'{second_target}' overlap on '{overlap}'"
                )
    return None


class OrchestrationExecutor(TaskExecutor):
    """Run several child agents concurrently and aggregate their results.

    Unlimited by design, like ``SubagentExecutor``: delegation is bounded by
    ``SPAWN_DEPTH`` rather than the shell/code_run concurrency budget. Write
    scopes are checked for overlap before anything is dispatched, so two lanes
    never edit the same tree at once.
    """

    kind = "orchestration"
    unlimited = True

    async def execute(
        self,
        arguments: Mapping[str, object],
        context: TaskExecutionContext,
    ) -> TaskExecutionResult:
        """Fan out to one child agent per lane and aggregate their results."""
        raw_lanes = arguments.get("lanes", [])
        lanes: list[Mapping[str, object]] = (
            list(raw_lanes) if isinstance(raw_lanes, list) else []
        )
        try:
            depth = int(str(arguments.get("depth", 1)))
        except ValueError:
            return TaskExecutionResult(success=False, error="invalid depth")
        workspace = arguments.get("workspace")
        workspace = str(workspace) if workspace else None
        parent_session_id = arguments.get("parent_session_id")
        parent_session_id = str(parent_session_id) if parent_session_id else None

        if not lanes:
            return TaskExecutionResult(success=False, error="no lanes")

        conflict = find_write_conflict(lanes)
        if conflict is not None:
            return TaskExecutionResult(success=False, error=conflict)

        # shortcut: one shared helper per lane keeps depth/workspace identical
        # without a per-lane loop body; gather races them, not sequences them.
        outcomes = await asyncio.gather(
            *[
                run_child_agent(
                    target=str(lane.get("target", "")),
                    task_message=str(lane.get("task_message", "")),
                    depth=depth,
                    workspace=workspace,
                    parent_session_id=parent_session_id,
                )
                for lane in lanes
            ],
            return_exceptions=True,
        )
        results: list[TaskExecutionResult] = []
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                results.append(TaskExecutionResult(success=False, error=repr(outcome)))
            else:
                result, _ = outcome
                results.append(result)

        targets = [str(lane.get("target", "")) for lane in lanes]
        lines: list[str] = []
        failed = 0
        for index, (target, result) in enumerate(zip(targets, results, strict=True)):
            status = "ok" if result.success else "failed"
            if not result.success:
                failed += 1
            lines.append(f"## Lane {index + 1}: {target} - {status}")
            if result.success:
                lines.append(result.result)
            else:
                lines.append(f"ERROR: {result.error}")
        if failed:
            return TaskExecutionResult(
                success=False,
                result="\n".join(lines),
                error=f"{failed} lane(s) failed",
            )
        return TaskExecutionResult(success=True, result="\n".join(lines))
