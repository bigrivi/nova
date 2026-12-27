"""Parsing and validation for each config.json block."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from nova.settings.models import (
    DEFAULT_HOOK_TIMEOUT,
    HOOK_EVENTS,
    WEB_SEARCH_PROVIDERS,
    ApprovalReviewSettings,
    BudgetSettings,
    CodeModeSettings,
    CompactionSettings,
    GoalSettings,
    HookCommand,
    HooksSettings,
    LearningSettings,
    LoopSettings,
    OrchestrationProfiles,
    ProviderConfig,
    ScratchpadSettings,
    TerminalSettings,
    TranscriptionSettings,
    TTSSettings,
    VisionSettings,
    WebSearchSettings,
    WorktreeSettings,
)
from nova.settings.storage import DEFAULT_SERVER_PORT, resolve_secret


def _require_object(raw: object, section: str) -> dict[str, Any]:
    """Return *raw* as a section dict; ``None`` means an empty section."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid Nova config: '{section}' must be an object")
    return raw


def _require_bool(raw: dict[str, Any], section: str, key: str, default: bool) -> bool:
    """Read a boolean field, rejecting non-bools (including 0/1)."""
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"Invalid Nova config: '{section}.{key}' must be a boolean")
    return value


def _require_str(raw: dict[str, Any], section: str, key: str, default: str = "") -> str:
    """Read a string field."""
    value = raw.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"Invalid Nova config: '{section}.{key}' must be a string")
    return value


def _require_non_negative_int(
    raw: dict[str, Any], section: str, key: str, default: int
) -> int:
    """Read a non-negative integer field, rejecting bools and floats."""
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(
            f"Invalid Nova config: '{section}.{key}' must be a non-negative integer"
        )
    return value


def _require_positive_number(
    raw: dict[str, Any], section: str, key: str, default: float
) -> float:
    """Read a finite positive number field."""
    value = raw.get(key, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 < float(value) < float("inf")
    ):
        raise ValueError(
            f"Invalid Nova config: '{section}.{key}' must be a positive number"
        )
    return float(value)


def _parse_provider_configs(
    raw_providers: object,
    credentials: dict[str, str] | None = None,
    home: Path | None = None,
) -> dict[str, ProviderConfig]:
    providers_raw = _require_object(raw_providers, "providers")

    providers: dict[str, ProviderConfig] = {}
    for key, raw in providers_raw.items():
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid Nova config: provider '{key}' must be an object")
        # A config entry states its own transport. Presets fill the connect form
        # and stand in for a key with no entry at all; they are never merged
        # into an entry that exists, because then what this file means would
        # depend on a cache that a fresh install may not have yet.
        provider_type = str(raw.get("type", "")).strip()
        if not provider_type:
            raise ValueError(
                f"Invalid Nova config: provider '{key}' is missing 'type'. "
                "A config entry must declare it, for example "
                f'"type": "openai-compatible".'
            )
        name = str(raw.get("name", key)).strip() or key
        options = raw.get("options") or {}
        raw_models = raw.get("models") or {}
        if not isinstance(options, dict):
            raise ValueError(
                f"Invalid Nova config: provider '{key}' options must be an object"
            )
        if not isinstance(raw_models, dict):
            raise ValueError(
                f"Invalid Nova config: provider '{key}' models must be an object"
            )
        normalized_options = dict(options)
        if (
            provider_type in {"openai-compatible", "openai-response"}
            and not str(normalized_options.get("base_url", "")).strip()
        ):
            raise ValueError(
                f"Invalid Nova config: provider '{key}' is missing "
                "'options.base_url'; an OpenAI-compatible entry needs the endpoint "
                "it talks to."
            )
        if "api_key" in normalized_options:
            normalized_options["api_key"] = resolve_secret(
                normalized_options["api_key"]
            )
        normalized_models: dict[str, dict[str, Any]] = {}
        for model_key, model_value in raw_models.items():
            if isinstance(model_value, dict):
                normalized_models[model_key] = dict(model_value)
            else:
                normalized_models[model_key] = {"name": model_value}
        providers[key] = ProviderConfig(
            type=provider_type,
            name=name,
            options=normalized_options,
            models=normalized_models,
            custom=raw.get("custom") is True,
        )

    # A key on its own is a provider: the preset supplies the transport,
    # so connecting never has to write an entry into config.json. An explicit
    # config entry always wins, which is how an override survives.
    from nova.registry.presets import preset_for

    for provider_key, api_key in (credentials or {}).items():
        if provider_key in providers:
            # An override describes shape, not necessarily auth: a config entry
            # without its own key still gets the one stored for the machine.
            existing = providers[provider_key]
            if not str(existing.options.get("api_key", "") or "").strip():
                existing.options["api_key"] = resolve_secret(api_key)
            continue
        preset = preset_for(provider_key, home)
        if preset is None:
            # A key with no transport is a provider Nova cannot build: it has
            # no base URL and no wire type. Dropping it silently would look
            # like the provider vanished, so say which one and what fixes it.
            logging.getLogger(__name__).warning(
                "Provider %r has a stored key but no known preset, so it cannot "
                "be loaded. Connect it again from /connect (or give it a "
                "config.json entry with type and base_url).",
                provider_key,
            )
            continue
        providers[provider_key] = ProviderConfig(
            type=preset.type,
            name=preset.label,
            options={"base_url": preset.base_url, "api_key": resolve_secret(api_key)},
            models={},
        )
    return providers


def _resolve_transcription_api_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _parse_transcription_config(raw: object) -> TranscriptionSettings:
    data = _require_object(raw, "transcription")
    api_key = str(data.get("api_key", "")).strip()
    if not api_key:
        api_key = _resolve_transcription_api_key()
    return TranscriptionSettings(
        provider=str(data.get("provider", "groq")).strip() or "groq",
        api_key=api_key,
        base_url=str(data.get("base_url", "https://api.groq.com/openai/v1")).strip()
        or "https://api.groq.com/openai/v1",
        model=str(data.get("model", "whisper-large-v3-turbo")).strip()
        or "whisper-large-v3-turbo",
        language=str(data.get("language", "zh")).strip() or "zh",
    )


def _parse_tts_config(raw: object) -> TTSSettings:
    data = _require_object(raw, "tts")
    provider = str(data.get("provider", "edge")).strip().lower() or "edge"
    try:
        speed = float(data.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    if speed <= 0:
        speed = 1.0
    api_key = str(data.get("api_key", "")).strip()
    base_url = str(data.get("base_url", "")).strip()
    return TTSSettings(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=str(data.get("model", "tts-1")).strip() or "tts-1",
        voice=str(data.get("voice", "alloy")).strip() or "alloy",
        language=str(data.get("language", "en")).strip() or "en",
        speed=speed,
    )


def _parse_voice_sections(
    config_payload: dict[str, Any],
) -> tuple[TranscriptionSettings, TTSSettings]:
    """Parse transcription/tts from either the legacy flat or nested layout.

    The legacy layout has ``transcription`` = STT and a top-level ``tts``;
    the nested layout puts both under ``transcription`` as ``stt`` / ``tts``.
    """
    raw_trans = config_payload.get("transcription")
    if isinstance(raw_trans, dict) and ("stt" in raw_trans or "tts" in raw_trans):
        stt_raw = raw_trans.get("stt")
        tts_raw = raw_trans.get("tts")
    else:
        stt_raw = raw_trans
        tts_raw = config_payload.get("tts")
    return _parse_transcription_config(stt_raw), _parse_tts_config(tts_raw)


def _parse_web_search_config(raw: object) -> WebSearchSettings:
    data = _require_object(raw, "web_search")
    provider = str(data.get("provider", "auto")).strip().lower() or "auto"
    if provider not in WEB_SEARCH_PROVIDERS:
        allowed = ", ".join(WEB_SEARCH_PROVIDERS)
        raise ValueError(
            f"Invalid Nova config: 'web_search.provider' must be one of {allowed}"
        )
    return WebSearchSettings(
        provider=provider,
        exa_api_key=str(data.get("exa_api_key", "")).strip()
        or os.getenv("NOVA_EXA_API_KEY", "").strip()
        or os.getenv("EXA_API_KEY", "").strip(),
        parallel_api_key=str(data.get("parallel_api_key", "")).strip()
        or os.getenv("NOVA_PARALLEL_API_KEY", "").strip()
        or os.getenv("PARALLEL_API_KEY", "").strip(),
        keenable_api_key=str(data.get("keenable_api_key", "")).strip()
        or os.getenv("NOVA_KEENABLE_API_KEY", "").strip()
        or os.getenv("KEENABLE_API_KEY", "").strip(),
    )


def _parse_approval_review_config(raw: object) -> ApprovalReviewSettings:
    data = _require_object(raw, "approval_review")
    return ApprovalReviewSettings(
        enabled=_require_bool(data, "approval_review", "enabled", False),
        provider=str(data.get("provider", "")).strip(),
        model=str(data.get("model", "")).strip(),
    )


def _parse_vision_config(raw: object) -> VisionSettings:
    data = _require_object(raw, "vision")
    return VisionSettings(
        enabled=_require_bool(data, "vision", "enabled", False),
        provider=_require_str(data, "vision", "provider").strip(),
        model=_require_str(data, "vision", "model").strip(),
    )


def _parse_goals_config(raw: object) -> GoalSettings:
    data = _require_object(raw, "goals")
    judge_provider = _require_str(data, "goals", "judge_provider")
    judge_model = _require_str(data, "goals", "judge_model")
    max_token_budget = _require_non_negative_int(data, "goals", "max_token_budget", 0)
    blocker_recheck_seconds: tuple[float, ...] = (120.0, 300.0, 600.0)
    if "blocker_recheck_seconds" in data:
        delays = data["blocker_recheck_seconds"]
        if (
            not isinstance(delays, list)
            or not 1 <= len(delays) <= 10
            or any(
                isinstance(delay, bool)
                or not isinstance(delay, (int, float))
                or not 0 < float(delay) < float("inf")
                for delay in delays
            )
        ):
            raise ValueError(
                "Invalid Nova config: 'goals.blocker_recheck_seconds' must be "
                "a list of 1 to 10 positive numbers"
            )
        blocker_recheck_seconds = tuple(float(delay) for delay in delays)
    return GoalSettings(
        judge_provider=judge_provider.strip(),
        judge_model=judge_model.strip(),
        max_token_budget=max_token_budget,
        blocker_recheck_seconds=blocker_recheck_seconds,
        wait_poll_seconds=_require_positive_number(
            data, "goals", "wait_poll_seconds", 5.0
        ),
        wait_max_seconds=_require_positive_number(
            data, "goals", "wait_max_seconds", 1800.0
        ),
    )


def _parse_loops_config(raw: object) -> LoopSettings:
    """Parse the ``loops`` block; every field is a non-negative int.

    Args:
        raw: The raw ``loops`` value from config.json, or None when absent.

    Returns:
        The parsed loop settings, defaulting each missing field.

    Raises:
        ValueError: When the block is not an object, a field is not an int
            (bools included), is negative, or ``self_paced_floor_seconds``
            is zero.
    """
    data = _require_object(raw, "loops")
    defaults = LoopSettings()
    values: dict[str, int] = {}
    for name in (
        "min_interval_seconds",
        "max_ticks",
        "max_lifetime_days",
        "self_paced_floor_seconds",
        "self_paced_ceiling_seconds",
    ):
        values[name] = _require_non_negative_int(
            data, "loops", name, getattr(defaults, name)
        )
    if values["self_paced_floor_seconds"] < 1:
        raise ValueError(
            "Invalid Nova config: 'loops.self_paced_floor_seconds' must be "
            "a non-negative integer"
        )
    return LoopSettings(**values)


def _parse_code_mode_config(raw: object) -> CodeModeSettings:
    data = _require_object(raw, "code_mode")
    return CodeModeSettings(enabled=_require_bool(data, "code_mode", "enabled", False))


def _parse_learning_config(raw: object) -> LearningSettings:
    data = _require_object(raw, "learning")
    nudge = data.get("nudge_interval_turns", 5)
    min_tools = data.get("skill_extraction_min_tool_calls", 4)
    nudge_val = int(nudge) if nudge is not None and isinstance(nudge, (int, str)) else 5
    min_tools_val = (
        int(min_tools)
        if min_tools is not None and isinstance(min_tools, (int, str))
        else 4
    )
    return LearningSettings(
        enabled=bool(data.get("enabled", False)),
        nudge_interval_turns=nudge_val,
        skill_extraction_min_tool_calls=min_tools_val,
        user_model_enabled=bool(data.get("user_model_enabled", False)),
        session_search_enabled=bool(data.get("session_search_enabled", True)),
        provider=str(data.get("provider", "")).strip(),
        model=str(data.get("model", "")).strip(),
    )


def _parse_mcp_trust_project_servers(raw: object) -> bool:
    """Read the top-level ``mcp_trust_project_servers`` flag, fail-closed.

    The project MCP layer (``<workspace>/.mcp.json``) is a file a cloned
    repository can plant, so it only loads on an explicit opt-in. Anything
    that is not a real bool -- a stray string, a number -- is treated as
    False with a warning rather than stopping Nova from starting: a typo in
    an opt-in must not take the whole config down, and trusting by accident
    is the one failure this flag exists to prevent.
    """
    if raw is None:
        return False
    if isinstance(raw, bool):
        return raw
    logging.getLogger(__name__).warning(
        "Invalid Nova config: 'mcp_trust_project_servers' must be a boolean, "
        "got %r; treating it as false",
        raw,
    )
    return False


def _parse_budget_config(raw: object) -> BudgetSettings:
    """Parse the ``budget`` block; a bad field falls back to 0 (unlimited).

    Unlike ``goals``, a typo here must not stop Nova starting: the guard
    failing open on a malformed ceiling is safer than no Nova at all, and
    the warning names the dropped value.

    Args:
        raw: The raw ``budget`` value from config.json, or None when absent.

    Returns:
        The parsed budget settings, each field defaulting independently.
    """
    if raw is None:
        return BudgetSettings()
    if not isinstance(raw, dict):
        logging.getLogger(__name__).warning(
            "Invalid Nova config: 'budget' must be an object; ignoring it"
        )
        return BudgetSettings()
    token_raw = raw.get("daily_token_limit", 0)
    if isinstance(token_raw, bool) or not isinstance(token_raw, int) or token_raw < 0:
        logging.getLogger(__name__).warning(
            "Invalid Nova config: 'budget.daily_token_limit' must be a "
            "non-negative integer, got %r; treating it as unlimited",
            token_raw,
        )
        token_raw = 0
    cost_raw = raw.get("daily_cost_usd", 0.0)
    if (
        isinstance(cost_raw, bool)
        or not isinstance(cost_raw, (int, float))
        or not cost_raw >= 0
    ):
        logging.getLogger(__name__).warning(
            "Invalid Nova config: 'budget.daily_cost_usd' must be a "
            "non-negative number, got %r; treating it as unlimited",
            cost_raw,
        )
        cost_raw = 0.0
    return BudgetSettings(daily_token_limit=token_raw, daily_cost_usd=float(cost_raw))


def _parse_scratchpad_config(raw: object) -> ScratchpadSettings:
    """Parse the ``scratchpad`` block; ``enabled`` must be a real bool.

    Args:
        raw: The raw ``scratchpad`` value from config.json, or None when absent.

    Returns:
        The parsed scratchpad settings.

    Raises:
        ValueError: When the block is not an object, ``enabled`` is not a
            bool, or ``warn_bytes`` is not a non-negative int.
    """
    data = _require_object(raw, "scratchpad")
    return ScratchpadSettings(
        enabled=_require_bool(data, "scratchpad", "enabled", True),
        warn_bytes=_require_non_negative_int(
            data, "scratchpad", "warn_bytes", ScratchpadSettings.warn_bytes
        ),
    )


def _parse_worktree_config(raw: object) -> WorktreeSettings:
    data = _require_object(raw, "worktree")
    base_ref = str(data.get("base_ref", "fresh")).strip() or "fresh"
    if base_ref not in ("fresh", "head"):
        raise ValueError(
            "Invalid Nova config: 'worktree.base_ref' must be 'fresh' or 'head'"
        )
    return WorktreeSettings(
        base_ref=base_ref,
        base_dir=str(data.get("base_dir", "")).strip(),
    )


def _parse_terminal_config(raw: object) -> TerminalSettings:
    data = _require_object(raw, "terminal")
    port_raw = data.get("ssh_port", 22)
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        port = 22
    return TerminalSettings(
        backend=str(data.get("backend", "local")).strip() or "local",
        ssh_host=str(data.get("ssh_host", "")).strip(),
        ssh_user=str(data.get("ssh_user", "")).strip(),
        ssh_port=port,
        ssh_key=str(data.get("ssh_key", "")).strip(),
        docker_image=str(data.get("docker_image", "")).strip(),
        docker_container=str(data.get("docker_container", "")).strip(),
        docker_workdir=str(data.get("docker_workdir", "/workspace")).strip()
        or "/workspace",
    )


def _parse_compaction_config(raw: object) -> CompactionSettings:
    data = _require_object(raw, "compaction")
    default_window = int(data.get("default_context_window", 128000))
    return CompactionSettings(
        provider=str(data.get("provider", "")).strip(),
        model=str(data.get("model", "")).strip(),
        output_reserve_tokens=int(data.get("output_reserve_tokens", 16000)),
        summary_reserve_tokens=int(data.get("summary_reserve_tokens", 8000)),
        snip_max_chars=int(data.get("snip_max_chars", 2000)),
        snip_tool_output_token_budget=int(
            data.get("snip_tool_output_token_budget", 50000)
        ),
        snip_preserve_last_n_messages=int(
            data.get("snip_preserve_last_n_messages")
            or data.get("snip_preserve_last_n_turns")
            or 12
        ),
        summary_keep_tokens=_parse_summary_keep_tokens(data, default_window),
        max_consecutive_failures=int(data.get("max_consecutive_failures", 3)),
        default_context_window=default_window,
    )


#: Floor for the recent-portion budget. Below this, ``find_split_point`` targets
#: only the last message or two, compaction frees almost nothing, the threshold
#: stays exceeded, and every turn recompacts until the breaker opens. A config
#: value of 0 or negative would otherwise cause exactly that.
_MIN_SUMMARY_KEEP_TOKENS = 1024


def _parse_summary_keep_tokens(raw: dict[str, Any], default_window: int) -> int:
    """Read the recent-portion budget, honouring the ratio that preceded it.

    The budget is absolute because a share of the history grew with the history:
    one turn that dumped a huge tool result left a permanently higher floor for
    the rest of the session. A ratio cannot be honoured without knowing the
    window, so it is converted against the configured default as an approximation
    of what the author was asking for.
    """
    if "summary_keep_tokens" in raw:
        return max(_MIN_SUMMARY_KEEP_TOKENS, int(raw["summary_keep_tokens"]))
    if "summary_keep_ratio" in raw:
        converted = int(float(raw["summary_keep_ratio"]) * default_window)
        logging.getLogger(__name__).warning(
            "config.json compaction.summary_keep_ratio is deprecated and has been "
            "read as summary_keep_tokens=%d; set summary_keep_tokens directly",
            converted,
        )
        return max(_MIN_SUMMARY_KEEP_TOKENS, converted)
    return CompactionSettings.summary_keep_tokens


def _parse_hooks_config(raw: object) -> HooksSettings:
    data = _require_object(raw, "hooks")
    enabled = _require_bool(data, "hooks", "enabled", False)
    raw_events = data.get("events", {})
    if raw_events is None:
        raw_events = {}
    if not isinstance(raw_events, dict):
        raise ValueError("Invalid Nova config: 'hooks.events' must be an object")
    events: dict[str, tuple[HookCommand, ...]] = {}
    for name, entries in raw_events.items():
        if name not in HOOK_EVENTS:
            logging.getLogger(__name__).warning(
                "Ignoring unknown hooks event %r; known events are %s",
                name,
                ", ".join(HOOK_EVENTS),
            )
            continue
        if not isinstance(entries, list):
            raise ValueError(
                f"Invalid Nova config: 'hooks.events.{name}' must be a list"
            )
        commands: list[HookCommand] = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(
                    f"Invalid Nova config: 'hooks.events.{name}' entries "
                    "must be objects"
                )
            command = str(entry.get("command", "")).strip()
            if not command:
                raise ValueError(
                    f"Invalid Nova config: 'hooks.events.{name}' entries "
                    "need a 'command'"
                )
            try:
                timeout = float(entry.get("timeout", DEFAULT_HOOK_TIMEOUT))
            except (TypeError, ValueError):
                timeout = DEFAULT_HOOK_TIMEOUT
            if timeout <= 0:
                timeout = DEFAULT_HOOK_TIMEOUT
            commands.append(HookCommand(command=command, timeout=timeout))
        events[name] = tuple(commands)
    return HooksSettings(enabled=enabled, events=events)


def _parse_orchestration_profiles(raw: object) -> OrchestrationProfiles:
    if not isinstance(raw, dict):
        return OrchestrationProfiles()
    active_raw = raw.get("active", "")
    active = str(active_raw).strip() if isinstance(active_raw, str) else ""
    extends: dict[str, str] = {}
    raw_extends = raw.get("extends", {})
    if isinstance(raw_extends, dict):
        for name, base in raw_extends.items():
            if isinstance(name, str) and isinstance(base, str):
                extends[name] = base
    profiles: dict[str, dict[str, str]] = {}
    raw_profiles = raw.get("profiles", {})
    if isinstance(raw_profiles, dict):
        for name, routes in raw_profiles.items():
            if not isinstance(name, str) or not isinstance(routes, dict):
                continue
            cleaned: dict[str, str] = {}
            for agent_key, route in routes.items():
                if not isinstance(agent_key, str) or not isinstance(route, str):
                    continue
                cleaned[agent_key] = route
            profiles[name] = cleaned
    resolved: dict[str, dict[str, str]] = {}
    for name, own in profiles.items():
        chain: list[str] = []
        seen = {name}
        current = name
        cyclic = False
        while True:
            base = extends.get(current)
            if not base or base not in profiles:
                break
            if base in seen:
                cyclic = True
                break
            seen.add(base)
            chain.append(base)
            current = base
        if cyclic:
            logging.getLogger(__name__).warning(
                "orchestration_profiles extends cycle detected at %r; "
                "using only its own routes",
                name,
            )
            resolved[name] = dict(own)
            continue
        merged: dict[str, str] = {}
        for base in reversed(chain):
            merged.update(profiles[base])
        merged.update(own)
        resolved[name] = merged
    return OrchestrationProfiles(active=active, profiles=resolved, extends=extends)


def _parse_fs_roots(raw: object) -> tuple[str, ...]:
    """``server.fs_roots``: directories remote clients may browse, if any."""
    if not isinstance(raw, dict):
        return ()
    value = raw.get("fs_roots")
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("Invalid Nova config: server.fs_roots must be a list of paths")
    return tuple(item.strip() for item in value if item.strip())


def _parse_port(raw: dict[str, Any], key: str, default: int) -> int:
    raw_port = raw.get(key, default)
    try:
        port = int(str(raw_port).strip() if isinstance(raw_port, str) else raw_port)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid Nova config: 'server.{key}' must be an integer, got {raw_port!r}"
        ) from exc
    if not 1 <= port <= 65535:
        raise ValueError(
            f"Invalid Nova config: 'server.{key}' must be 1-65535, got {port}"
        )
    return port


def _parse_server_config(raw: object) -> tuple[str, int, str, str, str]:
    data = _require_object(raw, "server")
    host = str(data.get("host", "127.0.0.1")).strip() or "127.0.0.1"
    port = _parse_port(data, "port", DEFAULT_SERVER_PORT)
    log_level = str(data.get("log_level", "INFO")).strip().upper() or "INFO"
    auth_user = str(data.get("auth_user", "")).strip()
    raw_password = data.get("auth_password", "")
    auth_password = raw_password if isinstance(raw_password, str) else str(raw_password)
    if bool(auth_user) != bool(auth_password):
        logging.getLogger(__name__).warning(
            "Nova config 'server' sets only one of auth_user/auth_password; "
            "LAN auth stays disabled until both are set."
        )
    return host, port, log_level, auth_user, auth_password
