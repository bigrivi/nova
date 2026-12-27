"""Policy provider seam: where permission rules and the mode come from.

The community install reads ``$NOVA_HOME/permissions.json``. Enterprise
deployments can install a provider that answers from a central policy service.
Call sites keep their existing fallback semantics when no provider is
installed, so this is purely additive.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from nova.tools.permissions import (
    PermissionMode,
    load_permission_mode,
    load_permissions,
    permissions_path,
)


@runtime_checkable
class PolicyProvider(Protocol):
    """Supplies the permission payload and mode tool calls are judged by."""

    def permissions(self) -> dict[str, Any]:
        """Return the raw permissions payload."""
        ...

    def permission_mode(self) -> PermissionMode:
        """Return the active permission mode."""
        ...


class FilePolicyProvider:
    """Default provider: read ``$NOVA_HOME/permissions.json``."""

    def permissions(self) -> dict[str, Any]:
        """Read the permissions file, falling back like the legacy loader."""
        return load_permissions(permissions_path())

    def permission_mode(self) -> PermissionMode:
        """Read the permission mode, falling back to ``ask``."""
        return load_permission_mode(permissions_path())


_provider: PolicyProvider = FilePolicyProvider()


def get_policy_provider() -> PolicyProvider:
    """Return the installed policy provider."""
    return _provider


def set_policy_provider(provider: PolicyProvider | None) -> None:
    """Install a policy provider, or ``None`` to restore the file provider."""
    global _provider
    _provider = provider if provider is not None else FilePolicyProvider()
    # Lazy: shell/policy imports this module, so a top-level import would cycle.
    from nova.tools.shell.policy import reset_rule_set_cache

    reset_rule_set_cache()


__all__ = [
    "FilePolicyProvider",
    "PolicyProvider",
    "get_policy_provider",
    "set_policy_provider",
]
