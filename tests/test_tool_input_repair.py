"""Schema-driven repair of malformed tool-call arguments.

Drifting models emit nearly-right arguments -- a JSON string for an
array, ``"42"`` for an integer, a path under ``path`` instead of
``file_path``. These tests pin the repair rules in
``nova.tools.repair`` and the two integration layers (innermost
behaviour + function wrapper) that apply them without changing the
behaviour of a well-formed call.
"""

from __future__ import annotations

import inspect
import json

import pytest
from novakit.llm import ToolResult

from nova.tools.repair import (
    RepairToolBehavior,
    repair_tool_args,
    wrap_tool_func,
)

SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "file_path": {"type": "string"},
        "pattern": {"type": "string"},
        "command": {"type": "string"},
        "old_string": {"type": "string"},
        "new_string": {"type": "string"},
        "content": {"type": "string"},
        "offset": {"type": "integer"},
        "ratio": {"type": "number"},
        "replace_all": {"type": "boolean"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "options": {"type": "object"},
    },
    "required": ["file_path"],
}


# ── json_parse ───────────────────────────────────────────────────────


def test_json_string_for_array_is_parsed() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"tags": '["a", "b"]'})

    assert repaired["tags"] == ["a", "b"]
    assert rules == ["json_parse"]


def test_json_string_for_object_is_parsed() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"options": '{"limit": 5}'})

    assert repaired["options"] == {"limit": 5}
    assert rules == ["json_parse"]


def test_unparseable_string_for_object_is_left_alone() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"options": "nope {"})

    assert repaired["options"] == "nope {"
    assert rules == []


def test_json_of_the_wrong_shape_is_not_adopted() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"options": "[1, 2]"})

    assert repaired["options"] == "[1, 2]"
    assert rules == []


# ── type_coercion ────────────────────────────────────────────────────


def test_string_integer_is_coerced() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"offset": "42"})

    assert repaired["offset"] == 42
    assert rules == ["type_coercion"]


def test_string_number_and_boolean_are_coerced() -> None:
    repaired, _ = repair_tool_args(SCHEMA, {"ratio": "1.5"})
    assert repaired["ratio"] == 1.5

    repaired, _ = repair_tool_args(SCHEMA, {"replace_all": "true"})
    assert repaired["replace_all"] is True

    repaired, _ = repair_tool_args(SCHEMA, {"replace_all": "False"})
    assert repaired["replace_all"] is False


def test_unparseable_numeric_string_is_left_alone() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"offset": "soon"})

    assert repaired["offset"] == "soon"
    assert rules == []


def test_bool_is_not_coerced_to_int() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"offset": True})

    assert repaired["offset"] is True
    assert rules == []


# ── wrap_array ───────────────────────────────────────────────────────


def test_bare_scalar_for_array_is_wrapped() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"tags": "solo"})

    assert repaired["tags"] == ["solo"]
    assert rules == ["wrap_array"]


def test_bare_number_for_array_is_wrapped() -> None:
    repaired, _ = repair_tool_args(SCHEMA, {"tags": 7})

    assert repaired["tags"] == [7]


# ── strip_quotes ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw",
    ["`nova/tools/read.py`", '"nova/tools/read.py"', "'nova/tools/read.py'"],
)
def test_wrapped_string_value_is_stripped(raw: str) -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"file_path": raw})

    assert repaired["file_path"] == "nova/tools/read.py"
    assert rules == ["strip_quotes"]


def test_empty_wrapping_is_not_stripped() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"file_path": "``"})

    assert repaired["file_path"] == "``"
    assert rules == []


# ── drop_null ────────────────────────────────────────────────────────


def test_null_optional_field_is_dropped() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"offset": None})

    assert "offset" not in repaired
    assert rules == ["drop_null"]


def test_null_required_field_is_kept() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"file_path": None})

    assert repaired["file_path"] is None
    assert rules == []


# ── alias_rename ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("alias", "value", "canonical"),
    [
        ("path", "a.py", "file_path"),
        ("filePath", "a.py", "file_path"),
        ("filepath", "a.py", "file_path"),
        ("query", "needle", "pattern"),
        ("cmd", "ls", "command"),
        ("oldValue", "x", "old_string"),
        ("newValue", "y", "new_string"),
    ],
)
def test_alias_is_renamed_to_canonical(alias: str, value: str, canonical: str) -> None:
    repaired, rules = repair_tool_args(SCHEMA, {alias: value})

    assert repaired[canonical] == value
    assert alias not in repaired
    assert rules == ["alias_rename"]


def test_alias_does_not_override_existing_canonical() -> None:
    repaired, rules = repair_tool_args(
        SCHEMA, {"file_path": "keep.py", "path": "other.py"}
    )

    assert repaired["file_path"] == "keep.py"
    assert rules == []


def test_alias_is_inert_when_schema_lacks_canonical() -> None:
    schema: dict[str, object] = {
        "type": "object",
        "properties": {"filePath": {"type": "string"}},
        "required": ["filePath"],
    }
    repaired, rules = repair_tool_args(schema, {"path": "a.py"})

    assert repaired == {"path": "a.py"}
    assert rules == []


def test_content_is_never_renamed() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"content": "body"})

    assert repaired == {"content": "body"}
    assert rules == []


# ── pass-through guarantees ──────────────────────────────────────────


def test_still_missing_required_is_reported_not_raised() -> None:
    repaired, rules = repair_tool_args(SCHEMA, {"offset": "3"})

    assert "file_path" not in repaired
    assert repaired["offset"] == 3
    assert rules == ["type_coercion"]


def test_input_dict_is_not_mutated() -> None:
    args: dict[str, object] = {"path": "`a.py`", "offset": None}
    repair_tool_args(SCHEMA, args)

    assert args == {"path": "`a.py`", "offset": None}


def test_well_formed_args_are_unchanged() -> None:
    args: dict[str, object] = {
        "file_path": "a.py",
        "offset": 3,
        "tags": ["t"],
        "replace_all": True,
    }
    repaired, rules = repair_tool_args(SCHEMA, args)

    assert repaired == args
    assert rules == []


# ── wrap_tool_func ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_wrapped_tool_repairs_args_and_notes_result() -> None:
    seen: dict[str, object] = {}

    async def fake(file_path: str, offset: int = 0) -> str:
        seen.update(file_path=file_path, offset=offset)
        return f"read {file_path}@{offset}"

    wrapped = wrap_tool_func(fake, SCHEMA)
    result = await wrapped(path="`a.py`", offset="2")  # type: ignore[arg-type]

    assert seen == {"file_path": "a.py", "offset": 2}
    assert isinstance(result, str)
    assert result.startswith("<repair_note>repairs: ")
    assert "alias_rename" in result
    assert "type_coercion" in result
    assert result.endswith("read a.py@2")


@pytest.mark.asyncio
async def test_wrapped_tool_without_repairs_is_unchanged() -> None:
    async def fake(file_path: str) -> str:
        return f"read {file_path}"

    wrapped = wrap_tool_func(fake, SCHEMA)

    assert await wrapped(file_path="a.py") == "read a.py"


@pytest.mark.asyncio
async def test_tool_result_content_is_noted_and_type_preserved() -> None:
    async def fake(offset: int = 0) -> ToolResult:
        return ToolResult(success=True, content=f"offset={offset}")

    wrapped = wrap_tool_func(fake, SCHEMA)
    result = await wrapped(offset="9")  # type: ignore[arg-type]

    assert isinstance(result, ToolResult)
    assert result.success is True
    assert result.content.startswith("<repair_note>repairs: type_coercion")
    assert result.content.endswith("offset=9")


@pytest.mark.asyncio
async def test_non_text_result_is_not_noted() -> None:
    payload = {"offset": 9}

    async def fake(offset: int = 0) -> dict[str, object]:
        return payload

    wrapped = wrap_tool_func(fake, SCHEMA)
    result = await wrapped(offset="9")  # type: ignore[arg-type]

    assert result is payload


@pytest.mark.asyncio
async def test_missing_required_reaches_the_tool_unchanged() -> None:
    async def fake(file_path: str) -> str:
        return file_path

    wrapped = wrap_tool_func(fake, SCHEMA)

    with pytest.raises(TypeError):
        await wrapped(offset="1")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_wrapping_twice_notes_once() -> None:
    async def fake(offset: int = 0) -> str:
        return "done"

    once = wrap_tool_func(fake, SCHEMA)
    twice = wrap_tool_func(once, SCHEMA)  # type: ignore[arg-type]

    result = await twice(offset="1")  # type: ignore[arg-type]

    assert isinstance(result, str)
    assert result.count("<repair_note>") == 1


def test_wrapper_keeps_inner_signature_with_kwargs() -> None:
    def fake(file_path: str, turn_context: object = None) -> str:
        return file_path

    wrapped = wrap_tool_func(fake, SCHEMA)
    parameters = inspect.signature(wrapped).parameters

    assert set(parameters) == {"file_path", "turn_context", "kwargs"}


def test_sync_tool_is_wrapped_as_sync() -> None:
    def fake(offset: int = 0) -> str:
        return f"offset={offset}"

    wrapped = wrap_tool_func(fake, SCHEMA)

    assert not inspect.iscoroutinefunction(wrapped)
    result = wrapped(offset="4")  # type: ignore[arg-type]
    assert isinstance(result, str)
    assert result.endswith("offset=4")


# ── RepairToolBehavior ───────────────────────────────────────────────


def test_behavior_repairs_in_normalize_and_notes_in_postprocess() -> None:
    behavior = RepairToolBehavior(SCHEMA)

    normalized = behavior.normalize_input({"cmd": "`ls`", "offset": "1"})
    assert normalized == {"command": "ls", "offset": 1}

    content, images = behavior.postprocess("ran")
    assert content.startswith("<repair_note>repairs: ")
    assert images is None

    # The note is spent on one postprocess, not repeated.
    again, _ = behavior.postprocess("ran again")
    assert again == "ran again"


def test_behavior_preserves_inner_images() -> None:
    from novakit.tools.behavior import DefaultToolBehavior

    class _Images(DefaultToolBehavior):
        def postprocess(self, raw_content: str) -> tuple[str, list | None]:
            return "a cat", ["img-1"]

    behavior = RepairToolBehavior(SCHEMA, inner=_Images())
    behavior.normalize_input({"offset": "1"})

    content, images = behavior.postprocess("{}")

    assert content.endswith("a cat")
    assert images == ["img-1"]


def test_behavior_missing_required_is_left_for_the_executor() -> None:
    behavior = RepairToolBehavior(SCHEMA)

    assert behavior.normalize_input({"offset": 1}) == {"offset": 1}
    content, _ = behavior.postprocess("ok")
    assert content == "ok"


# ── through ToolsetBuilder.build ─────────────────────────────────────


@pytest.mark.asyncio
async def test_built_registry_repairs_through_call(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from novakit.tools.registry import ToolRegistry

    from nova.agent.toolset import ToolsetBuilder
    from nova.skills.service import SkillService
    from nova.tools.approval import ApprovalManager

    target = tmp_path / "note.py"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")

    registry = ToolRegistry()
    builder = ToolsetBuilder(
        registry=registry,
        skill_service=SkillService(skills_dir=tmp_path / "skills"),
        approval=ApprovalManager(),
        is_sub_agent=False,
    )
    await builder.build()

    result = await registry.call("read", filePath=f"`{target}`", offset="1", limit="2")

    assert result["success"] is True
    content = result["result"].content
    assert content.startswith("<repair_note>repairs: ")
    assert "strip_quotes" in content
    assert "type_coercion" in content
    assert "one" in content


@pytest.mark.asyncio
async def test_built_registry_behavior_normalizes_alias_and_types(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from novakit.tools.registry import ToolRegistry

    from nova.agent.toolset import ToolsetBuilder
    from nova.skills.service import SkillService
    from nova.tools.approval import ApprovalManager

    registry = ToolRegistry()
    builder = ToolsetBuilder(
        registry=registry,
        skill_service=SkillService(skills_dir=tmp_path / "skills"),
        approval=ApprovalManager(),
        is_sub_agent=False,
    )
    await builder.build()

    behavior = registry.behavior_for("read")
    normalized = behavior.normalize_input({"filePath": "`x.py`", "offset": "3"})

    # `read` declares filePath, so the spec alias table does not fire;
    # coercion and quote stripping still apply.
    assert normalized["filePath"] == "x.py"
    assert normalized["offset"] == 3

    content, _ = behavior.postprocess("body")
    assert content.startswith("<repair_note>repairs: ")
    assert json.dumps(normalized)  # arguments stay JSON-serializable
