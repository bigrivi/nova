"""Kill a process by task, pid, or listening port.

``task_id`` goes through the background-task manager, which owns the
process tree. ``pid`` / ``port`` signal a single untracked process
directly: TaskRecord carries no pid and the shell executor stores none
in metadata (only the executor's local Popen knows it), so there is no
pid -> task index to consult -- those results say ``tracked: false``
rather than pretending a lookup happened.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess

from novakit.llm import ToolResult
from novakit.tools.registry import tool

from nova.tools.background_task_tools import background_task_cancel

log = logging.getLogger(__name__)

_TERM_GRACE_SECONDS = 5.0
_KILL_GRACE_SECONDS = 2.0
_POLL_INTERVAL_SECONDS = 0.1
_LSOF_TIMEOUT_SECONDS = 5

_USAGE = "Pass exactly one of task_id, pid, or port."


def _send_signal(pid: int, sig: int) -> None:
    """Send *sig* to exactly *pid* (never its process group).

    Args:
        pid: Target process id.
        sig: Signal number, e.g. ``signal.SIGTERM``.

    Raises:
        ProcessLookupError: No such process.
        PermissionError: Not permitted to signal it.
        OSError: Any other signalling failure.
    """
    os.kill(pid, sig)


def _pid_alive(pid: int) -> bool:
    """Whether *pid* currently exists.

    Args:
        pid: Process id to probe.

    Returns:
        True if the process exists (a PermissionError from the probe
        means it exists but is not ours to signal), False if it does
        not or the id cannot be a live process.
    """
    try:
        waited, _status = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        waited = 0
    except OverflowError:
        return False
    if waited == pid:
        # A zombie direct child still answers kill(pid, 0); reaping it
        # here is what lets the probe see that it actually exited.
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False
    return True


async def _wait_dead(pid: int, grace_seconds: float) -> bool:
    """Poll until *pid* is gone or *grace_seconds* elapses.

    Args:
        pid: Process id to watch.
        grace_seconds: Total wait budget; probed every poll interval.

    Returns:
        True when the process died within the budget.
    """
    attempts = max(1, round(grace_seconds / _POLL_INTERVAL_SECONDS))
    for _ in range(attempts):
        if not _pid_alive(pid):
            return True
        await asyncio.sleep(_POLL_INTERVAL_SECONDS)
    return not _pid_alive(pid)


def _pids_on_port(port: int) -> list[int]:
    """List pids listening on TCP *port* via lsof.

    Args:
        port: TCP port number, already validated to 1..65535.

    Returns:
        Listening pids, de-duplicated in lsof order; empty when
        nothing listens.

    Raises:
        RuntimeError: lsof is unavailable or failed.
        subprocess.SubprocessError: The lsof call timed out.
        OSError: lsof could not be spawned.
    """
    lsof = shutil.which("lsof")
    if lsof is None:
        raise RuntimeError(
            "lsof not found on PATH; cannot resolve a port to a pid on "
            "this system (install lsof or pass pid/task_id instead)"
        )
    proc = subprocess.run(
        [lsof, f"-tiTCP:{port}", "-sTCP:LISTEN"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=_LSOF_TIMEOUT_SECONDS,
        check=False,
    )
    # lsof exits 1 with empty stdout when nothing listens; exit >1 is
    # a real failure, distinguished here so "none" is never misread.
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            f"lsof failed (exit {proc.returncode}): {proc.stderr.strip()[:200]}"
        )
    pids: list[int] = []
    for line in proc.stdout.splitlines():
        text = line.strip()
        if text.isdigit():
            pid = int(text)
            if pid not in pids:
                pids.append(pid)
    return pids


def _failed(pid: int, error: str, sig_name: str | None = None) -> dict[str, object]:
    """Build one pid result reporting failure honestly."""
    return {
        "pid": pid,
        "success": False,
        "signal": sig_name,
        "tracked": False,
        "error": error,
    }


async def _kill_pid(pid: int) -> dict[str, object]:
    """Terminate one pid: SIGTERM, grace poll, then SIGKILL.

    Only the single pid is signalled, never its process group: an
    untracked pid may share the user's shell process group, and
    killpg would take the shell down with the target.

    Args:
        pid: Validated positive process id.

    Returns:
        JSON-ready result naming the signal that actually killed it,
        or the failure (not running, no permission, still alive).
    """
    if os.name != "posix":
        return _failed(
            pid,
            "kill_process by pid/port is only supported on POSIX; "
            "os.kill signal semantics differ on this platform",
        )
    if pid == os.getpid():
        return _failed(pid, "refusing to kill this process itself")
    if not _pid_alive(pid):
        return _failed(pid, f"pid {pid} is not running")
    for sig, sig_name, grace in (
        (signal.SIGTERM, "SIGTERM", _TERM_GRACE_SECONDS),
        (signal.SIGKILL, "SIGKILL", _KILL_GRACE_SECONDS),
    ):
        try:
            # One pid only, never the group -- see docstring.
            _send_signal(pid, sig)
        except ProcessLookupError:
            return _failed(pid, f"pid {pid} is not running")
        except PermissionError as exc:
            log.error("kill_process: no permission to send %s to %s", sig_name, pid)
            return _failed(
                pid, f"Permission denied sending {sig_name} to pid {pid}: {exc}"
            )
        except OverflowError:
            return _failed(pid, f"pid {pid} is not a valid process id")
        except OSError as exc:
            log.error(
                "kill_process: sending %s to %s failed", sig_name, pid, exc_info=True
            )
            return _failed(pid, f"Failed to send {sig_name} to pid {pid}: {exc}")
        if await _wait_dead(pid, grace):
            return {
                "pid": pid,
                "success": True,
                "signal": sig_name,
                "tracked": False,
            }
    log.error("kill_process: pid %s survived SIGKILL", pid)
    return _failed(pid, f"pid {pid} is still running after SIGKILL", "SIGKILL")


def _int_error(name: str, value: object) -> str | None:
    """Return a validation error for a required positive int argument."""
    # bool is an int subclass, but True is never a pid/port the model meant.
    if isinstance(value, bool) or not isinstance(value, int):
        return f"{name} must be an integer"
    if value <= 0:
        return f"{name} must be a positive integer"
    return None


@tool(
    name="kill_process",
    description=(
        "Terminate a process by exactly one selector: task_id (a tracked "
        "background task, cancelled via its manager), pid (a single OS "
        "process: SIGTERM, grace poll, then SIGKILL), or port (every pid "
        "listening on that TCP port, via lsof). POSIX only for pid/port. "
        "Prefer task_id for tasks Nova started."
    ),
    parameters={
        "type": "object",
        "properties": {
            "task_id": {"type": "string"},
            "pid": {"type": "integer"},
            "port": {"type": "integer"},
        },
    },
)
async def kill_process(
    task_id: str | None = None,
    pid: int | None = None,
    port: int | None = None,
    session_id: str = "",
) -> ToolResult:
    """Kill by task, pid, or port; exactly one selector must be given.

    Args:
        task_id: Background task owned by the current session.
        pid: Single process id to signal (POSIX only).
        port: TCP listening port whose pids are all signalled (POSIX
            only, requires lsof).
        session_id: Owning session, injected by the tool invoker.

    Returns:
        For ``task_id`` the same result as ``background_task_cancel``.
        For ``pid`` a JSON result with the effective ``signal`` and
        ``tracked: false`` (no pid -> task index exists). For ``port``
        a JSON summary with a per-pid result; overall success only
        when every pid died. Invalid selectors fail with usage.
    """
    provided = sum(
        selector is not None and selector != "" for selector in (task_id, pid, port)
    )
    if provided != 1:
        return ToolResult(success=False, content=_USAGE)
    if task_id:
        return await background_task_cancel(task_id, session_id=session_id)
    if pid is not None:
        error = _int_error("pid", pid)
        if error is not None:
            return ToolResult(success=False, content=error)
        result = await _kill_pid(pid)
        return ToolResult(
            success=bool(result["success"]),
            content=json.dumps(result, ensure_ascii=False),
        )
    assert port is not None
    error = _int_error("port", port)
    if error is not None:
        return ToolResult(success=False, content=error)
    if port > 65535:
        return ToolResult(success=False, content="port must be in 1..65535")
    if os.name != "posix":
        return ToolResult(
            success=False,
            content=(
                "kill_process by port is only supported on POSIX; "
                "lsof port lookup is unavailable on this platform"
            ),
        )
    try:
        pids = await asyncio.to_thread(_pids_on_port, port)
    except subprocess.SubprocessError as exc:
        log.error("kill_process: lsof lookup for port %s failed", port, exc_info=True)
        return ToolResult(
            success=False,
            content=f"Failed to look up listeners on port {port}: {exc}",
        )
    except (RuntimeError, OSError) as exc:
        return ToolResult(
            success=False,
            content=f"Failed to look up listeners on port {port}: {exc}",
        )
    if not pids:
        return ToolResult(
            success=False, content=f"No process is listening on port {port}"
        )
    results = [await _kill_pid(each) for each in pids]
    return ToolResult(
        success=all(bool(each["success"]) for each in results),
        content=json.dumps({"port": port, "results": results}, ensure_ascii=False),
    )


TOOL = kill_process
