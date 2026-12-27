"""Daily budget guard: refuse to start a turn past today's ceilings.

Metering decision: tokens are hard for *every* model, including unpriced
ones (a local Ollama model still reports tokens, and they land in
``messages``); cost is hard only for priced usage, where an unpriced model
counts as $0 but is logged (fail-open on cost, fail-hard on tokens).
Auxiliary calls (compaction summaries, learning extraction) do not persist
a message row, so their tokens are *not* in today's totals: the guard
undercounts by whatever those background calls spend.

The check runs before a turn starts. Tokens are only written to
``messages`` when a reply lands, so a mid-turn check against the database
cannot see the running turn's own spend; the per-goal settle in
``goal_runner`` remains the between-rounds backstop for goal loops.

A rejection is terminal: :class:`BudgetExceeded` carries
``retryable = False`` and is raised before any agent is built, so no retry
layer ever sees it as a transient provider error.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from nova.audit import record_audit

if TYPE_CHECKING:
    from nova.db import DataSourceProtocol
    from nova.settings import Settings

log = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    """Today's usage already reached a configured daily ceiling.

    Args:
        message: Human-readable refusal, suitable for a chat surface.
        tokens_used: Today's summed input+output tokens.
        cost_used: Today's priced cost in USD (unpriced usage counts 0).
        token_limit: Configured daily token ceiling, 0 when unlimited.
        cost_limit: Configured daily cost ceiling, 0 when unlimited.
        entry: Where the turn was refused: ``chat``, ``cron``, ``headless``.
    """

    retryable = False

    def __init__(
        self,
        message: str,
        *,
        tokens_used: int = 0,
        cost_used: float = 0.0,
        token_limit: int = 0,
        cost_limit: float = 0.0,
        entry: str = "chat",
    ) -> None:
        """Store the refusal facts alongside the message."""
        super().__init__(message)
        self.tokens_used = tokens_used
        self.cost_used = cost_used
        self.token_limit = token_limit
        self.cost_limit = cost_limit
        self.entry = entry


def _since_local_midnight_ms() -> int:
    """Epoch milliseconds at local midnight today."""
    now = datetime.now().astimezone()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(midnight.timestamp() * 1000)


def _audit_rejection(
    logs_dir: Path,
    *,
    entry: str,
    tokens_used: int,
    cost_used: float,
    token_limit: int,
    cost_limit: float,
    reason: str,
) -> None:
    """Append one Markdown line to today's budget audit file; never raises."""
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(time.time()).astimezone().isoformat()
        day = datetime.now().astimezone().strftime("%Y-%m-%d")
        line = (
            f"- {stamp} | entry={entry} | tokens={tokens_used} | "
            f"cost_usd={cost_used:.4f} | daily_token_limit={token_limit} | "
            f"daily_cost_usd={cost_limit} | reason={reason}\n"
        )
        path = logs_dir / f"budget-{day}.md"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except Exception:
        log.exception("budget audit append failed for %s", logs_dir)


async def check_daily_budget(
    settings: Settings,
    data_source: DataSourceProtocol,
    *,
    entry: str = "chat",
) -> None:
    """Refuse to start a turn when today is already over a daily ceiling.

    Args:
        settings: Loaded settings holding the ``budget`` block and logs dir.
        data_source: Store whose per-model usage rows are summed.
        entry: Audit label for the refusing surface.

    Raises:
        BudgetExceeded: Today's tokens or priced cost reached a configured
            (non-zero) ceiling. Terminal and non-retryable.
    """
    budget = getattr(settings, "budget", None)
    if budget is None:
        return
    token_limit = int(budget.daily_token_limit or 0)
    cost_limit = float(budget.daily_cost_usd or 0.0)
    if token_limit <= 0 and cost_limit <= 0:
        return

    from nova.registry import pricing

    rows = await data_source.usage_by_model(None, _since_local_midnight_ms())
    tokens_used = sum(
        int(row.get("input") or 0) + int(row.get("output") or 0) for row in rows
    )
    cost = pricing.usage_cost(settings, [dict(row) for row in rows])
    cost_used = float(cost.get("total") or 0.0)
    if cost_limit > 0 and not cost.get("priced", True):
        log.warning(
            "daily cost budget: %s model(s) today have no catalogue price "
            "and count as $0 toward the $%.2f ceiling",
            cost.get("unpriced_models", 0),
            cost_limit,
        )

    logs_dir = Path(settings.logs_dir)
    if token_limit > 0 and tokens_used >= token_limit:
        reason = f"tokens {tokens_used} >= daily_token_limit {token_limit}"
        _audit_rejection(
            logs_dir,
            entry=entry,
            tokens_used=tokens_used,
            cost_used=cost_used,
            token_limit=token_limit,
            cost_limit=cost_limit,
            reason=reason,
        )
        record_audit(
            "budget.exceeded",
            action="turn.start",
            resource=entry,
            outcome="denied",
            metadata={
                "tokens_used": tokens_used,
                "cost_used": cost_used,
                "token_limit": token_limit,
                "cost_limit": cost_limit,
                "reason": reason,
            },
        )
        raise BudgetExceeded(
            f"Daily budget exceeded: {tokens_used} tokens used today "
            f"reached the limit of {token_limit}. "
            "Raise budget.daily_token_limit in config.json or wait until tomorrow.",
            tokens_used=tokens_used,
            cost_used=cost_used,
            token_limit=token_limit,
            cost_limit=cost_limit,
            entry=entry,
        )
    if cost_limit > 0 and cost_used >= cost_limit:
        reason = f"cost ${cost_used:.4f} >= daily_cost_usd {cost_limit}"
        _audit_rejection(
            logs_dir,
            entry=entry,
            tokens_used=tokens_used,
            cost_used=cost_used,
            token_limit=token_limit,
            cost_limit=cost_limit,
            reason=reason,
        )
        record_audit(
            "budget.exceeded",
            action="turn.start",
            resource=entry,
            outcome="denied",
            metadata={
                "tokens_used": tokens_used,
                "cost_used": cost_used,
                "token_limit": token_limit,
                "cost_limit": cost_limit,
                "reason": reason,
            },
        )
        raise BudgetExceeded(
            f"Daily budget exceeded: ${cost_used:.2f} spent today "
            f"reached the limit of ${cost_limit:.2f}. "
            "Raise budget.daily_cost_usd in config.json or wait until tomorrow.",
            tokens_used=tokens_used,
            cost_used=cost_used,
            token_limit=token_limit,
            cost_limit=cost_limit,
            entry=entry,
        )
