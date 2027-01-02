"""
Nova - General-purpose agent system.

Launch command: python -m nova
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from nova.version import __version__

if TYPE_CHECKING:
    from nova.settings import Settings

log = logging.getLogger(__name__)


def _build_frontend(project_root: Path) -> Path:
    """Return the built web UI directory, building it with npm when absent."""
    frontend_dir = project_root / "frontend"
    dist_dir = frontend_dir / "dist"
    if (dist_dir / "index.html").is_file():
        return dist_dir

    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit(
            "Nova web UI needs a built frontend. Install Node.js/npm and run "
            "`cd frontend && npm install && npm run build`."
        )
    if not (frontend_dir / "node_modules").is_dir():
        print("Nova web: installing frontend dependencies...", file=sys.stderr)
        subprocess.run([npm, "install"], cwd=str(frontend_dir), check=True)
    print("Nova web: building frontend...", file=sys.stderr)
    subprocess.run([npm, "run", "build"], cwd=str(frontend_dir), check=True)
    if not (dist_dir / "index.html").is_file():
        raise SystemExit("Nova web: frontend build produced no dist/index.html")
    return dist_dir


def _build_tui(project_root: Path, tui_dir: Path) -> Path:
    """Return the built TUI bundle, building it with bun when absent."""
    bundle = tui_dir / "dist" / "index.js"
    if bundle.is_file():
        return bundle

    # Check a pre-built bundle downloaded by the install script.
    from nova.settings import nova_home

    downloaded = nova_home() / "tui" / "dist" / "index.js"
    if downloaded.is_file():
        return downloaded

    bun = shutil.which("bun")
    if bun is None:
        raise SystemExit("Nova TUI requires Bun. Install it from https://bun.sh")
    if not (tui_dir / "package.json").is_file():
        raise SystemExit(
            f"Nova TUI sources not found: {tui_dir}\n"
            "Run the one-line installer to drop a prebuilt bundle in "
            "$NOVA_HOME/tui, or run from a checkout that has tui/."
        )

    if not (tui_dir / "node_modules").is_dir():
        print("Nova TUI: installing dependencies...", file=sys.stderr)
        subprocess.run([bun, "install"], cwd=str(tui_dir), check=True)
    print("Nova TUI: building bundle...", file=sys.stderr)
    subprocess.run([bun, "run", "build"], cwd=str(tui_dir), check=True)
    if not bundle.is_file():
        raise SystemExit("Nova TUI: build produced no dist/index.js")
    return bundle


def _open_web_browser(url: str) -> None:
    """Report the address and open it in the default browser.

    Called once the backend is serving, so there is nothing to poll: a poll of
    a loopback address is the one request an environment proxy can turn into a
    failure, and failing to open a browser is not worth that.
    """
    print(f"Nova web: opening {url}", file=sys.stderr)
    webbrowser.open(url)


def _print_web_search_stats(days: int) -> None:
    """Print recorded web_search backend usage, newest day first.

    Args:
        days: How many days of history to summarise.
    """
    from nova.tools.web_search import usage_report

    print(usage_report(days), file=sys.stderr)


def _web_settings(settings: Settings, project_root: Path) -> Settings:
    """Resolve the frontend dist and return settings that serve it."""
    dist_dir = settings.frontend_dist_path
    if dist_dir is None or not (dist_dir / "index.html").is_file():
        dist_dir = _build_frontend(project_root)
    return replace(settings, frontend_dist_path=dist_dir)


def _prepare_cli_worktree(name: str, cwd: Path) -> Path:
    """Prepare the managed worktree for ``-w`` and return its path.

    Args:
        name: Worktree name; empty generates a friendly ``wt-<rand4>``.
        cwd: Launch directory; the repository is discovered from it.

    Returns:
        The worktree path.

    Raises:
        SystemExit: With a user-readable message when preparation fails --
            ``-w`` never silently falls back to the original directory.
    """
    from nova.settings import get_settings
    from nova.tools.worktree_tool import _friendly_name
    from nova.worktree import WorktreeError, prepare_worktree

    wanted = name.strip() or _friendly_name()
    try:
        info = prepare_worktree(cwd, wanted, get_settings().worktree)
    except WorktreeError as exc:
        raise SystemExit(f"nova: cannot prepare worktree {wanted!r}: {exc}") from exc
    print(f"nova: worktree {wanted} at {info.path}", file=sys.stderr)
    return info.path


def _run_tui() -> None:
    """Launch the bundled or locally built OpenTUI client from any caller directory."""
    project_root = Path(__file__).resolve().parent.parent
    tui_dir = project_root / "tui"

    # _build_tui prefers a checkout bundle, then the one the install script drops
    # in $NOVA_HOME/tui, and only then builds from source. The two guards that
    # used to sit here ran before that choice, so a pip-installed Nova with a
    # downloaded bundle still died on "sources not found" instead of launching it.
    bundle = _build_tui(project_root, tui_dir)

    bun = shutil.which("bun")
    if bun is None:
        raise SystemExit("Nova TUI requires Bun. Install it from https://bun.sh")

    environment = os.environ.copy()
    environment.setdefault("NOVA_PROJECT_ROOT", str(project_root))
    environment.setdefault("NOVA_PYTHON", sys.executable)
    environment.setdefault("NOVA_TUI_BACKEND", "1")
    environment.setdefault("NOVA_VERSION", __version__)
    environment.setdefault("NOVA_WORKSPACE_DIR", str(Path.cwd().resolve()))

    # node_modules and the tree-sitter grammars sit beside dist/, which is either
    # the checkout's tui/ or the installer's $NOVA_HOME/tui.
    os.chdir(bundle.parent.parent)
    os.execvpe(bun, [bun, str(bundle)], environment)


def _console_exit_code(args: argparse.Namespace, settings: Settings) -> int:
    """Run ``run`` / ``sessions`` / ``delete`` and return the process exit code."""
    from nova.cli import console

    if args.mode == "sessions":
        coro = console.list_sessions(
            settings=settings,
            workspace_dir=args.workspace,
            all_workspaces=args.all_workspaces,
            as_json=args.json_output,
        )
    elif args.mode == "fork":
        if not args.target:
            raise SystemExit("nova fork needs a session id: nova fork <id>")
        coro = console.fork(
            args.target,
            settings=settings,
            message_id=args.from_message,
            title=args.title,
        )
    elif args.mode == "rewind":
        if not args.target:
            raise SystemExit("nova rewind needs a session id: nova rewind <id>")
        coro = console.rewind(
            args.target,
            args.to,
            settings=settings,
            files_only=args.files_only,
            force=args.force,
        )
    elif args.mode == "agent-import":
        if not args.target:
            raise SystemExit(
                "nova agent-import needs a file: nova agent-import <file.md>"
            )
        coro = console.import_agent(
            args.target,
            settings=settings,
            key=args.agent_key,
            parents=args.parents,
            provider=args.provider,
            model=args.model,
            dry_run=args.dry_run,
            strict=args.strict,
            update=args.update,
            as_json=args.json_output,
            scope=args.agent_scope,
            workspace_dir=args.workspace,
        )
    elif args.mode == "delete":
        if not args.target:
            raise SystemExit("nova delete needs a session id: nova delete <id>")
        coro = console.delete_session(args.target, settings=settings)
    elif args.mode == "plugins":
        from nova.cli import plugins as plugins_cli

        action = args.target or "list"
        if action == "list":
            coro = plugins_cli.list_plugins(settings, args.json_output)
        elif action == "install":
            if not args.subject:
                raise SystemExit("nova plugins install needs a path or URL")
            coro = plugins_cli.install_plugin(
                args.subject, settings, args.force, consent=args.consent
            )
        elif action == "remove":
            if not args.subject:
                raise SystemExit("nova plugins remove needs a name")
            coro = plugins_cli.remove_plugin(args.subject, settings, args.keep_db)
        elif action == "reload":
            coro = plugins_cli.reload_plugins(settings, args.json_output)
        elif action == "disable":
            if not args.subject:
                raise SystemExit("nova plugins disable needs a name")
            coro = plugins_cli.disable_plugin(args.subject, settings, args.agent_scope)
        elif action == "enable":
            if not args.subject:
                raise SystemExit("nova plugins enable needs a name")
            coro = plugins_cli.enable_plugin(args.subject, settings, args.agent_scope)
        elif action == "validate":
            coro = plugins_cli.validate_plugins(args.subject, settings)
        elif action == "doctor":
            coro = plugins_cli.doctor_plugins(settings)
        elif action == "new":
            if not args.subject:
                raise SystemExit("nova plugins new needs a name")
            coro = plugins_cli.new_plugin(
                args.subject, settings, args.plugin_dir, args.force
            )
        else:
            raise SystemExit(
                "nova plugins: unknown action "
                f"{action!r} (list|install|remove|reload|disable|enable|validate|doctor|new)"
            )
    elif args.mode == "profiles":
        from nova.cli import profiles as profiles_cli

        action = args.target or "list"
        if action == "list":
            coro = profiles_cli.list_profiles(settings, args.json_output)
        elif action == "use":
            if not args.subject:
                raise SystemExit("nova profiles use needs a profile name")
            coro = profiles_cli.use_profile(args.subject, settings)
        else:
            raise SystemExit(f"nova profiles: unknown action {action!r} (list|use)")
    else:
        if not args.target:
            raise SystemExit('nova run needs a prompt: nova run "..."')
        if args.max_turns is not None and args.max_turns <= 0:
            # Exit 1, not 2: the flag value is wrong, the turn is not waiting
            # on a human, so the "needs input" code would mislead a CI job.
            print(
                f"nova run: --max-turns must be a positive integer, "
                f"got {args.max_turns}",
                file=sys.stderr,
            )
            return console.EXIT_ERROR
        coro = console.run_prompt(
            args.target,
            settings=settings,
            session_id=args.session,
            workspace_dir=args.workspace,
            agent_key=args.agent,
            provider=args.provider,
            model=args.model,
            max_turns=args.max_turns,
            permission_mode=args.permission_mode,
            temperature=args.temperature,
            as_json=args.json_output,
            output_format=args.output_format,
            effort=args.effort,
            config_overrides=args.config,
        )

    try:
        return asyncio.run(coro)
    except KeyboardInterrupt:
        return console.EXIT_INTERRUPTED


def _has_terminal() -> bool:
    """Whether this process is attached to a terminal on both ends."""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _default_mode() -> str:
    """Where a bare ``nova`` goes.

    A person typing ``nova`` wants the terminal client, and the client starts
    (or reuses) the backend itself. A script running without a terminal keeps
    getting the backend, which is what every bare ``nova`` used to start -- a
    container that runs ``nova`` as its entrypoint must not end up trying to
    draw a terminal UI.
    """
    return "tui" if _has_terminal() else "serve"


_PLUGINS_SUBCOMMANDS: dict[str, str] = {
    "list": "list installed plugins (--json for machine-readable output)",
    "install": "install a plugin from a path or URL (--force, --consent)",
    "remove": "remove an installed plugin (--keep-agents)",
    "reload": "reload plugins in a fresh scan (--json)",
    "disable": "disable a plugin (--scope user|project)",
    "enable": "re-enable a disabled plugin (--scope user|project)",
    "validate": "statically validate a plugin dir or installed name; nonzero exit on problems",
    "doctor": "diagnose loaded plugins: skipped entries, conflicts, hints",
    "new": "scaffold a runnable plugin template (--dir, --force)",
}


def _print_plugins_help(action: str | None) -> None:
    """Print grouped plugins help (top level or one subcommand) and exit.

    The top-level parser is a single flat parser (mode/target/subject
    positionals), so ``nova plugins <action> --help`` would otherwise fall
    through to the global usage. This lightweight interception — handled
    before parse_args — keeps subcommand help honest without restructuring
    the parser. ``nova plugins --help`` shows the subcommand list;
    ``nova plugins <action> --help`` shows that action's own usage.
    """
    lines = [
        "usage: nova plugins [-h|--help] <action> [args]",
        "",
        "Manage plugins (actions):",
    ]
    for name, desc in _PLUGINS_SUBCOMMANDS.items():
        lines.append(f"  {name:<10} {desc}")
    lines.append("")
    lines.append("Run `nova plugins <action> --help` for one action's usage.")
    if action is not None:
        lines = [
            f"usage: nova plugins {action} [-h|--help] [subject] [options]",
            "",
            _PLUGINS_SUBCOMMANDS[action],
            "",
            "Options:",
            "  --json             machine-readable output (list|reload)",
            "  --force            replace existing plugin / scaffold dir",
            "  --consent          confirm install capability diff",
            "  --keep-agents      keep seeded agents when removing",
            "  --dir <dir>        scaffold destination (plugins new)",
            "  --scope user|project  disable/enable record scope",
        ]
    print("\n".join(lines))
    raise SystemExit(0)


def main() -> None:
    # Internal flag: run a Python script and exit (no GUI).
    # Used by code_run in PyInstaller desktop builds where sys.executable
    # is the app bundle, not a standalone Python interpreter.
    if len(sys.argv) >= 3 and sys.argv[1] == "--_run-code":
        script_path = sys.argv[2]
        script_args = sys.argv[3:]
        sys.argv = [script_path, *script_args]
        sys.path.insert(0, str(Path(script_path).parent))
        with open(script_path) as f:
            source = f.read()
        exec(
            compile(source, script_path, "exec"),
            {"__name__": "__main__", "__file__": script_path},
        )
        sys.exit(0)
    # `nova plugins [--help|<action> --help]`: grouped help before argparse
    # so the flat top-level parser never swallows it (see _print_plugins_help).
    if len(sys.argv) >= 2 and sys.argv[1] == "plugins":
        if len(sys.argv) >= 3 and sys.argv[2] in ("-h", "--help"):
            _print_plugins_help(None)
        if (
            len(sys.argv) >= 4
            and sys.argv[2] in _PLUGINS_SUBCOMMANDS
            and sys.argv[3] in ("-h", "--help")
        ):
            _print_plugins_help(sys.argv[2])
    parser = argparse.ArgumentParser(description="Nova agent runtime")
    # Before the positional: `nova -v` must not need a mode.
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"nova {__version__}",
        help="Print the version and exit",
    )
    parser.add_argument(
        "mode",
        nargs="?",
        choices=[
            "serve",
            "web",
            "tui",
            "desktop",
            "run",
            "sessions",
            "agent-import",
            "rewind",
            "fork",
            "delete",
            "plugins",
            "profiles",
            "websearch-stats",
            "gateway",
            "acp",
        ],
        default=None,
        help="Run mode: tui (terminal client; the default when there is a terminal, otherwise serve), serve (HTTP backend), web (backend + browser UI), desktop (GUI window), run (one non-interactive turn), sessions (list sessions), delete (delete a session), plugins (manage plugins: list|install|remove|reload|disable|enable|validate|doctor|new), profiles (switch orchestration profiles: list|use), websearch-stats (summarise web_search backend usage), gateway (messaging gateway for Telegram/Feishu/QQ)",
    )
    parser.add_argument(
        "-w",
        "--worktree",
        nargs="?",
        const="",
        default=None,
        dest="worktree",
        metavar="NAME",
        help="[tui] prepare a managed worktree (NAME optional) and start "
        "the TUI rooted in it; the only mode -w supports",
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=None,
        help="[run] the prompt to send, [delete] the session id, [agent-import] the Markdown file, [plugins] the action (list|install|remove|reload|disable|enable|validate|doctor|new), [profiles] the action (list|use)",
    )
    parser.add_argument(
        "subject",
        nargs="?",
        default=None,
        help="[plugins] install source path or URL, remove/disable/enable/new name, or validate name-or-path (omit to check all); [profiles] profile name for use",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="[run|sessions] emit JSON instead of text",
    )
    parser.add_argument(
        "--session",
        default=None,
        help="[run] continue this session id instead of starting a new one",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="[run|sessions] workspace directory (default: current directory); "
        "[agent-import] target workspace for --scope project (required there)",
    )
    parser.add_argument(
        "--key",
        dest="agent_key",
        default=None,
        help="[agent-import] agent key (default: derived from the definition)",
    )
    parser.add_argument(
        "--parent",
        dest="parents",
        action="append",
        default=None,
        help="[agent-import] primary agent to attach; repeat for several",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="[agent-import] parse and report without writing anything",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="[agent-import] refuse when the definition loses information",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="[agent-import] replace an existing agent with the same key",
    )
    parser.add_argument(
        "--all",
        dest="all_workspaces",
        action="store_true",
        help="[sessions] list sessions from every workspace, not just this one",
    )
    parser.add_argument(
        "--to",
        default=None,
        help="[rewind] the checkpoint id to roll back to; omit to list them",
    )
    parser.add_argument(
        "--files-only",
        dest="files_only",
        action="store_true",
        help="[rewind] restore files without dropping the messages after them",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="[rewind] overwrite files that changed after the agent wrote them; "
        "[plugins] replace the installed plugin of the same name, or the "
        "scaffold directory for plugins new",
    )
    parser.add_argument(
        "--keep-agents",
        "--keep-db",
        dest="keep_db",
        action="store_true",
        help="[plugins] keep the seeded agent definitions when removing a plugin",
    )
    parser.add_argument(
        "--consent",
        action="store_true",
        help="[plugins install] confirm the printed capability diff "
        "(required when the plugin adds tools, hooks, or tool permissions)",
    )
    parser.add_argument(
        "--dir",
        dest="plugin_dir",
        default=None,
        help="[plugins new] scaffold into this directory (default: ./<name>)",
    )
    parser.add_argument(
        "--scope",
        dest="agent_scope",
        default="user",
        choices=["user", "project"],
        help="[agent-import] target scope (default: user); "
        "[plugins disable|enable] where to record it: "
        "user (~/.nova/config.json, default) or project (./.nova/plugins.json)",
    )
    parser.add_argument(
        "--from",
        dest="from_message",
        default=None,
        help="[fork] last message id to copy (default: the whole history)",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="[fork] title for the copy",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="[websearch-stats] Days of history to summarise",
    )
    parser.add_argument(
        "--provider",
        "-p",
        default=None,
        help=("LLM provider alias (default: the session's provider, then the agent's)"),
    )
    parser.add_argument(
        "--model", "-m", default=None, help="Model name (default: per-agent DB config)"
    )
    parser.add_argument(
        "--max-turns",
        dest="max_turns",
        type=int,
        default=None,
        help="[run] cap agent loop iterations for this turn",
    )
    parser.add_argument(
        "--permission-mode",
        dest="permission_mode",
        choices=["ask", "dontAsk", "acceptEdits"],
        default="dontAsk",
        help="[run] permission mode for this turn: ask (wait for a human), "
        "dontAsk (default; refuse instead of waiting), or acceptEdits "
        "(ask about everything except in-workspace edits)",
    )
    parser.add_argument(
        "--temperature",
        dest="temperature",
        type=float,
        default=None,
        metavar="TEMP",
        help="[run] sampling temperature for this turn (0..2; default: "
        "the provider/agent configuration)",
    )
    parser.add_argument(
        "--output-format",
        dest="output_format",
        choices=["text", "json", "ndjson"],
        default="text",
        help="[run] output format: streamed text (default), one JSON object "
        "(like --json), or streamed NDJSON events plus a final result line "
        "(wins over --json when both are given)",
    )
    parser.add_argument(
        "--config",
        dest="config",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="[run] override a setting for this run only, e.g. "
        "goals.max_token_budget=1000; repeat for several (never written back)",
    )
    parser.add_argument(
        "--effort",
        dest="effort",
        default=None,
        metavar="LEVEL",
        help="[run] reasoning effort level for this turn (provider-specific)",
    )
    from nova.constants import DEFAULT_AGENT_KEY

    parser.add_argument(
        "--agent",
        default=DEFAULT_AGENT_KEY,
        help=f"Agent key (default: {DEFAULT_AGENT_KEY})",
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="[desktop] Load frontend from Vite dev server (http://localhost:5173) instead of built-in server",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="[web] Do not open the browser automatically",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=("[serve|web] Listen on this port instead of server.port"),
    )
    parser.add_argument(
        "--announce",
        action="store_true",
        help=(
            "[serve|web] Print the listening address on stdout as one JSON "
            "line, once the server answers"
        ),
    )
    args = parser.parse_args()
    if args.mode is None:
        # `-w` names a TUI launch explicitly, so it resolves the bare
        # invocation to tui even without a terminal; an explicit mode
        # (serve/run/...) combined with -w is rejected below.
        args.mode = "tui" if args.worktree is not None else _default_mode()
    if args.worktree is not None and args.mode != "tui":
        parser.error("--worktree/-w is only supported for the tui mode")
    if args.port is not None and not 1 <= args.port <= 65535:
        # A port of zero would let two shared backends boot against the same
        # database instead of the second one backing off to the first.
        parser.error("--port must be between 1 and 65535")
    if args.mode == "tui":
        if args.worktree is not None:
            # Set before _run_tui: its setdefault for NOVA_WORKSPACE_DIR
            # respects an existing value, and the TUI prefers the env over
            # its cwd after the chdir to the bundle directory.
            os.environ["NOVA_WORKSPACE_DIR"] = str(
                _prepare_cli_worktree(args.worktree, Path.cwd())
            )
        # The TUI client starts (or reuses) the backend itself: loading the
        # Python settings and configuring logging here would only slow down
        # the exec into bun.
        _run_tui()
        return
    from nova.settings import configure_logging, get_settings

    settings = get_settings()
    provider_names = settings.provider_names or []
    if args.provider is not None and args.provider not in provider_names:
        parser.error(
            "argument --provider/-p: invalid choice: "
            f"{args.provider!r} (choose from "
            f"{', '.join(repr(name) for name in provider_names)})"
        )

    configure_logging(settings, console=args.mode in ("serve", "web", "gateway"))

    try:
        if args.mode in (
            "run",
            "sessions",
            "rewind",
            "fork",
            "delete",
            "agent-import",
            "plugins",
            "profiles",
        ):
            try:
                code = _console_exit_code(args, settings)
            except Exception:
                # An exception that escapes here would leave the aiosqlite worker
                # thread holding the interpreter open: the traceback prints and
                # the process then hangs instead of exiting.
                import traceback

                traceback.print_exc()
                code = 1
            # A reader that closed the pipe (e.g. `| head -2`) makes this flush
            # raise; an unhandled raise here skips the exit below and the
            # interpreter then hangs on the non-daemon aiosqlite thread.
            for stream in (sys.stdout, sys.stderr):
                try:
                    stream.flush()
                except OSError:
                    pass
            os._exit(code)
        if args.mode == "websearch-stats":
            _print_web_search_stats(args.days)
            return
        if args.mode == "gateway":
            from nova.gateway.main import run as run_gateway

            asyncio.run(run_gateway())
            return
        if args.mode == "acp":
            from nova.acp import run_acp

            asyncio.run(
                run_acp(
                    settings,
                    agent_key=args.agent,
                    provider=args.provider,
                    model=args.model,
                    reasoning_effort=args.effort,
                )
            )
            return
        if args.mode == "desktop":
            # Imported here, not at the top: the desktop stack is ~90ms of
            # modules that `serve` and `web` do not need on the cold path.
            from nova.desktop.main import run_desktop

            run_desktop(settings=settings, dev=args.dev)
            return

        on_ready = None
        if args.mode == "web":
            # The web client is a client like the others: it joins the shared
            # backend, and only starts one when nothing is serving. The address
            # it opens is therefore the shared one, not a server of its own.
            project_root = Path(__file__).resolve().parent.parent
            settings = _web_settings(settings, project_root)
            if not args.no_open:
                on_ready = _open_web_browser

        # Imported here, not at the top: the server stack is 700ms+ of modules
        # that the console modes above never touch.
        from nova.server import run_server
        from nova.server.auth import UnsafeBindError

        try:
            asyncio.run(
                run_server(
                    settings=settings,
                    port=args.port,
                    announce=args.announce,
                    on_ready=on_ready,
                )
            )
        except UnsafeBindError as error:
            print(f"nova: {error}", file=sys.stderr)
            sys.exit(2)
    finally:
        try:
            from nova.mcp.manager import MCPManager

            loop = asyncio.new_event_loop()
            loop.run_until_complete(MCPManager.get_shared().shutdown())
            loop.close()
        except Exception:
            log.debug("MCP shutdown failed during exit", exc_info=True)


if __name__ == "__main__":
    main()
