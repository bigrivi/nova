"""Goal state machine with persistence, no network calls."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from nova.goal.contract import GoalContract, contract_from_dict

if TYPE_CHECKING:
    from nova.db import DataSourceProtocol

log = logging.getLogger(__name__)

MAX_OBJECTIVE = 4000
DEFAULT_MAX_ROUNDS = 50
MAX_GATES = 10
MAX_GATE_COMMAND = 2000
GATE_TAIL_LIMIT = 3000

RESTART_REASON = "The server restarted while the goal was active"

_boot_id: str | None = None


def get_boot_id() -> str:
    """Return the id of this server process, creating it on first use."""
    global _boot_id
    if _boot_id is None:
        _boot_id = uuid.uuid4().hex
    return _boot_id


@dataclass(frozen=True)
class GoalGate:
    """One deterministic check that runs before the reviewer judges a round.

    Gates fail without spending a judge call; the runner retries them across
    rounds and pauses the goal once one exhausts its own retry budget.
    """

    command: str
    timeout_seconds: int = 300
    max_retries: int = 3
    attempts: int = 0
    last_exit_code: int | None = None
    last_output_tail: str = ""

    def to_dict(self) -> dict[str, object]:
        """Return the JSON shape the HTTP and TUI lanes share."""
        return {
            "command": self.command,
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "attempts": self.attempts,
            "last_exit_code": self.last_exit_code,
            "last_output_tail": self.last_output_tail,
        }


@dataclass(frozen=True)
class Goal:
    """One session's goal; ``root_session_id`` stays internal."""

    root_session_id: str
    id: str
    objective: str
    status: str
    reason: str
    rounds: int
    max_rounds: int
    stalls: int
    boot: str
    last_turn_at: int
    updated_at: int
    token_budget: int | None = None
    tokens_used: int = 0
    parse_failures: int = 0
    transport_failures: int = 0
    gates: tuple[GoalGate, ...] = ()
    contract: GoalContract = field(default_factory=GoalContract)
    waiting_on_pid: int | None = None
    waiting_on_session: str | None = None
    waiting_until: int = 0
    waiting_reason: str = ""
    waiting_since: int = 0
    blocker_checks: int = 0
    next_blocker_check_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON shape the HTTP and frontend lanes share."""
        return {
            "id": self.id,
            "objective": self.objective,
            "status": self.status,
            "reason": self.reason,
            "rounds": self.rounds,
            "max_rounds": self.max_rounds,
            "stalls": self.stalls,
            "updated_at": self.updated_at,
            "token_budget": self.token_budget,
            "tokens_used": self.tokens_used,
            "parse_failures": self.parse_failures,
            "transport_failures": self.transport_failures,
            "gates": [gate.to_dict() for gate in self.gates],
            "contract": self.contract.to_dict(),
            "waiting_on_pid": self.waiting_on_pid,
            "waiting_on_session": self.waiting_on_session,
            "waiting_until": self.waiting_until,
            "waiting_reason": self.waiting_reason,
            "waiting_since": self.waiting_since,
            "blocker_checks": self.blocker_checks,
            "next_blocker_check_at": self.next_blocker_check_at,
        }


def _parse_gates(raw: object) -> tuple[GoalGate, ...]:
    """Parse stored gates, tolerating a JSON string or a decoded list."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        if not raw.strip():
            return ()
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            log.warning("goal gates payload is not valid JSON; dropping it")
            return ()
    if not isinstance(raw, list):
        return ()
    gates: list[GoalGate] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        command = item.get("command")
        if not isinstance(command, str) or not command.strip():
            continue
        timeout = item.get("timeout_seconds", 300)
        retries = item.get("max_retries", 3)
        attempts = item.get("attempts", 0)
        exit_code = item.get("last_exit_code")
        tail = item.get("last_output_tail", "")
        gates.append(
            GoalGate(
                command=command,
                timeout_seconds=timeout
                if isinstance(timeout, int) and not isinstance(timeout, bool)
                and timeout > 0
                else 300,
                max_retries=retries
                if isinstance(retries, int) and not isinstance(retries, bool)
                and retries > 0
                else 3,
                attempts=attempts
                if isinstance(attempts, int)
                and not isinstance(attempts, bool)
                and attempts >= 0
                else 0,
                last_exit_code=exit_code
                if isinstance(exit_code, int)
                and not isinstance(exit_code, bool)
                else None,
                last_output_tail=tail if isinstance(tail, str) else "",
            )
        )
    return tuple(gates)


def _validate_gate_commands(commands: Iterable[str]) -> tuple[GoalGate, ...]:
    """Build gates from raw commands, rejecting blank, long, or many ones.

    Raises:
        ValueError: When a command is empty, over the limit, or the list
            holds more than MAX_GATES entries.
    """
    gates: list[GoalGate] = []
    for command in commands:
        if not isinstance(command, str) or not command.strip():
            raise ValueError("A goal gate command must not be empty.")
        if len(command) > MAX_GATE_COMMAND:
            raise ValueError(
                f"A goal gate command is limited to {MAX_GATE_COMMAND} "
                f"characters (got {len(command)})."
            )
        gates.append(GoalGate(command=command.strip()))
    if len(gates) > MAX_GATES:
        raise ValueError(
            f"A goal holds at most {MAX_GATES} gates (got {len(gates)})."
        )
    return tuple(gates)


def _parse_contract(raw: object) -> GoalContract:
    """Parse a stored contract, tolerating a JSON string or a decoded dict."""
    if raw is None:
        return GoalContract()
    if isinstance(raw, str):
        if not raw.strip():
            return GoalContract()
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            log.warning("goal contract payload is not valid JSON; dropping it")
            return GoalContract()
    if not isinstance(raw, dict):
        return GoalContract()
    try:
        return contract_from_dict(raw)
    except ValueError:
        log.warning("goal contract payload is invalid; dropping it")
        return GoalContract()


def _from_record(record: dict[str, Any]) -> Goal:
    """Build a Goal from a repository row."""
    raw_pid = record.get("waiting_on_pid")
    raw_session = record.get("waiting_on_session")
    return Goal(
        root_session_id=str(record["root_session_id"]),
        id=str(record["goal_id"]),
        objective=str(record["objective"]),
        status=str(record["status"]),
        reason=str(record.get("reason", "")),
        rounds=int(record.get("rounds", 0)),
        max_rounds=int(record.get("max_rounds", DEFAULT_MAX_ROUNDS)),
        stalls=int(record.get("stalls", 0)),
        boot=str(record.get("boot", "")),
        last_turn_at=int(record.get("last_turn_at", 0)),
        updated_at=int(record["updated_at"]),
        token_budget=(
            int(record["token_budget"])
            if record.get("token_budget") is not None
            else None
        ),
        tokens_used=int(record.get("tokens_used", 0)),
        parse_failures=int(record.get("parse_failures", 0)),
        transport_failures=int(record.get("transport_failures", 0)),
        gates=_parse_gates(record.get("gates")),
        contract=_parse_contract(record.get("contract")),
        waiting_on_pid=(
            int(raw_pid)
            if isinstance(raw_pid, int) and not isinstance(raw_pid, bool)
            else None
        ),
        waiting_on_session=(
            str(raw_session)
            if isinstance(raw_session, str) and raw_session
            else None
        ),
        waiting_until=int(record.get("waiting_until", 0)),
        waiting_reason=str(record.get("waiting_reason", "")),
        waiting_since=int(record.get("waiting_since", 0)),
        blocker_checks=int(record.get("blocker_checks", 0)),
        next_blocker_check_at=int(record.get("next_blocker_check_at", 0)),
    )


def _to_record(goal: Goal) -> dict[str, Any]:
    """Build a repository row from a Goal."""
    return {
        "root_session_id": goal.root_session_id,
        "goal_id": goal.id,
        "objective": goal.objective,
        "status": goal.status,
        "reason": goal.reason,
        "rounds": goal.rounds,
        "max_rounds": goal.max_rounds,
        "stalls": goal.stalls,
        "boot": goal.boot,
        "last_turn_at": goal.last_turn_at,
        "updated_at": goal.updated_at,
        "token_budget": goal.token_budget,
        "tokens_used": goal.tokens_used,
        "parse_failures": goal.parse_failures,
        "transport_failures": goal.transport_failures,
        "gates": json.dumps([gate.to_dict() for gate in goal.gates]),
        "contract": json.dumps(goal.contract.to_dict()),
        "waiting_on_pid": goal.waiting_on_pid,
        "waiting_on_session": goal.waiting_on_session or "",
        "waiting_until": goal.waiting_until,
        "waiting_reason": goal.waiting_reason,
        "waiting_since": goal.waiting_since,
        "blocker_checks": goal.blocker_checks,
        "next_blocker_check_at": goal.next_blocker_check_at,
    }


async def _resolve_root(data_source: DataSourceProtocol, session_id: str) -> str:
    """Walk the ``parent_id`` chain to the root session id.

    Children share their root's goal. A broken link or a cycle stops the
    walk at the last id seen.
    """
    root_id = session_id
    seen = {root_id}
    parent_id: str | None = None
    try:
        row = await data_source.get_session(session_id)
    except Exception:
        log.warning("goal root walk could not read session", exc_info=True)
        return root_id
    if row is None:
        return root_id
    parent_id = row.get("parent_id")
    while parent_id and parent_id not in seen:
        seen.add(parent_id)
        try:
            row = await data_source.get_session(parent_id)
        except Exception:
            log.warning("goal root walk could not read parent", exc_info=True)
            break
        if row is None:
            break
        root_id = row["id"]
        parent_id = row.get("parent_id")
    return root_id


class GoalService:
    """Persisted goal state machine for sessions."""

    def __init__(self, data_source: DataSourceProtocol) -> None:
        self._data_source = data_source

    async def get(self, session_id: str) -> Goal | None:
        """Return the goal for *session_id*'s tree, or None.

        Args:
            session_id: Any session in the tree; children read the root's goal.

        Returns:
            The goal, or None when the tree has none.
        """
        root_id = await _resolve_root(self._data_source, session_id)
        record = await self._data_source.get_goal(root_id)
        return _from_record(record) if record is not None else None

    async def set_objective(
        self,
        session_id: str,
        objective: str,
        max_rounds: int | None = None,
        token_budget: int | None = None,
        gates: Iterable[str] | None = None,
        contract: GoalContract | Mapping[str, object] | None = None,
    ) -> Goal:
        """Replace the tree's goal with a fresh active one.

        Args:
            session_id: Any session in the tree.
            objective: What the loop works toward; limited to 4000 characters.
            max_rounds: Round budget; defaults to 50.
            token_budget: Token budget; None means unlimited.
            gates: Shell checks that must pass before each judge round;
                at most 10, each non-empty and within 2000 characters.
            contract: Completion contract, or a dict of its five fields.

        Returns:
            The new goal.

        Raises:
            ValueError: When the objective is empty or over the limit, when
                the token budget is not a positive integer, when a gate
                command is blank, too long, or too many, or when the contract
                holds an unknown field, a non-string, or an overlong value.
        """
        text = objective.strip()
        if not text:
            raise ValueError("A goal objective must not be empty.")
        if len(text) > MAX_OBJECTIVE:
            raise ValueError(
                f"A goal objective is limited to {MAX_OBJECTIVE} characters "
                f"(got {len(text)})."
            )
        if token_budget is not None and (
            isinstance(token_budget, bool) or token_budget <= 0
        ):
            raise ValueError("token_budget must be a positive integer.")
        parsed_gates = _validate_gate_commands(gates) if gates is not None else ()
        parsed_contract = (
            contract_from_dict(contract)
            if isinstance(contract, Mapping)
            else (contract if contract is not None else GoalContract())
        )
        root_id = await _resolve_root(self._data_source, session_id)
        now = int(time.time() * 1000)
        goal = Goal(
            root_session_id=root_id,
            id=uuid.uuid4().hex,
            objective=text,
            status="active",
            reason="",
            rounds=0,
            max_rounds=max_rounds or DEFAULT_MAX_ROUNDS,
            stalls=0,
            boot=get_boot_id(),
            # Start the clock now: tools from earlier sessions predate the
            # goal and must not count as progress for its first round.
            last_turn_at=now,
            updated_at=now,
            token_budget=token_budget,
            tokens_used=0,
            parse_failures=0,
            transport_failures=0,
            gates=parsed_gates,
            contract=parsed_contract,
        )
        await self._data_source.save_goal(_to_record(goal))
        return goal

    async def pause(self, session_id: str, reason: str) -> bool:
        """Pause an active goal; False when there is none to pause."""
        goal = await self.get(session_id)
        if goal is None or goal.status != "active":
            return False
        return await self.settle(session_id, goal, "paused", reason)

    async def resume(self, session_id: str, reset_budget: bool = True) -> bool:
        """Reactivate a paused/blocked/limited goal with a fresh round start.

        Args:
            session_id: Any session in the tree.
            reset_budget: When True (the default) rounds and token spend go
                back to zero; when False they are kept and only stalls, the
                failure counters, and the blocker/wait fields are cleared.

        Returns:
            True when a resumable goal was resumed.
        """
        goal = await self.get(session_id)
        if goal is None or goal.status not in (
            "paused",
            "blocked",
            "budget_limited",
            "usage_limited",
        ):
            return False
        now = int(time.time() * 1000)
        resumed = Goal(
            root_session_id=goal.root_session_id,
            id=goal.id,
            objective=goal.objective,
            status="active",
            reason=goal.reason,
            rounds=1 if reset_budget else goal.rounds,
            max_rounds=goal.max_rounds,
            stalls=0,
            boot=get_boot_id(),
            last_turn_at=goal.last_turn_at,
            updated_at=now,
            token_budget=goal.token_budget,
            tokens_used=0 if reset_budget else goal.tokens_used,
            parse_failures=0,
            transport_failures=0,
            gates=tuple(
                replace(
                    gate,
                    attempts=0,
                    last_exit_code=None,
                    last_output_tail="",
                )
                for gate in goal.gates
            ),
            contract=goal.contract,
        )
        return await self._replace(goal, resumed)

    async def clear(self, session_id: str) -> bool:
        """Drop the tree's goal; False when there was none."""
        root_id = await _resolve_root(self._data_source, session_id)
        return await self._data_source.delete_goal(root_id)

    async def settle(
        self,
        session_id: str,
        goal: Goal,
        status: str,
        reason: str,
        tokens_used: int | None = None,
        parse_failures: int | None = None,
        transport_failures: int | None = None,
        *,
        preserve_last_turn_at: bool = False,
    ) -> bool:
        """Settle *goal* to a terminal-adjacent status with a guard.

        The row is re-read before writing: a user pause, clear, or new goal
        that landed after *goal* was read wins, and this write is dropped.

        Args:
            session_id: Any session in the tree.
            goal: The goal as last seen by the caller.
            status: The status to move to.
            reason: Why the goal settled.
            tokens_used: New token total; None keeps the current value.
            parse_failures: New parse failure count; None keeps current.
            transport_failures: New transport failure count; None keeps it.
            preserve_last_turn_at: When True, keep the round watermark
                instead of stamping it to now. Restart settles use this so
                a round whose messages persisted but whose spend was never
                banked is still counted by the first post-resume judging;
                advancing the watermark would silently drop that spend.

        Returns:
            True when the write landed, False when the goal moved meanwhile.
        """
        current = await self.get(session_id)
        if current is None:
            return False
        if (
            current.id != goal.id
            or current.updated_at != goal.updated_at
            or current.status != goal.status
        ):
            return False
        now = int(time.time() * 1000)
        settled = Goal(
            root_session_id=current.root_session_id,
            id=current.id,
            objective=current.objective,
            status=status,
            reason=reason,
            rounds=current.rounds,
            max_rounds=current.max_rounds,
            stalls=current.stalls,
            boot=current.boot,
            last_turn_at=current.last_turn_at if preserve_last_turn_at else now,
            updated_at=now,
            token_budget=current.token_budget,
            tokens_used=current.tokens_used if tokens_used is None else tokens_used,
            parse_failures=current.parse_failures
            if parse_failures is None
            else parse_failures,
            transport_failures=current.transport_failures
            if transport_failures is None
            else transport_failures,
            gates=current.gates,
            contract=current.contract,
            waiting_on_pid=current.waiting_on_pid,
            waiting_on_session=current.waiting_on_session,
            waiting_until=current.waiting_until,
            waiting_reason=current.waiting_reason,
            waiting_since=current.waiting_since,
            blocker_checks=current.blocker_checks,
            next_blocker_check_at=current.next_blocker_check_at,
        )
        await self._data_source.save_goal(_to_record(settled))
        return True

    async def advance(
        self,
        session_id: str,
        goal: Goal,
        rounds: int,
        stalls: int,
        reason: str,
        tokens_used: int | None = None,
        parse_failures: int | None = None,
        transport_failures: int | None = None,
    ) -> Goal | None:
        """Record one more round with the loop's guard; None when stale.

        Same compare-and-set as ``settle``: the user's write always wins.
        Token and failure counters default to the current values.
        """
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != goal.id
            or current.updated_at != goal.updated_at
            or current.status != goal.status
        ):
            return None
        now = int(time.time() * 1000)
        advanced = Goal(
            root_session_id=current.root_session_id,
            id=current.id,
            objective=current.objective,
            status=current.status,
            reason=reason,
            rounds=rounds,
            max_rounds=current.max_rounds,
            stalls=stalls,
            boot=current.boot,
            last_turn_at=now,
            updated_at=now,
            token_budget=current.token_budget,
            tokens_used=current.tokens_used if tokens_used is None else tokens_used,
            parse_failures=current.parse_failures
            if parse_failures is None
            else parse_failures,
            transport_failures=current.transport_failures
            if transport_failures is None
            else transport_failures,
            gates=current.gates,
            contract=current.contract,
            waiting_on_pid=current.waiting_on_pid,
            waiting_on_session=current.waiting_on_session,
            waiting_until=current.waiting_until,
            waiting_reason=current.waiting_reason,
            waiting_since=current.waiting_since,
            blocker_checks=current.blocker_checks,
            next_blocker_check_at=current.next_blocker_check_at,
        )
        await self._data_source.save_goal(_to_record(advanced))
        return advanced

    async def park_wait(
        self,
        session_id: str,
        expected: Goal,
        *,
        pid: int | None = None,
        session: str | None = None,
        until_ms: int = 0,
        reason: str = "",
    ) -> Goal | None:
        """Park *expected* behind a wait barrier with the guard; None when stale.

        The status is left untouched (the caller parks an active goal); only
        the barrier fields and the timestamp move.
        """
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        parked = replace(
            current,
            waiting_on_pid=pid,
            waiting_on_session=session,
            waiting_until=until_ms,
            waiting_reason=reason,
            waiting_since=int(time.time() * 1000),
            updated_at=int(time.time() * 1000),
        )
        await self._data_source.save_goal(_to_record(parked))
        return parked

    async def clear_wait(
        self, session_id: str, expected: Goal
    ) -> Goal | None:
        """Lift *expected*'s wait barrier with the guard; None when stale.

        Only the barrier fields move; the status is retained.
        """
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        cleared = replace(
            current,
            waiting_on_pid=None,
            waiting_on_session=None,
            waiting_until=0,
            waiting_reason="",
            waiting_since=0,
            updated_at=int(time.time() * 1000),
        )
        await self._data_source.save_goal(_to_record(cleared))
        return cleared

    async def schedule_blocker_check(
        self, session_id: str, expected: Goal, delay_seconds: float
    ) -> Goal | None:
        """Arm the next blocker recheck with the guard; None when stale."""
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        now = int(time.time() * 1000)
        scheduled = replace(
            current,
            next_blocker_check_at=now + int(delay_seconds * 1000),
            updated_at=now,
        )
        await self._data_source.save_goal(_to_record(scheduled))
        return scheduled

    async def record_blocker_miss(
        self, session_id: str, expected: Goal
    ) -> Goal | None:
        """Count one failed blocker recheck with the guard; None when stale."""
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        missed = replace(
            current,
            blocker_checks=current.blocker_checks + 1,
            next_blocker_check_at=0,
            updated_at=int(time.time() * 1000),
        )
        await self._data_source.save_goal(_to_record(missed))
        return missed

    async def account_tokens(
        self, session_id: str, expected: Goal, tokens_used: int
    ) -> Goal | None:
        """Persist a token total without touching the status; None when stale.

        Verification turns run outside the judged rounds, so their spend is
        banked here before the goal is resumed or the miss is recorded. The
        baseline moves to now: the next token delta is measured from here, so
        a banked verification turn is never counted twice.
        """
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        now = int(time.time() * 1000)
        banked = replace(
            current,
            tokens_used=tokens_used,
            last_turn_at=now,
            updated_at=now,
        )
        await self._data_source.save_goal(_to_record(banked))
        return banked

    async def set_gates(
        self, session_id: str, expected: Goal, gates: Iterable[str]
    ) -> Goal | None:
        """Replace *expected*'s gates with the guard; None when stale.

        Same compare-and-set as ``settle``: the user's own write wins.
        New gates start with zero attempts; the validation matches
        ``set_objective``.

        Raises:
            ValueError: When a gate command is blank, too long, or too many.
        """
        parsed = _validate_gate_commands(gates)
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        now = int(time.time() * 1000)
        updated = replace(current, gates=parsed, updated_at=now)
        await self._data_source.save_goal(_to_record(updated))
        return updated

    async def record_gate_result(
        self,
        session_id: str,
        expected: Goal,
        gate_index: int,
        exit_code: int,
        output_tail: str,
    ) -> Goal | None:
        """Record one gate run with the guard; None when stale or misindexed.

        A zero exit clears the gate's attempts and tail; a failure bumps
        attempts and keeps the tail capped at GATE_TAIL_LIMIT characters.
        A stale row (the user paused, cleared, or reset meanwhile) drops the
        write so the runner stops instead of judging on a moved goal.
        """
        current = await self.get(session_id)
        if current is None:
            return None
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return None
        if gate_index < 0 or gate_index >= len(current.gates):
            return None
        gate = current.gates[gate_index]
        if exit_code == 0:
            settled_gate = replace(gate, attempts=0, last_exit_code=0,
                                   last_output_tail="")
        else:
            tail = output_tail if isinstance(output_tail, str) else ""
            settled_gate = replace(
                gate,
                attempts=gate.attempts + 1,
                last_exit_code=exit_code,
                last_output_tail=tail[-GATE_TAIL_LIMIT:]
                if len(tail) > GATE_TAIL_LIMIT
                else tail,
            )
        gates = list(current.gates)
        gates[gate_index] = settled_gate
        updated = replace(
            current, gates=tuple(gates), updated_at=int(time.time() * 1000)
        )
        await self._data_source.save_goal(_to_record(updated))
        return updated

    async def _replace(self, expected: Goal, goal: Goal) -> bool:
        """Write *goal* only when the row still matches *expected*."""
        current = await self.get(expected.root_session_id)
        if current is None:
            return False
        if (
            current.id != expected.id
            or current.updated_at != expected.updated_at
            or current.status != expected.status
        ):
            return False
        await self._data_source.save_goal(_to_record(goal))
        return True

    async def pause_stale_boots(self) -> int:
        """Pause active goals armed by an earlier process.

        Returns:
            How many goals were paused.
        """
        boot = get_boot_id()
        paused = 0
        for record in await self._data_source.list_active_goals():
            if record.get("boot") == boot:
                continue
            goal = _from_record(record)
            if await self.settle(
                goal.root_session_id,
                goal,
                "paused",
                RESTART_REASON,
                preserve_last_turn_at=True,
            ):
                paused += 1
        return paused


async def _service() -> GoalService:
    """Build a GoalService on the default data source."""
    from nova.db import get_default_data_source

    return GoalService(await get_default_data_source())


async def get(session_id: str) -> Goal | None:
    """Return the goal for *session_id*'s tree, or None."""
    return await (await _service()).get(session_id)


async def set_objective(
    session_id: str,
    objective: str,
    max_rounds: int | None = None,
    token_budget: int | None = None,
    gates: Iterable[str] | None = None,
    contract: GoalContract | Mapping[str, object] | None = None,
) -> Goal:
    """Replace the tree's goal with a fresh active one."""
    return await (await _service()).set_objective(
        session_id, objective, max_rounds, token_budget, gates, contract
    )


async def pause(session_id: str, reason: str) -> bool:
    """Pause an active goal; False when there is none to pause."""
    return await (await _service()).pause(session_id, reason)


async def resume(session_id: str, reset_budget: bool = True) -> bool:
    """Reactivate a paused goal; False when there is none to resume."""
    return await (await _service()).resume(session_id, reset_budget=reset_budget)


async def clear(session_id: str) -> bool:
    """Drop the tree's goal; False when there was none."""
    return await (await _service()).clear(session_id)


async def settle(
    session_id: str,
    goal: Goal,
    status: str,
    reason: str,
    tokens_used: int | None = None,
    parse_failures: int | None = None,
    transport_failures: int | None = None,
    *,
    preserve_last_turn_at: bool = False,
) -> bool:
    """Move *goal* to *status* unless the user moved it first."""
    return await (await _service()).settle(
        session_id,
        goal,
        status,
        reason,
        tokens_used,
        parse_failures,
        transport_failures,
        preserve_last_turn_at=preserve_last_turn_at,
    )


async def pause_stale_boots() -> int:
    """Pause active goals armed by an earlier process."""
    return await (await _service()).pause_stale_boots()
