"""
Write tool - write file contents.
"""

import asyncio
import codecs
import difflib

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.checkpoints import record_write
from nova.tools.client_fs import active_client_fs
from nova.tools.file_ledger import (
    atomic_write_text,
    check_overwrite,
    check_overwrite_bytes,
)
from nova.tools.file_ledger import record_write as ledger_record_write
from nova.tools.file_limits import MAX_TEXT_READ_BYTES
from nova.tools.file_locks import path_lock
from nova.tools.workspace_context import resolve_path


def truncate_diff(diff_lines: list[str], limit: int = 80) -> tuple[list[str], int]:
    """Keep whole hunks so a truncated diff is still a valid unified diff.

    Cutting inside a hunk leaves the header promising more lines than the body
    contains, and diff parsers reject it. Dropping the partial hunk instead
    keeps every shown header honest; the marker then goes after the last one.

    Args:
        diff_lines: The unified diff, one string per line (newlines kept).
        limit: Soft line budget. The first hunk is always kept so the output
            still shows what changed, even when that hunk alone exceeds it.

    Returns:
        The shown lines and how many source lines were omitted.
    """
    first_hunk = next(
        (index for index, line in enumerate(diff_lines) if line.startswith("@@")),
        len(diff_lines),
    )
    shown = list(diff_lines[:first_hunk])
    hunks: list[list[str]] = []
    index = first_hunk
    while index < len(diff_lines):
        start = index
        index += 1
        while index < len(diff_lines) and not diff_lines[index].startswith("@@"):
            index += 1
        hunks.append(diff_lines[start:index])

    used = len(shown)
    for position, hunk in enumerate(hunks):
        if position > 0 and used + len(hunk) > limit:
            break
        shown.extend(hunk)
        used += len(hunk)

    return shown, len(diff_lines) - len(shown)


@tool(
    name="write",
    description="Create a new file only. Use edit to modify an existing file.",
    parameters={
        "type": "object",
        "properties": {
            "content": {
                "type": "string",
                "description": "The content to write to the file",
            },
            "filePath": {
                "type": "string",
                "description": "Path to the file to write, absolute or relative to the workspace",
            },
        },
        "required": ["content", "filePath"],
    },
)
async def write(content: str, filePath: str) -> ToolResult:
    p = resolve_path(filePath)
    client_fs = active_client_fs()
    use_client = client_fs is not None and client_fs.can_write
    async with path_lock(p):
        try:
            if use_client and client_fs is not None:
                if client_fs.can_read:
                    try:
                        old_content = await client_fs.read_text_file(p)
                        is_new = False
                    except FileNotFoundError:
                        old_content = ""
                        is_new = True
                    except Exception as e:
                        return ToolResult(success=False, content=f"Error: {e}")
                else:
                    is_new = not p.exists()
                    old_content = ""
                    if not is_new:
                        old_content = await asyncio.to_thread(
                            p.read_text, encoding="utf-8", errors="replace"
                        )
                had_bom = (not is_new) and old_content.startswith("\ufeff")
                if not is_new:
                    size = len(old_content.encode("utf-8"))
                    if size > MAX_TEXT_READ_BYTES:
                        return ToolResult(
                            success=False,
                            content=(
                                f"Existing file too large to overwrite "
                                f"({size} bytes; limit {MAX_TEXT_READ_BYTES} bytes). "
                                "Use shell to modify it, or write in sections: "
                                f"{filePath}"
                            ),
                        )
                    if client_fs.can_read:
                        refusal = check_overwrite_bytes(p, old_content.encode("utf-8"))
                    else:
                        refusal = check_overwrite(p)
                    if refusal is not None:
                        return ToolResult(success=False, content=refusal)
            else:
                is_new = not p.exists()

                had_bom = False
                if not is_new:
                    size = p.stat().st_size
                    if size > MAX_TEXT_READ_BYTES:
                        return ToolResult(
                            success=False,
                            content=(
                                f"Existing file too large to overwrite "
                                f"({size} bytes; limit {MAX_TEXT_READ_BYTES} bytes). "
                                "Use shell to modify it, or write in sections: "
                                f"{filePath}"
                            ),
                        )
                    refusal = check_overwrite(p)
                    if refusal is not None:
                        return ToolResult(success=False, content=refusal)
                    had_bom = (await asyncio.to_thread(p.read_bytes)).startswith(
                        codecs.BOM_UTF8
                    )
                    old_content = await asyncio.to_thread(
                        p.read_text, encoding="utf-8", errors="replace"
                    )
                else:
                    old_content = ""

            # BOM survives an overwrite; the diff below still compares the
            # un-BOMMED texts so the marker cannot fake a first-line change.
            write_content = content
            if had_bom and not content.startswith("\ufeff"):
                write_content = "\ufeff" + content

            record_write(p, None if is_new else old_content, write_content)
            if use_client and client_fs is not None:
                try:
                    await client_fs.write_text_file(p, write_content)
                except Exception as e:
                    return ToolResult(success=False, content=f"Error: {e}")
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(p, write_content, encoding="utf-8")
            ledger_record_write(p, write_content.encode("utf-8"))

            if is_new:
                lc = content.count("\n") + (
                    1 if content and not content.endswith("\n") else 0
                )
                # The resolved path, not the argument. A message naming the
                # argument lies about where the file went whenever the two differ
                # -- which is exactly the case the resolver exists for -- and the
                # model then tells the user it created a file that is not there.
                return ToolResult(success=True, content=f"Created {p} ({lc} lines)")

            diff_old = old_content.removeprefix("\ufeff") if had_bom else old_content
            diff_new = content.removeprefix("\ufeff") if had_bom else content
            old_lines = diff_old.splitlines(keepends=True)
            new_lines = diff_new.splitlines(keepends=True)

            if not content.endswith("\n") and new_lines:
                new_lines[-1] += "\n"

            diff = list(
                difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile=f"a/{p.name}",
                    tofile=f"b/{p.name}",
                    n=3,
                )
            )

            if not diff:
                return ToolResult(success=True, content=f"No changes in {p}")

            note = ""
            if len(diff) > 80:
                shown, remaining = truncate_diff(diff)
                diff_text = "".join(shown)
                # Keep the truncation note out of the diff itself: a marker line
                # inside the patch is not valid unified-diff syntax.
                note = f" (diff truncated, {remaining} lines omitted)"
            else:
                diff_text = "".join(diff)

            return ToolResult(
                success=True, content=f"File updated — {p}{note}:\n\n{diff_text}"
            )

        except Exception as e:
            return ToolResult(success=False, content=f"Error: {e}")


TOOL = write
