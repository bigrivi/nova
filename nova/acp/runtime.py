"""Stdio entry point for Nova's ACP Agent."""

from __future__ import annotations

import logging

from acp import run_agent

from nova.acp.agent import NovaAcpAgent
from nova.logging_setup import configure_logging
from nova.mcp.acp_transport import shutdown_acp_connections
from nova.mcp.session import shutdown_session_mcp_servers
from nova.prompt.session_prompts import shutdown_session_system_prompts
from nova.provider_overrides import clear_provider_overrides
from nova.session.additional_dirs import shutdown_session_additional_directories
from nova.session.manager import close_session_manager
from nova.settings import Settings, get_settings

log = logging.getLogger(__name__)


async def run_acp(
    settings: Settings | None = None,
    *,
    agent_key: str = "main",
    provider: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
) -> None:
    """Run Nova as an ACP Agent over stdin/stdout.

    Logging is forced to the file handler so stdout stays reserved for
    JSON-RPC frames.

    Args:
        settings: Runtime settings; loaded from Nova config when omitted.
        agent_key: Default Nova agent key for new ACP sessions.
        provider: Optional provider override for ACP turns.
        model: Optional model override for ACP turns.
        reasoning_effort: Optional reasoning effort override for ACP turns.
    """
    resolved = settings or get_settings()
    configure_logging(resolved, console=False)
    agent = NovaAcpAgent(
        settings=resolved,
        agent_key=agent_key,
        provider=provider,
        model=model,
        reasoning_effort=reasoning_effort,
    )
    try:
        await run_agent(agent, use_unstable_protocol=True)
    finally:
        try:
            shutdown_session_system_prompts()
            shutdown_session_additional_directories()
            clear_provider_overrides()
        except Exception:
            log.debug("ACP session prompt cleanup failed", exc_info=True)
        shutdown_acp_connections()
        try:
            await shutdown_session_mcp_servers()
        except Exception:
            log.debug("ACP session MCP shutdown failed", exc_info=True)
        try:
            await close_session_manager()
        except Exception:
            log.debug("ACP session manager shutdown failed", exc_info=True)
