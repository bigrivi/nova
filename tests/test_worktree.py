"""Managed worktree core, tools and the CLI ``-w`` helper (real git)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import pytest_asyncio
from novakit.session.models import Session

import nova.tools.worktree_tool as wt_tool
from nova.db.in_memory.repository import InMemoryRepository
from nova.settings import WorktreeSettings
from nova.tools.worktree_tool import enter_worktree, exit_worktree
from nova.worktree import (
    WorktreeError,
    branch_name_for,
    list_worktrees,
    prepare_worktree,
    remove_managed_worktree,
    validate_worktree_name,
    worktree_ahead_of,
    worktree_is_clean,
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "tracked.txt").write_text("tracked\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "initial")
    return root


@pytest.fixture()
def settings(tmp_path: Path) -> WorktreeSettings:
    return WorktreeSettings(base_ref="fresh", base_dir=str(tmp_path / "managed"))


def _commit(cwd: Path, name: str) -> None:
    (cwd / name).write_text("x\n")
    _git(cwd, "add", ".")
    _git(cwd, "commit", "-q", "-m", name)


# -- core: prepare -------------------------------------------------------


def test_prepare_fresh_without_remote_falls_back_to_head(
    repo: Path, settings: WorktreeSettings
):
    info = prepare_worktree(repo, "feat", settings)
    assert info.created is True
    assert info.base_ref_used == "HEAD"
    assert info.branch == "worktree-feat"
    assert info.path.is_dir()
    assert (info.path / "tracked.txt").read_text() == "tracked\n"
    assert info.path.parent.parent == Path(settings.base_dir)


def test_prepare_reuse_same_name(repo: Path, settings: WorktreeSettings):
    first = prepare_worktree(repo, "feat", settings)
    second = prepare_worktree(repo, "feat", settings)
    assert first.created is True
    assert second.created is False
    assert second.path == first.path


def test_prepare_copies_worktreeinclude_ignored_only(
    repo: Path, settings: WorktreeSettings
):
    (repo / ".gitignore").write_text(".env\nignored-dir/\n")
    (repo / ".worktreeinclude").write_text(
        "# secrets\n.env\nignored-dir/key.txt\ntracked.txt\n"
    )
    _git(repo, "add", ".gitignore", ".worktreeinclude", "tracked.txt")
    _git(repo, "commit", "-q", "-m", "includes")
    (repo / ".env").write_text("secret\n")
    (repo / "ignored-dir").mkdir()
    (repo / "ignored-dir" / "key.txt").write_text("key\n")

    info = prepare_worktree(repo, "feat", settings)
    assert (info.path / ".env").read_text() == "secret\n"
    assert (info.path / "ignored-dir" / "key.txt").read_text() == "key\n"
    # Tracked despite the pattern: comes from the checkout itself.
    assert (info.path / "tracked.txt").read_text() == "tracked\n"


def test_name_with_slash_flattens(repo: Path, settings: WorktreeSettings):
    info = prepare_worktree(repo, "feat/auth", settings)
    assert info.path.name == "feat+auth"
    assert info.branch == "worktree-feat+auth"
    assert branch_name_for("feat/auth") == "worktree-feat+auth"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "  ",
        "..",
        "a/../b",
        "a//b",
        "/abs",
        "trail/",
        "-flag",
        "a/-flag",
        "a\nb",
        ".",
    ],
)
def test_invalid_names_rejected(bad: str):
    with pytest.raises(WorktreeError):
        validate_worktree_name(bad)


def test_non_git_directory_raises(tmp_path: Path, settings: WorktreeSettings):
    with pytest.raises(WorktreeError):
        prepare_worktree(tmp_path, "feat", settings)


def test_list_worktrees(repo: Path, settings: WorktreeSettings):
    info = prepare_worktree(repo, "feat", settings)
    entries = list_worktrees(repo)
    assert len(entries) == 2
    by_branch = {entry.branch: entry for entry in entries}
    assert by_branch["worktree-feat"].path == info.path
    assert by_branch["main"].path == repo


# -- core: exit policy ----------------------------------------------------


def test_remove_clean_no_new_commits(repo: Path, settings: WorktreeSettings):
    info = prepare_worktree(repo, "feat", settings)
    sha = _git(info.path, "rev-parse", "HEAD")
    remove_managed_worktree(repo, "feat", discard=False, expected_baseline_sha=sha)
    assert not info.path.exists()
    result = subprocess.run(
        ["git", "show-ref", "--verify", "refs/heads/worktree-feat"],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0


def test_remove_dirty_refused_then_discard(repo: Path, settings: WorktreeSettings):
    info = prepare_worktree(repo, "feat", settings)
    sha = _git(info.path, "rev-parse", "HEAD")
    (info.path / "tracked.txt").write_text("dirty\n")
    assert worktree_is_clean(info.path) is False
    with pytest.raises(WorktreeError, match="uncommitted"):
        remove_managed_worktree(repo, "feat", discard=False, expected_baseline_sha=sha)
    assert info.path.exists()
    remove_managed_worktree(repo, "feat", discard=True, expected_baseline_sha=sha)
    assert not info.path.exists()


def test_remove_with_new_commits_refused(repo: Path, settings: WorktreeSettings):
    info = prepare_worktree(repo, "feat", settings)
    sha = _git(info.path, "rev-parse", "HEAD")
    _commit(info.path, "new.txt")
    assert worktree_ahead_of(info.path, sha) == 1
    with pytest.raises(WorktreeError, match="new commits"):
        remove_managed_worktree(repo, "feat", discard=False, expected_baseline_sha=sha)
    assert info.path.exists()


def test_remove_without_baseline_refused(repo: Path, settings: WorktreeSettings):
    prepare_worktree(repo, "feat", settings)
    with pytest.raises(WorktreeError, match="no baseline"):
        remove_managed_worktree(repo, "feat", discard=False, expected_baseline_sha=None)


# -- tools ----------------------------------------------------------------


@pytest_asyncio.fixture()
async def tool_env(repo: Path, settings: WorktreeSettings, monkeypatch):
    db = InMemoryRepository()
    await db.connect()
    await db.save_session(Session(id="s1", workspace_dir=str(repo)))
    wt_tool._BASELINES.clear()
    wt_tool._worktree_settings = lambda: settings  # type: ignore[misc]

    async def fake_source():
        return db

    monkeypatch.setattr(wt_tool, "_data_source", fake_source)
    yield db
    wt_tool._BASELINES.clear()
    await db.close()


@pytest.mark.asyncio
async def test_enter_moves_session_workspace(tool_env, repo: Path) -> None:
    result = await enter_worktree(name="feat", session_id="s1")
    assert result.success is True
    payload = json.loads(result.content)
    row = await tool_env.get_session("s1")
    assert row["workspace_dir"] == payload["path"]
    assert Path(payload["path"]).is_dir()


@pytest.mark.asyncio
async def test_double_enter_refused(tool_env) -> None:
    first = await enter_worktree(name="feat", session_id="s1")
    assert first.success is True
    second = await enter_worktree(name="other", session_id="s1")
    assert second.success is False
    assert "exit_worktree" in second.content


@pytest.mark.asyncio
async def test_exit_keep_restores_workspace(tool_env, repo: Path) -> None:
    entered = await enter_worktree(name="feat", session_id="s1")
    path = json.loads(entered.content)["path"]
    result = await exit_worktree(action="keep", session_id="s1")
    assert result.success is True
    row = await tool_env.get_session("s1")
    assert row["workspace_dir"] == str(repo)
    assert Path(path).is_dir()


@pytest.mark.asyncio
async def test_exit_remove_clean(tool_env) -> None:
    entered = await enter_worktree(name="feat", session_id="s1")
    path = Path(json.loads(entered.content)["path"])
    result = await exit_worktree(action="remove", session_id="s1")
    assert result.success is True
    assert not path.exists()
    row = await tool_env.get_session("s1")
    assert "s1" in row["id"]


@pytest.mark.asyncio
async def test_exit_without_record_refused(tool_env) -> None:
    result = await exit_worktree(action="keep", session_id="s1")
    assert result.success is False
    assert "No worktree baseline" in result.content
    bad = await exit_worktree(action="bogus", session_id="s1")
    assert bad.success is False


@pytest.mark.asyncio
async def test_enter_non_git_refused(tool_env, tmp_path: Path) -> None:
    await tool_env.set_session_workspace("s1", str(tmp_path))
    result = await enter_worktree(name="feat", session_id="s1")
    assert result.success is False


# -- tool visibility: read-only posture and sub-agents --------------------


async def _registry(is_sub_agent: bool, allowed_tools) -> set[str]:
    import tempfile

    from novakit.tools.registry import ToolRegistry

    from nova.agent.toolset import ToolsetBuilder
    from nova.skills.service import SkillService
    from nova.tools.approval import get_approval_manager

    registry = ToolRegistry()
    with tempfile.TemporaryDirectory() as tmp:
        builder = ToolsetBuilder(
            registry=registry,
            skill_service=SkillService(skills_dir=Path(tmp) / "skills"),
            approval=get_approval_manager(),
            is_sub_agent=is_sub_agent,
            allowed_tools=allowed_tools,
        )
        await builder.build()
    return set(registry.tools)


@pytest.mark.asyncio
async def test_worktree_tools_absent_under_read_only_posture() -> None:
    from nova.agent.posture import READ_ONLY_TOOLS

    names = await _registry(is_sub_agent=False, allowed_tools=READ_ONLY_TOOLS)
    assert "enter_worktree" not in names
    assert "exit_worktree" not in names


@pytest.mark.asyncio
async def test_worktree_tools_absent_for_sub_agent() -> None:
    names = await _registry(is_sub_agent=True, allowed_tools=None)
    assert "enter_worktree" not in names
    assert "exit_worktree" not in names
    primary = await _registry(is_sub_agent=False, allowed_tools=None)
    assert "enter_worktree" in primary
    assert "exit_worktree" in primary


# -- CLI helper ------------------------------------------------------------


def test_cli_prepare_helper(repo: Path, settings: WorktreeSettings, monkeypatch):
    from nova import __main__ as cli

    class FakeSettings:
        worktree = settings

    monkeypatch.setattr("nova.settings.get_settings", lambda: FakeSettings())
    path = cli._prepare_cli_worktree("feat", repo)
    assert path.is_dir()
    assert path.name == "feat"


def test_cli_prepare_helper_failure_exits(repo: Path, tmp_path: Path):
    from nova import __main__ as cli

    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(SystemExit):
        cli._prepare_cli_worktree("feat", plain)
