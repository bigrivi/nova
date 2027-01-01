"""Workspace file listing for the composer's ``@file`` picker."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from nova.server.schemas import WorkspaceFilesResponse
from nova.tools.glob import _glob_sync
from nova.tools.grep import _SKIPPED_DIRS
from nova.tools.search_paths import _relative_to

log = logging.getLogger(__name__)

router = APIRouter()

#: Glob metacharacters escaped by wrapping in a character class (``[`` ->
#: ``[[]``). ``!`` is deliberately absent: outside a class it is literal in
#: pathlib globs, and ``[!]`` would be a negated (empty) class.
_GLOB_SPECIALS = frozenset("*?[]{}\\")


def _escape_glob(text: str) -> str:
    """Escape glob metacharacters in *text* so they match literally."""
    return "".join(f"[{char}]" if char in _GLOB_SPECIALS else char for char in text)


def _files_patterns(query: str) -> list[str]:
    """Glob patterns listing files whose path contains *query*.

    Args:
        query: Raw substring typed after ``@``; may carry directory
            separators when the user types a partial path.

    Returns:
        ``["**/*"]`` for a blank query, ``**/<query>*`` when *query*
        contains ``/`` (a partial path such as ``src/comp``) plus
        ``**/<query>*/**/*`` so files *under* a directory matching the
        partial final segment are included too, otherwise
        ``["**/*<query>*"]``. Metacharacters in *query* are escaped.
    """
    needle = query.strip().lstrip("/")
    if not needle:
        return ["**/*"]
    escaped = _escape_glob(needle)
    if "/" in needle:
        return [f"**/{escaped}*", f"**/{escaped}*/**/*"]
    return [f"**/*{escaped}*"]


def _is_skipped(root: Path, candidate: Path) -> bool:
    """Whether any directory segment of *candidate* is a skipped dir name."""
    try:
        relative = candidate.relative_to(root)
    except ValueError:
        return False
    return any(part in _SKIPPED_DIRS for part in relative.parts[:-1])


@router.get("/api/workspace/files", response_model=WorkspaceFilesResponse)
async def workspace_files(
    workspace_dir: str | None = None,
    q: str = "",
    limit: int = Query(default=50, ge=1, le=200),
) -> WorkspaceFilesResponse:
    """List workspace files matching *q*, newest first, paths relative.

    Reuses the glob tool's threaded scan (caps and deadline included),
    drops directories, and drops anything under a skipped directory
    (``node_modules``, ``.git``, venvs, build output, …).

    Args:
        workspace_dir: Directory to list; required.
        q: Substring (or partial path) to filter file paths by.
        limit: Maximum number of paths returned (1-200).

    Returns:
        Relative file paths only, at most *limit* of them.

    Raises:
        HTTPException: 400 when *workspace_dir* is missing or not a
            directory; 422 (FastAPI validation) when *limit* is outside
            1-200.
    """
    if not workspace_dir or not workspace_dir.strip():
        raise HTTPException(status_code=400, detail="workspace_dir is required")
    root = Path(workspace_dir.strip()).expanduser()
    if not root.is_dir():
        raise HTTPException(
            status_code=400, detail=f"workspace_dir '{workspace_dir}' is not a directory"
        )
    root = root.resolve()
    try:
        matches: list[Path] = []
        for pattern in _files_patterns(q):
            found, _note, _timed_out = await asyncio.to_thread(
                _glob_sync, root, pattern
            )
            matches.extend(found)
    except Exception:
        log.exception("workspace files scan failed for %s", root)
        return WorkspaceFilesResponse(items=[])
    items: list[str] = []
    seen: set[str] = set()
    for candidate in matches:
        if _is_skipped(root, candidate) or not candidate.is_file():
            continue
        relative = _relative_to(root, candidate)
        if relative in seen:
            continue
        seen.add(relative)
        items.append(relative)
        if len(items) >= limit:
            break
    return WorkspaceFilesResponse(items=items)
