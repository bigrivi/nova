"""Whole-session export: pure formatters plus GET /api/sessions/{id}/export."""

from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from nova.server import create_app
from nova.server.export import (
    export_filename,
    format_session_jsonl,
    format_session_markdown,
    slugify_session_title,
)
from nova.server.schemas import (
    MessageListResponse,
    MessageRecord,
    SessionListResponse,
    SessionSummary,
)
from nova.settings import Settings

_MS_2026_01_01 = 1_767_225_600_000


def _record(**overrides) -> dict:
    record = {
        "id": "m1",
        "session_id": "ses_123456789",
        "role": "user",
        "content": "hello",
        "time_created": _MS_2026_01_01,
    }
    record.update(overrides)
    return record


# --- pure formatting ------------------------------------------------------


def test_slugify_lowercases_hyphenates_and_truncates_to_40() -> None:
    assert (
        slugify_session_title("My Long Session Title! (draft)")
        == "my-long-session-title-draft"
    )
    assert slugify_session_title("a" * 60) == "a" * 40
    assert slugify_session_title(None, "ses_123456789") == "ses_1234"
    assert slugify_session_title("!!!", "ses_123456789") == "ses_1234"
    # ASCII-only: a CJK title slugs to nothing instead of crashing the
    # latin-1 Content-Disposition header with a UnicodeEncodeError.
    assert slugify_session_title("中文标题", "ses_123456789") == "ses_1234"
    assert export_filename("My Chat", "ses_123456789", "md") == "my-chat.md"
    assert export_filename(None, "ses_123456789", "jsonl") == "ses_1234.jsonl"


def test_markdown_from_string_content_with_timestamp() -> None:
    messages = [
        _record(role="user", content="hi there"),
        _record(
            id="m2",
            role="assistant",
            content="answer",
            time_created=_MS_2026_01_01 + 1000,
        ),
    ]
    body = format_session_markdown("My Chat", messages)
    assert body == (
        "# My Chat\n"
        "\n"
        "## User (2026-01-01T00:00:00+00:00)\n"
        "\n"
        "hi there\n"
        "\n"
        "## Assistant (2026-01-01T00:00:01+00:00)\n"
        "\n"
        "answer\n"
    )


def test_markdown_without_title_uses_short_session_id() -> None:
    body = format_session_markdown(None, [_record()], session_id="ses_123456789")
    assert body.startswith("# Session ses_1234\n")


def test_markdown_from_block_list_keeps_text_and_image_placeholders() -> None:
    content = [
        {"type": "text", "text": "look: "},
        {"type": "image", "image": "data:image/png;base64,AAAA"},
        {"type": "tool_result", "content": "skipped"},
        {"type": "text", "text": " done"},
    ]
    body = format_session_markdown("T", [_record(role="tool", content=content)])
    assert "## Tool" in body
    assert "look: [image] done" in body
    assert "skipped" not in body
    assert "base64" not in body


def test_markdown_images_field_and_non_string_content() -> None:
    with_images = _record(content=None, images=["data:image/png;base64,AAAA"])
    other = _record(id="m2", role="assistant", content={"weird": "shape"})
    body = format_session_markdown("T", [with_images, other])
    assert "\n\n[image]\n" in body
    assert "## Assistant" in body
    assert "weird" not in body


def test_markdown_truncates_a_single_message_at_8000_chars() -> None:
    body = format_session_markdown("T", [_record(content="x" * 9000)])
    assert "x" * 8000 in body
    assert "x" * 8001 not in body
    assert "[... truncated at 8000 characters ...]" in body


def test_jsonl_emits_only_role_content_and_time_created() -> None:
    messages = [
        _record(role="user", content="hi", extra="nope"),
        _record(
            id="m2",
            role="assistant",
            content=[
                {"type": "text", "text": "yo"},
                {"type": "image_url", "image_url": {}},
            ],
            time_created=None,
        ),
    ]
    lines = format_session_jsonl(messages).splitlines()
    assert [json.loads(line) for line in lines] == [
        {"role": "user", "content": "hi", "time_created": _MS_2026_01_01},
        {"role": "assistant", "content": "yo[image]", "time_created": None},
    ]
    assert format_session_jsonl([]) == ""


# --- route -----------------------------------------------------------------


class FakeSessionService:
    def __init__(self, summaries, messages):
        self._summaries = summaries
        self._messages = messages

    async def list_sessions(self, agent_key=None, workspace_dir=None):
        return SessionListResponse(items=self._summaries)

    async def list_messages(self, session_id):
        return MessageListResponse(items=self._messages)


def _client(monkeypatch, tmp_path, service) -> TestClient:
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    app = create_app(settings=Settings.load_config())
    app.state.context.chat_service = SimpleNamespace(session_service=service)
    return TestClient(app)


def _service() -> FakeSessionService:
    return FakeSessionService(
        summaries=[
            SessionSummary(id="ses_123456789", title="My Chat!", updated_at=1),
            SessionSummary(id="ses_blank", title=None, updated_at=1),
            SessionSummary(id="ses_cn123456", title="中文标题", updated_at=1),
        ],
        messages=[
            MessageRecord(
                id="m1",
                session_id="ses_123456789",
                role="user",
                content="hello",
                time_created=_MS_2026_01_01,
                images=["data:image/png;base64,AAAA"],
            ),
            MessageRecord(
                id="m2",
                session_id="ses_123456789",
                role="assistant",
                content="world",
                time_created=_MS_2026_01_01 + 1000,
            ),
        ],
    )


def test_export_defaults_to_markdown_with_download_headers(
    monkeypatch, tmp_path
) -> None:
    client = _client(monkeypatch, tmp_path, _service())
    response = client.get("/api/sessions/ses_123456789/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert (
        response.headers["content-disposition"] == 'attachment; filename="my-chat.md"'
    )
    assert response.text.startswith("# My Chat!\n")
    assert "## User (2026-01-01T00:00:00+00:00)" in response.text
    assert "hello\n[image]" in response.text
    assert "base64" not in response.text


def test_export_jsonl_format(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path, _service())
    response = client.get(
        "/api/sessions/ses_123456789/export", params={"format": "jsonl"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="my-chat.jsonl"'
    )
    rows = [json.loads(line) for line in response.text.splitlines()]
    assert rows[0] == {
        "role": "user",
        "content": "hello\n[image]",
        "time_created": _MS_2026_01_01,
    }
    assert set(rows[1]) == {"role", "content", "time_created"}


def test_export_unknown_format_is_400_and_missing_session_is_404(
    monkeypatch, tmp_path
) -> None:
    client = _client(monkeypatch, tmp_path, _service())
    assert (
        client.get(
            "/api/sessions/ses_123456789/export", params={"format": "xml"}
        ).status_code
        == 400
    )
    assert client.get("/api/sessions/missing/export").status_code == 404


def test_export_with_cjk_title_does_not_crash_the_filename_header(
    monkeypatch, tmp_path
) -> None:
    client = _client(monkeypatch, tmp_path, _service())
    response = client.get("/api/sessions/ses_cn123456/export")
    assert response.status_code == 200
    assert (
        response.headers["content-disposition"] == 'attachment; filename="ses_cn12.md"'
    )
    assert response.text.startswith("# 中文标题\n")


def test_export_without_title_falls_back_to_short_id(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path, _service())
    response = client.get("/api/sessions/ses_blank/export")
    assert (
        response.headers["content-disposition"] == 'attachment; filename="ses_blan.md"'
    )
    assert response.text.startswith("# Session ses_blan\n")
