"""Config file IO, credential storage, and environment-variable resolution."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any


def nova_home() -> Path:
    """The Nova state directory: ``$NOVA_HOME``, or ``~/.nova``.

    Every place that needs to know where Nova keeps its files asks here.
    Reading ``NOVA_HOME`` at each call site is how one of them ended up
    reading ``~/.nova`` while everything around it honoured the override.
    """
    return Path(os.getenv("NOVA_HOME", Path.home() / ".nova")).expanduser()


def _default_model_for_provider_type(provider_type: str) -> str:
    if provider_type == "ollama":
        return "gemma4:26b"
    if provider_type == "anthropic":
        return "claude-sonnet-4-5"
    return ""


def _resolve_openai_api_key() -> str:
    return (
        os.getenv("NOVA_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    ).strip()


def _resolve_ollama_base_url() -> str:
    return (
        os.getenv(
            "NOVA_OLLAMA_BASE_URL",
            os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        ).strip()
        or "http://localhost:11434"
    )


def _resolve_openai_base_url() -> str:
    return (
        os.getenv("NOVA_OPENAI_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip()


def _build_default_config_payload() -> dict[str, Any]:
    return {
        "providers": {},
        "code_mode": {"enabled": False},
        "orchestration_profiles": {"active": "", "extends": {}, "profiles": {}},
        "server": {
            "host": "127.0.0.1",
            "port": DEFAULT_SERVER_PORT,
            "log_level": "INFO",
        },
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write *payload* atomically, keeping the file private.

    A plain write is visible to a concurrent reader half-finished, and the server
    now re-reads this file whenever its mtime changes: a truncated read would
    raise and (worse) look like a broken config. Writing beside the target and
    renaming makes the swap atomic on the same filesystem.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    try:
        # The config file holds provider API keys and the LAN auth password.
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    os.replace(temporary, path)


def _ensure_config_file(home: Path, *, ensure: bool = True) -> Path:
    config_path = home / "config.json"
    if ensure and not config_path.exists():
        _write_json(config_path, _build_default_config_payload())
    return config_path


def _load_config_payload(config_path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid Nova config JSON at {config_path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(
            f"Invalid Nova config at {config_path}: top-level JSON value must be an object"
        )
    return payload


_ENV_REFERENCE = re.compile(r"^\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")


def resolve_secret(value: object) -> str:
    """Resolve one config value, allowing a secret to stay out of the file.

    ``{"api_key": "{env:OPENAI_API_KEY}"}`` reads the variable at load time, so
    a config that is read, copied, or committed never carries the key itself. A
    variable that is unset resolves to an empty string, which the provider then
    treats as "no key" instead of sending the literal template.

    Args:
        value: The configured value; anything that is not a ``{env:NAME}``
            template is returned unchanged.

    Returns:
        The resolved string, or ``""`` when the named variable is unset.
    """
    text = str(value or "")
    match = _ENV_REFERENCE.match(text.strip())
    if match is None:
        return text
    return os.getenv(match.group(1), "").strip()


CREDENTIALS_NAME = "credentials.json"

#: The port Nova listens on when the config names none. High and odd on purpose:
#: every client asks for this backend, so it must not be a number other software
#: on the machine already holds, and it must be fixed so a second contender that
#: cannot bind backs off to the one that holds it.
DEFAULT_SERVER_PORT = 51789


def _load_credentials(home: Path) -> dict[str, str]:
    """Read provider API keys kept outside the config file.

    Keys live here so a provider can be "connected" without the config gaining
    an entry: the value belongs to the machine, not to the file people read,
    diff, and commit.
    """
    try:
        payload = json.loads((home / CREDENTIALS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = payload.get("providers") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(provider): str(entry.get("api_key", "")).strip()
        for provider, entry in raw.items()
        if isinstance(entry, dict) and str(entry.get("api_key", "")).strip()
    }


def _write_credentials(home: Path, providers: dict[str, str]) -> None:
    """Persist provider keys, dropping providers that no longer have one."""
    payload = {
        "providers": {
            provider: {"api_key": api_key}
            for provider, api_key in providers.items()
            if api_key.strip()
        }
    }
    _write_json(home / CREDENTIALS_NAME, payload)
