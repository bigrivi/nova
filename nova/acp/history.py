"""Translate persisted Nova history into ACP replay updates."""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import unquote_to_bytes

from acp.schema import (
    AgentMessageChunk,
    AgentThoughtChunk,
    ContentToolCallContent,
    ImageContentBlock,
    TextContentBlock,
    ToolCallStart,
    UserMessageChunk,
)

from nova.acp.events import describe_tool_call, tool_kind
from nova.server.schemas import MessageRecord


def replay_updates(cwd: str, messages: list[MessageRecord]) -> list[Any]:
    """Convert persisted session messages into ACP history updates.

    Args:
        cwd: Session workspace used to resolve relative tool paths.
        messages: User-visible history in ascending chronological order.

    Returns:
        ACP session updates suitable for replaying before ``session/load``
        returns.
    """
    results = {
        str(message.tool_call_id): message
        for message in messages
        if message.role == "tool" and message.tool_call_id
    }
    updates: list[Any] = []
    for message in messages:
        if message.role == "user":
            updates.extend(_user_updates(message))
        elif message.role == "assistant":
            updates.extend(_assistant_updates(cwd, message, results))
    return updates


def _user_updates(message: MessageRecord) -> list[Any]:
    updates: list[Any] = []
    for image in message.images or []:
        block = _image_block(image)
        if block is not None:
            updates.append(UserMessageChunk(content=block, message_id=message.id))
    text = message.display_text
    if text is None:
        text = message.content
    if text:
        updates.append(
            UserMessageChunk(content=TextContentBlock(text=text), message_id=message.id)
        )
    return updates


def _assistant_updates(
    cwd: str,
    message: MessageRecord,
    results: dict[str, MessageRecord],
) -> list[Any]:
    updates: list[Any] = []
    if message.reasoning_content:
        updates.append(
            AgentThoughtChunk(
                content=TextContentBlock(text=message.reasoning_content),
                message_id=message.id,
            )
        )
    if message.content:
        updates.append(
            AgentMessageChunk(
                content=TextContentBlock(text=message.content),
                message_id=message.id,
            )
        )
    for tool_call in message.tool_calls:
        if not isinstance(tool_call, dict):
            continue
        call_id = str(tool_call.get("id") or "").strip()
        if not call_id:
            continue
        tool_name = str(tool_call.get("name") or "unknown")
        parsed = _parse_arguments(tool_call.get("arguments"))
        raw_input = parsed if parsed is not None else tool_call.get("arguments")
        title, locations, content = describe_tool_call(cwd, tool_name, parsed)
        result = results.get(call_id)
        update = ToolCallStart(
            tool_call_id=call_id,
            title=title,
            name=tool_name,
            kind=tool_kind(tool_name),  # type: ignore[arg-type]
            status="failed" if result is None or result.error else "completed",
            raw_input=raw_input,
            locations=locations or None,
            content=content or None,
        )
        if result is not None:
            update = _tool_result_update(update, content, result)
        updates.append(update)
    return updates


def _tool_result_update(
    update: ToolCallStart,
    existing_content: list[Any],
    result: MessageRecord,
) -> ToolCallStart:
    raw_output = result.error or result.content
    content = list(existing_content)
    if not content and raw_output:
        content.append(
            ContentToolCallContent(content=TextContentBlock(text=raw_output))
        )
    for image in result.images or []:
        block = _image_block(image)
        if block is not None:
            content.append(ContentToolCallContent(content=block))
    return update.model_copy(
        update={
            "raw_output": raw_output,
            "content": content or None,
            "status": "failed" if result.error else "completed",
        }
    )


def _parse_arguments(value: object) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _image_block(value: object) -> ImageContentBlock | None:
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("data:"):
        header, _, data = value[5:].partition(",")
        if not data:
            return None
        mime_type = header.split(";", 1)[0] or "image/png"
        if ";base64" in header:
            payload = data
        else:
            payload = base64.b64encode(unquote_to_bytes(data)).decode("ascii")
        return ImageContentBlock(data=payload, mime_type=mime_type)
    return ImageContentBlock(data=value, mime_type="image/png")
