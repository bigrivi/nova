"""Nova settings adapter for portable project-instruction discovery.

`@path` imports are expanded on the Nova side after novakit discovery:
when no source actually changes under expansion, the novakit result is
returned untouched (byte-identical). When one does, the expanded blocks
are re-screened with the project threat categories and re-merged in
novakit's exact chunk format, bounded by the same MAX_BLOCK_BYTES budget.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from novakit.prompt.project_instructions import (
    GLOBAL_FILENAMES,
    MAX_BLOCK_BYTES,
    PROJECT_FILENAMES,
    PROJECT_THREAT_CATEGORIES,
    ProjectInstructionConfig,
    ProjectInstructions,
)
from novakit.prompt.project_instructions import (
    discover_project_instructions as _discover_project_instructions,
)

from nova.prompt.threat_patterns import has_threats, scan_text
from nova.settings import get_settings

log = logging.getLogger(__name__)

_MAX_IMPORT_DEPTH = 5
_MAX_IMPORT_BYTES = 64 * 1024
_TOKEN_RE = re.compile(r"(^|\s)@(\S+)")
_CODE_SPAN_RE = re.compile(r"(``.*?``|`[^`]*?`)")


def _load_import(path: Path) -> str | None:
    """Read an imported file; unreadable, empty, or oversized means skipped."""
    try:
        if not path.is_file():
            return None
        if path.stat().st_size > _MAX_IMPORT_BYTES:
            log.warning(
                "Skipping oversized import %s (%s bytes > %s)",
                path,
                path.stat().st_size,
                _MAX_IMPORT_BYTES,
            )
            return None
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        log.warning("Skipping unreadable import %s: %s", path, exc)
        return None
    if not text.strip():
        return None
    return text


def _replace_token(match: re.Match[str], base_dir: Path, depth: int) -> str:
    """Expand one `@path` token, or keep it verbatim when it cannot resolve."""
    prefix, token = match.group(1), match.group(2)
    original = f"{prefix}@{token}"
    candidate = Path(token).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    try:
        resolved = candidate.resolve()
    except OSError:
        return original
    content = _load_import(resolved)
    if content is None:
        return original
    expanded = _expand_imports(content, resolved.parent, depth + 1)
    return f"{prefix}# Imported from {resolved}\n{expanded.rstrip(chr(10))}"


def _expand_line(line: str, base_dir: Path, depth: int) -> str:
    """Expand tokens in one line, skipping backtick code spans."""
    parts = _CODE_SPAN_RE.split(line)
    for index in range(0, len(parts), 2):
        parts[index] = _TOKEN_RE.sub(
            lambda match: _replace_token(match, base_dir, depth), parts[index]
        )
    return "".join(parts)


def _expand_imports(text: str, base_dir: Path, depth: int = 0) -> str:
    """Recursively expand `@path` tokens outside fenced/inline code."""
    if depth >= _MAX_IMPORT_DEPTH:
        return text
    fence: str | None = None
    output: list[str] = []
    for line in text.split("\n"):
        stripped = line.lstrip()
        marker = stripped[:3] if stripped.startswith(("```", "~~~")) else None
        if marker is not None:
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            output.append(line)
        elif fence is not None:
            output.append(line)
        else:
            output.append(_expand_line(line, base_dir, depth))
    return "\n".join(output)


def _global_source(sources: list[str], home: Path) -> str | None:
    """Return the unscreened global-layer source, if it is first in sources."""
    if not sources:
        return None
    for name in GLOBAL_FILENAMES:
        candidate = home / name
        if candidate.is_file():
            first = sources[0]
            if first == str(candidate):
                return first
            try:
                if Path(first).resolve() == candidate.resolve():
                    return first
            except OSError:
                pass
            return None
    return None


def _with_expanded_imports(
    result: ProjectInstructions, home: Path
) -> ProjectInstructions:
    """Expand `@path` imports in the kept sources, or return result as-is."""
    if not result.sources:
        return result
    blocks: list[tuple[str, str]] = []
    changed = False
    for source in result.sources:
        path = Path(source)
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return result
        if not raw.strip():
            return result
        expanded = _expand_imports(raw, path.parent) if "@" in raw else raw
        changed = changed or expanded != raw
        blocks.append((source, expanded))
    if not changed:
        return result

    global_source = _global_source(result.sources, home)
    flagged = list(result.flagged)
    kept_blocks: list[tuple[str, str]] = []
    for source, text in blocks:
        if source != global_source and has_threats(
            text, categories=list(PROJECT_THREAT_CATEGORIES)
        ):
            categories = sorted(
                {
                    hit["category"]
                    for hit in scan_text(
                        text, categories=list(PROJECT_THREAT_CATEGORIES)
                    )
                }
            )
            flagged.append(f"{source} ({', '.join(categories)})")
            log.warning(
                "Dropping instruction file flagged after import expansion %s",
                source,
            )
            continue
        kept_blocks.append((source, text))
    if not kept_blocks:
        return ProjectInstructions(text="", sources=[], flagged=flagged)

    sources = [source for source, _ in kept_blocks]
    chunks = [f"<!-- from {source} -->\n{text}" for source, text in kept_blocks]
    notice = (
        f"[Earlier (broader) project instructions truncated at "
        f"{MAX_BLOCK_BYTES // 1024} KiB]"
    )
    body = "\n\n".join(chunks)
    if len(body.encode("utf-8")) > MAX_BLOCK_BYTES:
        kept: list[str] = []
        kept_sources: list[str] = []
        for (source, _), chunk in zip(
            reversed(kept_blocks), reversed(chunks), strict=True
        ):
            trial = "\n\n".join([chunk, *kept, notice])
            if kept and len(trial.encode("utf-8")) > MAX_BLOCK_BYTES:
                break
            kept.insert(0, chunk)
            kept_sources.insert(0, source)
        sources = kept_sources
        body = "\n\n".join([*kept, notice])

    return ProjectInstructions(text=body, sources=sources, flagged=flagged)


def discover_project_instructions(workspace: str) -> ProjectInstructions | None:
    """Discover instructions using Nova's host-owned global directory.

    Args:
        workspace: Workspace directory whose instruction chain should be loaded.

    Returns:
        Merged instructions and provenance, or None when nothing was found.
    """
    home = get_settings().home
    result = _discover_project_instructions(
        workspace,
        ProjectInstructionConfig(global_dir=home),
    )
    if result is None:
        return None
    return _with_expanded_imports(result, home)


__all__ = [
    "GLOBAL_FILENAMES",
    "MAX_BLOCK_BYTES",
    "PROJECT_FILENAMES",
    "PROJECT_THREAT_CATEGORIES",
    "ProjectInstructionConfig",
    "ProjectInstructions",
    "discover_project_instructions",
]
