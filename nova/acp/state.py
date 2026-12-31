"""Per-connection state for one ACP session."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field


@dataclass
class AcpSession:
    """Runtime state Nova keeps for one ACP session."""

    cwd: str
    agent_key: str
    mode: str = "ask"
    provider: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    pending_approvals: set[str] = field(default_factory=set)
