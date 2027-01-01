"""ACP audio prompt transcription and capability tests."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import ClassVar

import pytest
from acp import RequestError
from acp.schema import AudioContentBlock, ClientCapabilities

from nova.acp.agent import NovaAcpAgent
from nova.acp.prompt import _prompt_parts


class _FakeSpeech:
    calls: ClassVar[list[tuple[bytes, str]]] = []

    def __init__(self, settings: object) -> None:
        self.settings = settings

    async def transcribe(
        self, audio: bytes, *, suffix: str = ".wav"
    ) -> dict[str, object]:
        self.calls.append((audio, suffix))
        return {"text": "AUDIO_TRANSCRIPT_OK"}


@pytest.mark.asyncio
async def test_audio_block_is_transcribed_to_prompt_text(monkeypatch) -> None:
    _FakeSpeech.calls = []
    monkeypatch.setattr("nova.acp.prompt.SpeechService", _FakeSpeech)
    audio = base64.b64encode(b"RIFFfake-wav").decode()
    settings = SimpleNamespace(transcription=SimpleNamespace(enabled=True))
    text, attachments = await _prompt_parts(
        [AudioContentBlock(data=audio, mime_type="audio/wav")],
        settings,  # type: ignore[arg-type]
    )
    assert text == "AUDIO_TRANSCRIPT_OK"
    assert attachments == []
    assert _FakeSpeech.calls == [(b"RIFFfake-wav", ".wav")]


@pytest.mark.asyncio
async def test_audio_block_rejects_bad_payload_and_wraps_transcription_errors(
    monkeypatch,
) -> None:
    settings = SimpleNamespace(transcription=SimpleNamespace(enabled=True))
    with pytest.raises(RequestError) as invalid_mime:
        await _prompt_parts(
            [AudioContentBlock(data="AAAA", mime_type="video/mp4")],
            settings,  # type: ignore[arg-type]
        )
    assert invalid_mime.value.code == -32602
    with pytest.raises(RequestError) as invalid_base64:
        await _prompt_parts(
            [AudioContentBlock(data="!!!not-base64", mime_type="audio/wav")],
            settings,  # type: ignore[arg-type]
        )
    assert invalid_base64.value.code == -32602

    class FailingSpeech:
        def __init__(self, settings: object) -> None:
            self.settings = settings

        async def transcribe(self, audio: bytes, *, suffix: str) -> dict[str, object]:
            del audio, suffix
            raise RuntimeError("transcription unavailable")

    monkeypatch.setattr("nova.acp.prompt.SpeechService", FailingSpeech)
    with pytest.raises(RequestError) as failed:
        await _prompt_parts(
            [AudioContentBlock(data="AAAA", mime_type="audio/wav")],
            settings,  # type: ignore[arg-type]
        )
    assert failed.value.code == -32603


@pytest.mark.asyncio
async def test_initialize_advertises_audio_only_when_transcription_enabled() -> None:
    enabled = SimpleNamespace(transcription=SimpleNamespace(enabled=True))
    disabled = SimpleNamespace(transcription=SimpleNamespace(enabled=False))
    agent = NovaAcpAgent(settings=enabled)  # type: ignore[arg-type]
    response = await agent.initialize(1, client_capabilities=ClientCapabilities())
    assert response.agent_capabilities.prompt_capabilities.audio is True

    agent = NovaAcpAgent(settings=disabled)  # type: ignore[arg-type]
    response = await agent.initialize(1, client_capabilities=ClientCapabilities())
    assert response.agent_capabilities.prompt_capabilities.audio is False
