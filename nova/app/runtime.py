"""
Shared runtime assembly helpers.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from novakit.agent.ports import PollInbox
from novakit.llm import FakerLLMProvider, LLMProvider
from novakit.tools.registry import ToolRegistry

from nova.agent import Agent, AgentConfig
from nova.agent.catalog import AgentDefinition
from nova.agent.posture import READ_ONLY, normalize_posture, resolve_allowed_tools
from nova.constants import DEFAULT_AGENT_KEY
from nova.db import DataSourceProtocol, get_default_data_source
from nova.llm.providers import (
    AnthropicProvider,
    OllamaProvider,
    OpenAIProvider,
    OpenAIResponsesProvider,
)
from nova.policy import get_policy_provider
from nova.prompt import PromptConfig
from nova.provider_overrides import (
    get_provider_override,
    is_provider_disabled,
    provider_override_marker,
)
from nova.settings import Settings, get_settings

log = logging.getLogger(__name__)

_llm_cache: dict[str, LLMProvider] = {}
_registry_cache: dict[str, ToolRegistry] = {}
_last_plugin_marker: list[str] = [""]


def clear_tool_registry_cache() -> None:
    """Drop cached tool registries so the next turn rebuilds them."""
    _registry_cache.clear()


def clear_llm_cache() -> None:
    """Drop cached LLM providers so provider routing changes take effect."""
    _llm_cache.clear()


async def reload_mcp_servers() -> None:
    """Reconnect the MCP servers and drop the cached toolsets that held them.

    The two steps belong together, which is why this is one function rather than
    two calls at the call site. A toolset is rebuilt for every message, so
    emptying the cache is enough to pick up new tools on the next message in any
    session -- but only if the manager has reconnected first, and reconnecting
    alone changes nothing while the cache still holds a registry built from the
    servers as they were.

    Call this *after* the config file is written and settings are reloaded;
    the manager reads ``get_settings()``, which is cached.
    """
    from nova.mcp.manager import MCPManager

    await MCPManager.get_shared().reload()
    _registry_cache.clear()


def build_llm(
    provider: str | None = None,
    model: str | None = None,
) -> LLMProvider:
    settings = get_settings()
    if not provider:
        keys = list(settings.providers.keys())
        if not keys:
            raise ValueError("No providers configured")
        provider = keys[0]
    if is_provider_disabled(provider):
        raise ValueError(f"Provider '{provider}' is disabled")
    provider_config = settings.get_provider_config(provider)
    override = get_provider_override(provider)
    provider_options = provider_config.options
    if override is not None:
        provider_options = dict(provider_config.options)
        provider_options["headers"] = override.headers_dict()
    if not model:
        model_keys = list(provider_config.models.keys())
        if not model_keys:
            # A provider can have nothing in config and still be usable: its
            # models arrive through discovery, which deliberately does not
            # write them down.
            from nova.registry.catalogue import load as load_catalogue

            catalogue_rows = load_catalogue(settings).get(provider) or {}
            model_keys = list(catalogue_rows)
        model = model_keys[0] if model_keys else ""

    # A model may speak a different transport than its provider, on a different
    # endpoint: models.dev states both per row, and a config entry may override
    # either. Everything below this line uses the model's route, not the
    # provider's blanket one.
    from nova.registry.catalogue import spec_for

    model_config_values = provider_config.models.get(model)
    model_config_values = (
        model_config_values if isinstance(model_config_values, dict) else {}
    )
    spec = spec_for(settings, provider, model)
    if override is not None:
        provider_type = override.nova_type
        base_url = override.base_url
    else:
        provider_type = (
            str(
                model_config_values.get("type")
                or spec.get("type")
                or provider_config.type
            )
            or ""
        )
        base_url = str(
            model_config_values.get("base_url")
            or spec.get("base_url")
            or provider_options.get("base_url", "")
        ).strip()

    # The route is part of the key: two models under one provider can reach
    # different adapters, and a cached instance must not answer for both.
    cache_key = (
        f"{provider_type}:{base_url}:{provider}:{model}:"
        f"{provider_override_marker(provider)}"
    )
    cached = _llm_cache.get(cache_key)
    if cached is not None:
        return cached

    request_options = settings.get_request_options(
        model_name=model,
        provider_name=provider,
    )
    # Read separately from the request options: `reasoning_effort` is an
    # internal config key, and the provider has to write it under whichever
    # spelling its wire format uses.
    default_effort = settings.get_default_reasoning_effort(model, provider)

    llm: LLMProvider
    if provider_type == "faker":
        options = provider_options
        llm = FakerLLMProvider(
            seed=_optional_int(options.get("seed")),
            reasoning_probability=float(options.get("reasoning_probability", 0.25)),
            error_probability=float(options.get("error_probability", 0.0)),
            tool_call_probability=float(options.get("tool_call_probability", 0.0)),
            continue_tool_probability=float(
                options.get("continue_tool_probability", 0.35)
            ),
            max_tool_rounds=int(options.get("max_tool_rounds", 3)),
            max_tool_calls_per_turn=int(options.get("max_tool_calls_per_turn", 2)),
            stream_delay=float(options.get("stream_delay", 0.02)),
        )
    elif provider_type == "ollama":
        llm = OllamaProvider(
            base_url=base_url,
            request_options=request_options,
        )
    elif provider_type == "openai-compatible":
        api_key = str(provider_options.get("api_key", "")).strip()
        model_config = model_config_values
        reasoning_field = model_config.get("reasoning_field")
        kwargs = {}
        if reasoning_field:
            kwargs["reasoning_field"] = reasoning_field
        llm = OpenAIProvider(
            api_key=api_key,
            base_url=base_url,
            request_options=request_options,
            default_reasoning_effort=default_effort,
            **_header_options(provider_options),
            **_user_agent_option(provider_options),
            **kwargs,
        )
    elif provider_type == "openai-response":
        api_key = str(provider_options.get("api_key", "")).strip()
        llm = OpenAIResponsesProvider(
            api_key=api_key,
            base_url=base_url,
            request_options=request_options,
            default_reasoning_effort=default_effort,
            **_header_options(provider_options),
            **_user_agent_option(provider_options),
        )
    elif provider_type == "anthropic":
        api_key = str(provider_options.get("api_key", "")).strip()
        anthropic_version = (
            str(provider_options.get("anthropic_version", "")).strip() or "2023-06-01"
        )
        raw_betas = provider_options.get("betas")
        betas = (
            [str(item).strip() for item in raw_betas if str(item).strip()]
            if isinstance(raw_betas, list)
            else None
        )
        llm = AnthropicProvider(
            api_key=api_key,
            base_url=base_url,
            request_options=request_options,
            anthropic_version=anthropic_version,
            betas=betas,
            **_header_options(provider_options),
            **_user_agent_option(provider_options),
        )
    else:
        raise ValueError(f"Unsupported provider type: {provider_type}")

    _llm_cache[cache_key] = llm
    return llm


def _optional_int(value: str | int | float | None) -> int | None:
    return int(value) if value is not None else None


def _user_agent_option(options: dict) -> dict:
    """A provider may name itself differently; Nova's token is the default."""
    raw = options.get("user_agent")
    value = str(raw).strip() if raw else ""
    return {"user_agent": value} if value else {}


def _header_options(options: dict) -> dict:
    """Extract provider header config: static ``headers`` plus request hooks.

    ``request_hook`` runs before every request; ``request_session_hook`` runs
    once per session (cached). Both name user scripts, see
    nova.llm.request_hook.
    """
    raw_headers = options.get("headers")
    extra_headers = (
        {str(key): str(value) for key, value in raw_headers.items()}
        if isinstance(raw_headers, dict)
        else {}
    )
    raw_hook = options.get("request_hook")
    request_hook = str(raw_hook).strip() if raw_hook else None
    raw_session_hook = options.get("request_session_hook")
    request_session_hook = str(raw_session_hook).strip() if raw_session_hook else None
    return {
        "extra_headers": extra_headers,
        "request_hook": request_hook,
        "request_session_hook": request_session_hook,
    }


def _resolve_definition(agent_key: str, workspace_dir: str | None):
    """Resolve the catalog definition for *agent_key*, falling back to ``main``.

    Args:
        agent_key: Requested agent key.
        workspace_dir: Optional workspace for project-scope discovery.

    Returns:
        The matching definition, or the ``main`` definition when the key is
        unknown (with a warning).

    Raises:
        ValueError: When neither the key nor ``main`` resolves.
    """
    from nova.agent.catalog import get_agent_definition

    definition = get_agent_definition(agent_key, workspace_dir)
    if definition is None:
        log.warning(
            "agent '%s' not found in catalog; falling back to 'main'", agent_key
        )
        definition = get_agent_definition(DEFAULT_AGENT_KEY, workspace_dir)
    if definition is None:
        raise ValueError(f"Agent '{agent_key}' has no catalog definition.")
    return definition


def _plugin_pin_override(definition: AgentDefinition) -> bool:
    """Whether a plugin (memory) definition may override a session pin.

    Reloading a plugin bumps ``loaded_at_ms`` every scan, so the file-agent
    mtime comparison would fire on every reload. For plugin scope only a
    spec fingerprint change since the manager's first-seen baseline counts.

    Args:
        definition: The resolved agent definition.

    Returns:
        True when the spec fingerprint changed since the baseline.
    """
    if definition.scope != "plugin" or not definition.fingerprint:
        return False
    from nova.plugins.manager import get_shared

    return get_shared().plugin_fingerprint_changed(
        definition.key, definition.fingerprint
    )


def _prompt_config(
    definition: AgentDefinition, agent_dir: Path, workspace_dir: str | None
) -> PromptConfig:
    """Build prompt identity files from the resolved agent directory."""
    if workspace_dir:
        prompt_workspace = workspace_dir
    elif definition.workspace_dir or definition.scope != "builtin":
        prompt_workspace = str(agent_dir)
    else:
        prompt_workspace = str(get_settings().workspace_dir)

    if definition.identity_dir is None:
        # Memory agent: the persona is the spec body. SOUL/USER/MEMORY come
        # only from an optional user overlay dir (never from `main`).
        overlay_dir = get_settings().home / "agents" / definition.key

        def _read_overlay(name: str) -> str:
            path = overlay_dir / name
            if overlay_dir.is_dir() and path.is_file():
                return path.read_text(encoding="utf-8")
            return ""

        return PromptConfig(
            soul_content=_read_overlay("SOUL.md"),
            identity_content=definition.identity_md,
            user_content=_read_overlay("USER.md"),
            memory_content=_read_overlay("MEMORY.md"),
            workspace_dir=prompt_workspace,
        )

    identity_dir = definition.identity_dir

    def _read(name: str) -> str:
        path = identity_dir / name
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    from nova.agent.catalog import read_identity_body

    return PromptConfig(
        soul_content=_read("SOUL.md"),
        identity_content=read_identity_body(identity_dir / "IDENTITY.md"),
        user_content=_read("USER.md"),
        memory_content=_read("MEMORY.md"),
        workspace_dir=prompt_workspace,
    )


def _resolve_effort(
    settings: Settings,
    provider: str,
    model: str,
    requested: str | None,
    session_effort: str | None,
    agent_effort: str | None = None,
) -> str | None:
    """Pick the reasoning level for a run, validated against what the model takes.

    Order: this request, then the level the session last ran with, then the
    agent's default, then the model config's default. The agent tier is what
    makes a brand-new conversation open on the level the last one was set to.
    Every candidate goes through ``fit_effort``, so a level left behind by a
    different model - or a hand-edited one the provider would reject - is
    dropped instead of sent.
    """
    from novakit.llm.reasoning import fit_effort, resolve_effort_levels

    from nova.registry.catalogue import spec_for

    try:
        provider_config = settings.providers.get(provider)
    except Exception:
        return None
    if provider_config is None:
        return None

    levels = resolve_effort_levels(
        model,
        provider_config.type,
        provider_config.models.get(model)
        if isinstance(provider_config.models, dict)
        else None,
        # The catalogue knows ladders config.json never states, and the picker
        # offers them. Reading only config here would let a user pick a level
        # the run then silently drops.
        spec_for(settings, provider, model),
    )
    if not levels:
        return None

    for candidate in (
        requested,
        session_effort,
        agent_effort,
        provider_config.models.get(model, {})
        if isinstance(provider_config.models, dict)
        else None,
    ):
        if isinstance(candidate, dict):
            candidate = candidate.get("reasoning_effort")
        fitted = fit_effort(levels, candidate)
        if fitted:
            return fitted
    return None


def _configured_provider(settings: Settings, provider: object) -> str:
    """A provider name, when it names one that is configured.

    A route to a provider that is not configured is no route at all: it would
    win every other source and then fail with "Unsupported provider", which
    reads like Nova is broken rather than like the provider is gone.
    """
    name = str(provider or "").strip()
    if not name or name not in settings.providers:
        return ""
    return name


def _route_tier(settings: Settings, provider: object, model: object) -> tuple[str, str]:
    """A provider/model pair, when the provider is configured.

    The pair matters: a provider from one source and a model from another asks
    a provider for a model it does not serve.
    """
    name = _configured_provider(settings, provider)
    if not name:
        return "", ""
    return name, str(model or "").strip()


def _first_configured_provider(settings: Settings) -> str:
    """The first provider in the configuration, or nothing."""
    return next(iter(settings.providers.keys()), "")


def _default_model(settings: Settings, provider: str) -> str:
    """The first model a provider serves, by declaration or by discovery.

    A provider can have nothing written down and still be usable: its models
    arrive through discovery, which deliberately does not write them down.
    """
    if not provider:
        return ""
    config = settings.providers.get(provider)
    if config is not None:
        keys = list(config.models.keys())
        if keys:
            return keys[0]
    from nova.registry.catalogue import load as load_catalogue

    rows = load_catalogue(settings).get(provider) or {}
    return next(iter(rows), "")


def profile_route(
    settings: Settings, agent_key: str
) -> tuple[str | None, str | None, str | None]:
    """The (provider, model, effort) the active orchestration profile gives *agent_key*."""
    active = settings.orchestration_profiles.active.strip()
    if not active:
        return None, None, None
    routes = settings.orchestration_profiles.profiles.get(active)
    if not isinstance(routes, dict):
        return None, None, None
    raw = routes.get(agent_key, routes.get("*"))
    if not isinstance(raw, str) or not raw:
        return None, None, None
    route_part, _, effort_raw = raw.partition("@")
    provider, _, model = route_part.partition("/")
    if not provider.strip() or not model.strip():
        return None, None, None
    effort = effort_raw.strip() or None
    return provider.strip(), model.strip(), effort


def resolve_route(
    settings: Settings, tiers: Sequence[tuple[object, object]]
) -> tuple[str, str]:
    """The provider and model a turn runs on.

    Tiers are ordered by precedence. A tier whose provider is not configured is
    no route at all -- it would otherwise win every other source and then fail
    with "Unsupported provider" -- and a provider is never paired with a model
    from another tier, which asks a provider for a model it does not serve.

    Args:
        settings: The loaded settings, for the configured providers.
        tiers: ``(provider, model)`` sources, most authoritative first.

    Returns:
        The provider and model to run on. Both empty when nothing is
        configured, which the caller reports as a missing route.
    """
    for provider, model in tiers:
        name, tier_model = _route_tier(settings, provider, model)
        if name:
            return name, tier_model or _default_model(settings, name)
    fallback = _first_configured_provider(settings)
    return fallback, _default_model(settings, fallback)


def registry_cache_key(
    agent_key: str,
    model: str,
    is_sub_agent: bool,
    posture_marker: str,
    permission_mode: str,
    learning_enabled: bool = False,
    code_mode_enabled: bool = False,
    mcp_codemode_marker: str = "",
    plugin_marker: str = "",
    catalog_marker: str = "",
    session_mcp_marker: str = "",
) -> str:
    """The identity of a cached tool registry.

    The permission mode is part of it because the behaviour bound to every tool
    changes with the mode: a registry built under ``dontAsk`` refuses calls an
    ``ask`` session is meant to prompt for, so reusing one for the other makes a
    config change look ignored -- or, the other way round, prompts in a run
    nobody is watching. The posture marker has been here for the same reason
    since the read-only sub-agent work.

    Learning is in the key for the same class of reason: enabling it adds
    ``session_search`` to the registry, and a registry cached while it was off
    would keep that tool missing for the life of the process -- including after
    a config reload turns the loop on.

    Code Mode is in the key for the same reason again: ``code_mode_enabled``
    means the config enables it *and* the QuickJS runtime is installed, so a
    registry cached on one side of either change would keep answering for
    the other.

    The MCP codemode marker is in the key for the same reason a third time: a
    server whose ``codemode`` flag flips moves its tools between direct calls
    and the Code Mode guest, so a registry cached before the flip would keep
    answering the old way.
    """
    return (
        f"{agent_key}:{model}:{is_sub_agent}:{posture_marker}:"
        f"{permission_mode}:{int(learning_enabled)}:{int(code_mode_enabled)}:"
        f"{mcp_codemode_marker}:{plugin_marker}:{catalog_marker}:"
        f"{session_mcp_marker}"
    )


def build_mcp_codemode_marker(settings: Settings) -> str:
    """A stable ``server=0/1`` summary of each MCP server's Code Mode flag.

    Sorted by server name so config key order never changes the key, and
    explicit about the effective flag (master switch folded in) so flipping
    either the switch or one server's ``codemode`` invalidates the cache.
    """
    from nova.mcp.manager import effective_mcp_codemode

    enabled = settings.code_mode.enabled
    parts = []
    for name in sorted(settings.mcp_servers):
        config = settings.mcp_servers[name]
        flag = effective_mcp_codemode(
            config if isinstance(config, dict) else {}, enabled
        )
        parts.append(f"{name}={int(flag)}")
    return ",".join(parts)


async def build_agent(
    agent_key: str = DEFAULT_AGENT_KEY,
    llm: LLMProvider | None = None,
    provider: str | None = None,
    model: str | None = None,
    is_new_session: bool = False,
    is_sub_agent: bool = False,
    depth: int = 0,
    data_source: DataSourceProtocol | None = None,
    on_title_updated: Callable[[str, str], None] | None = None,
    session_id: str | None = None,
    reasoning_effort: str | None = None,
    permission_mode: str | None = None,
    max_turns: int | None = None,
    poll_inbox: PollInbox | None = None,
    temperature: float | None = None,
    workspace_dir: str | None = None,
) -> Agent:
    """Build the agent for one turn, resolving its provider/model route.

    Sub-agents resolve profile > definition > caller. The main agent
    resolves explicit-request > session > profile > definition, except
    that a request merely echoing the session pin (or carrying no complete
    provider/model pair) lets the profile beat the session pin.
    """
    settings = get_settings()

    from nova.plugins.manager import ensure_plugins_loaded, get_plugin_marker

    await ensure_plugins_loaded()
    plugin_marker = get_plugin_marker()
    if plugin_marker != _last_plugin_marker[0]:
        _last_plugin_marker[0] = plugin_marker

    definition = _resolve_definition(agent_key, workspace_dir)
    agent_dir = definition.resolved_workspace_dir or (
        get_settings().home / "agents" / definition.key
    )
    prompt_config = _prompt_config(definition, agent_dir, workspace_dir)
    if session_id and not is_sub_agent:
        from nova.prompt.session_prompts import get_session_system_prompt
        from nova.session.additional_dirs import get_session_additional_directories

        session_prompt = get_session_system_prompt(session_id)
        if session_prompt is not None:
            prompt_config.system_prompt_mode, prompt_config.system_prompt_text = (
                session_prompt
            )
        prompt_config.additional_directories = get_session_additional_directories(
            session_id
        )

    # Read once: the session tier feeds both the route and the effort fallback.
    session_route: dict = {}
    if session_id and not is_sub_agent:
        try:
            source = data_source or await get_default_data_source()
            session_route = await source.get_session(session_id) or {}
        except Exception:
            session_route = {}

    if is_sub_agent:
        # A sub-agent runs on its own configured route; empty inherits the
        # caller, then falls back to the first configured route.
        profile_provider, profile_model, profile_effort = profile_route(
            settings, agent_key
        )
        resolved_provider, resolved_model = resolve_route(
            settings,
            (
                (profile_provider, profile_model),
                (definition.provider, definition.model),
                (provider, model),
            ),
        )
    else:
        # Route precedence for the main agent: an explicit request route (a
        # complete provider/model pair this turn that differs from the
        # session's pinned pair) beats the session pin, which beats the
        # active profile, which beats the agent definition. When the request
        # merely echoes the session pin -- as the TUI does every turn -- or
        # carries no complete pair at all, the profile beats the session pin
        # instead, so a configured profile is not shadowed by its own echo.
        # A pair with either side empty is not a matching pair, mirroring
        # ``resolve_route``. The session tier is what makes a resumed
        # conversation run on the model it was run with, instead of silently
        # following the agent to whatever it points at now.
        profile_provider, profile_model, profile_effort = profile_route(
            settings, agent_key
        )
        session_provider = session_route.get("provider")
        session_model = session_route.get("model")
        request_pair = (str(provider or "").strip(), str(model or "").strip())
        session_pair = (
            str(session_provider or "").strip(),
            str(session_model or "").strip(),
        )
        profile_tier = (profile_provider, profile_model)
        session_tier = (session_provider, session_model)
        definition_tier = (definition.provider, definition.model)
        definition_changed = False
        if (definition.provider or definition.model) and session_route:
            if definition.scope == "plugin":
                definition_changed = _plugin_pin_override(definition)
            else:
                raw_updated = session_route.get("updated_at")
                session_updated = (
                    int(raw_updated) if isinstance(raw_updated, (int, float)) else 0
                )
                definition_changed = definition.updated_at > session_updated
        if all(request_pair) and request_pair != session_pair:
            tiers = (
                (provider, model),
                session_tier,
                profile_tier,
                definition_tier,
            )
        elif definition_changed:
            tiers = (
                profile_tier,
                definition_tier,
                session_tier,
                (provider, model),
            )
        else:
            tiers = (
                profile_tier,
                session_tier,
                (provider, model),
                definition_tier,
            )
        resolved_provider, resolved_model = resolve_route(settings, tiers)

    if not resolved_provider or not resolved_model:
        raise ValueError(
            f"Agent '{agent_key}' has no configured provider/model. "
            "Set one via /create-agent or the agent's IDENTITY.md frontmatter."
        )

    if is_sub_agent:
        # Explicit profile / definition effort wins; otherwise inherit the
        # caller's (parent session) effort, then the model's configured default.
        resolved_effort = _resolve_effort(
            settings=settings,
            provider=resolved_provider,
            model=resolved_model,
            requested=profile_effort or definition.reasoning_effort or reasoning_effort,
            session_effort=None,
            agent_effort=None,
        )
    else:
        resolved_effort = _resolve_effort(
            settings=settings,
            provider=resolved_provider,
            model=resolved_model,
            requested=reasoning_effort,
            session_effort=session_route.get("reasoning_effort"),
            agent_effort=profile_effort or definition.reasoning_effort,
        )

    allowed_tools = resolve_allowed_tools(definition)
    # A read-only agent may still be given the shell for inspection. The flag
    # makes that shell refuse anything it cannot prove only reads.
    shell_read_only = normalize_posture(definition.posture) == READ_ONLY

    # Cache 2: LLMProvider
    llm = llm or build_llm(provider=resolved_provider, model=resolved_model)

    # A reviewer that shares the agent's model spends the agent's budget to answer
    # one word, so it can be pointed at a smaller one. None keeps the previous
    # behaviour of using the agent's own provider.
    review = get_settings().approval_review
    review_llm = None
    review_model = ""
    if review.enabled:
        review_model = review.model or resolved_model
        if review.provider or review.model:
            review_llm = build_llm(
                provider=review.provider or resolved_provider,
                model=review_model,
            )

    # The permission mode is read from the security-policy file, not from
    # config.json: it changes what the *rules* do when they fire, so it belongs
    # beside them. Read once per process, the way both axes are. An explicit
    # override wins: a headless run passes "dontAsk" so approval-gated tools are
    # refused instead of waiting on a human who is not there. The override is
    # part of the registry cache key below, so each mode keeps its own tools.
    permission_mode = permission_mode or get_policy_provider().permission_mode()

    agent_config = AgentConfig(
        model=resolved_model,
        provider=resolved_provider,
        reasoning_effort=resolved_effort,
        shell_review=review.enabled,
        permission_mode=permission_mode,
        shell_read_only=shell_read_only,
        temperature=temperature,
    )
    # A per-turn iteration cap from the caller; None keeps the built-in
    # default. The registry cache below holds only toolsets, never this
    # config, so the cap needs no cache-key entry: every build_agent call
    # creates a fresh Agent around its own config.
    if max_turns is not None:
        agent_config.max_iterations = max_turns
    agent = Agent.create(
        config=agent_config,
        llm_provider=llm,
        review_llm=review_llm,
        review_model=review_model,
        agent_key=agent_key,
        agent_dir=agent_dir,
        is_sub_agent=is_sub_agent,
        depth=depth,
        allowed_tools=allowed_tools,
        prompt_config=prompt_config,
        data_source=data_source or await get_default_data_source(),
        on_title_updated=on_title_updated,
        poll_inbox=poll_inbox,
        workspace_dir=workspace_dir,
    )

    # Cache 3: ToolRegistry (shallow copy + rebind skill tools). The posture
    # marker is part of the key so a read-only sub-agent never reuses a fuller toolset,
    # and the permission mode is part of it for the same reason: the behaviour
    # bound to every tool changes with the mode, so a dontAsk registry reused
    # for an ask session would refuse commands the session is meant to prompt
    # for -- or the reverse, which is worse.
    posture_marker = (
        ""
        if allowed_tools is None and not shell_read_only
        else f"{int(shell_read_only)}:" + ",".join(sorted(allowed_tools or ()))
    )
    from nova.code_mode import is_available as is_code_mode_available

    session_mcp_marker = ""
    if session_id and not is_sub_agent:
        from nova.mcp.session import session_mcp_fingerprint

        fingerprint = session_mcp_fingerprint(session_id)
        if fingerprint:
            session_mcp_marker = f"{session_id}:{fingerprint}"
    reg_key = registry_cache_key(
        agent_key,
        resolved_model,
        is_sub_agent,
        posture_marker,
        permission_mode,
        learning_enabled=bool(agent.learning_loop),
        code_mode_enabled=settings.code_mode.enabled and is_code_mode_available(),
        mcp_codemode_marker=build_mcp_codemode_marker(settings),
        plugin_marker=plugin_marker,
        catalog_marker=str(definition.source_path)
        + ":"
        + (
            definition.fingerprint
            if definition.scope == "plugin" and definition.fingerprint
            else str(definition.updated_at)
        )
        + ":"
        + ",".join(definition.tools or ()),
        session_mcp_marker=session_mcp_marker,
    )
    cached_registry = _registry_cache.get(reg_key)
    if cached_registry is not None:
        agent.replace_tool_registry(ToolRegistry(source=cached_registry))
        agent.rebind_skill_tools()
    else:
        await agent.register_all_tools(session_id=session_id)
        _registry_cache[reg_key] = agent.tool_registry

    if is_new_session and not is_sub_agent:
        await _run_session_start_hooks(session_id or "")

    return agent


async def _run_session_start_hooks(session_id: str) -> None:
    """Fire SessionStart scripts for a new session, logging what they add.

    The context is logged rather than injected: the prompt is already built
    by now, and there is no channel from here into it. A hook that fails or
    times out only costs its own output, never the session.
    """
    from nova.hooks.runner import run_session_start_hooks

    try:
        context = await run_session_start_hooks(
            get_settings().hooks, session_id=session_id
        )
    except Exception:
        log.warning("SessionStart hooks failed", exc_info=True)
        return
    if context:
        log.info("SessionStart hooks context: %s", context[:2000])
