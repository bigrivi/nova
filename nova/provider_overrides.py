"""Process-scoped ACP provider routing overrides.

ACP clients may route LLM traffic through their own gateways with
``providers/set``. The override is intentionally in memory only: it lasts for
the process and is never written to Nova's config or credentials files.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

#: Nova provider type -> ACP LLM protocol identifier.
NOVA_TO_ACP_API_TYPE: dict[str, str] = {
    "openai-compatible": "openai",
    "openai-response": "openai-response",
    "anthropic": "anthropic",
    "ollama": "ollama",
}

#: ACP LLM protocol identifier -> Nova provider type. ``openai-compatible`` is
#: accepted as an alias because Nova uses that name in config.json.
ACP_TO_NOVA_API_TYPE: dict[str, str] = {
    "openai": "openai-compatible",
    "openai-compatible": "openai-compatible",
    "openai-response": "openai-response",
    "anthropic": "anthropic",
    "ollama": "ollama",
}

#: Protocols Nova can build when an ACP client configures a provider.
SUPPORTED_ACP_API_TYPES: tuple[str, ...] = (
    "anthropic",
    "openai",
    "openai-response",
    "ollama",
)


@dataclass(frozen=True)
class ProviderOverride:
    """One client-supplied provider route."""

    api_type: str
    nova_type: str
    base_url: str
    headers: tuple[tuple[str, str], ...]

    def headers_dict(self) -> dict[str, str]:
        """Return the override headers as a mutable mapping."""
        return dict(self.headers)


_overrides: dict[str, ProviderOverride] = {}
_disabled: set[str] = set()


def set_provider_override(
    provider_id: str,
    api_type: str,
    nova_type: str,
    base_url: str,
    headers: dict[str, str] | None = None,
) -> ProviderOverride:
    """Install a provider override and re-enable the provider.

    Args:
        provider_id: Configured Nova provider key.
        api_type: ACP protocol identifier.
        nova_type: Nova wire implementation type.
        base_url: Gateway or provider base URL.
        headers: Full header map for this provider.

    Returns:
        The stored override.
    """
    normalized_headers = tuple(
        sorted((str(key), str(value)) for key, value in (headers or {}).items())
    )
    override = ProviderOverride(
        api_type=api_type,
        nova_type=nova_type,
        base_url=base_url,
        headers=normalized_headers,
    )
    _overrides[provider_id] = override
    _disabled.discard(provider_id)
    _clear_llm_cache()
    return override


def disable_provider(provider_id: str) -> None:
    """Disable a provider at runtime and forget its client-supplied route."""
    _overrides.pop(provider_id, None)
    _disabled.add(provider_id)
    _clear_llm_cache()


def get_provider_override(provider_id: str) -> ProviderOverride | None:
    """Return the active override for *provider_id*, if any."""
    return _overrides.get(provider_id)


def is_provider_disabled(provider_id: str) -> bool:
    """Whether the provider is disabled for this process."""
    return provider_id in _disabled


def provider_override_marker(provider_id: str) -> str:
    """Stable cache-key component for the provider's active override."""
    override = _overrides.get(provider_id)
    if override is None:
        return "disabled" if provider_id in _disabled else ""
    payload = json.dumps(
        [
            override.api_type,
            override.nova_type,
            override.base_url,
            list(override.headers),
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def clear_provider_overrides() -> None:
    """Drop every provider override and disabled flag."""
    _overrides.clear()
    _disabled.clear()
    _clear_llm_cache()


def _clear_llm_cache() -> None:
    from nova.app.runtime import clear_llm_cache

    clear_llm_cache()
