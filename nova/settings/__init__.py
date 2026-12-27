"""Application settings: data models, parsing, runtime cache, and config IO.

This package replaces the former single-module ``nova/settings.py``. Every
public name -- and the private helpers that tests and sibling modules still
import -- is re-exported here, so ``from nova.settings import ...`` keeps
working unchanged.
"""

from __future__ import annotations

from nova.logging_setup import configure_logging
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
    LLMSettings,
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
    _MIN_SUMMARY_KEEP_TOKENS as _MIN_SUMMARY_KEEP_TOKENS,
)
from nova.settings.parsers import (
    _parse_approval_review_config as _parse_approval_review_config,
)
from nova.settings.parsers import (
    _parse_budget_config as _parse_budget_config,
)
from nova.settings.parsers import (
    _parse_code_mode_config as _parse_code_mode_config,
)
from nova.settings.parsers import (
    _parse_compaction_config as _parse_compaction_config,
)
from nova.settings.parsers import (
    _parse_fs_roots as _parse_fs_roots,
)
from nova.settings.parsers import (
    _parse_goals_config as _parse_goals_config,
)
from nova.settings.parsers import (
    _parse_hooks_config as _parse_hooks_config,
)
from nova.settings.parsers import (
    _parse_learning_config as _parse_learning_config,
)
from nova.settings.parsers import (
    _parse_loops_config as _parse_loops_config,
)
from nova.settings.parsers import (
    _parse_mcp_trust_project_servers as _parse_mcp_trust_project_servers,
)
from nova.settings.parsers import (
    _parse_orchestration_profiles as _parse_orchestration_profiles,
)
from nova.settings.parsers import (
    _parse_port as _parse_port,
)
from nova.settings.parsers import (
    _parse_provider_configs as _parse_provider_configs,
)
from nova.settings.parsers import (
    _parse_scratchpad_config as _parse_scratchpad_config,
)
from nova.settings.parsers import (
    _parse_server_config as _parse_server_config,
)
from nova.settings.parsers import (
    _parse_summary_keep_tokens as _parse_summary_keep_tokens,
)
from nova.settings.parsers import (
    _parse_terminal_config as _parse_terminal_config,
)
from nova.settings.parsers import (
    _parse_transcription_config as _parse_transcription_config,
)
from nova.settings.parsers import (
    _parse_tts_config as _parse_tts_config,
)
from nova.settings.parsers import (
    _parse_vision_config as _parse_vision_config,
)
from nova.settings.parsers import (
    _parse_voice_sections as _parse_voice_sections,
)
from nova.settings.parsers import (
    _parse_web_search_config as _parse_web_search_config,
)
from nova.settings.parsers import (
    _parse_worktree_config as _parse_worktree_config,
)
from nova.settings.parsers import (
    _resolve_transcription_api_key as _resolve_transcription_api_key,
)
from nova.settings.runtime import (
    _clear_settings_cache as _clear_settings_cache,
)
from nova.settings.runtime import (
    get_settings,
    reload_settings,
)
from nova.settings.settings import (
    _INTERNAL_MODEL_KEYS as _INTERNAL_MODEL_KEYS,
)
from nova.settings.settings import (
    Settings,
    get_provider_name,
    resolve_model_name,
)
from nova.settings.settings import (
    _deep_merge as _deep_merge,
)
from nova.settings.storage import (
    _ENV_REFERENCE as _ENV_REFERENCE,
)
from nova.settings.storage import (
    CREDENTIALS_NAME,
    DEFAULT_SERVER_PORT,
    nova_home,
    resolve_secret,
)
from nova.settings.storage import (
    _build_default_config_payload as _build_default_config_payload,
)
from nova.settings.storage import (
    _default_model_for_provider_type as _default_model_for_provider_type,
)
from nova.settings.storage import (
    _ensure_config_file as _ensure_config_file,
)
from nova.settings.storage import (
    _load_config_payload as _load_config_payload,
)
from nova.settings.storage import (
    _load_credentials as _load_credentials,
)
from nova.settings.storage import (
    _resolve_ollama_base_url as _resolve_ollama_base_url,
)
from nova.settings.storage import (
    _resolve_openai_api_key as _resolve_openai_api_key,
)
from nova.settings.storage import (
    _resolve_openai_base_url as _resolve_openai_base_url,
)
from nova.settings.storage import (
    _write_credentials as _write_credentials,
)
from nova.settings.storage import (
    _write_json as _write_json,
)

__all__ = [
    "CREDENTIALS_NAME",
    "DEFAULT_HOOK_TIMEOUT",
    "DEFAULT_SERVER_PORT",
    "HOOK_EVENTS",
    "WEB_SEARCH_PROVIDERS",
    "ApprovalReviewSettings",
    "BudgetSettings",
    "CodeModeSettings",
    "CompactionSettings",
    "GoalSettings",
    "HookCommand",
    "HooksSettings",
    "LLMSettings",
    "LearningSettings",
    "LoopSettings",
    "OrchestrationProfiles",
    "ProviderConfig",
    "RuntimePaths",
    "ScratchpadSettings",
    "ServerSettings",
    "Settings",
    "TTSSettings",
    "TerminalSettings",
    "TranscriptionSettings",
    "VisionSettings",
    "WebSearchSettings",
    "WorktreeSettings",
    "configure_logging",
    "get_provider_name",
    "get_settings",
    "nova_home",
    "reload_settings",
    "resolve_model_name",
    "resolve_secret",
]
