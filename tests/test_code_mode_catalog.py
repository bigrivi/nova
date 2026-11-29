"""Catalog bounds, search ranking, and whitelist filtering."""

from __future__ import annotations

import pytest

from nova.code_mode.catalog import ToolCatalog, build_signature


class _Tool:
    def __init__(
        self, name: str, description: str = "", schema: dict | None = None
    ) -> None:
        self.name = name
        self.description = description
        self.params_schema = schema or {}


class _Registry:
    def __init__(self, tools: list[_Tool]) -> None:
        self._tools = tools

    def list_tools(self) -> list[_Tool]:
        return list(self._tools)

    def get(self, name: str) -> _Tool | None:
        return next((t for t in self._tools if t.name == name), None)


def _big_registry(n: int = 500) -> _Registry:
    tools = [
        _Tool(
            f"mcp__server{i % 10}__tool_{i}",
            f"does thing number {i}",
            {"properties": {"path": {"type": "string"}}, "required": ["path"]},
        )
        for i in range(n)
    ]
    tools += [
        _Tool("read", "read a file", {"properties": {"filePath": {"type": "string"}}}),
        _Tool("code_mode", "must never list itself"),
    ]
    return _Registry(tools)


def test_large_directory_output_is_bounded() -> None:
    catalog = ToolCatalog(_big_registry())
    rendered = catalog.render_inline(max_chars=8000)
    assert len(rendered) <= 8000
    assert "search_tools" in rendered and "describe_tool" in rendered


def test_small_directory_lists_signatures() -> None:
    catalog = ToolCatalog(_big_registry(3))
    rendered = catalog.render_inline()
    assert "read(filePath?: string)" in rendered
    assert "search_tools" not in rendered


def test_search_ranking_exact_prefix_substring() -> None:
    catalog = ToolCatalog(_big_registry(50))
    assert catalog.search("read")[0].name == "read"
    hits = catalog.search("mcp__server1__tool_1")
    assert hits[0].name == "mcp__server1__tool_1"
    prefixed = catalog.search("mcp__server1")
    assert prefixed and all(h.name.startswith("mcp__server1") for h in prefixed[:5])
    assert catalog.search("read", limit=2) == catalog.search("read")[:2]


def test_describe_returns_signature_and_schema() -> None:
    catalog = ToolCatalog(_big_registry(3))
    text = catalog.describe("read")
    assert "read(" in text and "filePath" in text
    with pytest.raises(KeyError):
        catalog.describe("nope")


def test_whitelist_and_self_exclusion() -> None:
    catalog = ToolCatalog(_big_registry(), allowed_names=frozenset({"read"}))
    assert len(catalog) == 1
    assert "code_mode" not in catalog
    assert catalog.search("tool") == []


def test_entry_public_accessor() -> None:
    catalog = ToolCatalog(_big_registry(3))
    assert catalog.entry("read").name == "read"
    assert catalog.entry("read").namespace == "default"
    with pytest.raises(KeyError):
        catalog.entry("missing")


def test_build_signature_optional_marker() -> None:
    assert build_signature("f", None) == "f()"
    assert "opt?:" in build_signature(
        "f", {"properties": {"opt": {"type": "boolean"}}, "required": []}
    )


def _long_registry() -> _Registry:
    tools = [
        _Tool(
            "mcp__server__big",
            "d" * 2000,
            {
                "properties": {f"arg_{i}": {"type": "string"} for i in range(300)},
                "required": [],
            },
        ),
        _Tool(
            "mcp__server__huge_schema",
            "small",
            {
                "properties": {
                    "blob": {"type": "string", "description": "x" * 100_000}
                },
            },
        ),
    ]
    return _Registry(tools)


def test_search_output_strings_are_bounded() -> None:
    from nova.code_mode.catalog import (
        MAX_SEARCH_DESCRIPTION_CHARS,
        MAX_SEARCH_SIGNATURE_CHARS,
        TRUNCATION_MARKER,
    )

    catalog = ToolCatalog(
        _long_registry(), allowed_names=frozenset({"mcp__server__big"})
    )
    hits = catalog.search("mcp__server__big")

    assert len(hits) == 1
    assert len(hits[0].description) <= MAX_SEARCH_DESCRIPTION_CHARS + len(
        TRUNCATION_MARKER
    )
    assert len(hits[0].signature) <= MAX_SEARCH_SIGNATURE_CHARS + len(TRUNCATION_MARKER)
    assert hits[0].description.endswith(TRUNCATION_MARKER)
    assert hits[0].signature.endswith(TRUNCATION_MARKER)


def test_describe_schema_json_is_capped_with_a_marker() -> None:
    from nova.code_mode.catalog import MAX_SCHEMA_JSON_CHARS, TRUNCATION_MARKER

    catalog = ToolCatalog(
        _long_registry(), allowed_names=frozenset({"mcp__server__huge_schema"})
    )
    text = catalog.describe("mcp__server__huge_schema")

    assert TRUNCATION_MARKER in text
    assert len(text) <= 500 + 2000 + MAX_SCHEMA_JSON_CHARS + 3 * len(TRUNCATION_MARKER)


def test_a_large_directory_stays_bounded_end_to_end() -> None:
    tools = [
        _Tool(f"mcp__server__tool_{i}", "d" * 2000, {"properties": {}})
        for i in range(500)
    ]
    catalog = ToolCatalog(_Registry(tools))

    assert len(catalog.render_inline(max_chars=8000)) <= 8000
    for hit in catalog.search("mcp__server__tool_1"):
        assert len(hit.description) <= 500 + len("...[truncated]")


def test_mcp_namespaces_group_by_server() -> None:
    from nova.code_mode.catalog import _namespace

    assert _namespace("mcp__github__star") == "mcp__github"
    assert _namespace("mcp__github__a__b") == "mcp__github"
    assert _namespace("mcp__github") == "mcp"
    assert _namespace("plain__tool") == "plain"
    assert _namespace("read_file") == "read"
    assert _namespace("read") == "default"


def test_large_directory_summary_groups_mcp_by_server() -> None:
    catalog = ToolCatalog(_big_registry(100))
    assert catalog.entry("mcp__server1__tool_1").namespace == "mcp__server1"

    rendered = catalog.render_inline(max_chars=10)

    for i in range(10):
        assert f"mcp__server{i} (10)" in rendered
    assert "mcp (" not in rendered
