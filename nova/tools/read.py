"""
Read tool - file reader.

Plain-text files are read verbatim. Structured documents (.ipynb, .pdf,
.docx, .xlsx/.xlsm, .pptx) are extracted to text lines (see
``nova.tools.read_extract``) and then go through the same offset/limit
windowing; known binary suffixes get a one-line placeholder instead of
their bytes. .odt/.ods/.odp/.epub/.rtf are not parsed in v1 and fall in
the binary bucket.
"""

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.file_ledger import record_read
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

    if not p.exists():
        return ToolResult(success=False, content=f"File not found: {filePath}")

    if p.is_dir():
        return ToolResult(success=False, content=f"Path is a directory: {filePath}")

    suffix = p.suffix.lower()
    complete = (offset is None or offset == 1) and limit is None

    if suffix in BINARY_SUFFIXES:
        size = p.stat().st_size
        return ToolResult(success=True, content=binary_line(suffix, size) + "\n")

    if suffix in STRUCTURED_SUFFIXES:
        size = p.stat().st_size
        if size > MAX_FORMAT_BYTES:
            return ToolResult(
                success=False,
                content=(
                    f"File too large to extract ({size} bytes; "
                    f"limit {MAX_FORMAT_BYTES} bytes): {filePath}"
                ),
            )
        try:
            data = p.read_bytes()
            lines = extract_lines(p, data)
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
        try:
            data = p.read_bytes()
            record_read(p, data, complete=complete)
            lines = data.decode("utf-8", errors="replace").splitlines()
        except Exception as e:
            return ToolResult(success=False, content=f"Error reading file: {e}")
        start, chunk = _window(lines, offset, limit, cap=False)

    if not chunk:
        return ToolResult(success=True, content="(empty file)")

    content = "".join(f"{start + i + 1:6}\t{line}\n" for i, line in enumerate(chunk))
    return ToolResult(success=True, content=content)


TOOL = read
