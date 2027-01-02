"""File-based agent catalog: the single source of truth for agent definitions.

Definitions live in ``<scope>/<key>/IDENTITY.md`` (frontmatter + body), with
optional ``SOUL.md``/``USER.md``/``MEMORY.md`` beside it. Scopes, low to high
precedence: builtin (packaged ``nova/agents/``), user (``$NOVA_HOME/agents/``),
project (``<dir>/.nova/agents/`` discovered from the workspace upward to the
git root inclusive, or the filesystem root; nearer wins).
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from nova.config.agent_import import (
    AGENT_KEY_RE,
    AgentImportError,
    parse_agent_markdown,
)

logger = logging.getLogger(__name__)

RESERVED_KEYS = frozenset({"main", "plan"})
OPTIONAL_FILES = ("SOUL.md", "USER.md", "MEMORY.md")
_SCOPES = ("builtin", "user", "project")

# Plugin (memory) agents are supplied through this hook so the catalog never
# imports the plugin manager (which imports the settings/catalog stack).
# PluginManager registers a provider returning its in-memory specs as plain
# dicts; None means no plugin layer. Priority: builtin < plugin < user <
# project, so user files always win over a memory spec with the same key.
MemoryAgentProvider = Callable[[], Iterable[Mapping[str, Any]]]
_memory_source: MemoryAgentProvider | None = None


def register_memory_source(provider: MemoryAgentProvider | None) -> None:
    """Register (or clear, with None) the plugin memory-agent provider.

    Args:
        provider: Callable returning structural memory-agent dicts, or None
            to remove the plugin layer from the catalog.
    """
    global _memory_source
    _memory_source = provider


def _memory_specs(
    memory_agents: Iterable[Mapping[str, Any]] | None = None,
) -> list[Mapping[str, Any]]:
    """Resolve memory specs from the explicit argument or the registered hook."""
    if memory_agents is not None:
        return list(memory_agents)
    if _memory_source is None:
        return []
    try:
        return list(_memory_source())
    except Exception:
        logger.warning("agent catalog: memory agent provider failed", exc_info=True)
        return []


def _memory_fingerprint_component(
    memory_agents: Iterable[Mapping[str, Any]] | None = None,
) -> str:
    """Cheap hash of sorted ``(key, fingerprint)`` pairs for cache keys."""
    specs = _memory_specs(memory_agents)
    if not specs:
        return ""
    joined = ",".join(
        sorted(f"{spec.get('key', '')}:{spec.get('fingerprint', '')}" for spec in specs)
    )
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class AgentDefinition:
    """One agent definition resolved from the catalog.

    Attributes:
        key: Directory name, unique within a catalog.
        name: Display name (defaults to the key).
        description: One-line description for rosters and pickers.
        mode: ``primary`` or ``subagent``.
        model: Model id, or empty to inherit the route.
        provider: Provider key, or empty to inherit the route.
        reasoning_effort: Default reasoning level, or None.
        tools: Exact tool allowlist; None means the posture preset decides.
        posture: ``full`` or ``read_only``.
        hidden: Hidden from optional (sub-agent) listings.
        workspace_dir: Explicit workspace override from frontmatter, or None.
        identity_dir: Directory holding IDENTITY.md and the optional files,
            or None for a plugin (memory) definition.
        source_path: Absolute path of the IDENTITY.md this came from, or
            the ``memory://<plugin>/<key>`` sentinel for memory definitions.
        scope: ``builtin``, ``plugin``, ``user``, or ``project``.
        updated_at: Source file mtime, ms epoch (load time for memory).
        plugin: Owning plugin name for memory definitions, else empty.
        fingerprint: Spec fingerprint for memory definitions, else empty.
        identity_md: Persona body for memory definitions, else empty.
    """

    key: str
    name: str
    description: str
    mode: str
    model: str
    provider: str
    reasoning_effort: str | None
    tools: list[str] | None
    posture: str
    hidden: bool
    workspace_dir: str | None
    identity_dir: Path | None
    source_path: Path | str
    scope: str
    updated_at: int
    plugin: str = ""
    fingerprint: str = ""
    identity_md: str = ""

    def to_record(self) -> dict[str, Any]:
        """Return the dict shape rosters and the HTTP API consume.

        Returns:
            A plain dict mirroring the old ``agents`` row columns.
        """
        record: dict[str, Any] = {
            "key": self.key,
            "name": self.name,
            "description": self.description,
            "model": self.model,
            "provider": self.provider,
            "reasoning_effort": self.reasoning_effort,
            "tools": list(self.tools) if self.tools is not None else None,
            "posture": self.posture,
            "hidden": self.hidden,
            "workspace_dir": self.workspace_dir,
            "mode": self.mode,
            "identity_dir": str(self.identity_dir) if self.identity_dir else "",
            "source_path": str(self.source_path),
            "scope": self.scope,
            "source": self.scope,
            "created_at": self.updated_at,
            "updated_at": self.updated_at,
            "parents": [],
        }
        if self.scope == "plugin":
            record["plugin"] = self.plugin
            record["fingerprint"] = self.fingerprint
        return record

    @property
    def resolved_workspace_dir(self) -> Path | None:
        """The directory personality files are read from.

        An explicit frontmatter ``workspace_dir`` wins; otherwise the
        definition's own directory. Memory definitions have no directory,
        so they resolve to None (callers fall back to the user overlay dir).

        Returns:
            Absolute workspace/identity directory, or None for memory agents.
        """
        if self.workspace_dir:
            return Path(self.workspace_dir).expanduser().resolve()
        return self.identity_dir


def builtin_agents_dir() -> Path:
    """Return the packaged builtin agents directory.

    Returns:
        ``nova/agents/`` inside the package.
    """
    return Path(__file__).resolve().parent.parent / "agents"


def user_agents_dir() -> Path:
    """Return the user-scope agents directory (`$NOVA_HOME/agents`).

    Returns:
        The user agents root, read from current settings on every call.
    """
    from nova.settings import get_settings

    return get_settings().home / "agents"


def project_agents_root(workspace_dir: str | Path) -> Path:
    """Return the project agents root for writing under *workspace_dir*.

    The workspace is resolved (``expanduser`` + ``resolve``; a file path
    contributes its parent). The write root is the nearest ancestor
    containing ``.git`` (inclusive) — so a workspace inside a repository
    writes at the repository root — or the workspace itself when no
    ancestor has ``.git``.

    Args:
        workspace_dir: Target workspace directory (or a file inside it).

    Returns:
        ``<root>/.nova/agents`` for the resolved write root.

    Raises:
        ValueError: When *workspace_dir* is empty or invalid.
    """
    if workspace_dir is None or not str(workspace_dir).strip():
        raise ValueError("Project scope requires a workspace_dir.")
    start = Path(workspace_dir).expanduser().resolve()
    if start.is_file():
        start = start.parent
    current = start
    while True:
        if (current / ".git").exists():
            return (current / ".nova" / "agents").resolve()
        if current.parent == current:
            return (start / ".nova" / "agents").resolve()
        current = current.parent


def _project_roots(workspace_dir: str | Path | None) -> list[Path]:
    """Project ``.nova/agents`` roots, far to near, for *workspace_dir*.

    Args:
        workspace_dir: Starting directory, or None for no project scope.

    Returns:
        Candidate roots ordered far (git root / filesystem root) to near.
    """
    if workspace_dir is None:
        return []
    start = Path(workspace_dir).expanduser().resolve()
    if start.is_file():
        start = start.parent
    chain: list[Path] = []
    current = start
    while True:
        chain.append(current)
        if (current / ".git").exists():
            break
        if current.parent == current:
            break
        current = current.parent
    roots: list[Path] = []
    seen: set[Path] = set()
    user_dir = user_agents_dir().resolve()
    for ancestor in reversed(chain):
        root = (ancestor / ".nova" / "agents").resolve()
        if root in seen or root == user_dir:
            continue
        seen.add(root)
        roots.append(root)
    return roots


def discover_agent_roots(
    workspace_dir: str | Path | None = None,
) -> list[tuple[str, Path]]:
    """Return ``(scope, root)`` pairs in ascending precedence order.

    Args:
        workspace_dir: Optional workspace for project-scope discovery.

    Returns:
        Builtin, then user, then project roots far to near.
    """
    pairs: list[tuple[str, Path]] = [
        ("builtin", builtin_agents_dir()),
        ("user", user_agents_dir()),
    ]
    pairs.extend(("project", root) for root in _project_roots(workspace_dir))
    return pairs


# Backward-friendly alias matching the plan's naming.
discover_agent_dir = discover_agent_roots


def _candidates(
    roots: list[tuple[str, Path]],
) -> list[tuple[str, Path, str, Path, Path]]:
    """Enumerate ``(scope, root, key, identity_dir, identity_file)`` tuples."""
    out: list[tuple[str, Path, str, Path, Path]] = []
    seen_roots: set[Path] = set()
    for scope, root in roots:
        try:
            resolved_root = root.resolve()
        except OSError:
            continue
        if resolved_root in seen_roots:
            continue
        seen_roots.add(resolved_root)
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            logger.warning("agent catalog: cannot list %s", root, exc_info=True)
            continue
        for child in children:
            if not child.is_dir():
                continue
            identity = child / "IDENTITY.md"
            if identity.is_file():
                out.append((scope, resolved_root, child.name, child, identity))
    return out


def catalog_fingerprint(
    roots: list[tuple[str, Path]] | None = None,
    workspace_dir: str | Path | None = None,
) -> tuple[tuple[str, int, int], ...]:
    """Stat candidate files (without reading them) into a change fingerprint.

    Args:
        roots: Explicit ``(scope, root)`` pairs; discovered when omitted.
        workspace_dir: Workspace used for discovery when roots are omitted.

    Returns:
        Sorted ``(path, mtime_ns, size)`` tuples plus root markers.
    """
    pairs = roots if roots is not None else discover_agent_roots(workspace_dir)
    entries: list[tuple[str, int, int]] = [
        (f"root:{scope}:{root}", 0, 0) for scope, root in pairs
    ]
    for _scope, _root, _key, identity_dir, identity_file in _candidates(pairs):
        for path in (identity_file, *(identity_dir / n for n in OPTIONAL_FILES)):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((str(path), stat.st_mtime_ns, stat.st_size))
    memory_component = _memory_fingerprint_component()
    if memory_component:
        entries.append((f"memory:{memory_component}", 0, 0))
    return tuple(sorted(entries))


_cache: dict[
    str, tuple[tuple[tuple[str, int, int], ...], dict[str, AgentDefinition]]
] = {}


def invalidate_catalog() -> None:
    """Drop every cached catalog; the next read rescans from disk."""
    _cache.clear()


def _parse_definition(
    *,
    scope: str,
    key: str,
    identity_dir: Path,
    identity_file: Path,
    builtin: AgentDefinition | None,
) -> AgentDefinition | None:
    """Parse one IDENTITY.md into a definition, or None when it must be skipped."""
    try:
        text = identity_file.read_text(encoding="utf-8")
    except OSError:
        logger.warning("agent catalog: cannot read %s", identity_file, exc_info=True)
        return None
    try:
        updated_at = int(identity_file.stat().st_mtime * 1000)
    except OSError:
        updated_at = 0

    if builtin is not None:
        name, description = builtin.name, builtin.description
        mode, posture = builtin.mode, builtin.posture
        model, provider = builtin.model, builtin.provider
        reasoning_effort: str | None = builtin.reasoning_effort
        tools: list[str] | None = (
            list(builtin.tools) if builtin.tools is not None else None
        )
        hidden = builtin.hidden
        workspace_dir: str | None = builtin.workspace_dir
    else:
        name, description = key, ""
        mode, posture = "subagent", "read_only"
        model, provider = "", ""
        reasoning_effort = None
        tools = None
        hidden = False
        workspace_dir = None

    body = text.strip()
    if text.lstrip().startswith("---"):
        try:
            parsed = parse_agent_markdown(text)
        except AgentImportError:
            logger.warning(
                "agent catalog: skipping %s (bad frontmatter)", identity_file
            )
            return None
        body = parsed.body
        fields = parsed.fields
        if "name" in fields and parsed.name:
            name = parsed.name
        if "description" in fields and parsed.description:
            description = parsed.description
        if "mode" in fields:
            mode = parsed.mode
        if "model" in fields or "provider" in fields:
            model, provider = parsed.model, parsed.provider
        if "reasoning_effort" in fields:
            reasoning_effort = parsed.reasoning_effort
        if "hidden" in fields:
            hidden = parsed.hidden
        if "workspace_dir" in fields:
            workspace_dir = parsed.workspace_dir or None
        if fields & {"tools", "permission", "disallowedTools"}:
            granted = sorted(
                tool_name
                for tool_name, value in parsed.tools.items()
                if value
                and tool_name.split("(", 1)[0].strip().lower()
                not in parsed.denied_tools
            )
            tools = granted or None
            posture = parsed.posture
        elif "posture" in fields:
            posture = parsed.posture

    if mode not in {"primary", "subagent"}:
        mode = "subagent" if builtin is None else "primary"
    if posture not in {"full", "read_only"}:
        posture = "read_only"

    if scope != "builtin":
        from novakit.prompt.project_instructions import PROJECT_THREAT_CATEGORIES

        from nova.prompt.threat_patterns import has_threats

        parts = [body, name, description]
        for filename in OPTIONAL_FILES:
            optional = identity_dir / filename
            if optional.is_file():
                try:
                    parts.append(optional.read_text(encoding="utf-8"))
                except OSError:
                    logger.warning(
                        "agent catalog: cannot read %s", optional, exc_info=True
                    )
        if has_threats("\n".join(parts), categories=list(PROJECT_THREAT_CATEGORIES)):
            logger.warning(
                "agent catalog: skipping %s (threat pattern matched)", identity_file
            )
            return None

    return AgentDefinition(
        key=key,
        name=name,
        description=description,
        mode=mode,
        model=model,
        provider=provider,
        reasoning_effort=reasoning_effort,
        tools=tools,
        posture=posture,
        hidden=hidden,
        workspace_dir=workspace_dir,
        identity_dir=identity_dir.resolve(),
        source_path=identity_file.resolve(),
        scope=scope,
        updated_at=updated_at,
    )


def _memory_definition(
    spec: Mapping[str, Any],
    builtin: AgentDefinition | None = None,
) -> AgentDefinition | None:
    """Build a plugin-scope definition from one structural memory spec.

    Args:
        spec: Structural dict (key, name, description, posture, tools, mode,
            identity_md, model, provider, reasoning_effort, hidden, plugin,
            fingerprint, loaded_at_ms) as produced by the plugin manager.
        builtin: Builtin definition to inherit empty fields from, if any.

    Returns:
        The memory definition, or None when the key is invalid.
    """
    from nova.agent.posture import normalize_posture

    key = str(spec.get("key") or "")
    if not AGENT_KEY_RE.match(key):
        logger.warning("agent catalog: skipping invalid memory key %r", key)
        return None
    plugin = str(spec.get("plugin") or "")
    raw_model = str(spec.get("model") or "")
    provider = str(spec.get("provider") or "")
    model = raw_model
    if "/" in raw_model:
        split_provider, _, split_model = raw_model.partition("/")
        provider = provider or split_provider.strip()
        model = split_model.strip()
    mode = str(spec.get("mode") or "")
    if mode not in {"primary", "subagent"}:
        mode = builtin.mode if builtin is not None else "subagent"
    raw_tools = spec.get("tools")
    tools: list[str] | None = (
        [str(tool) for tool in raw_tools] if isinstance(raw_tools, list) else None
    )
    if tools is not None and builtin is not None and not tools:
        tools = None
    loaded_at = spec.get("loaded_at_ms")
    return AgentDefinition(
        key=key,
        name=str(spec.get("name") or (builtin.name if builtin else "") or key),
        description=str(
            spec.get("description") or (builtin.description if builtin else "")
        ),
        mode=mode,
        model=model,
        provider=provider,
        reasoning_effort=(
            str(spec["reasoning_effort"])
            if spec.get("reasoning_effort")
            else (builtin.reasoning_effort if builtin else None)
        ),
        tools=tools,
        posture=normalize_posture(
            str(spec.get("posture") or (builtin.posture if builtin else "full"))
        ),
        hidden=bool(spec.get("hidden", False)),
        workspace_dir=None,
        identity_dir=None,
        source_path=f"memory://{plugin}/{key}",
        scope="plugin",
        updated_at=int(loaded_at) if isinstance(loaded_at, (int, float)) else 0,
        plugin=plugin,
        fingerprint=str(spec.get("fingerprint") or ""),
        identity_md=str(spec.get("identity_md") or ""),
    )


def load_catalog(
    workspace_dir: str | Path | None = None,
    memory_agents: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, AgentDefinition]:
    """Scan every scope and return the catalog, nearer scopes winning.

    Precedence, low to high: builtin, plugin (memory), user file, project.

    A user file that also has a memory (plugin) spec is a diff-only overlay
    when its body is empty (frontmatter-only file): fields the file does not
    set inherit from the memory spec, and the effective ``identity_md``
    comes from the memory spec. A user file with a non-empty body wins
    entirely, as before (legacy full overlays keep their semantics).

    Args:
        workspace_dir: Optional workspace for project-scope discovery.
        memory_agents: Explicit memory specs; when omitted, the provider
            registered via :func:`register_memory_source` is consulted.

    Returns:
        Mapping of agent key to its winning definition.
    """
    roots = discover_agent_roots(workspace_dir)
    candidates = _candidates(roots)

    builtin_map: dict[str, AgentDefinition] = {}
    for scope, root, key, identity_dir, identity_file in candidates:
        if scope != "builtin":
            continue
        if not AGENT_KEY_RE.match(key):
            logger.warning("agent catalog: skipping invalid builtin key %r", key)
            continue
        resolved_dir = identity_dir.resolve()
        if not resolved_dir.is_relative_to(root):
            logger.warning("agent catalog: skipping %s (escapes its scope)", key)
            continue
        definition = _parse_definition(
            scope=scope,
            key=key,
            identity_dir=identity_dir,
            identity_file=identity_file,
            builtin=None,
        )
        if definition is not None:
            builtin_map[key] = definition

    catalog: dict[str, AgentDefinition] = dict(builtin_map)
    memory_map: dict[str, AgentDefinition] = {}
    for spec in _memory_specs(memory_agents):
        definition = _memory_definition(
            spec, builtin_map.get(str(spec.get("key") or ""))
        )
        if definition is not None:
            catalog[definition.key] = definition
            memory_map[definition.key] = definition
    for scope, root, key, identity_dir, identity_file in candidates:
        if scope == "builtin":
            continue
        if not AGENT_KEY_RE.match(key):
            logger.warning("agent catalog: skipping invalid key %r in %s", key, root)
            continue
        if scope == "project" and key in RESERVED_KEYS:
            continue
        resolved_dir = identity_dir.resolve()
        if not resolved_dir.is_relative_to(root):
            logger.warning("agent catalog: skipping %s (escapes its scope)", key)
            continue
        # A user-scope file over a memory spec inherits unset fields from
        # the memory definition (the same fallback role a builtin plays).
        memory_definition = memory_map.get(key) if scope == "user" else None
        definition = _parse_definition(
            scope=scope,
            key=key,
            identity_dir=identity_dir,
            identity_file=identity_file,
            builtin=memory_definition or builtin_map.get(key),
        )
        if definition is not None:
            if (
                memory_definition is not None
                and not read_identity_body(identity_file).strip()
            ):
                definition = replace(
                    definition, identity_md=memory_definition.identity_md
                )
            catalog[key] = definition
    return catalog


def get_catalog(
    workspace_dir: str | Path | None = None,
) -> dict[str, AgentDefinition]:
    """Return the catalog, rescanning only when the fingerprint changed.

    Args:
        workspace_dir: Optional workspace for project-scope discovery.

    Returns:
        Cached or freshly loaded catalog keyed by agent key.
    """
    cache_key = str(Path(workspace_dir).expanduser().resolve()) if workspace_dir else ""
    fingerprint = catalog_fingerprint(workspace_dir=workspace_dir)
    cached = _cache.get(cache_key)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    catalog = load_catalog(workspace_dir)
    _cache[cache_key] = (fingerprint, catalog)
    return catalog


def get_agent_definition(
    key: str, workspace_dir: str | Path | None = None
) -> AgentDefinition | None:
    """Look one definition up by key.

    Args:
        key: Agent key.
        workspace_dir: Optional workspace for project-scope discovery.

    Returns:
        The definition, or None when the key is unknown.
    """
    return get_catalog(workspace_dir).get(key)


def subagent_definitions(
    workspace_dir: str | Path | None = None,
) -> list[AgentDefinition]:
    """Return visible sub-agent definitions sorted by name.

    Args:
        workspace_dir: Optional workspace for project-scope discovery.

    Returns:
        Definitions with ``mode == "subagent"`` and not hidden.
    """
    return sorted(
        (
            definition
            for definition in get_catalog(workspace_dir).values()
            if definition.mode == "subagent" and not definition.hidden
        ),
        key=lambda definition: definition.name,
    )


def primary_definitions(
    workspace_dir: str | Path | None = None,
) -> list[AgentDefinition]:
    """Return primary definitions sorted by name.

    Args:
        workspace_dir: Optional workspace for project-scope discovery.

    Returns:
        Definitions with ``mode == "primary"``.
    """
    return sorted(
        (
            definition
            for definition in get_catalog(workspace_dir).values()
            if definition.mode == "primary"
        ),
        key=lambda definition: definition.name,
    )


def read_identity_body(path: Path) -> str:
    """Return an IDENTITY.md file's body, frontmatter stripped when present.

    Args:
        path: IDENTITY.md path; a missing or unparsable file yields its raw
            text (or empty when missing).

    Returns:
        The persona body text.
    """
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8")
    if text.lstrip().startswith("---"):
        try:
            return parse_agent_markdown(text).body
        except AgentImportError:
            return text.strip()
    return text.strip()


def agent_paths(
    key: str,
    *,
    scope: str = "user",
    workspace_dir: str | Path | None = None,
) -> tuple[Path, Path]:
    """Return the ``(directory, IDENTITY.md)`` paths for *key* in *scope*.

    Args:
        key: Agent key; must be a valid agent key.
        scope: ``user`` (default) or ``project``.
        workspace_dir: Target workspace for ``project`` scope; required
            there and ignored for ``user`` scope. This is the directory the
            project definition is written under (see
            :func:`project_agents_root`), not a frontmatter override.

    Returns:
        Directory and file paths under the chosen scope's agents root.

    Raises:
        ValueError: When *key* is invalid, *scope* is not ``user``/``project``,
            or ``project`` scope has no *workspace_dir*.
    """
    if not AGENT_KEY_RE.match(key):
        raise ValueError(f"Invalid agent key: {key!r}")
    if scope == "user":
        base = user_agents_dir()
    elif scope == "project":
        if workspace_dir is None or not str(workspace_dir).strip():
            raise ValueError("Project scope requires workspace_dir.")
        base = project_agents_root(workspace_dir)
    else:
        raise ValueError(f"Invalid agent scope: {scope!r}")
    directory = base / key
    return directory, directory / "IDENTITY.md"


def _atomic_write(path: Path, text: str) -> None:
    """Write *text* to *path* atomically (temp file + os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp-{os.getpid()}"
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            logger.warning("agent catalog: cannot clean temp %s", tmp, exc_info=True)
        raise


def render_definition(frontmatter: dict[str, Any], body: str) -> str:
    """Render frontmatter + body as one Markdown definition.

    Args:
        frontmatter: YAML mapping for the ``---`` block.
        body: Markdown body, written after the frontmatter.

    Returns:
        The full file text.
    """
    dumped = (
        yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True)
        if frontmatter
        else ""
    )
    text = f"---\n{dumped}---\n"
    if body.strip():
        text += f"\n{body.rstrip()}\n"
    return text


def write_agent_definition(
    key: str,
    *,
    name: str = "",
    description: str = "",
    mode: str = "subagent",
    model: str = "",
    provider: str = "",
    reasoning_effort: str | None = None,
    tools: list[str] | None = None,
    posture: str = "",
    hidden: bool = False,
    workspace_dir: str | Path = "",
    body: str = "",
    scope: str = "user",
    project_workspace_dir: str | Path | None = None,
) -> Path:
    """Write (or rewrite) a definition file atomically in the chosen scope.

    Args:
        key: Agent key.
        name: Display name; defaults to the key.
        description: One-line description.
        mode: ``primary`` or ``subagent``.
        model: Model id.
        provider: Provider key.
        reasoning_effort: Default reasoning level.
        tools: Exact tool allowlist.
        posture: ``full`` or ``read_only``; omitted when empty.
        hidden: Whether the agent is hidden from sub-agent listings.
        workspace_dir: Explicit workspace override written to frontmatter.
            For ``project`` scope, when *project_workspace_dir* is omitted,
            a non-empty value is instead read as the target workspace (the
            historical single-parameter spelling) and not written to
            frontmatter.
        body: Markdown body (the persona).
        scope: ``user`` (default) or ``project``.
        project_workspace_dir: Target workspace for ``project`` scope,
            separate from the frontmatter *workspace_dir* override above.

    Returns:
        Path of the written IDENTITY.md.

    Raises:
        ValueError: When *scope* is invalid, or ``project`` scope has no
            target workspace.
    """
    target_workspace: str | Path | None = project_workspace_dir
    frontmatter_workspace = str(workspace_dir or "")
    if scope == "project" and target_workspace is None and frontmatter_workspace:
        target_workspace = frontmatter_workspace
        frontmatter_workspace = ""
    frontmatter: dict[str, Any] = {"name": name or key}
    if description:
        frontmatter["description"] = description
    frontmatter["mode"] = mode
    if provider and model:
        frontmatter["model"] = f"{provider}/{model}"
    elif model:
        frontmatter["model"] = model
    if provider and not model:
        frontmatter["provider"] = provider
    if reasoning_effort:
        frontmatter["reasoning_effort"] = reasoning_effort
    if tools:
        frontmatter["tools"] = list(tools)
    if posture:
        frontmatter["posture"] = posture
    if hidden:
        frontmatter["hidden"] = True
    if frontmatter_workspace:
        frontmatter["workspace_dir"] = frontmatter_workspace
    _directory, path = agent_paths(key, scope=scope, workspace_dir=target_workspace)
    _atomic_write(path, render_definition(frontmatter, body))
    invalidate_catalog()
    return path


def _read_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    """Split a definition file into ``(frontmatter, body)``; bare files yield ``({}, text)``."""
    from nova.config.agent_import import _FRONTMATTER_RE

    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return {}, text.strip()
    loaded = yaml.safe_load(match.group("frontmatter")) or {}
    frontmatter = (
        {str(k): v for k, v in loaded.items()} if isinstance(loaded, dict) else {}
    )
    return frontmatter, text[match.end() :].strip()


def update_agent_frontmatter(key: str, updates: dict[str, Any]) -> Path:
    """Merge *updates* into a user-scope definition's frontmatter, keeping its body.

    A value of None removes the key.

    Args:
        key: Agent key (user scope).
        updates: Frontmatter keys to set or (with None) remove.

    Returns:
        Path of the rewritten IDENTITY.md.
    """
    _directory, path = agent_paths(key)
    frontmatter, body = _read_frontmatter(path)
    for update_key, value in updates.items():
        if value is None:
            frontmatter.pop(update_key, None)
        else:
            frontmatter[update_key] = value
    _atomic_write(path, render_definition(frontmatter, body))
    invalidate_catalog()
    return path


def delete_agent_definition(key: str) -> bool:
    """Delete a user-scope definition directory.

    Args:
        key: Agent key.

    Returns:
        True when a directory was removed.
    """
    directory, _path = agent_paths(key)
    if not directory.is_dir():
        return False
    shutil.rmtree(directory)
    invalidate_catalog()
    return True


def definition_record(definition: AgentDefinition) -> dict[str, Any]:
    """Return *definition* as a plain record dict (alias of ``to_record``).

    Args:
        definition: The definition to serialize.

    Returns:
        The record dict.
    """
    return definition.to_record()


__all__ = [
    "RESERVED_KEYS",
    "AgentDefinition",
    "agent_paths",
    "builtin_agents_dir",
    "catalog_fingerprint",
    "definition_record",
    "delete_agent_definition",
    "discover_agent_dir",
    "discover_agent_roots",
    "get_agent_definition",
    "get_catalog",
    "invalidate_catalog",
    "load_catalog",
    "primary_definitions",
    "project_agents_root",
    "register_memory_source",
    "render_definition",
    "subagent_definitions",
    "update_agent_frontmatter",
    "user_agents_dir",
    "write_agent_definition",
]
