"""Composition root for one Agent instance.

Filesystem setup, skill scanning and process-global lookups live here rather
than in ``Agent.__init__``. The runtime object only wires already-prepared
objects, which keeps construction cheap and makes the dependency graph explicit.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from novakit.agent.config import AgentConfig
from novakit.agent.tool_guardrails import ToolGuardrails
from novakit.events import EventBus
from novakit.session.protocol import SessionProtocol
from novakit.tools.registry import ToolRegistry

from nova.agent.compaction import CompactionController
from nova.agent.context import AgentDependencies
from nova.agent.hierarchy import AgentHierarchy
from nova.constants import DEFAULT_AGENT_KEY
from nova.learning.loop import get_learning_loop
from nova.prompt import PromptBuilder, PromptConfig
from nova.session import get_session_manager
from nova.settings import get_settings, nova_home
from nova.skills.service import SkillService
from nova.tools.approval import get_approval_manager

if TYPE_CHECKING:
    from collections.abc import Callable

    from novakit.agent.ports import PollInbox
    from novakit.llm import LLMProvider

    from nova.agent.core import Agent
    from nova.db import DataSourceProtocol
    from nova.learning.loop import LearningLoop


def _build_skill_service(agent_key: str, agent_dir: Path) -> SkillService:
    from nova.plugins.manager import get_shared

    extra_dirs = get_shared().skill_dirs()
    if agent_key == DEFAULT_AGENT_KEY:
        return SkillService(skills_dir=nova_home() / "skills", extra_dirs=extra_dirs)
    return SkillService(
        skills_dir=agent_dir / "skills",
        fallback_dir=nova_home() / "skills",
        extra_dirs=extra_dirs,
    )


log = logging.getLogger(__name__)


def resolve_aux_route(
    provider: str,
    model: str,
    main_provider: str,
    main_model: str,
    main_llm: LLMProvider | None,
) -> tuple[LLMProvider | None, str]:
    """Resolve a background-call route against the agent's own.

    Empty fields fall back to the main route, a same-provider model rides
    the main provider instance (its calls already carry a ``model``), and
    only a different provider builds a new instance through the shared
    factory. A route that cannot be built logs and falls back to the main
    route rather than failing the turn it was only meant to cheapen.

    Args:
        provider: Configured provider for the background call, or empty.
        model: Configured model for the background call, or empty.
        main_provider: The agent's provider name.
        main_model: The agent's model id.
        main_llm: The agent's provider instance.

    Returns:
        ``(llm, model)`` to run the background call on; identical to the
        main route when nothing is configured.
    """
    effective_provider = provider or main_provider
    effective_model = model or main_model
    if effective_provider == main_provider:
        return main_llm, effective_model
    try:
        from nova.app.runtime import build_llm

        return build_llm(provider=effective_provider, model=effective_model), (
            effective_model
        )
    except Exception:
        log.warning(
            "auxiliary route %s/%s unavailable; using %s/%s instead",
            effective_provider,
            effective_model,
            main_provider,
            main_model,
            exc_info=True,
        )
        return main_llm, main_model


def _build_learning_loop(
    agent_key: str,
    skill_service: SkillService,
    llm: LLMProvider | None,
    model: str,
    provider: str = "",
    data_source: DataSourceProtocol | None = None,
) -> LearningLoop | None:
    settings = get_settings()
    if getattr(settings, "learning", None) is None or not settings.learning.enabled:
        return None
    aux_llm, aux_model = resolve_aux_route(
        settings.learning.provider,
        settings.learning.model,
        provider,
        model,
        llm,
    )
    return get_learning_loop(
        agent_key,
        settings=settings.learning,
        skills_dir=skill_service.skills_dir,
        db_path=str(settings.database_path),
        llm=aux_llm,
        model=aux_model,
        data_source=data_source,
    )


def build_agent_dependencies(
    config: AgentConfig | None = None,
    llm_provider: LLMProvider | None = None,
    review_llm: LLMProvider | None = None,
    review_model: str = "",
    session_manager: SessionProtocol | None = None,
    agent_key: str = DEFAULT_AGENT_KEY,
    agent_dir: Path | None = None,
    parent_agent: Agent | None = None,
    is_sub_agent: bool = False,
    allowed_tools: frozenset[str] | None = None,
    prompt_config: PromptConfig | None = None,
    data_source: DataSourceProtocol | None = None,
    on_title_updated: Callable[[str, str], None] | None = None,
    *,
    tool_registry: ToolRegistry | None = None,
    events: EventBus | None = None,
    learning_loop: LearningLoop | None = None,
    poll_inbox: PollInbox | None = None,
    workspace_dir: str | Path | None = None,
) -> AgentDependencies:
    """Prepare every dependency needed to construct an Agent.

    Args:
        config: Runtime configuration. A default is created when omitted.
        llm_provider: Provider used for completion requests.
        review_llm: Optional separate provider used by permission reviewers.
        review_model: Model used with ``review_llm``.
        session_manager: Session implementation. The process default is used
            when omitted.
        agent_key: Stable agent identity.
        agent_dir: Agent home directory. Derived from ``NOVA_HOME`` when omitted.
        parent_agent: In-memory parent used by hierarchy lookups.
        is_sub_agent: Whether this instance runs as a delegated child.
        allowed_tools: Optional allowlist applied during tool registration.
        prompt_config: Identity and prompt inputs.
        data_source: Persistent store used by hierarchy and session services.
        on_title_updated: Callback for generated session titles.
        tool_registry: Prepared registry, including a cached toolset.
        events: Prepared event bus.
        learning_loop: Optional explicit learning loop, primarily for tests.
        poll_inbox: Pending-steer hook polled by the loop between turns.
        workspace_dir: Session workspace used for catalog project-scope discovery.
    Returns:
        A complete, immutable dependency description for ``Agent``.
    """
    resolved_config = config or AgentConfig()
    if agent_dir is None:
        from nova.agent.catalog import get_agent_definition

        definition = get_agent_definition(agent_key, workspace_dir)
        if definition is not None:
            agent_dir = definition.resolved_workspace_dir or (
                nova_home() / "agents" / agent_key
            )
        else:
            agent_dir = nova_home() / "agents" / agent_key
            agent_dir.mkdir(parents=True, exist_ok=True)

    skill_service = _build_skill_service(agent_key, agent_dir)
    skill_service.scan_skills()
    hierarchy = AgentHierarchy(
        agent_key=agent_key,
        data_source=data_source,
        parent_agent=parent_agent,
        workspace_dir=workspace_dir,
    )
    resolved_prompt = prompt_config or PromptConfig.from_agent_dir(agent_dir)
    if is_sub_agent:
        resolved_prompt.orchestration = ""
    else:
        from nova.plugins.manager import get_shared

        sections = get_shared().prompt_sections()
        resolved_prompt.orchestration = "\n\n".join(sections)
    prompt_builder = PromptBuilder(
        resolved_prompt,
        agent_key=agent_key,
        is_sub_agent=is_sub_agent,
        data_source=data_source,
        child_agent_records=hierarchy.child_agent_records,
    )
    if learning_loop is None:
        learning_loop = _build_learning_loop(
            agent_key,
            skill_service,
            llm_provider,
            resolved_config.model,
            provider=resolved_config.provider,
            data_source=data_source,
        )
    # Compaction planning stays on the main route (its window decides the
    # threshold); only the summary call is rerouted, via the adapter.
    compaction_cfg = getattr(get_settings(), "compaction", None)
    compaction_llm: LLMProvider | None = None
    compaction_model = ""
    if compaction_cfg is not None and (compaction_cfg.provider or compaction_cfg.model):
        aux_llm, aux_model = resolve_aux_route(
            compaction_cfg.provider,
            compaction_cfg.model,
            resolved_config.provider,
            resolved_config.model,
            llm_provider,
        )
        if aux_model != resolved_config.model or aux_llm is not llm_provider:
            compaction_llm = aux_llm
            compaction_model = aux_model

    return AgentDependencies(
        config=resolved_config,
        agent_key=agent_key,
        agent_dir=agent_dir,
        llm=llm_provider,
        review_llm=review_llm,
        review_model=review_model,
        session=session_manager or get_session_manager(),
        data_source=data_source,
        on_title_updated=on_title_updated,
        tool_registry=tool_registry if tool_registry is not None else ToolRegistry(),
        events=events if events is not None else EventBus(),
        skill_service=skill_service,
        prompt_builder=prompt_builder,
        hierarchy=hierarchy,
        approval=get_approval_manager(),
        compaction=CompactionController(
            model=resolved_config.model,
            provider=resolved_config.provider,
        ),
        guardrails=ToolGuardrails(
            # Nova's tool set, stated explicitly: novakit 0.2 flips the
            # default read_tools to the empty set, and Nova keeps the
            # historical nine read-only tool names as its own declaration.
            read_tools=frozenset(
                {
                    "read",
                    "grep",
                    "glob",
                    "web_search",
                    "web_fetch",
                    "list_skills",
                    "search_memory",
                    "list_memories",
                    "get_state",
                }
            ),
        ),
        learning_loop=learning_loop,
        is_sub_agent=is_sub_agent,
        allowed_tools=allowed_tools,
        poll_inbox=poll_inbox,
        compaction_llm=compaction_llm,
        compaction_model=compaction_model,
    )
