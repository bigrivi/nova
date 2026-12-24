"""Fuzzy fallback cascade of the edit tool after an exact miss."""

from __future__ import annotations

from pathlib import Path

import pytest

from nova.tools.edit import edit as edit_tool
from nova.tools.file_ledger import clear_for_tests
from nova.tools.write import write as write_tool


@pytest.fixture(autouse=True)
def _clean_ledger():
    """The ledger is process-global; no test may inherit another's entries."""
    clear_for_tests()
    yield
    clear_for_tests()


@pytest.mark.asyncio
async def test_exact_match_wins_over_fuzzy_and_has_no_suffix(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("foo   \nbar\nfoo\nbar\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target), oldString="foo\nbar", newString="baz\nqux"
    )

    assert result.success, result.content
    assert "(matched by" not in result.content
    assert target.read_text(encoding="utf-8") == "foo   \nbar\nbaz\nqux\n"


@pytest.mark.asyncio
async def test_line_trimmed_ignores_trailing_whitespace(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha   \nbeta\t \ngamma\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target), oldString="alpha\nbeta", newString="ALPHA\nBETA"
    )

    assert result.success, result.content
    assert "(matched by line-trimmed)" in result.content
    assert target.read_text(encoding="utf-8") == "ALPHA\nBETA\ngamma\n"


@pytest.mark.asyncio
async def test_whitespace_normalized_collapses_internal_runs(
    tmp_path: Path,
) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha   beta\tgamma\nsecond   line\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target),
        oldString="alpha beta gamma\nsecond line",
        newString="REPLACED",
    )

    assert result.success, result.content
    assert "(matched by whitespace-normalized)" in result.content
    assert target.read_text(encoding="utf-8") == "REPLACED\n"


@pytest.mark.asyncio
async def test_indentation_flexible_reindents_replacement(
    tmp_path: Path,
) -> None:
    target = tmp_path / "file.txt"
    target.write_text("def f():\n    x = 1\n    y = 2\n    z = 3\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target),
        oldString="x = 1\ny = 2",
        newString="  x = 10\n  y = 20\n\n  w = 30",
    )

    assert result.success, result.content
    assert "(matched by indentation-flexible)" in result.content
    assert target.read_text(encoding="utf-8") == (
        "def f():\n    x = 10\n    y = 20\n\n    w = 30\n    z = 3\n"
    )


@pytest.mark.asyncio
async def test_smart_punctuation_folds_for_matching(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text(
        "say \u201chello\u201d \u2014 done\u2026\nnext\n", encoding="utf-8"
    )

    result = await edit_tool(
        filePath=str(target),
        oldString='say "hello" - done...\nnext',
        newString='say "bye" - done...\nnext',
    )

    assert result.success, result.content
    assert "(matched by" in result.content
    assert target.read_text(encoding="utf-8") == 'say "bye" - done...\nnext\n'


@pytest.mark.asyncio
async def test_ambiguous_fuzzy_match_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    original = "alpha   \nbeta\nalpha \nbeta\n"
    target.write_text(original, encoding="utf-8")

    result = await edit_tool(
        filePath=str(target), oldString="alpha\nbeta", newString="X"
    )

    assert not result.success
    assert "2" in result.content
    assert "line-trimmed" in result.content
    assert "replaceAll=true" in result.content
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_ambiguous_fuzzy_match_with_replace_all(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha   \nbeta\nalpha \nbeta\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target), oldString="alpha\nbeta", newString="X", replaceAll=True
    )

    assert result.success, result.content
    assert "(matched by line-trimmed)" in result.content
    assert target.read_text(encoding="utf-8") == "X\nX\n"


@pytest.mark.asyncio
async def test_no_fuzzy_match_keeps_not_found_error(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha\nbeta\n", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target), oldString="gamma\ndelta", newString="X"
    )

    assert not result.success
    assert (
        result.content
        == "oldString not found. Ensure exact match including whitespace and indentation."
    )
    assert target.read_text(encoding="utf-8") == "alpha\nbeta\n"


@pytest.mark.asyncio
async def test_fuzzy_match_preserves_crlf(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_bytes(b"alpha   \r\nbeta\r\n")

    result = await edit_tool(
        filePath=str(target), oldString="alpha\nbeta", newString="ALPHA\nBETA"
    )

    assert result.success, result.content
    assert target.read_bytes() == b"ALPHA\r\nBETA\r\n"


@pytest.mark.asyncio
async def test_fuzzy_match_on_file_without_trailing_newline(
    tmp_path: Path,
) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha   \nbeta", encoding="utf-8")

    result = await edit_tool(
        filePath=str(target),
        oldString="alpha\nbeta",
        newString="ALPHA\nBETA",
    )

    assert result.success, result.content
    assert "(matched by line-trimmed)" in result.content
    assert target.read_text(encoding="utf-8") == "ALPHA\nBETA\n"


@pytest.mark.asyncio
async def test_fuzzy_edit_updates_ledger_for_next_write(
    tmp_path: Path,
) -> None:
    target = tmp_path / "file.txt"
    target.write_text("alpha   \nbeta\n", encoding="utf-8")

    edited = await edit_tool(
        filePath=str(target), oldString="alpha\nbeta", newString="gamma\ndelta"
    )
    assert edited.success, edited.content

    # No re-read needed: the fuzzy edit went through the same ledgered write.
    result = await write_tool(content="rewritten\n", filePath=str(target))

    assert result.success, result.content
    assert target.read_text(encoding="utf-8") == "rewritten\n"
