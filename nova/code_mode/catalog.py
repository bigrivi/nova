"""Deterministic, bounded tool catalog for the Code Mode host bridge."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from novakit.tools.registry import ToolRegistry

#: Tools that must never appear in their own catalog (self-invocation loop).
EXCLUDED_TOOLS: frozenset[str] = frozenset({"code_mode"})

#: Model-visible output bounds. Search hits stay small so a 500-tool directory
#: cannot blow up one turn's context; schema JSON is capped the same way the
#: JS completion value already is (runtime.TRUNCATION_MARKER).
MAX_SEARCH_DESCRIPTION_CHARS: int = 500
MAX_SEARCH_SIGNATURE_CHARS: int = 2000
MAX_SCHEMA_JSON_CHARS: int = 32 * 1024
TRUNCATION_MARKER: str = "...[truncated]"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + TRUNCATION_MARKER


def _ts_type(json_type: str | None) -> str:
    """Map one JSON Schema type name to a TypeScript-ish annotation."""
    return {
        "string": "string",
        "number": "number",
        "integer": "number",
        "boolean": "boolean",
        "array": "unknown[]",
        "object": "object",
    }.get(json_type or "", "unknown")


def build_signature(name: str, schema: dict[str, Any] | None) -> str:
    """Render a TS-style ``name(req, opt?)`` signature from a params schema."""
    schema = schema or {}
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    parts = []
    for arg, spec in props.items():
        annotation = _ts_type(spec.get("type") if isinstance(spec, dict) else None)
        parts.append(
            f"{arg}: {annotation}" if arg in required else f"{arg}?: {annotation}"
        )
    return f"{name}({', '.join(parts)})"


def _namespace(name: str) -> str:
    """Group a tool name for the large-directory summary.

    MCP tools group by server -- ``mcp__github__star`` lands in ``mcp__github``,
    not in one ``mcp`` bucket -- so the summary names the server that owns the
    tools. Anything else groups by its first ``__`` (or ``_``) segment.
    """
    parts = name.split("__")
    if parts[0] == "mcp" and len(parts) >= 3 and parts[1]:
        return f"mcp__{parts[1]}"
    if "__" in name:
        return parts[0] or "default"
    if "_" in name:
        head = name.split("_", 1)[0]
        return head or "default"
    return "default"


@dataclass(frozen=True)
class CatalogEntry:
    """One whitelisted tool as the JS guest sees it."""

    name: str
    namespace: str
    description: str
    signature: str
    schema: dict[str, Any]


class ToolCatalog:
    """Bounded, deterministic view over a ToolRegistry.

    Args:
        registry: Source of truth for tools and schemas.
        allowed_names: Whitelist; None means every registered tool.
        exclude: Names never listed (Code Mode itself by default).
    """

    def __init__(
        self,
        registry: ToolRegistry,
        allowed_names: frozenset[str] | set[str] | None = None,
        exclude: frozenset[str] | set[str] = EXCLUDED_TOOLS,
    ) -> None:
        self._entries: dict[str, CatalogEntry] = {}
        for tool in registry.list_tools():
            if tool.name in exclude:
                continue
            if allowed_names is not None and tool.name not in allowed_names:
                continue
            schema = dict(tool.params_schema or {})
            self._entries[tool.name] = CatalogEntry(
                name=tool.name,
                namespace=_namespace(tool.name),
                description=tool.description or "",
                signature=build_signature(tool.name, schema),
                schema=schema,
            )

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, name: str) -> bool:
        return name in self._entries

    @staticmethod
    def _rank(name: str, description: str, query: str) -> int | None:
        """Lexical rank: exact < prefix < name-substring < description hit."""
        lname, ldesc = name.lower(), description.lower()
        if lname == query:
            return 0
        if lname.startswith(query):
            return 1
        if query in lname:
            return 2
        if query in ldesc:
            return 3
        return None

    def search(self, query: str, limit: int = 20) -> list[CatalogEntry]:
        """Deterministically ranked entries; ties break by name."""
        query = (query or "").strip().lower()
        if not query:
            ranked = sorted(self._entries.values(), key=lambda e: e.name)[:limit]
            # shortcut: stored entries are already short; truncate anyway so a
            # long description registered later cannot leak through uncapped.
            return [self._bound(e) for e in ranked]
        scored = []
        for entry in self._entries.values():
            rank = self._rank(entry.name, entry.description, query)
            if rank is not None:
                scored.append((rank, entry.name, entry))
        scored.sort(key=lambda item: (item[0], item[1]))
        return [self._bound(entry) for _, _, entry in scored[:limit]]

    @staticmethod
    def _bound(entry: CatalogEntry) -> CatalogEntry:
        """Copy with model-visible strings capped (search output boundary)."""
        return replace(
            entry,
            description=_truncate(entry.description, MAX_SEARCH_DESCRIPTION_CHARS),
            signature=_truncate(entry.signature, MAX_SEARCH_SIGNATURE_CHARS),
        )

    def entry(self, name: str) -> CatalogEntry:
        """One entry by name; raises KeyError when absent."""
        return self._entries[name]

    def describe(self, name: str) -> str:
        """Full signature plus schema for one tool; raises KeyError when absent."""
        entry = self._bound(self.entry(name))
        schema_json = json.dumps(entry.schema, ensure_ascii=False, default=str)
        if len(schema_json) > MAX_SCHEMA_JSON_CHARS:
            schema_json = schema_json[:MAX_SCHEMA_JSON_CHARS] + TRUNCATION_MARKER
        return f"{entry.signature}\n{entry.description}\n{schema_json}"

    def render_inline(self, max_chars: int = 8000) -> str:
        """Small directory: every TS signature. Large: per-server summary + hint."""
        if not self._entries:
            return "No tools available. Use search_tools/describe_tool."
        lines = [
            f"- {e.signature} -- {e.description}".rstrip(" -")
            for e in sorted(self._entries.values(), key=lambda e: e.name)
        ]
        full = "Available tools:\n" + "\n".join(lines)
        if len(full) <= max_chars:
            return full
        counts: dict[str, int] = {}
        for entry in self._entries.values():
            counts[entry.namespace] = counts.get(entry.namespace, 0) + 1
        summary = ", ".join(
            f"{namespace} ({count})" for namespace, count in sorted(counts.items())
        )
        return (
            f"{len(self._entries)} tools available: {summary}. "
            "Call search_tools(query) to find tools, "
            "describe_tool(name) for one tool's full signature and schema."
        )
