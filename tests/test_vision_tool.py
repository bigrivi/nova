"""Tests for the vision config block and the describe_image side-call tool."""

import io
import json
from pathlib import Path

import pytest

from nova.settings import VisionSettings, _parse_vision_config, get_settings
from nova.tools import vision_tool
from nova.tools.vision_tool import _downscale_image, describe_image


def _enable_vision(monkeypatch, tmp_path: Path, **vision):
    home = tmp_path / ".nova"
    home.mkdir(parents=True, exist_ok=True)
    payload = {"providers": {}, "vision": {"enabled": True, **vision}}
    (home / "config.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    return home


def _png_bytes(width: int, height: int) -> bytes:
    # Pillow is a declared dependency; without it these cases skip rather
    # than fail, mirroring the tool's own optional-import degradation.
    Image = pytest.importorskip("PIL.Image")

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


def _image_size(data: bytes) -> tuple[int, int]:
    Image = pytest.importorskip("PIL.Image")

    with Image.open(io.BytesIO(data)) as image:
        return image.size


# --- settings parsing ---------------------------------------------------


def test_vision_defaults_to_disabled():
    assert _parse_vision_config(None) == VisionSettings()
    assert _parse_vision_config(None).enabled is False
    assert _parse_vision_config({}) == VisionSettings()


def test_vision_parses_enabled_provider_model():
    parsed = _parse_vision_config(
        {"enabled": True, "provider": "fast ", "model": "vision-1"}
    )

    assert parsed.enabled is True
    assert parsed.provider == "fast"
    assert parsed.model == "vision-1"


@pytest.mark.parametrize(
    "payload",
    [
        "vision",
        [],
        {"enabled": "yes"},
        {"enabled": 1},
        {"provider": 5},
        {"model": ["x"]},
    ],
)
def test_vision_rejects_malformed_blocks(payload):
    with pytest.raises(ValueError, match="vision"):
        _parse_vision_config(payload)


# --- describe_image tool -------------------------------------------------


@pytest.mark.asyncio
async def test_describe_image_disabled_never_calls_model(tmp_path, monkeypatch):
    calls = []

    async def fake_call(messages, provider, model, session_id=None):
        calls.append(messages)
        return "should not happen"

    monkeypatch.setattr(vision_tool, "_call_vision", fake_call)
    image = tmp_path / "pic.png"
    image.write_bytes(_png_bytes(10, 10))

    result = await describe_image(str(image))

    assert result.success is False
    assert "vision.enabled" in result.content
    assert calls == []


@pytest.mark.asyncio
async def test_describe_image_missing_file(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path)

    result = await describe_image(str(tmp_path / "nope.png"))

    assert result.success is False
    assert "not found" in result.content.lower()


@pytest.mark.asyncio
async def test_describe_image_unsupported_format(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path)
    image = tmp_path / "notes.txt"
    image.write_text("hello", encoding="utf-8")

    result = await describe_image(str(image))

    assert result.success is False
    assert "Unsupported" in result.content


@pytest.mark.asyncio
async def test_describe_image_rejects_oversized_file(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path)
    monkeypatch.setattr(vision_tool, "_MAX_IMAGE_BYTES", 10)
    image = tmp_path / "big.png"
    image.write_bytes(_png_bytes(50, 50))

    result = await describe_image(str(image))

    assert result.success is False
    assert "too large" in result.content.lower()


@pytest.mark.asyncio
async def test_describe_image_success_and_question_passthrough(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path, provider="fast", model="vision-1")
    seen = {}

    async def fake_call(messages, provider, model, session_id=None):
        seen["messages"] = messages
        seen["provider"] = provider
        seen["model"] = model
        return "A red square on a white background."

    monkeypatch.setattr(vision_tool, "_call_vision", fake_call)
    image = tmp_path / "pic.png"
    image.write_bytes(_png_bytes(20, 20))

    result = await describe_image(str(image), question="What colour is it?")

    assert result.success is True
    assert "[vision: vision-1]" in result.content
    assert "A red square" in result.content
    assert seen["provider"] == "fast"
    assert seen["model"] == "vision-1"
    message = seen["messages"][0]
    assert "What colour is it?" in message.content
    assert message.images and message.images[0].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_describe_image_default_question(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path)
    seen = {}

    async def fake_call(messages, provider, model, session_id=None):
        seen["content"] = messages[0].content
        return "Something."

    monkeypatch.setattr(vision_tool, "_call_vision", fake_call)
    image = tmp_path / "pic.png"
    image.write_bytes(_png_bytes(20, 20))

    result = await describe_image(str(image))

    assert result.success is True
    assert "Describe this image" in seen["content"]


@pytest.mark.asyncio
async def test_describe_image_vision_failure_is_visible(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path)

    async def exploding_call(messages, provider, model, session_id=None):
        raise RuntimeError("provider down")

    monkeypatch.setattr(vision_tool, "_call_vision", exploding_call)
    image = tmp_path / "pic.png"
    image.write_bytes(_png_bytes(20, 20))

    result = await describe_image(str(image))

    assert result.success is False
    assert "provider down" in result.content


@pytest.mark.asyncio
async def test_describe_image_empty_reply_is_visible(tmp_path, monkeypatch):
    _enable_vision(monkeypatch, tmp_path)

    async def empty_call(messages, provider, model, session_id=None):
        return None

    monkeypatch.setattr(vision_tool, "_call_vision", empty_call)
    image = tmp_path / "pic.png"
    image.write_bytes(_png_bytes(20, 20))

    result = await describe_image(str(image))

    assert result.success is False
    assert "no description" in result.content


# --- downscale helper ----------------------------------------------------


def test_downscale_caps_longest_edge_at_1200():
    data, mime, disclosure = _downscale_image(_png_bytes(1400, 800), "image/png")

    assert _image_size(data) == (1200, 686)
    assert mime == "image/jpeg"
    assert "1400x800 -> 1200x686" in disclosure


def test_downscale_never_upscales_small_images():
    original = _png_bytes(300, 200)

    data, mime, disclosure = _downscale_image(original, "image/png")

    assert data == original
    assert mime == "image/png"
    assert _image_size(data) == (300, 200)
    assert "no downscale" in disclosure


def test_downscale_keeps_alpha_as_png():
    Image = pytest.importorskip("PIL.Image")

    buffer = io.BytesIO()
    Image.new("RGBA", (1600, 400), (0, 0, 255, 128)).save(buffer, format="PNG")

    data, mime, _ = _downscale_image(buffer.getvalue(), "image/png")

    assert mime == "image/png"
    assert _image_size(data) == (1200, 300)


def test_downscale_undecodable_bytes_pass_through():
    data, mime, disclosure = _downscale_image(b"not an image", "image/png")

    assert data == b"not an image"
    assert mime == "image/png"
    assert "downscale: skipped" in disclosure
