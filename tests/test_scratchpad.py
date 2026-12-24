"""Per-session scratchpad: paths, manifest, sweep, wiring and fail-open."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from novakit.llm.provider import Done, TextDelta

from nova import scratchpad
from nova.scratchpad import (
    delete_scratchpad,
    ensure_scratchpad,
    get_current_scratchpad,
    scratchpad_dir,
    scratchpad_env,
    scratchpad_manifest,
    scratchpad_usage_bytes,
    set_current_scratchpad,
    sweep_old_scratchpads,
)
from nova.tools.shell.backends.local import LocalBackend
from nova.tools.tool_policy import ToolPolicy, is_managed_path


@pytest.fixture(autouse=True)
def _base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "scratch-base"
    monkeypatch.setenv("NOVA_SCRATCHPAD_BASE", str(base))
    scratchpad._last_sweep_epoch = 0.0
    set_current_scratchpad(None)
    yield base
    set_current_scratchpad(None)


def test_dir_rejects_empty_and_traversal_ids(_base: Path) -> None:
    assert scratchpad_dir("") is None
    assert scratchpad_dir("../evil") is None
    assert scratchpad_dir("a/b") is None
    assert scratchpad_dir("ok_ID-1") == _base / "ok_ID-1"
    assert ensure_scratchpad("../evil") is None
    assert not (_base.parent / "evil").exists()


def test_ensure_creates_directory(_base: Path) -> None:
    directory = ensure_scratchpad("s1")
    assert directory == _base / "s1"
    assert directory is not None and directory.is_dir()


def test_ensure_fails_open_when_base_is_a_file(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    os.environ["NOVA_SCRATCHPAD_BASE"] = str(blocker)
    assert ensure_scratchpad("s1") is None


def test_manifest_lists_names_sizes_and_dirs(_base: Path) -> None:
    directory = ensure_scratchpad("s1")
    assert directory is not None
    (directory / "a.txt").write_text("hello", encoding="utf-8")
    (directory / "sub").mkdir()
    manifest = scratchpad_manifest("s1")
    assert "- a.txt (5 bytes)" in manifest
    assert "- sub <dir>" in manifest
    assert manifest.endswith("- total: 5 bytes")


def test_manifest_empty_and_truncated(_base: Path) -> None:
    assert scratchpad_manifest("missing") == ""
    directory = ensure_scratchpad("s1")
    assert directory is not None
    assert scratchpad_manifest("s1") == ""
    for index in range(25):
        (directory / f"f{index:02d}.txt").write_text("x", encoding="utf-8")
    lines = scratchpad_manifest("s1").splitlines()
    # 20 listed entries plus the trailing total line.
    assert len(lines) == 21
    assert lines[0].startswith("- f00.txt")
    assert lines[-1] == "- total: 25 bytes"


def test_sweep_removes_only_old_directories(_base: Path) -> None:
    old = _base / "old"
    new = _base / "new"
    old.mkdir(parents=True)
    new.mkdir()
    old_time = time.time() - 31 * 86400
    os.utime(old, (old_time, old_time))
    assert sweep_old_scratchpads() == 1
    assert not old.exists()
    assert new.exists()


def test_sweep_missing_base_is_zero(_base: Path) -> None:
    assert sweep_old_scratchpads() == 0


def test_delete_removes_directory(_base: Path) -> None:
    directory = ensure_scratchpad("s1")
    assert directory is not None
    delete_scratchpad("s1")
    assert not directory.exists()
    delete_scratchpad("../evil")  # rejected quietly


def test_contextvar_roundtrip(_base: Path) -> None:
    assert get_current_scratchpad() is None
    assert set_current_scratchpad("s1") == str(_base / "s1")
    assert get_current_scratchpad() == str(_base / "s1")
    assert scratchpad_env() == {"NOVA_SCRATCHPAD": str(_base / "s1")}
    assert set_current_scratchpad(None) is None
    assert scratchpad_env() == {}


def test_scratchpad_path_is_managed_but_sensitive_still_asks(_base: Path) -> None:
    target = _base / "s1" / "notes.txt"
    assert is_managed_path(target)
    policy = ToolPolicy()
    workspace = str(_base.parent / "ws")
    assert policy.effect_for_call("write", {"filePath": str(target)}, workspace) == "allow"
    secret = _base / "s1" / ".env"
    assert (
        policy.effect_for_call("write", {"filePath": str(secret)}, workspace) == "ask"
    )


def test_prompt_advertises_scratchpad_only_with_session(_base: Path) -> None:
    # Imported here: builder-first import order hits a pre-existing cycle.
    from nova.prompt.builder import PromptBuilder, PromptConfig

    builder = PromptBuilder(PromptConfig(workspace_dir=str(_base.parent)))
    with_session = builder.build(session_id="s1")
    assert f"`{_base / 's1'}`" in with_session
    assert "durable deliverables belong in the project" in with_session
    assert "## Scratchpad" not in builder.build()


class _FixedLLM:
    """Fake provider returning a summary that never mentions filenames."""

    async def chat_stream(self, messages, model="m", tools=None, **kwargs):
        yield TextDelta(content="fixed summary")
        yield Done(content="fixed summary")


async def _seed_compaction_db():
    from novakit.session.models import NewMessage

    from nova.db.in_memory.repository import InMemoryRepository
    from nova.session.manager import SessionContext

    repository = InMemoryRepository()
    session = SessionContext.create()
    await repository.save_session(session)
    for index in range(4):
        await repository.add_message(
            NewMessage(
                session_id=session.id,
                role="user" if index % 2 == 0 else "assistant",
                content=f"message {index}",
            )
        )
    return repository, session.id


@pytest.mark.asyncio
async def test_compaction_summary_carries_manifest_without_model_help(
    _base: Path,
) -> None:
    from nova.agent.compaction.messages import is_summary
    from nova.agent.compaction.orchestrator import compact

    repository, session_id = await _seed_compaction_db()
    directory = ensure_scratchpad(session_id)
    assert directory is not None
    (directory / "keepme.txt").write_text("data", encoding="utf-8")

    assert await compact(session_id, repository, _FixedLLM(), split_index=2)

    stored = await repository.get_messages(session_id)
    summaries = [message for message in stored if is_summary(message)]
    assert len(summaries) == 1
    content = summaries[0].content
    assert content.startswith("[Previous conversation summary]\nfixed summary")
    assert content.endswith(
        "Session scratchpad files (survive compaction):\n"
        "- keepme.txt (4 bytes)\n"
        "- total: 4 bytes\n"
        "---"
    )


@pytest.mark.asyncio
async def test_manifest_store_leaves_content_alone_without_scratchpad(
    _base: Path,
) -> None:
    from nova.agent.compaction.orchestrator import _ManifestSummaryStore

    captured: dict[str, str] = {}

    class _Inner:
        async def add_summary(self, session_id, content, time_created):
            captured["content"] = content
            return content

    await _ManifestSummaryStore(_Inner()).add_summary("missing", "plain", 7)  # type: ignore[arg-type]
    assert captured["content"] == "plain"


def _patch_scratchpad_settings(monkeypatch: pytest.MonkeyPatch, **overrides) -> None:
    from types import SimpleNamespace

    from nova.settings import ScratchpadSettings

    values = {"enabled": True, "warn_bytes": 1_000_000_000}
    values.update(overrides)
    fake = SimpleNamespace(scratchpad=ScratchpadSettings(**values))
    monkeypatch.setattr("nova.settings.get_settings", lambda: fake)


def test_disabled_scratchpad_ensure_and_manifest(
    _base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_scratchpad_settings(monkeypatch, enabled=False)
    assert ensure_scratchpad("s1") is None
    assert scratchpad_manifest("s1") == ""


def test_disabled_scratchpad_prompt_section_disappears(
    _base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nova.prompt.builder import PromptBuilder, PromptConfig

    _patch_scratchpad_settings(monkeypatch, enabled=False)
    builder = PromptBuilder(PromptConfig(workspace_dir=str(_base.parent)))
    assert "## Scratchpad" not in builder.build(session_id="s1")


def test_delete_scratchpad_ignores_enabled_switch(
    _base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = ensure_scratchpad("s1")
    assert directory is not None and directory.is_dir()
    _patch_scratchpad_settings(monkeypatch, enabled=False)
    delete_scratchpad("s1")
    assert not directory.exists()


def test_usage_bytes_walks_subdirectories(_base: Path) -> None:
    directory = ensure_scratchpad("s1")
    assert directory is not None
    (directory / "a.txt").write_text("12345", encoding="utf-8")
    nested = directory / "sub"
    nested.mkdir()
    (nested / "b.txt").write_text("123", encoding="utf-8")
    assert scratchpad_usage_bytes("s1") == 8
    assert scratchpad_usage_bytes("missing") == 0
    assert scratchpad_usage_bytes("../evil") == 0


def test_over_capacity_warns_once_per_sweep_window(
    _base: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    _patch_scratchpad_settings(monkeypatch, warn_bytes=3)
    directory = _base / "s1"
    directory.mkdir(parents=True)
    (directory / "big.txt").write_text("12345", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="nova.scratchpad"):
        assert ensure_scratchpad("s1") == directory
        first = list(caplog.records)
        caplog.clear()
        assert ensure_scratchpad("s1") == directory

    assert len(first) == 1
    assert "soft warning threshold" in first[0].getMessage()
    assert caplog.records == []


async def _fork_service():
    from nova.db.in_memory.repository import InMemoryRepository
    from nova.server.request_registry import RequestRegistry
    from nova.server.session_service import SessionService
    from nova.session.manager import SessionContext
    from nova.settings import Settings

    repository = InMemoryRepository()
    session = SessionContext.create()
    await repository.save_session(session)
    service = SessionService(
        settings=Settings.load_config(),
        data_source=repository,
        request_registry=RequestRegistry(),
    )
    return service, session.id


@pytest.mark.asyncio
async def test_fork_copies_scratchpad(_base: Path) -> None:
    service, session_id = await _fork_service()
    directory = ensure_scratchpad(session_id)
    assert directory is not None
    (directory / "keep.txt").write_text("data", encoding="utf-8")
    (directory / "sub").mkdir()
    (directory / "sub" / "note.txt").write_text("hi", encoding="utf-8")

    forked = await service.fork_session(session_id)

    copied = _base / str(forked["session_id"])
    assert (copied / "keep.txt").read_text(encoding="utf-8") == "data"
    assert (copied / "sub" / "note.txt").read_text(encoding="utf-8") == "hi"


@pytest.mark.asyncio
async def test_fork_without_scratchpad_still_succeeds(_base: Path) -> None:
    service, session_id = await _fork_service()

    forked = await service.fork_session(session_id)

    assert forked["session_id"] != session_id
    assert not (_base / str(forked["session_id"])).exists()


@pytest.mark.asyncio
async def test_fork_survives_scratchpad_copy_failure(
    _base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, session_id = await _fork_service()
    directory = ensure_scratchpad(session_id)
    assert directory is not None
    (directory / "keep.txt").write_text("data", encoding="utf-8")

    def _boom(*args, **kwargs):
        raise OSError("copy failed")

    monkeypatch.setattr("nova.server.session_service.shutil.copytree", _boom)

    forked = await service.fork_session(session_id)
    assert forked["session_id"] != session_id


def test_local_backend_exports_scratchpad_env(_base: Path) -> None:
    set_current_scratchpad("s1")
    prepared = LocalBackend().prepare("echo hi", "/tmp")
    assert prepared.environment is not None
    assert prepared.environment["NOVA_SCRATCHPAD"] == str(_base / "s1")
    # Full parent env is preserved, not just PATH.
    assert "PATH" in prepared.environment


def test_local_backend_env_absent_without_context(_base: Path) -> None:
    prepared = LocalBackend().prepare("echo hi", "/tmp")
    assert prepared.environment is None
