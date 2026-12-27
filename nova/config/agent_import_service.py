"""Import one agent definition into the file catalog.

One implementation, two front doors: ``POST /api/agents/import`` and
``nova agent-import``. Key derivation, conflict policy, threat screening, and
the warning list have to agree between them, so none of that lives in the
route or in the CLI. The import is file to file: a parsed definition becomes
a ``<key>/IDENTITY.md`` in the chosen (``user`` or ``project``) scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from nova.config.agent_import import (
    AGENT_KEY_RE,
    AgentImportError,
    ParsedAgent,
    parse_agent_markdown,
    slugify_key,
)
from nova.settings import Settings


class AgentKeyError(AgentImportError):
    """The definition (or the caller's key) does not yield a usable agent key."""


class AgentExistsError(RuntimeError):
    """An agent with that key exists and the caller did not ask to replace it."""


@dataclass
class ImportOutcome:
    """What an import did, or would do for a dry run.

    Attributes:
        key: The agent key the definition maps to.
        agent: The record that was written (or would be).
        warnings: Everything the definition lost in translation.
        written: False for a dry run.
        replaced: True when an existing user definition was overwritten.
    """

    key: str
    agent: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    written: bool = True
    replaced: bool = False


def _screen(parsed: ParsedAgent) -> None:
    """Raise when the definition body, name, or description carries a threat."""
    from novakit.prompt.project_instructions import PROJECT_THREAT_CATEGORIES

    from nova.prompt.threat_patterns import has_threats

    blob = "\n".join([parsed.body, parsed.name, parsed.description])
    if has_threats(blob, categories=list(PROJECT_THREAT_CATEGORIES)):
        raise AgentImportError(
            "Agent definition matched a threat pattern and was refused."
        )


def _frontmatter_for(
    parsed: ParsedAgent, key: str, existing: dict[str, Any] | None
) -> dict[str, Any]:
    """Build the frontmatter to write, merging explicit fields over *existing*."""
    fields = parsed.fields
    frontmatter: dict[str, Any] = dict(existing or {})
    frontmatter["name"] = parsed.name or frontmatter.get("name") or key
    if "description" in fields:
        frontmatter["description"] = parsed.description
    if "mode" in fields:
        frontmatter["mode"] = parsed.mode
    if parsed.provider and parsed.model:
        frontmatter["model"] = f"{parsed.provider}/{parsed.model}"
        frontmatter.pop("provider", None)
    elif parsed.model:
        frontmatter["model"] = parsed.model
    elif parsed.provider and "provider" in fields:
        frontmatter["provider"] = parsed.provider
    if "reasoning_effort" in fields:
        if parsed.reasoning_effort:
            frontmatter["reasoning_effort"] = parsed.reasoning_effort
        else:
            frontmatter.pop("reasoning_effort", None)
    granted = sorted(
        name
        for name, value in parsed.tools.items()
        if value
        and name.split("(", 1)[0].strip().lower() not in parsed.denied_tools
    )
    if "tools" in fields and granted:
        frontmatter["tools"] = granted
    if "posture" in fields:
        frontmatter["posture"] = parsed.posture
    if "hidden" in fields:
        if parsed.hidden:
            frontmatter["hidden"] = True
        else:
            frontmatter.pop("hidden", None)
    if "workspace_dir" in fields and parsed.workspace_dir:
        frontmatter["workspace_dir"] = parsed.workspace_dir
    return frontmatter


def _describe(frontmatter: dict[str, Any], key: str, body: str) -> dict[str, Any]:
    """The record a dry run would write, in the shape the API returns."""
    model = str(frontmatter.get("model") or "")
    provider = str(frontmatter.get("provider") or "")
    if "/" in model:
        provider, model = model.split("/", 1)
    return {
        "key": key,
        "name": frontmatter.get("name", key),
        "description": frontmatter.get("description", ""),
        "model": model,
        "provider": provider,
        "reasoning_effort": frontmatter.get("reasoning_effort"),
        "tools": frontmatter.get("tools"),
        "workspace_dir": frontmatter.get("workspace_dir"),
        "mode": frontmatter.get("mode", "subagent"),
        "posture": frontmatter.get("posture", "read_only"),
        "hidden": bool(frontmatter.get("hidden", False)),
        "parents": [],
        "body": body,
    }


async def import_agent_definition(
    settings: Settings,
    *,
    content: str,
    source_name: str = "",
    key: str | None = None,
    parent_ids: list[str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    update: bool = False,
    dry_run: bool = False,
    scope: str = "user",
    workspace_dir: str | None = None,
) -> ImportOutcome:
    """Parse *content* and write an agent definition file in *scope*.

    Args:
        settings: Settings, for the agent directory under ``home``.
        content: The Markdown definition.
        source_name: File stem, used as the name when the frontmatter has none
            (opencode takes the agent name from the file name).
        key: Explicit key; otherwise derived from the name.
        parent_ids: Ignored with a warning: file-based agents have no parents.
        provider: Provider override. A definition's model alias (``sonnet``)
            cannot be resolved without the local provider list, so the caller
            supplies the pair.
        model: Model override.
        update: Replace an existing definition in the chosen scope instead of
            refusing. Conflicts are checked against that scope only, so a
            project import may shadow a user key of the same name.
        dry_run: Parse and resolve only; touches nothing on disk.
        scope: ``user`` (default) or ``project``.
        workspace_dir: Target workspace for ``project`` scope; required
            there. Distinct from any frontmatter ``workspace_dir`` carried
            by the definition itself.

    Returns:
        The outcome, including the warnings the definition produced.

    Raises:
        AgentImportError: The Markdown cannot be parsed, carries a threat,
            the scope is invalid, or ``project`` scope lacks *workspace_dir*.
        AgentKeyError: The derived or supplied key is not a valid agent key.
        AgentExistsError: The key is taken in the chosen scope and
            *update* is False.
    """
    if scope not in {"user", "project"}:
        raise AgentImportError(f"Invalid agent scope: {scope!r}.")
    if scope == "project" and not (workspace_dir and workspace_dir.strip()):
        raise AgentImportError("Project scope requires workspace_dir.")
    parsed = parse_agent_markdown(content)
    if model or provider:
        parsed = replace(
            parsed,
            model=model or parsed.model,
            provider=provider or parsed.provider,
        )
    _screen(parsed)
    derived = (key or slugify_key(parsed.name or source_name)).strip()
    if not AGENT_KEY_RE.match(derived):
        raise AgentKeyError(
            f"'{derived}' is not a valid agent key (3-32 chars of [a-z0-9-]); "
            "pass an explicit key."
        )

    from nova.agent.catalog import (
        _atomic_write as _catalog_atomic_write,
    )
    from nova.agent.catalog import (
        _read_frontmatter,
        agent_paths,
        get_agent_definition,
        invalidate_catalog,
    )

    _directory, path = agent_paths(derived, scope=scope, workspace_dir=workspace_dir)
    user_exists = path.is_file()
    if user_exists and not update:
        raise AgentExistsError(f"Agent '{derived}' already exists")

    warnings = list(parsed.warnings)
    if parent_ids:
        warnings.append("Ignored parent_ids: file-based agents have no parents.")
    existing_fm: dict[str, Any] | None = None
    existing_body = ""
    if user_exists:
        existing_fm, existing_body = _read_frontmatter(path)
    if not parsed.body.strip():
        if existing_fm is None:
            warnings.append(
                "No prompt body found; the agent uses the default identity."
            )
        else:
            warnings.append("No prompt body found; the existing IDENTITY.md is kept.")
    if not parsed.model:
        warnings.append("No model/provider set; choose one before chatting.")
    elif not parsed.provider:
        warnings.append("No provider set for the model; pass --provider.")

    frontmatter = _frontmatter_for(parsed, derived, existing_fm)
    body = parsed.body if parsed.body.strip() else existing_body

    if dry_run:
        return ImportOutcome(
            key=derived,
            agent=_describe(frontmatter, derived, body),
            warnings=warnings,
            written=False,
            replaced=user_exists,
        )

    from nova.agent.catalog import render_definition

    path.parent.mkdir(parents=True, exist_ok=True)
    _catalog_atomic_write(path, render_definition(frontmatter, body))
    invalidate_catalog()

    definition = get_agent_definition(
        derived, workspace_dir if scope == "project" else None
    )
    agent_record = (
        definition.to_record()
        if definition is not None
        else _describe(frontmatter, derived, body)
    )
    return ImportOutcome(
        key=derived,
        agent=agent_record,
        warnings=warnings,
        written=True,
        replaced=user_exists,
    )
