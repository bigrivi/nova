"""Translate Nova's AI-SDK stream parts into ACP session updates."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acp.schema import (
    AgentMessageChunk,
    AgentThoughtChunk,
    ContentToolCallContent,
    FileEditToolCallContent,
    TextContentBlock,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
)

_TOOL_KINDS: dict[str, str] = {
    "read": "read",
    "read_image": "read",
    "edit": "edit",
    "write": "edit",
    "grep": "search",
    "glob": "search",
    "web_search": "search",
    "web_fetch": "fetch",
    "shell": "execute",
    "code_run": "execute",
    "code_mode": "execute",
}


def tool_kind(tool_name: str) -> str:
    """Map a Nova tool name onto the ACP ``ToolCall.kind`` vocabulary.

    Args:
        tool_name: Nova tool name.

    Returns:
        One of ACP's tool-kind literals.
    """
    return _TOOL_KINDS.get(tool_name, "other")


class AcpEventTranslator:
    """Turn Nova stream parts into ACP ``session/update`` models.

    The translator is per turn: it remembers tool-call identifiers and their
    input so a later output frame carries the right kind/raw input and file
    diff, without exposing any of that bookkeeping to the agent adapter.
    """

    def __init__(self, cwd: str) -> None:
        """Create a translator for one ACP session.

        Args:
            cwd: Absolute session workspace used to resolve relative paths in
                tool inputs.
        """
        self._cwd = Path(cwd)
        self._tools: dict[str, dict[str, Any]] = {}
        self._failed_tools: set[str] = set()

    def reset(self) -> None:
        """Forget per-turn tool state between prompts."""
        self._tools.clear()
        self._failed_tools.clear()

    def tool_name(self, tool_call_id: str) -> str:
        """Return the tool name remembered for a tool call id."""
        return str(self._tools.get(tool_call_id, {}).get("name") or "")

    def translate(self, part: dict[str, Any]) -> list[Any]:
        """Translate one Nova stream part into zero or more ACP updates.

        Args:
            part: Parsed AI-SDK stream part from ``iter_parts``.

        Returns:
            ACP update models ready for ``session/update``.
        """
        kind = str(part.get("type") or "")
        if kind == "text-delta":
            delta = str(part.get("delta") or "")
            if not delta:
                return []
            return [AgentMessageChunk(content=TextContentBlock(text=delta))]
        if kind == "reasoning-delta":
            delta = str(part.get("delta") or "")
            if not delta:
                return []
            return [AgentThoughtChunk(content=TextContentBlock(text=delta))]
        if kind == "tool-input-start":
            return self._tool_start(part)
        if kind == "tool-input-available":
            return self._tool_input(part)
        if kind in ("tool-output-available", "tool-output-error", "tool-output-denied"):
            return self._tool_output(part, kind)
        if kind == "data-nova-tool-error":
            return self._tool_error(part)
        return []

    def _tool_start(self, part: dict[str, Any]) -> list[Any]:
        tool_call_id = str(part.get("toolCallId") or "")
        tool_name = str(part.get("toolName") or "unknown")
        if not tool_call_id:
            return []
        self._tools[tool_call_id] = {"name": tool_name}
        return [
            ToolCallStart(
                tool_call_id=tool_call_id,
                title=tool_name,
                name=tool_name,
                kind=tool_kind(tool_name),  # type: ignore[arg-type]
                status="pending",
            )
        ]

    def _tool_input(self, part: dict[str, Any]) -> list[Any]:
        tool_call_id = str(part.get("toolCallId") or "")
        if not tool_call_id:
            return []
        tool_name = str(
            part.get("toolName")
            or self._tools.get(tool_call_id, {}).get("name")
            or "unknown"
        )
        raw_input = part.get("input")
        state = self._tools.setdefault(tool_call_id, {"name": tool_name})
        state["name"] = tool_name
        state["input"] = raw_input
        updates: list[Any] = []
        title, locations, content = self._tool_details(tool_name, raw_input)
        updates.append(
            ToolCallProgress(
                tool_call_id=tool_call_id,
                title=title,
                kind=tool_kind(tool_name),  # type: ignore[arg-type]
                status="in_progress",
                raw_input=raw_input,
                locations=locations or None,
                content=content or None,
            )
        )
        return updates

    def _tool_output(self, part: dict[str, Any], kind: str) -> list[Any]:
        tool_call_id = str(part.get("toolCallId") or "")
        if not tool_call_id:
            return []
        state = self._tools.setdefault(tool_call_id, {"name": "unknown"})
        tool_name = str(state.get("name") or "unknown")
        raw_input = state.get("input")
        title, locations, content = self._tool_details(tool_name, raw_input)
        if kind == "tool-output-available":
            status = "completed"
            raw_output = part.get("output")
        else:
            status = "failed"
            raw_output = (
                "denied" if kind == "tool-output-denied" else part.get("errorText")
            )
            self._failed_tools.add(tool_call_id)
        if isinstance(raw_output, str) and raw_output and content is None:
            content = [
                ContentToolCallContent(content=TextContentBlock(text=raw_output))
            ]
        return [
            ToolCallProgress(
                tool_call_id=tool_call_id,
                title=title,
                kind=tool_kind(tool_name),  # type: ignore[arg-type]
                status=status,  # type: ignore[arg-type]
                raw_input=raw_input,
                raw_output=raw_output,
                locations=locations or None,
                content=content or None,
            )
        ]

    def _tool_error(self, part: dict[str, Any]) -> list[Any]:
        raw_data = part.get("data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        tool_call_id = str(data.get("toolCallId") or "")
        if not tool_call_id or tool_call_id in self._failed_tools:
            return []
        self._failed_tools.add(tool_call_id)
        self._tools.setdefault(
            tool_call_id, {"name": data.get("toolName") or "unknown"}
        )
        message = str(data.get("message") or "Tool failed")
        return [
            ToolCallProgress(
                tool_call_id=tool_call_id,
                status="failed",
                raw_output=message,
                content=[
                    ContentToolCallContent(content=TextContentBlock(text=message))
                ],
            )
        ]

    def _tool_details(
        self, tool_name: str, raw_input: object
    ) -> tuple[str, list[ToolCallLocation], list[Any]]:
        return describe_tool_call(self._cwd, tool_name, raw_input)


def describe_tool_call(
    cwd: str | Path, tool_name: str, raw_input: object
) -> tuple[str, list[ToolCallLocation], list[Any]]:
    """Derive title, locations and diff content for one tool call.

    Args:
        cwd: Session workspace used to resolve relative paths.
        tool_name: Nova tool name.
        raw_input: Parsed tool arguments, or an opaque value.

    Returns:
        ``(title, locations, content)`` suitable for ACP tool-call updates.
    """
    title = tool_name
    locations: list[ToolCallLocation] = []
    content: list[Any] = []
    if not isinstance(raw_input, dict):
        return title, locations, content
    file_path = raw_input.get("filePath") or raw_input.get("path")
    if isinstance(file_path, str) and file_path:
        path = Path(file_path).expanduser()
        if not path.is_absolute():
            path = Path(cwd) / path
        resolved = str(path)
        title = f"{tool_name}: {file_path}"
        locations.append(ToolCallLocation(path=resolved))
        if tool_name == "edit" and isinstance(raw_input.get("oldString"), str):
            content.append(
                FileEditToolCallContent(
                    path=resolved,
                    old_text=str(raw_input.get("oldString") or ""),
                    new_text=str(raw_input.get("newString") or ""),
                )
            )
        elif tool_name == "write" and isinstance(raw_input.get("content"), str):
            content.append(
                FileEditToolCallContent(
                    path=resolved,
                    new_text=str(raw_input.get("content") or ""),
                )
            )
    elif tool_name == "shell" and isinstance(raw_input.get("command"), str):
        title = str(raw_input.get("description") or raw_input.get("command"))[:120]
    return title, locations, content
