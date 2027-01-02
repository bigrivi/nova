"""
Chat service that maps internal agent events to stable backend events.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING, Any, Literal

from fastapi import HTTPException
from novakit.agent.protocol import ChatAgent
from novakit.events import AgentEvent, AgentEventFrame

from nova.app import build_agent
from nova.db import DataSourceProtocol, get_default_data_source
from nova.project.service import ProjectService
from nova.server.ai_sdk_frames import iter_parts
from nova.server.ai_sdk_stream import AISDKStreamAdapter
from nova.server.pending_prompts import get_pending_prompt_registry
from nova.server.request_registry import _RESERVED, RequestRegistry
from nova.server.schemas import (
    ChatRequest,
    ChatResponse,
)
from nova.server.session_service import SessionService, normalize_workspace_dir
from nova.server.steer_inbox import SteerInbox, SteerItem
from nova.server.stream_buffer import StreamBuffer
from nova.settings import Settings
from nova.tools import approval as approval_module
from nova.tools.approval import UNATTENDED

if TYPE_CHECKING:
    from nova.server.goal_runner import GoalRunner

log = logging.getLogger(__name__)


def _pending_questions(chunk: bytes) -> list[dict] | None:
    """The questions carried by a ``data-nova-input-required`` frame.

    ``ask_user`` ends the turn with its questions in the tool result, so there
    is no tool call left waiting to hold them. The registry is what lets a
    client that closed its tab discover them again.
    """
    if b"data-nova-input-required" not in chunk:
        return None
    payload = ""
    for line in chunk.decode("utf-8", "ignore").splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
    if not payload:
        return None
    try:
        frame = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(frame, dict) or frame.get("type") != "data-nova-input-required":
        return None
    data = frame.get("data")
    message = data.get("message") if isinstance(data, dict) else None
    if not isinstance(message, str):
        return None
    try:
        parsed = json.loads(message)
    except json.JSONDecodeError:
        return None
    questions = parsed.get("questions") if isinstance(parsed, dict) else None
    return questions if isinstance(questions, list) else None


def _injected_message_variant(request: ChatRequest) -> str | None:
    """Tag a turn whose user message the server wrote, not the user.

    A sub-agent completion arrives as a headless turn seeded with the child's
    result. Both the persisted message and the live frame read this one
    function, so the chip a live client renders cannot drift from the one it
    renders after a reload.
    """
    if request.metadata.get("steer"):
        return "steer"
    return "subagent" if request.metadata.get("from_subagent") else None


class ChatService:
    def __init__(
        self,
        settings: Settings,
        data_source: DataSourceProtocol | None = None,
        request_registry: RequestRegistry | None = None,
        stream_buffer: StreamBuffer | None = None,
        on_title_updated: Callable[[str, str], None] | None = None,
        on_goal_changed: (
            Callable[[str, dict[str, object] | None], None] | None
        ) = None,
        on_plan_changed: Callable[[str, dict[str, Any]], None] | None = None,
        session_event_bus: Any | None = None,
    ) -> None:
        self._settings = settings
        self._request_registry = request_registry or RequestRegistry()
        self._stream_buffer = stream_buffer or StreamBuffer()
        self._request_registry.attach_buffer(self._stream_buffer)
        self._steer_inbox = SteerInbox()
        self._steer_kicks: set[str] = set()
        # Only explicit interrupts (this class) bump the mark; a user message
        # preempting a headless turn goes through the registry directly and
        # must not look like an interrupt to the loop handler.
        self._interrupt_marks: dict[str, int] = {}
        self._data_source = data_source
        self._on_title_updated = on_title_updated
        self._on_goal_changed = on_goal_changed
        self._on_plan_changed = on_plan_changed
        self._session_event_bus = session_event_bus
        from nova.server.goal_runner import GoalRunner

        goals = getattr(self._settings, "goals", None)
        self._goal_runner = GoalRunner(
            self,
            blocker_delays=getattr(
                goals, "blocker_recheck_seconds", (120.0, 300.0, 600.0)
            ),
            wait_poll_seconds=getattr(goals, "wait_poll_seconds", 5.0),
            wait_max_seconds=getattr(goals, "wait_max_seconds", 1800.0),
        )
        # The approval wait asks this per heartbeat whether a headless turn
        # is watched. Bound as a getter over the current registry (not the
        # instance) so tests that swap the registry keep working; the
        # approval manager is a process singleton, so one injection covers it.
        approval_module.APPROVAL_WATCHER = self._approval_is_watched
        self.session_service = SessionService(
            settings=settings,
            data_source=data_source,
            request_registry=self._request_registry,
            stream_buffer=self._stream_buffer,
        )

    @property
    def settings(self) -> Settings:
        return self._settings

    async def validate_regenerate(self, session_id: str) -> None:
        """Reject a regenerate request that cannot be served.

        Args:
            session_id: Session the client wants to re-run.

        Raises:
            HTTPException: 404 when the session is unknown, 400 when it has no
                user message to answer again.
        """
        route = await self.session_service.get_session_route(session_id)
        if route is None:
            raise HTTPException(
                status_code=404, detail=f"Session '{session_id}' not found"
            )
        messages = await self.session_service.list_messages(session_id)
        if not any(message.role == "user" for message in messages.items):
            raise HTTPException(
                status_code=400,
                detail="This session has no user message to regenerate.",
            )

    async def _active_workspace(self) -> str:
        """The workspace the tool axis is currently judging paths against.

        Read per approval rather than cached: the context is set once per turn
        from the session, so a long-lived service outlives several workspaces
        and a value captured at construction would name the wrong boundary.

        Returns:
            The workspace directory, or an empty string when none is active --
            which is the case where every path is undecidable, so the dialog
            shows that rather than showing nothing.
        """
        from nova.tools.workspace_context import get_active_workspace

        return get_active_workspace() or ""

    def update_settings(self, settings: Settings) -> None:
        """Swap in reloaded settings without discarding live streaming state.

        Config edits (add/update/delete provider or model) reload settings at
        runtime. Rebuilding the whole ChatService would drop the request
        registry, stream buffer and reaper, orphaning every in-flight parallel
        session (status/active/resume break, TTL eviction stops). Updating the
        settings in place keeps that runtime state intact.
        """
        self._settings = settings
        self.session_service.update_settings(settings)

    @property
    def session_event_bus(self) -> Any | None:
        """The app's session event bus, when wired (for plugin publishers)."""
        return self._session_event_bus

    @property
    def request_registry(self) -> RequestRegistry:
        return self._request_registry

    def _approval_is_watched(self, session_id: str) -> bool:
        """Whether *session_id*'s headless turn has a client following it.

        Args:
            session_id: The session owning the approval request.

        Returns:
            True when the registry holds an ACTIVE headless slot for it.
        """
        check = getattr(self._request_registry, "is_watched", None)
        if check is None:
            return False
        try:
            return bool(check(session_id))
        except Exception:
            log.debug("approval watch check failed for %s", session_id)
            return False

    @property
    def steer_inbox(self) -> SteerInbox:
        return self._steer_inbox

    @property
    def stream_buffer(self) -> StreamBuffer:
        return self._stream_buffer

    @property
    def goal_runner(self) -> GoalRunner:
        return self._goal_runner

    def notify_plan_changed(self, session_id: str, plan: dict[str, Any]) -> None:
        """Push a plan change for *session_id* through the wired callback.

        Args:
            session_id: Root session owning the plan.
            plan: The stored plan (``goal`` plus ``steps``).

        Returns:
            None. No-op when no callback is wired; a failing callback is
            logged and swallowed so it can never fail the caller.
        """
        callback = self._on_plan_changed
        if callback is None:
            return
        try:
            callback(session_id, plan)
        except Exception:
            log.warning("plan push failed for %s", session_id, exc_info=True)

    async def _get_data_source(self) -> DataSourceProtocol:
        if self._data_source is None:
            self._data_source = await get_default_data_source()
        return self._data_source

    def interrupt_mark(self, session_id: str) -> int:
        """Monotonic mark of the last successful explicit interrupt.

        Args:
            session_id: Session whose interrupt history is wanted.

        Returns:
            The mark from the most recent successful :meth:`interrupt`,
            or 0 when none has landed.
        """
        return self._interrupt_marks.get(session_id, 0)

    async def interrupt(self, session_id: str) -> bool:
        interrupted = await self._request_registry.interrupt(session_id)
        if interrupted:
            self._interrupt_marks[session_id] = time.monotonic_ns()
            try:
                self._stream_buffer.append(session_id, b'data: {"type":"abort"}\n\n')
            except Exception:
                log.exception("interrupt buffer append failed for %s", session_id)
            self._stream_buffer.mark_done(session_id)
        return interrupted

    async def steer(self, session_id: str, item: SteerItem) -> tuple[int, str]:
        """Queue a steer for *session_id* and kick a turn when it is idle.

        Args:
            session_id: Session the steer belongs to.
            item: The queued steer.

        Returns:
            The 1-based queue length after appending, and the item's id.

        Raises:
            SteerInboxFull: When the session already holds the maximum.
        """
        position = self._steer_inbox.enqueue(session_id, item)
        self._schedule_steer_kick(session_id)
        return position, item.id

    def cancel_steer(self, session_id: str, item_id: str) -> bool:
        """Drop an undelivered steer before the turn picks it up.

        Args:
            session_id: Session the steer belongs to.
            item_id: Id returned when the steer was accepted.

        Returns:
            True when the steer was still queued and has been removed.
        """
        return self._steer_inbox.remove(session_id, item_id)

    def _schedule_steer_kick(self, session_id: str) -> None:
        """Start a kick turn for *session_id*, unless one is already running.

        Args:
            session_id: Session whose inbox may hold undelivered steers.
        """
        if session_id in self._steer_kicks:
            return
        self._steer_kicks.add(session_id)
        task = asyncio.create_task(self._steer_turn_loop(session_id))
        task.add_done_callback(lambda _task: self._steer_kicks.discard(session_id))

    async def _steer_turn_loop(self, session_id: str) -> None:
        """Run queued steers as user turns until the inbox is empty.

        Args:
            session_id: Session whose inbox is drained into follow-up turns.
        """
        while self._steer_inbox.has_pending(session_id):
            if not await self._request_registry.try_register(session_id, _RESERVED):
                # A steer is a user turn: it preempts a headless turn but
                # never another user turn (which keeps the return path).
                if not await self._request_registry.interrupt_if_headless(session_id):
                    return
                await self._request_registry.wait_free(session_id)
                if not await self._request_registry.try_register(session_id, _RESERVED):
                    return
            items = self._steer_inbox.pop_all(session_id)
            if not items:
                await self._request_registry.mark_done(session_id)
                return
            data_source = await self._get_data_source()
            session = await data_source.get_session(session_id)
            if session is None:
                await self._request_registry.mark_done(session_id)
                return
            displays = [
                item.display_text if item.display_text is not None else item.message
                for item in items
            ]
            request = ChatRequest(
                session_id=session_id,
                message="\n\n".join(item.message for item in items),
                display_text=(
                    "\n\n".join(displays)
                    if any(item.display_text is not None for item in items)
                    else None
                ),
                attachments=[
                    attachment for item in items for attachment in item.attachments
                ],
                agent_key=session.get("agent_key") or "main",
                metadata={
                    "steer": True,
                    "steer_count": len(items),
                    "steer_ids": [item.id for item in items],
                },
            )
            try:
                async for _ in self.chat_stream_ai_sdk(request):
                    pass
            except Exception:
                log.exception("steer turn failed for %s", session_id)
                try:
                    await self._request_registry.mark_done(session_id)
                except Exception:
                    log.exception("steer cleanup mark_done failed for %s", session_id)
                return

    async def chat(self, request: ChatRequest) -> ChatResponse:
        session_id = request.session_id
        streamed: list[str] = []
        status: Literal["completed", "cancelled", "input_required", "error"] | None = (
            None
        )
        message = ""
        async for part in iter_parts(self.chat_stream_ai_sdk(request)):
            kind = part.get("type")
            if kind == "data-nova-session":
                data = part.get("data")
                if isinstance(data, dict):
                    session_id = data.get("sessionId") or session_id
                continue
            if kind == "text-delta":
                streamed.append(str(part.get("delta") or ""))
                continue
            if status is not None:
                continue
            if kind == "finish":
                status = "completed"
            elif kind == "abort":
                status = "cancelled"
            elif kind == "error":
                status = "error"
                message = str(part.get("errorText") or "")
            elif kind == "data-nova-input-required":
                status = "input_required"
                data = part.get("data")
                if isinstance(data, dict):
                    message = str(data.get("message") or "")
            # No early break on the terminal part: closing the generator here
            # would throw GeneratorExit into _chat_stream_turn before its
            # post-loop bookkeeping (mark_done, goal judge kickoff) runs.
            # The stream ends right after the terminal frame, so draining the
            # remaining parts costs nothing.
        if status is None:
            raise RuntimeError("Chat finished without a terminal event.")
        return ChatResponse(
            session_id=session_id,
            status=status,
            message=message or "".join(streamed),
        )

    async def chat_stream_ai_sdk(
        self,
        request: ChatRequest,
        *,
        is_sub_agent: bool = False,
        spawn_depth: int = 0,
        origin: str = "user",
    ) -> AsyncGenerator[bytes, None]:
        """Yield framed AI-SDK byte chunks via AISDKStreamAdapter.

        The single mapping path: every surface consumes these frames, so a new
        AgentEvent type is taught here once.

        Args:
            request: The chat request driving the turn.
            is_sub_agent: Whether this turn runs as a background sub-agent.
            spawn_depth: Delegation depth guard for sub-agent turns.
            origin: "user" for user and steer turns, "headless" for turns
                nobody is watching (auto-wake, scheduled, goal resume). A
                headless turn marks its approvals unattended so they expire
                instead of parking the slot forever.
        """
        # Set by value, not by token: an async generator can be closed from a
        # different context than the one that created it (a client disconnect
        # finalizes it elsewhere), and resetting a token there raises
        # "created in a different Context".
        previous = UNATTENDED.get()
        UNATTENDED.set(origin == "headless")
        try:
            async for chunk in self._chat_stream_turn(
                request,
                is_sub_agent=is_sub_agent,
                spawn_depth=spawn_depth,
                origin=origin,
            ):
                yield chunk
        finally:
            UNATTENDED.set(previous)

    async def _apply_goal_request(self, session_id: str, objective: str) -> None:
        """Store a ``/goal`` chat message as the session's active goal.

        Runs synchronously inside the turn so it lands before ``on_turn_end``.
        An invalid objective only warns; the user turn still runs.

        Args:
            session_id: Session the goal belongs to.
            objective: The raw user message carrying the goal.
        """
        try:
            data_source = await self._get_data_source()
            from nova.goal.contract import parse_contract_lines
            from nova.goal.service import GoalService

            cap = self._settings.goals.max_token_budget
            headline, contract = parse_contract_lines(objective)
            goal = await GoalService(data_source).set_objective(
                session_id,
                headline,
                token_budget=cap if cap > 0 else None,
                contract=contract,
            )
        except ValueError:
            log.warning("goal chat objective rejected for %s", session_id)
            return
        except Exception:
            log.warning("goal chat store failed for %s", session_id, exc_info=True)
            return
        try:
            self._goal_runner.arm(session_id)
        except Exception:
            log.warning("goal chat arm failed for %s", session_id, exc_info=True)
        callback = self._on_goal_changed
        if callback is None:
            return
        try:
            callback(session_id, goal.to_dict())
        except Exception:
            log.warning("goal chat push failed for %s", session_id, exc_info=True)

    async def _chat_stream_turn(
        self,
        request: ChatRequest,
        *,
        is_sub_agent: bool = False,
        spawn_depth: int = 0,
        origin: str = "user",
    ) -> AsyncGenerator[bytes, None]:
        """Drive one turn; split out so the UNATTENDED scope above stays flat."""
        # Budget pre-check before anything is armed or built: a refusal here
        # is terminal, so no frame is buffered and no agent is constructed.
        budget = getattr(self._settings, "budget", None)
        if budget is not None and (budget.daily_token_limit or budget.daily_cost_usd):
            from nova.server.budget_guard import check_daily_budget

            if origin == "user":
                entry = "chat"
            elif request.metadata.get("scheduled_run"):
                entry = "cron"
            else:
                entry = "headless"
            await check_daily_budget(
                self._settings, await self._get_data_source(), entry=entry
            )
        adapter = AISDKStreamAdapter(
            wake_variant=_injected_message_variant(request),
            wake_text=request.message,
            wake_count=int(request.metadata.get("steer_count") or 0),
            wake_ids=[str(item) for item in request.metadata.get("steer_ids") or []],
        )
        resolved_session_id = request.session_id
        fallback_sequence = 0
        goal_requested = bool(request.metadata.get("goal"))
        goal_applied = False
        # A new user turn answers (or abandons) the previous question batch.
        if resolved_session_id:
            get_pending_prompt_registry().clear_ask(resolved_session_id)
        # Arm this turn's boundary up front so a stale cursor-0 resume returns
        # only this turn even if the previous turn never marked done (e.g. it
        # errored or was cancelled, both of which skip mark_done below).
        turn_armed = False
        if resolved_session_id:
            self._stream_buffer.begin_turn(resolved_session_id)
            turn_armed = True
        if goal_requested and resolved_session_id and not goal_applied:
            await self._apply_goal_request(resolved_session_id, request.message)
            goal_applied = True
        try:
            # One-arg stubs replace this in tests; only forward kwargs on the
            # sub-agent path so the default path keeps the old call shape.
            if is_sub_agent:
                stream = self._agent_event_stream(
                    request,
                    is_sub_agent=is_sub_agent,
                    spawn_depth=spawn_depth,
                    origin=origin,
                )
            else:
                stream = self._agent_event_stream(request, origin=origin)
            async for event, data in stream:
                if event == AgentEvent.SESSION and data and not resolved_session_id:
                    resolved_session_id = (
                        data if isinstance(data, str) else resolved_session_id
                    )
                    if resolved_session_id and not turn_armed:
                        self._stream_buffer.begin_turn(resolved_session_id)
                        turn_armed = True
                if (
                    goal_requested
                    and not goal_applied
                    and resolved_session_id
                    and event == AgentEvent.SESSION
                ):
                    await self._apply_goal_request(resolved_session_id, request.message)
                    goal_applied = True
                for chunk in adapter.feed(event, data):
                    if resolved_session_id:
                        questions = _pending_questions(chunk)
                        if questions:
                            get_pending_prompt_registry().set_ask(
                                resolved_session_id, questions
                            )
                        if fallback_sequence:
                            self._stream_buffer.ensure_next(
                                resolved_session_id, fallback_sequence
                            )
                            fallback_sequence = 0
                        _, framed = self._stream_buffer.append(
                            resolved_session_id, chunk
                        )
                        yield framed
                    else:
                        fallback_sequence += 1
                        yield (
                            b"id: "
                            + str(fallback_sequence).encode("ascii")
                            + b"\n"
                            + chunk
                        )
        except Exception:
            if turn_armed and resolved_session_id:
                self._stream_buffer.abort_turn(resolved_session_id)
            raise
        if resolved_session_id:
            self._stream_buffer.mark_done(resolved_session_id)
            await self._request_registry.mark_done(resolved_session_id)
            # A steer queued after the loop's last poll but before DONE would
            # otherwise wait for the next user message; the kick starts its
            # turn now that the slot is free.
            self._schedule_steer_kick(resolved_session_id)
            if not is_sub_agent and origin in ("user", "headless"):
                self._goal_runner.on_turn_end(resolved_session_id, origin)

    async def _agent_event_stream(
        self,
        request: ChatRequest,
        *,
        is_sub_agent: bool = False,
        spawn_depth: int = 0,
        origin: str = "user",
    ) -> AsyncGenerator[AgentEventFrame, None]:
        workspace_dir = normalize_workspace_dir(request.workspace_dir)
        project_id = request.project_id
        if project_id and not workspace_dir:
            project = await ProjectService(self._data_source).get_project(project_id)
            if project and project.get("path"):
                workspace_dir = project["path"]
        agent: ChatAgent = await build_agent(
            agent_key=request.agent_key,
            provider=request.provider,
            model=request.model,
            is_new_session=not request.session_id,
            on_title_updated=self._on_title_updated,
            session_id=request.session_id,
            reasoning_effort=request.reasoning_effort,
            permission_mode=request.permission_mode,
            max_turns=request.max_turns,
            temperature=getattr(request, "temperature", None),
            is_sub_agent=is_sub_agent,
            depth=spawn_depth,
            poll_inbox=self._steer_inbox.drain,
            workspace_dir=workspace_dir,
        )
        register_key = request.session_id
        if register_key:
            await self._request_registry.register(register_key, agent, origin=origin)
        attachment_dicts = [att.model_dump() for att in request.attachments]
        message_variant = _injected_message_variant(request)
        regenerate = bool(getattr(request, "regenerate", False))
        extra: dict[str, Any] = {"regenerate": True} if regenerate else {}
        early_interrupt_checked = False
        try:
            async for event, data in agent.chat_stream(
                request.message,
                session_id=request.session_id,
                attachments=attachment_dicts,
                workspace_dir=workspace_dir,
                project_id=project_id,
                message_variant=message_variant,
                display_text=request.display_text,
                **extra,
            ):
                if event == AgentEvent.SESSION and data and not register_key:
                    register_key = data
                    await self._request_registry.register(
                        register_key, agent, origin=origin
                    )
                if register_key and not early_interrupt_checked:
                    # The turn's start has reset the agent's abort event by now,
                    # so a cancel that arrived while the Agent was still being
                    # built is applied here instead of being erased by that reset.
                    early_interrupt_checked = True
                    if await self._request_registry.take_pending_interrupt(
                        register_key
                    ):
                        agent.interrupt()
                if register_key:
                    # A slot with no activity signal is indistinguishable from an
                    # abandoned one, and the reaper would drop a turn that is
                    # still producing frames.
                    self._request_registry.note_activity(register_key)
                yield event, data
        finally:
            if register_key:
                await self._request_registry.mark_done(register_key)
