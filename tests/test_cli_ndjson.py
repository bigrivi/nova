"""``nova run`` streaming output, --config overrides and --effort.

The service is stubbed the way ``test_cli_console`` stubs it, so these pin the
stdout contract a pipe consumer parses line by line: every line is JSON, the
result line is last, and text deltas never leak as bare text.
"""

import io
import json

import pytest

import nova.__main__ as nova_main
from nova.cli import console
from nova.settings import get_settings
from tests.test_cli_console import _install, _StubService


def _lines(out: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


@pytest.mark.asyncio
async def test_run_prompt_ndjson_streams_events_then_result(monkeypatch):
    service = _StubService(
        [
            {"type": "data-nova-session", "data": {"sessionId": "s1"}},
            {"type": "text-delta", "id": "t1", "delta": "he"},
            {"type": "text-delta", "id": "t1", "delta": "llo"},
            {"type": "finish"},
        ]
    )
    _install(monkeypatch, service)
    out = io.StringIO()

    code = await console.run_prompt(
        "hi", settings=object(), output_format="ndjson", out=out, err=io.StringIO()
    )

    assert code == console.EXIT_OK
    events = _lines(out)
    result = events[-1]
    assert [event["type"] for event in events[:-1]] == [
        "data-nova-session",
        "text-delta",
        "text-delta",
        "finish",
    ]
    assert [event["delta"] for event in events[1:3]] == ["he", "llo"]
    assert "hello" not in out.getvalue().splitlines()[1]
    assert result["type"] == "result"
    assert result["subtype"] == "success"
    assert result["status"] == "completed"
    assert result["message"] == "hello"
    assert result["sessionId"] == "s1"
    assert result["exitCode"] == 0
    assert isinstance(result["durationMs"], int)
    assert result["durationMs"] >= 0
    # The real finish part carries no usage, so the result must not invent one.
    assert "usage" not in result


@pytest.mark.asyncio
async def test_run_prompt_ndjson_passes_through_usage_when_present(monkeypatch):
    service = _StubService(
        [
            {"type": "text-delta", "delta": "hi"},
            {"type": "finish", "usage": {"totalTokens": 42}},
        ]
    )
    _install(monkeypatch, service)
    out = io.StringIO()

    code = await console.run_prompt(
        "hi", settings=object(), output_format="ndjson", out=out, err=io.StringIO()
    )

    assert code == console.EXIT_OK
    assert _lines(out)[-1]["usage"] == {"totalTokens": 42}
    assert _lines(out)[-1]["sessionId"] is None


@pytest.mark.asyncio
async def test_run_prompt_ndjson_error_frame(monkeypatch):
    service = _StubService([{"type": "error", "errorText": "boom"}])
    _install(monkeypatch, service)
    out = io.StringIO()

    code = await console.run_prompt(
        "hi", settings=object(), output_format="ndjson", out=out, err=io.StringIO()
    )

    assert code == console.EXIT_ERROR
    result = _lines(out)[-1]
    assert result["subtype"] == "error"
    assert result["status"] == "error"
    assert result["message"] == "boom"
    assert result["exitCode"] == 1


@pytest.mark.asyncio
async def test_run_prompt_ndjson_input_required(monkeypatch):
    service = _StubService(
        [{"type": "data-nova-input-required", "data": {"message": "which?"}}]
    )
    _install(monkeypatch, service)
    out = io.StringIO()

    code = await console.run_prompt(
        "hi", settings=object(), output_format="ndjson", out=out, err=io.StringIO()
    )

    assert code == console.EXIT_NEEDS_INPUT
    result = _lines(out)[-1]
    assert result["subtype"] == "error"
    assert result["status"] == "input_required"
    assert result["message"] == "which?"
    assert result["exitCode"] == 2


@pytest.mark.asyncio
async def test_run_prompt_output_format_json_matches_as_json(monkeypatch):
    frames = [
        {"type": "data-nova-session", "data": {"sessionId": "s1"}},
        {"type": "text-delta", "delta": "final"},
        {"type": "finish"},
    ]
    payloads = []
    for kwargs in ({"as_json": True}, {"output_format": "json"}):
        service = _StubService(frames)
        _install(monkeypatch, service)
        out = io.StringIO()
        code = await console.run_prompt(
            "hi", settings=object(), out=out, err=io.StringIO(), **kwargs
        )
        assert code == console.EXIT_OK
        payloads.append(json.loads(out.getvalue()))

    assert (
        payloads[0]
        == payloads[1]
        == {
            "session_id": "s1",
            "status": "completed",
            "message": "final",
        }
    )


@pytest.mark.asyncio
async def test_run_prompt_ndjson_beats_as_json(monkeypatch):
    service = _StubService([{"type": "text-delta", "delta": "hi"}, {"type": "finish"}])
    _install(monkeypatch, service)
    out = io.StringIO()

    code = await console.run_prompt(
        "hi",
        settings=object(),
        as_json=True,
        output_format="ndjson",
        out=out,
        err=io.StringIO(),
    )

    assert code == console.EXIT_OK
    events = _lines(out)
    assert len(events) == 3
    assert events[-1]["type"] == "result"


@pytest.mark.asyncio
async def test_run_prompt_rejects_unknown_output_format(monkeypatch):
    service = _StubService([{"type": "finish"}])
    _install(monkeypatch, service)
    err = io.StringIO()

    code = await console.run_prompt(
        "hi",
        settings=object(),
        output_format="yaml",
        out=io.StringIO(),
        err=err,
    )

    assert code == console.EXIT_ERROR
    assert "--output-format" in err.getvalue()
    assert service.request is None


def _install_recording(monkeypatch, service, captured: dict):
    def factory(*, settings):
        captured["settings"] = settings
        return service

    monkeypatch.setattr(console, "ChatService", factory)


@pytest.mark.asyncio
async def test_run_prompt_config_overrides_reach_the_service(monkeypatch):
    base = get_settings()
    service = _StubService([{"type": "finish"}])
    captured: dict = {}
    _install_recording(monkeypatch, service, captured)

    code = await console.run_prompt(
        "hi",
        settings=base,
        config_overrides=[
            "goals.max_token_budget=1000",
            "loops.min_interval_seconds=5",
            "vision.enabled=true",
        ],
        out=io.StringIO(),
        err=io.StringIO(),
    )

    assert code == console.EXIT_OK
    overridden = captured["settings"]
    assert overridden.goals.max_token_budget == 1000
    assert overridden.loops.min_interval_seconds == 5
    assert overridden.vision.enabled is True
    # The caller's settings object is untouched (frozen dataclass, rebuilt).
    assert base.goals.max_token_budget != 1000
    assert base.vision.enabled is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "override",
    [
        "goals.nope=1",
        "vision.enabled=yes",
        "loops.min_interval_seconds=abc",
        "loops.min_interval_seconds=1.5",
        "goals.max_token_budget",
        "=5",
        "providers.default=anything",
    ],
)
async def test_run_prompt_bad_config_exits_one_without_running(monkeypatch, override):
    service = _StubService([{"type": "finish"}])
    captured: dict = {}
    _install_recording(monkeypatch, service, captured)
    err = io.StringIO()

    code = await console.run_prompt(
        "hi",
        settings=get_settings(),
        config_overrides=[override],
        out=io.StringIO(),
        err=err,
    )

    assert code == console.EXIT_ERROR
    assert "--config" in err.getvalue()
    assert captured == {}


@pytest.mark.asyncio
async def test_run_prompt_forwards_effort(monkeypatch):
    service = _StubService([{"type": "finish"}])
    _install(monkeypatch, service)

    code = await console.run_prompt(
        "hi",
        settings=object(),
        effort="high",
        out=io.StringIO(),
        err=io.StringIO(),
    )

    assert code == console.EXIT_OK
    assert service.request.reasoning_effort == "high"


@pytest.mark.asyncio
async def test_run_prompt_rejects_empty_effort(monkeypatch):
    service = _StubService([{"type": "finish"}])
    _install(monkeypatch, service)
    err = io.StringIO()

    code = await console.run_prompt(
        "hi",
        settings=object(),
        effort="  ",
        out=io.StringIO(),
        err=err,
    )

    assert code == console.EXIT_ERROR
    assert "--effort" in err.getvalue()
    assert service.request is None


def test_main_forwards_run_output_flags(monkeypatch):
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
        nova_main.sys,
        "argv",
        [
            "nova",
            "run",
            "hi",
            "--output-format",
            "ndjson",
            "--config",
            "goals.max_token_budget=5",
            "--config",
            "vision.enabled=true",
            "--effort",
            "high",
        ],
    )

    with pytest.raises(SystemExit):
        nova_main.main()

    assert captured["output_format"] == "ndjson"
    assert captured["config_overrides"] == [
        "goals.max_token_budget=5",
        "vision.enabled=true",
    ]
    assert captured["effort"] == "high"
    assert captured["as_json"] is False
