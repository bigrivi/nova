"""Goal completion contract: inline parsing, storage, prompts, and lanes."""

from __future__ import annotations

from typing import Any

import pytest

from nova.db.in_memory.repository import InMemoryRepository
from nova.goal.contract import (
    GoalContract,
    contract_from_dict,
    parse_contract_lines,
)
from nova.goal.prompts import (
    build_continuation_text,
    build_judge_prompt,
    build_reminder_text,
)
from nova.goal.service import GoalService


def _service() -> GoalService:
    return GoalService(InMemoryRepository())


class TestParseContractLines:
    def test_all_aliases_parse(self) -> None:
        text = (
            "Ship the release\n"
            "outcome: zero open blockers\n"
            "verify: pytest -q passes\n"
            "preserve: no public API change\n"
            "scope: nova/goal only\n"
            "stop when: credentials needed"
        )
        headline, contract = parse_contract_lines(text)
        assert headline == "Ship the release"
        assert contract.outcome == "zero open blockers"
        assert contract.verification == "pytest -q passes"
        assert contract.constraints == "no public API change"
        assert contract.boundaries == "nova/goal only"
        assert contract.stop_when == "credentials needed"

    def test_long_alias_forms(self) -> None:
        text = (
            "goal\n"
            "verified by: CI green\n"
            "blocked: waiting on legal"
        )
        _, contract = parse_contract_lines(text)
        assert contract.verification == "CI green"
        assert contract.stop_when == "waiting on legal"

    def test_case_and_leading_space_tolerated(self) -> None:
        _, contract = parse_contract_lines("goal\n  VERIFICATION: pytest -q")
        assert contract.verification == "pytest -q"

    def test_unknown_prefix_line_stays_in_headline(self) -> None:
        text = "Fix bug: crash on save\noutcome: no crash"
        headline, contract = parse_contract_lines(text)
        assert headline == "Fix bug: crash on save"
        assert contract.outcome == "no crash"

    def test_repeated_field_appends(self) -> None:
        _, contract = parse_contract_lines(
            "goal\nscope: nova/goal\nscope: nova/server"
        )
        assert contract.boundaries == "nova/goal\nnova/server"

    def test_headline_only_returns_empty_contract(self) -> None:
        headline, contract = parse_contract_lines("just a goal")
        assert headline == "just a goal"
        assert contract.is_empty()

    def test_empty_headline_falls_back_to_original(self) -> None:
        text = "verification: pytest -q"
        headline, contract = parse_contract_lines(text)
        assert headline == text
        assert contract.is_empty()

    def test_blank_lines_folded(self) -> None:
        headline, _ = parse_contract_lines("line one\n\n\nline two")
        assert headline == "line one\n\nline two"


class TestGoalContractValue:
    def test_to_dict_always_emits_all_fields(self) -> None:
        assert GoalContract(outcome="x").to_dict() == {
            "outcome": "x",
            "verification": "",
            "constraints": "",
            "boundaries": "",
            "stop_when": "",
        }

    def test_render_block_skips_empty_fields(self) -> None:
        block = GoalContract(outcome="x", verification="y").render_block()
        assert "- Outcome: x" in block
        assert "- Verification: y" in block
        assert "Constraints" not in block
        assert GoalContract().render_block() == ""

    def test_from_dict_rejects_unknown_key(self) -> None:
        with pytest.raises(ValueError):
            contract_from_dict({"bogus": "x"})

    def test_from_dict_rejects_non_string(self) -> None:
        with pytest.raises(ValueError):
            contract_from_dict({"outcome": 5})  # type: ignore[dict-item]

    def test_from_dict_rejects_overlong_value(self) -> None:
        with pytest.raises(ValueError):
            contract_from_dict({"outcome": "x" * 2001})

    def test_from_dict_accepts_empty_mapping(self) -> None:
        assert contract_from_dict({}).is_empty()


class TestServiceContractRoundtrip:
    pytestmark = pytest.mark.asyncio

    async def test_memory_roundtrip_and_dict_form(self) -> None:
        service = _service()
        goal = await service.set_objective(
            "s1", "goal", contract={"outcome": "done", "verification": "pytest -q"}
        )
        assert goal.contract.outcome == "done"
        assert (await service.get("s1")) == goal
        assert goal.to_dict()["contract"] == {
            "outcome": "done",
            "verification": "pytest -q",
            "constraints": "",
            "boundaries": "",
            "stop_when": "",
        }

    async def test_sqlite_roundtrip(self) -> None:
        from nova.db.config import DatabaseConfig
        from nova.db.sqlite.repository import SqliteRepository

        repository = SqliteRepository(DatabaseConfig(path=":memory:"))
        await repository.connect()
        try:
            service = GoalService(repository)
            goal = await service.set_objective(
                "s1", "persist me", contract=GoalContract(outcome="x")
            )
            assert await service.get("s1") == goal
        finally:
            await repository.close()

    async def test_settle_and_advance_keep_contract(self) -> None:
        service = _service()
        goal = await service.set_objective("s1", "goal", contract={"outcome": "x"})
        advanced = await service.advance("s1", goal, 1, 0, "step")
        assert advanced is not None and advanced.contract.outcome == "x"
        assert await service.settle("s1", advanced, "paused", "halt") is True
        current = await service.get("s1")
        assert current is not None and current.contract.outcome == "x"

    async def test_resume_keeps_contract(self) -> None:
        service = _service()
        await service.set_objective("s1", "goal", contract={"outcome": "x"})
        assert await service.pause("s1", "halt") is True
        assert await service.resume("s1") is True
        current = await service.get("s1")
        assert current is not None and current.contract.outcome == "x"


class TestPromptInjection:
    def test_judge_prompt_carries_block_and_evidence_rule(self) -> None:
        contract = GoalContract(outcome="x", verification="pytest -q")
        prompt = build_judge_prompt("goal", "evidence", contract)
        assert "- Outcome: x" in prompt
        assert "- Verification: pytest -q" in prompt
        assert "concrete evidence" in prompt
        assert "A violated constraint means not done." in prompt

    def test_prompts_unchanged_without_contract(self) -> None:
        assert "Completion contract" not in build_judge_prompt("goal", "evidence")
        assert "Completion contract" not in build_judge_prompt(
            "goal", "evidence", GoalContract()
        )
        assert "Completion contract" not in build_continuation_text("goal", "fb")
        assert "Completion contract" not in build_continuation_text(
            "goal", "fb", GoalContract()
        )
        reminder = build_reminder_text("goal")
        assert "Completion contract" not in reminder
        assert "Verification required" not in reminder

    def test_continuation_guides_verification_surface(self) -> None:
        text = build_continuation_text(
            "goal", "fb", GoalContract(verification="pytest -q")
        )
        assert "- Verification: pytest -q" in text
        assert "verification surface" in text
        assert "say so clearly and stop" in text

    def test_reminder_appends_verification_or_outcome(self) -> None:
        assert "Verification required: pytest -q" in build_reminder_text(
            "goal", GoalContract(outcome="x", verification="pytest -q")
        )
        outcome_only = build_reminder_text("goal", GoalContract(outcome="x"))
        assert "Completion contract outcome: x" in outcome_only


class TestChatInlineParsing:
    pytestmark = pytest.mark.asyncio

    async def test_goal_message_with_verification_line_splits(self) -> None:
        from collections.abc import AsyncGenerator

        from novakit.events import AgentEvent, AgentEventFrame

        from nova.server.chat_service import ChatService
        from nova.server.schemas import ChatRequest
        from nova.settings import get_settings

        repository = InMemoryRepository()
        repository._sessions["s1"] = {
            "id": "s1",
            "parent_id": None,
            "message_count": 0,
            "turn_count": 0,
        }
        service = ChatService(settings=get_settings(), data_source=repository)
        service.goal_runner.on_turn_end = lambda *args: None  # type: ignore[method-assign]

        async def fake(
            request: ChatRequest, **kwargs: object
        ) -> AsyncGenerator[AgentEventFrame, None]:
            yield AgentEvent.DONE, {"reason": "completed", "content": "ok"}

        service._agent_event_stream = fake  # type: ignore[method-assign]

        message = "Ship the release\nverification: pytest -q"
        chunks = [
            chunk
            async for chunk in service.chat_stream_ai_sdk(
                ChatRequest(session_id="s1", message=message, metadata={"goal": True})
            )
        ]
        assert chunks != []
        goal = await GoalService(repository).get("s1")
        assert goal is not None
        assert goal.objective == "Ship the release"
        assert goal.contract.verification == "pytest -q"


class TestGoalContractApi:
    @pytest.fixture()
    def api_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> Any:
        from types import SimpleNamespace
        from unittest.mock import Mock

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from nova.server.routers.goal import router

        repository = InMemoryRepository()
        repository._sessions["s1"] = {
            "id": "s1",
            "parent_id": None,
            "message_count": 0,
            "turn_count": 0,
        }

        async def fake_data_source() -> Any:
            return repository

        monkeypatch.setattr("nova.db.get_default_data_source", fake_data_source)
        chat_service = SimpleNamespace(
            goal_runner=SimpleNamespace(arm=Mock(), disarm=Mock())
        )
        app = FastAPI()
        app.state.context = SimpleNamespace(
            chat_service=chat_service,
            session_event_bus=SimpleNamespace(publish_goal=Mock()),
        )
        app.include_router(router)
        return TestClient(app, raise_server_exceptions=False)

    def test_set_with_contract_roundtrips_and_unknown_key_is_400(
        self, api_client: Any
    ) -> None:
        response = api_client.post(
            "/api/sessions/s1/goal",
            json={
                "action": "set",
                "objective": "goal",
                "contract": {"outcome": "x", "verification": "pytest -q"},
            },
        )
        assert response.status_code == 200
        assert response.json()["goal"]["contract"] == {
            "outcome": "x",
            "verification": "pytest -q",
            "constraints": "",
            "boundaries": "",
            "stop_when": "",
        }
        bad = api_client.post(
            "/api/sessions/s1/goal",
            json={"action": "set", "objective": "goal", "contract": {"bogus": "x"}},
        )
        assert bad.status_code == 400
