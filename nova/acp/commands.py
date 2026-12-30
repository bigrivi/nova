"""Expand Nova custom slash commands for ACP prompts."""

from __future__ import annotations

import re
from pathlib import Path

from nova.server.routers.slash_commands import discover_commands

_PLACEHOLDER = re.compile(r"\$\{([^}]*)\}|\$ARGUMENTS\b|\$@|\$(\d+)")
_COMMAND = re.compile(r"^/([^\s]+)(?:\s+([\s\S]*))?$")


def split_args(raw: str) -> list[str]:
    """Split an argument string on whitespace, honouring quotes.

    Args:
        raw: Raw argument text after the command name.

    Returns:
        Parsed positional arguments.
    """
    args: list[str] = []
    current = ""
    has_token = False
    quote: str | None = None
    for char in raw:
        if quote is not None:
            if char == quote:
                quote = None
            else:
                current += char
            continue
        if char in ('"', "'"):
            quote = char
            has_token = True
        elif char.isspace():
            if has_token:
                args.append(current)
                current = ""
                has_token = False
        else:
            current += char
            has_token = True
    if has_token:
        args.append(current)
    return args


def expand_custom_command(body: str, raw_args: str) -> str:
    """Expand argument placeholders in a custom command body.

    Supports ``$ARGUMENTS``/``$@``/``${@}`` (raw args), ``$1..$N``/``${N}``,
    ``${N:-default}``, ``${@:-default}`` and ``${@:N[:L]}``. Unknown braced
    placeholders stay untouched, and expanded text is never rescanned.

    Args:
        body: Command markdown body.
        raw_args: Raw argument text typed after the command name.

    Returns:
        The expanded command text.
    """
    raw = raw_args.strip()
    args = split_args(raw_args)

    def replace(match: re.Match[str]) -> str:
        braced = match.group(1)
        digits = match.group(2)
        if braced is not None:
            return _expand_braced(match.group(0), braced, raw, args)
        if digits is not None:
            index = int(digits) - 1
            return args[index] if 0 <= index < len(args) else ""
        return raw

    return _PLACEHOLDER.sub(replace, body)


def _expand_braced(match: str, inner: str, raw: str, args: list[str]) -> str:
    if inner in ("ARGUMENTS", "@"):
        return raw
    at_default = re.fullmatch(r"@:-([\s\S]*)", inner)
    if at_default is not None:
        return at_default.group(1) if not args else raw
    at_slice = re.fullmatch(r"@:(\d+)(?::(\d+))?", inner)
    if at_slice is not None:
        start = max(1, int(at_slice.group(1)))
        if start > len(args):
            return ""
        if at_slice.group(2) is None:
            return " ".join(args[start - 1 :])
        length = int(at_slice.group(2))
        return " ".join(args[start - 1 : start - 1 + length])
    positional_default = re.fullmatch(r"(\d+):-([\s\S]*)", inner)
    if positional_default is not None:
        index = int(positional_default.group(1)) - 1
        value = args[index] if 0 <= index < len(args) else ""
        return value or positional_default.group(2)
    if inner.isdigit():
        index = int(inner) - 1
        return args[index] if 0 <= index < len(args) else ""
    return match


def expand_slash_command(text: str, workspace: Path, home: Path) -> str:
    """Expand a leading custom slash command when the name is known.

    Args:
        text: Prompt text sent by the ACP client.
        workspace: Session workspace containing ``.nova/commands``.
        home: Nova home containing user commands.

    Returns:
        Expanded command body, or the original text when it is not a known
        custom command.
    """
    match = _COMMAND.match(text.strip())
    if match is None:
        return text
    name = match.group(1).lower()
    raw_args = match.group(2) or ""
    for command in discover_commands(workspace, home):
        if str(command.get("name") or "").lower() == name:
            return expand_custom_command(str(command.get("body") or ""), raw_args)
    return text
