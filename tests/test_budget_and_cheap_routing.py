"""Daily budget guard + cheap-model routing for compaction/learning.

Budget: ``budget`` block in config.json (0 = unlimited). Token limit is hard
for every model; cost limit counts unpriced models as 0 (fail-open) but logs
them. Rejection is terminal (``retryable is False``) and audited to
``<logs>/budget-<date>.md``.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from novakit.llm.provider import Done, LLMProvider, TextDelta
from novakit.session.models import NewMessage

from nova.db.config import DatabaseConfig
from nova.db.sqlite.repository import SqliteRepository
from nova.session.manager import SessionContext
from nova.settings import (
    BudgetSettings,
    CompactionSettings,
    LearningSettings,
    Settings,
    _parse_budget_config,
    _parse_compaction_config,
    _parse_learning_config,
)


def _write_config(home: Path, payload: dict, models: dict | None = None) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps(payload), encoding="utf-8")
    if models is not None:
        (home / "models.json").write_text(
            json.dumps({"catalogue": {"models": models}}), encoding="utf-8"
        )


def _load(monkeypatch, home: Path, payload: dict, models: dict | None = None):
    _write_config(home, payload, models)
    monkeypatch.setenv("NOVA_HOME", str(home))
    return Settings.load_config()


# ── settings parsing ──────────────────────────────────────────────────


def test_budget_defaults_are_unlimited(monkeypatch, tmp_path):
    settings = _load(monkeypatch, tmp_path / "h", {"providers": {}})
    assert settings.budget == BudgetSettings()
    assert settings.budget.daily_token_limit == 0
    assert settings.budget.daily_cost_usd == 0.0


def test_budget_block_round_trips(monkeypatch, tmp_path):
    settings = _load(
        monkeypatch,
        tmp_path / "h",
        {
            "providers": {},
            "budget": {"daily_token_limit": 1_000_000, "daily_cost_usd": 12.5},
        },
    )
    assert settings.budget.daily_token_limit == 1_000_000
    assert settings.budget.daily_cost_usd == 12.5


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "nope",
        [],
        {"daily_token_limit": -5},
        {"daily_token_limit": "lots"},
        {"daily_token_limit": True},
        {"daily_cost_usd": -1.0},
        {"daily_cost_usd": "free"},
        {"daily_token_limit": 100, "daily_cost_usd": -2},
    ],
)
def test_budget_bad_values_fall_back_to_defaults(raw):
    parsed = _parse_budget_config(raw)
    if isinstance(raw, dict) and raw.get("daily_token_limit") == 100:
        # A bad cost field does not discard a good token field.
        assert parsed.daily_token_limit == 100
        assert parsed.daily_cost_usd == 0.0
    else:
        assert parsed.daily_token_limit == 0
        assert parsed.daily_cost_usd == 0.0


def test_compaction_and_learning_parse_cheap_routes():
    compaction = _parse_compaction_config({"provider": "cheap-p", "model": "tiny-1"})
    assert compaction.provider == "cheap-p"
    assert compaction.model == "tiny-1"

    learning = _parse_learning_config(
        {"enabled": True, "provider": "cheap-p", "model": "tiny-2"}
    )
    assert learning.provider == "cheap-p"
    assert learning.model == "tiny-2"

    assert _parse_compaction_config(None).provider == ""
    assert _parse_compaction_config(None).model == ""
    assert _parse_learning_config(None).provider == ""
    assert _parse_learning_config(None).model == ""
    assert CompactionSettings().provider == ""
    assert LearningSettings().provider == ""


# ── cheap route resolution (assembly) ─────────────────────────────────


class _RecordingProvider(LLMProvider):
    """Stub recording the model each streaming call was asked for."""

    def __init__(self, reply: str = "ok") -> None:
        self.reply = reply
        self.models_seen: list[str] = []

    async def chat(self, messages, model="m", stream=False, tools=None, **kwargs):
        self.models_seen.append(model)
        return Done(content=self.reply)

    def chat_stream(self, messages, model="m", tools=None, **kwargs):
        self.models_seen.append(model)
        return self._stream(model)

    async def _stream(self, model):
        yield TextDelta(content=self.reply)
        yield Done(content=self.reply)

    async def count_tokens(self, text, model=None) -> int:
        return len(text)


def test_empty_cheap_route_returns_main_provider_and_model_unchanged():
    from nova.agent.assembly import resolve_aux_route

    main = _RecordingProvider()
    llm, model = resolve_aux_route("", "", "main-p", "main-m", main)
    assert llm is main
    assert model == "main-m"


def test_same_provider_cheap_route_reuses_provider_instance():
    from nova.agent.assembly import resolve_aux_route

    main = _RecordingProvider()
    llm, model = resolve_aux_route("", "tiny", "main-p", "main-m", main)
    assert llm is main
    assert model == "tiny"


def test_cross_provider_cheap_route_builds_a_new_provider(monkeypatch):
    from nova.agent.assembly import resolve_aux_route

    built: list[tuple] = []
    cheap = _RecordingProvider("cheap")

    def fake_build_llm(provider=None, model=None):
        built.append((provider, model))
        return cheap

    monkeypatch.setattr("nova.app.runtime.build_llm", fake_build_llm)
    main = _RecordingProvider()
    llm, model = resolve_aux_route("other-p", "tiny", "main-p", "main-m", main)
    assert built == [("other-p", "tiny")]
    assert llm is cheap
    assert model == "tiny"


def test_cross_provider_build_failure_falls_back_to_main(monkeypatch):
    from nova.agent.assembly import resolve_aux_route

    def boom(provider=None, model=None):
        raise ValueError("unknown provider")

    monkeypatch.setattr("nova.app.runtime.build_llm", boom)
    main = _RecordingProvider()
    llm, model = resolve_aux_route("ghost", "tiny", "main-p", "main-m", main)
    assert llm is main
    assert model == "main-m"


def test_learning_loop_receives_cheap_model_via_assembly(monkeypatch, tmp_path):
    from nova.agent.assembly import build_agent_dependencies
    from nova.learning import loop as loop_module

    loop_module._loops.pop("cheap-test-agent", None)
    main = _RecordingProvider()
    fake_settings = SimpleNamespace(
        learning=LearningSettings(enabled=True, model="tiny-learn"),
        database_path=str(tmp_path / "x.db"),
    )
    monkeypatch.setattr("nova.agent.assembly.get_settings", lambda: fake_settings)
    try:
        deps = build_agent_dependencies(
            llm_provider=main,
            agent_key="cheap-test-agent",
            agent_dir=tmp_path / "agent",
        )
        assert deps.learning_loop is not None
        assert deps.learning_loop.model == "tiny-learn"
        assert deps.learning_loop.llm is main
        # No compaction/learning overrides configured in the real settings
        # beyond the learning model: the compaction route stays the main one.
        assert deps.compaction_llm is None
        assert deps.compaction_model == ""
    finally:
        loop_module._loops.pop("cheap-test-agent", None)


def test_learning_loop_refresh_updates_skill_extractor_route(tmp_path):
    from nova.learning.loop import get_learning_loop

    main = _RecordingProvider()
    cheap = _RecordingProvider("cheap")
    settings = LearningSettings(enabled=True)
    get_learning_loop(
        "refresh-test",
        settings,
        tmp_path / "skills",
        str(tmp_path / "t.db"),
        main,
        "main-m",
    )
    try:
        refreshed = get_learning_loop(
            "refresh-test",
            settings,
            tmp_path / "skills",
            str(tmp_path / "t.db"),
            cheap,
            "tiny-m",
        )
        assert refreshed.llm is cheap
        assert refreshed.model == "tiny-m"
        assert refreshed._user_model.llm is cheap
        assert refreshed._user_model.model == "tiny-m"
        assert refreshed._skill_extractor.llm is cheap
        assert refreshed._skill_extractor.model == "tiny-m"
    finally:
        from nova.learning import loop as loop_module

        loop_module._loops.pop("refresh-test", None)


@pytest.mark.asyncio
async def test_compaction_summary_uses_cheap_model_and_provider(monkeypatch):
    """NovaCompactor routes the summary call to the cheap route only."""
    from nova.agent.compaction import CompactionController
    from nova.agent.compaction.adapter import NovaCompactor

    monkeypatch.setattr(
        "nova.agent.compaction.orchestrator.get_context_limit",
        lambda model, provider: 4_000,
    )
    monkeypatch.setattr(
        "nova.agent.compaction.policy.get_context_limit",
        lambda model, provider: 4_000,
    )

    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    try:
        session_id = "cheap-compaction"
        session = SessionContext.create()
        session.id = session_id
        await db.save_session(session)
        now = int(time.time() * 1000)
        for turn in range(4):
            await db.add_message(
                NewMessage(
                    session_id,
                    "user",
                    f"q{turn} " + "x" * 8000,
                    time_created=now + turn,
                )
            )
            await db.add_message(
                NewMessage(
                    session_id,
                    "assistant",
                    f"a{turn} " + "y" * 8000,
                    time_created=now + 10 + turn,
                    tokens_input=200_000,
                    tokens_output=50,
                )
            )
        live_session = await db.get_session(session_id)
        messages = await db.get_messages(session_id)
        controller = CompactionController(model="gpt-4o", provider="openai")
        main = _RecordingProvider("main")
        cheap = _RecordingProvider("folded")
        compactor = NovaCompactor(
            controller, data_source=db, llm=cheap, model="tiny-sum"
        )

        async def emit(event, payload):
            pass

        async for _ in compactor.maybe_compact(messages, live_session, main, emit):
            pass

        assert compactor.compacted is True
        assert cheap.models_seen == ["tiny-sum"]
        assert main.models_seen == []
    finally:
        await db.close()


# ── budget guard ──────────────────────────────────────────────────────


class _FakeUsageSource:
    def __init__(self, rows):
        self.rows = rows
        self.since_seen = "not-called"

    async def usage_by_model(self, session_id=None, since=None):
        self.since_seen = since
        return [dict(row) for row in self.rows]


def _budget_settings(tmp_path, monkeypatch, token_limit=0, cost_limit=0.0, models=None):
    home = tmp_path / "home"
    settings = _load(monkeypatch, home, {"providers": {}}, models)
    return replace(
        settings,
        budget=BudgetSettings(daily_token_limit=token_limit, daily_cost_usd=cost_limit),
        logs_dir=tmp_path / "logs",
    )


@pytest.mark.asyncio
async def test_unlimited_budget_never_touches_usage(monkeypatch, tmp_path):
    from nova.server.budget_guard import check_daily_budget

    settings = _budget_settings(tmp_path, monkeypatch)
    source = _FakeUsageSource([{"model": "m", "input": 10**9, "output": 0}])
    await check_daily_budget(settings, source, entry="chat")
    assert source.since_seen == "not-called"


@pytest.mark.asyncio
async def test_token_limit_blocks_even_unpriced_models(monkeypatch, tmp_path):
    from nova.server.budget_guard import BudgetExceeded, check_daily_budget

    settings = _budget_settings(tmp_path, monkeypatch, token_limit=1000)
    source = _FakeUsageSource(
        [{"model": "ollama-unpriced", "input": 900, "output": 200}]
    )
    with pytest.raises(BudgetExceeded) as caught:
        await check_daily_budget(settings, source, entry="chat")
    error = caught.value
    assert error.retryable is False
    assert error.tokens_used == 1100
    assert error.token_limit == 1000
    assert "1100" in str(error)


@pytest.mark.asyncio
async def test_cost_limit_blocks_priced_usage(monkeypatch, tmp_path):
    from nova.server.budget_guard import BudgetExceeded, check_daily_budget

    models = {"priced": {"cost": {"input": 10.0, "output": 20.0}}}
    settings = _budget_settings(tmp_path, monkeypatch, cost_limit=1.0, models=models)
    # 1M input @ $10/M = $10 already over a $1 ceiling.
    source = _FakeUsageSource(
        [{"model": "priced", "input": 1_000_000, "output": 0, "cache_read": 0}]
    )
    with pytest.raises(BudgetExceeded) as caught:
        await check_daily_budget(settings, source, entry="chat")
    assert caught.value.cost_used == pytest.approx(10.0)
    assert caught.value.cost_limit == 1.0


@pytest.mark.asyncio
async def test_under_limit_passes_and_queries_since_local_midnight(
    monkeypatch, tmp_path
):
    from nova.server.budget_guard import check_daily_budget

    settings = _budget_settings(tmp_path, monkeypatch, token_limit=10**9)
    source = _FakeUsageSource([{"model": "m", "input": 5, "output": 5}])
    await check_daily_budget(settings, source, entry="chat")
    assert isinstance(source.since_seen, int)
    assert source.since_seen <= int(time.time() * 1000)
    # Within the last day: the window is today, not a rolling 24h+epsilon.
    assert int(time.time() * 1000) - source.since_seen < 86_400_000


@pytest.mark.asyncio
async def test_rejection_writes_audit_line(monkeypatch, tmp_path):
    from nova.server.budget_guard import BudgetExceeded, check_daily_budget

    settings = _budget_settings(tmp_path, monkeypatch, token_limit=10)
    source = _FakeUsageSource([{"model": "m", "input": 20, "output": 0}])
    with pytest.raises(BudgetExceeded):
        await check_daily_budget(settings, source, entry="cron")

    files = list((tmp_path / "logs").glob("budget-*.md"))
    assert len(files) == 1
    line = files[0].read_text(encoding="utf-8")
    assert "entry=cron" in line
    assert "tokens=20" in line
    assert "daily_token_limit=10" in line
    assert "daily_cost_usd=0.0" in line


@pytest.mark.asyncio
async def test_chat_service_refuses_to_start_turn_over_budget(monkeypatch, tmp_path):
    from nova.server.budget_guard import BudgetExceeded
    from nova.server.chat_service import ChatService
    from nova.server.schemas import ChatRequest

    settings = _budget_settings(tmp_path, monkeypatch, token_limit=10)
    source = _FakeUsageSource([{"model": "m", "input": 99, "output": 0}])
    service = ChatService(settings=settings, data_source=source)
    with pytest.raises(BudgetExceeded):
        async for _ in service.chat_stream_ai_sdk(
            ChatRequest(session_id="s1", message="hi")
        ):
            pass


@pytest_asyncio.fixture
async def repository(tmp_path):
    from nova.db import get_default_data_source
    from nova.db.database import close_db, init_db

    await init_db(DatabaseConfig(path=str(tmp_path / "budget.db")))
    yield await get_default_data_source()
    await close_db()


@pytest.mark.asyncio
async def test_scheduled_run_over_budget_writes_terminal_status(
    monkeypatch, tmp_path, repository
):
    from nova.scheduler.models import ScheduledJob
    from nova.tasks.executors.scheduled import ScheduledRunExecutor

    await _make_session(repository, "s1")
    await repository.create_schedule(
        ScheduledJob(
            id="job-budget",
            name="Brief",
            prompt="today",
            kind="interval",
            session_id="s1",
            interval_minutes=30,
        )
    )
    # Over today's token ceiling in the real store.
    await repository.add_message(
        NewMessage(
            session_id="s1",
            role="assistant",
            content="hi",
            model="m",
            tokens_input=5000,
            tokens_output=0,
        )
    )

    seen: list[object] = []

    class _FakeChat:
        settings = replace(
            _load(monkeypatch, tmp_path / "h2", {"providers": {}}),
            budget=BudgetSettings(daily_token_limit=100),
            logs_dir=tmp_path / "logs",
        )

        async def chat_stream_ai_sdk(self, request, **kwargs):
            seen.append(request)
            return
            yield  # pragma: no cover

    import nova.server.service_ref as service_ref_mod
    from nova.server.request_registry import RequestRegistry

    fake = _FakeChat()
    fake.request_registry = RequestRegistry()
    previous = service_ref_mod._provider
    service_ref_mod.set_chat_service_provider(lambda: fake)
    try:
        result = await ScheduledRunExecutor().execute(
            {"schedule_id": "job-budget", "prompt": "hi", "session_id": "s1"},
            _StubContext(),
        )
    finally:
        service_ref_mod.set_chat_service_provider(previous)

    assert result.success is False
    assert seen == []
    stored = await repository.get_schedule("job-budget")
    assert stored is not None
    assert stored.last_status == "budget_exceeded"
    assert "budget" in stored.last_error.lower()


async def _make_session(repository, session_id: str) -> None:
    now = int(time.time() * 1000)
    await repository.save_session(
        SessionContext(id=session_id, agent_key="main", created_at=now, updated_at=now)
    )


class _StubContext:
    def __init__(self) -> None:
        self.metadata: dict[str, object] = {}

    def set_metadata(self, key: str, value: object) -> None:
        self.metadata[key] = value
