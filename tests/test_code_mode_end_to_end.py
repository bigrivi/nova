"""Code Mode end to end: real QuickJS worker through the real ToolInvoker.

Only this file is new; production code is untouched. If anything here fails
against the current tree, report it to the lead agent instead of fixing prod.
"""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import pytest

quickjs_rs = pytest.importorskip("quickjs_rs")

from novakit.agent.tool_invoker import ToolInvoker  # noqa: E402
from novakit.events import AgentEvent  # noqa: E402
from novakit.llm import FakerLLMProvider  # noqa: E402
from novakit.llm.provider import ToolCall  # noqa: E402
from novakit.session import InMemorySession  # noqa: E402
from novakit.tools.registry import ToolRegistry  # noqa: E402

import nova.tools  # noqa: E402
from nova.code_mode.service import CodeModeService  # noqa: E402
from nova.server.ai_sdk_stream import AISDKStreamAdapter  # noqa: E402
from nova.tools.workspace_context import set_active_workspace  # noqa: E402

_CODE = (
    "const hits = await search_tools('grep');"
    " const schema = await describe_tool('grep');"
    " const files = await glob({pattern: '*.py', path: '.'});"
    " const found = await grep({pattern: 'except Exception',"
    " path: '.', include: '*.py'});"
    " ({discovered: hits.length, described: schema.name,"
    " files: files, matches: found});"
)


def _event_id(event: AgentEvent, data: Any) -> str:
    if event is AgentEvent.TOOL_CALL:
        return data.id
    return data["tool_call_id"]


@pytest.mark.asyncio
async def test_code_mode_end_to_end_real_quickjs(
    tmp_path: Any, monkeypatch: Any
) -> None:
    (tmp_path / "a.py").write_text("try:\n    risky()\nexcept Exception:\n    pass\n")
    (tmp_path / "b.py").write_text(
        "try:\n    other()\nexcept Exception as e:\n    raise\n"
    )
    monkeypatch.chdir(tmp_path)
    set_active_workspace(str(tmp_path))
    try:
        registry = ToolRegistry()
        for name in ("read", "glob", "grep"):
            registry.register(getattr(nova.tools, name), name=name)
            assert registry.get(name) is not None, name
        service = CodeModeService(registry)
        registry.register_direct(
            name="code_mode",
            description=service.description,
            func=service.execute,
            params_schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "description": {"type": "string"},
                    "timeout_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 120,
                        "default": 30,
                    },
                },
                "required": ["code"],
            },
        )

        session = InMemorySession()
        await session.create_session()
        before = await session.get_messages()

        main_loop = asyncio.get_running_loop()
        main_thread = threading.current_thread()

        hop_threads: list[threading.Thread] = []
        hop_loops: list[asyncio.AbstractEventLoop] = []
        real_rcts = asyncio.run_coroutine_threadsafe

        def _counting_rcts(
            coro: Any, loop: asyncio.AbstractEventLoop, *args: Any, **kwargs: Any
        ) -> Any:
            hop_threads.append(threading.current_thread())
            hop_loops.append(loop)
            return real_rcts(coro, loop, *args, **kwargs)

        monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", _counting_rcts)

        nested_emit_loops: list[Any] = []
        nested_emit_threads: list[threading.Thread] = []
        emitted: list[tuple[AgentEvent, Any]] = []

        async def emit(event: AgentEvent, data: Any = None) -> None:
            if event in (AgentEvent.TOOL_CALL, AgentEvent.TOOL_RESULT):
                emitted.append((event, data))
            call_id = (
                _event_id(event, data)
                if event in (AgentEvent.TOOL_CALL, AgentEvent.TOOL_RESULT)
                else ""
            )
            if call_id.startswith("code-1:"):
                nested_emit_loops.append(asyncio.get_running_loop())
                nested_emit_threads.append(threading.current_thread())

        async def emit_approval(payload: dict) -> None:
            return None

        async def stop_if_aborted() -> dict | None:
            return None

        invoker = ToolInvoker(
            registry=registry,
            session=session,
            approval=None,
            guardrails=None,
            llm=FakerLLMProvider(seed=1),
            model="fake",
            provider="test",
            abort_event=asyncio.Event(),
            emit=emit,
            emit_approval=emit_approval,
            stop_if_aborted=stop_if_aborted,
        )
        call = ToolCall(
            id="code-1", name="code_mode", arguments=json.dumps({"code": _CODE})
        )
        frames = [frame async for frame in invoker.run([call])]
    finally:
        set_active_workspace(None)

    assert not any(event is AgentEvent.DONE for event, _ in frames)
    # Nested frames are yielded inline in run()'s stream (never re-emitted),
    # so the yield stream and the emit callback carry the same six frames.
    expected = [
        (AgentEvent.TOOL_CALL, "code-1"),
        (AgentEvent.TOOL_CALL, "code-1:1"),
        (AgentEvent.TOOL_RESULT, "code-1:1"),
        (AgentEvent.TOOL_CALL, "code-1:2"),
        (AgentEvent.TOOL_RESULT, "code-1:2"),
        (AgentEvent.TOOL_RESULT, "code-1"),
    ]
    assert [(_event, _event_id(_event, _data)) for _event, _data in frames] == expected
    # The child's DONE is consumed for mapping only, never forwarded.
    assert [(_event, _event_id(_event, _data)) for _event, _data in emitted] == expected
    assert emitted[1][1].name == "glob"
    assert emitted[3][1].name == "grep"
    assert emitted[2][1]["result"].success
    assert emitted[4][1]["result"].success

    outer_result = emitted[-1][1]["result"]
    assert outer_result.success
    payload = json.loads(outer_result.content)
    assert payload["described"] == "grep"
    assert payload["discovered"] >= 1
    assert "a.py" in payload["files"] and "b.py" in payload["files"]
    assert any("except Exception" in m["text"] for m in payload["matches"])
    assert all(set(m) == {"file", "line", "text"} for m in payload["matches"])

    after = await session.get_messages()
    assert len(after) - len(before) == 1
    assert after[-1].role == "tool"
    assert after[-1].tool_call_id == "code-1"

    adapter = AISDKStreamAdapter()
    wire: list[bytes] = []
    for event, data in frames:
        wire.extend(adapter.feed(event, data))
    by_call: dict[str, list[str]] = {}
    for chunk in wire:
        body = chunk.decode()
        if body.strip() == "data: [DONE]":
            continue
        assert body.startswith("data: ")
        part = json.loads(body[len("data: ") :])
        by_call.setdefault(part.get("toolCallId", ""), []).append(part["type"])
    for child in ("code-1:1", "code-1:2"):
        for want in (
            "tool-input-start",
            "tool-input-available",
            "tool-output-available",
        ):
            assert want in by_call.get(child, []), (child, by_call)
    assert "tool-output-available" in by_call.get("code-1", []), by_call

    assert hop_threads, "expected the QuickJS worker to hop back to the loop"
    main_hops = [
        thread
        for thread, loop in zip(hop_threads, hop_loops, strict=True)
        if loop is main_loop
    ]
    assert len(main_hops) >= 2, hop_threads
    assert all(thread is not main_thread for thread in main_hops)
    assert nested_emit_loops and all(loop is main_loop for loop in nested_emit_loops)
    assert all(thread is main_thread for thread in nested_emit_threads)
