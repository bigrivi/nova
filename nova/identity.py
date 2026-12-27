"""Pluggable identity and tenancy for the current request or turn.

The community install runs as one local user, so the default identity is a
constant and no existing behaviour depends on it. An enterprise deployment
installs an :class:`IdentityResolver` to map an authenticated request onto a
real user and tenant. The context variable lets layers below the HTTP
middleware (policy, storage, audit) read the current identity without
threading it through every call signature.

This module only carries the seam: nothing here filters or isolates data yet.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

DEFAULT_TENANT_ID = "default"
DEFAULT_USER_ID = "local"
DEFAULT_ORG_ID = "default"


@dataclass(frozen=True)
class Identity:
    """Who is acting and which tenant they belong to.

    Attributes:
        user_id: Stable user identifier inside the tenant.
        tenant_id: Isolation boundary for sessions, memory and policy.
        org_id: Organisation the tenant belongs to.
        roles: Role names granted to the actor.
        auth_method: How the actor was authenticated (``local``, ``basic``, SSO).
    """

    user_id: str = DEFAULT_USER_ID
    tenant_id: str = DEFAULT_TENANT_ID
    org_id: str = DEFAULT_ORG_ID
    roles: frozenset[str] = field(default_factory=frozenset)
    auth_method: str = "local"


#: The single-user identity a community install runs as.
DEFAULT_IDENTITY = Identity()


@runtime_checkable
class IdentityResolver(Protocol):
    """Maps an authenticated ASGI scope to an identity.

    Returning ``None`` asks the caller to fall back to its built-in identity
    rules, so a deployment can install a resolver for SSO without having to
    reimplement local loopback access.
    """

    def resolve(self, scope: Mapping[str, Any]) -> Identity | None:
        """Return the identity for *scope*, or None to fall back."""
        ...


_CURRENT: ContextVar[Identity] = ContextVar("nova.identity", default=DEFAULT_IDENTITY)
_resolver: IdentityResolver | None = None


def current_identity() -> Identity:
    """Return the identity in force for the current task."""
    return _CURRENT.get()


def current_tenant_id() -> str:
    """Return the current tenant id."""
    return _CURRENT.get().tenant_id


def current_user_id() -> str:
    """Return the current user id."""
    return _CURRENT.get().user_id


def use_identity(identity: Identity | None) -> Token[Identity]:
    """Make *identity* current and return a token to reset it with."""
    return _CURRENT.set(identity or DEFAULT_IDENTITY)


def reset_identity(token: Token[Identity]) -> None:
    """Restore the identity that was current before *token* was created."""
    _CURRENT.reset(token)


def get_identity_resolver() -> IdentityResolver | None:
    """Return the installed identity resolver, if any."""
    return _resolver


def set_identity_resolver(resolver: IdentityResolver | None) -> None:
    """Install an identity resolver, or ``None`` to restore the default."""
    global _resolver
    _resolver = resolver


__all__ = [
    "DEFAULT_IDENTITY",
    "DEFAULT_ORG_ID",
    "DEFAULT_TENANT_ID",
    "DEFAULT_USER_ID",
    "Identity",
    "IdentityResolver",
    "current_identity",
    "current_tenant_id",
    "current_user_id",
    "get_identity_resolver",
    "reset_identity",
    "set_identity_resolver",
    "use_identity",
]
