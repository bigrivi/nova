"""End-to-end streaming tool execution and SSE frame timing through Nova."""

from __future__ import annotations

import asyncio
import json

import pytest
import pytest_asyncio
from novakit.events import AgentEvent
from novakit.llm import LLMProvider, TextDelta, ToolCall, ToolResult
from novakit.llm.provider import Done

from nova import Agent, AgentConfig
from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.server.ai_sdk_stream import AISDKStreamAdapter


class ScriptedProvider(LLMProvider):
    """Offline provider yielding scripted items, awaiting callables in order."""

    def __init__(self, scripts: list[list[object]]) -> None:
        self._scripts = scripts
        self._index = 0

    async def chat(
        self, messages, model="m", stream=False, tools=None, **kwargs
    ) -> Done:
        return Done(content="")

    async def chat_stream(self, messages, model="m", tools=None, **kwargs):
        script = self._scripts[min(self._index, len(self._scripts) - 1)]
        self._index += 1
        for item in script:
            await asyncio.sleep(0)
            if callable(item):
                await item()
            else:
                yield item

    async def count_tokens(self, text: str, model: str | None = None) -> int:
        return len(text)

    def get_max_tokens(self, model: str) -> int:
        return 128000


@pytest_asyncio.fixture
async def db():
    database = SqliteRepository(DatabaseConfig(path=":memory:"))
    await database.connect()

    from nova.db import database as db_module

    old_db = db_module._db
    db_module._db = database
    yield database
    await database.close()
    db_module._db = old_db


def _decode_sse(chunks: list[bytes]) -> list[dict]:
    frames: list[dict] = []
    for chunk in chunks:
        line = chunk.decode("utf-8").strip()
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        frames.append(json.loads(line[len("data: ") :]))
    return frames


@pytest.mark.asyncio
async def test_nova_streams_tool_outputs_before_model_stream_finishes(db):
    a_started = asyncio.Event()
    b_started = asyncio.Event()
    both_results_seen = asyncio.Event()
    execution_order: list[str] = []
    registry_tools: list[tuple[str, object]] = []

    async def probe_a() -> ToolResult:
        a_started.set()
        await asyncio.wait_for(b_started.wait(), timeout=1.0)
        execution_order.append("probe_a")
        return ToolResult(content="a-ok")

    async def probe_b() -> ToolResult:
        b_started.set()
        await asyncio.wait_for(a_started.wait(), timeout=1.0)
        execution_order.append("probe_b")
        return ToolResult(content="b-ok")

    registry_tools.extend([("probe_a", probe_a), ("probe_b", probe_b)])

    async def wait_a() -> None:
        await asyncio.wait_for(a_started.wait(), timeout=1.0)

    async def wait_results() -> None:
        await asyncio.wait_for(both_results_seen.wait(), timeout=2.0)

    provider = ScriptedProvider(
        [
            [
                ToolCall(id="call-a", name="probe_a", arguments="{}"),
                wait_a,
                ToolCall(id="call-b", name="probe_b", arguments="{}"),
                wait_results,
                TextDelta(content="stream tail"),
            ],
            [TextDelta(content="final answer")],
        ]
    )
    agent = Agent.create(
        config=AgentConfig(model="test-model", max_iterations=3),
        llm_provider=provider,
    )
    for name, func in registry_tools:
        agent.register_tool(func, name=name)

    adapter = AISDKStreamAdapter()
    chunks: list[bytes] = []
    agent_frames: list[tuple[AgentEvent, object]] = []
    tool_results_seen = 0
    async for event, data in agent.chat_stream("go"):
        agent_frames.append((event, data))
        chunks.extend(adapter.feed(event, data))
        if event is AgentEvent.TOOL_RESULT:
            tool_results_seen += 1
            if tool_results_seen == 2:
                both_results_seen.set()

    # Both tools ran concurrently and finished before the provider resumed.
    assert sorted(execution_order) == ["probe_a", "probe_b"]
    assert a_started.is_set() and b_started.is_set()

    # Agent frames: both calls/results precede the tail text from the stream.
    events = [event for event, _ in agent_frames]
    first_tool_call = events.index(AgentEvent.TOOL_CALL)
    last_tool_result = len(events) - 1 - events[::-1].index(AgentEvent.TOOL_RESULT)
    tail_delta = next(
        index
        for index, (event, data) in enumerate(agent_frames)
        if event is AgentEvent.TEXT_DELTA and data == "stream tail"
    )
    assert first_tool_call < last_tool_result < tail_delta

    frames = _decode_sse(chunks)
    types = [frame["type"] for frame in frames]
    output_ids = {
        frame["toolCallId"]
        for frame in frames
        if frame["type"] == "tool-output-available"
    }
    assert output_ids == {"call-a", "call-b"}
    tail_index = next(
        index
        for index, frame in enumerate(frames)
        if frame["type"] == "text-delta" and frame.get("delta") == "stream tail"
    )
    result_indexes = [
        index
        for index, frame in enumerate(frames)
        if frame["type"] == "tool-output-available"
    ]
    assert max(result_indexes) < tail_index
    assert types.count("tool-input-available") == 2

    stored = await agent.session.get_messages()
    assert [(m.role, m.tool_call_id) for m in stored] == [
        ("user", None),
        ("assistant", None),
        ("tool", "call-a"),
        ("tool", "call-b"),
        ("assistant", None),
    ]
    assert stored[1].tool_calls is not None
    assert [call["id"] for call in stored[1].tool_calls] == ["call-a", "call-b"]
    assert [m.content for m in stored[2:4]] == ["a-ok", "b-ok"]
    assert stored[4].content == "final answer"
