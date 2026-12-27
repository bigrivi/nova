"""PR comments: a fake `gh` on PATH stands in for the real process boundary."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nova.server.deps import get_session_service
from nova.server.routers.git import router

_LONG_BODY = "x" * 9000

_FAKE_GH = f"""#!{sys.executable}
import json
import os
import sys

mode = os.environ.get("FAKE_GH_MODE", "ok")
args = sys.argv[1:]

if args[:2] == ["pr", "view"]:
    if mode == "nopr":
        print("no pull request found for current branch", file=sys.stderr)
        print("second line must not leak", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{
        "number": 42,
        "title": "Fix the thing",
        "url": "https://github.com/owner/repo/pull/42",
        "state": "OPEN",
        "reviews": [
            {{"author": {{"login": "reviewer"}}, "body": "please fix",
              "state": "CHANGES_REQUESTED",
              "submittedAt": "2026-01-03T00:00:00Z",
              "url": "https://example.com/reviews/1"}},
        ],
        "comments": [
            {{"author": {{"login": "discusser"}}, "body": "second by date",
              "createdAt": "2026-01-02T00:00:00Z",
              "url": "https://example.com/comments/2"}},
            {{"author": {{"login": "undated"}}, "body": "no date",
              "url": "https://example.com/comments/3"}},
            {{"author": {{"login": "longwinded"}}, "body": {_LONG_BODY!r},
              "createdAt": "2026-01-04T00:00:00Z",
              "url": "https://example.com/comments/4"}},
        ],
    }}))
elif args[:2] == ["repo", "view"]:
    print("owner/repo")
elif args[:1] == ["api"]:
    if mode == "reviewfail":
        print("boom from api", file=sys.stderr)
        sys.exit(1)
    assert args[1] == "repos/owner/repo/pulls/42/comments", args
    assert "--paginate" in args, args
    print(json.dumps([
        {{"user": {{"login": "linereviewer"}}, "body": "at this line",
          "created_at": "2026-01-01T00:00:00Z", "path": "src/a.py",
          "line": 12, "original_line": 99,
          "html_url": "https://example.com/comments/1"}},
        {{"user": {{"login": "oldline"}}, "body": "outdated line",
          "path": "src/b.py", "original_line": 7,
          "html_url": "https://example.com/comments/5"}},
    ]))
else:
    print(f"unexpected gh argv: {{args}}", file=sys.stderr)
    sys.exit(2)
"""


class _StubService:
    def __init__(self, workspace: str | None, missing: bool = False):
        self._workspace = workspace
        self._missing = missing

    async def workspace_of(self, session_id: str) -> str | None:
        if self._missing:
            raise FileNotFoundError(f"Session {session_id} not found")
        return self._workspace


def _client(service: _StubService) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session_service] = lambda: service
    return TestClient(app)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    for args in (
        ("init",),
        ("config", "user.email", "t@example.com"),
        ("config", "user.name", "T"),
    ):
        subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    (root / "a.txt").write_text("one\n", encoding="utf-8")
    return root


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(_FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    import os

    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")
    return bindir


def _post(client: TestClient, session_id: str = "s1"):
    return client.post("/api/git/pr-comments", json={"session_id": session_id})


def test_merges_all_kinds_sorted_with_fields(repository, fake_gh):
    response = _post(_client(_StubService(str(repository))))

    assert response.status_code == 200
    body = response.json()
    assert body["number"] == 42
    assert body["title"] == "Fix the thing"
    assert body["review_comments_error"] == ""
    authors = [c["author"] for c in body["comments"]]
    assert authors == [
        "linereviewer",
        "discusser",
        "reviewer",
        "longwinded",
        "undated",
        "oldline",
    ]
    line_comment = body["comments"][0]
    assert line_comment["kind"] == "comment"
    assert line_comment["path"] == "src/a.py"
    assert line_comment["line"] == 12
    outdated = body["comments"][5]
    assert outdated["line"] == 7
    review = body["comments"][2]
    assert review["kind"] == "review"
    assert review["state"] == "CHANGES_REQUESTED"


def test_long_body_is_truncated_with_a_marker(repository, fake_gh):
    body = _post(_client(_StubService(str(repository)))).json()

    long_comment = next(c for c in body["comments"] if c["author"] == "longwinded")
    assert long_comment["body"].endswith("[truncated]")
    assert len(long_comment["body"]) < 9000
    assert body["truncated"] is True


def test_review_comments_failure_degrades(repository, fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "reviewfail")

    response = _post(_client(_StubService(str(repository))))

    assert response.status_code == 200
    body = response.json()
    assert body["review_comments_error"] == "boom from api"
    assert {c["author"] for c in body["comments"]} >= {"reviewer", "discusser"}


def test_missing_gh_is_a_conflict(repository, tmp_path, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    response = _post(_client(_StubService(str(repository))))

    assert response.status_code == 409
    assert "gh is not available" in response.json()["detail"]


def test_no_pr_for_branch_is_a_conflict(repository, fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_MODE", "nopr")

    response = _post(_client(_StubService(str(repository))))

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail == "no pull request found for current branch"


def test_unknown_session_is_not_found(fake_gh):
    response = _post(_client(_StubService(None, missing=True)), "nope")

    assert response.status_code == 404


def test_session_without_workspace_is_refused(fake_gh):
    response = _post(_client(_StubService(None)))

    assert response.status_code == 400
