"""``enter_worktree`` / ``exit_worktree``: move this session into a managed
git worktree and back.

The baseline (original workspace, worktree path/branch, HEAD at entry) is
kept in an in-memory dict keyed by session id: ``sessions.metadata`` has no
dedicated update method, and adding persistence is out of scope for v1 --
the accepted limitation is that after a server restart a session entered
into a worktree has no record, so ``exit_worktree`` refuses and the user
restores the workspace manually. Entering/exiting rewrites the session's
``workspace_dir`` through the data source, so later turns run tools rooted
at the worktree.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import string
from pathlib import Path
from typing import Any

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.settings import WorktreeSettings, get_settings
from nova.tools.workspace_context import get_active_workspace, set_active_workspace
from nova.worktree import (
    WorktreeError,
    prepare_worktree,
    remove_managed_worktree,
    repo_root_of,
)

# session_id -> {original_workspace, name, path, branch, head_sha, repo_root}
_BASELINES: dict[str, dict[str, Any]] = {}

_ALPHABET = string.ascii_lowercase + string.digits


def _friendly_name() -> str:
    return "wt-" + "".join(secrets.choice(_ALPHABET) for _ in range(4))


def _worktree_settings() -> WorktreeSettings:
    return get_settings().worktree


async def _data_source() -> Any:
    from nova.db import get_default_data_source

    return await get_default_data_source()


async def _current_workspace(session_id: str) -> str:
    """The session's workspace: DB row, then this turn's context, then cwd."""
    if session_id:
        try:
            data_source = await _data_source()
            row = await data_source.get_session(session_id)
        except Exception:
            row = None
        if row and row.get("workspace_dir"):
            return str(row["workspace_dir"])
    return get_active_workspace() or str(Path.cwd())


async def _set_session_workspace(session_id: str, path: str | None) -> bool:
    if not session_id:
        return False
    try:
        data_source = await _data_source()
        return bool(await data_source.set_session_workspace(session_id, path))
    except Exception:
        return False


def _head_sha(path: Path) -> str:
    from nova.worktree import _run_git

    try:
        return _run_git(path, "rev-parse", "HEAD").stdout.strip()
    except WorktreeError:
        return ""


@tool(
    name="enter_worktree",
    description=(
        "Create (or reuse) a Nova-managed git worktree for this repository "
        "and move this session's workspace into it, so later file/shell "
        "tools run there. Name may contain '/' as a namespace. Without a "
        "name a friendly wt-XXXX name is generated. Exit first before "
        "entering another worktree."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "default": ""},
        },
    },
)
async def enter_worktree(name: str = "", session_id: str = "") -> ToolResult:
    """Enter a managed worktree rooted at the session's git repository.

    Args:
        name: Worktree name; empty generates ``wt-<rand4>``.
        session_id: Current session, injected by the tool invoker.

    Returns:
        JSON with ``name``, ``path``, ``branch``, ``created`` on success.
    """
    if session_id and session_id in _BASELINES:
        return ToolResult(
            success=False,
            content=(
                "This session is already in a worktree "
                f"({_BASELINES[session_id].get('path')}); call exit_worktree first."
            ),
        )
    original = await _current_workspace(session_id)
    wanted = name.strip() or _friendly_name()
    settings = _worktree_settings()
    try:
        root = await asyncio.to_thread(repo_root_of, Path(original))
        info = await asyncio.to_thread(prepare_worktree, root, wanted, settings)
    except WorktreeError as exc:
        return ToolResult(success=False, content=str(exc))

    baseline = {
        "original_workspace": original,
        "name": wanted,
        "path": str(info.path),
        "branch": info.branch,
        "repo_root": str(root),
        "head_sha": await asyncio.to_thread(_head_sha, info.path),
    }
    if session_id:
        _BASELINES[session_id] = baseline
        await _set_session_workspace(session_id, str(info.path))
    set_active_workspace(str(info.path))
    return ToolResult(
        success=True,
        content=json.dumps(
            {
                "name": wanted,
                "path": str(info.path),
                "branch": info.branch,
                "created": info.created,
                "base_ref_used": info.base_ref_used,
            },
            ensure_ascii=False,
        ),
    )


@tool(
    name="exit_worktree",
    description=(
        "Leave the managed worktree this session entered. action='keep' "
        "(default) restores the original workspace and keeps the worktree "
        "and branch. action='remove' deletes worktree and branch, but "
        "refuses when there are uncommitted changes or new commits "
        "(unless discard_changes=true forces it)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "default": "keep", "enum": ["keep", "remove"]},
            "discard_changes": {"type": "boolean", "default": False},
        },
    },
)
async def exit_worktree(
    action: str = "keep",
    discard_changes: bool = False,
    session_id: str = "",
) -> ToolResult:
    """Exit the worktree recorded for this session.

    Args:
        action: ``keep`` or ``remove``.
        discard_changes: Force removal despite dirty/new-commit state.
        session_id: Current session, injected by the tool invoker.

    Returns:
        Success JSON, or a refusal naming why nothing was removed.
    """
    if action not in ("keep", "remove"):
        return ToolResult(
            success=False, content=f"unknown action {action!r} (keep|remove)"
        )
    baseline = _BASELINES.get(session_id) if session_id else None
    if baseline is None:
        return ToolResult(
            success=False,
            content=(
                "No worktree baseline recorded for this session; nothing to "
                "exit. If the session workspace points at a worktree, restore "
                "it manually."
            ),
        )

    if action == "remove":
        try:
            await asyncio.to_thread(
                remove_managed_worktree,
                Path(baseline["repo_root"]),
                baseline["name"],
                discard=bool(discard_changes),
                expected_baseline_sha=baseline.get("head_sha") or None,
            )
        except WorktreeError as exc:
            return ToolResult(success=False, content=str(exc))

    original = baseline["original_workspace"]
    if session_id:
        await _set_session_workspace(session_id, original)
        _BASELINES.pop(session_id, None)
    set_active_workspace(original)
    return ToolResult(
        success=True,
        content=json.dumps(
            {
                "action": action,
                "workspace_dir": original,
                "path": baseline["path"],
                "branch": baseline["branch"],
                "removed": action == "remove",
            },
            ensure_ascii=False,
        ),
    )


TOOL = enter_worktree
__all__ = ["TOOL", "enter_worktree", "exit_worktree"]
