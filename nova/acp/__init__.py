"""ACP (Agent Client Protocol) adapter for Nova.

Nova runs as an ACP Agent over JSON-RPC stdio so editors and ACP clients can
drive its existing agent runtime without an HTTP server.
"""

from .agent import NovaAcpAgent
from .runtime import run_acp

__all__ = ["NovaAcpAgent", "run_acp"]
