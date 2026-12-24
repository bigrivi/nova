"""
Application settings loaded from the config file.

The config file is the single source of truth for server bindings and
credentials. Only ``NOVA_HOME`` (where the config file lives) and
``NOVA_FRONTEND_DIST`` (a build artifact pointer) come from the environment.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from novakit.compaction.config import CompactionConfig


def nova_home() -> Path:
    """The Nova state directory: ``$NOVA_HOME``, or ``~/.nova``.

    Every place that needs to know where Nova keeps its files asks here.
    Reading ``NOVA_HOME`` at each call site is how one of them ended up
    reading ``~/.nova`` while everything around it honoured the override.
    """
    return Path(os.getenv("NOVA_HOME", Path.home() / ".nova")).expanduser()


@dataclass(frozen=True)
class RuntimePaths:
    home: Path
    workspace_dir: Path
    logs_dir: Path
    database_path: Path
    skills_dir: Path


@dataclass(frozen=True)
class ServerSettings:
    host: str
    port: int


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    provider_type: str
    provider_name: str
    provider_options: dict[str, Any]
    ollama_base_url: str
    openai_base_url: str
    openai_api_key: str


@dataclass(frozen=True)
class ProviderConfig:
    type: str
    name: str
    options: dict[str, Any]
    models: dict[str, dict[str, Any]]
    #: True for an endpoint the user declared themselves. Nova does not poll
    #: such a provider for a model list: the declaration is the truth.
    custom: bool = False

    @property
    def pollable(self) -> bool:
        """Whether Nova may read this provider's model list from the endpoint.

        One rule, read by every caller: a custom endpoint is a declaration, and
        asking it again would replace that with whatever it happens to serve.
        """
        return not self.custom


@dataclass(frozen=True)
class TranscriptionSettings:
    """Voice-to-text, overridable via config.json ``transcription`` block.

    Billing rides the user's own provider key (Nova has no subscription);
    Whisper-class endpoints cost roughly $0.006/min. Absent without an
    api_key, in which case the composer hides the microphone button.
    """

    provider: str = "groq"
    api_key: str = field(default="", repr=False)
    base_url: str = "https://api.groq.com/openai/v1"
    model: str = "whisper-large-v3-turbo"
    language: str = "zh"

    @property
    def enabled(self) -> bool:
        return bool(self.api_key.strip())


@dataclass(frozen=True)
class TTSSettings:
    """Text-to-speech, overridable via config.json ``tts`` block.

    Mirrors the transcription bring-your-own-key pattern: a provider selects
    the backend (edge/openai/azure/breeze/custom), base_url/api_key point at
    it, and an empty configuration disables voice output.
    """

    provider: str = "edge"
    api_key: str = field(default="", repr=False)
    base_url: str = ""
    model: str = "tts-1"
    voice: str = "alloy"
    language: str = "en"
    speed: float = 1.0

    @property
    def enabled(self) -> bool:
        if self.provider == "edge":
            return True
        return bool(self.base_url.strip() or self.api_key.strip())


WEB_SEARCH_PROVIDERS = ("auto", "exa", "parallel", "keenable")


@dataclass(frozen=True)
class WebSearchSettings:
    """Web search backend selection, overridable via config.json ``web_search``.

    Search is a baseline capability, so every backend is usable keyless and a
    key is an optional upgrade that raises the caller's rate ceiling rather
    than a prerequisite. ``provider`` pins a single backend; ``auto`` spreads
    calls across the ring so one backend's free allowance is not the ceiling
    for the whole agent.
    """

    provider: str = "auto"
    exa_api_key: str = field(default="", repr=False)
    parallel_api_key: str = field(default="", repr=False)
    keenable_api_key: str = field(default="", repr=False)


@dataclass(frozen=True)
class ApprovalReviewSettings:
    """Model second opinion on actions a permission rule flagged.

    Off by default. A review costs a model call on the approval path, and a
    reviewer that waves through an action the user would have refused is a worse
    failure than a prompt.

    ``provider``/``model`` are optional and default to the agent's own, which is
    the obvious first setting. Point them at something smaller when the agent runs
    a large model: the reviewer only has to answer one word, and spending the
    agent's budget on it is the wrong end of the trade.
    """

    enabled: bool = False
    provider: str = ""
    model: str = ""


@dataclass(frozen=True)
class VisionSettings:
    """Vision side-call for ``describe_image``, overridable via ``vision`` block.

    Off by default: enabling it spends one extra model call per image, and a
    vision-capable main model should look at the picture itself instead. Point
    ``provider``/``model`` at a vision model when the main route has none; an
    empty value falls back to ``build_llm``'s default provider/model choice.
    """

    enabled: bool = False
    provider: str = ""
    model: str = ""


@dataclass(frozen=True)
class GoalSettings:
    """Goal loop tuning, overridable via config.json ``goals`` block.

    The judge only has to return one verdict, and spending the agent's own
    model budget on that is the wrong end of the trade: point the reviewer at
    something smaller the same way ``approval_review`` does. An empty
    ``judge_provider``/``judge_model`` falls back to the session's own route,
    and a ``max_token_budget`` of 0 leaves the budget unlimited.
    """

    judge_provider: str = ""
    judge_model: str = ""
    max_token_budget: int = 0
    blocker_recheck_seconds: tuple[float, ...] = (120.0, 300.0, 600.0)
    wait_poll_seconds: float = 5.0
    wait_max_seconds: float = 1800.0


@dataclass(frozen=True)
class LoopSettings:
    """Loop tuning, overridable via config.json ``loops`` block.

    ``max_ticks`` and ``max_lifetime_days`` of 0 mean unlimited on that axis;
    every other field must be positive (enforced by the parser for the
    fields a loop depends on to make progress).
    """

    min_interval_seconds: int = 30
    max_ticks: int = 100
    max_lifetime_days: int = 30
    self_paced_floor_seconds: int = 60
    self_paced_ceiling_seconds: int = 900


@dataclass(frozen=True)
class CodeModeSettings:
    """Code Mode execution, overridable via config.json ``code_mode`` block.

    Off by default. Enabling it still requires the ``nova[codemode]``
    runtime; without it the tool stays unregistered.
    """

    enabled: bool = False


@dataclass(frozen=True)
class BudgetSettings:
    """Daily usage ceilings, overridable via config.json ``budget`` block.

    A limit of 0 disables that axis. The token limit is hard for every
    model, priced or not; the cost limit counts unpriced usage as $0
    (fail-open on cost, fail-hard on tokens) and logs it.
    """

    daily_token_limit: int = 0
    daily_cost_usd: float = 0.0


@dataclass(frozen=True)
class ScratchpadSettings:
    """Per-session scratchpad, overridable via config.json ``scratchpad`` block.

    ``warn_bytes`` is a soft warning only, not a hard cap: a cap would stop
    file tools but shell writes would sail past it, so it would mislead rather
    than bound. 0 disables the warning.
    """

    enabled: bool = True
    warn_bytes: int = 1_000_000_000


@dataclass(frozen=True)
class LearningSettings:
    """Closed learning loop configuration, overridable via config.json ``learning`` block.

    Off by default except session search, which is cheap and high-value.
    Empty ``provider``/``model`` fall back to the agent's own route; point
    them at a smaller model to keep background extraction off the main budget.
    """

    enabled: bool = False
    nudge_interval_turns: int = 5
    skill_extraction_min_tool_calls: int = 4
    user_model_enabled: bool = False
    session_search_enabled: bool = True
    provider: str = ""
    model: str = ""


@dataclass(frozen=True)
class WorktreeSettings:
    """Managed git worktrees, overridable via config.json ``worktree`` block.

    ``base_dir`` is configurable only through this block (no env override):
    an empty value means ``<nova_home>/worktrees`` at use time. ``base_ref``
    is ``fresh`` (branch from the remote default branch after a best-effort
    fetch) or ``head`` (branch from the local ``HEAD``).
    """

    base_ref: str = "fresh"
    base_dir: str = ""


@dataclass(frozen=True)
class TerminalSettings:
    """Shell execution backend selection, overridable via config.json ``terminal``.

    ``backend`` is one of ``local`` (default), ``ssh``, ``docker``. Per-backend
    connection details live in the matching fields and are only consulted when
    that backend is selected.
    """

    backend: str = "local"
    ssh_host: str = ""
    ssh_user: str = ""
    ssh_port: int = 22
    ssh_key: str = ""
    docker_image: str = ""
    docker_container: str = ""
    docker_workdir: str = "/workspace"


@dataclass(frozen=True)
class OrchestrationProfiles:
    active: str = ""
    profiles: dict[str, dict[str, str]] = field(default_factory=dict)
    extends: dict[str, str] = field(default_factory=dict)


#: Seconds a script hook may run before it is abandoned. The call proceeds
#: without it: one slow script must not stall a turn.
DEFAULT_HOOK_TIMEOUT = 30.0

#: Lifecycle events a script hook may subscribe to. Tool calls use
#: PreToolUse/PostToolUse; anything else is ignored with a warning.
HOOK_EVENTS = ("PreToolUse", "PostToolUse", "Stop", "SessionStart")


@dataclass(frozen=True)
class HookCommand:
    """One script hook: a command line plus its own timeout."""

    command: str
    timeout: float = DEFAULT_HOOK_TIMEOUT


@dataclass(frozen=True)
class HooksSettings:
    """Script hooks, overridable via config.json ``hooks`` block.

    Off by default. A hook is an arbitrary command Nova executes, so merely
    enabling the block trusts every command named in it; that trust must be
    explicit rather than something a pasted config turns on by accident.
    """

    enabled: bool = False
    events: dict[str, tuple[HookCommand, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class CompactionSettings:
    """Context compaction thresholds, overridable via config.json ``compaction`` block.

    Empty ``provider``/``model`` summarise with the agent's own route; point
    them at a smaller model when the agent runs a large one.
    """

    provider: str = ""
    model: str = ""
    output_reserve_tokens: int = 16000  # room kept for the current reply
    summary_reserve_tokens: int = 8000  # room kept for the summarisation request itself
    snip_max_chars: int = 2000  # Layer 1: trim tool results longer than this
    snip_tool_output_token_budget: int = (
        50000  # Layer 1: recent tool output kept verbatim
    )
    snip_preserve_last_n_messages: int = 12  # Layer 1: keep last N messages unchanged
    # Layer 2: absolute budget for the recent portion, in estimated message
    # tokens. Character estimates, not provider-billed tokens: the character
    # heuristic runs about 1 token per CJK character and 1 per 4 Latin ones, so
    # the same number retains less content in Chinese than in English. It is
    # finally capped at half the window, so a budget larger than the window
    # cannot put the split point out of reach.
    summary_keep_tokens: int = 20000
    max_consecutive_failures: int = 3  # stop auto-compacting after this many failures
    default_context_window: int = 128000  # assumed window when a model is unknown

    def to_compaction_config(self) -> CompactionConfig:
        """Translate Nova compaction tuning into a novakit CompactionConfig.

        ``default_context_window`` is intentionally not mapped: it feeds
        Nova's tokenizer fallback (see :mod:`nova.llm.tokenizer`), while
        novakit resolves unknown models through its own tables.

        Returns:
            The equivalent novakit compaction configuration.
        """
        from novakit.compaction.config import CompactionConfig

        return CompactionConfig(
            output_reserve_tokens=self.output_reserve_tokens,
            summary_reserve_tokens=self.summary_reserve_tokens,
            snip_max_chars=self.snip_max_chars,
            snip_tool_output_token_budget=self.snip_tool_output_token_budget,
            snip_preserve_last_n_messages=self.snip_preserve_last_n_messages,
            summary_keep_tokens=self.summary_keep_tokens,
            max_consecutive_failures=self.max_consecutive_failures,
        )


def _default_model_for_provider_type(provider_type: str) -> str:
    if provider_type == "ollama":
        return "gemma4:26b"
    if provider_type == "anthropic":
        return "claude-sonnet-4-5"
    return ""


def _resolve_openai_api_key() -> str:
    return (
        os.getenv("NOVA_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    ).strip()


def _resolve_ollama_base_url() -> str:
    return (
        os.getenv(
            "NOVA_OLLAMA_BASE_URL",
            os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        ).strip()
        or "http://localhost:11434"
    )


def _resolve_openai_base_url() -> str:
    return (
        os.getenv("NOVA_OPENAI_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip()


def _build_default_config_payload() -> dict[str, Any]:
    return {
        "providers": {},
        "code_mode": {"enabled": False},
        "orchestration_profiles": {"active": "", "extends": {}, "profiles": {}},
        "server": {
            "host": "127.0.0.1",
            "port": DEFAULT_SERVER_PORT,
            "log_level": "INFO",
        },
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write *payload* atomically, keeping the file private.

    A plain write is visible to a concurrent reader half-finished, and the server
    now re-reads this file whenever its mtime changes: a truncated read would
    raise and (worse) look like a broken config. Writing beside the target and
    renaming makes the swap atomic on the same filesystem.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    try:
        # The config file holds provider API keys and the LAN auth password.
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    os.replace(temporary, path)


def _ensure_config_file(home: Path, *, ensure: bool = True) -> Path:
    config_path = home / "config.json"
    if ensure and not config_path.exists():
        _write_json(config_path, _build_default_config_payload())
    return config_path


#: Agent personas Nova ships, as ``(agent key, file name)``. The persona is
#: written to ``<home>/agents/<key>/`` and read from there at runtime.
BUILTIN_AGENT_PERSONAS: tuple[tuple[str, str], ...] = (("plan", "IDENTITY.md"),)


def _bundled_persona(key: str, filename: str) -> str | None:
    """The persona Nova ships with, or None when the package does not carry it.

    ``Path(__file__).parent`` is the house way to reach package data (see
    ``nova.registry.presets``): it resolves in a checkout, in an installed
    wheel, and inside the frozen desktop bundle, where ``__file__`` points into
    the bundle.
    """
    source = Path(__file__).parent / "agents" / key / filename
    try:
        return source.read_text(encoding="utf-8")
    except OSError:
        return None


def _ensure_builtin_agent_personas(home: Path) -> None:
    """Write the bundled agent personas into ``<home>/agents/<key>/``.

    A persona the user edited is theirs: an existing file is never replaced, and
    a newer Nova must not quietly take it back.
    """
    for key, filename in BUILTIN_AGENT_PERSONAS:
        target = home / "agents" / key / filename
        if target.exists():
            continue
        text = _bundled_persona(key, filename)
        if text is None:
            logging.getLogger(__name__).warning(
                "bundled agent persona is missing: %s/%s", key, filename
            )
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _load_config_payload(config_path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid Nova config JSON at {config_path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(
            f"Invalid Nova config at {config_path}: top-level JSON value must be an object"
        )
    return payload


_ENV_REFERENCE = re.compile(r"^\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")


def resolve_secret(value: object) -> str:
    """Resolve one config value, allowing a secret to stay out of the file.

    ``{"api_key": "{env:OPENAI_API_KEY}"}`` reads the variable at load time, so
    a config that is read, copied, or committed never carries the key itself. A
    variable that is unset resolves to an empty string, which the provider then
    treats as "no key" instead of sending the literal template.

    Args:
        value: The configured value; anything that is not a ``{env:NAME}``
            template is returned unchanged.

    Returns:
        The resolved string, or ``""`` when the named variable is unset.
    """
    text = str(value or "")
    match = _ENV_REFERENCE.match(text.strip())
    if match is None:
        return text
    return os.getenv(match.group(1), "").strip()


CREDENTIALS_NAME = "credentials.json"

#: The port Nova listens on when the config names none. High and odd on purpose:
#: every client asks for this backend, so it must not be a number other software
#: on the machine already holds, and it must be fixed so a second contender that
#: cannot bind backs off to the one that holds it.
DEFAULT_SERVER_PORT = 51789


def _load_credentials(home: Path) -> dict[str, str]:
    """Read provider API keys kept outside the config file.

    Keys live here so a provider can be "connected" without the config gaining
    an entry: the value belongs to the machine, not to the file people read,
    diff, and commit.
    """
    try:
        payload = json.loads((home / CREDENTIALS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = payload.get("providers") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(provider): str(entry.get("api_key", "")).strip()
        for provider, entry in raw.items()
        if isinstance(entry, dict) and str(entry.get("api_key", "")).strip()
    }


def _write_credentials(home: Path, providers: dict[str, str]) -> None:
    """Persist provider keys, dropping providers that no longer have one."""
    payload = {
        "providers": {
            provider: {"api_key": api_key}
            for provider, api_key in providers.items()
            if api_key.strip()
        }
    }
    _write_json(home / CREDENTIALS_NAME, payload)


def _parse_provider_configs(
    raw_providers: object,
    credentials: dict[str, str] | None = None,
    home: Path | None = None,
) -> dict[str, ProviderConfig]:
    if raw_providers is None:
        raw_providers = {}
    if not isinstance(raw_providers, dict):
        raise ValueError("Invalid Nova config: 'providers' must be an object")

    providers: dict[str, ProviderConfig] = {}
    for key, raw in raw_providers.items():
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


# Keys that describe the model to Nova rather than to the provider. They are
# stripped before a model's entry is flattened into the request body, so a
# declaration like reasoning_effort_levels cannot leak out as a literal field
# the provider would reject. `reasoning_effort` is deliberately NOT here: a
# hand-written value must reach the body, where it outranks the per-turn choice.
_INTERNAL_MODEL_KEYS = {
    "name",
    "reasoning_field",
    "limit",
    "context_window",
    "extra_body",
    "reasoning_effort_levels",
    # The configured default level, not a request field. The spelling differs per
    # provider - flat `reasoning_effort` on Chat Completions, nested
    # `reasoning.effort` on the Responses API - so letting this ride the generic
    # passthrough sent an unknown parameter that the provider rejected with a
    # 400. It is applied by `apply_effort` instead, which knows the spelling.
    "reasoning_effort",
    # A model's own route: which adapter to build, and where to point it. Both
    # are Nova's, not the provider's, so neither may ride the passthrough into
    # the request body.
    "type",
    "base_url",
}


def _deep_merge(target: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    for key, value in source.items():
        if key in target and isinstance(target[key], dict) and isinstance(value, dict):
            target[key] = _deep_merge(dict(target[key]), value)
        else:
            target[key] = value
    return target


def _resolve_transcription_api_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _parse_transcription_config(raw: object) -> TranscriptionSettings:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'transcription' must be an object")
    api_key = str(raw.get("api_key", "")).strip()
    if not api_key:
        api_key = _resolve_transcription_api_key()
    return TranscriptionSettings(
        provider=str(raw.get("provider", "groq")).strip() or "groq",
        api_key=api_key,
        base_url=str(raw.get("base_url", "https://api.groq.com/openai/v1")).strip()
        or "https://api.groq.com/openai/v1",
        model=str(raw.get("model", "whisper-large-v3-turbo")).strip()
        or "whisper-large-v3-turbo",
        language=str(raw.get("language", "zh")).strip() or "zh",
    )


def _parse_tts_config(raw: object) -> TTSSettings:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'tts' must be an object")
    provider = str(raw.get("provider", "edge")).strip().lower() or "edge"
    try:
        speed = float(raw.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    if speed <= 0:
        speed = 1.0
    api_key = str(raw.get("api_key", "")).strip()
    base_url = str(raw.get("base_url", "")).strip()
    return TTSSettings(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=str(raw.get("model", "tts-1")).strip() or "tts-1",
        voice=str(raw.get("voice", "alloy")).strip() or "alloy",
        language=str(raw.get("language", "en")).strip() or "en",
        speed=speed,
    )


def _parse_web_search_config(raw: object) -> WebSearchSettings:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'web_search' must be an object")
    provider = str(raw.get("provider", "auto")).strip().lower() or "auto"
    if provider not in WEB_SEARCH_PROVIDERS:
        allowed = ", ".join(WEB_SEARCH_PROVIDERS)
        raise ValueError(
            f"Invalid Nova config: 'web_search.provider' must be one of {allowed}"
        )
    return WebSearchSettings(
        provider=provider,
        exa_api_key=str(raw.get("exa_api_key", "")).strip()
        or os.getenv("NOVA_EXA_API_KEY", "").strip()
        or os.getenv("EXA_API_KEY", "").strip(),
        parallel_api_key=str(raw.get("parallel_api_key", "")).strip()
        or os.getenv("NOVA_PARALLEL_API_KEY", "").strip()
        or os.getenv("PARALLEL_API_KEY", "").strip(),
        keenable_api_key=str(raw.get("keenable_api_key", "")).strip()
        or os.getenv("NOVA_KEENABLE_API_KEY", "").strip()
        or os.getenv("KEENABLE_API_KEY", "").strip(),
    )


def _parse_approval_review_config(raw: object) -> ApprovalReviewSettings:
    if raw is None:
        return ApprovalReviewSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'approval_review' must be an object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(
            "Invalid Nova config: 'approval_review.enabled' must be a boolean"
        )
    return ApprovalReviewSettings(
        enabled=enabled,
        provider=str(raw.get("provider", "")).strip(),
        model=str(raw.get("model", "")).strip(),
    )


def _parse_vision_config(raw: object) -> VisionSettings:
    if raw is None:
        return VisionSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'vision' must be an object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid Nova config: 'vision.enabled' must be a boolean")
    provider = raw.get("provider", "")
    model = raw.get("model", "")
    if not isinstance(provider, str):
        raise ValueError("Invalid Nova config: 'vision.provider' must be a string")
    if not isinstance(model, str):
        raise ValueError("Invalid Nova config: 'vision.model' must be a string")
    return VisionSettings(
        enabled=enabled,
        provider=provider.strip(),
        model=model.strip(),
    )


def _parse_goals_config(raw: object) -> GoalSettings:
    if raw is None:
        return GoalSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'goals' must be an object")
    judge_provider = raw.get("judge_provider", "")
    judge_model = raw.get("judge_model", "")
    if not isinstance(judge_provider, str):
        raise ValueError("Invalid Nova config: 'goals.judge_provider' must be a string")
    if not isinstance(judge_model, str):
        raise ValueError("Invalid Nova config: 'goals.judge_model' must be a string")
    max_token_budget = raw.get("max_token_budget", 0)
    if (
        isinstance(max_token_budget, bool)
        or not isinstance(max_token_budget, int)
        or max_token_budget < 0
    ):
        raise ValueError(
            "Invalid Nova config: 'goals.max_token_budget' must be a "
            "non-negative integer"
        )
    blocker_recheck_seconds: tuple[float, ...] = (120.0, 300.0, 600.0)
    if "blocker_recheck_seconds" in raw:
        delays = raw["blocker_recheck_seconds"]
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
    timing: dict[str, float] = {}
    for name, default in (("wait_poll_seconds", 5.0), ("wait_max_seconds", 1800.0)):
        value = raw.get(name, default)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not 0 < float(value) < float("inf")
        ):
            raise ValueError(
                f"Invalid Nova config: 'goals.{name}' must be a positive number"
            )
        timing[name] = float(value)
    return GoalSettings(
        judge_provider=judge_provider.strip(),
        judge_model=judge_model.strip(),
        max_token_budget=max_token_budget,
        blocker_recheck_seconds=blocker_recheck_seconds,
        wait_poll_seconds=timing["wait_poll_seconds"],
        wait_max_seconds=timing["wait_max_seconds"],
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
    if raw is None:
        return LoopSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'loops' must be an object")
    defaults = LoopSettings()
    values: dict[str, int] = {}
    for name in (
        "min_interval_seconds",
        "max_ticks",
        "max_lifetime_days",
        "self_paced_floor_seconds",
        "self_paced_ceiling_seconds",
    ):
        value = raw.get(name, getattr(defaults, name))
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(
                f"Invalid Nova config: 'loops.{name}' must be a non-negative integer"
            )
        values[name] = value
    if values["self_paced_floor_seconds"] < 1:
        raise ValueError(
            "Invalid Nova config: 'loops.self_paced_floor_seconds' must be "
            "a non-negative integer"
        )
    return LoopSettings(**values)


def _parse_code_mode_config(raw: object) -> CodeModeSettings:
    if raw is None:
        return CodeModeSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'code_mode' must be an object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid Nova config: 'code_mode.enabled' must be a boolean")
    return CodeModeSettings(enabled=enabled)


def _parse_learning_config(raw: object) -> LearningSettings:
    if raw is None:
        return LearningSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'learning' must be an object")
    nudge = raw.get("nudge_interval_turns", 5)
    min_tools = raw.get("skill_extraction_min_tool_calls", 4)
    nudge_val = int(nudge) if nudge is not None and isinstance(nudge, (int, str)) else 5
    min_tools_val = (
        int(min_tools)
        if min_tools is not None and isinstance(min_tools, (int, str))
        else 4
    )
    return LearningSettings(
        enabled=bool(raw.get("enabled", False)),
        nudge_interval_turns=nudge_val,
        skill_extraction_min_tool_calls=min_tools_val,
        user_model_enabled=bool(raw.get("user_model_enabled", False)),
        session_search_enabled=bool(raw.get("session_search_enabled", True)),
        provider=str(raw.get("provider", "")).strip(),
        model=str(raw.get("model", "")).strip(),
    )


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
    if raw is None:
        return ScratchpadSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'scratchpad' must be an object")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid Nova config: 'scratchpad.enabled' must be a boolean")
    warn_bytes = raw.get("warn_bytes", ScratchpadSettings.warn_bytes)
    if (
        isinstance(warn_bytes, bool)
        or not isinstance(warn_bytes, int)
        or warn_bytes < 0
    ):
        raise ValueError(
            "Invalid Nova config: 'scratchpad.warn_bytes' must be a "
            "non-negative integer"
        )
    return ScratchpadSettings(enabled=enabled, warn_bytes=warn_bytes)


def _parse_worktree_config(raw: object) -> WorktreeSettings:
    if raw is None:
        return WorktreeSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'worktree' must be an object")
    base_ref = str(raw.get("base_ref", "fresh")).strip() or "fresh"
    if base_ref not in ("fresh", "head"):
        raise ValueError(
            "Invalid Nova config: 'worktree.base_ref' must be 'fresh' or 'head'"
        )
    return WorktreeSettings(
        base_ref=base_ref,
        base_dir=str(raw.get("base_dir", "")).strip(),
    )


def _parse_terminal_config(raw: object) -> TerminalSettings:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'terminal' must be an object")
    port_raw = raw.get("ssh_port", 22)
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        port = 22
    return TerminalSettings(
        backend=str(raw.get("backend", "local")).strip() or "local",
        ssh_host=str(raw.get("ssh_host", "")).strip(),
        ssh_user=str(raw.get("ssh_user", "")).strip(),
        ssh_port=port,
        ssh_key=str(raw.get("ssh_key", "")).strip(),
        docker_image=str(raw.get("docker_image", "")).strip(),
        docker_container=str(raw.get("docker_container", "")).strip(),
        docker_workdir=str(raw.get("docker_workdir", "/workspace")).strip()
        or "/workspace",
    )


def _parse_compaction_config(raw: object) -> CompactionSettings:
    if raw is None:
        return CompactionSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'compaction' must be an object")
    default_window = int(raw.get("default_context_window", 128000))
    return CompactionSettings(
        provider=str(raw.get("provider", "")).strip(),
        model=str(raw.get("model", "")).strip(),
        output_reserve_tokens=int(raw.get("output_reserve_tokens", 16000)),
        summary_reserve_tokens=int(raw.get("summary_reserve_tokens", 8000)),
        snip_max_chars=int(raw.get("snip_max_chars", 2000)),
        snip_tool_output_token_budget=int(
            raw.get("snip_tool_output_token_budget", 50000)
        ),
        snip_preserve_last_n_messages=int(
            raw.get("snip_preserve_last_n_messages")
            or raw.get("snip_preserve_last_n_turns")
            or 12
        ),
        summary_keep_tokens=_parse_summary_keep_tokens(raw, default_window),
        max_consecutive_failures=int(raw.get("max_consecutive_failures", 3)),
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
    if raw is None:
        return HooksSettings()
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'hooks' must be an object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("Invalid Nova config: 'hooks.enabled' must be a boolean")
    raw_events = raw.get("events", {})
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
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Invalid Nova config: 'server' must be an object")
    host = str(raw.get("host", "127.0.0.1")).strip() or "127.0.0.1"
    port = _parse_port(raw, "port", DEFAULT_SERVER_PORT)
    log_level = str(raw.get("log_level", "INFO")).strip().upper() or "INFO"
    auth_user = str(raw.get("auth_user", "")).strip()
    raw_password = raw.get("auth_password", "")
    auth_password = raw_password if isinstance(raw_password, str) else str(raw_password)
    if bool(auth_user) != bool(auth_password):
        logging.getLogger(__name__).warning(
            "Nova config 'server' sets only one of auth_user/auth_password; "
            "LAN auth stays disabled until both are set."
        )
    return host, port, log_level, auth_user, auth_password


@dataclass(frozen=True)
class Settings:
    # Filesystem/runtime paths shared across TUI and server modes.
    home: Path
    workspace_dir: Path
    logs_dir: Path
    database_path: Path

    # Server-side network bindings.
    host: str
    port: int

    # Process-level operational defaults.
    log_level: str

    # LLM provider registry.
    providers: dict[str, ProviderConfig] = field(default_factory=dict)

    # MCP server definitions: {name: {command|url, ...}}
    mcp_servers: dict[str, dict] = field(default_factory=dict)

    # Whether an MCP tool is exposed as `mcp__<server>__<tool>` rather than under
    # the bare name the server chose. On by default because bare names are how a
    # server's `edit` collides with Nova's editor; off costs roughly 3% of the
    # tokens a server's tool definitions occupy, so it is a choice rather than a
    # correction. See `nova.mcp.naming`.
    mcp_prefix_tool_names: bool = True

    # Servers exempt from the prefix. Sanitising, the length budget and collision
    # handling still apply to these -- only the namespace is withheld, so the
    # exemption costs the safety properties that do not depend on the prefix.
    mcp_non_prefixed_servers: frozenset[str] = frozenset()

    # Context compaction thresholds.
    compaction: CompactionSettings = field(default_factory=CompactionSettings)

    # Voice-to-text (Groq Whisper by default). Empty api_key disables it.
    transcription: TranscriptionSettings = field(default_factory=TranscriptionSettings)

    # Text-to-speech. Empty/disabled unless configured (edge provider is always on).
    tts: TTSSettings = field(default_factory=TTSSettings)

    # Web search backends. Keys optional; keyless works out of the box.
    web_search: WebSearchSettings = field(default_factory=WebSearchSettings)

    # Model second opinion on flagged actions. Off unless configured.
    approval_review: ApprovalReviewSettings = field(
        default_factory=ApprovalReviewSettings
    )

    # Vision side-call behind describe_image. Off unless configured.
    vision: VisionSettings = field(default_factory=VisionSettings)

    # Goal loop tuning: judge model override and token budget ceiling.
    goals: GoalSettings = field(default_factory=GoalSettings)

    # Session loop tuning: minimum interval, tick/lifetime ceilings, pacing.
    loops: LoopSettings = field(default_factory=LoopSettings)

    # Closed learning loop. Off unless configured.
    learning: LearningSettings = field(default_factory=LearningSettings)

    # Daily usage ceilings. Unlimited unless configured.
    budget: BudgetSettings = field(default_factory=BudgetSettings)

    # Per-session scratchpad. Enabled with a soft size warning by default.
    scratchpad: ScratchpadSettings = field(default_factory=ScratchpadSettings)

    # Code Mode execution. Off unless explicitly enabled.
    code_mode: CodeModeSettings = field(default_factory=CodeModeSettings)

    # Shell execution backend (local / ssh / docker).
    terminal: TerminalSettings = field(default_factory=TerminalSettings)

    # Managed git worktrees (created under <home>/worktrees by default).
    worktree: WorktreeSettings = field(default_factory=WorktreeSettings)

    # Orchestration profiles: named agent_key -> "provider/model" batches.
    orchestration_profiles: OrchestrationProfiles = field(
        default_factory=OrchestrationProfiles
    )

    # Script hooks: user commands intercepting tool calls and lifecycle events.
    hooks: HooksSettings = field(default_factory=HooksSettings)

    # Runtime config file path.
    config_path: Path | None = None

    # Frontend static files directory (for desktop mode / self-contained build).
    frontend_dist_path: Path | None = None

    # LAN auth credentials from the config file ``server`` block.
    auth_user: str = ""
    auth_password: str = field(default="", repr=False)

    # Directories a remote client may browse; empty means the user's home.
    fs_roots: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.ensure_directories()

    @classmethod
    def load_config(cls, *, ensure: bool = True) -> Settings:
        """Read the config file, creating the default one when *ensure* is set.

        Args:
            ensure: Write the default payload when the file is missing. A reload
                passes False so a deleted config stays deleted instead of being
                silently replaced by empty providers under a running process.
        """
        home = nova_home()
        config_path = _ensure_config_file(home, ensure=ensure)
        if ensure:
            _ensure_builtin_agent_personas(home)
        config_payload = _load_config_payload(config_path)
        providers = _parse_provider_configs(
            config_payload.get("providers"), _load_credentials(home), home
        )
        raw_mcp = config_payload.get("mcp_servers")
        mcp_servers = dict(raw_mcp) if isinstance(raw_mcp, dict) else {}
        # Read strictly: a malformed value falls back to the default rather than
        # raising, because a typo in one key should not stop Nova from starting.
        prefix_raw = config_payload.get("mcp_prefix_tool_names", True)
        mcp_prefix_tool_names = prefix_raw if isinstance(prefix_raw, bool) else True
        non_prefixed_raw = config_payload.get("mcp_non_prefixed_servers")
        mcp_non_prefixed_servers = (
            frozenset(str(name) for name in non_prefixed_raw)
            if isinstance(non_prefixed_raw, list)
            else frozenset()
        )
        approval_review = _parse_approval_review_config(
            config_payload.get("approval_review")
        )
        vision = _parse_vision_config(config_payload.get("vision"))
        goals = _parse_goals_config(config_payload.get("goals"))
        loops = _parse_loops_config(config_payload.get("loops"))
        code_mode = _parse_code_mode_config(config_payload.get("code_mode"))
        learning = _parse_learning_config(config_payload.get("learning"))
        budget = _parse_budget_config(config_payload.get("budget"))
        scratchpad = _parse_scratchpad_config(config_payload.get("scratchpad"))
        terminal = _parse_terminal_config(config_payload.get("terminal"))
        worktree = _parse_worktree_config(config_payload.get("worktree"))
        compaction = _parse_compaction_config(config_payload.get("compaction"))
        # Support both the legacy flat layout (``transcription`` = STT,
        # top-level ``tts``) and the new nested layout where both live under
        # ``transcription`` as ``stt`` / ``tts``.
        _raw_trans = config_payload.get("transcription")
        if isinstance(_raw_trans, dict) and (
            "stt" in _raw_trans or "tts" in _raw_trans
        ):
            _stt_raw = _raw_trans.get("stt")
            _tts_raw = _raw_trans.get("tts")
        else:
            _stt_raw = _raw_trans
            _tts_raw = config_payload.get("tts")
        transcription = _parse_transcription_config(_stt_raw)
        tts = _parse_tts_config(_tts_raw)
        web_search = _parse_web_search_config(config_payload.get("web_search"))
        host, port, log_level, auth_user, auth_password = _parse_server_config(
            config_payload.get("server")
        )
        fs_roots = _parse_fs_roots(config_payload.get("server"))
        orchestration_profiles = _parse_orchestration_profiles(
            config_payload.get("orchestration_profiles")
        )
        hooks = _parse_hooks_config(config_payload.get("hooks"))
        raw_frontend_dist = os.getenv("NOVA_FRONTEND_DIST", "").strip()
        frontend_dist_path = Path(raw_frontend_dist) if raw_frontend_dist else None
        return cls(
            home=home,
            host=host,
            port=port,
            log_level=log_level,
            workspace_dir=home / "workspace",
            logs_dir=home / "logs",
            database_path=home / "nova.db",
            config_path=config_path,
            frontend_dist_path=frontend_dist_path,
            providers=providers,
            mcp_servers=mcp_servers,
            mcp_prefix_tool_names=mcp_prefix_tool_names,
            mcp_non_prefixed_servers=mcp_non_prefixed_servers,
            compaction=compaction,
            transcription=transcription,
            tts=tts,
            web_search=web_search,
            approval_review=approval_review,
            vision=vision,
            goals=goals,
            loops=loops,
            code_mode=code_mode,
            learning=learning,
            budget=budget,
            scratchpad=scratchpad,
            terminal=terminal,
            worktree=worktree,
            auth_user=auth_user,
            auth_password=auth_password,
            fs_roots=fs_roots,
            orchestration_profiles=orchestration_profiles,
            hooks=hooks,
        )

    def ensure_directories(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        if self.config_path is not None:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def skills_dir(self) -> Path:
        return self.home / "skills"

    @property
    def paths(self) -> RuntimePaths:
        return RuntimePaths(
            home=self.home,
            workspace_dir=self.workspace_dir,
            logs_dir=self.logs_dir,
            database_path=self.database_path,
            skills_dir=self.skills_dir,
        )

    @property
    def server(self) -> ServerSettings:
        return ServerSettings(
            host=self.host,
            port=self.port,
        )

    @property
    def provider_names(self) -> list[str]:
        return list(self.providers.keys())

    def get_agent_workspace(self, agent_key: str) -> Path:
        """Return the default workspace directory for a given agent key.

        If the agent has a custom workspace_dir it is used; otherwise
        defaults to ~/.nova/agents/<agent_key>/.
        """
        return self.home / "agents" / agent_key

    def get_provider_config(self, provider_name: str) -> ProviderConfig:
        providers = self.providers or {}
        provider_config = providers.get(provider_name)
        if provider_config is None:
            raise ValueError(f"Unsupported provider: {provider_name}")
        return provider_config

    def get_provider_option(
        self, provider_name: str, key: str, default: object = None
    ) -> object:
        provider_config = self.get_provider_config(provider_name)
        return provider_config.options.get(key, default)

    def get_provider_api_key(self, provider_name: str) -> str:
        api_key = str(self.get_provider_option(provider_name, "api_key", "")).strip()
        return api_key

    def get_request_options(
        self, model_name: str, provider_name: str
    ) -> dict[str, Any]:
        # extra_body contents are flattened into the request body (OpenAI SDK semantics)
        # rather than sent as a literal "extra_body" field, so vLLM/inferx accepts them;
        # nested dicts are deep-merged so provider and model layer keys compose instead of clobbering.
        provider_config = self.get_provider_config(provider_name)
        model_entry = provider_config.models.get(model_name)
        if not isinstance(model_entry, dict):
            model_entry = {}
        result: dict[str, Any] = {}
        provider_extra = provider_config.options.get("extra_body")
        if isinstance(provider_extra, dict):
            _deep_merge(result, provider_extra)
        passthrough = {
            k: v for k, v in model_entry.items() if k not in _INTERNAL_MODEL_KEYS
        }
        if passthrough:
            _deep_merge(result, passthrough)
        model_extra = model_entry.get("extra_body")
        if isinstance(model_extra, dict):
            _deep_merge(result, model_extra)
        return result

    def get_default_reasoning_effort(
        self, model_name: str, provider_name: str
    ) -> str | None:
        """The level config.json sets as this model's default, if any.

        Read from the model entry rather than from the request options, because
        ``reasoning_effort`` is an internal key: it must reach the body through
        the provider's own spelling, not through the passthrough.
        """
        provider_config = self.get_provider_config(provider_name)
        model_entry = provider_config.models.get(model_name)
        if not isinstance(model_entry, dict):
            return None
        value = model_entry.get("reasoning_effort")
        return value if isinstance(value, str) and value.strip() else None

    def get_model_config(self, model_key: str, provider_name: str) -> dict[str, Any]:
        provider_config = self.get_provider_config(provider_name)
        model_entry = provider_config.models.get(model_key)
        if isinstance(model_entry, dict):
            return model_entry
        return {}

    def resolve_model_name(
        self, model_key: str, provider_name: str | None = None
    ) -> str:
        return resolve_model_name(model_key, self.providers, provider_name)


def resolve_model_name(
    model_key: str, providers: dict[str, Any], provider_name: str | None = None
) -> str:
    resolved_provider = provider_name or (next(iter(providers)) if providers else "")
    provider_config = providers.get(resolved_provider)
    if provider_config:
        model_entry = provider_config.models.get(model_key)
        if isinstance(model_entry, dict):
            configured_name = (model_entry.get("name") or "").strip()
        else:
            configured_name = str(getattr(model_entry, "name", "") or "").strip()
        if configured_name:
            return configured_name
    return model_key


def get_provider_name(providers: dict[str, Any], provider_key: str) -> str:
    provider_config = providers.get(provider_key)
    if provider_config:
        return getattr(provider_config, "name", "") or ""
    return ""


_settings_cache: Settings | None = None


def get_settings() -> Settings:
    """Process-wide settings, read from ``config.json`` on first use."""
    global _settings_cache
    if _settings_cache is None:
        _settings_cache = Settings.load_config()
    return _settings_cache


def _clear_settings_cache() -> None:
    global _settings_cache
    _settings_cache = None


# Fixtures and tests clear the cache between cases. The cache is explicit rather
# than ``lru_cache`` because a failed reload must leave the previous settings in
# place, which a decorator cannot express.
get_settings.cache_clear = _clear_settings_cache  # type: ignore[attr-defined]


def reload_settings(*, ensure: bool = True) -> Settings:
    """Re-read ``config.json``, keeping the last good settings when it fails.

    Args:
        ensure: Create the default file when it is missing. The server's
            mtime-driven reload passes False, because a process that already has
            providers loaded must not silently fall back to the empty defaults
            when someone moves the file away. Test fixtures and CLI entry points
            keep the default, which is what makes a fresh ``NOVA_HOME`` usable.

    Returns:
        The freshly read settings, which also become the process-wide value.

    Raises:
        FileNotFoundError: The file is absent and *ensure* is False; the previous
            settings stay in place.
        ValueError: The file is not valid JSON; the previous settings stay.
    """
    global _settings_cache
    refreshed = Settings.load_config(ensure=ensure)
    _settings_cache = refreshed
    return refreshed


def configure_logging(settings: Settings, console: bool = False) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(getattr(logging, settings.log_level, logging.DEBUG))

    formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
    )

    file_handler = TimedRotatingFileHandler(
        settings.paths.logs_dir / "nova.log",
        when="midnight",
        interval=1,
        backupCount=30,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(
            logging.Formatter("%(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(console_handler)
