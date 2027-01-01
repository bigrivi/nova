"""ACP Agent implementation backed by Nova's ChatService runtime."""

from __future__ import annotations

from acp import Agent

from nova.acp.approvals import ApprovalsMixin
from nova.acp.config import ConfigMixin
from nova.acp.lifecycle import LifecycleMixin
from nova.acp.mcp_messages import AcpMcpMixin
from nova.acp.notifications import NotificationsMixin, _plan_entries
from nova.acp.prompt import PromptMixin
from nova.acp.providers import ProvidersMixin
from nova.acp.session import SessionsMixin
from nova.acp.unsupported import UnsupportedMixin

__all__ = ["NovaAcpAgent", "_plan_entries"]


class NovaAcpAgent(
    LifecycleMixin,
    SessionsMixin,
    ConfigMixin,
    NotificationsMixin,
    PromptMixin,
    ProvidersMixin,
    AcpMcpMixin,
    ApprovalsMixin,
    UnsupportedMixin,
    Agent,
):
    """Serve Nova sessions to an ACP client.

    One ACP connection can host several sessions. Each session maps to one
    Nova session and runs turns through ``ChatService.chat_stream_ai_sdk`` so
    the ACP surface reuses the same agent loop, tools, persistence and
    approval manager as Nova's own clients.
    """
