"""
Edit tool - perform precise file edits.
"""

import asyncio
import difflib
from collections.abc import Callable

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.checkpoints import record_write
from nova.tools.client_fs import active_client_fs
from nova.tools.file_ledger import atomic_write_text, check_stale, check_stale_bytes
from nova.tools.file_ledger import record_write as ledger_record_write
from nova.tools.file_limits import MAX_TEXT_READ_BYTES
from nova.tools.file_locks import path_lock
from nova.tools.workspace_context import resolve_path

_NOT_FOUND = (
    "oldString not found. Ensure exact match including whitespace and indentation."
)

# Smart punctuation folded into every fuzzy comparison key (matching only;
# replacement text and untouched file lines are never rewritten).
_PUNCT_TABLE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2026": "...",
    }
)


def _fold_punct(line: str) -> str:
    return line.translate(_PUNCT_TABLE)


def _key_line_trimmed(line: str) -> str:
    return _fold_punct(line.rstrip())


def _key_whitespace_normalized(line: str) -> str:
    return " ".join(_fold_punct(line).split())


def _key_indentation_flexible(line: str) -> str:
    return _fold_punct(line.lstrip())


def _content_lines(text: str) -> list[str]:
    """Split on ``\\n``, dropping the sentinel after a trailing newline."""
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return lines


def _leading_whitespace(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _reindented(new_lines: list[str], prefix: str) -> list[str]:
    """Dedent ``new_lines`` by their common indent, then add ``prefix``."""
    indents = [_leading_whitespace(line) for line in new_lines if line.strip()]
    common = indents[0] if indents else ""
    for indent in indents[1:]:
        while common and not indent.startswith(common):
            common = common[:-1]
    return [
        line
        if not line.strip()
        else prefix + (line[len(common) :] if line.startswith(common) else line)
        for line in new_lines
    ]


def _find_starts(file_keys: list[str], pattern_keys: list[str]) -> list[int]:
    width = len(pattern_keys)
    if width == 0 or width > len(file_keys):
        return []
    return [
        start
        for start, key in enumerate(file_keys)
        if key == pattern_keys[0]
        and start + width <= len(file_keys)
        and file_keys[start : start + width] == pattern_keys
    ]


def _fuzzy_replace(
    content_norm: str, old_norm: str, new_norm: str, replace_all: bool
) -> tuple[str | None, str]:
    """Cascade of line-level fuzzy strategies after an exact miss.

    Attempts, in order: ``line-trimmed`` (ignore trailing whitespace),
    ``indentation-flexible`` (ignore leading indentation, re-indent the
    replacement with the matched block's first-line indent), then
    ``whitespace-normalized`` (collapse internal whitespace runs and strip
    both ends). Indentation precedes whitespace-normalized because the
    latter's key subsumes the former's (stripping both ends also erases
    leading-indent differences); trying it first would make the
    indentation strategy unreachable and its re-indentation moot.

    Trade-offs: only whole-line sequences match (no intra-line substring
    fuzz); the indentation reconstruction is approximate for mixed
    indentation; smart punctuation is folded for matching only, never
    restored in the output.

    Args:
        content_norm: File content with CRLF normalised to LF.
        old_norm: Original string, likewise normalised.
        new_norm: Replacement string, likewise normalised.
        replace_all: Replace every non-overlapping match when True.

    Returns:
        ``(new_content, strategy)`` on a hit, or ``(None, error)`` where
        error names the strategy and match count on ambiguity, or is the
        plain not-found message when no strategy matches.
    """
    file_lines = content_norm.split("\n")
    pattern_lines = _content_lines(old_norm)
    new_lines = _content_lines(new_norm)
    if not pattern_lines:
        return None, _NOT_FOUND

    strategies: list[tuple[str, Callable[[str], str]]] = [
        ("line-trimmed", _key_line_trimmed),
        ("indentation-flexible", _key_indentation_flexible),
        ("whitespace-normalized", _key_whitespace_normalized),
    ]
    width = len(pattern_lines)
    for name, key_fn in strategies:
        starts = _find_starts(
            [key_fn(line) for line in file_lines],
            [key_fn(line) for line in pattern_lines],
        )
        if not starts:
            continue
        if len(starts) > 1 and not replace_all:
            return None, (
                f"oldString matched {len(starts)} times by {name} fuzzy "
                "matching. Provide more context to make the match unique, "
                "or use replaceAll=true."
            )

        selected: list[int] = []
        next_allowed = 0
        for start in starts:
            if start >= next_allowed:
                selected.append(start)
                next_allowed = start + width
                if not replace_all:
                    break

        out_lines: list[str] = []
        cursor = 0
        for start in selected:
            out_lines.extend(file_lines[cursor:start])
            if name == "indentation-flexible":
                out_lines.extend(
                    _reindented(new_lines, _leading_whitespace(file_lines[start]))
                )
            else:
                out_lines.extend(new_lines)
            cursor = start + width
        out_lines.extend(file_lines[cursor:])
        return "\n".join(out_lines), name

    return None, _NOT_FOUND


@tool(
    name="edit",
    description="Edit an existing file by exact string match. Default for any change, including whole-file rewrites. Use replaceAll for repeated matches.",
    parameters={
        "type": "object",
        "properties": {
            "filePath": {
                "type": "string",
                "description": "Path to the file to edit, absolute or relative to the workspace",
            },
            "oldString": {
                "type": "string",
                "description": "The exact string to replace (must match exactly, including whitespace)",
            },
            "newString": {
                "type": "string",
                "description": "The replacement string",
            },
            "replaceAll": {
                "type": "boolean",
                "description": "Replace all occurrences (default: false)",
                "default": False,
            },
        },
        "required": ["filePath", "oldString", "newString"],
    },
)
async def edit(
    filePath: str, oldString: str, newString: str, replaceAll: bool = False
) -> ToolResult:
    p = resolve_path(filePath)
    client_fs = active_client_fs()
    use_client = client_fs is not None and client_fs.can_write
    async with path_lock(p):
        try:
            if use_client and client_fs is not None and client_fs.can_read:
                try:
                    content = await client_fs.read_text_file(p)
                except FileNotFoundError:
                    return ToolResult(
                        success=False, content=f"File not found: {filePath}"
                    )
                except Exception as e:
                    return ToolResult(success=False, content=f"Error: {e}")
                if len(content.encode("utf-8")) > MAX_TEXT_READ_BYTES:
                    return ToolResult(
                        success=False,
                        content=(
                            f"File too large to edit ({len(content.encode('utf-8'))} "
                            f"bytes; limit {MAX_TEXT_READ_BYTES} bytes): {filePath}"
                        ),
                    )
                stale = check_stale_bytes(p, content.encode("utf-8"))
                if stale is not None:
                    return ToolResult(success=False, content=stale)
            else:
                if not p.exists():
                    return ToolResult(
                        success=False, content=f"File not found: {filePath}"
                    )
                size = p.stat().st_size
                if size > MAX_TEXT_READ_BYTES:
                    return ToolResult(
                        success=False,
                        content=(
                            f"File too large to edit ({size} bytes; "
                            f"limit {MAX_TEXT_READ_BYTES} bytes): {filePath}"
                        ),
                    )

                # Decode bytes directly: read_text would translate CRLF to LF
                # (universal newlines) and the CRLF detection below could
                # never fire.
                content = (await asyncio.to_thread(p.read_bytes)).decode(
                    "utf-8", errors="replace"
                )

                stale = check_stale(p)
                if stale is not None:
                    return ToolResult(success=False, content=stale)

            crlf_count = content.count("\r\n")
            lf_count = content.count("\n")
            is_pure_crlf = crlf_count > 0 and crlf_count == lf_count

            content_norm = content.replace("\r\n", "\n")
            old_norm = oldString.replace("\r\n", "\n")
            new_norm = newString.replace("\r\n", "\n")

            count = content_norm.count(old_norm)
            strategy: str | None = None
            if count == 0:
                fuzzy_content, strategy_or_error = _fuzzy_replace(
                    content_norm, old_norm, new_norm, replaceAll
                )
                if fuzzy_content is None:
                    return ToolResult(success=False, content=strategy_or_error)
                new_content_norm = fuzzy_content
                strategy = strategy_or_error
            elif count > 1 and not replaceAll:
                return ToolResult(
                    success=False,
                    content=f"oldString appears {count} times. Provide more context to make unique, or use replaceAll=true.",
                )
            elif replaceAll:
                new_content_norm = content_norm.replace(old_norm, new_norm)
            else:
                new_content_norm = content_norm.replace(old_norm, new_norm, 1)

            if is_pure_crlf:
                final_content = new_content_norm.replace("\n", "\r\n")
                old_content_final = content
            else:
                final_content = new_content_norm
                old_content_final = content_norm

            if final_content and not final_content.endswith("\n"):
                final_content += "\n"

            # The raw file as it was read: `old_content_final` is line-ending
            # normalised, and restoring that would rewrite every CRLF in the file.
            record_write(p, content, final_content)
            if use_client and client_fs is not None:
                try:
                    await client_fs.write_text_file(p, final_content)
                except Exception as e:
                    return ToolResult(success=False, content=f"Error: {e}")
            else:
                atomic_write_text(p, final_content, encoding="utf-8")
            ledger_record_write(p, final_content.encode("utf-8"))

            old_lines = old_content_final.splitlines(keepends=True)
            new_lines = final_content.splitlines(keepends=True)
            if not final_content.endswith("\n") and new_lines:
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

            diff_text = "".join(diff) if diff else ""
            suffix = f" (matched by {strategy})" if strategy is not None else ""
            return ToolResult(
                success=True,
                content=f"Changes applied to {p.name}:\n\n{diff_text}{suffix}",
            )

        except Exception as e:
            return ToolResult(success=False, content=f"Error: {e}")


TOOL = edit
