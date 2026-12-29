import asyncio
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.search_paths import _relative_to
from nova.tools.workspace_context import get_active_workspace, resolve_path

#: Cap on rendered output lines; the match count still reports the full total.
MAX_RESULT_LINES = 100

#: Seconds a single search may scan before it stops with partial results.
_DEADLINE_SECONDS = 30.0
#: Files examined per search before it stops with partial results.
_MAX_FILES = 50_000
#: Files larger than this are skipped rather than read whole.
_MAX_FILE_BYTES = 2_000_000
#: Directory names never descended into (the search root itself excepted, so
#: naming one directly still searches it). Monkeypatchable for tests.
_SKIPPED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".next",
        "dist",
        "build",
    }
)


def _include_alternatives(include: str) -> list[str]:
    """Expand one ``{a,b}`` group in *include*; glob's ``*.{ts,tsx}`` spelling."""
    start = include.find("{")
    end = include.find("}", start + 1) if start >= 0 else -1
    if start < 0 or end < 0:
        return [include]
    prefix, suffix = include[:start], include[end + 1 :]
    return [
        alt
        for choice in include[start + 1 : end].split(",")
        for alt in _include_alternatives(f"{prefix}{choice}{suffix}")
    ]


def _matches_include(relative: PurePosixPath, include: str | None) -> bool:
    """Whether *relative* passes *include*, mirroring ``Path.rglob(include)``.

    ``rglob`` anchors the pattern at any depth, which is also how
    ``PurePosixPath.match`` reads a slash-less pattern (``*.py`` matches at any
    depth) and a rooted one (``src/*.py``). Its one divergence is a leading
    ``**/``: ``rglob("**/*.py")`` also reaches the top level, where ``match``
    requires a directory, so that prefix is stripped and retried.
    """
    if not include:
        return True
    for pattern in _include_alternatives(include):
        if relative.match(pattern):
            return True
        if pattern.startswith("**/") and relative.match(pattern[3:]):
            return True
    return False


def _iter_files(search_path: Path, include: str | None) -> Iterator[tuple[str, Path]]:
    """Yield ``(display_path, file_path)`` pairs without materialising them all."""
    if search_path.is_file():
        yield search_path.name, search_path
        return
    for dirpath, dirnames, filenames in os.walk(search_path):
        dirnames[:] = sorted(name for name in dirnames if name not in _SKIPPED_DIRS)
        for name in sorted(filenames):
            file_path = Path(dirpath) / name
            relative = PurePosixPath(_relative_to(search_path, file_path))
            if _matches_include(relative, include):
                yield _relative_to(search_path, file_path), file_path


def _search_sync(
    regex: re.Pattern[str], search_path: Path, include: str | None, span: int
) -> tuple[list[str], int, str, bool]:
    """Scan files for *regex*; runs in a thread so the event loop never blocks.

    Returns ``(match_lines, hit_count, stopped_note, timed_out)`` where the
    note is empty unless the file cap ended the scan early; ``timed_out`` is
    true when the deadline stopped the scan.
    """
    matches: list[str] = []
    hits = 0
    scanned = 0
    stopped_note = ""
    timed_out = False
    deadline = time.monotonic() + _DEADLINE_SECONDS

    for where, file_path in _iter_files(search_path, include):
        if time.monotonic() >= deadline:
            timed_out = True
            break
        if scanned >= _MAX_FILES:
            stopped_note = (
                f"\n… search stopped at {_MAX_FILES} files; narrow the path or pattern"
            )
            break
        scanned += 1
        try:
            if file_path.stat().st_size > _MAX_FILE_BYTES:
                continue
            lines = file_path.read_text().splitlines()
        except (UnicodeDecodeError, PermissionError, OSError):
            continue
        for line_no, line in enumerate(lines, 1):
            if not regex.search(line):
                continue
            hits += 1
            if span == 0:
                matches.append(f"{where}:{line_no}: {line.rstrip()}")
                continue
            first = max(1, line_no - span)
            last = min(len(lines), line_no + span)
            matches.append(f"{where}:{first}-{last}:")
            matches.extend(
                f"  {n}: {lines[n - 1].rstrip()}" for n in range(first, last + 1)
            )

    if not stopped_note and not timed_out and scanned == 0 and time.monotonic() >= deadline:
        timed_out = True
    return matches, hits, stopped_note, timed_out


@tool(
    name="grep",
    description=(
        "Fast content search using regular expressions. Searches file contents and returns file paths with line numbers for each match. "
        "Use when you need to find specific code patterns or text within files. "
        "Pass context=N to see N lines around each match, as grep -C does; without it only the matching line is returned."
    ),
    parameters={
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "The regex pattern to search for in file contents",
            },
            "path": {
                "type": "string",
                "description": (
                    "The directory to search in. Defaults to the active workspace. "
                    "Returned paths are relative to it."
                ),
            },
            "include": {
                "type": "string",
                "description": "File pattern to include (e.g., '*.py', '*.{ts,tsx}')",
            },
            "context": {
                "type": "integer",
                "description": "Lines of context to show around each match, like grep -C. 0 shows only the matching line. Defaults to 0.",
            },
        },
        "required": ["pattern"],
    },
)
async def grep(
    pattern: str, path: str | None = None, include: str | None = None, context: int = 0
) -> ToolResult:
    """Search file contents under *path* for the regex *pattern*."""
    try:
        # A relative path means the workspace, the same one answer every other
        # path-taking tool now gives; only a missing path falls back to the
        # workspace, and then to the cwd when there is none.
        search_path = (
            resolve_path(path) if path else Path(get_active_workspace() or Path.cwd())
        )
        regex = re.compile(pattern)
        span = max(0, min(int(context), 20))

        # Off the event loop: a scan over "/" must not freeze every HTTP
        # route while it walks. A path naming a file is handled inside, so
        # the tool never answers "No matches" for a question with an answer.
        matches, hits, stopped_note, timed_out = await asyncio.to_thread(
            _search_sync, regex, search_path, include, span
        )

        if timed_out:
            return ToolResult(
                success=False,
                content=(
                    f"Search timed out after {_DEADLINE_SECONDS:g} seconds. "
                    "Consider using a more specific path or pattern."
                ),
            )
        if not hits:
            return ToolResult(success=True, content="No matches found" + stopped_note)
        # The count is hits, not output lines: with context on, one match prints
        # a whole block, and "Found 6 matches" for a single hit is the number the
        # agent will quote back.
        shown = matches[:MAX_RESULT_LINES]
        truncated = (
            f"\n… output truncated; {len(matches) - len(shown)} more lines not shown."
            if len(matches) > len(shown)
            else ""
        )
        return ToolResult(
            success=True,
            content=f"Found {hits} matches:\n"
            + "\n".join(shown)
            + truncated
            + stopped_note,
        )
    except re.error as e:
        return ToolResult(success=False, content=f"Invalid regex: {e}")
    except Exception as e:
        return ToolResult(success=False, content=f"Error: {e}")


TOOL = grep
