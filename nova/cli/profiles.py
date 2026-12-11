"""Orchestration profile commands: nova profiles <list|use>.

They switch ``config.json`` ``orchestration_profiles.active`` without a
server, the same way ``nova sessions`` works without one. The prompt freezes
the profile route when the session is built, so a switch only reaches turns in
new sessions.
"""

from __future__ import annotations

import json
import sys
from typing import TextIO

from nova.cli.console import EXIT_ERROR, EXIT_OK
from nova.settings import Settings, _load_config_payload, _write_json


async def list_profiles(
    settings: Settings,
    as_json: bool = False,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """List orchestration profiles and return the process exit code.

    Args:
        settings: Runtime settings, normally from ``get_settings()``.
        as_json: Emit ``{"active": ..., "profiles": {...}}`` instead of text.
        out: Stream to write to, defaults to stdout.
        err: Unused, kept so every console command takes the same streams.

    Returns:
        ``0`` on success.
    """
    del err
    out = out or sys.stdout
    active = settings.orchestration_profiles.active
    profiles = settings.orchestration_profiles.profiles

    if as_json:
        out.write(
            json.dumps({"active": active, "profiles": profiles}, ensure_ascii=False)
            + "\n"
        )
        return EXIT_OK

    out.write(f"active: {active or '(none)'}\n")
    if not profiles:
        out.write("no profiles configured; add orchestration_profiles to config.json\n")
        return EXIT_OK
    for name in sorted(profiles):
        marker = " (active)" if name == active else ""
        out.write(f"{name}{marker}:\n")
        for agent_key in sorted(profiles[name]):
            out.write(f"  {agent_key} -> {profiles[name][agent_key]}\n")
    return EXIT_OK


async def use_profile(
    name: str,
    settings: Settings,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Set the active orchestration profile and return the exit code.

    Only ``orchestration_profiles.active`` changes; every other config key is
    left alone.

    Args:
        name: Profile name from ``orchestration_profiles.profiles``.
        settings: Runtime settings, normally from ``get_settings()``.
        out: Stream for the confirmation, defaults to stdout.
        err: Stream for failures, defaults to stderr.

    Returns:
        ``0`` when switched, ``1`` when the profile is unknown or the config
        file cannot be written.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    if name not in settings.orchestration_profiles.profiles:
        err.write(f"unknown profile {name!r}\n")
        return EXIT_ERROR
    if settings.config_path is None:
        err.write("cannot switch profile: config path is unknown\n")
        return EXIT_ERROR
    payload = _load_config_payload(settings.config_path)
    raw = payload.get("orchestration_profiles")
    if not isinstance(raw, dict):
        raw = {"profiles": dict(settings.orchestration_profiles.profiles)}
        payload["orchestration_profiles"] = raw
    raw["active"] = name
    _write_json(settings.config_path, payload)
    out.write(
        f"active profile set to {name}; open a new session for it to take effect\n"
    )
    return EXIT_OK
