"""Vision side-call tool: describe an image through a configured vision model."""

import asyncio
import base64
import io
import logging

from novakit.llm import ToolResult
from novakit.llm.provider import Message
from novakit.tools.registry import tool

from nova.settings import get_settings
from nova.tools.image import SUPPORTED_FORMATS
from nova.tools.workspace_context import resolve_path

log = logging.getLogger(__name__)

_MAX_IMAGE_BYTES = 32 * 1024 * 1024
_DOWNSCALE_MAX_EDGE = 1200
_VISION_TIMEOUT_SECONDS = 120.0
_DEFAULT_QUESTION = (
    "Describe this image in detail: what it shows, any text visible "
    "(quote exactly), layout and notable details."
)
_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def _downscale_image(data: bytes, mime: str) -> tuple[bytes, str, str]:
    """Shrink *data* so its longest edge is at most ``_DOWNSCALE_MAX_EDGE``.

    Alpha images stay PNG (a screenshot's text survives intact); the rest are
    re-encoded as JPEG. Anything that cannot be prepared is returned unchanged
    with a ``downscale: skipped`` disclosure -- a failed shrink must not block
    the description. Pillow is imported optionally: it is a declared dependency
    today, but the tool degrades to sending the original bytes without it.

    Args:
        data: Encoded image bytes.
        mime: Media type of *data*.

    Returns:
        ``(bytes, mime, disclosure)`` for the payload to send.
    """
    try:
        from PIL import Image
    except ImportError:
        return data, mime, "downscale: skipped (Pillow unavailable)"

    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            width, height = image.size
            if max(width, height) <= _DOWNSCALE_MAX_EDGE:
                return data, mime, f"{width}x{height} (no downscale needed)"
            has_alpha = image.mode in ("RGBA", "LA", "PA") or (
                "transparency" in image.info
            )
            image.thumbnail(
                (_DOWNSCALE_MAX_EDGE, _DOWNSCALE_MAX_EDGE), Image.Resampling.LANCZOS
            )
            new_width, new_height = image.size
            buffer = io.BytesIO()
            if has_alpha:
                image.save(buffer, format="PNG", optimize=True)
                new_mime = "image/png"
            else:
                image.convert("RGB").save(
                    buffer, format="JPEG", quality=82, optimize=True
                )
                new_mime = "image/jpeg"
            disclosure = f"downscaled {width}x{height} -> {new_width}x{new_height}"
            return buffer.getvalue(), new_mime, disclosure
    except Exception:
        log.warning("image could not be downscaled; sending it as it arrived")
        return data, mime, "downscale: skipped (image could not be decoded)"


async def _call_vision(
    messages: list[Message],
    provider: str,
    model: str,
    session_id: str | None = None,
) -> str | None:
    """Ask the configured vision model to answer *messages*.

    Args:
        messages: Prompt messages; the image rides on ``Message.images`` as a
            data URL, which every provider format turns into an image block.
        provider: Configured provider alias, or "" for ``build_llm``'s default.
        model: Configured model id, or "" for the provider's first model.
        session_id: Owning session, so request hooks resolve the same identity.

    Returns:
        The model's text, or ``None`` when it reported an error or answered
        empty. Raises ``TimeoutError`` after ``_VISION_TIMEOUT_SECONDS``; the
        caller turns either outcome into a non-blocking tool failure.
    """
    from novakit.llm.oneshot import stream_text_once

    from nova.app.runtime import build_llm

    settings = get_settings()
    resolved_provider = provider.strip() or next(iter(settings.providers), "")
    resolved_model = model.strip()
    if not resolved_model and resolved_provider in settings.providers:
        resolved_model = next(iter(settings.providers[resolved_provider].models), "")
    llm = build_llm(resolved_provider or None, resolved_model or None)
    return await asyncio.wait_for(
        stream_text_once(
            llm,
            messages=messages,
            model=resolved_model,
            session_id=session_id,
            label="vision describe",
        ),
        timeout=_VISION_TIMEOUT_SECONDS,
    )


@tool(
    name="describe_image",
    description=(
        "Describe an image by asking a separately configured vision model. "
        "Use it when you cannot see images yourself (a non-vision main model) "
        "and need to know what a picture shows; if your main model can see "
        "images, prefer read_image instead. Requires vision.enabled in config."
    ),
    parameters={
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "The absolute or relative path to the image file",
            },
            "question": {
                "type": "string",
                "description": (
                    "Optional specific question about the image. Defaults to a "
                    "detailed description request."
                ),
            },
        },
        "required": ["file_path"],
    },
)
async def describe_image(file_path: str, question: str | None = None) -> ToolResult:
    """Describe *file_path* through the configured vision model.

    Args:
        file_path: Path to the image, resolved against the active workspace.
        question: What to ask about the image; a detailed-description prompt
            when omitted.

    Returns:
        The vision model's description on success. Every failure -- vision not
        enabled, missing or oversized file, model error, timeout, empty reply
        -- comes back as ``success=False`` with the reason in ``content``, so
        the main model can keep working instead of losing the turn.
    """
    vision = get_settings().vision
    if not vision.enabled:
        return ToolResult(
            success=False,
            content=(
                "describe_image is not enabled: no vision side-call is "
                "configured. Set vision.enabled to true in config.json "
                "(optionally with vision.provider / vision.model naming a "
                "vision-capable model) to enable it."
            ),
        )

    path = resolve_path(file_path)
    if not path.exists():
        return ToolResult(success=False, content=f"File not found: {file_path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_FORMATS:
        supported = ", ".join(sorted(SUPPORTED_FORMATS))
        return ToolResult(
            success=False,
            content=(
                f"Unsupported image format: {ext}. Supported formats: {supported}"
            ),
        )

    size = path.stat().st_size
    if size > _MAX_IMAGE_BYTES:
        return ToolResult(
            success=False,
            content=(
                f"Image too large: {size} bytes exceeds the "
                f"{_MAX_IMAGE_BYTES}-byte limit for describe_image. "
                "Downscale the image or crop the relevant region first."
            ),
        )

    try:
        # Same reason as read_image: multi-megabyte reads stall the event loop.
        raw = await asyncio.to_thread(path.read_bytes)
    except OSError as exc:
        log.warning("describe_image could not read %s: %s", path, exc)
        return ToolResult(
            success=False, content=f"Error reading image {file_path}: {exc}"
        )

    mime = _MIME_TYPES[ext]
    data, mime, disclosure = await asyncio.to_thread(_downscale_image, raw, mime)
    data_url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    messages = [
        Message(
            role="user",
            content=question.strip()
            if question and question.strip()
            else _DEFAULT_QUESTION,
            images=[data_url],
        )
    ]
    try:
        description = await _call_vision(messages, vision.provider, vision.model, None)
    except Exception as exc:
        log.warning("describe_image vision call failed for %s: %s", path, exc)
        return ToolResult(
            success=False,
            content=(
                f"Vision model call failed for {file_path}: {exc}. "
                "Continue without the description."
            ),
        )
    if description is None or not description.strip():
        return ToolResult(
            success=False,
            content=(
                f"Vision model returned no description for {file_path} "
                "(empty response or provider error). Continue without it."
            ),
        )

    label = vision.model.strip() or vision.provider.strip() or "default"
    content = (
        f"[vision: {label}] {description.strip()}\n"
        f"(sent {mime}, {len(data)} bytes; {disclosure})"
    )
    return ToolResult(success=True, content=content)
