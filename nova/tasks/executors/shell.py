"""Shell command executor."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping

from novakit.tasks.process import EnvPolicy, run_process

from nova.tasks.models import (
    TaskExecutionContext,
    TaskExecutionResult,
    TaskExecutor,
)
from nova.tools.client_terminal import (
    ClientTerminal,
    active_client_terminal,
)
from nova.tools.shell.backends import get_backend
from nova.tools.shell.backends.base import PreparedCommand
from nova.tools.shell_utils import normalize_path
from nova.tools.workspace_context import get_active_workspace

log = logging.getLogger(__name__)

_TERMINAL_POLL_SECONDS = 0.1


class ShellExecutor(TaskExecutor):
    """Runs a shell command as a managed background task."""

    kind = "shell"
    unlimited = False

    async def execute(
        self,
        arguments: Mapping[str, object],
        context: TaskExecutionContext,
    ) -> TaskExecutionResult:
        """Execute a shell command and stream its bounded output into task state."""
        command = str(arguments.get("command", ""))
        if not command.strip():
            return TaskExecutionResult(
                success=False,
                error="Shell command must not be empty",
            )
        if arguments.get("monitor"):
            context.set_metadata("monitor", True)
        cwd = normalize_path(
            str(arguments.get("cwd") or get_active_workspace() or os.getcwd())
        )
        backend_name = str(arguments.get("backend") or "").strip() or None
        settings = None
        try:
            from nova.settings import Settings

            settings = Settings.load_config()
        except Exception:
            settings = None
        backend = get_backend(backend_name, settings=settings)
        prepared = backend.prepare(command, cwd)
        terminal = active_client_terminal()
        if terminal is not None and terminal.can_terminal:
            return await _run_in_client_terminal(prepared, terminal, context)
        return await run_process(
            prepared.argv,
            cwd=prepared.cwd,
            context=context,
            environment=prepared.environment,
            # PreparedCommand documents None as "inherit": pin the historical
            # full-parent inheritance across the novakit 0.2 env-policy flip.
            # An explicit backend env keeps today's as-is semantics.
            env_policy=EnvPolicy(inherit=True)
            if prepared.environment is None
            else None,
        )


async def _run_in_client_terminal(
    prepared: PreparedCommand,
    terminal: ClientTerminal,
    context: TaskExecutionContext,
) -> TaskExecutionResult:
    """Execute *prepared* through the ACP Client terminal callback family."""
    try:
        terminal_id = await terminal.create_terminal(
            prepared.argv[0],
            prepared.argv[1:],
            cwd=prepared.cwd,
            env=prepared.environment,
        )
    except Exception as error:
        return TaskExecutionResult(
            success=False,
            error=f"Client terminal create failed: {error}",
        )

    wait_task = asyncio.create_task(terminal.wait_for_terminal_exit(terminal_id))
    previous = ""
    try:
        while not wait_task.done():
            previous = await _flush_terminal_output(
                terminal, terminal_id, context, previous
            )
            try:
                await asyncio.wait_for(
                    asyncio.shield(wait_task),
                    timeout=_TERMINAL_POLL_SECONDS,
                )
            except TimeoutError:
                pass
        previous = await _flush_terminal_output(
            terminal, terminal_id, context, previous
        )
        exit_info = await wait_task
    except asyncio.CancelledError:
        wait_task.cancel()
        await asyncio.gather(wait_task, return_exceptions=True)
        try:
            await terminal.kill_terminal(terminal_id)
        except Exception:
            log.warning(
                "Client terminal kill failed for %s", terminal_id, exc_info=True
            )
        raise
    except Exception as error:
        return TaskExecutionResult(
            success=False,
            error=f"Client terminal failed: {error}",
        )
    finally:
        if not wait_task.done():
            wait_task.cancel()
            await asyncio.gather(wait_task, return_exceptions=True)
        try:
            await terminal.release_terminal(terminal_id)
        except Exception:
            log.warning(
                "Client terminal release failed for %s", terminal_id, exc_info=True
            )

    success = exit_info.exit_code == 0 and exit_info.signal is None
    if success:
        error_text = None
    elif exit_info.exit_code is not None:
        error_text = f"Process exited with code {exit_info.exit_code}"
    elif exit_info.signal is not None:
        error_text = f"Process terminated by signal {exit_info.signal}"
    else:
        error_text = "Process exited without a status"
    return TaskExecutionResult(
        success=success,
        exit_code=exit_info.exit_code,
        error=error_text,
    )


async def _flush_terminal_output(
    terminal: ClientTerminal,
    terminal_id: str,
    context: TaskExecutionContext,
    previous: str,
) -> str:
    snapshot = await terminal.terminal_output(terminal_id)
    output = snapshot.output
    if output == previous:
        return previous
    if previous and output.startswith(previous):
        delta = output[len(previous) :]
    else:
        delta = output
    if delta:
        context.write_output(delta)
    return output
