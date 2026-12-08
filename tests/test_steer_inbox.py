"""SteerInbox queue semantics: FIFO, image extraction, bounds."""

from __future__ import annotations

import pytest

from nova.server.schemas import AttachmentData
from nova.server.steer_inbox import SteerInbox, SteerInboxFull, SteerItem

TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAE"
    "hQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _image_attachment(ref: str = TINY_PNG) -> AttachmentData:
    return AttachmentData(
        id="a1",
        type="image",
        name="shot.png",
        content=[{"type": "image", "image": ref}],
    )


def test_enqueue_returns_position_and_drain_is_fifo() -> None:
    inbox = SteerInbox()
    assert inbox.enqueue("s", SteerItem(message="first")) == 1
    assert inbox.enqueue("s", SteerItem(message="second")) == 2
    assert inbox.has_pending("s") is True
    assert len(inbox) == 2

    drained = inbox.pop_all("s")
    assert [item.message for item in drained] == ["first", "second"]
    assert inbox.has_pending("s") is False
    assert len(inbox) == 0


def test_pop_all_unknown_session_returns_empty() -> None:
    inbox = SteerInbox()
    assert inbox.pop_all("nope") == []
    assert inbox.has_pending("nope") is False


@pytest.mark.asyncio
async def test_drain_unknown_session_returns_empty() -> None:
    inbox = SteerInbox()
    assert await inbox.drain("nope") == []
    assert inbox.has_pending("nope") is False


@pytest.mark.asyncio
async def test_drain_keeps_display_text_and_extracts_images() -> None:
    inbox = SteerInbox()
    inbox.enqueue(
        "s",
        SteerItem(
            message="look",
            display_text="look (shown)",
            attachments=[_image_attachment()],
        ),
    )
    (item,) = await inbox.drain("s")
    assert item.content == "look"
    assert item.display_text == "look (shown)"
    assert item.images == [TINY_PNG]


@pytest.mark.asyncio
async def test_drain_skips_remote_and_non_image_parts() -> None:
    inbox = SteerInbox()
    inbox.enqueue(
        "s",
        SteerItem(
            message="mix",
            attachments=[
                AttachmentData(
                    id="a1",
                    type="image",
                    name="remote.png",
                    content=[{"type": "image", "image": "https://x/y.png"}],
                ),
                AttachmentData(
                    id="a2",
                    type="document",
                    name="doc.txt",
                    content=[{"type": "text", "text": "hello"}],
                ),
            ],
        ),
    )
    (item,) = await inbox.drain("s")
    assert item.images == []


def test_enqueue_over_limit_raises() -> None:
    inbox = SteerInbox(max_per_session=2)
    inbox.enqueue("s", SteerItem(message="one"))
    inbox.enqueue("s", SteerItem(message="two"))
    with pytest.raises(SteerInboxFull):
        inbox.enqueue("s", SteerItem(message="three"))
    assert len(inbox) == 2


def test_default_limit_is_twenty() -> None:
    inbox = SteerInbox()
    for index in range(20):
        inbox.enqueue("s", SteerItem(message=f"m{index}"))
    with pytest.raises(SteerInboxFull):
        inbox.enqueue("s", SteerItem(message="overflow"))


def test_remove_drops_only_the_matching_item() -> None:
    inbox = SteerInbox()
    first = SteerItem(message="one")
    second = SteerItem(message="two")
    inbox.enqueue("s", first)
    inbox.enqueue("s", second)

    assert inbox.remove("s", first.id) is True
    remaining = inbox.pop_all("s")
    assert [item.message for item in remaining] == ["two"]
    # A second removal of the same id finds nothing and does not clear others.
    assert inbox.remove("s", first.id) is False


def test_remove_unknown_session_is_false() -> None:
    assert SteerInbox().remove("gone", "nope") is False
