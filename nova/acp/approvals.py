"""ACP permission requests bridged to Nova's ApprovalManager."""

from __future__ import annotations

import asyncio
from typing import Any

from acp.schema import AllowedOutcome, PermissionOption, ToolCallUpdate

from nova.acp.base import AcpAgentBase
from nova.acp.events import tool_kind
from nova.acp.state import AcpSession


class ApprovalsMixin(AcpAgentBase):
    """Route Nova approval requests through ACP session/request_permission."""

    async def _handle_approval(
        self, state: AcpSession, session_id: str, part: dict[str, Any]
    ) -> None:
        if self._conn is None:
            return
        raw_data = part.get("data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        request_id = str(data.get("requestId") or "")
        if not request_id:
            return
        tool_call_id = str(data.get("toolCallId") or f"approval-{request_id}")
        tool_name = str(data.get("toolName") or "shell")
        title = str(data.get("description") or data.get("command") or tool_name)
        options = [
            PermissionOption(
                option_id="allow_once", name="Allow once", kind="allow_once"
            ),
        ]
        if bool(data.get("rememberable", True)):
            options.append(
                PermissionOption(
                    option_id="allow_always", name="Allow always", kind="allow_always"
                )
            )
        options.append(
            PermissionOption(option_id="reject_once", name="Reject", kind="reject_once")
        )
        tool_call = ToolCallUpdate(
            tool_call_id=tool_call_id,
            title=title[:200],
            name=tool_name,
            kind=tool_kind(tool_name),  # type: ignore[arg-type]
            status="pending",
            raw_input={
                "command": data.get("command", ""),
                "target": data.get("target", ""),
            },
        )
        approval_manager = self._approvals()
        state.pending_approvals.add(request_id)
        settled = False

        def settle(approved: bool, remember: bool) -> None:
            nonlocal settled
            if settled:
                return
            settled = True
            approval_manager.resolve(request_id, approved, remember)

        permission_task = asyncio.create_task(
            self._conn.request_permission(
                session_id=session_id, tool_call=tool_call, options=options
            )
        )
        cancel_task = asyncio.create_task(state.cancel.wait())
        try:
            done, _ = await asyncio.wait(
                {permission_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done and permission_task not in done:
                permission_task.cancel()
                await asyncio.gather(permission_task, return_exceptions=True)
                settle(False, False)
                return
            try:
                response = permission_task.result()
            except Exception:
                settle(False, False)
                raise
            outcome = response.outcome
            option_id = getattr(outcome, "option_id", "") or ""
            if getattr(outcome, "outcome", None) == "selected" or isinstance(
                outcome, AllowedOutcome
            ):
                approved = option_id.startswith("allow")
                remember = option_id == "allow_always"
            else:
                approved = False
                remember = False
            settle(approved, remember)
        except asyncio.CancelledError:
            settle(False, False)
            raise
        finally:
            cancel_task.cancel()
            if not permission_task.done():
                permission_task.cancel()
            await asyncio.gather(cancel_task, permission_task, return_exceptions=True)
            state.pending_approvals.discard(request_id)
