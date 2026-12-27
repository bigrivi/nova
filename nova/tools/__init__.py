from typing import Any

from novakit.tools.registry import ToolRegistry, tool

from nova.tools.ask_user import TOOL as ask_user
from nova.tools.background_task_tools import (
    background_task_cancel,
    background_task_list,
    background_task_logs,
    background_task_output,
    background_task_status,
)
from nova.tools.code_run import TOOL as code_run
from nova.tools.delegate import TOOL as delegate_to_agent
from nova.tools.edit import TOOL as edit
from nova.tools.glob import TOOL as glob
from nova.tools.grep import TOOL as grep
from nova.tools.image import read_image
from nova.tools.kill_process_tool import kill_process
from nova.tools.message_subagent import TOOL as message_subagent
from nova.tools.monitor_tools import monitor_command, monitor_events
from nova.tools.plan import plan_read, plan_update, plan_write
from nova.tools.read import TOOL as read
from nova.tools.report_to_parent import TOOL as report_to_parent
from nova.tools.schedule_tools import cron_create, cron_delete, cron_list
from nova.tools.session_message import list_sessions, send_message
from nova.tools.shell import TOOL as shell
from nova.tools.sleep_tool import sleep
from nova.tools.subagent_status import TOOL as subagent_status
from nova.tools.todo_write import TOOL as todo_write
from nova.tools.vision_tool import describe_image
from nova.tools.web_fetch import TOOL as web_fetch
from nova.tools.web_search import TOOL as web_search
from nova.tools.worktree_tool import enter_worktree, exit_worktree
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
    "background_task_output",
    "background_task_status",
    "browser_use",
    "code_run",
    "cron_create",
    "cron_delete",
    "cron_list",
    "delegate_to_agent",
    "describe_image",
    "edit",
    "enter_worktree",
    "exit_worktree",
    "glob",
    "grep",
    "kill_process",
    "list_sessions",
    "message_subagent",
    "monitor_command",
    "monitor_events",
    "plan_read",
    "plan_update",
    "plan_write",
    "read",
    "read_image",
    "report_to_parent",
    "send_message",
    "shell",
    "sleep",
    "subagent_status",
    "todo_write",
    "tool",
    "web_fetch",
    "web_search",
    "write",
]
