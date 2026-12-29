"""Oversize plain-text files are refused by read/edit/overwrite-write."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from nova.tools.edit import edit as edit_tool
from nova.tools.file_ledger import clear_for_tests
from nova.tools.read import read as read_tool
from nova.tools.write import write as write_tool

_LIMIT = 100


@pytest.fixture(autouse=True)
def _clean_ledger() -> None:
    """The ledger is process-global; no test may inherit another's entries."""
    clear_for_tests()
    yield
    clear_for_tests()


def _patch(monkeypatch: pytest.MonkeyPatch, module_name: str) -> None:
    # importlib: ``nova.tools`` re-exports the tool functions, shadowing the
    # submodule attributes, so attribute access on the package is unreliable.
    module = importlib.import_module(module_name)
    monkeypatch.setattr(module, "MAX_TEXT_READ_BYTES", _LIMIT)


@pytest.mark.asyncio
async def test_read_oversize_text_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, "nova.tools.read")
    target = tmp_path / "big.txt"
    target.write_text("secret-" + "x" * _LIMIT, encoding="utf-8")

    result = await read_tool(filePath=str(target))

    assert not result.success
    assert "too large" in result.content
    assert str(_LIMIT) in result.content
    assert "secret-" not in result.content


@pytest.mark.asyncio
async def test_read_text_at_limit_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, "nova.tools.read")
    target = tmp_path / "exact.txt"
    target.write_text("x" * _LIMIT, encoding="utf-8")

    result = await read_tool(filePath=str(target))

    assert result.success, result.content
    assert "x" * _LIMIT in result.content


@pytest.mark.asyncio
async def test_edit_oversize_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, "nova.tools.edit")
    target = tmp_path / "big.txt"
    original = "old-" + "x" * _LIMIT
    target.write_text(original, encoding="utf-8")

    result = await edit_tool(filePath=str(target), oldString="old-", newString="new-")

    assert not result.success
    assert "File too large to edit" in result.content
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_write_over_oversize_existing_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, "nova.tools.write")
    target = tmp_path / "big.txt"
    original = "x" * (_LIMIT + 1)
    target.write_text(original, encoding="utf-8")

    result = await write_tool(content="replacement", filePath=str(target))

    assert not result.success
    assert "too large to overwrite" in result.content
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_write_new_file_is_not_size_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch(monkeypatch, "nova.tools.write")
    target = tmp_path / "new.txt"
    content = "y" * (_LIMIT + 50)

    result = await write_tool(content=content, filePath=str(target))

    assert result.success, result.content
    assert target.read_text(encoding="utf-8") == content
