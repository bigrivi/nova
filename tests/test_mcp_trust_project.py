"""The project-trust toggle endpoint: one top-level key, nothing else moves."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _api_setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from nova.server.app import create_app
    from nova.settings import get_settings

    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    config = home / "config.json"
    config.write_text(
        json.dumps(
            {
                "providers": {},
                "keep_me": {"nested": 1},
                "mcp_servers": {"srv": {"url": "https://example.com/mcp"}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    reloads: list[bool] = []

    async def fake_reload() -> None:
        reloads.append(True)

    monkeypatch.setattr("nova.app.runtime.reload_mcp_servers", fake_reload)
    client = TestClient(create_app(settings=get_settings()))
    return client, reloads, config


def test_trust_project_round_trips_and_preserves_other_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, reloads, config = _api_setup(monkeypatch, tmp_path)

    assert client.get("/api/config/mcp/trust-project").json() == {"trusted": False}

    response = client.post("/api/config/mcp/trust-project", json={"trusted": True})
    assert response.status_code == 200, response.text
    assert response.json() == {"trusted": True}
    assert reloads == [True]

    assert client.get("/api/config/mcp/trust-project").json() == {"trusted": True}
    written = json.loads(config.read_text(encoding="utf-8"))
    assert written["mcp_trust_project_servers"] is True
    assert written["keep_me"] == {"nested": 1}
    assert written["mcp_servers"] == {"srv": {"url": "https://example.com/mcp"}}

    response = client.post("/api/config/mcp/trust-project", json={"trusted": False})
    assert response.json() == {"trusted": False}
    assert json.loads(config.read_text(encoding="utf-8"))["keep_me"] == {"nested": 1}


def test_trust_project_rejects_non_bool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, reloads, config = _api_setup(monkeypatch, tmp_path)

    for value in ("true", 1, None):
        response = client.post(
            "/api/config/mcp/trust-project", json={"trusted": value}
        )
        assert response.status_code == 400, (value, response.text)
    assert reloads == []
    assert "mcp_trust_project_servers" not in json.loads(
        config.read_text(encoding="utf-8")
    )
