"""Agent configuration routes (file-catalog backed)."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from nova.agent.catalog import (
    _atomic_write,
    _memory_specs,
    agent_paths,
    delete_agent_definition,
    get_agent_definition,
    get_catalog,
    invalidate_catalog,
    render_definition,
    update_agent_frontmatter,
    write_agent_definition,
)
from nova.config.agent_import import AGENT_KEY_RE, AgentImportError
from nova.config.agent_import_service import (
    AgentExistsError,
    import_agent_definition,
)
from nova.config.effort import fit_agent_effort
from nova.constants import DEFAULT_AGENT_KEY
from nova.server.deps import get_settings
from nova.settings import Settings

router = APIRouter()


class AgentImportRequest(BaseModel):
    content: str
    key: str | None = None
    parent_ids: list[str] | None = None


class AgentCreateRequest(BaseModel):
    key: str
    name: str
    description: str = ""
    model: str = ""
    provider: str = ""
    reasoning_effort: str | None = None
    tools: list[str] | None = None
    workspace_dir: str | None = None
    parent_ids: list[str] | None = None
    posture: str = "full"
    mode: str = "primary"
    hidden: bool = False


def _display_names(settings: Settings, agent: dict) -> dict:
    """Attach provider/model display names to an agent record."""
    provider_key = agent.get("provider") or ""
    model_key = agent.get("model") or ""
    provider_name = provider_key
    model_name = model_key
    provider_config = settings.providers.get(provider_key)
    if provider_config is not None:
        provider_name = provider_config.name or provider_key
        model_config = provider_config.models.get(model_key)
        if isinstance(model_config, dict):
            model_name = model_config.get("name") or model_key
        elif model_config is not None:
            model_name = getattr(model_config, "name", None) or model_key
    return {**agent, "provider_name": provider_name, "model_name": model_name}


def _annotate(agent: dict) -> dict:
    """Derive the wire fields (kind, editable_fields, parents) for *agent*."""
    mode = agent.get("mode") or "primary"
    is_sub = mode == "subagent"
    kind = "sub" if is_sub else "main"
    if agent.get("scope") == "user":
        editable_fields = ["name", "description", "provider", "model", "tools", "mode"]
        if is_sub:
            editable_fields += ["posture"]
    else:
        editable_fields = []
    result = {
        **agent,
        "mode": mode,
        "kind": kind,
        "editable_fields": editable_fields,
        "parents": [],
    }
    if agent.get("scope") == "plugin":
        result["source"] = f"plugin:{agent.get('plugin') or ''}"
        result["editable"] = False
    return result


def _record(settings: Settings, definition: object) -> dict:
    """Serialize a definition with display names and wire annotations."""
    return _display_names(settings, _annotate(definition.to_record()))  # type: ignore[attr-defined]


@router.get("/api/agents")
async def list_agents(
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    catalog = get_catalog(workspace_dir)
    # The main agent (Nova) always leads the picker; the rest stay alphabetical.
    items = [
        _record(settings, catalog[key])
        for key in sorted(catalog, key=lambda key: (key != "main", key))
    ]
    return {"items": items}


@router.get("/api/agents/{key}")
async def get_agent(
    key: str,
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    definition = get_agent_definition(key, workspace_dir)
    if definition is None:
        raise HTTPException(status_code=404, detail=f"Agent '{key}' not found")
    return _record(settings, definition)


def _validate_scope(scope: str, workspace_dir: str | None) -> None:
    """Validate the ``scope``/``workspace_dir`` query pair for creation.

    Args:
        scope: Requested target scope, ``user`` or ``project``.
        workspace_dir: Target workspace for ``project`` scope. Distinct
            from the ``workspace_dir`` field in a create body, which is an
            agent frontmatter override, not the write target.

    Raises:
        HTTPException: 400 when the scope is invalid, or ``project`` scope
            has no *workspace_dir*.
    """
    if scope not in {"user", "project"}:
        raise HTTPException(status_code=400, detail=f"Invalid scope: {scope!r}")
    if scope == "project" and not (workspace_dir and workspace_dir.strip()):
        raise HTTPException(
            status_code=400, detail="Project scope requires workspace_dir."
        )


@router.post("/api/agents/import")
async def import_agent(
    body: AgentImportRequest,
    scope: str = "user",
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Create an agent from a Markdown definition (file to file).

    Query ``scope=project&workspace_dir=...`` imports into the project
    scope of that workspace; the default is user scope. The query
    ``workspace_dir`` is the write target and is unrelated to any
    frontmatter ``workspace_dir`` inside the definition.
    """
    _validate_scope(scope, workspace_dir)
    try:
        outcome = await import_agent_definition(
            settings,
            content=body.content,
            key=body.key,
            parent_ids=body.parent_ids,
            scope=scope,
            workspace_dir=workspace_dir,
        )
    except AgentImportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AgentExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {"agent": _annotate(outcome.agent), "warnings": outcome.warnings}


@router.post("/api/agents")
async def create_agent(
    body: AgentCreateRequest,
    scope: str = "user",
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Create an agent definition in the chosen scope.

    Query ``scope=project&workspace_dir=...`` writes a project definition
    under that workspace. The query ``workspace_dir`` is the write target;
    the body's ``workspace_dir`` field remains the separate frontmatter
    workspace override for the agent itself.
    """
    _validate_scope(scope, workspace_dir)
    if not AGENT_KEY_RE.match(body.key):
        raise HTTPException(
            status_code=400, detail="Agent key must be 3-32 chars: [a-z0-9-]"
        )
    lookup_workspace = workspace_dir if scope == "project" else None
    if get_agent_definition(body.key, lookup_workspace) is not None:
        raise HTTPException(
            status_code=409, detail=f"Agent '{body.key}' already exists"
        )
    mode = "subagent" if body.mode == "subagent" else "primary"
    write_agent_definition(
        body.key,
        name=body.name,
        description=body.description,
        mode=mode,
        model=body.model,
        provider=body.provider,
        reasoning_effort=body.reasoning_effort,
        tools=body.tools,
        posture=body.posture,
        hidden=body.hidden,
        workspace_dir=body.workspace_dir or "",
        body="",
        scope=scope,
        project_workspace_dir=workspace_dir if scope == "project" else None,
    )
    definition = get_agent_definition(body.key, lookup_workspace)
    if definition is None:  # pragma: no cover - just written
        raise HTTPException(status_code=500, detail="Agent could not be read back")
    return _record(settings, definition)


@router.delete("/api/agents/{key}")
async def delete_agent(
    key: str,
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    if key == DEFAULT_AGENT_KEY:
        raise HTTPException(
            status_code=400, detail=f"Cannot delete '{DEFAULT_AGENT_KEY}' agent"
        )
    definition = get_agent_definition(key, workspace_dir)
    if definition is None:
        raise HTTPException(status_code=404, detail=f"Agent '{key}' not found")
    if definition.scope == "plugin":
        raise HTTPException(
            status_code=409,
            detail=(
                f"Agent '{key}' is provided by plugin '{definition.plugin}'; "
                "disable the plugin instead of deleting it"
            ),
        )
    if definition.scope == "builtin":
        raise HTTPException(
            status_code=400, detail=f"Cannot delete built-in agent '{key}'"
        )
    if definition.scope != "user":
        raise HTTPException(
            status_code=403, detail=f"Agent '{key}' is read-only (project scope)"
        )
    if not delete_agent_definition(key):
        raise HTTPException(status_code=404, detail=f"Agent '{key}' not found")
    return {"status": "deleted", "key": key}


@router.patch("/api/agents/{key}")
async def update_agent(
    key: str,
    body: dict,
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    model = body.get("model")
    provider = body.get("provider")
    if not model or not provider:
        raise HTTPException(status_code=400, detail="model and provider are required")
    definition = get_agent_definition(key, workspace_dir)
    if definition is None:
        raise HTTPException(status_code=404, detail=f"Agent '{key}' not found")
    if definition.scope == "plugin":
        # Patching a memory agent writes a diff-only user overlay: only the
        # fields present in the request body are written, and the body is
        # written only when it differs from the plugin spec's body. The
        # catalog inherits the remaining fields (and the body, when the
        # overlay body is empty) from the memory spec at load time.
        frontmatter: dict[str, object] = {"model": f"{provider}/{model}"}
        if "reasoning_effort" in body:
            fitted = fit_agent_effort(
                str(provider), str(model), body.get("reasoning_effort")
            )
            if fitted:
                frontmatter["reasoning_effort"] = fitted
        if "tools" in body and body.get("tools"):
            frontmatter["tools"] = [str(tool) for tool in body["tools"]]
        for field in ("name", "description", "mode", "posture", "workspace_dir"):
            if field in body and body.get(field):
                frontmatter[field] = body[field]
        if "hidden" in body:
            frontmatter["hidden"] = bool(body["hidden"])
        raw_body = body.get("body", body.get("identity_md"))
        overlay_body = ""
        if (
            isinstance(raw_body, str)
            and raw_body.strip()
            and raw_body.strip() != definition.identity_md.strip()
        ):
            overlay_body = raw_body
        _directory, path = agent_paths(key)
        _atomic_write(path, render_definition(frontmatter, overlay_body))
        invalidate_catalog()
        updated = get_agent_definition(key, workspace_dir)
        if updated is None:  # pragma: no cover - just written
            raise HTTPException(status_code=500, detail="Agent could not be read back")
        return _record(settings, updated)
    if definition.scope != "user":
        raise HTTPException(
            status_code=403,
            detail=f"Agent '{key}' is read-only ({definition.scope} scope)",
        )
    updates: dict[str, object] = {
        "model": f"{provider}/{model}",
        "provider": None,
    }
    if "reasoning_effort" in body:
        updates["reasoning_effort"] = fit_agent_effort(
            str(provider), str(model), body.get("reasoning_effort")
        )
    update_agent_frontmatter(key, updates)
    updated = get_agent_definition(key, workspace_dir)
    if updated is None:  # pragma: no cover - just written
        raise HTTPException(status_code=500, detail="Agent could not be read back")
    return _record(settings, updated)


@router.post("/api/agents/{key}/restore-default")
async def restore_default(
    key: str,
    body: dict,
    workspace_dir: str | None = None,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Remove a plugin memory agent's user overlay, restoring the plugin default.

    The overlay IDENTITY.md is backed up to ``IDENTITY.md.bak-<timestamp>``
    in the same directory before deletion; other user files in the
    directory (SOUL.md etc.) are kept. With no overlay present this is a
    no-op returning the current record with ``"restored": False``.

    Raises:
        HTTPException: 404 for an unknown agent key, 409 when the agent
            has no plugin (memory) spec, 400 without ``{"confirm": true}``.
    """
    definition = get_agent_definition(key, workspace_dir)
    if definition is None:
        raise HTTPException(status_code=404, detail=f"Agent '{key}' not found")
    if body.get("confirm") is not True:
        raise HTTPException(
            status_code=400,
            detail='Restoring the plugin default requires {"confirm": true}',
        )
    if not any(str(spec.get("key") or "") == key for spec in _memory_specs()):
        raise HTTPException(
            status_code=409,
            detail=f"Agent '{key}' has no plugin default to restore",
        )
    _directory, path = agent_paths(key)
    restored = path.is_file()
    if restored:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        backup = path.parent / f"IDENTITY.md.bak-{stamp}"
        shutil.copy2(path, backup)
        path.unlink()
        invalidate_catalog()
    updated = get_agent_definition(key, workspace_dir)
    if updated is None:  # pragma: no cover - overlay removed, spec remains
        raise HTTPException(status_code=500, detail="Agent could not be read back")
    return {**_record(settings, updated), "restored": restored}
