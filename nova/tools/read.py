"""
Read tool - file reader.

Plain-text files are read verbatim. Structured documents (.ipynb, .pdf,
.docx, .xlsx/.xlsm, .pptx) are extracted to text lines (see
``nova.tools.read_extract``) and then go through the same offset/limit
windowing; known binary suffixes get a one-line placeholder instead of
their bytes. .odt/.ods/.odp/.epub/.rtf are not parsed in v1 and fall in
the binary bucket.
"""

import asyncio
from pathlib import Path

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.client_fs import active_client_fs
from nova.tools.file_ledger import record_read
from nova.tools.file_limits import MAX_TEXT_READ_BYTES
from nova.tools.read_extract import (
    BINARY_SUFFIXES,
    MAX_EXTRACT_CHARS,
    MAX_FORMAT_BYTES,
    STRUCTURED_SUFFIXES,
    binary_line,
    extract_lines,
    missing_dep_name,
)
from nova.tools.workspace_context import resolve_path


def _file_size(path: Path) -> int:
    """Return ``path``'s size in bytes (run off-loop via ``to_thread``)."""
    return path.stat().st_size


def _read_and_extract(path: Path) -> tuple[bytes, list[str]]:
    """Read a structured document's bytes and extract its text lines."""
    data = path.read_bytes()
    return data, extract_lines(path, data)


def _window(
    lines: list[str], offset: int | None, limit: int | None, *, cap: bool
) -> tuple[int, list[str]]:
    """Slice ``lines`` by offset/limit, optionally capping total chars.

    Args:
        lines: Full line list (extracted or plain text).
        offset: 1-indexed first line, or None for the first line.
        limit: Maximum lines to return, or None for all remaining.
        cap: Apply the extracted-text character cap to the window.

    Returns:
        ``(start_index, window_lines)`` where ``start_index`` is the
        0-based index of the first window line in ``lines``.
    """
    start = (offset - 1) if offset else 0
    chunk = lines[start : start + limit] if limit else lines[start:]
    if cap and chunk:
        total = len("\n".join(lines))
        kept: list[str] = []
        used = 0
        for line in chunk:
            if used + len(line) + 1 > MAX_EXTRACT_CHARS:
                break
            kept.append(line)
            used += len(line) + 1
        if len(kept) < len(chunk):
            kept.append(
                f"... (truncated, total ~{total} chars; narrow with offset/limit)"
            )
            chunk = kept
    return start, chunk


@tool(
    name="read",
    description="Read file contents. Use to view files, code, or documents. This is a read-only operation.",
    parameters={
        "type": "object",
        "properties": {
            "filePath": {
                "type": "string",
                "description": "Path to the file to read, absolute or relative to the workspace",
            },
            "offset": {
                "type": "integer",
                "description": "The line number to start reading from (1-indexed)",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of lines to read",
            },
        },
        "required": ["filePath"],
    },
)
async def read(
    filePath: str, offset: int | None = None, limit: int | None = None
) -> ToolResult:
    p = resolve_path(filePath)
    suffix = p.suffix.lower()
    complete = (offset is None or offset == 1) and limit is None
    client_fs = active_client_fs()
    use_client = (
        client_fs is not None
        and client_fs.can_read
        and suffix not in BINARY_SUFFIXES
        and suffix not in STRUCTURED_SUFFIXES
    )

    if use_client and client_fs is not None:
        try:
            text = await client_fs.read_text_file(p)
        except FileNotFoundError:
            return ToolResult(success=False, content=f"File not found: {filePath}")
        except Exception as e:
            return ToolResult(success=False, content=f"Error reading file: {e}")
        data = text.encode("utf-8")
        if len(data) > MAX_TEXT_READ_BYTES:
            return ToolResult(
                success=False,
                content=(
                    f"File too large to read as text ({len(data)} bytes; "
                    f"limit {MAX_TEXT_READ_BYTES} bytes). "
                    f"Use grep or shell to inspect parts of it: {filePath}"
                ),
            )
        record_read(p, data, complete=complete)
        start, chunk = _window(text.splitlines(), offset, limit, cap=False)
    else:
        if not p.exists():
            return ToolResult(success=False, content=f"File not found: {filePath}")

        if p.is_dir():
            return ToolResult(success=False, content=f"Path is a directory: {filePath}")

        # stat + reads run in a thread: pulling a whole file into memory is
        # blocking I/O that must not stall the event loop.
        try:
            size = await asyncio.to_thread(_file_size, p)
        except OSError as e:
            return ToolResult(success=False, content=f"Error reading file: {e}")

        if suffix in BINARY_SUFFIXES:
            return ToolResult(success=True, content=binary_line(suffix, size) + "\n")

        if suffix in STRUCTURED_SUFFIXES:
            if size > MAX_FORMAT_BYTES:
                return ToolResult(
                    success=False,
                    content=(
                        f"File too large to extract ({size} bytes; "
                        f"limit {MAX_FORMAT_BYTES} bytes): {filePath}"
                    ),
                )
            try:
                data, lines = await asyncio.to_thread(_read_and_extract, p)
            except ImportError:
                return ToolResult(
                    success=True,
                    content=binary_line(
                        suffix,
                        size,
                        missing_dep=missing_dep_name(suffix),
                    )
                    + "\n",
                )
            except Exception as e:
                return ToolResult(success=False, content=f"Error reading file: {e}")
            record_read(p, data, complete=complete)
            start, chunk = _window(lines, offset, limit, cap=True)
        else:
            if size > MAX_TEXT_READ_BYTES:
                return ToolResult(
                    success=False,
                    content=(
                        f"File too large to read as text ({size} bytes; "
                        f"limit {MAX_TEXT_READ_BYTES} bytes). "
                        f"Use grep or shell to inspect parts of it: {filePath}"
                    ),
                )
            try:
                data = await asyncio.to_thread(p.read_bytes)
                lines = data.decode("utf-8", errors="replace").splitlines()
            except Exception as e:
                return ToolResult(success=False, content=f"Error reading file: {e}")
            record_read(p, data, complete=complete)
            start, chunk = _window(lines, offset, limit, cap=False)

    if not chunk:
        return ToolResult(success=True, content="(empty file)")

    content = "".join(f"{start + i + 1:6}\t{line}\n" for i, line in enumerate(chunk))
    return ToolResult(success=True, content=content)


TOOL = read
