"""Startup slimming: ``import nova`` and ``nova tui`` must not pay for the server.

``nova/__init__`` used to import the whole agent chain eagerly and
``nova/__main__`` imported the desktop/server/MCP stack at module top, so even
``nova -v`` paid ~0.9s. These pin the lazy behaviour; timing itself is asserted
by the operator with ``time nova -v``, not here.
"""

from __future__ import annotations

import json
import subprocess
import sys

import nova.__main__ as nova_main


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )


def test_import_nova_stays_light() -> None:
    out = _run(
        "import sys, nova; "
        "print([m for m in sys.modules "
        "if m == 'nova.agent.core' or m.startswith("
        "('nova.agent.', 'nova.session', 'nova.settings', 'novakit'))])"
    )
    assert out.stdout.strip() == "[]", out.stdout


def test_import_main_stays_light() -> None:
    out = _run(
        "import sys, nova.__main__; "
        "print([m for m in sys.modules "
        "if m.startswith("
        "('nova.server', 'nova.desktop', 'nova.mcp', 'nova.agent', 'novakit'))])"
    )
    assert out.stdout.strip() == "[]", out.stdout


def test_lazy_attributes_still_resolve() -> None:
    import nova
    from nova import Agent, get_settings

    assert nova.Agent is Agent
    assert nova.get_settings is get_settings
    assert set(nova.__dir__()) == set(nova.__all__)

    import nova.settings

    assert nova.settings.get_settings is get_settings


def test_submodule_imports_still_resolve() -> None:
    # ``from nova import checkpoints`` / ``from nova import tools`` must keep
    # working from a clean interpreter, including plain attribute access
    # (``import nova; nova.checkpoints``), which only the __getattr__
    # submodule fallback provides. Unknown names must stay AttributeError.
    out = _run(
        "import nova; "
        "from nova import checkpoints; "
        "from nova import tools as tools_module; "
        "assert nova.checkpoints is checkpoints, 'attr fallback'; "
        "assert nova.tools is tools_module, 'attr fallback'; "
        "print(checkpoints.__name__, tools_module.__name__)"
    )
    assert out.stdout.strip() == "nova.checkpoints nova.tools", out.stdout

    proc = subprocess.run(
        [sys.executable, "-c", "import nova; nova.Nope"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "AttributeError" in proc.stderr


def test_version_flag_reports_without_heavy_imports() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "nova", "-v"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    from nova.version import __version__

    assert proc.stdout.strip() == f"nova {__version__}"


def test_tui_mode_skips_settings(monkeypatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(nova_main.sys, "argv", ["nova", "tui"])
    monkeypatch.setattr(nova_main, "_run_tui", lambda: started.append("tui"))

    def _boom(*args, **kwargs):
        raise AssertionError("tui must return before the Python backend loads")

    import nova.settings as settings_module

    monkeypatch.setattr(settings_module, "get_settings", _boom)
    monkeypatch.setattr(settings_module, "configure_logging", _boom)

    nova_main.main()

    assert started == ["tui"]


def _write_config(home, payload) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def test_unknown_provider_is_rejected_after_settings_load(
    monkeypatch, tmp_path
) -> None:
    import pytest

    home = tmp_path / "nova-startup-provider"
    _write_config(home, {"providers": {}})
    monkeypatch.setenv("NOVA_HOME", str(home))
    monkeypatch.setattr(sys, "argv", ["nova", "serve", "-p", "nope"])

    with pytest.raises(SystemExit) as raised:
        nova_main.main()

    assert raised.value.code == 2
