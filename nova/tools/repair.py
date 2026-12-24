"""Schema-driven repair of malformed tool-call arguments.

Open-weight and drifting models routinely emit tool arguments that are
almost right: a JSON string where an array belongs, ``"42"`` for an
integer, a path under the wrong key name. ``novakit`` validates nothing
beyond required-field presence before invoking the tool function, so
those calls used to fail outright. This module repairs what can be
repaired mechanically, from the tool's own JSON schema, and reports the
rules it applied; anything it cannot fix is passed through untouched
for the existing error paths to handle.

Two layers in Nova consume this: ``RepairToolBehavior`` (the innermost
behaviour, so repair runs before novakit's required-field check in the
executor) and :func:`wrap_tool_func` (closest to the tool function, so
direct calls are repaired too and the applied rules can be noted on
the result). Each layer only notes the repairs it performed itself, so
a call repaired by the behaviour is not noted twice by the wrapper.
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import wraps
from typing import cast

from novakit.llm import ToolResult
from novakit.tools.behavior import (
    DefaultToolBehavior,
    PreExecutionCheck,
    ToolBehavior,
    TurnContext,
)

log = logging.getLogger(__name__)

# alias -> canonical. Applied only when the schema declares the canonical
# name and the call did not supply it.
_ALIASES: dict[str, str] = {
    "path": "file_path",
    "filePath": "file_path",
    "filepath": "file_path",
    "query": "pattern",
    "cmd": "command",
    "oldValue": "old_string",
    "newValue": "new_string",
}

_JSON_PARSE = "json_parse"
_TYPE_COERCION = "type_coercion"
_WRAP_ARRAY = "wrap_array"
_STRIP_QUOTES = "strip_quotes"
_DROP_NULL = "drop_null"
_ALIAS_RENAME = "alias_rename"

_MISSING: object = object()


def _repair_note(rules: list[str]) -> str:
    """Render the note prefixed to a repaired call's result text."""
    return f"<repair_note>repairs: {', '.join(rules)}</repair_note>"


def _is_json_object_text(text: str) -> bool:
    """Whether *text* is a JSON object a machine consumer will parse.

    Results in that shape (``ask_user``'s question payload, image
    carriers before extraction) break if text is prefixed, so repairs
    to those calls are applied silently instead of noted.
    """
    stripped = text.strip()
    if not stripped.startswith("{"):
        return False
    try:
        return isinstance(json.loads(stripped), dict)
    except json.JSONDecodeError:
        return False


def _expected_types(prop: object) -> set[str]:
    """Extract the declared JSON types from one property schema fragment."""
    if not isinstance(prop, dict):
        return set()
    declared = prop.get("type")
    if isinstance(declared, str):
        return {declared}
    if isinstance(declared, list):
        return {item for item in declared if isinstance(item, str)}
    return set()


def _coerce(text: str, types: set[str]) -> tuple[object, bool]:
    """Coerce a string to the declared scalar type, when parseable."""
    stripped = text.strip()
    if "boolean" in types:
        lowered = stripped.lower()
        if lowered == "true":
            return True, True
        if lowered == "false":
            return False, True
    if "integer" in types:
        try:
            return int(stripped, 10), True
        except ValueError:
            try:
                as_float = float(stripped)
            except ValueError:
                return text, False
            if as_float.is_integer():
                return int(as_float), True
            return text, False
    if "number" in types:
        try:
            return float(stripped), True
        except ValueError:
            return text, False
    return text, False


def _strip_wrapping(value: str) -> str | None:
    """Strip one layer of backticks/quotes wrapping *value*, if any.

    Returns the inner text only when what remains is non-empty, so a
    bare pair of backticks is left alone rather than emptied.
    """
    stripped = value.strip()
    for marker in ("```", "`", '"', "'"):
        if (
            len(stripped) > 2 * len(marker)
            and stripped.startswith(marker)
            and stripped.endswith(marker)
        ):
            inner = stripped[len(marker) : -len(marker)]
            if inner.strip():
                return inner
    return None


def repair_tool_args(
    schema: dict[str, object], args: dict[str, object]
) -> tuple[dict[str, object], list[str]]:
    """Repair malformed tool arguments against a JSON schema.

    Pure: *args* is copied, never mutated, and nothing is raised for a
    still-missing required field -- the caller keeps its existing
    error path for that.

    Args:
        schema: Tool parameters schema, ``{"type": "object",
            "properties": {...}, "required": [...]}``.
        args: Raw argument dict supplied by the model.

    Returns:
        ``(repaired_args, rule_names)`` with each applied rule named
        once, in application order.
    """
    repaired: dict[str, object] = dict(args)
    rules: list[str] = []

    def mark(rule: str) -> None:
        if rule not in rules:
            rules.append(rule)

    raw_properties = schema.get("properties")
    properties: dict[object, object] = (
        raw_properties if isinstance(raw_properties, dict) else {}
    )
    raw_required = schema.get("required")
    required: set[str] = (
        {item for item in raw_required if isinstance(item, str)}
        if isinstance(raw_required, list)
        else set()
    )

    for alias, canonical in _ALIASES.items():
        if canonical in properties and canonical not in repaired and alias in repaired:
            repaired[canonical] = repaired.pop(alias)
            mark(_ALIAS_RENAME)

    for name, prop in properties.items():
        if not isinstance(name, str) or name not in repaired:
            continue
        value = repaired[name]
        if value is None:
            if name not in required:
                del repaired[name]
                mark(_DROP_NULL)
            continue
        types = _expected_types(prop)
        if not types:
            continue

        if isinstance(value, str) and ("array" in types or "object" in types):
            try:
                parsed: object = json.loads(value)
            except json.JSONDecodeError:
                parsed = _MISSING
            if ("array" in types and isinstance(parsed, list)) or (
                "object" in types and isinstance(parsed, dict)
            ):
                repaired[name] = parsed
                mark(_JSON_PARSE)
                continue
            if "array" in types:
                repaired[name] = [value]
                mark(_WRAP_ARRAY)
            continue

        if "array" in types and not isinstance(value, list):
            if isinstance(value, (str, int, float, bool)):
                repaired[name] = [value]
                mark(_WRAP_ARRAY)
            continue

        # A bool is an int subclass; the coercion below only accepts
        # strings, so ``True`` for an integer field passes through.
        if isinstance(value, str):
            coerced, changed = _coerce(value, types)
            if changed:
                repaired[name] = coerced
                mark(_TYPE_COERCION)
                continue
            if "string" in types:
                inner = _strip_wrapping(value)
                if inner is not None:
                    repaired[name] = inner
                    mark(_STRIP_QUOTES)

    return repaired, rules


def _with_repair_note(result: object, rules: list[str]) -> object:
    """Prefix the repair note to a result's text, preserving its type."""
    if not rules:
        return result
    note = _repair_note(rules)
    if isinstance(result, str):
        if _is_json_object_text(result):
            return result
        return note + result
    if isinstance(result, ToolResult):
        if _is_json_object_text(result.content):
            return result
        return replace(result, content=note + result.content)
    return result


def wrap_tool_func(
    func: Callable[..., object], schema: dict[str, object]
) -> Callable[..., object]:
    """Wrap one tool function so its arguments are repaired before the call.

    The wrapper keeps the inner signature (plus ``**kwargs``, so alias
    keys survive the executor's unknown-argument drop long enough to be
    renamed, then filtered to the inner parameters). Wrapping an
    already-wrapped function returns it unchanged.

    Args:
        func: The tool function to wrap.
        schema: The tool's parameters schema.

    Returns:
        The wrapped callable, same sync/async nature as *func*.
    """
    if getattr(func, "__nova_repair_wrapped__", False):
        return func

    try:
        signature: inspect.Signature | None = inspect.signature(func)
    except (TypeError, ValueError):
        signature = None
    has_var_keyword = signature is not None and any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    )
    allowed: set[str] | None = (
        None if has_var_keyword or signature is None else set(signature.parameters)
    )

    def prepare(
        kwargs: dict[str, object],
    ) -> tuple[dict[str, object], list[str]]:
        repaired, rules = repair_tool_args(schema, kwargs)
        if allowed is not None:
            repaired = {key: value for key, value in repaired.items() if key in allowed}
        return repaired, rules

    if inspect.iscoroutinefunction(func):

        @wraps(func)
        async def async_wrapper(**kwargs: object) -> object:
            repaired, rules = prepare(kwargs)
            awaitable = cast("Awaitable[object]", func(**repaired))
            return _with_repair_note(await awaitable, rules)

        wrapper: Callable[..., object] = async_wrapper
    else:

        @wraps(func)
        def sync_wrapper(**kwargs: object) -> object:
            repaired, rules = prepare(kwargs)
            result = func(**repaired)
            if inspect.isawaitable(result):
                # A sync callable handing back a coroutine: the note
                # cannot be applied without awaiting it here.
                return result
            return _with_repair_note(result, rules)

        wrapper = sync_wrapper

    if signature is not None and not has_var_keyword:
        extra = inspect.Parameter("kwargs", inspect.Parameter.VAR_KEYWORD)
        wrapper.__signature__ = signature.replace(  # type: ignore[attr-defined]
            parameters=[*signature.parameters.values(), extra]
        )
    wrapper.__nova_repair_wrapped__ = True  # type: ignore[attr-defined]
    return wrapper


class RepairToolBehavior(DefaultToolBehavior):
    """Innermost behaviour: repair arguments before the executor sees them.

    novakit's executor rejects a call whose required fields are missing
    before the tool function runs, so a rename/coercion done only in a
    function wrapper would arrive too late. ``normalize_input`` runs
    earlier (in ``repair_tool_arguments``) and fixes the arguments; the
    rules are kept on the instance -- the same one-slot pattern
    ``PluginHookBehavior`` uses for its deny reason -- so
    ``postprocess`` can note them on the result text once.
    """

    def __init__(
        self,
        schema: dict[str, object],
        inner: ToolBehavior | None = None,
    ) -> None:
        """Bind the repair to one tool's schema, wrapping its behaviour.

        Args:
            schema: The tool's parameters schema.
            inner: The behaviour this one wraps, if any.
        """
        self._schema = schema
        self._inner: ToolBehavior = (
            inner if inner is not None else DefaultToolBehavior()
        )
        self._pending_rules: list[str] = []

    def normalize_input(self, args: dict) -> dict:
        """Repair *args* against the schema, then delegate to the inner."""
        repaired, rules = repair_tool_args(self._schema, args)
        self._pending_rules = rules
        return self._inner.normalize_input(repaired)

    async def before_execute(self, args: dict, ctx: TurnContext) -> PreExecutionCheck:
        """Delegate the pre-execution check to the inner behaviour."""
        return await self._inner.before_execute(args, ctx)

    def postprocess(self, raw_content: str) -> tuple[str, list | None]:
        """Delegate post-processing, then note repairs the inner kept."""
        content, images = self._inner.postprocess(raw_content)
        rules, self._pending_rules = self._pending_rules, []
        if rules and content and not _is_json_object_text(content):
            content = _repair_note(rules) + content
        return content, images

    def on_success(self, ctx: TurnContext) -> None:
        """Delegate the success hook to the inner behaviour."""
        self._inner.on_success(ctx)
