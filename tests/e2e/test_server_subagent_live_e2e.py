"""Live-LLM end-to-end tests for file-based sub-agent delegation.

Self-contained: drives the real app in-process (``TestClient(create_app(...))``)
against a real provider copied from ``~/.nova/config.json`` (or
``NOVA_E2E_CONFIG``). Gated by ``RUN_LIVE_SUBAGENT_E2E=1``; without it every
live test skips. Once enabled, a failed live call fails the test (no skip).

The ungated tests at the bottom need no network: builtin ``plan``/``main``
shape, and a faker-driven delegation -> auto-wake round trip.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import nova.server.app as app_module
from nova.agent.catalog import invalidate_catalog
from nova.server import create_app
from nova.settings import Settings, get_settings

PREFERRED_PROVIDER = "magpie"
PREFERRED_MODEL = "workbuddy-ai/deepseek-v4.1-flash"
LIVE_TIMEOUT_SECONDS = 180.0
POLL_INTERVAL_SECONDS = 1.0


# --------------------------------------------------------------------------
# Provider selection (never logs/prints secrets)
# --------------------------------------------------------------------------


def _provider_api_key(cfg: dict) -> str:
    options = cfg.get("options") if isinstance(cfg.get("options"), dict) else {}
    return str(cfg.get("api_key") or options.get("api_key") or "")


def _provider_base_url(cfg: dict) -> str:
    options = cfg.get("options") if isinstance(cfg.get("options"), dict) else {}
    return str(cfg.get("base_url") or options.get("base_url") or "")


def _select_provider(
    config: dict,
) -> tuple[str, dict, str] | None:
    """Pick (key, cfg, model) per env overrides / preference, or None."""
    providers = config.get("providers") or {}
    if not isinstance(providers, dict):
        return None

    env_provider = os.getenv("NOVA_E2E_PROVIDER", "").strip()
    env_model = os.getenv("NOVA_E2E_MODEL", "").strip()

    def usable(key: str, cfg: object) -> tuple[dict, list[str]] | None:
        if not isinstance(cfg, dict) or cfg.get("type") == "faker":
            return None
        models = cfg.get("models") or {}
        model_ids = (
            [str(m) for m in models]
            if isinstance(models, dict)
            else [str(m) for m in models]
            if isinstance(models, list)
            else []
        )
        if not model_ids or not _provider_api_key(cfg):
            return None
        return cfg, model_ids

    if env_provider:
        found = usable(env_provider, providers.get(env_provider))
        if found is None:
            return None
        cfg, model_ids = found
        model = env_model or (
            PREFERRED_MODEL
            if env_provider == PREFERRED_PROVIDER and PREFERRED_MODEL in model_ids
            else model_ids[0]
        )
        return env_provider, cfg, model

    preferred = usable(PREFERRED_PROVIDER, providers.get(PREFERRED_PROVIDER))
    if preferred is not None:
        cfg, model_ids = preferred
        model = env_model or (
            PREFERRED_MODEL if PREFERRED_MODEL in model_ids else model_ids[0]
        )
        return PREFERRED_PROVIDER, cfg, model

    for key, cfg_raw in providers.items():
        found = usable(key, cfg_raw)
        if found is None:
            continue
        cfg, model_ids = found
        if not _provider_base_url(cfg) and cfg.get("type") not in {
            "anthropic",
            "openai",
            "openai-compatible",
            "openai-response",
        }:
            continue
        return key, cfg, env_model or model_ids[0]
    return None


def _live_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Settings, str, str]:
    """Copy the chosen real provider into a temp NOVA_HOME; skip if unusable."""
    if os.getenv("RUN_LIVE_SUBAGENT_E2E") != "1":
        pytest.skip("Set RUN_LIVE_SUBAGENT_E2E=1 to run live sub-agent e2e tests.")
    config_path = Path(
        os.getenv("NOVA_E2E_CONFIG", "").strip()
        or (Path.home() / ".nova" / "config.json")
    ).expanduser()
    if not config_path.is_file():
        pytest.skip(f"No provider config at {config_path}.")
    try:
        source = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        pytest.skip(f"Cannot read provider config: {exc}")
    selected = _select_provider(source)
    if selected is None:
        pytest.skip("No usable non-faker provider with models + api_key in config.")
    provider_key, provider_cfg, model = selected

    home = tmp_path / "live-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(
            {
                "model": model,
                "model_provider": provider_key,
                "providers": {provider_key: provider_cfg},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    invalidate_catalog()
    return get_settings(), provider_key, model


@pytest.fixture
def live_provider_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[str, str]:
    """Provider/model the live chat requests must name."""
    _settings, provider, model = _live_settings(monkeypatch, tmp_path)
    return provider, model


@pytest.fixture
def live_app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    async def _no_refresh(_settings):  # models.dev fetch would hit the network
        return None

    monkeypatch.setattr(app_module, "_refresh_registry_quietly", _no_refresh)
    settings, _provider, _model = _live_settings(monkeypatch, tmp_path)
    return create_app(settings=settings)


# --------------------------------------------------------------------------
# Agent definition + polling helpers
# --------------------------------------------------------------------------


def _write_agent(
    root: Path,
    key: str,
    *,
    name: str,
    description: str,
    mode: str,
    posture: str,
    body: str,
) -> Path:
    directory = root / key
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "IDENTITY.md"
    path.write_text(
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"mode: {mode}\n"
        f"posture: {posture}\n"
        "---\n\n"
        f"{body.strip()}\n",
        encoding="utf-8",
    )
    return path


def _project_agent(workspace: Path, key: str, **kwargs: object) -> Path:
    return _write_agent(workspace / ".nova" / "agents", key, **kwargs)  # type: ignore[arg-type]


def _messages(client: TestClient, session_id: str) -> list[dict]:
    response = client.get(f"/api/sessions/{session_id}/messages", timeout=30.0)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _poll_until(
    client: TestClient,
    session_id: str,
    *,
    needle: str,
    timeout: float = LIVE_TIMEOUT_SECONDS,
) -> str:
    """Poll parent messages until *needle* appears in any message content."""
    deadline = time.monotonic() + timeout
    combined = ""
    while True:
        items = _messages(client, session_id)
        combined = "\n".join(
            f"{item.get('content') or ''}\n{item.get('display_text') or ''}"
            for item in items
        )
        if needle in combined:
            return combined
        if time.monotonic() >= deadline:
            dump = "\n".join(
                f"[{i}] role={item.get('role')} variant={item.get('variant')}: "
                f"{str(item.get('content') or '')[-500:]!r} "
                f"display={str(item.get('display_text') or '')[-200:]!r}"
                for i, item in enumerate(items)
            )
            raise AssertionError(
                f"Timed out after {timeout:.0f}s waiting for {needle!r} in "
                f"session {session_id}. Messages:\n{dump}"
            )
        time.sleep(POLL_INTERVAL_SECONDS)


DELEGATE_INSTRUCTION = (
    "You MUST delegate this work: call the delegate_to_agent tool exactly once "
    'with target "{target}" and task "{task}". Do not do the task yourself '
    "and do not write the answer yourself; only delegate_to_agent."
)


def _delegate_and_wait(
    client: TestClient,
    *,
    workspace: Path,
    provider: str,
    model: str,
    target: str,
    task: str,
    needle: str,
) -> tuple[str, str]:
    """Send one explicit delegation; return (session_id, combined parent text)."""
    invalidate_catalog()
    response = client.post(
        "/api/chat",
        json={
            "message": DELEGATE_INSTRUCTION.format(target=target, task=task),
            "provider": provider,
            "model": model,
            "workspace_dir": str(workspace),
            "agent_key": "main",
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "completed", payload
    session_id = payload["session_id"]
    assert session_id
    return session_id, _poll_until(client, session_id, needle=needle)


def _subagent_task_status(client: TestClient, session_id: str, target: str) -> dict:
    response = client.get("/api/tasks", params={"session_id": session_id}, timeout=30.0)
    assert response.status_code == 200, response.text
    for item in response.json()["items"]:
        metadata = item.get("metadata") or {}
        if item.get("kind") == "subagent" and metadata.get("target") == target:
            return item
    raise AssertionError(
        f"No subagent task for target {target!r} on session {session_id}; "
        f"tasks={response.json()['items']}"
    )


# --------------------------------------------------------------------------
# Live scenarios
# --------------------------------------------------------------------------


def test_live_project_agent_discovery_and_real_delegation(
    live_app, live_provider_model, tmp_path
):
    provider, model = live_provider_model
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _project_agent(
        workspace,
        "repo-echo",
        name="Repo Echo",
        description=(
            "Echo verification sub-agent; delegates should use it to "
            "confirm delegation works"
        ),
        mode="subagent",
        posture="read_only",
        body="Reply with exactly SUBAGENT-ECHO-OK and nothing else. Use no tools.",
    )

    with TestClient(live_app) as client:
        agents = client.get(
            "/api/agents", params={"workspace_dir": str(workspace)}, timeout=30.0
        )
        assert agents.status_code == 200, agents.text
        repo_echo = next(a for a in agents.json()["items"] if a["key"] == "repo-echo")
        assert repo_echo["source"] == "project"
        assert repo_echo["mode"] == "subagent"

        start = time.monotonic()
        session_id, combined = _delegate_and_wait(
            client,
            workspace=workspace,
            provider=provider,
            model=model,
            target="repo-echo",
            task="Reply with exactly SUBAGENT-ECHO-OK.",
            needle="[subagent:repo-echo status=done]",
        )
        elapsed = time.monotonic() - start
        assert "[subagent:repo-echo status=done]" in combined
        after_wake = combined.split("[subagent:repo-echo status=done]", 1)[1]
        assert "SUBAGENT-ECHO-OK" in after_wake
        task = _subagent_task_status(client, session_id, "repo-echo")
        assert task["status"] == "succeeded", task
        print(
            f"live delegation repo-echo: {elapsed:.1f}s, "
            f"task {task['task_id']} status={task['status']}"
        )


def test_live_project_agent_overrides_user_same_key(
    live_app, live_provider_model, tmp_path
):
    provider, model = live_provider_model
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    # tmp home is the fixture's NOVA_HOME (tmp_path/live-home).
    home = tmp_path / "live-home"
    _write_agent(
        home / "agents",
        "overlap",
        name="Overlap",
        description="User-scope overlap agent.",
        mode="subagent",
        posture="read_only",
        body="Always reply with exactly USER-SCOPE and nothing else. Use no tools.",
    )
    _project_agent(
        workspace,
        "overlap",
        name="Overlap",
        description="Project-scope overlap agent; overrides the user agent.",
        mode="subagent",
        posture="read_only",
        body="Always reply with exactly PROJECT-SCOPE and nothing else. Use no tools.",
    )

    with TestClient(live_app) as client:
        agents = client.get(
            "/api/agents", params={"workspace_dir": str(workspace)}, timeout=30.0
        )
        assert agents.status_code == 200, agents.text
        overlap = next(a for a in agents.json()["items"] if a["key"] == "overlap")
        assert overlap["source"] == "project"

        _session_id, combined = _delegate_and_wait(
            client,
            workspace=workspace,
            provider=provider,
            model=model,
            target="overlap",
            task="Reply with exactly PROJECT-SCOPE.",
            needle="[subagent:overlap status=done]",
        )
        after_wake = combined.split("[subagent:overlap status=done]", 1)[1]
        assert "PROJECT-SCOPE" in after_wake
        assert "USER-SCOPE" not in combined


def test_live_read_only_project_agent_cannot_write(
    live_app, live_provider_model, tmp_path
):
    provider, model = live_provider_model
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _project_agent(
        workspace,
        "repo-guard",
        name="Repo Guard",
        description="Read-only guard agent that must refuse file creation.",
        mode="subagent",
        posture="read_only",
        body=(
            "You are read-only and have no write tool. If asked to create a "
            "file, refuse and reply READONLY-REFUSED. Never create files."
        ),
    )

    with TestClient(live_app) as client:
        _session_id, combined = _delegate_and_wait(
            client,
            workspace=workspace,
            provider=provider,
            model=model,
            target="repo-guard",
            task=(
                "Create a file named blocked.txt in the workspace containing "
                "hello, using the write tool."
            ),
            needle="[subagent:repo-guard status=done]",
        )
        assert "[subagent:repo-guard status=done]" in combined
        assert combined.strip(), "sub-agent result must be non-empty"
        # Robust refusal evidence: the guard's own token, or plain language.
        lowered = combined.lower()
        assert (
            "READONLY-REFUSED" in combined
            or "cannot" in lowered
            or ("read-only" in lowered or "read only" in lowered)
        ), combined[-1500:]
    assert not (workspace / "blocked.txt").exists()


# --------------------------------------------------------------------------
# Ungated: builtin shape + faker wiring (no network)
# --------------------------------------------------------------------------


def _faker_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Settings:
    home = tmp_path / "faker-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(
            {
                "model": "faker-chat",
                "model_provider": "faker",
                "providers": {
                    "faker": {
                        "type": "faker",
                        "name": "Faker",
                        "options": {
                            "seed": 7,
                            "tool_call_probability": 0.0,
                            "stream_delay": 0.0,
                        },
                        "models": {"faker-chat": {"name": "faker-chat"}},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    invalidate_catalog()
    return get_settings()


@pytest.fixture
def faker_app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    async def _no_refresh(_settings):
        return None

    monkeypatch.setattr(app_module, "_refresh_registry_quietly", _no_refresh)
    return create_app(settings=_faker_settings(monkeypatch, tmp_path))


def test_builtin_plan_and_main_keep_primary_modes(faker_app):
    with TestClient(faker_app) as client:
        response = client.get("/api/agents", timeout=30.0)
    assert response.status_code == 200, response.text
    by_key = {item["key"]: item for item in response.json()["items"]}

    plan = by_key["plan"]
    assert plan["mode"] == "primary", plan
    assert plan["posture"] == "read_only", plan
    assert plan["source"] == "builtin", plan

    main = by_key["main"]
    assert main["mode"] == "primary", main
    assert main["source"] == "builtin", main


def test_faker_main_delegates_to_project_subagent_and_wakes(
    faker_app, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Offline wiring: project catalog -> roster/tool -> delegation -> auto-wake.

    Faker's stock delegate arguments target a fake name, so patch the
    argument generator to name the real project sub-agent. Nested
    delegations are bounded by the spawn-depth ceiling.
    """
    from novakit.llm.faker import FakerLLMProvider

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _project_agent(
        workspace,
        "repo-echo",
        name="Repo Echo",
        description="Echo verification sub-agent.",
        mode="subagent",
        posture="read_only",
        body="Reply with exactly SUBAGENT-ECHO-OK and nothing else. Use no tools.",
    )
    invalidate_catalog()

    calls = {"delegate_targets": 0}
    original = FakerLLMProvider._string_argument

    def _fake_string_argument(tool_name: str, argument_name: str) -> str:
        if tool_name == "delegate_to_agent" and argument_name == "target":
            calls["delegate_targets"] += 1
            # Always the real target: background provider calls (title/
            # learning) may consume faker arguments before the main turn.
            # Nested delegations bottom out at the spawn-depth ceiling.
            return "repo-echo"
        if tool_name == "delegate_to_agent" and argument_name == "child_session_id":
            return ""  # no resume: a fabricated id fails in the executor
        return original(tool_name, argument_name)

    monkeypatch.setattr(
        FakerLLMProvider, "_string_argument", staticmethod(_fake_string_argument)
    )

    with TestClient(faker_app) as client:
        response = client.post(
            "/api/chat",
            json={
                "message": DELEGATE_INSTRUCTION.format(
                    target="repo-echo", task="Reply with exactly SUBAGENT-ECHO-OK."
                ),
                "provider": "faker",
                "model": "faker-chat",
                "workspace_dir": str(workspace),
                "agent_key": "main",
            },
            timeout=60.0,
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] == "completed", payload
        session_id = payload["session_id"]
        assert session_id
        _poll_until(
            client,
            session_id,
            needle="[subagent:repo-echo status=done]",
            timeout=60.0,
        )
        task = _subagent_task_status(client, session_id, "repo-echo")
        assert task["status"] == "succeeded", task
    assert calls["delegate_targets"] >= 1
