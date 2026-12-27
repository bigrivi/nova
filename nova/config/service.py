from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from nova.mcp.scopes import (
    McpScope,
    ScopedServer,
    _is_secret_reference,
    is_valid_scope,
    load_scope_servers,
    local_mcp_path,
    merge_scoped_servers,
    project_mcp_path,
    validate_project_server_secrets,
)
from nova.settings import (
    Settings,
    _load_config_payload,
    _load_credentials,
    _write_credentials,
    _write_json,
)

log = logging.getLogger(__name__)


class ConfigValidationError(ValueError):
    pass


_SUPPORTED_PROVIDER_TYPES: frozenset[str] = frozenset(
    {"ollama", "openai-compatible", "openai-response", "anthropic"}
)
_DEFAULT_BASE_URLS: dict[str, str] = {
    "ollama": "http://localhost:11434",
    "anthropic": "https://api.anthropic.com",
}


def _merge_secrets(
    stored: object, submitted: tuple[tuple[str, str], ...]
) -> tuple[tuple[str, str], ...]:
    """Fold submitted env/header rows into what is already stored.

    Three moves have to be distinguishable from one submission, and none of them
    can be a plain overwrite because the form cannot display a stored value:

    * a row the user deleted is a **removal** -- its key was not submitted;
    * a row the user left blank **keeps** the stored value, since the blank means
      "I cannot see this secret and I am not retyping it";
    * a row with a value **sets** it.

    Args:
        stored: The raw ``env``/``headers`` value from the config file, which may
            be absent, malformed, or of a foreign type.
        submitted: The ``(key, value)`` pairs the form sent, in user order.

    Returns:
        The merged pairs in submitted order, so a user who reorders rows in the
        form gets that order in the file.
    """
    existing: dict[str, str] = {}
    if isinstance(stored, dict):
        existing = {str(k): str(v) for k, v in stored.items()}
    submitted_keys = {key.strip() for key, _ in submitted if key.strip()}
    merged: dict[str, str] = {
        key: value for key, value in existing.items() if key in submitted_keys
    }
    for raw_key, value in submitted:
        key = raw_key.strip()
        if key and value:
            merged[key] = value
    return tuple(
        (key, merged[key])
        for key in (raw.strip() for raw, _ in submitted)
        if key in merged
    )


def normalize_mcp_name(name: str) -> str:
    """The identifier a server is stored and addressed under.

    Trimmed, and required: a blank name would key an entry nothing could later
    find to update or delete.
    """
    cleaned = (name or "").strip()
    if not cleaned:
        raise ConfigValidationError("MCP server name is required.")
    return cleaned


def validate_mcp_config(config: McpServerConfig) -> McpServerConfig:
    """Reject a server that names neither a command nor a URL, or both.

    This is the same either/or ``create_transport`` enforces, checked here so the
    error reaches the user as a 400 at save time rather than a silent skip when
    the manager tries to connect it at the next startup.
    """
    command = (config.command or "").strip()
    url = (config.url or "").strip()
    if command and url:
        raise ConfigValidationError(
            "An MCP server is either a local command or a remote URL, not both."
        )
    if not command and not url:
        raise ConfigValidationError(
            "An MCP server needs a command (local) or a URL (remote)."
        )
    if url and not (url.startswith("http://") or url.startswith("https://")):
        raise ConfigValidationError(
            "A remote MCP URL must start with http:// or https://."
        )
    args = tuple(a for a in config.args if a != "")
    env = tuple((k.strip(), v) for k, v in config.env if k.strip())
    headers = tuple((k.strip(), v) for k, v in config.headers if k.strip())
    oauth_client_secret = config.oauth_client_secret.strip()
    if oauth_client_secret and not _is_secret_reference(oauth_client_secret):
        # A literal secret in a config file is a credential anyone who can read
        # the file owns -- project files get committed, user files get shared
        # in bug reports. The reference form is the only shape allowed, in
        # every layer, so the rule never depends on which file held it.
        raise ConfigValidationError(
            "OAuth client_secret must be a whole-value {env:NAME} or "
            "{file:path} reference, not a literal value."
        )
    oauth_scopes = tuple(s.strip() for s in config.oauth_scopes if s.strip())
    has_oauth = bool(
        config.oauth_client_id.strip()
        or oauth_client_secret
        or config.oauth_authorization_endpoint.strip()
        or config.oauth_token_endpoint.strip()
        or oauth_scopes
    )
    return McpServerConfig(
        name=normalize_mcp_name(config.name),
        command=command,
        args=args if command else (),
        env=env if command else (),
        url=url,
        headers=headers if url else (),
        oauth_client_id=config.oauth_client_id.strip() if url and has_oauth else "",
        oauth_client_secret=oauth_client_secret if url and has_oauth else "",
        oauth_authorization_endpoint=(
            config.oauth_authorization_endpoint.strip() if url and has_oauth else ""
        ),
        oauth_token_endpoint=(
            config.oauth_token_endpoint.strip() if url and has_oauth else ""
        ),
        oauth_scopes=oauth_scopes if url and has_oauth else (),
    )


class ConfigNotFound(ConfigValidationError):
    """The provider, model or MCP server named does not exist.

    A subclass, so a caller that only knows "the config is unhappy" keeps
    working; the distinction exists so the wire layer can answer 404 without
    matching on the message text.
    """


def _providers(payload: dict[str, Any]) -> dict[str, Any]:
    """The ``providers`` map, refusing a file where it is not a map.

    Mirrors what ``_mcp_servers`` already does for its own block: one guard,
    read by every mutator, instead of six identical copies of the same message.
    """
    providers = payload.setdefault("providers", {})
    if not isinstance(providers, dict):
        raise ConfigValidationError(
            "Invalid Nova config: 'providers' must be an object."
        )
    return providers


@dataclass(frozen=True)
class ProviderCreateRequest:
    key: str
    provider_type: str
    name: str
    base_url: str
    api_key: str
    custom: bool = False


@dataclass(frozen=True)
class ModelCreateRequest:
    provider: str
    model: str
    label: str
    tools: bool


@dataclass(frozen=True)
class McpServerConfig:
    """One MCP server, in the shape the transport layer already understands.

    Exactly one of ``command`` (a local stdio subprocess) or ``url`` (a remote
    HTTP endpoint) is set -- the same either/or ``create_transport`` enforces, so
    a config that round-trips through here is one it can build.
    """

    name: str
    command: str = ""
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    url: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    # OAuth for a remote server. ``oauth_client_secret`` is a secret like a
    # header value: it is stored only as a {env:}/{file:} reference (enforced
    # in validate_mcp_config) and never echoed back by the API.
    oauth_client_id: str = ""
    oauth_client_secret: str = ""
    oauth_authorization_endpoint: str = ""
    oauth_token_endpoint: str = ""
    oauth_scopes: tuple[str, ...] = ()

    @property
    def has_oauth(self) -> bool:
        """Whether any OAuth field is set -- the gate on writing ``oauth``."""
        return bool(
            self.oauth_client_id
            or self.oauth_client_secret
            or self.oauth_authorization_endpoint
            or self.oauth_token_endpoint
            or self.oauth_scopes
        )

    def to_payload(self) -> dict[str, Any]:
        """The JSON object stored under ``mcp_servers[name]``.

        Only the keys that belong to the chosen transport are written: a stdio
        server with a stray empty ``url`` would make ``create_transport``'s
        command/url check ambiguous. The ``oauth`` block likewise appears only
        when at least one OAuth field is set, as a sub-object holding just the
        fields that are set -- an ``oauth: {}`` would say a server needs OAuth
        and then leave the transport nothing to work with.
        """
        if self.command:
            payload: dict[str, Any] = {"command": self.command}
            if self.args:
                payload["args"] = list(self.args)
            if self.env:
                payload["env"] = dict(self.env)
            return payload
        payload = {"url": self.url}
        if self.headers:
            payload["headers"] = dict(self.headers)
        if self.has_oauth:
            oauth: dict[str, Any] = {}
            if self.oauth_client_id:
                oauth["client_id"] = self.oauth_client_id
            if self.oauth_client_secret:
                oauth["client_secret"] = self.oauth_client_secret
            if self.oauth_authorization_endpoint:
                oauth["authorization_endpoint"] = self.oauth_authorization_endpoint
            if self.oauth_token_endpoint:
                oauth["token_endpoint"] = self.oauth_token_endpoint
            if self.oauth_scopes:
                oauth["scopes"] = list(self.oauth_scopes)
            payload["oauth"] = oauth
        return payload

    @classmethod
    def from_payload(cls, name: str, payload: dict[str, Any]) -> McpServerConfig:
        """The config a stored payload describes, OAuth block included.

        Tolerant by design: a hand-edited file with a non-object ``oauth`` or
        ``scopes`` of the wrong shape reads as unset fields rather than an
        exception, the same fail-open stance ``load_scope_servers`` takes.

        Args:
            name: The server name the payload is stored under.
            payload: The JSON object under ``mcp_servers[name]``.

        Returns:
            The parsed config, validated by neither name nor secret rules --
            callers that persist it run it through ``validate_mcp_config``.
        """
        oauth_raw = payload.get("oauth")
        oauth: dict[str, Any] = oauth_raw if isinstance(oauth_raw, dict) else {}
        scopes_raw = oauth.get("scopes")
        scopes: tuple[str, ...] = ()
        if isinstance(scopes_raw, (list, tuple)):
            scopes = tuple(str(s) for s in scopes_raw if str(s).strip())

        def pairs(section: str) -> tuple[tuple[str, str], ...]:
            raw = payload.get(section)
            if not isinstance(raw, dict):
                return ()
            return tuple((str(k), str(v)) for k, v in raw.items())

        args_raw = payload.get("args")
        return cls(
            name=name,
            command=str(payload.get("command") or ""),
            args=(
                tuple(str(a) for a in args_raw)
                if isinstance(args_raw, (list, tuple))
                else ()
            ),
            env=pairs("env"),
            url=str(payload.get("url") or ""),
            headers=pairs("headers"),
            oauth_client_id=str(oauth.get("client_id") or ""),
            oauth_client_secret=str(oauth.get("client_secret") or ""),
            oauth_authorization_endpoint=str(oauth.get("authorization_endpoint") or ""),
            oauth_token_endpoint=str(oauth.get("token_endpoint") or ""),
            oauth_scopes=scopes,
        )


class ConfigService:
    def __init__(self, settings: Settings) -> None:
        if settings.config_path is None:
            raise ConfigValidationError("Nova config path is not available.")
        self._settings = settings
        self._config_path = settings.config_path

    @property
    def config_path(self) -> Path:
        return self._config_path

    def add_provider(
        self,
        request: ProviderCreateRequest,
        extra_options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = _load_config_payload(self._config_path)
        providers = _providers(payload)

        provider_key = request.key.strip()
        if not provider_key:
            raise ConfigValidationError("Provider key is required.")
        if provider_key in providers or provider_key in self._settings.providers:
            raise ConfigValidationError(f"Provider '{provider_key}' already exists.")

        provider_type = request.provider_type.strip()
        if provider_type not in _SUPPORTED_PROVIDER_TYPES:
            raise ConfigValidationError(
                f"Provider type must be one of: {', '.join(sorted(_SUPPORTED_PROVIDER_TYPES))}."
            )

        display_name = request.name.strip() or provider_key
        base_url = request.base_url.strip()
        api_key = request.api_key.strip()

        if provider_type in {"openai-compatible", "openai-response"} and not base_url:
            raise ConfigValidationError(
                f"Base URL is required for {provider_type} providers."
            )
        if not base_url:
            default_url = _DEFAULT_BASE_URLS.get(provider_type)
            if default_url:
                base_url = default_url

        options: dict[str, Any] = {"base_url": base_url}

        # Connecting a known provider stores the key and nothing else: the
        # preset already says how to reach it, and config.json stays a record of
        # what the user chose rather than a copy of what Nova knows.
        from nova.registry.presets import preset_for

        extras = {str(k): v for k, v in (extra_options or {}).items()}
        preset = preset_for(provider_key, self._settings.home)
        if (
            preset is not None
            and api_key
            and not extras
            and provider_type == preset.type
            and base_url in {"", preset.base_url}
        ):
            credentials = _load_credentials(self._settings.home)
            credentials[provider_key] = api_key
            _write_credentials(self._settings.home, credentials)
            self._remember_transport(
                provider_key, display_name, provider_type, base_url
            )
            return payload

        # Anything the caller passed explicitly is an override, so it belongs in
        # the file. The key does not: a secret is stored once, in the file Nova
        # keeps for secrets, whichever shape the provider has.
        options.update(extras)
        options["base_url"] = base_url
        entry: dict[str, Any] = {
            "type": provider_type,
            "name": display_name,
            "options": options,
            "models": {},
        }
        if request.custom:
            # Says what nothing else can: this endpoint is the user's own, so
            # its model list is a declaration rather than something to poll.
            entry["custom"] = True
        providers[provider_key] = entry
        _write_json(self._config_path, payload)
        self._remember_transport(
            provider_key, display_name, provider_type, base_url, remember=False
        )
        if api_key:
            credentials = _load_credentials(self._settings.home)
            credentials[provider_key] = api_key
            _write_credentials(self._settings.home, credentials)
        return payload

    def _remember_transport(
        self,
        provider_key: str,
        name: str,
        provider_type: str,
        base_url: str,
        *,
        remember: bool = True,
    ) -> None:
        """Keep the row this connection needs, and nothing else.

        The disk copy exists so a provider the user actually connected still
        resolves after a restart with no network. Catalogues of vendors they
        never touched stay in memory. A custom endpoint is described entirely
        by its own config entry, so it is not stored here — which keeps "this
        key has a preset" a truthful way to tell the two apart.
        """
        if not remember:
            return
        from nova.registry.presets import ProviderPreset
        from nova.registry.presets import remember as store

        store(
            self._settings.home,
            ProviderPreset(
                id=provider_key,
                label=name,
                type=provider_type,
                base_url=base_url,
                key_env=None,
            ),
        )

    def add_model(self, request: ModelCreateRequest) -> dict[str, Any]:
        payload = _load_config_payload(self._config_path)
        providers = _providers(payload)

        provider_key = request.provider.strip()
        provider_payload = providers.get(provider_key)
        if not isinstance(provider_payload, dict):
            raise ConfigNotFound(f"Provider '{provider_key}' does not exist.")

        models = provider_payload.setdefault("models", {})
        if not isinstance(models, dict):
            raise ConfigValidationError(
                f"Invalid Nova config: provider '{provider_key}' models must be an object."
            )

        model_key = request.model.strip()
        if not model_key:
            raise ConfigValidationError("Model name is required.")
        if model_key in models:
            raise ConfigValidationError(
                f"Model '{model_key}' already exists under provider '{provider_key}'."
            )

        models[model_key] = {
            "name": request.label.strip() or model_key,
            "tools": request.tools,
        }
        _write_json(self._config_path, payload)
        return payload

    def update_provider(
        self,
        key: str,
        name: str | None = None,
        provider_type: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        payload = _load_config_payload(self._config_path)
        providers = _providers(payload)

        provider_key = (key or "").strip()
        provider_payload = providers.get(provider_key)
        if not isinstance(provider_payload, dict):
            # Credential-backed provider: it exists because a key does, and the
            # preset supplies the rest. Only a real override earns a config
            # entry; changing the key keeps config.json untouched.
            credentials = _load_credentials(self._settings.home)
            if provider_key not in credentials:
                raise ConfigNotFound(f"Provider '{provider_key}' does not exist.")
            if api_key is not None:
                if api_key.strip():
                    credentials[provider_key] = api_key.strip()
                else:
                    credentials.pop(provider_key, None)
                _write_credentials(self._settings.home, credentials)

            if name is None and provider_type is None and base_url is None:
                return payload

            current = self._settings.providers[provider_key]
            providers[provider_key] = {
                "type": (provider_type or current.type).strip(),
                "name": (name or current.name).strip() or provider_key,
                "options": {
                    "base_url": (
                        base_url
                        if base_url is not None
                        else str(current.options.get("base_url", "") or "")
                    ).strip()
                },
                "models": {},
            }
            _write_json(self._config_path, payload)
            return payload

        if name is not None:
            stripped_name = name.strip()
            if not stripped_name:
                raise ConfigValidationError("Provider name must not be empty.")
            provider_payload["name"] = stripped_name

        if provider_type is not None:
            stripped_type = provider_type.strip()
            if stripped_type not in _SUPPORTED_PROVIDER_TYPES:
                raise ConfigValidationError(
                    f"Provider type must be one of: {', '.join(sorted(_SUPPORTED_PROVIDER_TYPES))}."
                )
            provider_payload["type"] = stripped_type

        effective_type = str(provider_payload.get("type", "")).strip()
        options = provider_payload.get("options")
        if not isinstance(options, dict):
            options = {}
            provider_payload["options"] = options

        if base_url is not None:
            options["base_url"] = base_url.strip()

        if api_key is not None:
            # The secret lives in credentials.json; an entry that carried one
            # (written before that was true) gives it up here rather than
            # keeping two copies of the same key.
            options.pop("api_key", None)
            credentials = _load_credentials(self._settings.home)
            stripped_key = api_key.strip()
            if stripped_key:
                credentials[provider_key] = stripped_key
            else:
                credentials.pop(provider_key, None)
            _write_credentials(self._settings.home, credentials)

        if (
            effective_type in {"openai-compatible", "openai-response"}
            and not str(options.get("base_url", "")).strip()
        ):
            raise ConfigValidationError(
                f"Base URL is required for {effective_type} providers."
            )

        _write_json(self._config_path, payload)
        return payload

    def delete_provider(self, key: str) -> dict[str, Any]:
        payload = _load_config_payload(self._config_path)
        providers = _providers(payload)

        provider_key = (key or "").strip()
        credentials = _load_credentials(self._settings.home)
        if provider_key not in providers and provider_key not in credentials:
            raise ConfigNotFound(f"Provider '{provider_key}' does not exist.")

        if provider_key in providers:
            del providers[provider_key]
            _write_json(self._config_path, payload)
        if provider_key in credentials:
            # Deleting a provider means deleting the key with it. Leaving a key
            # behind would quietly recreate the provider on the next load.
            credentials.pop(provider_key)
            _write_credentials(self._settings.home, credentials)

        # ...and its discovered catalogue, or re-connecting the same key would
        # briefly show the old model list.
        from nova.registry.catalogue import forget

        forget(self._settings, provider_key)
        return payload

    def update_model(
        self,
        provider: str,
        model: str,
        label: str | None = None,
        tools: bool | None = None,
    ) -> dict[str, Any]:
        payload = _load_config_payload(self._config_path)
        providers = _providers(payload)

        provider_key = (provider or "").strip()
        provider_payload = providers.get(provider_key)
        if not isinstance(provider_payload, dict):
            raise ConfigNotFound(f"Provider '{provider_key}' does not exist.")

        models = provider_payload.setdefault("models", {})
        if not isinstance(models, dict):
            raise ConfigValidationError(
                f"Invalid Nova config: provider '{provider_key}' models must be an object."
            )

        model_key = (model or "").strip()
        model_payload = models.get(model_key)
        if not isinstance(model_payload, dict):
            raise ConfigNotFound(
                f"Model '{model_key}' does not exist under provider '{provider_key}'."
            )

        if label is not None:
            stripped_label = label.strip()
            if not stripped_label:
                raise ConfigValidationError("Model label must not be empty.")
            model_payload["name"] = stripped_label

        if tools is not None:
            model_payload["tools"] = tools

        _write_json(self._config_path, payload)
        return payload

    def delete_model(self, provider: str, model: str) -> dict[str, Any]:
        payload = _load_config_payload(self._config_path)
        providers = _providers(payload)

        provider_key = (provider or "").strip()
        provider_payload = providers.get(provider_key)
        if not isinstance(provider_payload, dict):
            raise ConfigNotFound(f"Provider '{provider_key}' does not exist.")

        models = provider_payload.setdefault("models", {})
        if not isinstance(models, dict):
            raise ConfigValidationError(
                f"Invalid Nova config: provider '{provider_key}' models must be an object."
            )

        model_key = (model or "").strip()
        if model_key not in models:
            raise ConfigNotFound(
                f"Model '{model_key}' does not exist under provider '{provider_key}'."
            )

        del models[model_key]
        _write_json(self._config_path, payload)
        return payload

    # ── MCP server CRUD (JSON-backed) ───────────────────────────────
    #
    # The config shape is ``mcp_servers: {name: {command|url, ...}}`` -- the one
    # the transport layer reads at startup. These methods are the only writers,
    # so the JSON a human edits by hand and the JSON this writes stay the same
    # shape, and a server added here is one `create_transport` can build.
    #
    # A change here reaches a running agent on the next restart, not sooner: the
    # MCP manager connects its servers once at process start, and reconnecting a
    # live stdio subprocess mid-session is a risk the connection test exists to
    # make unnecessary. The UI says as much.

    def set_mcp_trust_project_servers(self, trusted: object) -> bool:
        """Write the top-level trust flag, touching no other key.

        Args:
            trusted: Must be a real ``bool``; anything else is refused so a
                caller sending ``"true"`` or ``1`` gets a 400 rather than a
                silent coercion of a security-relevant setting.

        Returns:
            The value written.

        Raises:
            ConfigValidationError: When ``trusted`` is not a bool.
        """
        if type(trusted) is not bool:
            raise ConfigValidationError(
                "'mcp_trust_project_servers' must be a boolean."
            )
        payload = _load_config_payload(self._config_path)
        payload["mcp_trust_project_servers"] = trusted
        _write_json(self._config_path, payload)
        return trusted

    def _mcp_servers(self, payload: dict[str, Any]) -> dict[str, Any]:
        servers = payload.setdefault("mcp_servers", {})
        if not isinstance(servers, dict):
            raise ConfigValidationError(
                "Invalid Nova config: 'mcp_servers' must be an object."
            )
        return servers

    # ── scopes ──────────────────────────────────────────────────────
    #
    # A server lives in exactly one layer file (see nova.mcp.scopes). CRUD
    # always addresses one layer: there is no cross-layer move, so renaming
    # across layers or changing a server's layer is delete-then-add. The
    # default scope is "user" -- config.json, the historical behaviour --
    # because every caller written before scopes existed means that layer.

    def _check_scope(self, scope: McpScope) -> McpScope:
        if not is_valid_scope(scope):
            raise ConfigValidationError(
                f"Unknown MCP scope {scope!r}; expected 'user', 'project' or 'local'."
            )
        return scope

    def _mcp_home(self) -> Path:
        home = getattr(self._settings, "home", None)
        return Path(home) if home else self._config_path.parent

    def _mcp_workspace(self) -> Path:
        workspace = getattr(self._settings, "workspace_dir", None)
        return Path(workspace) if workspace else self._mcp_home() / "workspace"

    def _scope_path(self, scope: McpScope) -> Path:
        if scope == "project":
            return project_mcp_path(self._mcp_workspace())
        if scope == "local":
            return local_mcp_path(self._mcp_home(), self._mcp_workspace())
        return self._config_path

    def _load_scope_payload(self, scope: McpScope) -> dict[str, Any]:
        """The layer file as a payload, for writing.

        Stricter than ``load_scope_servers`` on purpose: reads fail open so a
        broken file cannot stop startup, but a write that silently replaced a
        broken file would destroy whatever the user hand-edited into it.
        """
        if scope == "user":
            return _load_config_payload(self._config_path)
        path = self._scope_path(scope)
        if not path.exists():
            return {"mcp_servers": {}}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigValidationError(f"Invalid MCP config at {path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise ConfigValidationError(
                f"Invalid MCP config at {path}: top-level JSON value must be an object."
            )
        return payload

    def _check_project_secrets(self, scope: McpScope, payload: dict[str, Any]) -> None:
        if scope != "project":
            return
        violation = validate_project_server_secrets(payload)
        if violation is not None:
            raise ConfigValidationError(violation)

    def list_mcp_servers(self, scope: McpScope = "user") -> dict[str, Any]:
        """Every configured server in one layer, by name, in its stored form.

        The user layer keeps its historical raw read; project/local go through
        ``load_scope_servers``, so a malformed entry or a project server with
        literal secrets is skipped rather than surfaced.
        """
        scope = self._check_scope(scope)
        if scope == "user":
            payload = _load_config_payload(self._config_path)
            return dict(self._mcp_servers(payload))
        return load_scope_servers(self._scope_path(scope), scope=scope)

    def list_mcp_servers_scoped(self) -> list[ScopedServer]:
        """Every server across the layers, with its winning scope and activity.

        Names are deduplicated by precedence (user < project < local, project
        only when trusted): the entry carries the config that would actually
        connect. A project-only server under an untrusted project layer is
        still listed with ``active=False`` so the user can see -- and trust --
        what the repository is asking to run.
        """
        user = load_scope_servers(self._config_path, scope="user")
        project = load_scope_servers(self._scope_path("project"), scope="project")
        local = load_scope_servers(self._scope_path("local"), scope="local")
        trusted = getattr(self._settings, "mcp_trust_project_servers", False) is True
        effective = merge_scoped_servers(user, project if trusted else {}, local)
        items: list[ScopedServer] = []
        for name in sorted(set(user) | set(project) | set(local)):
            winner = effective.get(name)
            if winner is not None:
                config, scope = winner
                items.append(ScopedServer(name, dict(config), scope, True))
            else:
                items.append(ScopedServer(name, dict(project[name]), "project", False))
        return items

    def add_mcp_server(
        self, config: McpServerConfig, scope: McpScope = "user"
    ) -> dict[str, Any]:
        """Add a server to one layer; a project save must pass secret discipline."""
        scope = self._check_scope(scope)
        payload = self._load_scope_payload(scope)
        servers = self._mcp_servers(payload)
        name = normalize_mcp_name(config.name)
        if name in servers:
            raise ConfigValidationError(f"MCP server '{name}' already exists.")
        server_payload = validate_mcp_config(config).to_payload()
        self._check_project_secrets(scope, server_payload)
        servers[name] = server_payload
        _write_json(self._scope_path(scope), payload)
        return payload

    def update_mcp_server(
        self, name: str, config: McpServerConfig, scope: McpScope = "user"
    ) -> dict[str, Any]:
        """Update a server within its own layer; layers are never migrated."""
        scope = self._check_scope(scope)
        payload = self._load_scope_payload(scope)
        servers = self._mcp_servers(payload)
        existing = normalize_mcp_name(name)
        if existing not in servers:
            raise ConfigNotFound(f"MCP server '{existing}' does not exist.")
        stored = servers[existing]
        if not isinstance(stored, dict):
            raise ConfigValidationError(f"MCP server '{existing}' is not an object.")
        renamed = normalize_mcp_name(config.name)
        if renamed != existing and renamed in servers:
            raise ConfigValidationError(f"MCP server '{renamed}' already exists.")
        validated = validate_mcp_config(config)
        # env/headers merge by key rather than replacing: the API never returns
        # their values, so an edit form cannot show what is already stored. A
        # blind overwrite would destroy a token whenever someone fixed a typo in
        # the command line. _merge_secrets reads a dropped row as a removal and a
        # blank value as "keep what you have", which is what those two moves mean.
        # The client_secret merges the same way env/header values do: blank
        # keeps the stored reference (the API never returns it, so a blank is
        # "not retyped", not "removed"), a value replaces it.
        stored_oauth = stored.get("oauth")
        stored_secret = (
            str(stored_oauth.get("client_secret") or "")
            if isinstance(stored_oauth, dict)
            else ""
        )
        merged = replace(
            validated,
            env=tuple(_merge_secrets(stored.get("env"), validated.env)),
            headers=tuple(_merge_secrets(stored.get("headers"), validated.headers)),
            oauth_client_secret=validated.oauth_client_secret or stored_secret,
        )
        merged_payload = merged.to_payload()
        self._check_project_secrets(scope, merged_payload)
        del servers[existing]
        servers[renamed] = merged_payload
        _write_json(self._scope_path(scope), payload)
        return payload

    def delete_mcp_server(self, name: str, scope: McpScope = "user") -> dict[str, Any]:
        """Delete a server from one layer only; other layers keep their copy."""
        scope = self._check_scope(scope)
        payload = self._load_scope_payload(scope)
        servers = self._mcp_servers(payload)
        existing = normalize_mcp_name(name)
        if existing not in servers:
            raise ConfigNotFound(f"MCP server '{existing}' does not exist.")
        del servers[existing]
        _write_json(self._scope_path(scope), payload)
        # The token belonged to this server alone: leaving it behind would
        # keep a credential usable by anything that re-adds the same name, and
        # the status endpoint only reports configured servers, so it would
        # never even be visible. Best-effort -- the delete already succeeded,
        # and a token-store write failure must not undo it.
        try:
            from nova.mcp.token_store import delete_token

            delete_token(existing)
        except OSError:
            log.warning("MCP server '%s' deleted; its token was not cleared", existing)
        return payload
