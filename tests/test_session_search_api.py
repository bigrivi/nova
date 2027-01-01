"""GET /api/sessions/search: FTS sanitization, dedupe, and session join."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from novakit.session.models import Session

from nova.db.config import DatabaseConfig
from nova.db.database import init_db
from nova.server import create_app
from nova.server.session_service import _fts_match_query
from nova.settings import Settings


def test_fts_match_query_quotes_and_terms() -> None:
    assert _fts_match_query("csv sales") == '"csv" AND "sales"'
    assert _fts_match_query("中文标题") == '"中文标题"'
    # FTS operators and punctuation are separators, never MATCH syntax.
    assert _fts_match_query('"csv" OR *sales*') == '"csv" AND "OR" AND "sales"'
    assert _fts_match_query("foo_bar-baz!") == '"foo" AND "bar" AND "baz"'
    assert _fts_match_query("   ") == ""
    assert _fts_match_query('*"()') == ""


async def _client_with_sessions(monkeypatch, tmp_path, sessions) -> TestClient:
    """Seed *sessions* as (id, title, [indexed texts]) on a real sqlite DB."""
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    settings = Settings.load_config()
    db = await init_db(DatabaseConfig(path=str(settings.database_path)))
    for session_id, title, texts in sessions:
        await db.save_session(Session(id=session_id, title=title))
        for text in texts:
            await db.index_session_text(session_id, text)
    return TestClient(create_app(settings=settings))


@pytest.mark.asyncio
async def test_search_hit_by_content_word_joins_session_row(monkeypatch, tmp_path):
    client = await _client_with_sessions(
        monkeypatch,
        tmp_path,
        [
            ("s1", "Sales chat", ["the CSV sales report is ready"]),
            ("s2", "Other", ["unrelated lunch plans"]),
        ],
    )
    response = client.get("/api/sessions/search", params={"q": "CSV"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["session_id"] for item in items] == ["s1"]
    assert items[0]["title"] == "Sales chat"
    assert isinstance(items[0]["updated_at"], int)
    assert "CSV" in items[0]["snippet"]


@pytest.mark.asyncio
async def test_search_cjk_query_without_spaces(monkeypatch, tmp_path):
    client = await _client_with_sessions(
        monkeypatch,
        tmp_path,
        # unicode61 indexes a spaceless CJK run as one token, so the query
        # only matches a token-delimited occurrence (see final report).
        [("s1", "中文会话", ["讨论 中文标题 的命名问题"])],
    )
    response = client.get("/api/sessions/search", params={"q": "中文标题"})
    assert response.status_code == 200
    assert [item["session_id"] for item in response.json()["items"]] == ["s1"]


@pytest.mark.asyncio
async def test_search_special_chars_do_not_error(monkeypatch, tmp_path):
    client = await _client_with_sessions(
        monkeypatch,
        tmp_path,
        [("s1", "Chat", ["the CSV sales report"])],
    )
    for q in ('"', "*(", "NEAR(csv sales)", 'csv" OR *sales*', "a b"):
        response = client.get("/api/sessions/search", params={"q": q})
        assert response.status_code == 200, q
        assert "items" in response.json()


@pytest.mark.asyncio
async def test_search_blank_query_returns_empty(monkeypatch, tmp_path):
    client = await _client_with_sessions(
        monkeypatch,
        tmp_path,
        [("s1", "Chat", ["some indexed text"])],
    )
    for params in ({}, {"q": ""}, {"q": "   "}, {"q": "*()"}):
        response = client.get("/api/sessions/search", params=params)
        assert response.status_code == 200
        assert response.json() == {"items": []}


@pytest.mark.asyncio
async def test_search_dedupes_multiple_hits_per_session(monkeypatch, tmp_path):
    client = await _client_with_sessions(
        monkeypatch,
        tmp_path,
        [("s1", "Chat", ["csv first mention", "csv second mention csv"])],
    )
    response = client.get("/api/sessions/search", params={"q": "csv"})
    assert response.status_code == 200
    assert [item["session_id"] for item in response.json()["items"]] == ["s1"]


@pytest.mark.asyncio
async def test_search_limit_respected_and_validated(monkeypatch, tmp_path):
    client = await _client_with_sessions(
        monkeypatch,
        tmp_path,
        [(f"s{index}", f"Chat {index}", ["commonword here"]) for index in range(5)],
    )
    response = client.get(
        "/api/sessions/search", params={"q": "commonword", "limit": 2}
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 2
    assert (
        client.get("/api/sessions/search", params={"q": "x", "limit": 0}).status_code
        == 422
    )
    assert (
        client.get(
            "/api/sessions/search", params={"q": "x", "limit": 51}
        ).status_code
        == 422
    )


@pytest.mark.asyncio
async def test_search_skips_index_rows_without_a_session(monkeypatch, tmp_path):
    client = await _client_with_sessions(monkeypatch, tmp_path, [])
    from nova.db.database import ensure_db

    db = await ensure_db()
    await db.index_session_text("ghost", "ghostword from a deleted session")
    response = client.get("/api/sessions/search", params={"q": "ghostword"})
    assert response.status_code == 200
    assert response.json() == {"items": []}
