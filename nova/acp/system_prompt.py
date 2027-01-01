"""Parse ACP SystemPrompt content into Nova prompt overrides."""

from __future__ import annotations

from typing import Any

from acp import RequestError


def parse_system_prompt(raw: Any) -> tuple[str, str] | None:
    """Validate and normalize an ACP SystemPrompt.

    Args:
        raw: ACP ``SystemPrompt`` model, dict, or None.

    Returns:
        ``(mode, text)`` for ``append``/``override``, or None when absent.

    Raises:
        RequestError: For unsupported modes, empty content, or non-text blocks.
    """
    if raw is None:
        return None
    mode = _field(raw, "mode")
    if mode not in ("append", "override"):
        raise RequestError.invalid_params({"systemPrompt": {"mode": str(mode)}})
    content = _field(raw, "content")
    if not isinstance(content, list) or not content:
        raise RequestError.invalid_params({"systemPrompt": "empty content"})
    texts: list[str] = []
    for block in content:
        block_type = _field(block, "type")
        text = _field(block, "text")
        if block_type != "text" or not isinstance(text, str):
            raise RequestError.invalid_params(
                {"systemPrompt": "only text content blocks are supported"}
            )
        texts.append(text)
    joined = "\n\n".join(texts)
    if not joined.strip():
        raise RequestError.invalid_params({"systemPrompt": "empty content"})
    return (str(mode), joined)


def _field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)
