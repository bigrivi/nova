"""Runtime behaviour: pure JS, async hosts, isolation failures, budgets."""

from __future__ import annotations

import asyncio

import pytest

quickjs_rs = pytest.importorskip("quickjs_rs")

from nova.code_mode.runtime import (  # noqa: E402
    TRUNCATION_MARKER,
    CodeModeLimits,
    execute_js,
)


@pytest.mark.asyncio
async def test_pure_js_expression() -> None:
    assert await execute_js("1 + 2") == "3"


@pytest.mark.asyncio
async def test_async_host_function() -> None:
    async def fetch_like(url: str) -> str:
        await asyncio.sleep(0)
        return f"body-of:{url}"

    out = await execute_js("await fetch_like('http://x')", {"fetch_like": fetch_like})
    assert out == '"body-of:http://x"'


@pytest.mark.asyncio
async def test_ambient_capability_missing() -> None:
    with pytest.raises(Exception) as exc:
        await execute_js("fetch('http://x')")
    assert "fetch" in str(exc.value)


@pytest.mark.asyncio
async def test_timeout_raises() -> None:
    limits = CodeModeLimits(timeout_seconds=1, memory_limit_bytes=64 * 1024 * 1024)
    with pytest.raises((quickjs_rs.TimeoutError, TimeoutError)):
        await execute_js("while (true) {}", limits=limits)


@pytest.mark.asyncio
async def test_cancellation_propagates() -> None:
    async def tick() -> str:
        await asyncio.sleep(0.01)
        return "t"

    task = asyncio.ensure_future(
        execute_js(
            "while (true) { await tick(); }",
            {"tick": tick},
            limits=CodeModeLimits(timeout_seconds=60),
        )
    )
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(BaseException) as exc:
        await task
    name = type(exc.value).__name__.lower()
    assert "cancel" in name or isinstance(exc.value, asyncio.CancelledError)


@pytest.mark.asyncio
async def test_memory_limit_raises() -> None:
    limits = CodeModeLimits(timeout_seconds=10, memory_limit_bytes=1024 * 1024)
    with pytest.raises(Exception) as exc:
        await execute_js(
            "let a = []; while (true) { a.push(new Array(10000).fill(0)); }",
            limits=limits,
        )
    assert "memory" in type(exc.value).__name__.lower()


@pytest.mark.asyncio
async def test_output_truncated_with_marker() -> None:
    limits = CodeModeLimits(timeout_seconds=10, max_output_chars=1024)
    out = await execute_js("Array(200000).join('x')", limits=limits)
    assert out.endswith(TRUNCATION_MARKER)
    assert len(out) == 1024 + len(TRUNCATION_MARKER)


@pytest.mark.asyncio
async def test_top_level_return_supported() -> None:
    assert await execute_js("return 1 + 2") == "3"
    assert await execute_js("const x = 5;\nreturn x * 2;") == "10"


@pytest.mark.asyncio
async def test_async_iife_promise_is_awaited() -> None:
    assert await execute_js("(async () => { return 40 + 2; })()") == "42"


@pytest.mark.asyncio
async def test_last_expression_value_returned() -> None:
    assert await execute_js("const x = 3; x * 4") == "12"


@pytest.mark.asyncio
async def test_other_jserror_still_raises() -> None:
    with pytest.raises(Exception, match="boom"):
        await execute_js("throw new Error('boom');")
