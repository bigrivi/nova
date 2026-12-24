"""Local execution backend (default)."""

from __future__ import annotations

import os

from nova.scratchpad import scratchpad_env
from nova.tools.shell.backends.base import PreparedCommand
from nova.tools.shell_utils import build_shell_args, detect_shell


class LocalBackend:
    """Run the command on the local machine."""

    name: str = "local"

    def prepare(self, command: str, cwd: str) -> PreparedCommand:
        shell_path, _ = detect_shell()
        extra = scratchpad_env()
        # A non-None environment replaces the executor's full-parent
        # inheritance, so merge over os.environ to keep the historical env.
        environment = {**os.environ, **extra} if extra else None
        return PreparedCommand(
            argv=[shell_path, *build_shell_args(shell_path, command)],
            cwd=cwd,
            environment=environment,
        )
