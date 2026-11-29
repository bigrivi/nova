"""Service: whitelist gate, nested-call identity, path jail, budgets."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from novakit.llm.provider import ToolCall, ToolResult

from nova.code_mode.service import CodeModeService


class _Registry:
    def __init__(self, names: list[str]) -> None:
        self._names = names

    def list_tools(self) -> list[Any]:
        from types import SimpleNamespace

        return [
            SimpleNamespace(
                name=n, description=f"{n} tool", params_schema={"properties": {}}
            )
            for n in self._names
        ]

    def get(self, name: str) -> Any | None:
        from types import SimpleNamespace

        return (
            SimpleNamespace(name=name, description="", params_schema={})
            if name in self._names
            else None
        )


@pytest.fixture
def registry() -> _Registry:
    return _Registry(["read", "glob", "grep", "write", "code_mode"])


class FakeTurn:
    """Minimal turn_context: records nested calls, answers from a table."""

    def __init__(
        self, tool_call_id: str = "parent-1", table: dict[str, str] | None = None
    ) -> None:
        self.tool_call_id = tool_call_id
        self.table = table or {}
        self.calls: list[tuple[str, ToolCall, dict]] = []

    async def invoke_nested(
        self, parent_id: str, call: ToolCall, args: dict
    ) -> ToolResult:
        self.calls.append((parent_id, call, args))
        if call.name in self.table:
            return ToolResult(success=True, content=self.table[call.name])
        return ToolResult(success=False, content="", error="boom")


def _fake_runtime(seen: dict, reply: str = '"ok"') -> Any:
    async def run(code: str, host_functions: dict, limits: Any) -> str:
        seen.update(host_functions)
        return reply

    return run


async def _drive_foreign(coro_factory: Any) -> Any:
    """Drive one host call on a fresh loop in another thread, like ThreadWorker."""
    box: dict[str, Any] = {}

    def target() -> None:
        loop = asyncio.new_event_loop()
        try:
            box["result"] = loop.run_until_complete(coro_factory())
        except BaseException as exc:
            box["error"] = exc
        finally:
            loop.close()

    thread = threading.Thread(target=target)
    thread.start()
    await asyncio.to_thread(thread.join)
    if "error" in box:
        raise box["error"]
    return box.get("result")


@pytest.mark.asyncio
async def test_host_whitelist_exposes_only_allowed(
    registry: _Registry, tmp_path: Any, monkeypatch: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    await svc.execute("1", turn_context=FakeTurn())
    assert set(seen) == {
        "search_tools",
        "describe_tool",
        "read",
        "glob",
        "grep",
        "call_tool",
    }
    assert "write" not in svc._catalog
    assert "code_mode" not in svc._catalog


@pytest.mark.asyncio
async def test_search_describe_are_local(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    await svc.execute("1", turn_context=FakeTurn())
    hits = await seen["search_tools"]("rea")
    assert [h["name"] for h in hits] == ["read"]
    described = await seen["describe_tool"]("grep")
    assert described["name"] == "grep" and "schema" in described
    with pytest.raises(KeyError):
        await seen["describe_tool"]("write")


@pytest.mark.asyncio
async def test_nested_call_identity_and_budget(registry: _Registry) -> None:
    async def run(code: str, host_functions: dict, limits: Any) -> str:
        body = await host_functions["read"]({"filePath": "a.txt"})
        return json.dumps({"body": body})

    svc = CodeModeService(registry, runtime=run)
    turn = FakeTurn(tool_call_id="abc", table={"read": "file-bytes"})
    out = await svc.execute("await read({filePath: 'a.txt'})", turn_context=turn)
    assert out.success and json.loads(out.content) == {"body": "file-bytes"}
    parent_id, call, _ = turn.calls[0]
    assert parent_id == "abc"
    assert call.id == "abc:1" and call.name == "read"


@pytest.mark.asyncio
async def test_stable_uuid_parent_when_missing(registry: _Registry) -> None:
    async def run(code: str, host_functions: dict, limits: Any) -> str:
        await host_functions["read"]({"filePath": "a.txt"})
        await host_functions["read"]({"filePath": "b.txt"})
        return '"done"'

    svc = CodeModeService(registry, runtime=run)
    turn = FakeTurn(tool_call_id="", table={"read": "x"})
    await svc.execute("1", turn_context=turn)
    first, second = turn.calls[0][1].id, turn.calls[1][1].id
    assert first.split(":")[0] == second.split(":")[0] != ""
    assert (first, second) == (f"{first.split(':')[0]}:1", f"{first.split(':')[0]}:2")


@pytest.mark.asyncio
async def test_call_budget_rejected(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    turn = FakeTurn(table={"read": "x"})
    await svc.execute("1", turn_context=turn)
    for _ in range(50):
        await seen["read"]({"filePath": "a.txt"})
    assert len(turn.calls) == 50
    with pytest.raises(RuntimeError, match="budget"):
        await seen["read"]({"filePath": "a.txt"})


@pytest.mark.asyncio
async def test_path_escape_and_sensitive_rejected(
    registry: _Registry, tmp_path: Any, monkeypatch: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ws").mkdir()
    from nova.tools.workspace_context import set_active_workspace

    set_active_workspace(str(tmp_path / "ws"))
    try:
        seen: dict = {}
        svc = CodeModeService(registry, runtime=_fake_runtime(seen))
        await svc.execute("1", turn_context=FakeTurn())
        with pytest.raises(PermissionError):
            await seen["read"]({"filePath": "../outside.txt"})
        with pytest.raises(PermissionError):
            await seen["glob"]({"pattern": "/abs/*.py"})
        with pytest.raises(PermissionError):
            await seen["glob"]({"pattern": "../*.py"})
        with pytest.raises(PermissionError):
            await seen["glob"]({"pattern": "sub/../../*.py"})
        with pytest.raises(PermissionError):
            await seen["read"]({"filePath": str(tmp_path / ".env")})
        with pytest.raises(PermissionError):
            await seen["call_tool"]("write", {"filePath": "x.txt"})
        with pytest.raises(PermissionError):
            await seen["call_tool"]("nope", {})
    finally:
        set_active_workspace(None)


@pytest.mark.asyncio
async def test_denied_and_failed_become_catchable_errors(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    await svc.execute("1", turn_context=FakeTurn())
    with pytest.raises(RuntimeError, match="failed"):
        await seen["grep"]({"pattern": "x"})  # FakeTurn has no grep answer
    denied_turn = FakeTurn()

    async def deny(parent_id: str, call: ToolCall, args: dict) -> ToolResult:
        return ToolResult(success=False, denied=True, content="", error="nope")

    denied_turn.invoke_nested = deny  # type: ignore[method-assign]
    await svc.execute("1", turn_context=denied_turn)
    with pytest.raises(PermissionError, match="denied"):
        await seen["read"]({"filePath": "a.txt"})


@pytest.mark.asyncio
async def test_nested_callback_runs_on_main_loop(
    registry: _Registry, tmp_path: Any, monkeypatch: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("x")
    main_loop = asyncio.get_running_loop()
    main_thread = threading.current_thread()
    seen: dict[str, Any] = {}

    async def fake_invoke(parent_id: str, call: ToolCall, args: dict) -> ToolResult:
        seen["loop"] = asyncio.get_running_loop()
        seen["thread"] = threading.current_thread()
        seen["call"] = call
        return ToolResult(success=True, content="file-bytes")

    async def run(code: str, host_functions: dict, limits: Any) -> str:
        body = await _drive_foreign(
            lambda: host_functions["read"]({"filePath": "a.txt"})
        )
        return json.dumps({"body": body})

    turn = FakeTurn(tool_call_id="p0")
    turn.invoke_nested = fake_invoke  # type: ignore[method-assign]
    svc = CodeModeService(registry, runtime=run)
    out = await svc.execute("await read({filePath: 'a.txt'})", turn_context=turn)
    assert out.success and json.loads(out.content) == {"body": "file-bytes"}
    assert seen["loop"] is main_loop
    assert seen["thread"] is main_thread
    assert seen["call"].id == "p0:1"


@pytest.mark.asyncio
async def test_workspace_root_captured_on_main_loop(
    registry: _Registry, tmp_path: Any
) -> None:
    """Worker threads see no ContextVar: the guard must use the captured root."""
    from nova.tools.workspace_context import get_active_workspace, set_active_workspace

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "hello.txt").write_text("hi")
    set_active_workspace(str(ws))
    try:
        inside_ws = str(ws / "hello.txt")  # inside ws, outside the repo cwd
        in_cwd_only = str(Path.cwd() / "pyproject.toml")  # inside cwd, outside ws
        box: dict[str, Any] = {}

        async def peek() -> Any:
            return get_active_workspace()

        async def run(code: str, host_functions: dict, limits: Any) -> str:
            box["ctxvar"] = await _drive_foreign(peek)
            box["inside"] = await _drive_foreign(
                lambda: host_functions["read"]({"filePath": inside_ws})
            )
            try:
                await _drive_foreign(
                    lambda: host_functions["read"]({"filePath": in_cwd_only})
                )
                box["control"] = "passed"
            except PermissionError:
                box["control"] = "rejected"
            return '"done"'

        turn = FakeTurn(tool_call_id="ws0", table={"read": "hi"})
        svc = CodeModeService(registry, runtime=run)
        out = await svc.execute("1", turn_context=turn)
        assert out.success, out.error
        assert box["ctxvar"] is None
        assert box["inside"] == "hi"
        assert box["control"] == "rejected"
        assert turn.calls[0][1].id == "ws0:1"
    finally:
        set_active_workspace(None)


@pytest.mark.asyncio
async def test_final_output_returned_small(
    registry: _Registry, tmp_path: Any, monkeypatch: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    svc = CodeModeService(
        registry, runtime=_fake_runtime({}, reply=json.dumps({"n": 1}))
    )
    out = await svc.execute("40 + 2", turn_context=FakeTurn())
    assert out.success and out.content == '{"n": 1}'


@pytest.mark.asyncio
async def test_integration_real_quickjs_fake_turn(
    registry: _Registry, tmp_path: Any, monkeypatch: Any
) -> None:
    quickjs = pytest.importorskip("quickjs_rs")
    del quickjs
    monkeypatch.chdir(tmp_path)
    (tmp_path / "hello.txt").write_text("hi")
    from nova.tools.workspace_context import set_active_workspace

    set_active_workspace(str(tmp_path))
    try:
        svc = CodeModeService(registry)
        turn = FakeTurn(tool_call_id="it", table={"read": "hi"})
        out = await svc.execute(
            "const h = await search_tools('rea');"
            " const body = await read({filePath: 'hello.txt'});"
            " h[0].name + ':' + body",
            turn_context=turn,
        )
        assert out.success, out.error
        assert json.loads(out.content) == "read:hi"
        assert turn.calls and turn.calls[0][1].id == "it:1"
        assert os.getcwd() == str(tmp_path)
    finally:
        set_active_workspace(None)


@pytest.mark.asyncio
async def test_positional_and_object_styles_agree(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    turn = FakeTurn(
        table={
            "read": "hello",
            "glob": "Found 2 files:\na.py\nb.py",
            "grep": "Found 1 matches:\na.py:3: except Exception",
        }
    )
    await svc.execute("1", turn_context=turn)
    assert await seen["read"]({"filePath": "a.txt"}) == "hello"
    assert await seen["read"]("a.txt") == "hello"
    assert await seen["glob"]({"pattern": "*.py", "path": "."}) == ["a.py", "b.py"]
    assert await seen["glob"]("*.py", ".") == ["a.py", "b.py"]
    assert await seen["glob"]("*.py") == ["a.py", "b.py"]
    assert await seen["grep"]({"pattern": "x", "path": ".", "include": "*.py"}) == [
        {"file": "a.py", "line": 3, "text": "except Exception"}
    ]
    assert await seen["grep"]("x", ".", "*.py") == [
        {"file": "a.py", "line": 3, "text": "except Exception"}
    ]
    assert turn.calls[-1][1].arguments == json.dumps(
        {"pattern": "x", "path": ".", "include": "*.py"}
    )


@pytest.mark.asyncio
async def test_structured_glob_parsing(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    turn = FakeTurn(table={"glob": "No files found"})
    await svc.execute("1", turn_context=turn)
    assert await seen["glob"]("*.py") == []
    turn.table["glob"] = (
        "Found 3 files (showing the first 1000, most recently modified):\n"
        "a.py\nb.py\n… 1 more files not shown; narrow the pattern or path."
    )
    assert await seen["glob"]("*.py") == ["a.py", "b.py"]


@pytest.mark.asyncio
async def test_structured_grep_parsing_and_dedup(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    turn = FakeTurn(table={"grep": "No matches found"})
    await svc.execute("1", turn_context=turn)
    assert await seen["grep"]("x") == []
    turn.table["grep"] = (
        "Found 3 matches:\n"
        "a.py:3: except Exception\n"
        "b.py:5: except Exception as e:\n"
        "a.py:3: except Exception"
    )
    assert await seen["grep"]("x") == [
        {"file": "a.py", "line": 3, "text": "except Exception"},
        {"file": "b.py", "line": 5, "text": "except Exception as e:"},
    ]


@pytest.mark.asyncio
async def test_arg_errors_are_explicit(registry: _Registry) -> None:
    seen: dict = {}
    svc = CodeModeService(registry, runtime=_fake_runtime(seen))
    await svc.execute("1", turn_context=FakeTurn())
    with pytest.raises(TypeError, match="at most 2 positional"):
        await seen["glob"]("a", "b", "c")
    with pytest.raises(TypeError, match=r"missing required.*pattern"):
        await seen["glob"]()
    with pytest.raises(TypeError, match=r"missing required.*filePath"):
        await seen["read"]()
    with pytest.raises(TypeError, match="unknown argument"):
        await seen["read"]({"filePath": "a.txt", "bogus": 1})
    with pytest.raises(TypeError, match="not both"):
        await seen["read"]({"filePath": "a.txt"}, 1)


@pytest.mark.asyncio
async def test_model_style_regression_real_quickjs(registry: _Registry) -> None:
    """Real-session shape: search/describe + positional glob/grep + return."""
    pytest.importorskip("quickjs_rs")
    svc = CodeModeService(registry)
    turn = FakeTurn(
        tool_call_id="db-session",
        table={
            "read": "hello",
            "glob": "Found 2 files:\na.py\nb.py",
            "grep": (
                "Found 3 matches:\n"
                "a.py:3: except Exception\n"
                "b.py:5: except Exception as e:\n"
                "a.py:3: except Exception"
            ),
        },
    )
    out = await svc.execute(
        "const hits = await search_tools('grep');"
        " const info = await describe_tool('grep');"
        " const files = await glob('*.py', '.');"
        " const found = await grep('except Exception', '.', '*.py');"
        " const seen = {};"
        " const uniq = [];"
        " for (const m of found) {"
        " const k = m.file + ':' + m.line + ':' + m.text;"
        " if (!seen[k]) { seen[k] = 1; uniq.push(m); } }"
        " return {total_files: files.length, files: files,"
        " matches: uniq, described: info.name};",
        turn_context=turn,
    )
    assert out.success, out.error
    for raw in (
        "takes 1 positional",
        "takes 2 positional",
        "marshal",
        "return not in a function",
        "dictionary update",
    ):
        assert raw not in (out.error or "")
    payload = json.loads(out.content)
    assert payload["total_files"] == 2
    assert payload["files"] == ["a.py", "b.py"]
    assert payload["described"] == "grep"
    assert payload["matches"] == [
        {"file": "a.py", "line": 3, "text": "except Exception"},
        {"file": "b.py", "line": 5, "text": "except Exception as e:"},
    ]
