"""ACP provider routing controls and quota snapshot."""

from __future__ import annotations

from typing import Any

from acp import RequestError
from acp.schema import (
    DisableProviderResponse,
    ListProvidersResponse,
    ProviderCurrentConfig,
    ProviderInfo,
    QuotaStatusResponse,
    SetProviderResponse,
)

from nova.acp.base import AcpAgentBase
from nova.provider_overrides import (
    ACP_TO_NOVA_API_TYPE,
    NOVA_TO_ACP_API_TYPE,
    SUPPORTED_ACP_API_TYPES,
    disable_provider,
    get_provider_override,
    is_provider_disabled,
    set_provider_override,
)
from nova.registry.discovery import resolve_base_url
from nova.settings.models import ProviderConfig


def _current_base_url(config: ProviderConfig) -> str:
    configured = str(config.options.get("base_url", "") or "").strip()
    if configured:
        return configured
    if config.type in NOVA_TO_ACP_API_TYPE:
        return resolve_base_url(config.type, configured)
    return ""


def _validate_headers(headers: dict[str, str] | None) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for raw_name, raw_value in (headers or {}).items():
        name = str(raw_name).strip()
        value = str(raw_value)
        if not name or "\r" in name or "\n" in name or "\r" in value or "\n" in value:
            raise RequestError.invalid_params({"headers": raw_name})
        cleaned[name] = value
    return cleaned


class ProvidersMixin(AcpAgentBase):
    """Expose process-scoped provider routing overrides for ACP clients."""

    async def list_providers(self, **kwargs: Any) -> ListProvidersResponse:
        """List configured Nova providers and their effective routes."""
        del kwargs
        settings = self._resolved_settings()
        providers: list[ProviderInfo] = []
        for provider_id, config in settings.providers.items():
            current: ProviderCurrentConfig | None = None
            if not is_provider_disabled(provider_id):
                override = get_provider_override(provider_id)
                if override is not None:
                    current = ProviderCurrentConfig(
                        api_type=override.api_type,
                        base_url=override.base_url,
                    )
                else:
                    current = ProviderCurrentConfig(
                        api_type=NOVA_TO_ACP_API_TYPE.get(config.type, config.type),
                        base_url=_current_base_url(config),
                    )
            providers.append(
                ProviderInfo(
                    provider_id=provider_id,
                    supported=list(SUPPORTED_ACP_API_TYPES),
                    required=False,
                    current=current,
                )
            )
        return ListProvidersResponse(providers=providers)

    async def set_provider(
        self,
        provider_id: str,
        api_type: str,
        base_url: str,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> SetProviderResponse:
        """Apply a process-scoped route for one configured provider."""
        del kwargs
        settings = self._resolved_settings()
        if provider_id not in settings.providers:
            raise RequestError.invalid_params({"providerId": provider_id})
        nova_type = ACP_TO_NOVA_API_TYPE.get(api_type)
        if nova_type is None:
            raise RequestError.invalid_params(
                {
                    "apiType": api_type,
                    "supported": list(SUPPORTED_ACP_API_TYPES),
                }
            )
        cleaned_url = (base_url or "").strip()
        if not cleaned_url or not (
            cleaned_url.startswith("http://") or cleaned_url.startswith("https://")
        ):
            raise RequestError.invalid_params({"baseUrl": base_url})
        set_provider_override(
            provider_id,
            api_type,
            nova_type,
            cleaned_url,
            _validate_headers(headers),
        )
        return SetProviderResponse()

    async def disable_provider(
        self, provider_id: str, **kwargs: Any
    ) -> DisableProviderResponse:
        """Disable a configured provider; unknown IDs are a successful no-op."""
        del kwargs
        settings = self._resolved_settings()
        if provider_id in settings.providers:
            disable_provider(provider_id)
        return DisableProviderResponse()

    async def quota_status(self, **kwargs: Any) -> QuotaStatusResponse:
        """Report Nova's quota pools; Nova has no provider quota source."""
        del kwargs
        return QuotaStatusResponse(pools=[])
