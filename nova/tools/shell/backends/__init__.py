"""Pluggable execution backends for the shell tool.

A backend decides *where* a command runs (local machine, Docker container,
remote host over SSH, ...).  The shell tool's security scan and approval
flow run *before* the backend is invoked, so they are independent of the
execution target.
"""

from __future__ import annotations

import os
from collections.abc import Callable

from nova.tools.shell.backends.base import ShellBackend

_BUILTIN_BACKENDS = frozenset({"local", "ssh", "docker"})
_custom_backends: dict[str, Callable[[], ShellBackend]] = {}
_pinned_backend: str | None = None


def _normalize_backend_name(name: str) -> str:
    return name.strip().lower()


def pin_backend(name: str | None) -> None:
    """Pin the backend every call uses, ignoring explicit/settings/env selection.

    A deployment installs this when commands must always run in its own
    execution environment (for example an enterprise sandbox), so neither a
    tool argument nor a config edit can route a command back to the host.

    Args:
        name: Built-in or registered backend name; ``None`` clears the pin.

    Raises:
        ValueError: The name is empty or not a known backend.
    """
    global _pinned_backend
    if name is None:
        _pinned_backend = None
        return
    normalized = _normalize_backend_name(name)
    if not normalized:
        raise ValueError("Backend name must not be empty")
    if normalized not in _BUILTIN_BACKENDS and normalized not in _custom_backends:
        raise ValueError(f"Cannot pin unknown terminal backend: {normalized!r}")
    _pinned_backend = normalized


def get_pinned_backend() -> str | None:
    """Return the pinned backend name, or ``None`` when no backend is pinned."""
    return _pinned_backend


def register_backend(name: str, factory: Callable[[], ShellBackend]) -> None:
    """Register a custom shell backend factory under *name*.

    Args:
        name: Backend name, normalized with ``strip().lower()``.
        factory: Zero-argument callable returning a ``ShellBackend``.

    Raises:
        ValueError: If the normalized name is empty or a built-in name.
        TypeError: If *factory* is not callable.
    """
    normalized = _normalize_backend_name(name)
    if not normalized:
        raise ValueError("Backend name must not be empty")
    if normalized in _BUILTIN_BACKENDS:
        raise ValueError(f"Cannot override built-in terminal backend: {normalized!r}")
    if not callable(factory):
        raise TypeError("Backend factory must be callable")
    _custom_backends[normalized] = factory


def unregister_backend(name: str) -> None:
    """Remove a custom backend previously registered under *name*.

    Args:
        name: Backend name, normalized with ``strip().lower()``.
    """
    _custom_backends.pop(_normalize_backend_name(name), None)


def registered_backends() -> tuple[str, ...]:
    """Return the sorted names of registered custom backends."""
    return tuple(sorted(_custom_backends))


def get_backend(
    name: str | None = None, settings: object | None = None
) -> ShellBackend:
    """Return the backend selected by the pin, name, settings, env, or default."""
    if _pinned_backend is not None:
        resolved = _pinned_backend
    else:
        if not name and settings is not None:
            terminal = getattr(settings, "terminal", None)
            if terminal is not None:
                name = getattr(terminal, "backend", None)
        resolved = (
            (name or os.getenv("NOVA_TERMINAL_BACKEND") or "local").strip().lower()
        )
    if resolved in _custom_backends:
        return _custom_backends[resolved]()
    if resolved == "local":
        from nova.tools.shell.backends.local import LocalBackend

        return LocalBackend()
    if resolved == "ssh":
        from nova.tools.shell.backends.ssh import SSHBackend

        backend = SSHBackend.from_env()
        # Overlay settings values when present.
        if settings is not None:
            t = getattr(settings, "terminal", None)
            if t is not None:
                if getattr(t, "ssh_host", ""):
                    backend.host = t.ssh_host
                if getattr(t, "ssh_user", ""):
                    backend.user = t.ssh_user
                if getattr(t, "ssh_port", 0):
                    backend.port = t.ssh_port
                if getattr(t, "ssh_key", ""):
                    backend.key = t.ssh_key
        return backend
    if resolved == "docker":
        from nova.tools.shell.backends.docker import DockerBackend

        docker_backend = DockerBackend.from_env()
        if settings is not None:
            t = getattr(settings, "terminal", None)
            if t is not None:
                if getattr(t, "docker_image", ""):
                    docker_backend.image = t.docker_image
                if getattr(t, "docker_container", ""):
                    docker_backend.container = t.docker_container
                if getattr(t, "docker_workdir", ""):
                    docker_backend.workdir = t.docker_workdir
        return docker_backend
    raise ValueError(f"Unknown terminal backend: {resolved!r}")


__all__ = [
    "ShellBackend",
    "get_backend",
    "get_pinned_backend",
    "pin_backend",
    "register_backend",
    "registered_backends",
    "unregister_backend",
]
