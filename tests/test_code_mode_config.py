"""Code Mode config switch: off by default, strictly validated."""

from __future__ import annotations

import pytest

from nova.settings import (
    CodeModeSettings,
    _build_default_config_payload,
    _parse_code_mode_config,
)


def test_absent_means_off() -> None:
    assert _parse_code_mode_config(None) == CodeModeSettings()
    assert _parse_code_mode_config(None).enabled is False


def test_missing_enabled_means_off() -> None:
    assert _parse_code_mode_config({}).enabled is False


def test_explicit_true_is_kept() -> None:
    assert _parse_code_mode_config({"enabled": True}).enabled is True


@pytest.mark.parametrize(
    "payload",
    [5, "yes", [], {"enabled": "true"}, {"enabled": 1}, {"enabled": None}],
)
def test_malformed_block_is_rejected_loudly(payload: object) -> None:
    with pytest.raises(ValueError):
        _parse_code_mode_config(payload)


def test_default_config_payload_disables_code_mode() -> None:
    assert _build_default_config_payload()["code_mode"] == {"enabled": False}
