"""Settings data models: plain dataclasses for each config.json block.

No file IO and no parsing live here; see ``nova.settings.parsers`` and
``nova.settings.storage``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from novakit.compaction.config import CompactionConfig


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
