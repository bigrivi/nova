"""Reasoning-effort fitting for agent route updates."""

from __future__ import annotations


def fit_agent_effort(provider: str, model: str, effort: str | None) -> str | None:
    """Keep *effort* only when *model* on *provider* declares it, else drop it.

    Args:
        provider: Provider key.
        model: Model id.
        effort: Requested reasoning level, or None to clear.

    Returns:
        The fitted level, or None when unsupported or unset.
    """
    from novakit.llm.reasoning import fit_effort, resolve_effort_levels

    from nova.settings import get_settings

    if not effort:
        return None
    try:
        provider_config = get_settings().providers.get(provider)
    except Exception:
        return None
    if provider_config is None:
        return None
    models = provider_config.models
    return fit_effort(
        resolve_effort_levels(
            model,
            provider_config.type,
            models.get(model) if isinstance(models, dict) else None,
        ),
        effort,
    )
