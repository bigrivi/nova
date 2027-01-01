"""ACP session lifecycle: create, load, resume, list, fork and delete."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from acp import RequestError
from acp.schema import (
    ArchiveSessionResponse,
    CloseSessionResponse,
    DeleteSessionResponse,
    ForkSessionResponse,
    ListSessionsResponse,
    LoadSessionResponse,
    NewSessionResponse,
    ResumeSessionResponse,
    SessionInfo,
    SessionOptionsResponse,
    SessionStatusResponse,
    SetSessionTitleResponse,
    UnarchiveSessionResponse,
)

from nova.acp.base import AcpAgentBase
from nova.acp.config import apply_config_options
from nova.acp.mcp_bridge import convert_mcp_servers
from nova.acp.state import AcpSession
from nova.acp.system_prompt import parse_system_prompt
from nova.mcp.acp_transport import register_acp_connection, unregister_acp_connection
from nova.mcp.session import (
    remove_session_mcp_servers,
    replace_session_mcp_servers,
)
from nova.prompt.session_prompts import (
    clear_session_system_prompt,
    set_session_system_prompt,
)
from nova.session.additional_dirs import (
    clear_session_additional_directories,
    set_session_additional_directories,
)
from nova.session.manager import get_session_manager

log = logging.getLogger(__name__)


def _normalize_directories(
    workspace: str, directories: list[str] | None
) -> tuple[str, ...]:
    resolved: list[str] = []
    for item in directories or []:
        path = Path(item).expanduser()
        if not path.is_absolute():
            path = Path(workspace) / path
        resolved.append(str(path.resolve()))
    return tuple(resolved)


class SessionsMixin(AcpAgentBase):
    """Implement ACP session management methods."""

    async def new_session(
        self,
        cwd: str,
        additional_directories: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        system_prompt: Any = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> NewSessionResponse:
        """Create a Nova session bound to the ACP workspace."""
        del kwargs
        workspace = str(Path(cwd).expanduser().resolve())
        directories = _normalize_directories(workspace, additional_directories)
        parsed_prompt = parse_system_prompt(system_prompt)
        session = await get_session_manager().create_session(
            workspace_dir=workspace,
            agent_key=self._agent_key,
        )
        if parsed_prompt is not None:
            set_session_system_prompt(session.id, *parsed_prompt)
        set_session_additional_directories(session.id, directories)
        if self._conn is not None:
            register_acp_connection(session.id, self._conn)
        configs = convert_mcp_servers(mcp_servers, session_id=session.id)
        await replace_session_mcp_servers(session.id, configs)
        if configs:
            log.info(
                "Registered %d ACP MCP server(s) for session %s",
                len(configs),
                session.id,
            )
        state = AcpSession(
            cwd=workspace,
            agent_key=self._agent_key,
            provider=self._provider,
            model=self._model,
            reasoning_effort=self._reasoning_effort,
            additional_directories=directories,
            mcp_servers=tuple(mcp_servers or ()),
            system_prompt=parsed_prompt,
        )
        apply_config_options(state, config_options)
        self._ensure_model_selection(state)
        self._sessions[session.id] = state
        await self._emit_commands(session.id, workspace)
        return NewSessionResponse(
            session_id=session.id,
            modes=self._modes("ask"),
            config_options=self._config_options(state),
        )

    async def load_session(
        self,
        cwd: str,
        session_id: str,
        mcp_servers: list[Any] | None = None,
        additional_directories: list[str] | None = None,
        system_prompt: Any = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> LoadSessionResponse:
        """Load an existing persisted Nova session into this ACP connection."""
        del kwargs
        archived = await self._session_service().session_archived(session_id)
        if archived is None:
            raise RequestError.session_not_found(session_id)
        if archived:
            raise RequestError.invalid_params(
                {"sessionId": session_id, "archived": True}
            )
        session = await get_session_manager().load_session(session_id)
        if session is None:
            raise RequestError.session_not_found(session_id)
        workspace = str(Path(cwd).expanduser().resolve())
        directories = _normalize_directories(workspace, additional_directories)
        parsed_prompt = parse_system_prompt(system_prompt)
        if parsed_prompt is not None:
            set_session_system_prompt(session_id, *parsed_prompt)
        if additional_directories is not None:
            set_session_additional_directories(session_id, directories)
        if self._conn is not None:
            register_acp_connection(session_id, self._conn)
        if mcp_servers is not None:
            await replace_session_mcp_servers(
                session_id,
                convert_mcp_servers(mcp_servers, session_id=session_id),
            )
        existing = self._sessions.get(session_id)
        if existing is None:
            existing = AcpSession(
                cwd=session.workspace_dir or workspace,
                agent_key=session.agent_key or self._agent_key,
                provider=self._provider,
                model=self._model,
                reasoning_effort=self._reasoning_effort,
                additional_directories=directories,
                mcp_servers=tuple(mcp_servers or ()),
                system_prompt=parsed_prompt,
            )
            apply_config_options(existing, config_options)
            self._sessions[session_id] = existing
        else:
            if additional_directories is not None:
                existing.additional_directories = directories
            if mcp_servers is not None:
                existing.mcp_servers = tuple(mcp_servers)
            if system_prompt is not None:
                existing.system_prompt = parsed_prompt
        self._ensure_model_selection(existing)
        await self._emit_history(session_id, existing.cwd)
        await self._emit_plan(session_id)
        await self._emit_commands(session_id, existing.cwd)
        return LoadSessionResponse(
            modes=self._modes(existing.mode),
            config_options=self._config_options(existing),
        )

    async def resume_session(
        self,
        session_id: str,
        cwd: str,
        additional_directories: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        system_prompt: Any = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> ResumeSessionResponse:
        """Resume a persisted session (ACP v2 surface)."""
        loaded = await self.load_session(
            cwd,
            session_id,
            mcp_servers=mcp_servers,
            additional_directories=additional_directories,
            system_prompt=system_prompt,
            config_options=config_options,
            **kwargs,
        )
        return ResumeSessionResponse(
            modes=loaded.modes, config_options=loaded.config_options
        )

    async def list_sessions(
        self,
        cwd: str | None = None,
        cursor: str | None = None,
        archived: str | None = None,
        **kwargs: Any,
    ) -> ListSessionsResponse:
        """List persisted Nova sessions, filtered by workspace and archive state."""
        del cursor, kwargs
        if archived not in (None, "exclude", "include", "only"):
            raise RequestError.invalid_params({"archived": archived})
        response = await self._session_service().list_sessions(
            workspace_dir=cwd, archived=archived
        )
        return ListSessionsResponse(
            sessions=[
                SessionInfo(
                    session_id=item.id,
                    cwd=item.workspace_dir or cwd or "",
                    title=item.title,
                    updated_at=str(item.updated_at),
                    archived=bool(item.archived),
                )
                for item in response.items
            ]
        )

    async def session_status(
        self, session_id: str, **kwargs: Any
    ) -> SessionStatusResponse:
        """Report whether a session is in memory or only persisted."""
        del kwargs
        if session_id in self._sessions:
            return SessionStatusResponse(status="open")
        archived = await self._session_service().session_archived(session_id)
        if archived is None:
            raise RequestError.session_not_found(session_id)
        return SessionStatusResponse(status="saved")

    async def archive_session(
        self, session_id: str, **kwargs: Any
    ) -> ArchiveSessionResponse:
        """Close any active runtime state and mark the session archived."""
        del kwargs
        service = self._session_service()
        if await service.session_archived(session_id) is None:
            raise RequestError.session_not_found(session_id)
        await self._close_session_state(session_id)
        if not await service.set_session_archived(session_id, True):
            raise RequestError.session_not_found(session_id)
        return ArchiveSessionResponse()

    async def unarchive_session(
        self, session_id: str, **kwargs: Any
    ) -> UnarchiveSessionResponse:
        """Clear a persisted session's archived flag without loading it."""
        del kwargs
        service = self._session_service()
        if await service.session_archived(session_id) is None:
            raise RequestError.session_not_found(session_id)
        if not await service.set_session_archived(session_id, False):
            raise RequestError.session_not_found(session_id)
        return UnarchiveSessionResponse()

    async def session_options(
        self,
        cwd: str,
        additional_directories: list[str] | None = None,
        session_id: str | None = None,
        **kwargs: Any,
    ) -> SessionOptionsResponse:
        """Describe modes and model options before a session is created."""
        del additional_directories, kwargs
        existing = self._sessions.get(session_id) if session_id else None
        workspace = str(Path(cwd).expanduser().resolve())
        state = existing or AcpSession(
            cwd=workspace,
            agent_key=self._agent_key,
            provider=self._provider,
            model=self._model,
            reasoning_effort=self._reasoning_effort,
        )
        self._ensure_model_selection(state)
        return SessionOptionsResponse(
            modes=self._modes(state.mode),
            config_options=self._config_options(state),
        )

    async def delete_session(
        self, session_id: str, **kwargs: Any
    ) -> DeleteSessionResponse:
        """Delete a persisted Nova session and forget adapter state."""
        del kwargs
        await self._close_session_state(session_id)
        await self._session_service().delete_session(session_id)
        return DeleteSessionResponse()

    async def set_session_title(
        self, session_id: str, title: str, **kwargs: Any
    ) -> SetSessionTitleResponse:
        """Rename a persisted Nova session."""
        del kwargs
        if not title.strip():
            raise RequestError.invalid_params({"title": "empty title"})
        renamed = await self._session_service().rename_session(
            session_id, title.strip()
        )
        if not renamed:
            raise RequestError.session_not_found(session_id)
        return SetSessionTitleResponse(title=title.strip())

    async def fork_session(
        self,
        session_id: str,
        cwd: str,
        cursor_id: str | None = None,
        additional_directories: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        system_prompt: Any = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> ForkSessionResponse:
        """Fork a Nova session and register the copy with this connection."""
        del kwargs
        try:
            result = await self._session_service().fork_session(
                session_id, message_id=cursor_id
            )
        except FileNotFoundError:
            raise RequestError.session_not_found(session_id) from None
        except Exception as error:
            raise RequestError.invalid_params({"message": str(error)}) from error
        new_id = str(result["session_id"])
        source = self._sessions.get(session_id)
        workspace = str(Path(cwd).expanduser().resolve())
        directories = (
            _normalize_directories(workspace, additional_directories)
            if additional_directories is not None
            else (source.additional_directories if source else ())
        )
        raw_mcp_servers = (
            tuple(mcp_servers)
            if mcp_servers is not None
            else (source.mcp_servers if source else ())
        )
        parsed_prompt = parse_system_prompt(system_prompt)
        resolved_prompt = (
            parsed_prompt
            if parsed_prompt is not None
            else (source.system_prompt if source else None)
        )
        state = AcpSession(
            cwd=workspace,
            agent_key=source.agent_key if source else self._agent_key,
            mode=source.mode if source else "ask",
            provider=source.provider if source else self._provider,
            model=source.model if source else self._model,
            reasoning_effort=source.reasoning_effort
            if source
            else self._reasoning_effort,
            additional_directories=directories,
            mcp_servers=raw_mcp_servers,
            system_prompt=resolved_prompt,
        )
        apply_config_options(state, config_options)
        self._ensure_model_selection(state)
        self._sessions[new_id] = state
        set_session_additional_directories(new_id, directories)
        if resolved_prompt is not None:
            set_session_system_prompt(new_id, *resolved_prompt)
        if self._conn is not None:
            register_acp_connection(new_id, self._conn)
        await replace_session_mcp_servers(
            new_id,
            convert_mcp_servers(list(raw_mcp_servers), session_id=new_id),
        )
        await self._emit_plan(new_id)
        await self._emit_commands(new_id, workspace)
        return ForkSessionResponse(
            session_id=new_id,
            modes=self._modes(state.mode),
            config_options=self._config_options(state),
        )

    async def close_session(
        self, session_id: str, **kwargs: Any
    ) -> CloseSessionResponse:
        """Release adapter state for one session."""
        del kwargs
        await self._close_session_state(session_id)
        return CloseSessionResponse()

    async def _close_session_state(self, session_id: str) -> None:
        """Cancel active work and drop adapter-owned resources for one session."""
        state = self._sessions.pop(session_id, None)
        self._background_translators.pop(session_id, None)
        if state is not None:
            state.cancel.set()
            try:
                await self._service().interrupt(session_id)
            except Exception:
                log.exception("ACP interrupt failed for session %s", session_id)
        clear_session_system_prompt(session_id)
        clear_session_additional_directories(session_id)
        await remove_session_mcp_servers(session_id)
        unregister_acp_connection(session_id)
