"""Tests for the pluggable shell execution backends."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from nova.tools.shell.backends import (
    get_backend,
    get_pinned_backend,
    pin_backend,
    register_backend,
    registered_backends,
    unregister_backend,
)
from nova.tools.shell.backends.base import LocalBackend, PreparedCommand
from nova.tools.shell.backends.docker import DockerBackend
from nova.tools.shell.backends.ssh import SSHBackend


@pytest.fixture(autouse=True)
def _clean_custom_backends() -> Iterator[None]:
    yield
    pin_backend(None)
    for name in registered_backends():
        unregister_backend(name)


class FakeSandboxBackend:
    """Minimal fake custom backend for registry tests."""

    name = "sandbox"

    def prepare(self, command: str, cwd: str) -> PreparedCommand:
        return PreparedCommand(argv=[command], cwd=cwd)


def test_local_backend_builds_shell_argv() -> None:
    backend = LocalBackend()
    prepared = backend.prepare("echo hi", "/tmp")
    assert prepared.argv[1:]  # shell + args
    assert "echo hi" in prepared.argv
    assert prepared.cwd == "/tmp"


def test_ssh_backend_requires_host() -> None:
    with pytest.raises(ValueError):
        SSHBackend(host="")


def test_ssh_backend_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOVA_SSH_HOST", "example.com")
    monkeypatch.setenv("NOVA_SSH_USER", "root")
    monkeypatch.setenv("NOVA_SSH_PORT", "2222")
    backend = SSHBackend.from_env()
    assert backend.host == "example.com"
    assert backend.user == "root"
    assert backend.port == 2222


def test_ssh_backend_prepare() -> None:
    backend = SSHBackend(host="example.com", user="root", port=22)
    prepared = backend.prepare("ls -la", "/app")
    assert prepared.argv[0] == "ssh"
    assert "root@example.com" in prepared.argv
    assert any(a == "cd /app && ls -la" for a in prepared.argv)


def test_docker_backend_requires_image_or_container() -> None:
    backend = DockerBackend(image="", container="")
    with pytest.raises(ValueError):
        backend.prepare("ls", "/app")


def test_docker_backend_exec_into_container() -> None:
    backend = DockerBackend(container="mycontainer")
    prepared = backend.prepare("ls", "/app")
    assert prepared.argv[:3] == ["docker", "exec", "-w"]
    assert "mycontainer" in prepared.argv
    assert "ls" in prepared.argv


def test_docker_backend_run_ephemeral() -> None:
    backend = DockerBackend(image="python:3.11")
    prepared = backend.prepare("ls", "/app")
    assert prepared.argv[:2] == ["docker", "run"]
    assert "python:3.11" in prepared.argv


def test_get_backend_unknown_raises() -> None:
    with pytest.raises(ValueError):
        get_backend("nope")


def test_get_backend_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NOVA_TERMINAL_BACKEND", "local")
    assert get_backend().name == "local"


def test_register_custom_backend() -> None:
    register_backend("sandbox", FakeSandboxBackend)
    try:
        assert registered_backends() == ("sandbox",)
        backend = get_backend("sandbox")
        assert isinstance(backend, FakeSandboxBackend)
        assert backend.name == "sandbox"
    finally:
        unregister_backend("sandbox")


def test_custom_backend_via_settings() -> None:
    register_backend("sandbox", FakeSandboxBackend)
    try:
        settings = SimpleNamespace(terminal=SimpleNamespace(backend="sandbox"))
        assert get_backend(settings=settings).name == "sandbox"
    finally:
        unregister_backend("sandbox")


def test_registered_backends_sorted_and_normalized() -> None:
    register_backend(" Zeta ", FakeSandboxBackend)
    register_backend("Alpha", FakeSandboxBackend)
    try:
        assert registered_backends() == ("alpha", "zeta")
    finally:
        unregister_backend("zeta")
        unregister_backend("alpha")


@pytest.mark.parametrize("name", ["local", "ssh", "docker", " LOCAL "])
def test_register_builtin_backend_raises(name: str) -> None:
    with pytest.raises(ValueError, match="built-in"):
        register_backend(name, FakeSandboxBackend)


@pytest.mark.parametrize("name", ["", "   "])
def test_register_blank_backend_name_raises(name: str) -> None:
    with pytest.raises(ValueError):
        register_backend(name, FakeSandboxBackend)


def test_register_non_callable_factory_raises_type_error() -> None:
    with pytest.raises(TypeError):
        register_backend("sandbox", "not-callable")  # type: ignore[arg-type]


def test_unregister_restores_unknown_name_error() -> None:
    register_backend("sandbox", FakeSandboxBackend)
    assert get_backend("sandbox").name == "sandbox"
    unregister_backend("sandbox")
    assert "sandbox" not in registered_backends()
    with pytest.raises(ValueError, match="Unknown terminal backend"):
        get_backend("sandbox")


def test_pin_backend_overrides_explicit_settings_and_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register_backend("sandbox", FakeSandboxBackend)
    monkeypatch.setenv("NOVA_TERMINAL_BACKEND", "local")
    pin_backend("sandbox")
    try:
        assert get_pinned_backend() == "sandbox"
        settings = SimpleNamespace(terminal=SimpleNamespace(backend="local"))
        backend = get_backend("local", settings=settings)
        assert isinstance(backend, FakeSandboxBackend)
    finally:
        pin_backend(None)
    assert get_pinned_backend() is None


@pytest.mark.parametrize("name", ["nope", "", "   "])
def test_pin_backend_rejects_unknown_or_empty(name: str) -> None:
    with pytest.raises(ValueError):
        pin_backend(name)


def test_pin_builtin_and_clear_restores_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NOVA_TERMINAL_BACKEND", "local")
    pin_backend("docker")
    try:
        assert get_backend().name == "docker"
    finally:
        pin_backend(None)
    assert get_backend().name == "local"
