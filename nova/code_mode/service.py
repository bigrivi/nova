"""Code Mode service: model-written JavaScript calling host tools by name."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from novakit.llm.provider import ToolCall, ToolResult

from nova.code_mode.catalog import (
    MAX_SCHEMA_JSON_CHARS,
    MAX_SEARCH_DESCRIPTION_CHARS,
    MAX_SEARCH_SIGNATURE_CHARS,
    TRUNCATION_MARKER,
    ToolCatalog,
)
from nova.code_mode.runtime import CodeModeLimits, execute_js
from nova.tools.tool_policy import contains, is_sensitive_path
from nova.tools.workspace_context import (
    get_active_additional_directories,
    get_active_workspace,
)

if TYPE_CHECKING:
    from novakit.tools.registry import ToolRegistry

    from nova.tools.tool_policy import ToolPolicy

#: P0 host surface: read-only file tools. MCP tools arrive later through the
#: same ``call_tool`` gate once search/describe discovers them.
DEFAULT_ALLOWED_TOOLS: frozenset[str] = frozenset({"read", "glob", "grep"})

#: Argument carrying a filesystem path per whitelisted tool.
_PATH_ARG = {"read": "filePath", "glob": "path", "grep": "path"}

#: Positional parameter order per file tool; optionals trail.
_ARG_FIELDS: dict[str, tuple[str, ...]] = {
    "read": ("filePath", "offset", "limit"),
    "glob": ("pattern", "path"),
    "grep": ("pattern", "path", "include", "context"),
}

#: Required subset of the above.
_ARG_REQUIRED: dict[str, tuple[str, ...]] = {
    "read": ("filePath",),
    "glob": ("pattern",),
    "grep": ("pattern",),
}

_GREP_LINE_RE = re.compile(r"^(.*?):(\d+):\s?(.*)$")
_GREP_BLOCK_RE = re.compile(r"^(.*?):(\d+)-(\d+):$")


def _coerce_args(tool: str, argv: tuple[Any, ...]) -> dict[str, Any]:
    """Accept one object arg or positional args; reject bad arity plainly."""
    fields = _ARG_FIELDS[tool]
    required = _ARG_REQUIRED[tool]
    if len(argv) == 1 and isinstance(argv[0], dict):
        unknown = sorted(k for k in argv[0] if k not in fields)
        if unknown:
            raise TypeError(
                f"{tool}: unknown argument(s) {unknown}; expected ({', '.join(fields)})"
            )
        args = {k: v for k, v in argv[0].items() if v is not None}
        missing = [k for k in required if k not in args]
        if missing:
            raise TypeError(f"{tool}: missing required argument {missing[0]!r}")
        return args
    if argv and isinstance(argv[0], dict):
        raise TypeError(f"{tool}: pass either one object or positional args, not both")
    if len(argv) > len(fields):
        raise TypeError(
            f"{tool}: expected at most {len(fields)} positional args "
            f"({', '.join(fields)}), got {len(argv)}"
        )
    args = {
        name: value
        for name, value in zip(fields, argv, strict=False)
        if value is not None
    }
    missing = [k for k in required if k not in args]
    if missing:
        raise TypeError(f"{tool}: missing required argument {missing[0]!r}")
    return args


def _parse_glob_content(content: str) -> list[str]:
    """``Found N files:\\n...`` -> paths; ``No files found`` -> []."""
    if not content or content.strip() == "No files found":
        return []
    paths: list[str] = []
    for index, line in enumerate(content.splitlines()):
        if index == 0 and line.startswith("Found "):
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("…") or stripped.startswith("..."):
            continue
        paths.append(stripped)
        if len(paths) >= 1000:
            break
    return paths


def _parse_grep_content(content: str) -> list[dict[str, Any]]:
    """``file:line: text`` per line -> objects; ``No matches found`` -> []."""
    if not content or content.strip() == "No matches found":
        return []
    matches: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()
    for index, line in enumerate(content.splitlines()):
        if index == 0 and line.startswith("Found "):
            continue
        if not line or line[0].isspace() or line.startswith("…"):
            continue
        if _GREP_BLOCK_RE.match(line):
            continue
        found = _GREP_LINE_RE.match(line)
        if found is None:
            continue
        key = (found.group(1), int(found.group(2)), found.group(3))
        if key in seen:
            continue
        seen.add(key)
        matches.append({"file": key[0], "line": key[1], "text": key[2]})
    return matches


def _workspace_root() -> Path:
    """Active workspace, or the process cwd when no turn set one."""
    workspace = get_active_workspace()
    return Path(workspace).expanduser() if workspace else Path(os.getcwd())


def _guard_path(raw: str, base: Path, *, tool: str) -> Path:
    """Resolve *raw* against *base*; raise when it escapes or is sensitive."""
    if is_sensitive_path(raw):
        raise PermissionError(f"{tool}: refusing sensitive path {raw!r}")
    candidate = Path(raw).expanduser()
    resolved = (
        candidate.resolve(strict=False)
        if candidate.is_absolute()
        else (base / candidate).resolve(strict=False)
    )
    if is_sensitive_path(resolved):
        raise PermissionError(f"{tool}: refusing sensitive path {raw!r}")
    if not contains(base, resolved) and not any(
        contains(root, resolved) for root in get_active_additional_directories()
    ):
        raise PermissionError(f"{tool}: path {raw!r} escapes workspace {base}")
    return resolved


def code_mode_tool_names(
    registry: ToolRegistry, policy: ToolPolicy | None
) -> frozenset[str]:
    """Names Code Mode may expose: defaults plus codemode MCP tools.

    An MCP tool rides along by default once its server opts in (see
    ``effective_mcp_codemode``): no explicit rule is needed, only the absence
    of a deny. A deny excludes even when the tool is still registered -- the
    policy pass normally unregisters it already, but the catalog must not
    depend on that ordering.
    """
    allowed: set[str] = set(DEFAULT_ALLOWED_TOOLS)
    if policy is None:
        for tool in registry.list_tools():
            if tool.from_mcp and tool.codemode:
                allowed.add(tool.name)
        return frozenset(allowed)
    for tool in registry.list_tools():
        if tool.from_mcp and tool.codemode and policy.effect_for(tool.name) != "deny":
            allowed.add(tool.name)
    return frozenset(allowed)


class CodeModeService:
    """Expose whitelisted registry tools to model-written JavaScript.

    Args:
        registry: Source of truth for tool schemas; never called directly --
            every business call goes through ``turn_context.invoke_nested``.
        allowed_tool_names: Host whitelist; ``call_tool`` enforces it.
        runtime: ``async (code, host_functions, limits) -> str``; defaults to
            :func:`nova.code_mode.runtime.execute_js`, injectable as a fake.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        allowed_tool_names: frozenset[str] | set[str] = DEFAULT_ALLOWED_TOOLS,
        runtime: Callable[..., Awaitable[str]] | None = None,
    ) -> None:
        self._registry = registry
        self._allowed = frozenset(allowed_tool_names)
        self._runtime: Callable[..., Awaitable[str]] = runtime or execute_js
        self._catalog = ToolCatalog(registry, allowed_names=self._allowed)

    @property
    def description(self) -> str:
        """Tool description: JavaScript, host bridge, inline catalog."""
        return (
            "Run JavaScript (not Python) in a QuickJS sandbox with no fs, "
            "network, or process access. The only I/O is awaiting host "
            "functions: search_tools(query, limit?), describe_tool(name), "
            "read(filePath, offset?, limit?) -> string, "
            "glob(pattern, path?) -> string[], "
            "grep(pattern, path?, include?, context?) "
            "-> Array<{file, line, text}>, "
            "and call_tool(name, args) for any other whitelisted tool. "
            "Each file tool also accepts one object arg "
            "(read({filePath}), glob({pattern, path?}), "
            "grep({pattern, path?, include?, context?})). "
            "Return the final value with a top-level return or as the last "
            "expression; an async IIFE is awaited. "
            "Denied or failed tools raise a catchable JS Error; catch and "
            "adapt. Return a small final value; large outputs are truncated.\n"
            + self._catalog.render_inline()
        )

    async def execute(
        self,
        code: str,
        description: str = "",
        timeout_seconds: float = 30,
        turn_context: Any | None = None,
    ) -> ToolResult:
        """Run *code* with the host bridge; return only the small final result."""
        del description
        try:
            clamped = float(timeout_seconds)
        except (TypeError, ValueError):
            clamped = 30.0
        clamped = min(max(clamped, 1.0), 120.0)
        limits = CodeModeLimits(timeout_seconds=clamped)
        # Captured on the caller's loop: host callbacks run on the QuickJS
        # worker thread/loop, where this turn's ContextVar is invisible.
        main_loop = asyncio.get_running_loop()
        workspace_root = _workspace_root()
        parent = getattr(turn_context, "tool_call_id", "") or uuid.uuid4().hex
        seq = 0
        nested_calls = 0

        async def _invoke(name: str, args: dict[str, Any]) -> Any:
            nonlocal seq, nested_calls
            if (
                turn_context is None
                or getattr(turn_context, "invoke_nested", None) is None
            ):
                raise RuntimeError(
                    f"call_tool({name}): no turn context for nested calls"
                )
            if name not in self._allowed or self._registry.get(name) is None:
                raise PermissionError(
                    f"call_tool({name}): not whitelisted "
                    f"(allowed: {sorted(self._allowed)})"
                )
            if nested_calls >= limits.max_tool_calls:
                raise RuntimeError(
                    f"call_tool({name}): budget of {limits.max_tool_calls} nested calls exceeded"
                )
            nested_calls += 1
            seq += 1
            call = ToolCall(id=f"{parent}:{seq}", name=name, arguments=json.dumps(args))
            if asyncio.get_running_loop() is main_loop:
                result: ToolResult = await turn_context.invoke_nested(
                    parent, call, args
                )
            else:
                # Same-thread await would deadlock the worker driving this
                # callback, so hop back to the turn's loop and wait for it.
                future = asyncio.run_coroutine_threadsafe(
                    turn_context.invoke_nested(parent, call, args), main_loop
                )
                result = await asyncio.wrap_future(future)
            if result.denied:
                raise PermissionError(
                    f"{name} denied: {result.error or result.content}"
                )
            if not result.success:
                raise RuntimeError(f"{name} failed: {result.error or result.content}")
            return result.content

        async def search_tools(query: str, limit: int = 20) -> list[dict[str, str]]:
            return [
                {"name": e.name, "description": e.description, "signature": e.signature}
                for e in self._catalog.search(query, limit)
            ]

        async def describe_tool(name: str) -> dict[str, Any]:
            try:
                found = self._catalog.entry(name)
            except KeyError:
                raise KeyError(f"describe_tool: unknown tool {name!r}") from None
            description = found.description
            if len(description) > MAX_SEARCH_DESCRIPTION_CHARS:
                description = (
                    description[:MAX_SEARCH_DESCRIPTION_CHARS] + TRUNCATION_MARKER
                )
            signature = found.signature
            if len(signature) > MAX_SEARCH_SIGNATURE_CHARS:
                signature = signature[:MAX_SEARCH_SIGNATURE_CHARS] + TRUNCATION_MARKER
            schema: Any = found.schema
            schema_json = json.dumps(schema, ensure_ascii=False, default=str)
            if len(schema_json) > MAX_SCHEMA_JSON_CHARS:
                schema = {
                    "truncated": True,
                    "preview": schema_json[:MAX_SCHEMA_JSON_CHARS] + TRUNCATION_MARKER,
                }
            return {
                "name": found.name,
                "description": description,
                "signature": signature,
                "schema": schema,
            }

        def _guarded(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            checked = dict(args)
            raw_path = args.get(_PATH_ARG[tool])
            if isinstance(raw_path, str) and raw_path.strip():
                _guard_path(raw_path.strip(), workspace_root, tool=tool)
            if tool == "glob":
                pattern = args.get("pattern")
                if isinstance(pattern, str):
                    stripped = pattern.strip()
                    if Path(stripped).is_absolute() or ".." in Path(stripped).parts:
                        raise PermissionError(
                            f"glob: absolute or parent patterns rejected: {pattern!r}"
                        )
            return checked

        async def read(*argv: Any) -> Any:
            return await _invoke("read", _guarded("read", _coerce_args("read", argv)))

        async def glob(*argv: Any) -> Any:
            content = await _invoke(
                "glob", _guarded("glob", _coerce_args("glob", argv))
            )
            return _parse_glob_content(content)

        async def grep(*argv: Any) -> Any:
            content = await _invoke(
                "grep", _guarded("grep", _coerce_args("grep", argv))
            )
            return _parse_grep_content(content)

        async def call_tool(name: str, args: dict[str, Any] | None = None) -> Any:
            payload = dict(args or {})
            if name in _PATH_ARG and name in self._allowed:
                payload = _guarded(name, payload)
            return await _invoke(name, payload)

        host_functions = {
            "search_tools": search_tools,
            "describe_tool": describe_tool,
            "read": read,
            "glob": glob,
            "grep": grep,
            "call_tool": call_tool,
        }
        try:
            content = await self._runtime(code, host_functions, limits)
        except (PermissionError, RuntimeError, KeyError) as exc:
            return ToolResult(success=False, content="", error=f"code_mode: {exc}")
        return ToolResult(success=True, content=content)
