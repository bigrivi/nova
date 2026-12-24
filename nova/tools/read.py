"""
Read tool - file reader.
"""

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.file_ledger import record_read
from nova.tools.workspace_context import resolve_path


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

    try:
        data = p.read_bytes()
        complete = (offset is None or offset == 1) and limit is None
        record_read(p, data, complete=complete)
        lines = data.decode("utf-8", errors="replace").splitlines()

        start = (offset - 1) if offset else 0
        chunk = lines[start : start + limit] if limit else lines[start:]

        if not chunk:
            return ToolResult(success=True, content="(empty file)")

        content = "".join(
            f"{start + i + 1:6}\t{line}\n" for i, line in enumerate(chunk)
        )
        return ToolResult(success=True, content=content)

    except Exception as e:
        return ToolResult(success=False, content=f"Error reading file: {e}")


TOOL = read
