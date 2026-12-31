"""ACP Agent implementation backed by Nova's ChatService runtime."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from acp import (
    PROTOCOL_VERSION,
    Client,
    InitializeResponse,
    LoadSessionResponse,
    NewSessionResponse,
    PromptResponse,
    RequestError,
    SetSessionModeResponse,
)
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentPlanUpdate,
    AllowedOutcome,
    AuthStatusResponse,
    AvailableCommand,
    AvailableCommandsUpdate,
    CloseSessionResponse,
    ConfigOptionUpdate,
    DeleteSessionResponse,
    ElicitationFormSessionMode,
    ForkSessionResponse,
    Implementation,
    ListSessionsResponse,
    PermissionOption,
    PlanEntry,
    PromptCapabilities,
    ResumeSessionResponse,
    SessionCapabilities,
    SessionCloseCapabilities,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SessionDeleteCapabilities,
    SessionForkCapabilities,
    SessionInfo,
    SessionListCapabilities,
    SessionMode,
    SessionModeState,
    SessionOptionsCapabilities,
    SessionOptionsResponse,
    SessionTitleCapabilities,
    SetSessionConfigOptionResponse,
    SetSessionTitleResponse,
    TextContentBlock,
    ToolCallUpdate,
)

from nova.acp.commands import expand_slash_command
from nova.acp.elicitation import (
    build_elicitation_schema,
    format_question_answers,
    format_questions_prompt,
    parse_questions,
    supports_form_elicitation,
)
from nova.acp.events import AcpEventTranslator, tool_kind
from nova.acp.history import replay_updates
from nova.server.ai_sdk_frames import iter_parts
from nova.server.chat_service import ChatService
from nova.server.schemas import AttachmentData, ChatRequest
from nova.server.session_service import SessionService
from nova.session.manager import get_session_manager
from nova.settings import Settings, get_settings, nova_home
from nova.tools.approval import ApprovalManager, get_approval_manager
from nova.version import __version__

log = logging.getLogger(__name__)

#: Nova permission modes exposed as ACP session modes.
_MODE_DESCRIPTIONS = {
    "ask": "Ask before actions that need approval",
    "acceptEdits": "Automatically approve in-workspace edits",
    "dontAsk": "Refuse actions that would need approval",
}


@dataclass
class _AcpSession:
    cwd: str
    agent_key: str
    mode: str = "ask"
    provider: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    pending_approvals: set[str] = field(default_factory=set)


class NovaAcpAgent:
    """Serve Nova sessions to an ACP client.

    One ACP connection can host several sessions. Each session maps to one
    Nova session and runs turns through ``ChatService.chat_stream_ai_sdk`` so
    the ACP surface reuses the same agent loop, tools, persistence and
    approval manager as Nova's own clients.
    """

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
        self._sessions: dict[str, _AcpSession] = {}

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

    def on_connect(self, conn: Client) -> None:
        """Remember the client connection used for reverse requests.

        Args:
            conn: ACP client-side connection.
        """
        self._conn = conn

    def _modes(self, current: str = "ask") -> SessionModeState:
        return SessionModeState(
            current_mode_id=current,
            available_modes=[
                SessionMode(
                    id=mode,
                    name=mode,
                    description=_MODE_DESCRIPTIONS[mode],
                )
                for mode in ("ask", "acceptEdits", "dontAsk")
            ],
        )

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: Any = None,
        client_info: Any = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        """Negotiate protocol version and advertise capabilities.

        Returns protocol v1; remote/HTTP extras and client fs/terminal
        bridging are not advertised yet.
        """
        del protocol_version, client_info, kwargs
        self._elicitation_form = supports_form_elicitation(client_capabilities)
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                load_session=True,
                prompt_capabilities=PromptCapabilities(
                    image=True, audio=False, embedded_context=True
                ),
                session_capabilities=SessionCapabilities(
                    list=SessionListCapabilities(),
                    delete=SessionDeleteCapabilities(),
                    options=SessionOptionsCapabilities(),
                    close=SessionCloseCapabilities(),
                    fork=SessionForkCapabilities(),
                    title=SessionTitleCapabilities(),
                ),
            ),
            agent_info=Implementation(name="nova", title="Nova", version=__version__),
            auth_methods=[],
        )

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
        del additional_directories, system_prompt, kwargs
        workspace = str(Path(cwd).expanduser().resolve())
        if mcp_servers:
            log.warning(
                "ACP client passed %d MCP server(s); ACP-supplied MCP wiring "
                "is not supported yet",
                len(mcp_servers),
            )
        session = await get_session_manager().create_session(
            workspace_dir=workspace,
            agent_key=self._agent_key,
        )
        state = _AcpSession(
            cwd=workspace,
            agent_key=self._agent_key,
            provider=self._provider,
            model=self._model,
            reasoning_effort=self._reasoning_effort,
        )
        _apply_config_options(state, config_options)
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
        del mcp_servers, additional_directories, system_prompt, kwargs
        session = await get_session_manager().load_session(session_id)
        if session is None:
            raise RequestError.session_not_found(session_id)
        workspace = str(Path(cwd).expanduser().resolve())
        existing = self._sessions.get(session_id)
        if existing is None:
            existing = _AcpSession(
                cwd=session.workspace_dir or workspace,
                agent_key=session.agent_key or self._agent_key,
                provider=self._provider,
                model=self._model,
                reasoning_effort=self._reasoning_effort,
            )
            _apply_config_options(existing, config_options)
            self._sessions[session_id] = existing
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
        """List persisted Nova sessions, filtered by workspace when given."""
        del cursor, archived, kwargs
        response = await SessionService(
            settings=self._resolved_settings()
        ).list_sessions(workspace_dir=cwd)
        return ListSessionsResponse(
            sessions=[
                SessionInfo(
                    session_id=item.id,
                    cwd=item.workspace_dir or cwd or "",
                    title=item.title,
                    updated_at=str(item.updated_at),
                )
                for item in response.items
            ]
        )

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
        state = existing or _AcpSession(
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
        self._sessions.pop(session_id, None)
        await SessionService(settings=self._resolved_settings()).delete_session(
            session_id
        )
        return DeleteSessionResponse()

    async def set_session_title(
        self, session_id: str, title: str, **kwargs: Any
    ) -> SetSessionTitleResponse:
        """Rename a persisted Nova session."""
        del kwargs
        if not title.strip():
            raise RequestError.invalid_params({"title": "empty title"})
        renamed = await SessionService(
            settings=self._resolved_settings()
        ).rename_session(session_id, title.strip())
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
        del additional_directories, mcp_servers, system_prompt, kwargs
        try:
            result = await SessionService(
                settings=self._resolved_settings()
            ).fork_session(session_id, message_id=cursor_id)
        except FileNotFoundError:
            raise RequestError.session_not_found(session_id) from None
        except Exception as error:
            raise RequestError.invalid_params({"message": str(error)}) from error
        new_id = str(result["session_id"])
        source = self._sessions.get(session_id)
        workspace = str(Path(cwd).expanduser().resolve())
        state = _AcpSession(
            cwd=workspace,
            agent_key=source.agent_key if source else self._agent_key,
            mode=source.mode if source else "ask",
            provider=source.provider if source else self._provider,
            model=source.model if source else self._model,
            reasoning_effort=source.reasoning_effort
            if source
            else self._reasoning_effort,
        )
        _apply_config_options(state, config_options)
        self._ensure_model_selection(state)
        self._sessions[new_id] = state
        await self._emit_plan(new_id)
        await self._emit_commands(new_id, workspace)
        return ForkSessionResponse(
            session_id=new_id,
            modes=self._modes(state.mode),
            config_options=self._config_options(state),
        )

    async def auth_status(self, **kwargs: Any) -> AuthStatusResponse:
        """Nova authenticates through its own provider config."""
        del kwargs
        return AuthStatusResponse(state="not_required")

    async def close_session(
        self, session_id: str, **kwargs: Any
    ) -> CloseSessionResponse:
        """Release adapter state for one session."""
        del kwargs
        self._sessions.pop(session_id, None)
        return CloseSessionResponse()

    async def set_session_mode(
        self, session_id: str, mode_id: str, **kwargs: Any
    ) -> SetSessionModeResponse:
        """Switch the Nova permission mode for a session."""
        del kwargs
        state = self._sessions.get(session_id)
        if state is None:
            raise RequestError.session_not_found(session_id)
        if mode_id not in _MODE_DESCRIPTIONS:
            raise RequestError.invalid_params({"mode": mode_id})
        state.mode = mode_id
        if self._conn is not None:
            from acp.schema import CurrentModeUpdate

            await self._conn.session_update(
                session_id=session_id,
                update=CurrentModeUpdate(current_mode_id=mode_id),
            )
        return SetSessionModeResponse()

    async def set_config_option(
        self,
        config_id: str,
        session_id: str,
        value: str | bool,
        **kwargs: Any,
    ) -> SetSessionConfigOptionResponse:
        """Change a session configuration option such as the model."""
        del kwargs
        state = self._sessions.get(session_id)
        if state is None:
            raise RequestError.session_not_found(session_id)
        if not isinstance(value, str):
            raise RequestError.invalid_params({"configId": config_id})
        if config_id == "model":
            self._apply_model_value(state, value)
        elif config_id == "reasoning_effort":
            state.reasoning_effort = None if value == "default" else value
        else:
            raise RequestError.invalid_params({"configId": config_id})
        options = self._config_options(state)
        if self._conn is not None:
            await self._conn.session_update(
                session_id=session_id,
                update=ConfigOptionUpdate(config_options=options),
            )
        return SetSessionConfigOptionResponse(config_options=options)

    def _config_options(self, state: _AcpSession) -> list[Any]:
        from nova.registry.selection import selectable_models

        rows = selectable_models(self._resolved_settings())
        options = [
            SessionConfigSelectOption(
                value=f"{row.provider}:{row.model}",
                name=f"{row.provider_name} / {row.label}",
            )
            for row in rows
        ]
        if not options:
            return []
        current = (
            f"{state.provider}:{state.model}"
            if state.provider and state.model
            else options[0].value
        )
        if not any(option.value == current for option in options):
            current = options[0].value
        result: list[Any] = [
            SessionConfigOptionSelect(
                id="model",
                name="Model",
                description="Model used for Nova turns in this session",
                category="model",
                current_value=current,
                options=options,
            )
        ]
        selected = next(
            (row for row in rows if f"{row.provider}:{row.model}" == current),
            None,
        )
        efforts = list(getattr(selected, "efforts", []) or []) if selected else []
        if efforts:
            effort_options = [
                SessionConfigSelectOption(value="default", name="Default")
            ] + [
                SessionConfigSelectOption(value=effort, name=effort)
                for effort in efforts
            ]
            effort_current = state.reasoning_effort or "default"
            if not any(item.value == effort_current for item in effort_options):
                effort_current = "default"
            result.append(
                SessionConfigOptionSelect(
                    id="reasoning_effort",
                    name="Reasoning effort",
                    description="Reasoning effort for Nova turns in this session",
                    category="thought_level",
                    current_value=effort_current,
                    options=effort_options,
                )
            )
        return result

    def _ensure_model_selection(self, state: _AcpSession) -> None:
        if state.provider and state.model:
            return
        from nova.registry.selection import selectable_models

        rows = selectable_models(self._resolved_settings())
        if rows:
            state.provider = rows[0].provider
            state.model = rows[0].model

    def _apply_model_value(self, state: _AcpSession, value: str) -> None:
        provider, sep, model = value.partition(":")
        if not sep or not provider or not model:
            raise RequestError.invalid_params({"value": value})
        state.provider = provider
        state.model = model

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        """Cancel the active prompt turn for a session."""
        del kwargs
        state = self._sessions.get(session_id)
        if state is None:
            return
        state.cancel.set()
        try:
            await self._service().interrupt(session_id)
        except Exception:
            log.exception("ACP interrupt failed for session %s", session_id)

    async def prompt(
        self, session_id: str, prompt: list[Any], **kwargs: Any
    ) -> PromptResponse:
        """Run one Nova turn for an ACP prompt and stream updates back."""
        del kwargs
        state = self._sessions.get(session_id)
        if state is None:
            raise RequestError.session_not_found(session_id)
        if self._conn is None:
            raise RequestError.internal_error(
                {"message": "ACP connection not initialized"}
            )
        text, attachments = _prompt_parts(prompt)
        if not text.strip() and not attachments:
            raise RequestError.invalid_params({"prompt": "empty prompt"})
        text = expand_slash_command(text, Path(state.cwd), nova_home())
        async with state.lock:
            state.cancel.clear()
            turn_text = text
            turn_attachments = attachments
            while True:
                translator = AcpEventTranslator(state.cwd)
                request = ChatRequest(
                    session_id=session_id,
                    message=turn_text,
                    display_text=turn_text,
                    agent_key=state.agent_key,
                    provider=state.provider,
                    model=state.model,
                    reasoning_effort=state.reasoning_effort,
                    workspace_dir=state.cwd,
                    permission_mode=state.mode,
                    attachments=turn_attachments,
                )
                stream = self._service().chat_stream_ai_sdk(request, origin="user")
                stop_reason: Literal[
                    "end_turn",
                    "max_tokens",
                    "max_turn_requests",
                    "refusal",
                    "cancelled",
                ] = "end_turn"
                pending_input: dict[str, Any] | None = None
                try:
                    async for part in iter_parts(stream):
                        kind = str(part.get("type") or "")
                        if kind == "data-nova-approval-required":
                            await self._handle_approval(state, session_id, part)
                            continue
                        if kind == "data-nova-input-required":
                            pending_input = part
                            if not self._elicitation_form:
                                await self._send_input_fallback(session_id, part)
                            continue
                        for update in translator.translate(part):
                            await self._send_update(session_id, update)
                        if kind == "tool-output-available":
                            tool_call_id = str(part.get("toolCallId") or "")
                            if translator.tool_name(tool_call_id) in (
                                "plan_write",
                                "plan_update",
                            ):
                                await self._emit_plan(session_id)
                        if kind == "finish":
                            stop_reason = "end_turn"
                        elif kind == "abort":
                            stop_reason = "cancelled"
                        elif kind == "error":
                            message = str(part.get("errorText") or "Agent error")
                            raise RequestError(-32603, message)
                finally:
                    await stream.aclose()
                if state.cancel.is_set():
                    return PromptResponse(stop_reason="cancelled")
                if pending_input is not None and self._elicitation_form:
                    follow_up = await self._resolve_input_questions(
                        state, session_id, pending_input
                    )
                    if state.cancel.is_set():
                        return PromptResponse(stop_reason="cancelled")
                    if follow_up is not None:
                        turn_text = follow_up
                        turn_attachments = []
                        continue
                return PromptResponse(stop_reason=stop_reason)

    async def _send_input_fallback(self, session_id: str, part: dict[str, Any]) -> None:
        """Send ask_user questions as text when elicitation is unavailable."""
        data = part.get("data")
        message = data.get("message") if isinstance(data, dict) else ""
        if not message or self._conn is None:
            return
        questions = parse_questions(str(message))
        rendered = format_questions_prompt(questions) if questions else str(message)
        await self._send_update(
            session_id,
            AgentMessageChunk(content=TextContentBlock(text=rendered)),
        )

    async def _resolve_input_questions(
        self,
        state: _AcpSession,
        session_id: str,
        part: dict[str, Any],
    ) -> str | None:
        """Ask structured questions through ACP elicitation and format answers."""
        if self._conn is None:
            await self._send_input_fallback(session_id, part)
            return None
        data = part.get("data")
        raw_message = data.get("message") if isinstance(data, dict) else ""
        questions = parse_questions(str(raw_message or ""))
        if not questions:
            await self._send_input_fallback(session_id, part)
            return None
        schema = build_elicitation_schema(questions)
        first_question = str(questions[0].get("question") or "").strip()
        prompt_message = (
            first_question
            if len(questions) == 1 and first_question
            else "Nova needs your answers to continue."
        )
        mode = ElicitationFormSessionMode(
            session_id=session_id,
            requested_schema=schema,
        )
        elicit_task = asyncio.create_task(
            self._conn.create_elicitation(message=prompt_message, mode=mode)
        )
        cancel_task = asyncio.create_task(state.cancel.wait())
        try:
            done, _ = await asyncio.wait(
                {elicit_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done and elicit_task not in done:
                elicit_task.cancel()
                await asyncio.gather(elicit_task, return_exceptions=True)
                return None
            try:
                response = elicit_task.result()
            except Exception:
                log.warning(
                    "ACP elicitation failed for session %s; falling back to text",
                    session_id,
                    exc_info=True,
                )
                await self._send_input_fallback(session_id, part)
                return None
        except asyncio.CancelledError:
            raise
        finally:
            cancel_task.cancel()
            if not elicit_task.done():
                elicit_task.cancel()
            await asyncio.gather(cancel_task, elicit_task, return_exceptions=True)
        cancelled = getattr(response, "action", None) != "accept"
        content = getattr(response, "content", None)
        answers = content if isinstance(content, dict) else {}
        return format_question_answers(questions, answers, cancelled=cancelled)

    async def _send_update(self, session_id: str, update: Any) -> None:
        if self._conn is None:
            return
        await self._conn.session_update(session_id=session_id, update=update)

    async def _emit_history(self, session_id: str, workspace: str) -> None:
        """Replay persisted conversation history to the ACP client."""
        try:
            history = await SessionService(
                settings=self._resolved_settings()
            ).list_messages(session_id)
        except Exception:
            log.warning(
                "ACP history lookup failed for session %s", session_id, exc_info=True
            )
            return
        for update in replay_updates(workspace, history.items):
            await self._send_update(session_id, update)

    async def _emit_plan(self, session_id: str) -> None:
        """Send the current Nova plan to the ACP client when one exists."""
        if self._conn is None:
            return
        try:
            from nova.db import get_default_data_source

            data_source = await get_default_data_source()
            plan = await data_source.get_plan(session_id)
        except Exception:
            log.debug(
                "ACP plan lookup failed for session %s", session_id, exc_info=True
            )
            return
        steps = plan.get("steps") if isinstance(plan, dict) else None
        if not steps:
            return
        await self._send_update(
            session_id,
            AgentPlanUpdate(entries=_plan_entries(steps)),
        )

    async def _emit_commands(self, session_id: str, workspace: str) -> None:
        """Advertise Nova custom slash commands to the ACP client."""
        if self._conn is None:
            return
        try:
            from nova.server.routers.slash_commands import discover_commands
            from nova.settings import nova_home

            commands = discover_commands(Path(workspace), nova_home())
        except Exception:
            log.debug("ACP slash command discovery failed", exc_info=True)
            return
        available = [
            AvailableCommand(
                name=str(item.get("name") or ""),
                description=str(item.get("description") or ""),
            )
            for item in commands
            if str(item.get("name") or "").strip()
        ]
        if not available:
            return
        await self._send_update(
            session_id,
            AvailableCommandsUpdate(available_commands=available),
        )

    async def _handle_approval(
        self, state: _AcpSession, session_id: str, part: dict[str, Any]
    ) -> None:
        if self._conn is None:
            return
        raw_data = part.get("data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        request_id = str(data.get("requestId") or "")
        if not request_id:
            return
        tool_call_id = str(data.get("toolCallId") or f"approval-{request_id}")
        tool_name = str(data.get("toolName") or "shell")
        title = str(data.get("description") or data.get("command") or tool_name)
        options = [
            PermissionOption(
                option_id="allow_once", name="Allow once", kind="allow_once"
            ),
        ]
        if bool(data.get("rememberable", True)):
            options.append(
                PermissionOption(
                    option_id="allow_always", name="Allow always", kind="allow_always"
                )
            )
        options.append(
            PermissionOption(option_id="reject_once", name="Reject", kind="reject_once")
        )
        tool_call = ToolCallUpdate(
            tool_call_id=tool_call_id,
            title=title[:200],
            name=tool_name,
            kind=tool_kind(tool_name),  # type: ignore[arg-type]
            status="pending",
            raw_input={
                "command": data.get("command", ""),
                "target": data.get("target", ""),
            },
        )
        approval_manager = self._approvals()
        state.pending_approvals.add(request_id)
        settled = False

        def settle(approved: bool, remember: bool) -> None:
            nonlocal settled
            if settled:
                return
            settled = True
            approval_manager.resolve(request_id, approved, remember)

        permission_task = asyncio.create_task(
            self._conn.request_permission(
                session_id=session_id, tool_call=tool_call, options=options
            )
        )
        cancel_task = asyncio.create_task(state.cancel.wait())
        try:
            done, _ = await asyncio.wait(
                {permission_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done and permission_task not in done:
                permission_task.cancel()
                await asyncio.gather(permission_task, return_exceptions=True)
                settle(False, False)
                return
            try:
                response = permission_task.result()
            except Exception:
                settle(False, False)
                raise
            outcome = response.outcome
            option_id = getattr(outcome, "option_id", "") or ""
            if getattr(outcome, "outcome", None) == "selected" or isinstance(
                outcome, AllowedOutcome
            ):
                approved = option_id.startswith("allow")
                remember = option_id == "allow_always"
            else:
                approved = False
                remember = False
            settle(approved, remember)
        except asyncio.CancelledError:
            settle(False, False)
            raise
        finally:
            cancel_task.cancel()
            if not permission_task.done():
                permission_task.cancel()
            await asyncio.gather(cancel_task, permission_task, return_exceptions=True)
            state.pending_approvals.discard(request_id)


def _plan_entries(steps: list[Any]) -> list[PlanEntry]:
    entries: list[PlanEntry] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        raw_status = str(step.get("status") or "pending")
        status = (
            "completed"
            if raw_status in ("done", "cancelled")
            else "in_progress"
            if raw_status == "in_progress"
            else "pending"
        )
        entries.append(
            PlanEntry(
                content=str(step.get("content") or step.get("id") or ""),
                priority="medium",
                status=status,  # type: ignore[arg-type]
            )
        )
    return entries


def _apply_config_options(state: _AcpSession, config_options: list[Any] | None) -> None:
    for item in config_options or []:
        config_id = getattr(item, "config_id", None)
        if config_id is None and isinstance(item, dict):
            config_id = item.get("configId") or item.get("config_id")
        value = getattr(item, "value", None)
        if value is None and isinstance(item, dict):
            value = item.get("value")
        if isinstance(value, str):
            if config_id == "model":
                provider, sep, model = value.partition(":")
                if sep and provider and model:
                    state.provider = provider
                    state.model = model
            elif config_id == "reasoning_effort":
                state.reasoning_effort = None if value == "default" else value


def _prompt_parts(prompt: list[Any]) -> tuple[str, list[AttachmentData]]:
    """Convert ACP prompt blocks into Nova text plus attachments."""
    parts: list[str] = []
    attachments: list[AttachmentData] = []
    for index, block in enumerate(prompt):
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
            continue
        mime_type = getattr(block, "mime_type", None)
        data = getattr(block, "data", None)
        if (
            getattr(block, "type", None) == "image"
            and isinstance(mime_type, str)
            and isinstance(data, str)
            and data
        ):
            attachments.append(
                AttachmentData(
                    id=f"acp-image-{index}",
                    type="image",
                    name=f"image-{index}",
                    content_type=mime_type,
                    content=[
                        {
                            "type": "image",
                            "image": f"data:{mime_type};base64,{data}",
                        }
                    ],
                )
            )
            continue
        resource = getattr(block, "resource", None)
        resource_text = getattr(resource, "text", None)
        if isinstance(resource_text, str):
            uri = getattr(resource, "uri", "")
            parts.append(f"[{uri}]\n{resource_text}" if uri else resource_text)
            continue
        uri = getattr(block, "uri", None)
        name = getattr(block, "name", None)
        if isinstance(uri, str):
            parts.append(f"[{name or 'resource'}]({uri})")
    return "\n\n".join(parts), attachments
