"""ACP prompt execution: cancel, stream updates and ask_user elicitation."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import mimetypes
from pathlib import Path
from typing import Any, Literal

from acp import PromptResponse, RequestError
from acp.schema import (
    AgentMessageChunk,
    ElicitationFormSessionMode,
    TextContentBlock,
)

from nova.acp.base import AcpAgentBase
from nova.acp.commands import expand_slash_command
from nova.acp.elicitation import (
    build_elicitation_schema,
    format_question_answers,
    format_questions_prompt,
    questions_from_payload,
)
from nova.acp.events import AcpEventTranslator
from nova.acp.fs_bridge import AcpClientFileSystem
from nova.acp.state import AcpSession
from nova.acp.terminal_bridge import AcpClientTerminal
from nova.server.ai_sdk_frames import iter_parts
from nova.server.schemas import AttachmentData, ChatRequest
from nova.settings import Settings, nova_home
from nova.speech.service import SpeechService
from nova.tools.client_fs import reset_active_client_fs, set_active_client_fs
from nova.tools.client_terminal import (
    reset_active_client_terminal,
    set_active_client_terminal,
)

log = logging.getLogger(__name__)


class PromptMixin(AcpAgentBase):
    """Run Nova turns for ACP prompts and stream protocol updates."""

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
        conn = self._conn
        if conn is None:
            raise RequestError.internal_error(
                {"message": "ACP connection not initialized"}
            )
        text, attachments = await _prompt_parts(prompt, self._resolved_settings())
        if not text.strip() and not attachments:
            raise RequestError.invalid_params({"prompt": "empty prompt"})
        text = expand_slash_command(text, Path(state.cwd), nova_home())
        bridge = (
            AcpClientFileSystem(
                conn,
                session_id,
                can_read=self._client_fs_read,
                can_write=self._client_fs_write,
            )
            if self._client_fs_read or self._client_fs_write
            else None
        )
        token = set_active_client_fs(bridge)
        terminal = (
            AcpClientTerminal(conn, session_id, can_terminal=self._client_terminal)
            if self._client_terminal
            else None
        )
        terminal_token = set_active_client_terminal(terminal)
        try:
            return await self._run_prompt_turns(state, session_id, text, attachments)
        finally:
            reset_active_client_terminal(terminal_token)
            reset_active_client_fs(token)

    async def handle_background_part(
        self, session_id: str, part: dict[str, Any]
    ) -> None:
        """Forward one part of an auto-woken headless turn to the ACP client.

        This is the generic ``TaskAutoWake`` part observer; it never drives a
        turn itself, only translates Nova's stream parts into ACP updates for
        sessions still open on this connection.
        """
        state = self._sessions.get(session_id)
        if state is None or state.lock.locked():
            return
        kind = str(part.get("type") or "")
        if kind == "start":
            state.cancel.clear()
            translator = AcpEventTranslator(state.cwd)
            self._background_translators[session_id] = translator
        else:
            cached = self._background_translators.get(session_id)
            if cached is None:
                cached = AcpEventTranslator(state.cwd)
                self._background_translators[session_id] = cached
            translator = cached
        try:
            await self._publish_stream_part(
                state, session_id, translator, part, foreground=False
            )
        finally:
            if kind in ("finish", "abort", "error"):
                self._background_translators.pop(session_id, None)

    async def _publish_stream_part(
        self,
        state: AcpSession,
        session_id: str,
        translator: AcpEventTranslator,
        part: dict[str, Any],
        *,
        foreground: bool,
        questions: list[dict[str, Any]] | None = None,
    ) -> None:
        """Apply side effects and ACP updates for one Nova stream part."""
        kind = str(part.get("type") or "")
        if kind == "data-nova-approval-required":
            await self._handle_approval(state, session_id, part)
            return
        if kind == "data-nova-input-required":
            if not foreground or not self._elicitation_form:
                await self._send_input_fallback(session_id, part, questions)
            return
        for update in translator.translate(part):
            await self._send_update(session_id, update)
        if kind == "tool-output-available":
            tool_call_id = str(part.get("toolCallId") or "")
            if translator.tool_name(tool_call_id) in ("plan_write", "plan_update"):
                await self._emit_plan(session_id)

    async def _run_prompt_turns(
        self,
        state: AcpSession,
        session_id: str,
        text: str,
        attachments: list[AttachmentData],
        *,
        origin: str = "user",
        metadata: dict[str, Any] | None = None,
    ) -> PromptResponse:
        """Run one or more Nova turns while streaming ACP updates."""
        async with state.lock:
            state.cancel.clear()
            self._background_translators.pop(session_id, None)
            turn_text = text
            turn_attachments = attachments
            while True:
                translator = AcpEventTranslator(state.cwd)
                request = ChatRequest(
                    session_id=session_id,
                    message=turn_text,
                    display_text=turn_text if origin == "user" else None,
                    agent_key=state.agent_key,
                    provider=state.provider,
                    model=state.model,
                    reasoning_effort=state.reasoning_effort,
                    workspace_dir=state.cwd,
                    permission_mode=state.mode,
                    attachments=turn_attachments,
                    metadata=dict(metadata or {}),
                )
                service = self._service()
                registry = getattr(service, "request_registry", None)
                reserved = False
                if origin == "user" and registry is not None:
                    if not await registry.acquire_user_slot(session_id):
                        raise RequestError.internal_error(
                            {"message": "Session already has a live turn"}
                        )
                    reserved = True
                stream = service.chat_stream_ai_sdk(request, origin=origin)
                stop_reason: Literal[
                    "end_turn",
                    "max_tokens",
                    "max_turn_requests",
                    "refusal",
                    "cancelled",
                ] = "end_turn"
                pending_input: (
                    tuple[dict[str, Any], list[dict[str, Any]] | None] | None
                ) = None
                ask_user_questions: list[dict[str, Any]] | None = None
                try:
                    async for part in iter_parts(stream):
                        kind = str(part.get("type") or "")
                        if kind == "data-nova-input-required":
                            data = part.get("data")
                            message = (
                                data.get("message") if isinstance(data, dict) else ""
                            )
                            questions = (
                                questions_from_payload(message) or ask_user_questions
                            )
                            pending_input = (part, questions)
                            await self._publish_stream_part(
                                state,
                                session_id,
                                translator,
                                part,
                                foreground=True,
                                questions=questions,
                            )
                            continue
                        if (
                            kind == "tool-input-available"
                            and part.get("toolName") == "ask_user"
                        ):
                            questions = questions_from_payload(part.get("input"))
                            if questions:
                                ask_user_questions = questions
                        await self._publish_stream_part(
                            state, session_id, translator, part, foreground=True
                        )
                        if kind == "tool-output-available":
                            tool_call_id = str(part.get("toolCallId") or "")
                            if translator.tool_name(tool_call_id) == "ask_user":
                                questions = questions_from_payload(part.get("output"))
                                if questions:
                                    ask_user_questions = questions
                        if kind == "finish":
                            stop_reason = "end_turn"
                        elif kind == "abort":
                            stop_reason = "cancelled"
                        elif kind == "error":
                            message = str(part.get("errorText") or "Agent error")
                            raise RequestError(-32603, message)
                finally:
                    await stream.aclose()
                    if reserved and registry is not None:
                        await registry.mark_done(session_id)
                if state.cancel.is_set():
                    return PromptResponse(stop_reason="cancelled")
                if pending_input is not None and self._elicitation_form:
                    part, questions = pending_input
                    follow_up = await self._resolve_input_questions(
                        state, session_id, part, questions
                    )
                    if state.cancel.is_set():
                        return PromptResponse(stop_reason="cancelled")
                    if follow_up is not None:
                        turn_text = follow_up
                        turn_attachments = []
                        continue
                return PromptResponse(stop_reason=stop_reason)

    async def _send_input_fallback(
        self,
        session_id: str,
        part: dict[str, Any],
        questions: list[dict[str, Any]] | None = None,
    ) -> None:
        """Send ask_user questions as text when elicitation is unavailable."""
        data = part.get("data")
        message = data.get("message") if isinstance(data, dict) else ""
        if self._conn is None:
            return
        if questions is None:
            questions = questions_from_payload(message)
        rendered = (
            format_questions_prompt(questions)
            if questions
            else str(message or "User input required")
        )
        await self._send_update(
            session_id,
            AgentMessageChunk(content=TextContentBlock(text=rendered)),
        )

    async def _resolve_input_questions(
        self,
        state: AcpSession,
        session_id: str,
        part: dict[str, Any],
        questions: list[dict[str, Any]] | None = None,
    ) -> str | None:
        """Ask structured questions through ACP elicitation and format answers."""
        if self._conn is None:
            await self._send_input_fallback(session_id, part, questions)
            return None
        if questions is None:
            data = part.get("data")
            raw_message = data.get("message") if isinstance(data, dict) else ""
            questions = questions_from_payload(raw_message)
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
                await self._send_input_fallback(session_id, part, questions)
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


async def _prompt_parts(
    prompt: list[Any], settings: Settings
) -> tuple[str, list[AttachmentData]]:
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
        if getattr(block, "type", None) == "audio":
            if not (
                isinstance(mime_type, str)
                and mime_type.startswith("audio/")
                and isinstance(data, str)
                and data
            ):
                raise RequestError.invalid_params({"prompt": "invalid audio block"})
            try:
                audio_bytes = base64.b64decode(data, validate=True)
            except (binascii.Error, ValueError) as error:
                raise RequestError.invalid_params(
                    {"prompt": "invalid audio base64 data"}
                ) from error
            suffix = mimetypes.guess_extension(mime_type) or ".wav"
            try:
                result = await SpeechService(settings).transcribe(
                    audio_bytes, suffix=suffix
                )
            except RuntimeError as error:
                raise RequestError.internal_error(
                    {"message": f"Audio transcription failed: {error}"}
                ) from error
            transcript = str(result.get("text") or "")
            if transcript:
                parts.append(transcript)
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
