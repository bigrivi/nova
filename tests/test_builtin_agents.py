"""The builtin agents Nova ships, as packaged catalog definitions.

``main`` and ``plan`` are builtin-scope definitions in ``nova/agents/``; a
user-scope file under the same key overrides the body while inheriting the
builtin metadata it does not restate.
"""

from __future__ import annotations

from pathlib import Path

from novakit.llm.faker import FakerLLMProvider

from nova.agent import Agent
from nova.agent.catalog import get_agent_definition, invalidate_catalog
from nova.settings import Settings, nova_home


def test_nova_home_follows_the_override(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home"))

    assert nova_home() == tmp_path / "home"


def test_nova_home_defaults_to_the_dot_nova_directory(monkeypatch):
    monkeypatch.delenv("NOVA_HOME", raising=False)

    assert nova_home() == Path.home() / ".nova"


def test_a_fresh_home_has_builtin_plan_from_the_package(tmp_path):
    Settings.load_config()

    plan = get_agent_definition("plan")
    assert plan is not None
    assert plan.scope == "builtin"
    assert plan.name == "Plan"
    assert plan.mode == "primary"
    assert plan.posture == "read_only"
    assert "read-only planning agent" in plan.source_path.read_text(encoding="utf-8")
    # Nothing is seeded into the user home any more.
    assert not (tmp_path / ".nova" / "agents" / "plan").exists()


def test_builtin_main_is_primary_full_time():
    main = get_agent_definition("main")
    assert main is not None
    assert main.scope == "builtin"
    assert main.name == "Nova"
    assert main.mode == "primary"
    assert main.posture == "full"


def test_a_bare_user_plan_file_inherits_builtin_metadata(tmp_path):
    home = tmp_path / ".nova"
    persona = home / "agents" / "plan" / "IDENTITY.md"
    persona.parent.mkdir(parents=True)
    persona.write_text("mine", encoding="utf-8")
    invalidate_catalog()

    plan = get_agent_definition("plan")
    assert plan is not None
    assert plan.scope == "user"
    assert plan.name == "Plan"
    assert plan.mode == "primary"
    assert plan.posture == "read_only"
    assert persona.read_text(encoding="utf-8") == "mine"


def test_the_agent_directory_follows_the_home(monkeypatch, tmp_path):
    """Direct Agent.create derives its directory from the catalog definition."""
    home = tmp_path / "home"
    monkeypatch.setenv("NOVA_HOME", str(home))
    invalidate_catalog()

    agent = Agent.create(
        config=None,
        llm_provider=FakerLLMProvider(),
        agent_key="plan",
    )
    assert agent.agent_dir == get_agent_definition("plan").identity_dir  # type: ignore[union-attr]
