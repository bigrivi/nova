"""MCP server scopes: where a server is declared, and how the layers merge.

Three files share one shape, ``{"mcp_servers": {name: config}}`` -- the shape
config.json's ``mcp_servers`` block already has:

* ``user`` -- the ``mcp_servers`` block of config.json (the historical home);
* ``project`` -- ``<workspace>/.mcp.json``, checked into the repository;
* ``local`` -- ``<home>/projects/<slug>/mcp.json``, personal to this machine.

Precedence, lowest first: plugin < user < project < local. The plugin layer
predates scopes (bundle plugins contribute servers the user config overrides),
so it stays at the bottom and ``settings`` keeps beating it exactly as it did
before scopes existed.

The project layer is the one file a cloned repository can plant, so it is
gated twice: it only loads when the user opts in via
``mcp_trust_project_servers``, and its ``env``/``headers`` values (plus an
OAuth ``client_secret``) must be whole-value ``{env:NAME}`` / ``{file:path}``
references rather than literal secrets a committed file would leak.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from nova.mcp.transport import _FILE_REFERENCE
from nova.settings.storage import _ENV_REFERENCE
from nova.worktree import repo_slug_and_hash

log = logging.getLogger(__name__)

McpScope = Literal["user", "project", "local"]

#: A layer a server can come from, plugin included: bundle plugins sit below
#: every file scope, so merge provenance needs the fourth name.
ScopedMcpScope = Literal["plugin", "user", "project", "local"]

_SCOPES: frozenset[str] = frozenset({"user", "project", "local"})


def is_valid_scope(scope: str) -> bool:
    """Whether *scope* names one of the three file layers.

    Args:
        scope: The candidate scope name.

    Returns:
        True for ``"user"``, ``"project"`` and ``"local"``.
    """
    return scope in _SCOPES


@dataclass(frozen=True)
class ScopedServer:
    """One server's winning layer, as the settings list presents it.

    Args:
        name: The server name (its key in every layer file).
        config: The winning layer's config payload for the server.
        scope: The layer the winning config came from.
        active: Whether the server is in the effective set. A project server
            under an untrusted project layer is listed but inactive, so the
            user can see it exists without it ever connecting.
    """

    name: str
    config: dict[str, Any]
    scope: ScopedMcpScope
    active: bool


def project_mcp_path(workspace: Path) -> Path:
    """The project-layer file for *workspace*: ``<workspace>/.mcp.json``.

    Args:
        workspace: The workspace directory.

    Returns:
        The project MCP config path.
    """
    return Path(workspace) / ".mcp.json"


def local_mcp_path(home: Path, workspace: Path) -> Path:
    """The local-layer file for *workspace* under the Nova home.

    Personal overrides live outside the repository, keyed by the same
    ``repo_slug_and_hash`` slug managed worktrees use, so two checkouts that
    share a folder name never share a local layer.

    Args:
        home: The Nova home directory.
        workspace: The workspace directory the servers belong to.

    Returns:
        ``<home>/projects/<slug>/mcp.json``.
    """
    return Path(home) / "projects" / repo_slug_and_hash(Path(workspace)) / "mcp.json"


def _is_secret_reference(value: object) -> bool:
    """Whether *value* is a whole-value ``{env:NAME}``/``{file:path}`` reference.

    The two patterns are the transport layer's own (``_ENV_REFERENCE`` for env
    resolution, ``_FILE_REFERENCE`` for secret files), matched against the
    stripped value so ``" {env:TOKEN} "`` still counts as a reference.
    """
    text = str(value or "").strip()
    return bool(_ENV_REFERENCE.match(text) or _FILE_REFERENCE.match(text))


def validate_project_server_secrets(config_dict: dict[str, Any]) -> str | None:
    """The first secret-discipline violation in one project-layer server, if any.

    Every ``env``/``headers`` value, and an OAuth ``client_secret`` when the
    ``oauth`` block carries one, must be a whole-value reference. A literal
    value in a file that gets committed is a credential published to everyone
    who clones the repository, references or not the value is what the
    transport layer resolves at connect time.

    Args:
        config_dict: One server's config payload.

    Returns:
        A human-readable explanation naming the offending key and the fix
        (reference form or the local layer), or None when the server is clean.
        Empty values carry no secret and are allowed.
    """
    hint = (
        "project (.mcp.json) servers may only use whole-value {env:NAME} or "
        "{file:path} references; put literal secrets in the local layer instead"
    )
    for section in ("env", "headers"):
        mapping = config_dict.get(section)
        if not isinstance(mapping, dict):
            continue
        for key, value in mapping.items():
            if str(value or "").strip() and not _is_secret_reference(value):
                return f"{section}[{key!r}] holds a literal value; {hint}."
    # Read through the config model rather than the raw dict, so this check
    # and the save-time validation judge the same field by the same rule. The
    # import is function-level because the model module imports this one.
    from nova.config.service import McpServerConfig

    secret = McpServerConfig.from_payload("", config_dict).oauth_client_secret
    if secret.strip() and not _is_secret_reference(secret):
        return f"oauth['client_secret'] holds a literal value; {hint}."
    return None


def load_scope_servers(path: Path, *, scope: McpScope) -> dict[str, dict]:
    """Read one layer file's servers, failing open on anything unreadable.

    A malformed layer file must not stop Nova starting (the
    ``load_permissions`` convention): a missing file, bad JSON, or a non-object
    ``mcp_servers`` block yields ``{}`` with a warning. Individual entries
    that are not objects are skipped, and on the project layer so is any
    server whose secrets violate the reference discipline -- a hand-edited
    ``.mcp.json`` degrades to fewer servers, never to a crash.

    Args:
        path: The layer file to read.
        scope: Which layer the file is, for the project secret check.

    Returns:
        ``{name: config}`` for the usable servers in the file.
    """
    target = Path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        log.warning(
            "ignoring MCP %s servers at %s: invalid JSON: %s", scope, target, exc
        )
        return {}
    if not isinstance(payload, dict):
        log.warning("ignoring MCP %s servers at %s: not a JSON object", scope, target)
        return {}
    servers = payload.get("mcp_servers")
    if servers is None:
        return {}
    if not isinstance(servers, dict):
        log.warning(
            "ignoring MCP %s servers at %s: 'mcp_servers' must be an object",
            scope,
            target,
        )
        return {}
    loaded: dict[str, dict] = {}
    for name, config in servers.items():
        if not isinstance(config, dict):
            log.warning(
                "ignoring MCP %s server %r at %s: config must be an object",
                scope,
                name,
                target,
            )
            continue
        if scope == "project":
            violation = validate_project_server_secrets(config)
            if violation is not None:
                log.warning(
                    "ignoring MCP project server %r at %s: %s", name, target, violation
                )
                continue
        loaded[str(name)] = dict(config)
    return loaded


def merge_scoped_servers(
    user: dict[str, dict],
    project: dict[str, dict],
    local: dict[str, dict],
    *,
    plugin: dict[str, dict] | None = None,
) -> dict[str, tuple[dict, ScopedMcpScope]]:
    """Merge the layers by precedence, keeping each winner's provenance.

    Layers apply lowest first -- plugin, then user, project, local -- so a
    name in a higher layer replaces the whole config from below it, matching
    the historical "settings wins over plugin" rule and extending it upward.

    Args:
        user: Servers from config.json's ``mcp_servers`` block.
        project: Servers from ``<workspace>/.mcp.json`` (already trust-gated
            and secret-checked by the caller).
        local: Servers from the personal per-workspace file.
        plugin: Bundle-plugin servers, the bottom layer.

    Returns:
        ``{name: (config, scope)}`` with the winning config per name.
    """
    merged: dict[str, tuple[dict, ScopedMcpScope]] = {}
    layers: tuple[tuple[ScopedMcpScope, dict[str, dict]], ...] = (
        ("plugin", plugin or {}),
        ("user", user),
        ("project", project),
        ("local", local),
    )
    for scope, layer in layers:
        for name, config in layer.items():
            merged[str(name)] = (config, scope)
    return merged
