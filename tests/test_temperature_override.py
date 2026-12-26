"""Per-turn temperature override: schema bounds, passthrough, aux isolation."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from novakit.llm.provider import Done, LLMProvider, TextDelta
from pydantic import ValidationError

from nova.server.schemas import ChatRequest, RegenerateRequest

WINDOW = 4_000


class _RecordingProvider(LLMProvider):
    """Stub provider recording call kwargs; carries a request_options dict."""

    provider_name = "recording"

    def __init__(self) -> None:
        self.request_options: dict[str, Any] = {}
        self.chat_kwargs: list[dict[str, Any]] = []
        self.stream_kwargs: list[dict[str, Any]] = []

    async def chat(self, messages, model="m", stream=False, tools=None, **kwargs):
        self.chat_kwargs.append(dict(kwargs))
        return Done(content="ok")

    def chat_stream(self, messages, model="m", tools=None, **kwargs):
        self.stream_kwargs.append(dict(kwargs))
        return self._stream()

    async def _stream(self):
        yield TextDelta(content="ok")
        yield Done(content="ok")

    async def count_tokens(self, text, model=None) -> int:
        return len(text)


def test_temperature_defaults_to_none() -> None:
    assert ChatRequest(message="hi").temperature is None
    assert RegenerateRequest().temperature is None


@pytest.mark.parametrize("value", [-1.0, 3.0])
def test_temperature_out_of_range_is_rejected(value: float) -> None:
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", temperature=value)
    with pytest.raises(ValidationError):
        RegenerateRequest(temperature=value)


@pytest.mark.parametrize("value", [0.0, 2.0])
def test_temperature_bounds_are_accepted(value: float) -> None:
    assert ChatRequest(message="hi", temperature=value).temperature == value
    assert RegenerateRequest(temperature=value).temperature == value


def test_real_provider_build_body_temperature_contract() -> None:
    """Installed novakit providers write a per-call temperature into the body."""
    from nova.llm.providers import OllamaProvider, OpenAIProvider

    ollama = OllamaProvider(
        base_url="http://localhost:11434", request_options={"temperature": 0.5}
    )
    assert ollama._build_body([], "m", temperature=0.0)["temperature"] == 0.0
    assert "temperature" not in OllamaProvider(base_url="http://x")._build_body([], "m")
    assert ollama.request_options == {"temperature": 0.5}

    openai = OpenAIProvider(api_key="k", request_options={})
    assert openai._build_body([], "m", temperature=0.0)["temperature"] == 0.0
    assert openai.request_options == {}


class _UncopyableWireProvider(LLMProvider):
    """Updated-contract provider shape, but copy.copy/deepcopy are refused.

    Mirrors the novakit providers after the temperature contract: the pin
    arrives as the ``temperature`` call parameter and ``_build_body`` writes
    it over the flattened ``request_options``. Refusing copies proves the
    pin needs no provider copy anywhere in the chain.
    """

    provider_name = "uncopyable"

    def __init__(self) -> None:
        self.request_options: dict[str, Any] = {}
        self.wire_bodies: list[dict[str, Any]] = []

    def __copy__(self) -> Any:
        raise TypeError("uncopyable provider")

    def __deepcopy__(self, memo: Any) -> Any:
        raise TypeError("uncopyable provider")

    def _build_body(
        self, messages: Any, model: str, temperature: float | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"model": model, "messages": messages}
        body.update(dict(self.request_options))
        if temperature is not None:
            body["temperature"] = temperature
        return body

    async def chat(
        self, messages, model="m", stream=False, tools=None, temperature=None, **kwargs
    ):
        self.wire_bodies.append(self._build_body(messages, model, temperature))
        return Done(content="ok")

    def chat_stream(self, messages, model="m", tools=None, temperature=None, **kwargs):
        self.wire_bodies.append(self._build_body(messages, model, temperature))
        return self._stream()

    async def _stream(self):
        yield TextDelta(content="ok")
        yield Done(content="ok")

    async def count_tokens(self, text, model=None) -> int:
        return len(text)


def _faker_home(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from nova.app import runtime
    from nova.settings import get_settings

    home = tmp_path / "temp-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "faker": {
                        "type": "faker",
                        "name": "Faker",
                        "options": {"seed": 1},
                        "models": {"fake": {"name": "fake"}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    runtime._llm_cache.clear()
    runtime._registry_cache.clear()
    runtime._registry_cache.clear()


@pytest.mark.asyncio
async def test_build_agent_without_temperature_keeps_provider_instance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Regression pin: no temperature means the identical cached instance."""
    from nova.app import runtime
    from nova.app.runtime import build_agent

    _faker_home(tmp_path, monkeypatch)
    try:
        agent = await build_agent(
            agent_key="temp-probe", provider="faker", model="fake"
        )
        assert agent.llm is runtime.build_llm(provider="faker", model="fake")
        assert agent.config.temperature is None
    finally:
        runtime._llm_cache.clear()
        runtime._registry_cache.clear()
        runtime._registry_cache.clear()
        from nova.settings import get_settings

        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_build_agent_temperature_reaches_wire_for_uncopyable_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """A copy-refusing provider still receives the pin through the core loop."""
    from nova.app import runtime
    from nova.app.runtime import build_agent

    _faker_home(tmp_path, monkeypatch)
    fake = _UncopyableWireProvider()
    try:
        agent = await build_agent(
            agent_key="main",
            provider="faker",
            model="fake",
            llm=fake,
            temperature=0.0,
        )
        assert agent.llm is fake
        assert agent.config.temperature == 0.0

        async for _ in agent.chat_stream("hello"):
            pass
        assert fake.wire_bodies[0]["temperature"] == 0.0
        assert "temperature" not in fake.request_options
    finally:
        runtime._llm_cache.clear()
        runtime._registry_cache.clear()
        runtime._registry_cache.clear()
        from nova.settings import get_settings

        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_build_agent_temperature_leaves_aux_paths_untouched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Compaction summaries run without the pin; background keeps the raw llm."""
    from nova.app import runtime
    from nova.app.runtime import build_agent
    from nova.db.config import DatabaseConfig
    from nova.db.sqlite.repository import SqliteRepository
    from nova.session.manager import SessionContext

    _faker_home(tmp_path, monkeypatch)
    fake = _RecordingProvider()
    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    try:
        agent = await build_agent(
            agent_key="temp-probe",
            provider="faker",
            model="fake",
            llm=fake,
            data_source=db,
            temperature=0.0,
        )
        assert agent.llm is fake
        assert agent.config.temperature == 0.0
        assert "temperature" not in fake.request_options

        # Background snapshot (title/memory review) keeps the raw instance.
        assert agent.background.ctx.llm is fake  # type: ignore[attr-defined]

        # Compaction summary runs through the agent's compactor with the
        # wrapped provider as caller arg (the core loop's shape) and must
        # still summarise on the raw instance, without the temperature.
        session = SessionContext.create()
        session.id = "temp-compact"
        await db.save_session(session)
        now = int(time.time() * 1000)
        from novakit.session.models import NewMessage

        for turn in range(4):
            pad = "x" * 8_000
            await db.add_message(
                NewMessage(
                    "temp-compact", "user", f"q{turn} {pad}", time_created=now + turn
                )
            )
            await db.add_message(
                NewMessage(
                    "temp-compact",
                    "assistant",
                    f"a{turn} {pad}",
                    time_created=now + 10 + turn,
                )
            )
        await db.add_message(
            NewMessage("temp-compact", "user", "RECENT", time_created=now + 100)
        )
        await db.add_message(
            NewMessage("temp-compact", "assistant", "RECENT-A", time_created=now + 101)
        )
        monkeypatch.setattr(
            "nova.agent.compaction.orchestrator.get_context_limit",
            lambda model, provider: WINDOW,
        )
        monkeypatch.setattr(
            "nova.agent.compaction.policy.get_context_limit",
            lambda model, provider: WINDOW,
        )

        async def _emit(event, payload):  # type: ignore[no-untyped-def]
            return None

        messages = await db.get_messages("temp-compact")
        live = await db.get_session("temp-compact")
        calls_before = len(fake.stream_kwargs)
        async for _ in agent._compactor.maybe_compact(  # type: ignore[attr-defined]
            messages, live, agent.llm, _emit
        ):
            pass

        summary_calls = fake.stream_kwargs[calls_before:]
        assert summary_calls, "compaction should have made a summary call"
        assert all("temperature" not in kw for kw in summary_calls)
    finally:
        runtime._llm_cache.clear()
        runtime._registry_cache.clear()
        runtime._registry_cache.clear()
        from nova.settings import get_settings

        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_chat_service_passes_temperature_to_build_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from nova.agent import AgentEvent
    from nova.server import chat_service as chat_service_module
    from nova.server.chat_service import ChatService
    from nova.server.request_registry import RequestRegistry
    from nova.server.stream_buffer import StreamBuffer
    from nova.settings import Settings, get_settings

    home = tmp_path / "temp-service-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()

    captured: dict[str, Any] = {}

    class _FakeAgent:
        async def chat_stream(self, *args: Any, **kwargs: Any):
            yield AgentEvent.SESSION, "s"
            yield AgentEvent.DONE, {"content": "hi", "reason": "completed"}

    async def _fake_build_agent(**kwargs: Any):
        captured.update(kwargs)
        return _FakeAgent()

    monkeypatch.setattr(chat_service_module, "build_agent", _fake_build_agent)
    service = ChatService(
        settings=Settings.load_config(),
        request_registry=RequestRegistry(),
        stream_buffer=StreamBuffer(),
    )
    try:
        events = [
            event
            async for event, _ in service._agent_event_stream(
                ChatRequest(session_id="s", message="hi", temperature=0.0)
            )
        ]
        assert captured.get("temperature") == 0.0
        assert events

        captured.clear()
        async for _ in service._agent_event_stream(
            ChatRequest(session_id="s", message="hi")
        ):
            pass
        assert captured.get("temperature") is None
    finally:
        get_settings.cache_clear()
