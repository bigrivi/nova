"""QuickJS execution for Code Mode: fresh isolate per call, hard budgets."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

#: Appended when the JSON-encoded result exceeds the output budget.
TRUNCATION_MARKER = "\n...[truncated: output exceeded max_output_chars]"

_MIB = 1024 * 1024
_KIB = 1024


@dataclass(frozen=True)
class CodeModeLimits:
    """Budgets for one ``execute_js`` call."""

    timeout_seconds: float = 30.0
    memory_limit_bytes: int = 64 * _MIB
    max_tool_calls: int = 50
    max_output_chars: int = 64 * _KIB


async def execute_js(
    code: str,
    host_functions: Mapping[str, Callable[..., Any]] | None = None,
    limits: CodeModeLimits | None = None,
) -> str:
    """Run *code* in a fresh QuickJS isolate and return its JSON-encoded result.

    Each call gets a new Runtime + Context + ThreadWorker; nothing leaks
    between calls.

    Args:
        code: JavaScript source; top-level ``await`` is supported, a bare
            ``return`` at the top level is wrapped in an async IIFE, and an
            async-IIFE promise completion value is awaited.
        host_functions: Name to sync/async Python callable, exposed as JS
            globals. Async callables are driven by the QuickJS async loop.
        limits: Budgets; exceeded wall-clock raises ``TimeoutError``,
            exceeded heap raises ``MemoryLimitError``.

    Returns:
        JSON encoding of the JS completion value, truncated with
        ``TRUNCATION_MARKER`` past ``max_output_chars``.

    Raises:
        ImportError: quickjs_rs is not installed.
        asyncio.TimeoutError: wall-clock budget exhausted (quickjs TimeoutError
            for JS-time exhaustion propagates unchanged).
    """
    from quickjs_rs import Context, Runtime, ThreadWorker
    from quickjs_rs.errors import JSError

    bounds = limits or CodeModeLimits()
    worker = ThreadWorker()

    async def _run() -> Any:
        # Everything QuickJS lives and dies on the worker thread: the Context
        # is single-threaded, so creating or closing it from the caller
        # while the worker drives it segfaults (notably on timeout/cancel).
        runtime = Runtime(memory_limit=bounds.memory_limit_bytes)
        ctx = Context(runtime, timeout=bounds.timeout_seconds)
        try:
            for js_name, func in (host_functions or {}).items():
                ctx.register(js_name, func)
            # Handle-based eval: a promise completion value (async IIFE) must
            # be awaited before crossing into Python, otherwise to_python
            # raises "cannot marshal a JS promise to Python".
            try:
                handle = await ctx.eval_handle_async(
                    code, timeout=bounds.timeout_seconds
                )
            except JSError as exc:
                if "return not in a function" not in str(exc):
                    raise
                handle = await ctx.eval_handle_async(
                    f"(async () => {{\n{code}\n}})()",
                    timeout=bounds.timeout_seconds,
                )
            try:
                if handle.is_promise():
                    awaited = await handle.await_promise(timeout=bounds.timeout_seconds)
                    try:
                        return awaited.to_python()
                    finally:
                        awaited.dispose()
                return handle.to_python()
            finally:
                handle.dispose()
        finally:
            try:
                ctx.close()
            except Exception:
                log.debug("code_mode: ctx.close failed", exc_info=True)
            try:
                runtime.close()
            except Exception:
                log.debug("code_mode: runtime.close failed", exc_info=True)

    try:
        async with asyncio.timeout(bounds.timeout_seconds):
            result = await worker.run_async(_run())
    finally:
        await worker.aclose()
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > bounds.max_output_chars:
        text = text[: bounds.max_output_chars] + TRUNCATION_MARKER
    return text


HostFn = Callable[..., Awaitable[Any] | Any]
