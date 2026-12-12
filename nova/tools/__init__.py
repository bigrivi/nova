from typing import Any

from novakit.tools.registry import ToolRegistry, tool

from nova.tools.ask_user import TOOL as ask_user
from nova.tools.background_task_tools import (
    background_task_cancel,
    background_task_list,
    background_task_logs,
    background_task_status,
)
from nova.tools.code_run import TOOL as code_run
from nova.tools.delegate import TOOL as delegate_to_agent
from nova.tools.edit import TOOL as edit
from nova.tools.glob import TOOL as glob
from nova.tools.grep import TOOL as grep
from nova.tools.image import read_image
from nova.tools.message_subagent import TOOL as message_subagent
from nova.tools.plan import plan_read, plan_update, plan_write
from nova.tools.read import TOOL as read
from nova.tools.report_to_parent import TOOL as report_to_parent
from nova.tools.shell import TOOL as shell
from nova.tools.subagent_status import TOOL as subagent_status
from nova.tools.todo_write import TOOL as todo_write
from nova.tools.web_fetch import TOOL as web_fetch
from nova.tools.web_search import TOOL as web_search
from nova.tools.write import TOOL as write

browser_use: Any
try:
    from nova.tools.browser_use import TOOL as browser_use
except ImportError:
    browser_use = None

__all__ = [
    "ToolRegistry",
    "ask_user",
    "background_task_cancel",
    "background_task_list",
    "background_task_logs",
    "background_task_status",
    "browser_use",
    "code_run",
    "delegate_to_agent",
    "edit",
    "glob",
    "grep",
    "message_subagent",
    "plan_read",
    "plan_update",
    "plan_write",
    "read",
    "read_image",
    "report_to_parent",
    "shell",
    "subagent_status",
    "todo_write",
    "tool",
    "web_fetch",
    "web_search",
    "write",
]
