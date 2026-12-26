"""Sub-agent permission posture.

A posture is the domain-neutral safety envelope a user picks when creating a
sub-agent. It maps to a tool allowlist the runtime enforces at registration and
dispatch. Nova is a general-purpose agent, so there are no built-in role
identities here -- only the posture (what a sub-agent is *allowed* to touch);
the sub-agent's behaviour comes from its own user-authored instructions.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nova.agent.catalog import AgentDefinition

READ_ONLY = "read_only"
FULL = "full"
POSTURES: frozenset[str] = frozenset({READ_ONLY, FULL})
DEFAULT_POSTURE = FULL

READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "read",
        "glob",
        "grep",
        "web_search",
        "web_fetch",
        "read_image",
        "describe_image",
        "todo_write",
        "report_to_parent",
        "search_memory",
        "list_memories",
        "list_skills",
        "load_skill",
        "plan_read",
        "plan_update",
    }
)


def normalize_posture(posture: str | None) -> str:
    value = (posture or "").strip().lower()
    return value if value in POSTURES else DEFAULT_POSTURE


def allowed_tools_for(posture: str | None) -> frozenset[str] | None:
    """Return the tool allowlist for *posture*; ``None`` means no restriction."""
    return READ_ONLY_TOOLS if normalize_posture(posture) == READ_ONLY else None


def resolve_allowed_tools(
    record: dict[str, Any] | AgentDefinition | tuple[Any, Any] | None,
) -> frozenset[str] | None:
    """Return the agent's explicit tool allowlist, falling back to its posture.

    An explicit tool list, when present and non-empty, is authoritative, so an
    agent can be given a precise set rather than one of the two posture
    presets. An absent or empty list falls back to :func:`allowed_tools_for`.

    Args:
        record: An agent definition, a legacy record dict, a
            ``(tools, posture)`` pair, or ``None`` for the default agent.

    Returns:
        The allowed tool names, or ``None`` when every tool is allowed.
    """
    if isinstance(record, tuple):
        raw, posture = record
    elif hasattr(record, "tools"):
        raw, posture = record.tools, record.posture  # type: ignore[union-attr]
    else:
        mapping: dict[str, Any] = record or {}
        raw, posture = mapping.get("tools"), mapping.get("posture")
    if raw:
        try:
            names = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            names = None
        if isinstance(names, (list, tuple, set, frozenset)):
            cleaned = frozenset(str(name) for name in names if str(name).strip())
            if cleaned:
                return cleaned
    return allowed_tools_for(posture if isinstance(posture, str) else None)
