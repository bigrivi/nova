"""ACP initialize capabilities and authentication status."""

from __future__ import annotations

from typing import Any

from acp import PROTOCOL_VERSION, InitializeResponse, RequestError
from acp.schema import (
    AgentAuthCapabilities,
    AgentCapabilities,
    AuthenticateResponse,
    AuthStatusCapabilities,
    AuthStatusResponse,
    Implementation,
    LogoutCapabilities,
    LogoutResponse,
    McpCapabilities,
    PromptCapabilities,
    ProvidersCapabilities,
    QuotaCapabilities,
    SessionAdditionalDirectoriesCapabilities,
    SessionArchiveCapabilities,
    SessionCapabilities,
    SessionCloseCapabilities,
    SessionDeleteCapabilities,
    SessionForkCapabilities,
    SessionListCapabilities,
    SessionOptionsCapabilities,
    SessionResumeCapabilities,
    SessionStatusCapabilities,
    SessionSystemPromptCapabilities,
    SessionSystemPromptModeCapabilities,
    SessionSystemPromptOverrideCapabilities,
    SessionTitleCapabilities,
)

from nova.acp.base import AcpAgentBase
from nova.acp.elicitation import supports_form_elicitation
from nova.version import __version__


class LifecycleMixin(AcpAgentBase):
    """Negotiate ACP capabilities and report auth state."""

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: Any = None,
        client_info: Any = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        """Negotiate protocol version and advertise capabilities.

        Returns protocol v1; remote/HTTP transport extras are not supported.
        """
        del protocol_version, client_info, kwargs
        self._elicitation_form = supports_form_elicitation(client_capabilities)
        # Nova already owns local file tools and a shell. Client-provided fs and
        # terminal handlers vary widely across clients (and some, such as
        # vscode-acp 0.2.0, mis-handle argv or error codes), so keep execution
        # local regardless of what the client advertises.
        self._client_fs_read = False
        self._client_fs_write = False
        self._client_terminal = False
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                load_session=True,
                prompt_capabilities=PromptCapabilities(
                    image=True,
                    audio=bool(self._resolved_settings().transcription.enabled),
                    embedded_context=True,
                ),
                auth=AgentAuthCapabilities(
                    status=AuthStatusCapabilities(), logout=LogoutCapabilities()
                ),
                mcp_capabilities=McpCapabilities(http=True, sse=True, acp=True),
                providers=ProvidersCapabilities(),
                quota=QuotaCapabilities(),
                session_capabilities=SessionCapabilities(
                    additional_directories=SessionAdditionalDirectoriesCapabilities(),
                    archive=SessionArchiveCapabilities(),
                    list=SessionListCapabilities(),
                    status=SessionStatusCapabilities(),
                    delete=SessionDeleteCapabilities(),
                    options=SessionOptionsCapabilities(),
                    close=SessionCloseCapabilities(),
                    fork=SessionForkCapabilities(),
                    resume=SessionResumeCapabilities(),
                    system_prompt=SessionSystemPromptCapabilities(
                        mode=SessionSystemPromptModeCapabilities(
                            override=SessionSystemPromptOverrideCapabilities()
                        )
                    ),
                    title=SessionTitleCapabilities(),
                ),
            ),
            agent_info=Implementation(name="nova", title="Nova", version=__version__),
            auth_methods=[],
        )

    async def auth_status(self, **kwargs: Any) -> AuthStatusResponse:
        """Nova authenticates through its own provider config."""
        del kwargs
        return AuthStatusResponse(state="not_required")

    async def authenticate(self, method_id: str, **kwargs: Any) -> AuthenticateResponse:
        """Reject authentication because Nova advertises no auth methods."""
        del kwargs
        raise RequestError.invalid_params({"methodId": method_id})

    async def logout(self, **kwargs: Any) -> LogoutResponse:
        """Succeed as a no-op because Nova's auth state is not_required."""
        del kwargs
        return LogoutResponse()
