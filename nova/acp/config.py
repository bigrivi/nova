"""ACP session modes and config options."""

from __future__ import annotations

from typing import Any

from acp import RequestError, SetSessionModeResponse
from acp.schema import (
    ConfigOptionUpdate,
    CurrentModeUpdate,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SessionMode,
    SessionModeState,
    SetSessionConfigOptionResponse,
)

from nova.acp.base import AcpAgentBase
from nova.acp.state import AcpSession

#: Nova permission modes exposed as ACP session modes.
_MODE_DESCRIPTIONS = {
    "ask": "Ask before actions that need approval",
    "acceptEdits": "Automatically approve in-workspace edits",
    "dontAsk": "Refuse actions that would need approval",
}


def apply_config_options(state: AcpSession, config_options: list[Any] | None) -> None:
    """Apply initial ACP config options to session state.

    Args:
        state: Session state to update.
        config_options: ACP initial config options, or None.
    """
    for item in config_options or []:
        config_id = getattr(item, "config_id", None)
        if config_id is None and isinstance(item, dict):
            config_id = item.get("configId") or item.get("config_id")
        value = getattr(item, "value", None)
        if value is None and isinstance(item, dict):
            value = item.get("value")
        if isinstance(value, str):
            if config_id == "model":
                provider, sep, model = value.partition(":")
                if sep and provider and model:
                    state.provider = provider
                    state.model = model
            elif config_id == "reasoning_effort":
                state.reasoning_effort = None if value == "default" else value


class ConfigMixin(AcpAgentBase):
    """Serve ACP mode and config-option methods."""

    def _modes(self, current: str = "ask") -> SessionModeState:
        return SessionModeState(
            current_mode_id=current,
            available_modes=[
                SessionMode(
                    id=mode,
                    name=mode,
                    description=_MODE_DESCRIPTIONS[mode],
                )
                for mode in ("ask", "acceptEdits", "dontAsk")
            ],
        )

    async def set_session_mode(
        self, session_id: str, mode_id: str, **kwargs: Any
    ) -> SetSessionModeResponse:
        """Switch the Nova permission mode for a session."""
        del kwargs
        state = self._sessions.get(session_id)
        if state is None:
            raise RequestError.session_not_found(session_id)
        if mode_id not in _MODE_DESCRIPTIONS:
            raise RequestError.invalid_params({"mode": mode_id})
        state.mode = mode_id
        if self._conn is not None:
            await self._conn.session_update(
                session_id=session_id,
                update=CurrentModeUpdate(current_mode_id=mode_id),
            )
        return SetSessionModeResponse()

    async def set_config_option(
        self,
        config_id: str,
        session_id: str,
        value: str | bool,
        **kwargs: Any,
    ) -> SetSessionConfigOptionResponse:
        """Change a session configuration option such as the model."""
        del kwargs
        state = self._sessions.get(session_id)
        if state is None:
            raise RequestError.session_not_found(session_id)
        if not isinstance(value, str):
            raise RequestError.invalid_params({"configId": config_id})
        if config_id == "model":
            self._apply_model_value(state, value)
        elif config_id == "reasoning_effort":
            state.reasoning_effort = None if value == "default" else value
        else:
            raise RequestError.invalid_params({"configId": config_id})
        options = self._config_options(state)
        if self._conn is not None:
            await self._conn.session_update(
                session_id=session_id,
                update=ConfigOptionUpdate(config_options=options),
            )
        return SetSessionConfigOptionResponse(config_options=options)

    def _config_options(self, state: AcpSession) -> list[Any]:
        from nova.registry.selection import selectable_models

        rows = selectable_models(self._resolved_settings())
        options = [
            SessionConfigSelectOption(
                value=f"{row.provider}:{row.model}",
                name=f"{row.provider_name} / {row.label}",
            )
            for row in rows
        ]
        if not options:
            return []
        current = (
            f"{state.provider}:{state.model}"
            if state.provider and state.model
            else options[0].value
        )
        if not any(option.value == current for option in options):
            current = options[0].value
        result: list[Any] = [
            SessionConfigOptionSelect(
                id="model",
                name="Model",
                description="Model used for Nova turns in this session",
                category="model",
                current_value=current,
                options=options,
            )
        ]
        selected = next(
            (row for row in rows if f"{row.provider}:{row.model}" == current),
            None,
        )
        efforts = list(getattr(selected, "efforts", []) or []) if selected else []
        if efforts:
            effort_options = [
                SessionConfigSelectOption(value="default", name="Default")
            ] + [
                SessionConfigSelectOption(value=effort, name=effort)
                for effort in efforts
            ]
            effort_current = state.reasoning_effort or "default"
            if not any(item.value == effort_current for item in effort_options):
                effort_current = "default"
            result.append(
                SessionConfigOptionSelect(
                    id="reasoning_effort",
                    name="Reasoning effort",
                    description="Reasoning effort for Nova turns in this session",
                    category="thought_level",
                    current_value=effort_current,
                    options=effort_options,
                )
            )
        return result

    def _ensure_model_selection(self, state: AcpSession) -> None:
        if state.provider and state.model:
            return
        from nova.registry.selection import selectable_models

        rows = selectable_models(self._resolved_settings())
        if rows:
            state.provider = rows[0].provider
            state.model = rows[0].model

    def _apply_model_value(self, state: AcpSession, value: str) -> None:
        provider, sep, model = value.partition(":")
        if not sep or not provider or not model:
            raise RequestError.invalid_params({"value": value})
        state.provider = provider
        state.model = model
