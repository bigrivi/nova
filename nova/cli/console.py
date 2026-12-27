"""Console commands that run without a server: run, list, delete.

They drive :class:`ChatService` in-process instead of over HTTP, so ``nova run``
works in CI or a cron job with no backend listening, and ``nova sessions`` /
``nova delete`` work while the TUI is closed.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import fields, is_dataclass, replace
from pathlib import Path
from typing import TextIO

from nova.constants import DEFAULT_AGENT_KEY
from nova.server.ai_sdk_frames import iter_parts
from nova.server.chat_service import ChatService
from nova.server.schemas import ChatRequest
from nova.server.session_service import SessionService
from nova.settings import Settings
from nova.tools.permissions import PermissionMode

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NEEDS_INPUT = 2
EXIT_INTERRUPTED = 130

#: Frame type -> (exit code, dotted field with the message, status name).
#: ``data-nova-approval-required`` is in the table because a turn that stops to
#: ask cannot be answered from a console: leaving it out would park the process.
_TERMINAL: dict[str, tuple[int, str, str]] = {
    "finish": (EXIT_OK, "", "completed"),
    "abort": (EXIT_ERROR, "", "cancelled"),
    "error": (EXIT_ERROR, "errorText", "error"),
    "data-nova-input-required": (EXIT_NEEDS_INPUT, "data.message", "input_required"),
    "data-nova-approval-required": (
        EXIT_NEEDS_INPUT,
        "data.description",
        "approval_required",
    ),
}


def _field(part: dict[str, object], path: str) -> str:
    """Read a dotted field such as ``data.message`` from a frame part."""
    value: object = part
    for key in path.split(".") if path else ():
        value = value.get(key) if isinstance(value, dict) else None
    return str(value or "")


def _coerce_override(raw: str, current: object, key: str) -> object:
    """Coerce *raw* to the type of the field it overrides.

    Raises:
        ValueError: When the value does not parse as the field's type, or the
            field holds a type ``--config`` cannot express (a path, a mapping,
            ``None``, ...).
    """
    if isinstance(current, bool):
        lowered = raw.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        raise ValueError(f"{key}: expected true/false, got {raw!r}")
    if isinstance(current, int):
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f"{key}: expected an integer, got {raw!r}") from None
    if isinstance(current, float):
        try:
            return float(raw)
        except ValueError:
            raise ValueError(f"{key}: expected a number, got {raw!r}") from None
    if isinstance(current, str):
        return raw
    raise ValueError(
        f"{key}: a {type(current).__name__} field cannot be overridden via --config"
    )


def _apply_at[T](obj: T, parts: list[str], raw: str, key: str) -> T:
    """Replace the leaf named by *parts* on the frozen dataclass *obj*."""
    if not is_dataclass(obj) or isinstance(obj, type):
        raise ValueError(f"{key}: {parts[0]!r} is not a settings block")
    name = parts[0]
    if name not in {field.name for field in fields(obj)}:
        raise ValueError(f"{key}: unknown setting")
    if len(parts) == 1:
        return replace(obj, **{name: _coerce_override(raw, getattr(obj, name), key)})
    return replace(obj, **{name: _apply_at(getattr(obj, name), parts[1:], raw, key)})


def _apply_config_overrides(settings: Settings, pairs: list[str]) -> Settings:
    """Apply ``key=value`` *pairs* to *settings*, returning a new object.

    Keys are dotted paths drilled through frozen dataclass fields by current
    value type, e.g. ``goals.max_token_budget=1000`` or ``vision.enabled=true``.
    The override lives only in the returned object: nothing is written back to
    ``config.json``, so a headless run changes this run and no later one.

    Args:
        settings: Settings to override.
        pairs: ``key=value`` strings from repeated ``--config`` flags.

    Returns:
        A settings object with every override applied, in order.

    Raises:
        ValueError: On a malformed pair, an unknown key or path, or a value
            that does not parse as the target field's type.
    """
    result = settings
    for pair in pairs:
        key, separator, raw = pair.partition("=")
        key = key.strip()
        parts = key.split(".")
        if not separator or not key or any(not part for part in parts):
            raise ValueError(f"{pair!r}: expected key=value")
        result = _apply_at(result, parts, raw, key)
    return result


_TITLE_WIDTH = 60


async def run_prompt(
    prompt: str,
    *,
    settings: Settings,
    session_id: str | None = None,
    workspace_dir: str | None = None,
    agent_key: str = DEFAULT_AGENT_KEY,
    provider: str | None = None,
    model: str | None = None,
    max_turns: int | None = None,
    permission_mode: PermissionMode = "dontAsk",
    temperature: float | None = None,
    as_json: bool = False,
    output_format: str = "text",
    effort: str | None = None,
    config_overrides: list[str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Run one turn and return the process exit code.

    Args:
        prompt: The user message.
        settings: Runtime settings, normally from ``get_settings()``.
        session_id: Continue this session; a new one is created when omitted.
        workspace_dir: Workspace the tools are judged against; defaults to cwd.
        agent_key: Which agent answers.
        provider: Provider override for this turn.
        model: Model override for this turn.
        max_turns: Cap on agent loop iterations for this turn (maps to
            ``AgentConfig.max_iterations``); None keeps the built-in default.
        permission_mode: Permission mode for this turn. Defaults to
            ``dontAsk`` because nobody is at the keyboard to answer an
            approval prompt; ``ask`` and ``acceptEdits`` are available for
            callers that can handle the ``ask`` outcome.
        temperature: Sampling temperature for this turn's main model calls,
            in ``0..2`` (the ``ChatRequest`` range); ``None`` keeps the
            provider's configured behaviour.
        as_json: Emit one JSON object instead of streaming text to *out*.
        output_format: ``text`` (streamed deltas), ``json`` (one object, the
            same shape *as_json* emits) or ``ndjson`` (one JSON object per
            line: every stream part as its own line, then a final ``result``
            line). ``ndjson`` wins when both it and ``json``/``as_json`` are
            given. In ``ndjson`` the result line's ``subtype`` is ``success``
            only for a completed turn; every other outcome -- including
            ``input_required``/``approval_required``, which ``exitCode`` ``2``
            distinguishes -- is ``error``.
        effort: Reasoning level for this turn, forwarded untouched; levels a
            model does not accept are the backend's to drop or reject.
        config_overrides: ``key=value`` overrides applied to *settings* for
            this run only; nothing is written back to ``config.json``.
        out: Stream for the answer, defaults to stdout.
        err: Stream for diagnostics, defaults to stderr.

    Returns:
        ``0`` completed, ``1`` error or cancellation, ``2`` the turn needs a
        human (input or approval), ``130`` interrupted. A non-positive
        *max_turns*, a *temperature* outside ``0..2``, an empty *effort*, an
        unknown *output_format*, an unknown *permission_mode* or an invalid
        entry in *config_overrides* is rejected with ``1`` before
        anything runs, and a turn stopped by the cap surfaces as an ``error``
        frame, so it also exits ``1`` rather than growing a new code.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    if max_turns is not None and max_turns <= 0:
        err.write(
            f"nova run: --max-turns must be a positive integer, got {max_turns}\n"
        )
        return EXIT_ERROR
    if permission_mode not in ("ask", "dontAsk", "acceptEdits"):
        err.write(
            f"nova run: --permission-mode must be ask, dontAsk or acceptEdits, "
            f"got {permission_mode!r}\n"
        )
        return EXIT_ERROR
    if temperature is not None and not 0.0 <= temperature <= 2.0:
        err.write(
            f"nova run: --temperature must be between 0 and 2, got {temperature}\n"
        )
        return EXIT_ERROR
    if output_format not in ("text", "json", "ndjson"):
        err.write(
            f"nova run: --output-format must be text, json or ndjson, "
            f"got {output_format!r}\n"
        )
        return EXIT_ERROR
    if effort is not None and not effort.strip():
        err.write("nova run: --effort must not be empty\n")
        return EXIT_ERROR
    if config_overrides:
        try:
            settings = _apply_config_overrides(settings, config_overrides)
        except ValueError as error:
            err.write(f"nova run: --config: {error}\n")
            return EXIT_ERROR
    # ndjson wins over --json when both are given: the caller asked to stream,
    # and a single trailing object would silently drop every frame before it.
    is_ndjson = output_format == "ndjson"
    json_output = as_json or output_format == "json"
    service = ChatService(settings=settings)
    request = ChatRequest(
        session_id=session_id,
        message=prompt,
        provider=provider,
        model=model,
        reasoning_effort=effort,
        max_turns=max_turns,
        agent_key=agent_key,
        workspace_dir=workspace_dir or str(Path.cwd()),
        permission_mode=permission_mode,
        temperature=temperature,
    )

    stream = service.chat_stream_ai_sdk(request)
    resolved_session = session_id
    exit_code = EXIT_ERROR
    status = "error"
    final = ""
    streamed: list[str] = []
    usage: object = None
    has_usage = False
    started = time.monotonic()
    try:
        async for part in iter_parts(stream):
            kind = str(part.get("type") or "")
            if "usage" in part:
                usage = part["usage"]
                has_usage = True
            if is_ndjson:
                event = dict(part)
                event["type"] = kind
                out.write(json.dumps(event, ensure_ascii=False) + "\n")
                out.flush()
            if kind == "data-nova-session":
                data = part.get("data")
                if isinstance(data, dict):
                    resolved_session = data.get("sessionId") or resolved_session
                continue
            if kind == "text-delta":
                delta = str(part.get("delta") or "")
                streamed.append(delta)
                if not json_output and not is_ndjson:
                    out.write(delta)
                    out.flush()
                continue
            terminal = _TERMINAL.get(kind)
            if terminal is None:
                continue
            exit_code, field, status = terminal
            final = _field(part, field) if field else "".join(streamed)
            break
    finally:
        # A turn parked on a human is abandoned here; closing the generator is
        # what stops the agent from waiting on an answer no one will send.
        await stream.aclose()

    if is_ndjson:
        result: dict[str, object] = {
            "type": "result",
            "subtype": "success" if exit_code == EXIT_OK else "error",
            "status": status,
            "message": final or "".join(streamed),
            "sessionId": resolved_session,
            "durationMs": int((time.monotonic() - started) * 1000),
            "exitCode": exit_code,
        }
        if has_usage:
            result["usage"] = usage
        out.write(json.dumps(result, ensure_ascii=False) + "\n")
    elif json_output:
        out.write(
            json.dumps(
                {
                    "session_id": resolved_session,
                    "status": status,
                    "message": final or "".join(streamed),
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    elif not streamed:
        out.write(final + "\n")
    elif not "".join(streamed).endswith("\n"):
        out.write("\n")

    if exit_code != EXIT_OK:
        detail = final or status
        err.write(f"nova run: {status}: {detail}\n")
    return exit_code


async def list_sessions(
    *,
    settings: Settings,
    workspace_dir: str | None = None,
    all_workspaces: bool = False,
    as_json: bool = False,
    out: TextIO | None = None,
) -> int:
    """Print the user-visible sessions of one workspace, newest first.

    The default is the current directory, the same rule the TUI uses: a list that
    mixes every project on the machine is not a picker, it is a log.

    Args:
        settings: Runtime settings.
        workspace_dir: Workspace to list; defaults to the current directory.
        all_workspaces: Ignore the workspace filter (sessions from every project).
        as_json: Emit a JSON array instead of a table.
        out: Stream to write to, defaults to stdout.

    Returns:
        ``0`` on success.
    """
    out = out or sys.stdout
    workspace = None if all_workspaces else (workspace_dir or str(Path.cwd()))
    response = await SessionService(settings=settings).list_sessions(
        workspace_dir=workspace
    )
    items = response.items

    if as_json:
        out.write(
            json.dumps([item.model_dump() for item in items], ensure_ascii=False) + "\n"
        )
        return EXIT_OK

    if not items:
        if all_workspaces:
            out.write("No sessions\n")
        else:
            # Silence would read as "no sessions anywhere"; name the folder that
            # was searched and how to widen the search.
            out.write(f"No sessions in {workspace}\n")
            out.write("Use --all to list every workspace\n")
        return EXIT_OK

    rows = [
        (item.id, _format_time(item.updated_at), _one_line(item.title))
        for item in items
    ]
    id_width = max(len(row[0]) for row in rows)
    out.write(f"{'ID':<{id_width}}  {'UPDATED':<16}  TITLE\n")
    for session_id, updated, title in rows:
        out.write(f"{session_id:<{id_width}}  {updated:<16}  {title[:_TITLE_WIDTH]}\n")
    return EXIT_OK


async def delete_session(
    session_id: str,
    *,
    settings: Settings,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Delete one session and everything stored under it.

    Args:
        session_id: Id from ``nova sessions``.
        settings: Runtime settings.
        out: Stream for the confirmation, defaults to stdout.
        err: Stream for the failure, defaults to stderr.

    Returns:
        ``0`` when deleted, ``1`` when no such session exists.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    if await SessionService(settings=settings).delete_session(session_id):
        out.write(f"Deleted session {session_id}\n")
        return EXIT_OK
    err.write(f"No session {session_id}\n")
    return EXIT_ERROR


async def rewind(
    session_id: str,
    checkpoint_id: str | None,
    *,
    settings: Settings,
    files_only: bool = False,
    force: bool = False,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """List a session's rewind points, or roll back to one of them.

    Args:
        session_id: Session to rewind.
        checkpoint_id: A rewind point from the listing; None lists them instead.
        settings: Runtime settings.
        files_only: Restore files without dropping the conversation after them.
        force: Overwrite files that changed after the agent wrote them.
        out: Stream for results, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` on success, ``1`` when the session or checkpoint is unknown, or the
        session is mid-turn.
    """
    from nova import checkpoints as checkpoint_store
    from nova.session.errors import SessionBusy

    out = out or sys.stdout
    err = err or sys.stderr

    if checkpoint_id is None:
        items = checkpoint_store.list_checkpoints(session_id)
        if not items:
            out.write("No rewind points: no turn in this session changed a file\n")
            return EXIT_OK
        id_width = max(len(item.checkpoint_id) for item in items)
        out.write(f"{'CHECKPOINT':<{id_width}}  {'WHEN':<16}  FILES  LABEL\n")
        for item in items:
            label = _one_line(item.label)[:50]
            out.write(
                f"{item.checkpoint_id:<{id_width}}  "
                f"{_format_time(item.created_at):<16}  "
                f"{item.files:>5}  {label}\n"
            )
        return EXIT_OK

    try:
        result = await SessionService(settings=settings).rewind(
            session_id,
            checkpoint_id,
            force=force,
            keep_chat=files_only,
        )
    except SessionBusy as error:
        err.write(f"{error}\n")
        return EXIT_ERROR
    except FileNotFoundError as error:
        err.write(f"{error}\n")
        return EXIT_ERROR

    restored = result["restored"]
    deleted = result["deleted"]
    out.write(
        f"Restored {len(restored) if isinstance(restored, list) else 0} file(s), "
        f"deleted {len(deleted) if isinstance(deleted, list) else 0}, "
        f"dropped {result['dropped_messages']} message(s)\n"
    )
    skipped = result["skipped"]
    if isinstance(skipped, list):
        for item in skipped:
            if isinstance(item, dict):
                out.write(f"  skipped {item.get('path')}: {item.get('reason')}\n")
    if not result["chat_truncated"]:
        out.write("  conversation kept (checkpoint message no longer in history)\n")
    return EXIT_OK


async def fork(
    session_id: str,
    *,
    settings: Settings,
    message_id: str | None = None,
    title: str | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Copy a session's conversation into a new one.

    Args:
        session_id: Session to copy.
        settings: Runtime settings.
        message_id: Last message to include; omitted copies the whole history.
        title: Title for the copy.
        out: Stream for the new session id, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` when forked, ``1`` when the session, the cut point, or the idle
        state is missing.
    """
    from nova.session.errors import SessionBusy
    from nova.session.fork import ForkPointNotFound

    out = out or sys.stdout
    err = err or sys.stderr

    try:
        result = await SessionService(settings=settings).fork_session(
            session_id, message_id=message_id, title=title
        )
    except SessionBusy as error:
        err.write(f"{error}\n")
        return EXIT_ERROR
    except FileNotFoundError as error:
        err.write(f"{error}\n")
        return EXIT_ERROR
    except ForkPointNotFound as error:
        err.write(f"{error}\n")
        return EXIT_ERROR

    out.write(
        f"Forked into {result['session_id']} "
        f"({result['messages']} message(s), {result['title']})\n"
    )
    return EXIT_OK


def _format_time(updated_at: int) -> str:
    """Render a session timestamp as local ``YYYY-MM-DD HH:MM``.

    Stored timestamps are milliseconds; anything that looks like seconds is
    accepted too so a row written by an older build still prints.
    """
    if not updated_at:
        return "-"
    seconds = updated_at / 1000 if updated_at > 10_000_000_000 else updated_at
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))


def _one_line(title: str | None) -> str:
    """Collapse a title to one line so it cannot break the table layout."""
    collapsed = " ".join((title or "").split())
    return collapsed or "(untitled)"


async def import_agent(
    path: str,
    *,
    settings: Settings,
    key: str | None = None,
    parents: list[str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    dry_run: bool = False,
    strict: bool = False,
    update: bool = False,
    as_json: bool = False,
    scope: str = "user",
    workspace_dir: str | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Create or replace an agent from a Markdown definition.

    The same code path the HTTP import endpoint uses, so key derivation,
    conflicts and warnings cannot drift between the two.

    Args:
        path: The definition file.
        settings: Runtime settings.
        key: Explicit agent key; otherwise derived from the definition's name.
        parents: Primary agents to attach; any makes the agent a sub-agent.
        provider: Provider override (a definition's model alias is not
            resolvable on its own).
        model: Model override.
        dry_run: Parse and report without writing anything.
        strict: Return ``EXIT_NEEDS_INPUT`` and write nothing when the
            definition loses information in translation.
        update: Replace an existing agent with the same key.
        as_json: Emit JSON instead of text.
        scope: ``user`` (default) or ``project``.
        workspace_dir: Target workspace for ``project`` scope, passed as
            ``--workspace``; required there.
        out: Stream for the report, defaults to stdout.
        err: Stream for warnings, defaults to stderr.

    Returns:
        ``EXIT_OK`` on success, ``EXIT_ERROR`` on a bad file or key,
        ``EXIT_NEEDS_INPUT`` when the caller must decide (a conflict, or a
        ``--strict`` definition with warnings).
    """
    from nova.config.agent_import import AgentImportError
    from nova.config.agent_import_service import (
        AgentExistsError,
        import_agent_definition,
    )

    out = out or sys.stdout
    err = err or sys.stderr
    if scope == "project" and not (workspace_dir and workspace_dir.strip()):
        err.write("Project scope requires --workspace.\n")
        return EXIT_ERROR
    source = Path(path).expanduser()
    try:
        content = source.read_text(encoding="utf-8")
    except OSError as error:
        err.write(f"Cannot read {source}: {error}\n")
        return EXIT_ERROR

    async def run(dry: bool):
        return await import_agent_definition(
            settings,
            content=content,
            source_name=source.stem,
            key=key,
            parent_ids=parents,
            provider=provider,
            model=model,
            update=update,
            dry_run=dry,
            scope=scope,
            workspace_dir=workspace_dir,
        )

    try:
        # --strict is a validation pass: parse and resolve first, write only when
        # the definition survives translation unchanged.
        outcome = await run(dry_run or strict)
    except AgentExistsError as error:
        err.write(f"{error}. Re-run with --update to replace it.\n")
        return EXIT_NEEDS_INPUT
    except AgentImportError as error:
        err.write(f"{error}\n")
        return EXIT_ERROR

    if strict and outcome.warnings:
        for warning in outcome.warnings:
            err.write(f"warning: {warning}\n")
        err.write("Refusing to import under --strict; nothing was written.\n")
        return EXIT_NEEDS_INPUT

    if strict and not dry_run:
        try:
            outcome = await run(dry=False)
        except (AgentImportError, AgentExistsError) as error:  # pragma: no cover
            err.write(f"{error}\n")
            return EXIT_ERROR

    if as_json:
        out.write(
            json.dumps(
                {
                    "key": outcome.key,
                    "agent": outcome.agent,
                    "warnings": outcome.warnings,
                    "written": outcome.written,
                    "replaced": outcome.replaced,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        return EXIT_OK

    agent = outcome.agent
    verb = "Would import" if not outcome.written else "Imported"
    replaced = " (replaced)" if outcome.replaced else ""
    out.write(
        f"{verb} '{outcome.key}'{replaced}: {agent.get('name', '')} "
        f"[{agent.get('mode', 'primary')}, {agent.get('posture', 'full')}]\n"
    )
    for warning in outcome.warnings:
        err.write(f"warning: {warning}\n")
    return EXIT_OK
