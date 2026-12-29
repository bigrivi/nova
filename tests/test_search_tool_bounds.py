"""Search tools stay bounded and off the event loop.

Regression for the ``nova web`` freeze: grep/glob scanned synchronously on
the event-loop thread with no cap, so a search over ``/`` or a home directory
blocked every HTTP route and could exhaust memory. These cases pin the
bounds by monkeypatching the module constants to tiny values instead of
creating huge trees.
"""

from __future__ import annotations

import sys

import pytest
from novakit.llm import ToolResult

from nova.tools.glob import glob
from nova.tools.grep import grep

# ``nova.tools`` re-exports the tool functions under the module names, so the
# modules themselves are reached through sys.modules.
glob_module = sys.modules["nova.tools.glob"]
grep_module = sys.modules["nova.tools.grep"]


@pytest.mark.asyncio
async def test_grep_skips_vendored_directories(tmp_path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("needle = 1\n", encoding="utf-8")
    vendored = tmp_path / "node_modules" / "pkg"
    vendored.mkdir(parents=True)
    (vendored / "b.js").write_text("needle = 2\n", encoding="utf-8")

    result = await grep(pattern="needle", path=str(tmp_path))

    assert isinstance(result, ToolResult)
    assert result.success, result.content
    assert "src/a.py" in result.content
    assert "node_modules" not in result.content
    assert "Found 1 matches" in result.content


@pytest.mark.asyncio
async def test_grep_include_still_filters_by_extension(tmp_path, monkeypatch) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("needle = 1\n", encoding="utf-8")
    (tmp_path / "src" / "b.txt").write_text("needle = 2\n", encoding="utf-8")

    result = await grep(pattern="needle", path=str(tmp_path), include="*.py")

    assert result.success, result.content
    assert "a.py" in result.content
    assert "b.txt" not in result.content


@pytest.mark.asyncio
async def test_grep_skips_files_over_the_size_cap(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(grep_module, "_MAX_FILE_BYTES", 10)
    (tmp_path / "small.txt").write_text("needle\n", encoding="utf-8")
    (tmp_path / "big.txt").write_text("needle\n" + "x" * 64 + "\n", encoding="utf-8")

    result = await grep(pattern="needle", path=str(tmp_path))

    assert result.success, result.content
    assert "small.txt" in result.content
    assert "big.txt" not in result.content


def test_search_deadline_matches_the_30_second_budget() -> None:
    assert grep_module._DEADLINE_SECONDS == 30.0
    assert glob_module._DEADLINE_SECONDS == 30.0


@pytest.mark.asyncio
async def test_grep_deadline_fails_with_timeout_message(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(grep_module, "_DEADLINE_SECONDS", 0.0)
    (tmp_path / "a.py").write_text("needle = 1\n", encoding="utf-8")

    result = await grep(pattern="needle", path=str(tmp_path))

    assert isinstance(result, ToolResult)
    assert result.success is False
    assert "timed out after 0 seconds" in result.content
    assert "needle = 1" not in result.content


@pytest.mark.asyncio
async def test_glob_deadline_fails_with_timeout_message(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(glob_module, "_DEADLINE_SECONDS", 0.0)
    (tmp_path / "a.py").write_text("x\n", encoding="utf-8")

    result = await glob(pattern="*.py", path=str(tmp_path))

    assert isinstance(result, ToolResult)
    assert result.success is False
    assert "timed out after 0 seconds" in result.content


@pytest.mark.asyncio
async def test_grep_file_cap_keeps_hits_found_so_far(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(grep_module, "_MAX_FILES", 1)
    (tmp_path / "a.py").write_text("needle = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("needle = 2\n", encoding="utf-8")

    result = await grep(pattern="needle", path=str(tmp_path))

    assert result.success, result.content
    assert "Found 1 matches" in result.content
    assert "a.py" in result.content
    assert "b.py" not in result.content
    assert "search stopped at 1 files" in result.content


@pytest.mark.asyncio
async def test_grep_missing_path_returns_no_matches(tmp_path) -> None:
    result = await grep(pattern="needle", path=str(tmp_path / "missing"))

    assert isinstance(result, ToolResult)
    assert result.success, result.content
    assert "No matches found" in result.content


@pytest.mark.asyncio
async def test_glob_scan_cap_returns_partial_result_with_note(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(glob_module, "_MAX_SCANNED", 2)
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")

    result = await glob(pattern="*.py", path=str(tmp_path))

    assert isinstance(result, ToolResult)
    assert result.success, result.content
    assert "Found 2 files" in result.content
    assert "search stopped at 2 files" in result.content
    shown = [line for line in result.content.splitlines() if line.endswith(".py")]
    assert len(shown) == 2
