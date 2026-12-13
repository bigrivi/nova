"""--max-turns: from the CLI flag to AgentConfig.max_iterations.

The provider is never touched: ChatService.build_agent is stubbed and the
fake agent answers with terminal frames, so these tests pin the plumbing a
CI job relies on to bound one request's agent iterations.
"""

import io

import pytest
from novakit.agent.protocol import ChatAgent
from novakit.events import AgentEvent

import nova.__main__ as nova_main
from nova.cli import console
from nova.server.chat_service import ChatService
from nova.server.schemas import ChatRequest
from tests.test_cli_console import _install, _StubService


def test_chat_request_max_turns_defaults_to_none() -> None:
    assert ChatRequest(message="hi").max_turns is None


@pytest.mark.asyncio
async def test_run_prompt_forwards_max_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _StubService([{"type": "finish"}])
    _install(monkeypatch, service)

    code = await console.run_prompt(
        "hi", settings=object(), max_turns=5, out=io.StringIO(), err=io.StringIO()
    )

    assert code == console.EXIT_OK
    assert service.request.max_turns == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, -3])
async def test_run_prompt_rejects_non_positive_max_turns(
    monkeypatch: pytest.MonkeyPatch, bad: int
) -> None:
    service = _StubService([{"type": "finish"}])
    _install(monkeypatch, service)
    err = io.StringIO()

    code = await console.run_prompt(
        "hi",
        settings=object(),
        max_turns=bad,
        out=io.StringIO(),
        err=err,
    )

    assert code == console.EXIT_ERROR
    assert "--max-turns" in err.getvalue()
    assert service.request is None


class _DoneAgent:
    """Answers one turn without a provider: SESSION, then DONE completed."""

    async def chat_stream(self, *args: object, **kwargs: object):
        yield AgentEvent.SESSION, "s1"
        yield AgentEvent.DONE, {"reason": "completed", "content": "done"}


@pytest.mark.asyncio
async def test_chat_service_forwards_max_turns_to_build_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    async def fake_build_agent(**kwargs: object) -> ChatAgent:
        captured.update(kwargs)
        return _DoneAgent()  # type: ignore[return-value]

    monkeypatch.setattr("nova.server.chat_service.build_agent", fake_build_agent)
    service = ChatService(settings=object())  # type: ignore[arg-type]

    response = await service.chat(ChatRequest(message="hi", max_turns=7))

    assert captured["max_turns"] == 7
    assert response.status == "completed"


@pytest.mark.asyncio
async def test_chat_service_none_max_turns_keeps_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    async def fake_build_agent(**kwargs: object) -> ChatAgent:
        captured.update(kwargs)
        return _DoneAgent()  # type: ignore[return-value]

    monkeypatch.setattr("nova.server.chat_service.build_agent", fake_build_agent)
    service = ChatService(settings=object())  # type: ignore[arg-type]

    await service.chat(ChatRequest(message="hi"))

    # None reaches build_agent untouched, where the config default survives.
    assert captured["max_turns"] is None


def test_main_rejects_non_positive_max_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_exit(code: int):
        raise SystemExit(code)

    monkeypatch.setattr(nova_main.os, "_exit", fake_exit)
    monkeypatch.setattr(
        nova_main.sys, "argv", ["nova", "run", "hi", "--max-turns", "0"]
    )

    with pytest.raises(SystemExit) as exit_info:
        nova_main.main()

    assert exit_info.value.code == console.EXIT_ERROR


def test_main_forwards_max_turns_to_run_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    def fake_run_prompt(prompt: str, **kwargs: object):
        captured.update(prompt=prompt, **kwargs)

        async def noop() -> int:
            return console.EXIT_OK

        return noop()

    monkeypatch.setattr(console, "run_prompt", fake_run_prompt)
    monkeypatch.setattr(
        nova_main.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code))
    )
    monkeypatch.setattr(
        nova_main.sys, "argv", ["nova", "run", "hi", "--max-turns", "12"]
    )

    with pytest.raises(SystemExit):
        nova_main.main()

    assert captured["max_turns"] == 12
