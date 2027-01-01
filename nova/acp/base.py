"""Shared dependencies and transport helpers for the ACP agent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from acp import Client

from nova.acp.state import AcpSession
from nova.server.chat_service import ChatService
from nova.server.session_service import SessionService
from nova.settings import Settings, get_settings
from nova.tools.approval import ApprovalManager, get_approval_manager

if TYPE_CHECKING:
    from acp.schema import SessionModeState

    from nova.acp.events import AcpEventTranslator


class AcpAgentBase:
    """Shared state and lazily-resolved Nova services for ACP mixins."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        chat_service: ChatService | None = None,
        agent_key: str = "main",
        provider: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        approval_manager: ApprovalManager | None = None,
    ) -> None:
        """Create the ACP agent adapter.

        Args:
            settings: Nova settings; loaded lazily when omitted.
            chat_service: Optional ChatService (tests inject a fake).
            agent_key: Nova agent key used for sessions created over ACP.
            provider: Optional provider override for turns.
            model: Optional model override for turns.
            reasoning_effort: Optional reasoning effort override for turns.
            approval_manager: Optional approval manager (tests inject a fake).
        """
        self._settings = settings
        self._chat_service = chat_service
        self._agent_key = agent_key
        self._provider = provider
        self._model = model
        self._reasoning_effort = reasoning_effort
        self._approval_manager = approval_manager
        self._conn: Client | None = None
        self._elicitation_form = False
        self._client_fs_read = False
        self._client_fs_write = False
        self._client_terminal = False
        self._sessions: dict[str, AcpSession] = {}
        self._background_translators: dict[str, AcpEventTranslator] = {}

    def _resolved_settings(self) -> Settings:
        if self._settings is None:
            self._settings = get_settings()
        return self._settings

    def _service(self) -> ChatService:
        if self._chat_service is None:
            self._chat_service = ChatService(settings=self._resolved_settings())
        return self._chat_service

    def _approvals(self) -> ApprovalManager:
        if self._approval_manager is None:
            self._approval_manager = get_approval_manager()
        return self._approval_manager

    def _session_service(self) -> SessionService:
        return SessionService(settings=self._resolved_settings())

    def on_connect(self, conn: Client) -> None:
        """Remember the client connection used for reverse requests.

        Args:
            conn: ACP client-side connection.
        """
        self._conn = conn

    async def _send_update(self, session_id: str, update: Any) -> None:
        if self._conn is not None:
            await self._conn.session_update(session_id=session_id, update=update)

    if TYPE_CHECKING:

        def _modes(self, current: str = "ask") -> SessionModeState: ...

        def _config_options(self, state: AcpSession) -> list[Any]: ...

        def _ensure_model_selection(self, state: AcpSession) -> None: ...

        async def _emit_history(self, session_id: str, workspace: str) -> None: ...

        async def _emit_plan(self, session_id: str) -> None: ...

        async def _emit_commands(self, session_id: str, workspace: str) -> None: ...

        async def _handle_approval(
            self, state: AcpSession, session_id: str, part: dict[str, Any]
        ) -> None: ...
