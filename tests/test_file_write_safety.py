"""Read-then-write ledger, stale-write refusal, atomic writes, BOM."""

from __future__ import annotations

import codecs
import hashlib
import os
import stat
import sys
from pathlib import Path

import pytest

from nova.tools.file_ledger import (
    atomic_write_text,
    clear_for_tests,
    ledger_entry,
)
from nova.tools.read import read as read_tool
from nova.tools.write import write as write_tool


@pytest.fixture(autouse=True)
def _clean_ledger():
    """The ledger is process-global; no test may inherit another's entries."""
    clear_for_tests()
    yield
    clear_for_tests()


def _tmp_residue(root: Path) -> list[Path]:
    return list(root.rglob("*.nova-tmp-*"))


# -- write -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_write_creates_a_new_file_without_reading(tmp_path) -> None:
    target = tmp_path / "new.txt"

    result = await write_tool(content="fresh\n", filePath=str(target))

    assert result.success, result.content
    assert target.read_text(encoding="utf-8") == "fresh\n"
    assert ledger_entry(target) is not None
    assert ledger_entry(target).complete


@pytest.mark.asyncio
async def test_write_refuses_to_overwrite_a_file_never_read(tmp_path) -> None:
    target = tmp_path / "existing.txt"
    target.write_text("original\n", encoding="utf-8")

    result = await write_tool(content="replaced\n", filePath=str(target))

    assert not result.success
    assert "read" in result.content
    assert target.read_text(encoding="utf-8") == "original\n"


@pytest.mark.asyncio
async def test_write_overwrites_after_a_complete_read(tmp_path) -> None:
    target = tmp_path / "existing.txt"
    target.write_text("original\nsecond\n", encoding="utf-8")
    fetched = await read_tool(filePath=str(target))
    assert fetched.success, fetched.content

    result = await write_tool(content="replaced\n", filePath=str(target))

    assert result.success, result.content
    assert target.read_text(encoding="utf-8") == "replaced\n"


@pytest.mark.asyncio
async def test_write_refuses_after_only_a_windowed_read(tmp_path) -> None:
    target = tmp_path / "existing.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")
    fetched = await read_tool(filePath=str(target), offset=2)
    assert fetched.success, fetched.content
    assert ledger_entry(target) is not None
    assert not ledger_entry(target).complete

    result = await write_tool(content="replaced\n", filePath=str(target))

    assert not result.success
    assert "read" in result.content
    assert target.read_text(encoding="utf-8") == "one\ntwo\nthree\n"


@pytest.mark.asyncio
async def test_windowed_read_does_not_downgrade_a_complete_entry(
    tmp_path,
) -> None:
    """A slice of a file already read in full must not revoke that read."""
    target = tmp_path / "existing.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")
    await read_tool(filePath=str(target))
    await read_tool(filePath=str(target), limit=1)

    result = await write_tool(content="replaced\n", filePath=str(target))

    assert result.success, result.content


@pytest.mark.asyncio
async def test_write_refuses_when_the_file_changed_on_disk(tmp_path) -> None:
    target = tmp_path / "existing.txt"
    target.write_text("as read\n", encoding="utf-8")
    await read_tool(filePath=str(target))
    target.write_text("changed elsewhere\n", encoding="utf-8")

    result = await write_tool(content="replaced\n", filePath=str(target))

    assert not result.success
    assert "changed on disk" in result.content
    assert target.read_text(encoding="utf-8") == "changed elsewhere\n"


# -- edit ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_edit_refuses_when_the_file_changed_on_disk(tmp_path) -> None:
    from nova.tools.edit import edit as edit_tool

    target = tmp_path / "existing.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")
    await read_tool(filePath=str(target))
    target.write_text("alpha\nCHANGED\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target), oldString="CHANGED", newString="gamma"
    )

    assert not result.success
    assert "changed on disk" in result.content
    assert target.read_text(encoding="utf-8") == "alpha\nCHANGED\n"


@pytest.mark.asyncio
async def test_edit_without_any_ledger_entry_still_works(tmp_path) -> None:
    """edit re-reads under its lock, so no prior read is required of it."""
    from nova.tools.edit import edit as edit_tool

    target = tmp_path / "existing.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")

    result = await edit_tool(filePath=str(target), oldString="beta", newString="gamma")

    assert result.success, result.content
    assert target.read_text(encoding="utf-8") == "alpha\ngamma\n"


@pytest.mark.asyncio
async def test_edit_updates_the_ledger_for_the_next_write(tmp_path) -> None:
    from nova.tools.edit import edit as edit_tool

    target = tmp_path / "existing.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")
    edited = await edit_tool(filePath=str(target), oldString="beta", newString="gamma")
    assert edited.success, edited.content

    entry = ledger_entry(target)
    assert entry is not None
    assert entry.complete
    assert entry.sha256 == hashlib.sha256(target.read_bytes()).hexdigest()

    # No re-read needed: the ledger vouches for the post-edit bytes.
    result = await write_tool(content="rewritten\n", filePath=str(target))

    assert result.success, result.content
    assert target.read_text(encoding="utf-8") == "rewritten\n"


# -- atomic write ----------------------------------------------------------


def test_atomic_write_into_a_missing_directory_raises_cleanly(tmp_path) -> None:
    target = tmp_path / "missing" / "file.txt"

    with pytest.raises(FileNotFoundError):
        atomic_write_text(target, "data\n")

    assert not target.exists()
    assert _tmp_residue(tmp_path) == []


def test_atomic_write_failure_leaves_the_original_intact(tmp_path, monkeypatch) -> None:
    target = tmp_path / "file.txt"
    target.write_text("original\n", encoding="utf-8")

    def _boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", _boom)

    with pytest.raises(OSError, match="simulated replace failure"):
        atomic_write_text(target, "replaced\n")

    assert target.read_text(encoding="utf-8") == "original\n"
    assert _tmp_residue(tmp_path) == []


def test_atomic_write_leaves_no_temp_residue(tmp_path) -> None:
    target = tmp_path / "file.txt"

    atomic_write_text(target, "data\n")

    assert target.read_text(encoding="utf-8") == "data\n"
    assert _tmp_residue(tmp_path) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes only")
def test_atomic_write_preserves_the_existing_mode(tmp_path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("original\n", encoding="utf-8")
    os.chmod(target, 0o640)

    atomic_write_text(target, "replaced\n")

    assert target.read_text(encoding="utf-8") == "replaced\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640


# -- BOM -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_write_overwrite_preserves_a_utf8_bom(tmp_path) -> None:
    target = tmp_path / "bom.txt"
    target.write_bytes(codecs.BOM_UTF8 + b"first\nsecond\n")
    await read_tool(filePath=str(target))

    result = await write_tool(content="first\nother\n", filePath=str(target))

    assert result.success, result.content
    data = target.read_bytes()
    assert data.startswith(codecs.BOM_UTF8)
    assert data[len(codecs.BOM_UTF8) :] == b"first\nother\n"


@pytest.mark.asyncio
async def test_write_overwrite_adds_no_bom_to_a_plain_file(tmp_path) -> None:
    target = tmp_path / "plain.txt"
    target.write_text("first\n", encoding="utf-8")
    await read_tool(filePath=str(target))

    result = await write_tool(content="replaced\n", filePath=str(target))

    assert result.success, result.content
    assert not target.read_bytes().startswith(codecs.BOM_UTF8)


@pytest.mark.asyncio
async def test_edit_preserves_a_utf8_bom(tmp_path) -> None:
    """The BOM decodes to a leading U+FEFF that edit carries through."""
    from nova.tools.edit import edit as edit_tool

    target = tmp_path / "bom.txt"
    target.write_bytes(codecs.BOM_UTF8 + b"alpha\nbeta\n")

    result = await edit_tool(filePath=str(target), oldString="beta", newString="gamma")

    assert result.success, result.content
    data = target.read_bytes()
    assert data.startswith(codecs.BOM_UTF8)
    assert data[len(codecs.BOM_UTF8) :] == b"alpha\ngamma\n"
