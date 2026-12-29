"""Protocol smoke test: run ``python -m nova.acp`` through the official ACP client."""

from __future__ import annotations

import os
import sys

import pytest
from acp import spawn_agent_process


class _Client:
    async def session_update(self, session_id: str, update: object, **kwargs: object):
        del session_id, update, kwargs

    async def request_permission(
        self, session_id: str, tool_call: object, options: list, **kwargs: object
    ):
        del session_id, tool_call, options, kwargs
        raise AssertionError("no permission expected")


@pytest.mark.asyncio
async def test_nova_acp_stdio_handshake_and_session(tmp_path) -> None:
    env = os.environ.copy()
    env["NOVA_HOME"] = str(tmp_path / "home")
    async with spawn_agent_process(
        _Client(),
        sys.executable,
        "-m",
        "nova.acp",
        env=env,
        cwd=str(tmp_path),
    ) as (conn, _proc):
        init = await conn.initialize(protocol_version=1)
        assert init.protocol_version == 1
        assert init.agent_info is not None
        assert init.agent_info.name == "nova"

        session = await conn.new_session(cwd=str(tmp_path), mcp_servers=[])
        assert session.session_id
        assert session.modes is not None
        assert session.modes.current_mode_id == "ask"

        listed = await conn.list_sessions(cwd=str(tmp_path))
        assert any(item.session_id == session.session_id for item in listed.sessions)
