"""Whole-session export formatting: visible history as markdown or JSONL.

Pure functions over projected message records (``role`` / ``content`` /
``time_created`` / optional ``images``): no I/O, so phones and the TUI get the
same text the web download does.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

MAX_CONTENT_CHARS = 8000
_TRUNCATION_NOTE = "\n[... truncated at 8000 characters ...]"
_IMAGE_PLACEHOLDER = "[image]"


def slugify_session_title(title: str | None, session_id: str = "") -> str:
    """Filename slug: title lowercased, hyphenated, truncated to 40 chars.

    Falls back to the first 8 chars of the session id when the title is
    missing or slugifies to nothing.

    Args:
        title: Session title, or None.
        session_id: Owning session id, for the fallback slug.

    Returns:
        The slug, without any file extension.
    """
    # ASCII-only: the slug rides in a latin-1 Content-Disposition header, so
    # a title with no ASCII letters slugs to "" and falls back to the id.
    slug = re.sub(r"[^0-9a-z]+", "-", (title or "").lower())
    slug = slug.strip("-")[:40].strip("-")
    if slug:
        return slug
    return session_id[:8] or "session"


def export_filename(title: str | None, session_id: str, export_format: str) -> str:
    """Download filename for an export: ``{slug}.{format}``.

    Args:
        title: Session title, or None.
        session_id: Owning session id, for the fallback slug.
        export_format: ``"md"`` or ``"jsonl"``.

    Returns:
        The filename, e.g. ``"my-chat.md"``.
    """
    return f"{slugify_session_title(title, session_id)}.{export_format}"


def _field(message: Any, key: str) -> Any:
    if isinstance(message, dict):
        return message.get(key)
    return getattr(message, key, None)


def _extract_text(content: Any, images: Any = None) -> str:
    """Project a message content value to plain text.

    A string passes through; a block list concatenates its text blocks and
    turns each image block into ``[image]`` (other block types are skipped);
    anything else yields no text. Images carried in the separate ``images``
    field (the live ``list_messages`` shape) each add one ``[image]`` line.
    """
    parts: list[str] = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                block_type = block.get("type")
                if block_type in ("text", "input_text") and isinstance(
                    block.get("text"), str
                ):
                    parts.append(block["text"])
                elif block_type == "image" or "image" in block or "image_url" in block:
                    parts.append(_IMAGE_PLACEHOLDER)
    text = "".join(parts)
    if images:
        image_items = [images] if isinstance(images, str) else list(images)
        for _ in image_items:
            text = f"{text}\n{_IMAGE_PLACEHOLDER}" if text else _IMAGE_PLACEHOLDER
    return text


def _truncate(text: str) -> str:
    if len(text) > MAX_CONTENT_CHARS:
        return text[:MAX_CONTENT_CHARS] + _TRUNCATION_NOTE
    return text


def _message_text(message: Any) -> str:
    return _truncate(
        _extract_text(_field(message, "content"), _field(message, "images"))
    )


def _timestamp_iso(value: Any) -> str:
    """ISO string for a projected ``time_created`` (epoch ms in practice)."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    seconds = value / 1000 if value > 100_000_000_000 else value
    try:
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def format_session_markdown(
    title: str | None, messages: Any, session_id: str = ""
) -> str:
    """Render the visible history as one markdown document.

    Args:
        title: Session title; missing titles render as ``Session {id[:8]}``.
        messages: Projected records (dicts or objects with ``role``,
            ``content``, ``time_created`` and optional ``images``).
        session_id: Owning session id, for the fallback heading.

    Returns:
        ``# {title}`` followed by one ``## {Role}`` section per message,
        sections separated by a blank line.
    """
    heading = (title or "").strip() or f"Session {session_id[:8] or 'session'}"
    blocks = [f"# {heading}"]
    for message in messages:
        role = str(_field(message, "role") or "unknown").strip().capitalize()
        stamp = _timestamp_iso(_field(message, "time_created"))
        suffix = f" ({stamp})" if stamp else ""
        body = _message_text(message)
        block = f"## {role}{suffix}"
        if body:
            block = f"{block}\n\n{body}"
        blocks.append(block)
    return "\n\n".join(blocks) + "\n"


def format_session_jsonl(messages: Any) -> str:
    """Render the visible history as JSON Lines, one message per line.

    Args:
        messages: Projected records (dicts or objects with ``role``,
            ``content``, ``time_created`` and optional ``images``).

    Returns:
        One ``{"role", "content", "time_created"}`` object per line; no
        other record fields are emitted.
    """
    lines = [
        json.dumps(
            {
                "role": _field(message, "role") or "",
                "content": _message_text(message),
                "time_created": _field(message, "time_created"),
            },
            ensure_ascii=False,
        )
        for message in messages
    ]
    return "\n".join(lines) + "\n" if lines else ""
