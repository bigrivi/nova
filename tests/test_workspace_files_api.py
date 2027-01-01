"""GET /api/workspace/files: listing, skipping, filtering, and validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nova.server import create_app
from nova.server.routers.workspace import _escape_glob, _files_patterns
from nova.settings import Settings


def test_escape_glob_wraps_metacharacters_but_not_bang() -> None:
    assert _escape_glob("a[b") == "a[[]b"
    assert _escape_glob("a*b?c") == "a[*]b[?]c"
    assert _escape_glob("a!b") == "a!b"
    assert _files_patterns("") == ["**/*"]
    assert _files_patterns("comp") == ["**/*comp*"]
    assert _files_patterns("src/comp") == [
        "**/src/comp*",
        "**/src/comp*/**/*",
    ]
    assert _files_patterns("[") == ["**/*[[]*"]


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    (root / "src" / "components").mkdir(parents=True)
    (root / "src" / "main.ts").write_text("x")
    (root / "src" / "components" / "Button.tsx").write_text("x")
    (root / "README.md").write_text("x")
    (root / ".hidden").write_text("x")
    (root / "a[b.txt").write_text("x")
    for skipped in ("node_modules", ".git"):
        (root / skipped).mkdir()
        (root / skipped / "junk.txt").write_text("x")
    return root


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))
    return TestClient(create_app(settings=Settings.load_config()))


def test_empty_query_lists_files_skipping_skipped_dirs(client, workspace):
    response = client.get(
        "/api/workspace/files", params={"workspace_dir": str(workspace)}
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert "src/main.ts" in items
    assert "src/components/Button.tsx" in items
    assert "README.md" in items
    assert ".hidden" in items
    assert all("node_modules" not in item and ".git" not in item for item in items)
    assert all(not Path(workspace, item).is_dir() for item in items)


def test_query_filters_by_substring_and_partial_path(client, workspace):
    by_name = client.get(
        "/api/workspace/files",
        params={"workspace_dir": str(workspace), "q": "Button"},
    )
    assert by_name.status_code == 200
    assert by_name.json()["items"] == ["src/components/Button.tsx"]

    by_path = client.get(
        "/api/workspace/files",
        params={"workspace_dir": str(workspace), "q": "src/comp"},
    )
    assert by_path.status_code == 200
    assert by_path.json()["items"] == ["src/components/Button.tsx"]


def test_limit_caps_results(client, workspace):
    response = client.get(
        "/api/workspace/files",
        params={"workspace_dir": str(workspace), "limit": 2},
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 2
    assert (
        client.get(
            "/api/workspace/files",
            params={"workspace_dir": str(workspace), "limit": 0},
        ).status_code
        == 422
    )


def test_missing_or_non_directory_workspace_is_400(client, workspace, tmp_path):
    assert client.get("/api/workspace/files").status_code == 400
    assert (
        client.get(
            "/api/workspace/files",
            params={"workspace_dir": str(tmp_path / "does-not-exist")},
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/workspace/files",
            params={"workspace_dir": str(workspace / "README.md")},
        ).status_code
        == 400
    )


def test_metachar_query_matches_literally_without_error(client, workspace):
    response = client.get(
        "/api/workspace/files",
        params={"workspace_dir": str(workspace), "q": "["},
    )
    assert response.status_code == 200
    assert response.json()["items"] == ["a[b.txt"]

    star = client.get(
        "/api/workspace/files",
        params={"workspace_dir": str(workspace), "q": "*"},
    )
    assert star.status_code == 200
    assert star.json()["items"] == []
