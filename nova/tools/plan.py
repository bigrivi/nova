"""Explicit execution plan shared by a primary agent and its sub-agents.

``plan_write`` drafts the whole plan (primary agent only); ``plan_read`` shows
it from any session in the tree; ``plan_update`` ticks one step off. The plan
is stored per root session, so children walk their ``parent_id`` chain to find
it. The primary agent schedules work itself; there is no automatic DAG engine.
"""

from __future__ import annotations

import logging
from typing import Any

from novakit.llm import ToolResult
from novakit.tools.registry import tool

log = logging.getLogger(__name__)

_PLAN_STATUSES = ("pending", "in_progress", "done", "cancelled", "blocked")

_STATUS_GLYPHS = {
    "pending": "[ ]",
    "in_progress": "[•]",
    "done": "[✓]",
    "cancelled": "[-]",
    "blocked": "[!]",
}


async def _resolve_root_session_id() -> str | None:
    """Walk the ``parent_id`` chain to the root session id.

    Reads rows straight from the data source so the current session is left
    untouched (``SessionManager.load_session`` would replace it as a side
    effect). A broken link or a cycle stops the walk at the last id seen.
    """
    from nova.db import get_default_data_source
    from nova.session.manager import get_session_manager

    current = get_session_manager().get_current_session()
    if current is None:
        return None
    root_id = current.id
    seen = {root_id}
    parent_id = current.parent_id
    data_source = await get_default_data_source()
    while parent_id and parent_id not in seen:
        seen.add(parent_id)
        row = await data_source.get_session(parent_id)
        if row is None:
            break
        root_id = row["id"]
        parent_id = row.get("parent_id")
    return root_id


async def _publish_plan(root_id: str, data_source: Any) -> None:
    """Push the stored plan for *root_id* to clients, never failing the tool.

    Args:
        root_id: Root session owning the plan.
        data_source: Source used to fetch the stored plan.

    Returns:
        None. A missing chat service is a no-op; any failure is logged.
    """
    try:
        from nova.server.service_ref import get_chat_service

        service = get_chat_service()
        if service is None:
            return
        notify = getattr(service, "notify_plan_changed", None)
        if not callable(notify):
            return
        plan = await data_source.get_plan(root_id)
        notify(root_id, plan)
    except Exception:
        log.warning("Failed to publish plan for %s", root_id, exc_info=True)


def _validate_steps(steps: list[dict[str, Any]]) -> str | None:
    """Check ids, statuses, dep references and acyclicity; error or None."""
    if not steps:
        return "steps must be a non-empty list."
    ids: list[str] = []
    for index, step in enumerate(steps, 1):
        step_id = step.get("id", "")
        step_id = step_id.strip() if isinstance(step_id, str) else ""
        if not step_id:
            return f"step {index} has an empty id."
        ids.append(step_id)
    duplicates = {step_id for step_id in ids if ids.count(step_id) > 1}
    if duplicates:
        return f"duplicate step id(s): {', '.join(sorted(duplicates))}."
    known = set(ids)
    for step_id in ids:
        step = next(s for s in steps if s.get("id") == step_id)
        status = step.get("status", "pending")
        if status not in _PLAN_STATUSES:
            return f"step '{step_id}' has unknown status {status!r}."
        deps = step.get("deps") or []
        if not isinstance(deps, list):
            return f"step '{step_id}' deps must be a list."
        for dep in deps:
            if dep not in known:
                return f"step '{step_id}' depends on unknown step {dep!r}."
    cycle = _find_cycle(ids, steps)
    if cycle is not None:
        return f"steps contain a dependency cycle: {' -> '.join(cycle)}."
    return None


def _find_cycle(ids: list[str], steps: list[dict[str, Any]]) -> list[str] | None:
    """Return one dependency cycle, or None when the graph is acyclic."""
    by_id = {step.get("id"): step for step in steps}
    deps_of = {step_id: list(by_id[step_id].get("deps") or []) for step_id in ids}
    visiting: set[str] = set()
    visited: set[str] = set()
    trail: list[str] = []

    def visit(node: str) -> list[str] | None:
        if node in visited:
            return None
        if node in visiting:
            return [*trail[trail.index(node) :], node]
        visiting.add(node)
        trail.append(node)
        for dep in deps_of.get(node, []):
            found = visit(dep)
            if found is not None:
                return found
        trail.pop()
        visiting.discard(node)
        visited.add(node)
        return None

    for step_id in ids:
        found = visit(step_id)
        if found is not None:
            return found
    return None


def _normalize_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill defaults so every stored step carries the full shape.

    ``status``/``owner``/``note`` keep key-absence: a replanned step without
    them preserves the stored progress (``save_plan`` merges by id).
    """
    normalized = []
    for step in steps:
        entry = {
            "id": step.get("id", ""),
            "content": step.get("content", ""),
            "deps": list(step.get("deps") or []),
            "write_scope": list(step.get("write_scope") or []),
            "verify": step.get("verify"),
        }
        for key in ("status", "owner", "note"):
            if step.get(key) is not None:
                entry[key] = step[key]
        normalized.append(entry)
    return normalized


def _render_step_detail(step: dict[str, Any]) -> str:
    """Render the optional fields of one step as a compact suffix."""
    extras = []
    if step.get("deps"):
        extras.append(f"deps: {', '.join(step['deps'])}")
    if step.get("owner"):
        extras.append(f"owner: {step['owner']}")
    if step.get("write_scope"):
        extras.append(f"scope: {', '.join(step['write_scope'])}")
    if step.get("verify"):
        extras.append(f"verify: {step['verify']}")
    if step.get("note"):
        extras.append(f"note: {step['note']}")
    return f" ({'; '.join(extras)})" if extras else ""


def _render_plan(goal: str, steps: list[dict[str, Any]]) -> str:
    """Render a plan as Markdown with one line per step."""
    lines = [f"## Plan: {goal}", ""]
    for step in steps:
        glyph = _STATUS_GLYPHS.get(step.get("status", "pending"), "[?]")
        lines.append(
            f"- {glyph} {step.get('id', '')} {step.get('content', '')}".rstrip()
            + _render_step_detail(step)
        )
    return "\n".join(lines)


@tool(
    name="plan_write",
    concurrent_safe=False,
    description=(
        "Draft the explicit execution plan for this task. PRIMARY AGENT ONLY: "
        "sub-agents cannot replace the plan, they only tick steps off with "
        "plan_update. Takes the goal and the FULL list of steps (each with "
        "id, content, optional status/deps/owner/write_scope/verify/note); "
        "this replaces any previous plan. Step deps must name existing steps "
        "and must not form a cycle."
    ),
    parameters={
        "type": "object",
        "properties": {
            "goal": {
                "type": "string",
                "description": "The goal this plan works toward",
            },
            "steps": {
                "type": "array",
                "description": "The full list of plan steps",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "content": {"type": "string"},
                        "status": {"type": "string"},
                        "deps": {"type": "array", "items": {"type": "string"}},
                        "owner": {"type": "string"},
                        "write_scope": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "verify": {"type": "string"},
                        "note": {"type": "string"},
                    },
                    "required": ["id", "content"],
                },
            },
        },
        "required": ["goal", "steps"],
    },
)
async def plan_write(goal: str, steps: list[dict]) -> ToolResult:
    """Merge the step list into the root session's plan after validation.

    Same-id steps keep their stored progress unless the new step sets
    status/owner/note explicitly; missing ids are removed.

    Args:
        goal: The goal this plan works toward.
        steps: The full step list; each step needs id/content and may carry
            status/deps/owner/write_scope/verify/note.

    Returns:
        The rendered plan, or a refusal when called without a session, from
        a child session, or with an invalid step graph.
    """
    try:
        from nova.db import get_default_data_source
        from nova.session.manager import get_session_manager

        current = get_session_manager().get_current_session()
        if current is None:
            return ToolResult(
                success=False, content="Cannot write a plan without an active session."
            )
        if current.parent_id:
            return ToolResult(
                success=False,
                content="plan_write is a primary-agent tool; "
                "children only update steps",
            )
        typed_steps: list[dict[str, Any]] = list(steps)
        error = _validate_steps(typed_steps)
        if error is not None:
            return ToolResult(success=False, content=error)
        normalized = _normalize_steps(typed_steps)
        data_source = await get_default_data_source()
        await data_source.save_plan(current.id, goal.strip(), normalized)
        await _publish_plan(current.id, data_source)
        return ToolResult(success=True, content=_render_plan(goal.strip(), normalized))
    except Exception as e:
        log.error("Failed to write plan: %s", e)
        return ToolResult(success=False, content=f"Failed to write plan: {e!s}")


@tool(
    name="plan_read",
    description=(
        "Show the explicit execution plan for this task. Works from any "
        "session: a sub-agent reads the plan of its root session."
    ),
    parameters={"type": "object", "properties": {}},
)
async def plan_read() -> ToolResult:
    """Render the root session's plan, or ``(no plan)`` when none exists.

    Returns:
        The plan as Markdown, or a failure without an active session.
    """
    try:
        from nova.db import get_default_data_source

        root_id = await _resolve_root_session_id()
        if root_id is None:
            return ToolResult(
                success=False, content="Cannot read a plan without an active session."
            )
        data_source = await get_default_data_source()
        plan = await data_source.get_plan(root_id)
        if not plan.get("steps"):
            return ToolResult(success=True, content="(no plan)")
        return ToolResult(
            success=True, content=_render_plan(plan.get("goal", ""), plan["steps"])
        )
    except Exception as e:
        log.error("Failed to read plan: %s", e)
        return ToolResult(success=False, content=f"Failed to read plan: {e!s}")


@tool(
    name="plan_update",
    concurrent_safe=False,
    description=(
        "Tick one plan step to a new status, with an optional note. Works "
        "from any session: a sub-agent updates the plan of its root session."
    ),
    parameters={
        "type": "object",
        "properties": {
            "step_id": {
                "type": "string",
                "description": "The id of the step to update",
            },
            "status": {
                "type": "string",
                "description": "The new status",
                "enum": list(_PLAN_STATUSES),
            },
            "note": {"type": "string", "description": "Optional note on the step"},
        },
        "required": ["step_id", "status"],
    },
)
async def plan_update(step_id: str, status: str, note: str = "") -> ToolResult:
    """Move one step to *status*; an empty *note* leaves the note unchanged.

    Args:
        step_id: The id of the step to update.
        status: The new status (pending/in_progress/done/cancelled/blocked).
        note: Optional note on the step.

    Returns:
        A one-line confirmation, or a failure for a bad status, a missing
        session, or an unknown step.
    """
    try:
        from nova.db import get_default_data_source

        if status not in _PLAN_STATUSES:
            return ToolResult(
                success=False,
                content=f"Unknown status {status!r}; use one of "
                f"{', '.join(_PLAN_STATUSES)}.",
            )
        root_id = await _resolve_root_session_id()
        if root_id is None:
            return ToolResult(
                success=False,
                content="Cannot update a plan without an active session.",
            )
        data_source = await get_default_data_source()
        updated = await data_source.update_plan_step(
            root_id, step_id, status=status, note=note if note else None
        )
        if not updated:
            return ToolResult(success=False, content=f"Unknown plan step {step_id!r}.")
        await _publish_plan(root_id, data_source)
        return ToolResult(success=True, content=f"{step_id} -> {status}")
    except Exception as e:
        log.error("Failed to update plan step '%s': %s", step_id, e)
        return ToolResult(success=False, content=f"Failed to update plan: {e!s}")
