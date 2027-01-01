"""ACP adapter unit tests (protocol translation, approvals, cancellation)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from acp.schema import (
    AgentMessageChunk,
    AgentThoughtChunk,
    AllowedOutcome,
    RequestPermissionResponse,
    ToolCallProgress,
    ToolCallStart,
)

from nova.acp.agent import NovaAcpAgent


def _sse(part: dict) -> bytes:
    return f"data: {json.dumps(part)}\n\n".encode()


class FakeChatService:
    def __init__(self, parts: list[dict]) -> None:
        self.parts = parts
        self.requests: list[object] = []
        self.interrupted: list[str] = []

    async def chat_stream_ai_sdk(self, request: object, **kwargs: object):
        del kwargs
        self.requests.append(request)
        for part in self.parts:
            yield _sse(part)

    async def interrupt(self, session_id: str) -> bool:
        self.interrupted.append(session_id)
        return True


class FakeConnection:
    def __init__(
        self,
        response: RequestPermissionResponse | None = None,
        elicitation_response: object | None = None,
    ) -> None:
        self.updates: list[object] = []
        self.permission_requests: list[dict] = []
        self.elicitation_requests: list[dict] = []
        self._response = response or RequestPermissionResponse(
            outcome=AllowedOutcome(option_id="allow_once")
        )
        self._elicitation_response = elicitation_response

    async def session_update(self, session_id: str, update: object) -> None:
        self.updates.append(update)

    async def request_permission(
        self, session_id: str, tool_call: object, options: list
    ) -> RequestPermissionResponse:
        self.permission_requests.append(
            {"session_id": session_id, "tool_call": tool_call, "options": options}
        )
        return self._response

    async def create_elicitation(
        self, message: str, mode: object, **kwargs: object
    ) -> object:
        self.elicitation_requests.append({"message": message, "mode": mode, **kwargs})
        if self._elicitation_response is None:
            raise ConnectionError("elicitation not configured")
        return self._elicitation_response


class FakeApprovalManager:
    def __init__(self) -> None:
        self.resolved: list[tuple[str, bool, bool]] = []

    def resolve(self, request_id: str, approved: bool, remember: bool = False) -> bool:
        self.resolved.append((request_id, approved, remember))
        return True


class FakeSessions:
    def __init__(self) -> None:
        self.created: list[dict] = []

    async def create_session(self, **kwargs: object):
        self.created.append(dict(kwargs))
        return SimpleNamespace(id="nova-session-1", **kwargs)

    async def load_session(self, session_id: str):
        if session_id == "nova-session-1":
            return SimpleNamespace(
                id=session_id, agent_key="main", workspace_dir="/tmp", title="t"
            )
        return None


@pytest.fixture
def session_env(monkeypatch):
    sessions = FakeSessions()
    monkeypatch.setattr("nova.acp.session.get_session_manager", lambda: sessions)
    return sessions


@pytest.mark.asyncio
async def test_initialize_and_new_session(session_env) -> None:
    agent = NovaAcpAgent(chat_service=FakeChatService([]))
    response = await agent.initialize(1)
    assert response.protocol_version == 1
    assert response.agent_capabilities.load_session is True
    assert response.agent_info.name == "nova"

    created = await agent.new_session("/tmp")
    assert created.session_id == "nova-session-1"
    assert created.modes.current_mode_id == "ask"
    assert {mode.id for mode in created.modes.available_modes} == {
        "ask",
        "acceptEdits",
        "dontAsk",
    }
    assert session_env.created[0]["workspace_dir"] == str(Path("/tmp").resolve())


@pytest.mark.asyncio
async def test_prompt_translates_text_thought_and_tools(session_env) -> None:
    chat = FakeChatService(
        [
            {"type": "reasoning-delta", "delta": "plan"},
            {"type": "text-delta", "delta": "hello"},
            {
                "type": "tool-input-start",
                "toolCallId": "c1",
                "toolName": "edit",
            },
            {
                "type": "tool-input-available",
                "toolCallId": "c1",
                "toolName": "edit",
                "input": {"filePath": "a.txt", "oldString": "a", "newString": "b"},
            },
            {"type": "tool-output-available", "toolCallId": "c1", "output": "ok"},
            {"type": "finish"},
        ]
    )
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session("/tmp")

    result = await agent.prompt("nova-session-1", [SimpleNamespace(text="please edit")])

    assert result.stop_reason == "end_turn"
    assert chat.requests
    request = chat.requests[0]
    assert request.message == "please edit"
    assert request.workspace_dir == str(Path("/tmp").resolve())
    kinds = [type(update) for update in conn.updates]
    assert kinds == [
        AgentThoughtChunk,
        AgentMessageChunk,
        ToolCallStart,
        ToolCallProgress,
        ToolCallProgress,
    ]
    assert conn.updates[2].tool_call_id == "c1"
    assert conn.updates[3].status == "in_progress"
    assert conn.updates[3].raw_input["oldString"] == "a"
    assert conn.updates[4].status == "completed"


@pytest.mark.asyncio
async def test_approval_bridge_resolves_nova_approval(session_env) -> None:
    chat = FakeChatService(
        [
            {
                "type": "data-nova-approval-required",
                "data": {
                    "requestId": "req-1",
                    "sessionId": "nova-session-1",
                    "toolName": "shell",
                    "toolCallId": "call-1",
                    "command": "rm -rf /tmp/x",
                    "description": "delete",
                    "rememberable": True,
                },
            },
            {"type": "finish"},
        ]
    )
    approvals = FakeApprovalManager()
    conn = FakeConnection(
        RequestPermissionResponse(outcome=AllowedOutcome(option_id="allow_always"))
    )
    agent = NovaAcpAgent(
        chat_service=chat,
        approval_manager=approvals,  # type: ignore[arg-type]
    )
    agent.on_connect(conn)
    await agent.new_session("/tmp")

    result = await agent.prompt("nova-session-1", [SimpleNamespace(text="go")])

    assert result.stop_reason == "end_turn"
    assert approvals.resolved == [("req-1", True, True)]
    request = conn.permission_requests[0]
    assert request["session_id"] == "nova-session-1"
    assert [opt.option_id for opt in request["options"]] == [
        "allow_once",
        "allow_always",
        "reject_once",
    ]


@pytest.mark.asyncio
async def test_cancel_resolves_permission_and_interrupts(session_env) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingConnection(FakeConnection):
        async def request_permission(self, session_id, tool_call, options):
            del session_id, tool_call, options
            started.set()
            await release.wait()
            return RequestPermissionResponse(
                outcome=AllowedOutcome(option_id="allow_once")
            )

    chat = FakeChatService(
        [
            {
                "type": "data-nova-approval-required",
                "data": {
                    "requestId": "req-2",
                    "toolName": "shell",
                    "command": "echo hi",
                },
            },
            {"type": "abort"},
        ]
    )
    approvals = FakeApprovalManager()
    agent = NovaAcpAgent(
        chat_service=chat,
        approval_manager=approvals,  # type: ignore[arg-type]
    )
    agent.on_connect(BlockingConnection())
    await agent.new_session("/tmp")

    task = asyncio.create_task(
        agent.prompt("nova-session-1", [SimpleNamespace(text="go")])
    )
    await asyncio.wait_for(started.wait(), timeout=1.0)
    await agent.cancel("nova-session-1")
    result = await asyncio.wait_for(task, timeout=1.0)

    assert result.stop_reason == "cancelled"
    assert approvals.resolved == [("req-2", False, False)]
    assert chat.interrupted == ["nova-session-1"]


@pytest.mark.asyncio
async def test_set_session_mode(session_env) -> None:
    agent = NovaAcpAgent(chat_service=FakeChatService([]))
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session("/tmp")
    await agent.set_session_mode("nova-session-1", "acceptEdits")
    assert agent._sessions["nova-session-1"].mode == "acceptEdits"
    assert any(
        getattr(u, "current_mode_id", None) == "acceptEdits" for u in conn.updates
    )


@pytest.mark.asyncio
async def test_config_options_expose_and_switch_model(session_env, monkeypatch) -> None:
    rows = [
        SimpleNamespace(
            provider="p1",
            model="m1",
            provider_name="Provider One",
            label="M1",
            efforts=["low", "high"],
        ),
        SimpleNamespace(
            provider="p2",
            model="m2",
            provider_name="Provider Two",
            label="M2",
            efforts=["high"],
        ),
    ]
    monkeypatch.setattr(
        "nova.registry.selection.selectable_models", lambda settings: rows
    )
    chat = FakeChatService([{"type": "finish"}])
    agent = NovaAcpAgent(chat_service=chat, settings=SimpleNamespace())  # type: ignore[arg-type]
    conn = FakeConnection()
    agent.on_connect(conn)

    created = await agent.new_session("/tmp")
    assert created.config_options is not None
    option = created.config_options[0]
    assert option.id == "model"
    assert option.current_value == "p1:m1"
    assert [item.value for item in option.options] == ["p1:m1", "p2:m2"]
    assert created.config_options[1].id == "reasoning_effort"
    assert [item.value for item in created.config_options[1].options] == [
        "default",
        "low",
        "high",
    ]

    changed = await agent.set_config_option("model", "nova-session-1", "p2:m2")
    assert changed.config_options is not None
    assert changed.config_options[0].current_value == "p2:m2"
    assert any(type(update).__name__ == "ConfigOptionUpdate" for update in conn.updates)

    effort = await agent.set_config_option("reasoning_effort", "nova-session-1", "high")
    assert effort.config_options[1].current_value == "high"

    await agent.prompt("nova-session-1", [SimpleNamespace(text="hi")])
    assert chat.requests[-1].provider == "p2"
    assert chat.requests[-1].model == "m2"
    assert chat.requests[-1].reasoning_effort == "high"


def test_plan_entries_maps_nova_statuses() -> None:
    from nova.acp.agent import _plan_entries

    entries = _plan_entries(
        [
            {"id": "1", "content": "a", "status": "pending"},
            {"id": "2", "content": "b", "status": "in_progress"},
            {"id": "3", "content": "c", "status": "done"},
            {"id": "4", "content": "d", "status": "blocked"},
        ]
    )
    assert [(e.content, e.status) for e in entries] == [
        ("a", "pending"),
        ("b", "in_progress"),
        ("c", "completed"),
        ("d", "pending"),
    ]


@pytest.mark.asyncio
async def test_plan_tool_emits_plan_update(session_env, monkeypatch) -> None:
    from acp.schema import AgentPlanUpdate

    class FakeDataSource:
        async def get_plan(self, session_id: str) -> dict:
            del session_id
            return {
                "goal": "g",
                "steps": [{"id": "1", "content": "first", "status": "in_progress"}],
            }

    async def fake_get_data_source() -> FakeDataSource:
        return FakeDataSource()

    monkeypatch.setattr("nova.db.get_default_data_source", fake_get_data_source)
    chat = FakeChatService(
        [
            {"type": "tool-input-start", "toolCallId": "p1", "toolName": "plan_write"},
            {
                "type": "tool-input-available",
                "toolCallId": "p1",
                "toolName": "plan_write",
                "input": {"goal": "g", "steps": []},
            },
            {"type": "tool-output-available", "toolCallId": "p1", "output": "ok"},
            {"type": "finish"},
        ]
    )
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session("/tmp")
    await agent.prompt("nova-session-1", [SimpleNamespace(text="go")])

    plans = [u for u in conn.updates if isinstance(u, AgentPlanUpdate)]
    assert len(plans) == 1
    assert [(e.content, e.status) for e in plans[0].entries] == [
        ("first", "in_progress")
    ]


@pytest.mark.asyncio
async def test_session_options_and_delete(session_env, monkeypatch) -> None:
    rows = [
        SimpleNamespace(
            provider="p1", model="m1", provider_name="Provider One", label="M1"
        )
    ]
    monkeypatch.setattr(
        "nova.registry.selection.selectable_models", lambda settings: rows
    )

    deleted: list[str] = []

    class FakeService:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def delete_session(self, session_id: str) -> bool:
            deleted.append(session_id)
            return True

    monkeypatch.setattr("nova.acp.base.SessionService", FakeService)
    agent = NovaAcpAgent(chat_service=FakeChatService([]), settings=SimpleNamespace())  # type: ignore[arg-type]

    options = await agent.session_options("/tmp")
    assert options.modes is not None
    assert options.modes.current_mode_id == "ask"
    assert options.config_options is not None
    assert options.config_options[0].current_value == "p1:m1"

    await agent.delete_session("nova-session-1")
    assert deleted == ["nova-session-1"]


@pytest.mark.asyncio
async def test_new_session_advertises_workspace_slash_commands(
    session_env, tmp_path
) -> None:
    from acp.schema import AvailableCommandsUpdate

    commands = tmp_path / ".nova" / "commands"
    commands.mkdir(parents=True)
    (commands / "review.md").write_text(
        "---\ndescription: Review the change\n---\nReview this diff\n",
        encoding="utf-8",
    )
    agent = NovaAcpAgent(chat_service=FakeChatService([]))
    conn = FakeConnection()
    agent.on_connect(conn)

    await agent.new_session(str(tmp_path))

    updates = [u for u in conn.updates if isinstance(u, AvailableCommandsUpdate)]
    assert len(updates) == 1
    assert [(c.name, c.description) for c in updates[0].available_commands] == [
        ("review", "Review this diff")
    ]


@pytest.mark.asyncio
async def test_prompt_maps_image_and_embedded_resource_blocks(session_env) -> None:
    from acp.schema import (
        EmbeddedResourceContentBlock,
        ImageContentBlock,
        TextResourceContents,
    )

    chat = FakeChatService([{"type": "finish"}])
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session("/tmp")

    await agent.prompt(
        "nova-session-1",
        [
            ImageContentBlock(data="AAAA", mime_type="image/png"),
            EmbeddedResourceContentBlock(
                resource=TextResourceContents(uri="file:///a.txt", text="hello")
            ),
        ],
    )

    request = chat.requests[-1]
    assert len(request.attachments) == 1
    attachment = request.attachments[0]
    assert attachment.type == "image"
    assert attachment.content[0]["image"] == "data:image/png;base64,AAAA"
    assert "hello" in request.message


@pytest.mark.asyncio
async def test_permission_denied_and_failure_resolve_rejected(session_env) -> None:
    from acp.schema import DeniedOutcome

    class FailingConnection(FakeConnection):
        async def request_permission(self, session_id, tool_call, options):
            del session_id, tool_call, options
            raise ConnectionError("client disconnected")

    approval_part = {
        "type": "data-nova-approval-required",
        "data": {"requestId": "req-fail", "toolName": "shell", "command": "x"},
    }
    approvals = FakeApprovalManager()
    agent = NovaAcpAgent(
        chat_service=FakeChatService([approval_part, {"type": "finish"}]),
        approval_manager=approvals,  # type: ignore[arg-type]
    )
    agent.on_connect(FailingConnection())
    await agent.new_session("/tmp")

    with pytest.raises(ConnectionError):
        await agent.prompt("nova-session-1", [SimpleNamespace(text="go")])
    assert approvals.resolved == [("req-fail", False, False)]

    approvals2 = FakeApprovalManager()
    deny_part = {
        "type": "data-nova-approval-required",
        "data": {"requestId": "req-deny", "toolName": "shell", "command": "x"},
    }
    agent2 = NovaAcpAgent(
        chat_service=FakeChatService([deny_part, {"type": "finish"}]),
        approval_manager=approvals2,  # type: ignore[arg-type]
    )
    agent2.on_connect(
        FakeConnection(RequestPermissionResponse(outcome=DeniedOutcome()))
    )
    await agent2.new_session("/tmp")

    result = await agent2.prompt("nova-session-1", [SimpleNamespace(text="go")])
    assert result.stop_reason == "end_turn"
    assert approvals2.resolved == [("req-deny", False, False)]


@pytest.mark.asyncio
async def test_title_auth_and_fork(session_env, monkeypatch) -> None:
    calls: list[tuple] = []

    class FakeService:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def rename_session(self, session_id: str, title: str) -> bool:
            calls.append(("rename", session_id, title))
            return True

        async def fork_session(self, session_id: str, message_id: str | None = None):
            calls.append(("fork", session_id, message_id))
            return {"session_id": "forked-1"}

    monkeypatch.setattr("nova.acp.base.SessionService", FakeService)
    agent = NovaAcpAgent(chat_service=FakeChatService([]))
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session("/tmp")

    titled = await agent.set_session_title("nova-session-1", "Renamed")
    assert titled.title == "Renamed"
    auth = await agent.auth_status()
    assert auth.state == "not_required"

    forked = await agent.fork_session("nova-session-1", "/tmp", cursor_id="m1")
    assert forked.session_id == "forked-1"
    assert "forked-1" in agent._sessions
    assert calls == [
        ("rename", "nova-session-1", "Renamed"),
        ("fork", "nova-session-1", "m1"),
    ]


@pytest.mark.asyncio
async def test_prompt_expands_workspace_slash_command(session_env, tmp_path) -> None:
    from nova.acp.commands import expand_custom_command

    commands = tmp_path / ".nova" / "commands"
    commands.mkdir(parents=True)
    (commands / "review.md").write_text(
        'Review $1 carefully and respect "$2". Args: $ARGUMENTS',
        encoding="utf-8",
    )
    assert (
        expand_custom_command("[$1] [$2] [${3:-fallback}]", '"a b" c')
        == "[a b] [c] [fallback]"
    )
    assert expand_custom_command("[${@:2:2}]", "one two three four") == "[two three]"

    chat = FakeChatService([{"type": "finish"}])
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session(str(tmp_path))

    await agent.prompt(
        "nova-session-1",
        [SimpleNamespace(text='/review "a b" c')],
    )

    request = chat.requests[-1]
    assert request.message == ('Review a b carefully and respect "c". Args: "a b" c')
    assert request.display_text == request.message


@pytest.mark.asyncio
async def test_prompt_uses_form_elicitation_for_ask_user(session_env) -> None:
    from acp.schema import (
        AcceptElicitationResponse,
        ClientCapabilities,
        ElicitationCapabilities,
        ElicitationFormCapabilities,
    )

    from nova.acp.elicitation import build_elicitation_schema, parse_questions

    questions = [
        {
            "id": "q1",
            "header": "Mode",
            "question": "Pick a mode",
            "input_type": "select",
            "options": [
                {"label": "fast", "description": "quick"},
                {"label": "safe", "description": "careful"},
            ],
            "multiple": False,
            "required": True,
            "default": "",
        },
        {
            "id": "q2",
            "header": "Name",
            "question": "Your name?",
            "input_type": "text",
            "options": [],
            "multiple": False,
            "required": False,
            "default": "Nova",
        },
    ]
    schema = build_elicitation_schema(questions)
    assert schema.required == ["q1"]
    assert schema.properties is not None
    assert schema.properties["q1"].enum == ["fast", "safe"]
    assert parse_questions("not json") is None

    input_part = {
        "type": "data-nova-input-required",
        "data": {"message": json.dumps({"questions": questions})},
    }

    class SequenceChatService(FakeChatService):
        def __init__(self, turns: list[list[dict]]) -> None:
            super().__init__([])
            self.turns = turns

        async def chat_stream_ai_sdk(self, request: object, **kwargs: object):
            del kwargs
            self.requests.append(request)
            turn = self.turns[len(self.requests) - 1]
            for part in turn:
                yield _sse(part)

    chat = SequenceChatService(
        [
            [input_part, {"type": "finish"}],
            [{"type": "text-delta", "delta": "done"}, {"type": "finish"}],
        ]
    )
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection(
        elicitation_response=AcceptElicitationResponse(
            action="accept", content={"q1": "fast", "q2": "Andy"}
        )
    )
    agent.on_connect(conn)
    await agent.initialize(
        1,
        client_capabilities=ClientCapabilities(
            elicitation=ElicitationCapabilities(form=ElicitationFormCapabilities())
        ),
    )
    await agent.new_session("/tmp")

    result = await agent.prompt("nova-session-1", [SimpleNamespace(text="Please help")])

    assert result.stop_reason == "end_turn"
    assert len(chat.requests) == 2
    assert chat.requests[1].message == (
        "Q (q1): Pick a mode\nA: fast\n\nQ (q2): Your name?\nA: Andy"
    )
    assert len(conn.elicitation_requests) == 1
    assert (
        conn.elicitation_requests[0]["message"]
        == "Nova needs your answers to continue."
    )
    chunks = [
        update.content.text
        for update in conn.updates
        if isinstance(update, AgentMessageChunk)
    ]
    assert chunks == ["done"]


@pytest.mark.asyncio
async def test_ask_user_falls_back_to_text_without_elicitation(session_env) -> None:
    from nova.acp.elicitation import format_questions_prompt

    questions = [
        {
            "id": "q1",
            "header": "Target",
            "question": "Which branch?",
            "input_type": "select",
            "options": [{"label": "main", "description": "trunk"}],
        }
    ]
    part = {
        "type": "data-nova-input-required",
        "data": {"message": json.dumps({"questions": questions})},
    }
    chat = FakeChatService([part, {"type": "finish"}])
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection()
    agent.on_connect(conn)
    await agent.new_session("/tmp")

    result = await agent.prompt("nova-session-1", [SimpleNamespace(text="Please help")])

    assert result.stop_reason == "end_turn"
    chunks = [
        update.content.text
        for update in conn.updates
        if isinstance(update, AgentMessageChunk)
    ]
    assert chunks == [format_questions_prompt(questions)]
    assert "Which branch?" in chunks[0]
    assert "- main - trunk" in chunks[0]


@pytest.mark.asyncio
async def test_load_session_replays_persisted_history(session_env, monkeypatch) -> None:
    from nova.server.schemas import MessageRecord

    monkeypatch.setattr(
        "nova.registry.selection.selectable_models", lambda settings: []
    )
    records = [
        MessageRecord(
            id="u1",
            session_id="nova-session-1",
            role="user",
            content="hello",
            time_created=1,
        ),
        MessageRecord(
            id="a1",
            session_id="nova-session-1",
            role="assistant",
            content="world",
            time_created=2,
        ),
    ]

    class FakeService:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def session_archived(self, session_id: str):
            return False

        async def list_messages(self, session_id: str):
            assert session_id == "nova-session-1"
            return SimpleNamespace(items=records)

    monkeypatch.setattr("nova.acp.base.SessionService", FakeService)
    agent = NovaAcpAgent(
        chat_service=FakeChatService([]),
        settings=SimpleNamespace(),  # type: ignore[arg-type]
    )
    conn = FakeConnection()
    agent.on_connect(conn)

    response = await agent.load_session("/tmp", "nova-session-1")

    assert response.modes is not None
    assert [
        update.content.text
        for update in conn.updates
        if isinstance(update, AgentMessageChunk)
    ] == ["world"]
    from acp.schema import UserMessageChunk

    assert [
        update.content.text
        for update in conn.updates
        if isinstance(update, UserMessageChunk)
    ] == ["hello"]


@pytest.mark.asyncio
async def test_resume_session_replays_persisted_history(
    session_env, monkeypatch
) -> None:
    from nova.server.schemas import MessageRecord

    monkeypatch.setattr(
        "nova.registry.selection.selectable_models", lambda settings: []
    )

    class FakeService:
        def __init__(self, **kwargs: object) -> None:
            pass

        async def session_archived(self, session_id: str):
            return False

        async def list_messages(self, session_id: str):
            return SimpleNamespace(
                items=[
                    MessageRecord(
                        id="u1",
                        session_id=session_id,
                        role="user",
                        content="resumed",
                        time_created=1,
                    )
                ]
            )

    monkeypatch.setattr("nova.acp.base.SessionService", FakeService)
    agent = NovaAcpAgent(
        chat_service=FakeChatService([]),
        settings=SimpleNamespace(),  # type: ignore[arg-type]
    )
    conn = FakeConnection()
    agent.on_connect(conn)

    await agent.resume_session("nova-session-1", "/tmp")

    from acp.schema import UserMessageChunk

    texts = [
        update.content.text
        for update in conn.updates
        if isinstance(update, UserMessageChunk)
    ]
    assert texts == ["resumed"]


@pytest.mark.asyncio
async def test_unsupported_agent_methods_raise_method_not_found() -> None:
    from acp import Agent, RequestError

    agent = NovaAcpAgent(chat_service=FakeChatService([]))
    assert Agent in type(agent).__mro__
    calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = [
        ("authenticate", ("token",), {}),
        ("quota_status", (), {}),
        ("list_providers", (), {}),
        ("set_provider", ("p1", "openai", "https://example.test"), {}),
        ("disable_provider", ("p1",), {}),
        ("logout", (), {}),
        ("ext_method", ("custom", {}), {}),
    ]
    for method_name, args, kwargs in calls:
        with pytest.raises(RequestError) as exc_info:
            await getattr(agent, method_name)(*args, **kwargs)
        assert exc_info.value.code == -32601
    assert await agent.notify_mcp("server", "1", "tools/list") is None
    assert await agent.ext_notification("custom", {}) is None


@pytest.mark.asyncio
async def test_ask_user_elicitation_uses_tool_input_questions(session_env) -> None:
    from acp.schema import (
        AcceptElicitationResponse,
        ClientCapabilities,
        ElicitationCapabilities,
        ElicitationFormCapabilities,
    )

    questions = [
        {
            "id": "color",
            "header": "Color",
            "question": "Which color?",
            "input_type": "select",
            "options": [
                {"label": "red", "description": "Red"},
                {"label": "blue", "description": "Blue"},
            ],
            "multiple": False,
            "required": True,
            "default": "",
        }
    ]
    first_turn = [
        {
            "type": "tool-input-start",
            "toolCallId": "ask-1",
            "toolName": "ask_user",
        },
        {
            "type": "tool-input-available",
            "toolCallId": "ask-1",
            "toolName": "ask_user",
            "input": {"questions": questions},
        },
        {
            "type": "tool-output-available",
            "toolCallId": "ask-1",
            "output": {"questions": questions},
        },
        {
            "type": "data-nova-input-required",
            "data": {"message": "User input required"},
        },
        {"type": "finish"},
    ]

    class SequenceChatService(FakeChatService):
        def __init__(self, turns: list[list[dict]]) -> None:
            super().__init__([])
            self.turns = turns

        async def chat_stream_ai_sdk(self, request: object, **kwargs: object):
            del kwargs
            self.requests.append(request)
            for part in self.turns[len(self.requests) - 1]:
                yield _sse(part)

    chat = SequenceChatService(
        [
            first_turn,
            [{"type": "text-delta", "delta": "ANSWER=blue"}, {"type": "finish"}],
        ]
    )
    agent = NovaAcpAgent(chat_service=chat)
    conn = FakeConnection(
        elicitation_response=AcceptElicitationResponse(
            action="accept", content={"color": "blue"}
        )
    )
    agent.on_connect(conn)
    await agent.initialize(
        1,
        client_capabilities=ClientCapabilities(
            elicitation=ElicitationCapabilities(form=ElicitationFormCapabilities())
        ),
    )
    await agent.new_session("/tmp")

    result = await agent.prompt("nova-session-1", [SimpleNamespace(text="ask me")])

    assert result.stop_reason == "end_turn"
    assert len(conn.elicitation_requests) == 1
    mode = conn.elicitation_requests[0]["mode"]
    assert mode.requested_schema.properties["color"].enum == ["red", "blue"]
    assert len(chat.requests) == 2
    assert "Q (color): Which color?" in chat.requests[1].message
    assert "A: blue" in chat.requests[1].message
