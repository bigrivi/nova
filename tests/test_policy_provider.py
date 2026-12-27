"""The policy provider seam drives every axis that reads permissions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nova.policy import (
    FilePolicyProvider,
    get_policy_provider,
    set_policy_provider,
)
from nova.tools.permissions import PermissionMode, permissions_path
from nova.tools.shell.policy import default_rule_set
from nova.tools.tool_policy import build_tool_policy


@pytest.fixture(autouse=True)
def _reset_policy_provider() -> None:
    yield
    set_policy_provider(None)


class _StaticProvider:
    """A provider answering from fixed in-memory values."""

    def __init__(
        self, payload: dict[str, Any], mode: PermissionMode = "dontAsk"
    ) -> None:
        self._payload = payload
        self._mode = mode

    def permissions(self) -> dict[str, Any]:
        return self._payload

    def permission_mode(self) -> PermissionMode:
        return self._mode


def _write_permissions(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_file_provider_reads_permissions_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NOVA_SHELL_RULES", raising=False)
    payload = {
        "mode": "dontAsk",
        "tools": {"write": "ask"},
        "shell": {"allow": ["git push *"]},
    }
    _write_permissions(permissions_path(), payload)
    set_policy_provider(None)

    provider = get_policy_provider()

    assert isinstance(provider, FilePolicyProvider)
    assert provider.permissions() == payload
    assert provider.permission_mode() == "dontAsk"
    assert default_rule_set().classify("git push --force origin main").allowed


def test_custom_provider_drives_tool_policy_and_shell_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NOVA_SHELL_RULES", raising=False)
    payload = {
        "mode": "acceptEdits",
        "block_reads_outside_workspace": True,
        "tools": {"write": "deny", "web_fetch": "ask"},
        "shell": {"allow": ["git push *"]},
    }
    provider = _StaticProvider(payload, mode="acceptEdits")
    set_policy_provider(provider)

    assert get_policy_provider() is provider
    assert get_policy_provider().permissions() == payload
    assert get_policy_provider().permission_mode() == "acceptEdits"

    policy = build_tool_policy(provider.permissions())
    assert policy.effect_for("write") == "deny"
    assert policy.effect_for("web_fetch") == "ask"
    assert policy.effect_for("read") == "allow"
    assert policy.block_reads is True

    assert default_rule_set().classify("git push --force origin main").allowed
    assert default_rule_set().classify("chmod 777 f").needs_approval


def test_swapping_provider_invalidates_shell_rule_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NOVA_SHELL_RULES", raising=False)
    set_policy_provider(_StaticProvider({"shell": {"allow": ["git push *"]}}))
    first = default_rule_set()
    assert first.classify("git push --force origin main").allowed

    set_policy_provider(_StaticProvider({"shell": {"allow": []}}))
    second = default_rule_set()

    assert second is not first
    assert second.classify("git push --force origin main").needs_approval


def test_clearing_provider_restores_file_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NOVA_SHELL_RULES", raising=False)
    payload = {"mode": "ask", "shell": {"allow": ["git push *"]}}
    _write_permissions(permissions_path(), payload)
    set_policy_provider(_StaticProvider({"shell": {"allow": []}}))
    assert default_rule_set().classify("git push --force origin main").needs_approval

    set_policy_provider(None)

    assert isinstance(get_policy_provider(), FilePolicyProvider)
    assert get_policy_provider().permissions() == payload
    assert get_policy_provider().permission_mode() == "ask"
    assert default_rule_set().classify("git push --force origin main").allowed


def test_shell_rules_env_override_still_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    override = tmp_path / "shell-rules.json"
    _write_permissions(override, {"shell": {"allow": ["git push *"]}})
    monkeypatch.setenv("NOVA_SHELL_RULES", str(override))
    set_policy_provider(_StaticProvider({"shell": {"allow": ["chmod 777 *"]}}))

    rules = default_rule_set()

    assert rules.classify("git push --force origin main").allowed
    assert rules.classify("chmod 777 f").needs_approval


def test_permissions_route_reflects_custom_provider() -> None:
    from nova.server.routers.permissions import router

    payload = {
        "mode": "dontAsk",
        "block_reads_outside_workspace": True,
        "shell": {
            "allow": ["git status *"],
            "ask": [{"description": "pushing", "match": "git push *"}],
            "disable": ["recursive delete"],
        },
        "tools": {"write": "ask"},
    }
    _write_permissions(permissions_path(), {"mode": "ask", "tools": {}})
    set_policy_provider(_StaticProvider(payload, mode="dontAsk"))
    app = FastAPI()
    app.include_router(router)

    body = TestClient(app).get("/api/permissions").json()

    assert body["mode"] == "dontAsk"
    assert body["path"] == str(permissions_path())
    assert body["configured"] is True
    assert body["block_reads_outside_workspace"] is True
    assert body["shell_allow"] == ["git status *"]
    assert body["shell_ask"] == [{"description": "pushing", "match": "git push *"}]
    assert body["shell_disable"] == ["recursive delete"]
    assert body["tools"] == [{"name": "write", "effect": "ask"}]
