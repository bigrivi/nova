"""ACP history replay translation tests."""

from __future__ import annotations

import json

from acp.schema import (
    AgentMessageChunk,
    AgentThoughtChunk,
    ContentToolCallContent,
    FileEditToolCallContent,
    ImageContentBlock,
    TextContentBlock,
    ToolCallStart,
    UserMessageChunk,
)

from nova.acp.history import replay_updates
from nova.server.schemas import MessageRecord


def _record(
    message_id: str,
    role: str,
    content: str = "",
    **kwargs: object,
) -> MessageRecord:
    return MessageRecord(
        id=message_id,
        session_id="sess-1",
        role=role,
        content=content,
        time_created=1,
        **kwargs,
    )


def test_replay_updates_maps_user_images_thoughts_and_messages() -> None:
    messages = [
        _record(
            "u1",
            "user",
            "look\nAttached file: `src/notes.md`",
            display_text="look",
            images=["data:image/png;base64,QUJD"],
        ),
        _record("a1", "assistant", "", reasoning_content="plan"),
        _record("a2", "assistant", "answer"),
        _record("t1", "tool", "orphan", tool_call_id="missing"),
        _record("x1", "system", "ignored"),
    ]

    updates = replay_updates("/tmp/work", messages)

    assert [type(update) for update in updates] == [
        UserMessageChunk,
        UserMessageChunk,
        AgentThoughtChunk,
        AgentMessageChunk,
    ]
    image = updates[0].content
    assert isinstance(image, ImageContentBlock)
    assert image.data == "QUJD"
    assert image.mime_type == "image/png"
    text = updates[1].content
    assert isinstance(text, TextContentBlock)
    assert text.text == "look"
    assert isinstance(updates[2], AgentThoughtChunk)
    assert updates[2].content.text == "plan"
    assert isinstance(updates[3], AgentMessageChunk)
    assert updates[3].content.text == "answer"


def test_replay_updates_builds_tool_calls_and_attaches_results() -> None:
    messages = [
        _record("u1", "user", "do it"),
        _record(
            "a1",
            "assistant",
            "",
            tool_calls=[
                {
                    "id": "c1",
                    "name": "edit",
                    "arguments": json.dumps(
                        {
                            "filePath": "src/a.py",
                            "oldString": "a",
                            "newString": "b",
                        }
                    ),
                },
                {
                    "id": "c2",
                    "name": "shell",
                    "arguments": json.dumps(
                        {"command": "ls", "description": "List files"}
                    ),
                },
                {"id": "c3", "name": "read", "arguments": "not json"},
            ],
        ),
        _record("t1", "tool", "applied", tool_call_id="c1"),
        _record(
            "t2",
            "tool",
            "file.txt",
            tool_call_id="c2",
            images=["data:image/png;base64,QUJD"],
        ),
        _record("a2", "assistant", "done"),
    ]

    updates = replay_updates("/tmp/work", messages)
    tools = [update for update in updates if isinstance(update, ToolCallStart)]

    assert [tool.tool_call_id for tool in tools] == ["c1", "c2", "c3"]

    edit = tools[0]
    assert edit.name == "edit"
    assert edit.kind == "edit"
    assert edit.status == "completed"
    assert edit.title == "edit: src/a.py"
    assert edit.locations is not None
    assert edit.locations[0].path == "/tmp/work/src/a.py"
    assert edit.content is not None
    diff = edit.content[0]
    assert isinstance(diff, FileEditToolCallContent)
    assert diff.old_text == "a"
    assert diff.new_text == "b"
    assert edit.raw_output == "applied"

    shell = tools[1]
    assert shell.name == "shell"
    assert shell.kind == "execute"
    assert shell.status == "completed"
    assert shell.title == "List files"
    assert shell.raw_output == "file.txt"
    assert shell.content is not None
    assert len(shell.content) == 2
    assert isinstance(shell.content[0], ContentToolCallContent)
    assert shell.content[0].content.text == "file.txt"
    assert isinstance(shell.content[1].content, ImageContentBlock)

    unparsed = tools[2]
    assert unparsed.status == "failed"
    assert unparsed.raw_input == "not json"

    user_chunks = [update for update in updates if isinstance(update, UserMessageChunk)]
    agent_chunks = [
        update for update in updates if isinstance(update, AgentMessageChunk)
    ]
    assert [chunk.content.text for chunk in user_chunks] == ["do it"]
    assert [chunk.content.text for chunk in agent_chunks] == ["done"]


def test_replay_updates_falls_back_to_png_for_bare_base64_images() -> None:
    updates = replay_updates(
        "/tmp",
        [_record("u1", "user", "screenshot", images=["AAAA"])],
    )

    image = updates[0].content
    assert isinstance(image, ImageContentBlock)
    assert image.data == "AAAA"
    assert image.mime_type == "image/png"
