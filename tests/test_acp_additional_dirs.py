"""Additional directory policy and session registry tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from acp.schema import ClientCapabilities

from nova.acp.agent import NovaAcpAgent
from nova.code_mode.service import _guard_path
from nova.session.additional_dirs import (
    clear_session_additional_directories,
    get_session_additional_directories,
    set_session_additional_directories,
)
from nova.tools.approval import ApprovalManager
from nova.tools.behavior import PolicyToolBehavior, TurnContext
from nova.tools.shell import is_bounded
from nova.tools.tool_policy import ToolPolicy
from nova.tools.workspace_context import (
    set_active_additional_directories,
    set_active_workspace,
)


def test_session_additional_dirs_normalize_and_clear(tmp_path: Path) -> None:
    extra = tmp_path / "extra"
    extra.mkdir()
    set_session_additional_directories("s1", [str(extra)])
    try:
        assert get_session_additional_directories("s1") == (str(extra.resolve()),)
    finally:
        clear_session_additional_directories("s1")
    assert get_session_additional_directories("s1") == ()


def test_tool_policy_treats_additional_dirs_as_inside(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    extra = tmp_path / "extra"
    workspace.mkdir()
    extra.mkdir()
    target = extra / "created.txt"
    policy = ToolPolicy()

    assert (
        policy.effect_for_call("write", {"filePath": str(target)}, str(workspace))
        == "ask"
    )
    assert (
        policy.effect_for_call(
            "write",
            {"filePath": str(target)},
            str(workspace),
            (str(extra),),
        )
        == "allow"
    )
    assert policy.external_boundary(
        "write", {"filePath": str(target)}, str(workspace)
    ).scope
    assert (
        policy.external_boundary(
            "write",
            {"filePath": str(target)},
            str(workspace),
            (str(extra),),
        ).scope
        == ""
    )
    # A credential inside an additional directory still asks.
    env = extra / ".env"
    assert (
        policy.effect_for_call(
            "write",
            {"filePath": str(env)},
            str(workspace),
            (str(extra),),
        )
        == "ask"
    )


def test_shell_bounded_accepts_additional_directory(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    extra = tmp_path / "extra"
    workspace.mkdir()
    extra.mkdir()
    assert not is_bounded(f"touch {extra / 'x'}", str(workspace))
    assert is_bounded(
        f"touch {extra / 'x'}",
        str(workspace),
        additional_directories=(str(extra),),
    )
    assert not is_bounded(
        f"touch {tmp_path / 'outside.txt'}",
        str(workspace),
        additional_directories=(str(extra),),
    )


def test_code_mode_guard_allows_active_additional_directories(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    extra = tmp_path / "extra"
    workspace.mkdir()
    extra.mkdir()
    target = extra / "notes.txt"
    set_active_workspace(str(workspace))
    set_active_additional_directories((str(extra),))
    try:
        assert _guard_path(str(target), workspace, tool="read") == target.resolve()
    finally:
        set_active_additional_directories(())
        set_active_workspace(None)


@pytest.mark.asyncio
async def test_tool_behavior_reads_active_additional_directories(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "ws"
    extra = tmp_path / "extra"
    workspace.mkdir()
    extra.mkdir()
    target = extra / "created.txt"
    behavior = PolicyToolBehavior("write", ToolPolicy(), ApprovalManager())
    set_active_workspace(str(workspace))
    set_active_additional_directories((str(extra),))
    try:
        check = await behavior.before_execute(
            {"filePath": str(target), "content": "x"},
            TurnContext(session_id="s1"),
        )
    finally:
        set_active_additional_directories(())
        set_active_workspace(None)
    assert check.allowed is True
    assert check.approval_request is None


@pytest.mark.asyncio
async def test_initialize_advertises_additional_directories() -> None:
    agent = NovaAcpAgent()
    response = await agent.initialize(1, client_capabilities=ClientCapabilities())
    caps = response.agent_capabilities.session_capabilities
    assert caps is not None
    assert caps.additional_directories is not None
