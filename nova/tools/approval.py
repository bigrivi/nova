from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from contextvars import ContextVar
from dataclasses import dataclass

from nova.audit import record_audit


def _active_workspace() -> str | None:
    """The workspace of the turn running in this task, or None.

    Imported lazily: `workspace_context` is a tool-layer leaf, and this module is
    imported by the approval API as well, where no workspace is in scope.
    """
    from nova.tools.workspace_context import get_active_workspace

    return get_active_workspace()


log = logging.getLogger(__name__)


#: Seconds an unattended (headless) turn waits for an approval before the
#: approval is refused. Deliberately a constant, not a setting: nobody is
#: watching to tune it, and an unanswered prompt must not hold the turn open
#: until the 30-minute slot reaper finds it.
UNATTENDED_APPROVAL_TIMEOUT: float = 60.0

#: True while the current task belongs to a headless turn (auto-wake /
#: scheduled / goal resume). Set by ``ChatService.chat_stream_ai_sdk`` when
#: the turn's origin is "headless"; tool calls run in child tasks of that
#: turn, so the value is inherited the same way ``checkpoints._pending_edits``
#: is. Defaults to False: an attended turn waits for the user indefinitely.
UNATTENDED: ContextVar[bool] = ContextVar("nova-unattended-approval", default=False)

#: Decides whether *session_id* currently has a client following its turn.
#: Injected once by the server at startup (see ``ChatService``); None means
#: no watcher, and every wait falls back to the old rule of counting the
#: whole wait as unwatched. Tests patch this to script watched/unwatched.
APPROVAL_WATCHER: Callable[[str], bool] | None = None

#: How long a headless approval may wait while a client follows the turn.
#: A terminal left open with nobody in front of it must still not hold the
#: turn forever, so a watched prompt expires too -- only much later.
WATCHED_APPROVAL_TIMEOUT: float = 180.0


@dataclass
class ApprovalRequest:
    id: str
    command: str
    description: str
    approved: bool | None = None
    session_id: str = ""
    # Which rule asked. This is what a grant is recorded against, so it must be
    # the rule's identity and not the command text -- see ApprovalManager.
    rule: str = ""
    # Which command family within that rule, e.g. "git push *". Empty when the
    # line could not be read into families, which is also what makes the grant
    # cover the whole rule.
    family: str = ""
    # Which inline script within that family. Empty when the line carries no
    # readable `-c` literal, which is also what makes the grant cover the whole
    # family.
    digest: str = ""
    # Where the approval was asked. A remembered one is saved against this
    # workspace, never against the session or the whole installation.
    workspace: str = ""
    # Presentation fields carried by the live event but not needed by the
    # manager until a client asks for the pending list.
    tool_name: str = ""
    target: str = ""
    dangerous: bool = False

    # There were ``created_at``/``expires_at`` fields and a ``default_timeout=60``
    # here. Nothing ever read them: ``wait_with_heartbeat`` waits on an
    # ``asyncio.Event`` and has no deadline, so ``timeout=0`` only *appeared* to mean
    # "wait forever" because ``0 or 60`` picked the default and the default was
    # never applied. The code implied a timeout that did not exist, and
    # ``timeout=0`` read as deliberate while being an accident of `or``.
    #
    # Removing it is also the correct behaviour for an attended turn, not
    # a retreat: an approval the user did not answer should wait, not expire.
    # A timeout there would silently deny commands the user was still reading.
    #
    # An unattended turn is the exception: nobody may be watching to
    # answer, so its approvals expire instead of parking the slot until the
    # 30-minute reaper evicts it. "Nobody watching" is judged per heartbeat
    # in `wait_with_heartbeat` via APPROVAL_WATCHER, not stamped at creation:
    # a goal turn that starts unwatched can still be answered once the user
    # opens the terminal. Refusing the one tool lets the turn finish; waiting
    # would hold the slot until the reaper evicts it.


class ApprovalManager:
    """Tracks pending approvals and the grants made from them.

    A grant names a *rule*, a *command family* and an *inline script*, never a
    command. The earliest version stored the command text, which made "always
    allow" inert for exactly the commands that most need it: an agent that
    interpolates a URL, a timestamp or a temp path never repeats itself, so the
    stored string was never seen again.

    The rule alone is too wide in the other direction. One rule can cover commands
    that are not interchangeable -- `git force push` and `git clean -fd` are both
    "destructive git" but a user allowing one has not agreed to the other -- so
    the family narrows it to the command the user actually saw. The prefix table
    behind the family comes from OpenCode's, which encodes the same convention:
    `git push` and `git checkout` are different commands however alike their
    rules are.

    The family is still not exact for a piped interpreter, because a family names
    a program and not what the program is told to do. `curl … | python3 -c
    "exec(sys.stdin.read())"` and a base64 loader are both `curl * python3 *` under
    the same rule, so a grant for the first used to authorise the second -- the
    user approving something they never saw. The digest narrows the key to the
    script that was read, and it is the third part because the script is the only
    part that comes from the command text rather than from a table of conventions.

    Each level is optional and each level absent is wider, never narrower: no rule
    means nothing to match, no family means the whole rule, no digest means the
    whole family. A request that cannot fill one of them therefore still works
    rather than becoming unrememberable, and a grant recorded without a digest
    keeps exactly the width it always had.

    Grants live in memory for the life of the process, so widening the key only
    costs approvals made earlier in the same run. There is nothing to migrate.
    """

    def __init__(self) -> None:
        self._pending: dict[str, ApprovalRequest] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._grants: dict[str, set[tuple[str, str, str]]] = {}
        #: workspace path -> grants loaded from disk (or written this run).
        self._persisted: dict[str, set[tuple[str, str, str]]] = {}
        #: req_id -> monotonic start of the current unwatched stretch for an
        #: approval created by an unattended turn. Absent while the turn is
        #: watched (or attended, which never expires): reappearing means the
        #: client looked away again, and the countdown restarts from zero.
        self._deadlines: dict[str, float] = {}
        #: req_id -> whether the turn was unattended when the request was
        #: made. Read here, not in `wait_with_heartbeat`: the wait may run in
        #: another task where the UNATTENDED ContextVar no longer applies.
        self._unattended: dict[str, bool] = {}

    def pre_request(
        self,
        command: str,
        description: str = "",
        session_id: str = "",
        rule: str = "",
        family: str = "",
        digest: str = "",
        tool_name: str = "",
        target: str = "",
        dangerous: bool = False,
    ) -> str:
        """Create a pending approval request and return its id (non-blocking).

        Returns "" when the session already holds a grant covering this *rule*,
        *family* and *digest*. With no rule supplied there is nothing to match on,
        so the command is always asked -- that path is the tool asserting a danger
        without naming the rule, and guessing which rule it meant would silently
        widen the grant.

        A grant stored with no family covers every command under its rule. That is
        deliberate, and it is the wide direction: it only happens when the command
        line could not be read into a family, where a grant too wide costs one
        prompt and a family that does not match costs a grant that silently never
        applies.

        A grant stored with a digest does **not** answer for a command whose own
        digest is absent. That is the opposite of the family rule above, and it is
        deliberate. The family is unreadable only for a line the grammar could not
        parse, which is rare, whereas an absent digest is the ordinary case for
        every command carrying no inline script. Letting a script-specific approval
        cover one of those would run `python3 -m http.server` on the strength of
        someone having read an unrelated `-c` script.

        The request never expires. Waiting is the point: an unanswered prompt
        should hold the turn open, not quietly deny the command.
        """
        if rule and self._granted(rule, family, digest, session_id):
            return ""

        req_id = uuid.uuid4().hex[:12]
        req = ApprovalRequest(
            id=req_id,
            command=command,
            description=description,
            session_id=session_id,
            rule=rule,
            family=family,
            digest=digest,
            # Captured here, in the turn's task, because `resolve` runs on the
            # HTTP side where no workspace is in scope.
            workspace=_active_workspace() or "",
            tool_name=tool_name,
            target=target,
            dangerous=dangerous,
        )
        self._pending[req_id] = req
        self._events[req_id] = asyncio.Event()
        # Stamped here, in the turn's task: `wait_with_heartbeat` may run in
        # another task where the UNATTENDED ContextVar no longer applies.
        self._unattended[req_id] = UNATTENDED.get()
        record_audit(
            "approval.requested",
            action=req.rule or "approval",
            resource=req.tool_name or req.rule or "tool",
            outcome="pending",
            metadata={
                "request_id": req_id,
                "session_id": session_id,
                "dangerous": dangerous,
            },
        )
        return req_id

    def _granted(self, rule: str, family: str, digest: str, session_id: str) -> bool:
        """Whether the session holds a grant covering this rule, family and script.

        The two narrowing parts match on equality or absence *on the granted side
        only*, so a grant made without them keeps the width it had. Requiring a
        digest to be present on both sides would invalidate every existing grant on
        its first use, which is the opposite failure: a user who approved something
        would be asked again for the identical command.
        """
        for granted in list(self._grants.get(session_id, ())) + list(
            self._workspace_grants()
        ):
            granted_rule, granted_family, granted_digest = granted
            if granted_rule != rule:
                continue
            if granted_family and family and granted_family != family:
                continue
            # Asymmetric on purpose, and the asymmetry is the whole reason this
            # level exists. `granted_digest and granted_digest != digest` rather
            # than the family shape above: a grant that names a script covers that
            # script and nothing else, including nothing at all.
            #
            # The family clause tolerates a missing family on either side because
            # a missing *family* means the grammar could not read the line, which
            # is rare. A missing *digest* is the ordinary shape of every command
            # with no inline script, so tolerating it would let one approved `-c`
            # script authorise `python3 -m http.server`.
            #
            # The reverse stays wide: a grant recorded without a digest -- one made
            # before this level existed, or for a command with no script -- still
            # covers the family, which is what it always did.
            if granted_digest and granted_digest != digest:
                continue
            return True
        return False

    def is_granted(self, rule: str, family: str, digest: str, session_id: str) -> bool:
        """Whether *session_id* already approved this exact shape.

        The public half of :meth:`_granted`, for callers that must decide
        without creating a request. ``dontAsk`` mode is the one that needs it:
        refusing a command a human approved minutes earlier in the same session
        would be the mode forgetting the answer it was given, and a grant is the
        only record of a human decision this process holds.
        """
        return self._granted(rule, family, digest, session_id)

    async def wait_with_heartbeat(
        self,
        req_id: str,
        heartbeat_interval: int = 15,
        abort_event: asyncio.Event | None = None,
    ) -> AsyncGenerator[bool | None, None]:
        """Async generator: yields None for each heartbeat tick,
        then yields True if approved, False if rejected.

        An approval created by an unattended turn (see UNATTENDED) yields
        False instead of waiting forever, but only while nobody watches the
        turn: each tick asks APPROVAL_WATCHER whether a client currently
        follows the session. A watched stretch clears the unwatched
        countdown; an unwatched stretch counts towards
        UNATTENDED_APPROVAL_TIMEOUT; a watched wait still ends at
        WATCHED_APPROVAL_TIMEOUT so an open-but-abandoned terminal cannot
        hold the turn forever.

        Args:
            req_id: The request to wait on.
            heartbeat_interval: Seconds between heartbeat ticks.
            abort_event: Set to stop waiting. The generator then ends without a
                verdict, which sends the caller's turn down its cancellation
                path. A wait that ignored this held the turn open forever: the
                prompt was gone, nobody could answer it, and nothing else could
                end the round.

        Yields:
            None once per heartbeat, then the verdict.
        """
        if not req_id:
            yield True
            return
        event = self._events.get(req_id)
        if event is None:
            yield False
            return
        unattended = self._unattended.get(req_id, False)
        pending = self._pending.get(req_id)
        session_id = pending.session_id if pending is not None else ""
        started = time.monotonic()
        # One waiter each, awaited repeatedly: `event.wait()` completes once and
        # stays complete, so the loop re-checks the same finished task. Creating
        # a fresh task per tick would leak one per heartbeat.
        verdict_task = asyncio.ensure_future(event.wait())
        abort_task = (
            asyncio.ensure_future(abort_event.wait())
            if abort_event is not None
            else None
        )
        try:
            while True:
                now = time.monotonic()
                timeout: float = float(heartbeat_interval)
                if unattended:
                    if _is_watched(session_id):
                        # Someone is looking: drop the unwatched stretch so a
                        # later look-away starts its countdown from zero.
                        self._deadlines.pop(req_id, None)
                        # Wake promptly on the watched cap, not a tick later.
                        timeout = max(
                            0.0, min(timeout, WATCHED_APPROVAL_TIMEOUT - (now - started))
                        )
                    else:
                        unwatched_since = self._deadlines.setdefault(req_id, now)
                        timeout = max(
                            0.0,
                            min(
                                timeout,
                                UNATTENDED_APPROVAL_TIMEOUT - (now - unwatched_since),
                            ),
                        )
                waiters: set[asyncio.Task[bool]] = {verdict_task}
                if abort_task is not None:
                    waiters.add(abort_task)
                done, _ = await asyncio.wait(
                    waiters,
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if abort_task is not None and abort_task in done:
                    return
                if verdict_task not in done:
                    if unattended and self._expired(req_id, session_id, started):
                        # Unattended only: refuse this one tool, not the turn.
                        # The abort path above ends the round with no verdict;
                        # here there is a verdict (False), and abort_event is
                        # deliberately left alone so the turn keeps running.
                        self._discard(req_id)
                        log.error(
                            "approval %s expired with nobody watching; refusing",
                            req_id,
                        )
                        yield False
                        return
                    yield None
                    continue
                req = self._pending.get(req_id)
                if req is None or req.approved is None:
                    continue
                # Drop it before yielding, not only in `finally`. A consumer that
                # `break`s out of the loop leaves the generator suspended, so the
                # `finally` waits on garbage collection -- and "a second resolve
                # returns False" is what makes a replayed approve a 404 at the
                # endpoint. Relying on refcounts for that is not a guarantee.
                self._discard(req_id)
                yield req.approved
                return
        finally:
            _settle(verdict_task)
            _settle(abort_task)
            # Covers the abandoned case: the consumer walked away without a
            # verdict, and the abort case, where the prompt is no longer sayable.
            self._discard(req_id)

    def _expired(self, req_id: str, session_id: str, started: float) -> bool:
        """Whether an unattended approval has run out of waiting time.

        Re-checked after each tick because the watcher may have flipped while
        the wait slept. A watched tick both clears the unwatched stretch and
        measures the whole wait against the watched cap.

        Args:
            req_id: The request being waited on.
            session_id: Its owning session, for the watcher.
            started: Monotonic start of the wait.

        Returns:
            True when the approval must now be refused.
        """
        now = time.monotonic()
        if _is_watched(session_id):
            self._deadlines.pop(req_id, None)
            return now - started >= WATCHED_APPROVAL_TIMEOUT
        unwatched_since = self._deadlines.get(req_id)
        if unwatched_since is None:
            self._deadlines[req_id] = now
            return False
        return now - unwatched_since >= UNATTENDED_APPROVAL_TIMEOUT

    def _discard(self, req_id: str) -> None:
        self._pending.pop(req_id, None)
        self._events.pop(req_id, None)
        self._deadlines.pop(req_id, None)
        self._unattended.pop(req_id, None)

    def get_session_id_for_request(self, request_id: str) -> str | None:
        """Return the owning session_id for a pending approval request.

        Returns None when the request_id is unknown or already consumed.
        Used by POST /api/chat/approve to enforce session binding:
        a request_id may only be resolved from its owning session_id,
        otherwise the endpoint answers 404.
        """
        approval_request = self._pending.get(request_id)
        if approval_request is None:
            return None
        return approval_request.session_id

    def resolve(self, req_id: str, approved: bool, remember: bool = False) -> bool:
        req = self._pending.get(req_id)
        if req is None:
            return False
        req.approved = approved
        if approved and remember and req.rule and req.session_id:
            self._grant(req.rule, req.family, req.digest, req.session_id)
            self._persist(req)
        record_audit(
            "approval.resolved",
            action=req.rule or "approval",
            resource=req.tool_name or req.rule or "tool",
            outcome="allowed" if approved else "denied",
            metadata={
                "request_id": req_id,
                "session_id": req.session_id,
                "remember": bool(approved and remember),
                "dangerous": req.dangerous,
            },
        )
        event = self._events.get(req_id)
        if event:
            event.set()
        return True

    def _grant(self, rule: str, family: str, digest: str, session_id: str) -> None:
        self._grants.setdefault(session_id, set()).add((rule, family, digest))

    def _workspace_grants(self) -> set[tuple[str, str, str]]:
        """Grants saved for the workspace this turn runs in.

        Read once per workspace and cached: they are only written by this
        process, and an edit made outside it takes effect on the next start.
        """
        from nova.tools.grants import load

        workspace = _active_workspace()
        if not workspace:
            return set()
        cached = self._persisted.get(workspace)
        if cached is None:
            cached = load(workspace)
            self._persisted[workspace] = cached
        return cached

    def _persist(self, req: ApprovalRequest) -> None:
        """Write a remembered approval to the workspace's grant file."""
        from nova.tools.grants import add

        if not req.workspace:
            return
        add(req.workspace, req.rule, req.family, req.digest)
        self._persisted.setdefault(req.workspace, set()).add(
            (req.rule, req.family, req.digest)
        )

    def add_to_allowlist(
        self, rule: str, session_id: str = "", family: str = "", digest: str = ""
    ) -> None:
        """Grant *rule* (optionally narrowed to *family* and *script*) directly.

        A grant with no session is dropped rather than filed under the empty
        string. ``ToolInvoker`` falls back to ``""`` when it cannot resolve a
        session, so storing it there would make every id-less context share one
        set of grants -- and an approval the user gave in one turn would silently
        authorise the same rule in another. Losing the grant only costs a repeat
        prompt; the alternative widens an authorisation the user never scoped.
        """
        if rule and session_id:
            self._grant(rule, family, digest, session_id)

    def allowlist_for(self, session_id: str) -> set[tuple[str, str, str]]:
        """The (rule, family, digest) triples granted to *session_id*."""
        return set(self._grants.get(session_id, ()))

    def get_pending(self) -> list[ApprovalRequest]:
        return [r for r in self._pending.values() if r.approved is None]

    def pending_payload(self, session_id: str) -> list[dict[str, object]]:
        """A pending request in the same shape as the live SSE frame.

        The dialog renders both paths, so a request recovered after a restart
        must carry the fields the live frame carries (family, script scope,
        danger). ``rememberable`` is the rule's presence: the tool layer clears
        the rule when a reviewer declined or a credential rule forbids it.
        """
        return [
            {
                "sessionId": request.session_id,
                "requestId": request.id,
                "command": request.command,
                "description": request.description,
                "toolName": request.tool_name,
                "rememberable": bool(request.rule),
                "family": request.family,
                "target": request.target,
                "scriptScoped": bool(request.digest),
                "dangerous": request.dangerous,
                "workspace": request.workspace,
            }
            for request in self.get_pending()
            if request.session_id == session_id
        ]

    def pending_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for request in self.get_pending():
            if request.session_id:
                counts[request.session_id] = counts.get(request.session_id, 0) + 1
        return counts


_manager: ApprovalManager | None = None


def _is_watched(session_id: str) -> bool:
    """Whether a client currently follows *session_id*'s turn.

    The APPROVAL_WATCHER is injected by the server; without one every wait
    counts as unwatched, which is the old behaviour for unattended batches.
    A watcher that raises answers False: a broken signal must fail towards
    refusing, not towards holding the turn open.

    Args:
        session_id: The session owning the approval request.

    Returns:
        True when someone is watching and the wait should not count down.
    """
    if not session_id or APPROVAL_WATCHER is None:
        return False
    try:
        return bool(APPROVAL_WATCHER(session_id))
    except Exception:
        log.debug("approval watcher failed for %s", session_id, exc_info=True)
        return False


def _settle(task: asyncio.Task[bool] | None) -> None:
    """Drop a waiter without leaving an unread exception or a stray task.

    Same rule as ``stream_read._settle``: a finished task that nobody reads
    reports "exception was never retrieved" at collection, and a cancel that is
    never awaited leaves a task pending into the next loop iteration.

    Args:
        task: The waiter to drop, or None.
    """
    if task is None:
        return
    if task.done():
        _retrieve(task)
        return
    task.cancel()
    task.add_done_callback(_retrieve)


def _retrieve(task: asyncio.Task[bool]) -> None:
    """Read a finished waiter's outcome so it is never reported as unread."""
    if task.cancelled():
        return
    try:
        task.exception()
    except Exception:
        log.debug("approval waiter raised", exc_info=True)


def get_approval_manager() -> ApprovalManager:
    global _manager
    if _manager is None:
        _manager = ApprovalManager()
    return _manager
