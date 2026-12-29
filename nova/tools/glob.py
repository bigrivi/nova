import asyncio
import time
from pathlib import Path

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.search_paths import _relative_to
from nova.tools.workspace_context import get_active_workspace, resolve_path

#: Cap on returned paths. A ``**/*`` over a home directory can match tens of
#: thousands of files, and one tool result then dominates the model context
#: (measured: 19,750 paths ≈ 1.48MB in a single message).
MAX_RESULT_FILES = 1000

#: Matches collected per scan before it stops with partial results.
_MAX_SCANNED = 20_000
#: Seconds a single scan may run before it stops with partial results.
_DEADLINE_SECONDS = 30.0


def _glob_sync(search_path: Path, pattern: str) -> tuple[list[Path], str, bool]:
    """Collect *pattern* matches under *search_path*, newest first.

    Runs in a thread so the event loop never blocks. Stops at
    ``_MAX_SCANNED`` matches (reported in the returned note) or at
    ``_DEADLINE_SECONDS`` (``timed_out`` true).
    """
    collected: list[Path] = []
    stopped_note = ""
    timed_out = False
    deadline = time.monotonic() + _DEADLINE_SECONDS
    for candidate in search_path.glob(pattern):
        if time.monotonic() >= deadline:
            timed_out = True
            break
        if len(collected) >= _MAX_SCANNED:
            stopped_note = (
                f"\n… search stopped at {_MAX_SCANNED} files; "
                "narrow the pattern or path."
            )
            break
        collected.append(candidate)

    if not stopped_note and not timed_out and not collected and time.monotonic() >= deadline:
        timed_out = True
    # A match that vanished between globbing and stating (or a broken link)
    # skips out instead of failing the whole scan.
    stamped: list[tuple[float, Path]] = []
    for candidate in collected:
        try:
            stamped.append((candidate.stat().st_mtime, candidate))
        except OSError:
            continue
    stamped.sort(key=lambda item: item[0], reverse=True)
    return [candidate for _, candidate in stamped], stopped_note, timed_out


@tool(
    name="glob",
    description=(
        "Fast file pattern matching. Use to find files by name patterns (e.g., '**/*.py', 'src/**/*.ts'). "
        "Returns matching file paths, relative to the directory that was searched, sorted by modification time. "
        "Pass those paths back to read, edit or grep as they are given."
    ),
    parameters={
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "The glob pattern to match files against",
            },
            "path": {
                "type": "string",
                "description": (
                    "The directory to search in. Defaults to the active workspace. "
                    "Returned paths are relative to it."
                ),
            },
        },
        "required": ["pattern"],
    },
)
async def glob(pattern: str, path: str | None = None) -> ToolResult:
    """Return files under *path* matching the glob *pattern*, newest first."""
    try:
        # Same one answer to "what is a relative path" as every other
        # path-taking tool: the workspace.
        search_path = (
            resolve_path(path) if path else Path(get_active_workspace() or Path.cwd())
        )
        # Off the event loop: an unbounded ``**/*`` over a home directory
        # must not freeze every HTTP route while it walks.
        matches, stopped_note, timed_out = await asyncio.to_thread(
            _glob_sync, search_path, pattern
        )
        if timed_out:
            return ToolResult(
                success=False,
                content=(
                    f"Search timed out after {_DEADLINE_SECONDS:g} seconds. "
                    "Consider using a more specific path or pattern."
                ),
            )
        paths = [_relative_to(search_path, p) for p in matches]
        if not paths:
            return ToolResult(success=True, content="No files found" + stopped_note)

        if len(paths) > MAX_RESULT_FILES:
            omitted = len(paths) - MAX_RESULT_FILES
            content = (
                f"Found {len(paths)} files (showing the first "
                f"{MAX_RESULT_FILES}, most recently modified):\n"
                + "\n".join(paths[:MAX_RESULT_FILES])
                + f"\n… {omitted} more files not shown; narrow the pattern or path."
                + stopped_note
            )
        else:
            content = f"Found {len(paths)} files:\n" + "\n".join(paths) + stopped_note
        return ToolResult(success=True, content=content)
    except Exception as e:
        return ToolResult(success=False, content=f"Error: {e}")


TOOL = glob
