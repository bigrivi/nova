"""MCP secret references in stdio env and HTTP headers."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from nova.mcp import transport as transport_module
from nova.mcp.transport import create_transport


def _resolved_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return the config the wrapper forwards to the underlying factory.

    Args:
        config: The server config passed to ``create_transport``.

    Returns:
        The resolved config seen by the novakit factory.
    """
    with patch.object(transport_module, "_create_transport") as factory:
        create_transport(config)
    return factory.call_args[0][0]


def _with_nova_home(monkeypatch: Any, home: Path) -> None:
    """Point secret file resolution at a temporary NOVA_HOME.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        home: Directory used as ``config_path.parent``.
    """
    fake = SimpleNamespace(config_path=home / "config.json")
    monkeypatch.setattr(transport_module, "get_settings", lambda: fake)


def test_env_hit_resolves_stdio_env(monkeypatch: Any) -> None:
    """An existing variable fills the referenced env value."""
    monkeypatch.setenv("NOVA_TEST_MCP_TOKEN", "s3cr3t")
    config = {"command": "srv", "env": {"TOKEN": "{env:NOVA_TEST_MCP_TOKEN}"}}

    resolved = _resolved_config(config)

    assert resolved["env"] == {"TOKEN": "s3cr3t"}


def test_missing_env_resolves_to_empty(monkeypatch: Any) -> None:
    """An unset variable resolves to an empty string, not the literal."""
    monkeypatch.delenv("NOVA_TEST_MCP_ABSENT", raising=False)
    config = {"command": "srv", "env": {"TOKEN": "{env:NOVA_TEST_MCP_ABSENT}"}}

    resolved = _resolved_config(config)

    assert resolved["env"] == {"TOKEN": ""}


def test_file_reference_resolves_relative_to_nova_home(
    monkeypatch: Any, tmp_path: Path
) -> None:
    """A relative file reference reads below NOVA_HOME and strips whitespace."""
    _with_nova_home(monkeypatch, tmp_path)
    (tmp_path / "token.txt").write_text("  file-secret\n", encoding="utf-8")
    config = {"command": "srv", "env": {"TOKEN": "{file:token.txt}"}}

    resolved = _resolved_config(config)

    assert resolved["env"] == {"TOKEN": "file-secret"}


def test_missing_file_resolves_to_empty(monkeypatch: Any, tmp_path: Path) -> None:
    """A missing secret file resolves to an empty string."""
    _with_nova_home(monkeypatch, tmp_path)
    config = {"command": "srv", "env": {"TOKEN": "{file:no-such-file.txt}"}}

    resolved = _resolved_config(config)

    assert resolved["env"] == {"TOKEN": ""}


def test_headers_and_env_both_resolve(monkeypatch: Any, tmp_path: Path) -> None:
    """Header refs on remote configs and env refs on local ones both resolve."""
    monkeypatch.setenv("NOVA_TEST_MCP_BEARER", "Bearer abc123")
    _with_nova_home(monkeypatch, tmp_path)
    (tmp_path / "key.txt").write_text("local-key", encoding="utf-8")
    (tmp_path / "header.txt").write_text("Bearer file-header", encoding="utf-8")

    remote = _resolved_config(
        {
            "url": "http://localhost:3000/mcp",
            "headers": {"Authorization": "{env:NOVA_TEST_MCP_BEARER}"},
        }
    )
    local = _resolved_config({"command": "srv", "env": {"API_KEY": "{file:key.txt}"}})
    remote_file = _resolved_config(
        {
            "url": "http://localhost:3000/mcp",
            "headers": {"Authorization": "{file:header.txt}"},
        }
    )

    assert remote["headers"] == {"Authorization": "Bearer abc123"}
    assert local["env"] == {"API_KEY": "local-key"}
    assert remote_file["headers"] == {"Authorization": "Bearer file-header"}


def test_literal_and_partial_references_stay_untouched() -> None:
    """Plain values and embedded refs are passed through without expansion."""
    config = {
        "command": "srv",
        "env": {
            "LITERAL": "Bearer token",
            "PARTIAL": "Bearer {env:NOVA_TEST_MCP_TOKEN}",
        },
    }
    headers = {
        "url": "http://localhost:3000/mcp",
        "headers": {"Authorization": "Bearer {env:NOVA_TEST_MCP_TOKEN}"},
    }

    resolved_env = _resolved_config(config)
    resolved_headers = _resolved_config(headers)

    assert resolved_env["env"] == config["env"]
    assert resolved_headers["headers"] == headers["headers"]


def test_input_config_is_not_mutated(monkeypatch: Any) -> None:
    """Resolution builds new mappings instead of rewriting the caller dict."""
    monkeypatch.setenv("NOVA_TEST_MCP_TOKEN", "s3cr3t")
    env = {"TOKEN": "{env:NOVA_TEST_MCP_TOKEN}"}
    headers = {"Authorization": "{env:NOVA_TEST_MCP_TOKEN}"}
    local = {"command": "srv", "env": env}
    remote = {"url": "http://localhost:3000/mcp", "headers": headers}

    _resolved_config(local)
    _resolved_config(remote)

    assert env == {"TOKEN": "{env:NOVA_TEST_MCP_TOKEN}"}
    assert headers == {"Authorization": "{env:NOVA_TEST_MCP_TOKEN}"}
    assert local == {"command": "srv", "env": env}
    assert remote == {"url": "http://localhost:3000/mcp", "headers": headers}


def test_unreadable_file_raises_actionable_error(
    monkeypatch: Any, tmp_path: Path
) -> None:
    """Unreadable secret files raise without leaking file bytes."""
    _with_nova_home(monkeypatch, tmp_path)
    secret = tmp_path / "binary.bin"
    secret.write_bytes(b"\xff\xfe\x00\x01 not text")

    with (
        patch.object(transport_module, "_create_transport"),
        pytest.raises(ValueError, match="secret file") as exc_info,
    ):
        create_transport({"command": "srv", "env": {"TOKEN": "{file:binary.bin}"}})

    message = str(exc_info.value)
    assert str(secret) in message
    assert "codec" not in message
    assert exc_info.value.__cause__ is None

    with (
        patch.object(transport_module, "_create_transport"),
        pytest.raises(ValueError, match="read failed") as dir_info,
    ):
        create_transport({"command": "srv", "env": {"TOKEN": "{file:.}"}})

    assert str(tmp_path) in str(dir_info.value)
