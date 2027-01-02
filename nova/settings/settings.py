"""The ``Settings`` model: load_config, directory setup, and lookups."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nova.settings.models import (
    ApprovalReviewSettings,
    BudgetSettings,
    CodeModeSettings,
    CompactionSettings,
    GoalSettings,
    HooksSettings,
    LearningSettings,
    LoopSettings,
    OrchestrationProfiles,
    ProviderConfig,
    RuntimePaths,
    ScratchpadSettings,
    ServerSettings,
    TerminalSettings,
    TranscriptionSettings,
    TTSSettings,
    VisionSettings,
    WebSearchSettings,
    WorktreeSettings,
)
from nova.settings.parsers import (
    _parse_approval_review_config,
    _parse_budget_config,
    _parse_code_mode_config,
    _parse_compaction_config,
    _parse_fs_roots,
    _parse_goals_config,
    _parse_hooks_config,
    _parse_learning_config,
    _parse_loops_config,
    _parse_mcp_trust_project_servers,
    _parse_orchestration_profiles,
    _parse_provider_configs,
    _parse_scratchpad_config,
    _parse_server_config,
    _parse_terminal_config,
    _parse_vision_config,
    _parse_voice_sections,
    _parse_web_search_config,
    _parse_worktree_config,
)
from nova.settings.storage import (
    _ensure_config_file,
    _load_config_payload,
    _load_credentials,
    nova_home,
)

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

    # Whether the project layer (<workspace>/.mcp.json) may contribute MCP
    # servers. Off by default: that file arrives with a cloned repository, so
    # loading it is trusting whoever authored the checkout. See
    # `nova.mcp.scopes`.
    mcp_trust_project_servers: bool = False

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
        mcp_trust_project_servers = _parse_mcp_trust_project_servers(
            config_payload.get("mcp_trust_project_servers")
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
        transcription, tts = _parse_voice_sections(config_payload)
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
            mcp_trust_project_servers=mcp_trust_project_servers,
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

    def get_agent_workspace(
        self, agent_key: str, workspace_dir: str | Path | None = None
    ) -> Path:
        """Return the identity directory for *agent_key* from the catalog.

        Args:
            agent_key: Key to resolve.
            workspace_dir: Optional workspace for project-scope discovery.

        Returns:
            The definition's workspace/identity dir, or the user-scope
            default when the key is unknown.
        """
        from nova.agent.catalog import get_agent_definition

        definition = get_agent_definition(agent_key, workspace_dir)
        if definition is not None:
            if definition.workspace_dir:
                return Path(definition.workspace_dir).expanduser().resolve()
            if definition.identity_dir is not None:
                return definition.identity_dir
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
