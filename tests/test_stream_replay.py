"""SSE replay buffer + resume contract (Wave3, branch feature/parallel-sessions-sse).

Covers: per-session deque(maxlen=500) with monotonic sequence + id: prefix and
untouched JSON payloads, gapless replay_since, unknown-cursor full replay +
resync (never silent skip), maxlen enforcement, endpoint replay-then-tail
with identical bytes, the status endpoint, slow-client drops, and the
registry-reaper TTL hook into the buffer.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from nova.agent import AgentEvent
from nova.db.database import close_db
from nova.server import create_app
from nova.server.request_registry import RequestRegistry
from nova.server.stream_buffer import StreamBuffer
from nova.settings import get_settings


@pytest_asyncio.fixture(autouse=True)
async def reset_state():
    get_settings.cache_clear()
    await close_db()
    yield
    get_settings.cache_clear()
    await close_db()


SCRIPT = [
    (AgentEvent.SESSION, "sess-R"),
    (AgentEvent.TURN_START, None),
    (AgentEvent.TEXT_START, None),
    (AgentEvent.TEXT_DELTA, "part-1"),
    (AgentEvent.TEXT_DELTA, "part-2"),
    (AgentEvent.TEXT_END, None),
    (AgentEvent.TURN_END, None),
    (AgentEvent.DONE, {"reason": "", "content": "part-1part-2"}),
]


def _stub_event_stream(script):
    async def _fake(request, **kwargs):
        for event, data in script:
            yield event, data

    return _fake


def _parse(body: bytes) -> list[tuple[int, bytes]]:
    frames: list[tuple[int, bytes]] = []
    for part in body.split(b"\n\n"):
        if not part.strip():
            continue
        id_line, _, data_line = part.partition(b"\n")
        assert id_line.startswith(b"id: "), f"missing SSE id prefix: {part!r}"
        frames.append((int(id_line.split(b":")[1]), data_line))
    return frames


def _make_app(monkeypatch, tmp_path, name, script=SCRIPT):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / name))
    app = create_app(settings=get_settings())
    app.state.context.chat_service._agent_event_stream = _stub_event_stream(script)
    return app


def test_buffer_append_assigns_monotonic_sequence_and_preserves_payload():
    buffer = StreamBuffer()
    raw = b'data: {"type":"text-delta","id":"t","delta":"a"}\n\n'
    sequence, framed = buffer.append("s", raw)
    assert sequence == 1
    assert framed == b"id: 1\n" + raw
    sequence, _ = buffer.append("s", raw)
    assert sequence == 2
    assert buffer.last_sequence("s") == 2
    assert buffer.last_sequence("other") == 0
    payload = json.loads(framed.split(b"\n", 1)[1][len(b"data: ") :])
    assert payload == {"type": "text-delta", "id": "t", "delta": "a"}


def test_buffer_replay_gapless_and_unknown_cursor_resync():
    buffer = StreamBuffer()
    raws = [b'data: {"type":"t","n":%d}\n\n' % i for i in range(5)]
    for raw in raws:
        buffer.append("s", raw)

    frames, last_sequence, resync = buffer.replay_since("s", 0)
    assert last_sequence == 5 and resync is False
    assert len(frames) == 5

    head, _, _ = buffer.replay_since("s", 2)
    assert len(head) == 3
    first_two, _, _ = buffer.replay_since("s", 0)
    assert first_two[:2] + head == frames

    empty, last_sequence, resync = buffer.replay_since("s", 5)
    assert empty == [] and last_sequence == 5 and resync is False

    none_cursor, _, resync = buffer.replay_since("s", None)
    assert none_cursor == [] and resync is False

    full, last_sequence, resync = buffer.replay_since("s", 999)
    assert full == frames and last_sequence == 5 and resync is True

    full, _, resync = buffer.replay_since("s", -3)
    assert full == frames and resync is True


def test_buffer_maxlen_500_enforced():
    buffer = StreamBuffer()
    for i in range(600):
        buffer.append("s", b'data: {"n":%d}\n\n' % i)
    assert len(buffer._session_frames["s"]) == 500
    assert buffer.last_sequence("s") == 600
    assert buffer._session_frames["s"][0][0] == 101

    frames, last_sequence, resync = buffer.replay_since("s", 100)
    assert len(frames) == 500 and resync is False and last_sequence == 600

    frames, last_sequence, resync = buffer.replay_since("s", 50)
    assert len(frames) == 500 and resync is True


@pytest.mark.asyncio
async def test_chat_stream_ai_sdk_assigns_monotonic_sequence(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path, "home-sdk")
    chat_service = app.state.context.chat_service
    chunks = [
        chunk
        async for chunk in chat_service.chat_stream_ai_sdk(
            # A stand-in for ChatRequest has to carry message and metadata: the
            # first is the turn's prompt, the second the injected-message
            # marker, and both are read before the agent is ever consulted.
            type(
                "R",
                (),
                {"session_id": "sess-R", "message": "hi", "metadata": {}},
            )()
        )
    ]
    assert len(chunks) >= 5
    sequences = [int(c.split(b"\n", 1)[0].split(b":")[1]) for c in chunks]
    assert sequences == list(range(1, len(chunks) + 1))

    replayed, last_sequence, resync = chat_service._stream_buffer.replay_since(
        "sess-R", 0
    )
    assert replayed == chunks and last_sequence == len(chunks) and resync is False
    assert chat_service._stream_buffer.is_done("sess-R") is True


def test_endpoint_replays_resume_cursor_identical_then_status(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path, "home-ep")
    client = TestClient(app)

    fresh = client.post(
        "/api/chat/stream", json={"message": "hi", "session_id": "sess-E"}
    )
    assert fresh.status_code == 200
    full = _parse(fresh.content)
    assert [sequence for sequence, _ in full] == list(range(1, len(full) + 1))
    assert full[-1][1] == b"data: [DONE]"

    resumed = client.post(
        "/api/chat/stream",
        json={"message": "hi", "session_id": "sess-E", "resume_from_seq": 2},
    )
    assert resumed.status_code == 200
    assert resumed.headers["x-nova-stream-resync"] == "false"
    assert _parse(resumed.content) == full[2:]

    status = client.get("/api/chat/stream/status", params={"session_id": "sess-E"})
    assert status.status_code == 200
    assert status.json() == {"status": "done", "last_seq": len(full)}


def test_endpoint_unknown_cursor_replays_full_with_resync(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path, "home-resync")
    client = TestClient(app)

    fresh = client.post(
        "/api/chat/stream", json={"message": "hi", "session_id": "sess-U"}
    )
    full = _parse(fresh.content)

    resumed = client.post(
        "/api/chat/stream",
        json={"message": "hi", "session_id": "sess-U", "resume_from_seq": 9999},
    )
    assert resumed.status_code == 200
    assert resumed.headers["x-nova-stream-resync"] == "true"
    assert _parse(resumed.content) == full


@pytest.mark.asyncio
async def test_detach_continues_to_completion_gapless(monkeypatch, tmp_path):
    script = (
        [
            (AgentEvent.SESSION, "sess-D1"),
            (AgentEvent.TURN_START, None),
            (AgentEvent.TEXT_START, None),
        ]
        + [(AgentEvent.TEXT_DELTA, f"p{i}") for i in range(6)]
        + [(AgentEvent.TEXT_END, None), (AgentEvent.TURN_END, None)]
        + [(AgentEvent.DONE, {"reason": "", "content": "x"})]
    )

    async def slow_stream(request, **kwargs):
        for event, data in script:
            if event == AgentEvent.TEXT_DELTA:
                await asyncio.sleep(0.05)
            yield event, data

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home-detach"))
    app = create_app(settings=get_settings())
    chat_service = app.state.context.chat_service
    chat_service._agent_event_stream = slow_stream
    await chat_service._request_registry.register("sess-D1", object())

    async def _collect():
        return [
            chunk
            async for chunk in chat_service.chat_stream_ai_sdk(
                SimpleNamespace(session_id="sess-D1", message="hi", metadata={})
            )
        ]

    task = asyncio.create_task(_collect())
    deadline = asyncio.get_running_loop().time() + 15
    while chat_service._stream_buffer.last_sequence("sess-D1") < 2:
        assert asyncio.get_running_loop().time() < deadline, "producer stalled"
        await asyncio.sleep(0.02)
    assert await chat_service._request_registry.detach("sess-D1") is True
    assert await chat_service._request_registry.slot_state("sess-D1") == "detached"
    assert (
        await chat_service._request_registry.try_register("sess-D1", object()) is False
    )
    chunks = await asyncio.wait_for(task, timeout=30)
    assert chunks, "detached producer must run to completion"
    assert b"[DONE]" in chunks[-1]
    assert await chat_service._request_registry.slot_state("sess-D1") == "done"
    replayed, last_sequence, resync = chat_service._stream_buffer.replay_since(
        "sess-D1", 0
    )
    assert resync is False and last_sequence == len(chunks)
    assert replayed == chunks


def test_endpoint_resume_after_detach_replays_gapless(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path, "home-resume-detach")
    client = TestClient(app)

    fresh = client.post(
        "/api/chat/stream", json={"message": "hi", "session_id": "sess-E2"}
    )
    assert fresh.status_code == 200
    full = _parse(fresh.content)
    assert full[-1][1] == b"data: [DONE]"

    resumed = client.post(
        "/api/chat/stream",
        json={"message": "hi", "session_id": "sess-E2", "resume_from_seq": 2},
    )
    assert resumed.status_code == 200
    assert resumed.headers["x-nova-stream-resync"] == "false"
    assert _parse(resumed.content) == full[2:]


def test_endpoint_idle_stream_emits_ping_heartbeat(monkeypatch, tmp_path):
    import nova.server.chat_stream as stream_module

    monkeypatch.setattr(stream_module, "STREAM_HEARTBEAT_INTERVAL_SECONDS", 0.2)

    async def slow_start(request, **kwargs):
        await asyncio.sleep(0.6)
        for event, data in [
            (AgentEvent.SESSION, "sess-H"),
            (AgentEvent.TURN_START, None),
            (AgentEvent.DONE, {"reason": "", "content": "x"}),
        ]:
            yield event, data

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home-hb"))
    app = create_app(settings=get_settings())
    app.state.context.chat_service._agent_event_stream = slow_start
    client = TestClient(app)

    response = client.post(
        "/api/chat/stream", json={"message": "hi", "session_id": "sess-H"}
    )
    assert response.status_code == 200
    assert b":ping" in response.content
    assert b"data: [DONE]" in response.content


def test_live_stream_holds_until_turn_end_despite_stall(monkeypatch, tmp_path):
    """A connected client rides out a mid-turn stall and still gets the terminal event.

    Regression: a silent upstream (a gateway that stops sending before
    ``response.completed``) used to trip the live loop's no-progress park, closing
    the SSE before the turn ended, so the client never saw the terminal error.
    The connection now tracks the turn to its end (itself bounded by the
    provider's own idle/total timeout); only a client disconnect or server
    shutdown parks it early.
    """
    import nova.server.chat_stream as stream_module

    # Heartbeat fast so the stall produces visible :ping frames while the
    # connection is held open, rather than a premature close.
    monkeypatch.setattr(stream_module, "STREAM_HEARTBEAT_INTERVAL_SECONDS", 0.05)

    async def stalling_stream(request, **kwargs):
        yield AgentEvent.SESSION, "sess-STALL"
        yield AgentEvent.TURN_START, None
        # A long silence with no events, well past the old park window.
        await asyncio.sleep(0.8)
        yield AgentEvent.ERROR, {"message": "stream ended before response.completed"}

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home-stall"))
    app = create_app(settings=get_settings())
    app.state.context.chat_service._agent_event_stream = stalling_stream
    client = TestClient(app)

    response = client.post(
        "/api/chat/stream", json={"message": "hi", "session_id": "sess-STALL"}
    )

    assert response.status_code == 200
    body = response.content
    assert b":ping" in body  # heartbeats kept the connection warm during the stall
    assert b'"type":"error"' in body
    assert b"stream ended before response.completed" in body
    assert b"data: [DONE]" in body


@pytest.mark.asyncio
async def test_resume_tail_follows_until_done_not_parked_on_idle(monkeypatch, tmp_path):
    """A resumed connection follows a stalled in-flight turn to completion.

    Regression: the resume live-tail used to return after a fixed no-progress
    window elapsed with no new frame, dropping a slow or quiet in-flight turn
    before it finished. It now ends only on ``is_done`` (turn complete), client
    disconnect, or server shutdown.
    """
    import nova.server.chat_stream as stream_module
    from nova.server.chat_stream import ChatStreamOrchestrator
    from nova.server.schemas import ChatRequest

    monkeypatch.setattr(stream_module, "STREAM_HEARTBEAT_INTERVAL_SECONDS", 0.05)

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home-resume-hold"))
    app = create_app(settings=get_settings())
    chat_service = app.state.context.chat_service
    buffer = chat_service.stream_buffer
    registry = chat_service.request_registry

    session_id = "sess-RESUME-HOLD"
    # An in-flight turn: a couple of buffered frames, slot detached (follow), not done.
    await registry.register(session_id, object())
    assert await registry.detach(session_id) is True
    buffer.begin_turn(session_id)
    buffer.append(session_id, b'data: {"type":"start"}\n\n')
    buffer.append(session_id, b'data: {"type":"text-delta","delta":"hi"}\n\n')

    class _FakeApp:
        state = app.state

    class _FakeRequest:
        app = _FakeApp()

        async def is_disconnected(self) -> bool:
            return False

    orchestrator = ChatStreamOrchestrator(_FakeRequest())
    request = ChatRequest(message="", session_id=session_id, resume_from_seq=1)
    response = await orchestrator.handle_chat_stream(request)

    async def consume() -> list[bytes]:
        collected: list[bytes] = []
        async for chunk in response.body_iterator:
            collected.append(chunk if isinstance(chunk, bytes) else bytes(chunk))
        return collected

    async def finish_turn_later() -> None:
        # Well past the (tiny, monkeypatched) old park window.
        await asyncio.sleep(0.5)
        buffer.append(session_id, b'data: {"type":"finish"}\n\n')
        buffer.append(session_id, b"data: [DONE]\n\n")
        buffer.mark_done(session_id)

    consumer = asyncio.create_task(consume())
    finisher = asyncio.create_task(finish_turn_later())
    chunks = await asyncio.wait_for(consumer, timeout=5)
    await finisher

    joined = b"".join(chunks)
    assert b":ping" in joined  # heartbeats during the stall, not an early park
    assert b'"type":"finish"' in joined  # frames delivered after the old park window
    assert b"data: [DONE]" in joined  # tailed all the way to the terminal frame


def test_endpoint_unknown_session_status_idle(monkeypatch, tmp_path):
    app = _make_app(monkeypatch, tmp_path, "home-404")
    client = TestClient(app)
    response = client.get("/api/chat/stream/status", params={"session_id": "nope"})
    assert response.status_code == 200
    assert response.json() == {"status": "idle", "last_seq": 0}


def test_slow_subscriber_drops_without_blocking():
    buffer = StreamBuffer()
    subscriber_queue = buffer.subscribe("s", maxsize=2)
    for _ in range(5):
        buffer.append("s", b'data: {"t":1}\n\n')
    assert subscriber_queue.qsize() == 2
    assert buffer.last_sequence("s") == 5
    buffer.unsubscribe("s", subscriber_queue)


@pytest.mark.asyncio
async def test_live_subscriber_receives_tail():
    buffer = StreamBuffer()
    subscriber_queue = buffer.subscribe("s")
    buffer.append("s", b'data: {"n":1}\n\n')
    buffer.append("s", b'data: {"n":2}\n\n')
    got = [await asyncio.wait_for(subscriber_queue.get(), timeout=5) for _ in range(2)]
    assert got == buffer.replay_since("s", 0)[0]
    buffer.unsubscribe("s", subscriber_queue)


@pytest.mark.asyncio
async def test_registry_reaper_evicts_buffer_with_slot():
    registry = RequestRegistry()
    buffer = StreamBuffer()
    registry.attach_buffer(buffer)
    await registry.register("s", object())
    buffer.append("s", b'data: {"t":1}\n\n')
    evicted = await registry.evict_idle(now=time.monotonic() + 3600.0)
    assert evicted == ["s"]
    assert buffer.last_sequence("s") == 0


def test_endpoint_resume_tails_live_stream(monkeypatch, tmp_path):
    script = (
        [
            (AgentEvent.SESSION, "sess-L"),
            (AgentEvent.TURN_START, None),
            (AgentEvent.TEXT_START, None),
        ]
        + [(AgentEvent.TEXT_DELTA, f"p{i}") for i in range(6)]
        + [(AgentEvent.TEXT_END, None), (AgentEvent.TURN_END, None)]
        + [(AgentEvent.DONE, {"reason": "", "content": "x"})]
    )

    async def slow_stream(request, **kwargs):
        for event, data in script:
            if event == AgentEvent.TEXT_DELTA:
                await asyncio.sleep(0.05)
            yield event, data

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home-live"))
    app = create_app(settings=get_settings())
    chat_service = app.state.context.chat_service
    chat_service._agent_event_stream = slow_stream

    results: dict = {}

    def run_fresh():
        try:
            client = TestClient(app)
            response = client.post(
                "/api/chat/stream", json={"message": "hi", "session_id": "sess-L"}
            )
            results["fresh"] = (response.status_code, response.content)
        except Exception as error:
            results["fresh"] = error

    def run_resume():
        try:
            client = TestClient(app)
            response = client.post(
                "/api/chat/stream",
                json={"message": "hi", "session_id": "sess-L", "resume_from_seq": 2},
            )
            results["resume"] = (response.status_code, response.content)
        except Exception as error:
            results["resume"] = error

    fresh_thread = threading.Thread(target=run_fresh, daemon=True)
    fresh_thread.start()
    deadline = time.monotonic() + 15
    while (
        chat_service._stream_buffer.last_sequence("sess-L") < 2
        and time.monotonic() < deadline
    ):
        time.sleep(0.02)
    assert chat_service._stream_buffer.last_sequence("sess-L") >= 2, (
        "producer never emitted"
    )
    resume_thread = threading.Thread(target=run_resume, daemon=True)
    resume_thread.start()
    fresh_thread.join(timeout=60)
    resume_thread.join(timeout=60)
    assert not fresh_thread.is_alive() and not resume_thread.is_alive()

    assert not isinstance(results["fresh"], Exception), repr(results["fresh"])
    assert not isinstance(results["resume"], Exception), repr(results["resume"])
    assert results["fresh"][0] == 200 and results["resume"][0] == 200
    full = _parse(results["fresh"][1])
    tailed = _parse(results["resume"][1])
    assert [sequence for sequence, _ in full] == list(range(1, len(full) + 1))
    assert tailed[-1][1] == b"data: [DONE]"
    assert [sequence for sequence, _ in tailed] == list(range(3, len(full) + 1))
    frames_by_sequence = dict(full)
    for sequence, data_line in tailed:
        assert frames_by_sequence[sequence] == data_line


def test_append_clears_done_flag_so_new_turn_reopens_stream() -> None:
    """A new turn must un-done the session buffer.

    Regression: turn 1 ends (mark_done) then an auto-wake turn appends new
    frames, but the stale done flag made a resume tail end on its first
    empty poll -- truncating the in-flight turn and leaving the client with
    an empty assistant message.
    """
    buffer = StreamBuffer()
    buffer.append("s1", b'data: {"t":1}\n\n')
    buffer.mark_done("s1")
    assert buffer.is_done("s1") is True

    buffer.append("s1", b'data: {"t":2}\n\n')

    assert buffer.is_done("s1") is False
    assert buffer.last_sequence("s1") == 2


def test_replay_stale_cursor_returns_only_latest_turn() -> None:
    """A finished turn must not ride back in on a stale cursor.

    Regression: after a turn ended the client cleared its cursor; the
    auto-wake turn's resume (cursor 0) then replayed the whole buffer --
    the previous turn again, with a second [DONE].
    """
    buffer = StreamBuffer()
    for _ in range(3):
        buffer.append("s", b'data: {"turn":1}\n\n')
    buffer.mark_done("s")
    for _ in range(2):
        buffer.append("s", b'data: {"turn":2}\n\n')

    frames, last, resync = buffer.replay_since("s", 0)

    assert last == 5
    assert resync is True  # clamped: client must reset to this prefix
    seqs = [int(f.split(b"id: ")[1].split(b"\n")[0]) for f in frames]
    assert seqs == [4, 5], f"only the latest turn expected, got {seqs}"


def test_replay_in_arm_window_returns_empty() -> None:
    """Resume landing between begin_turn and the new turn's first append must
    not replay the finished previous turn: every buffered frame belongs to a
    prior turn, so replay is empty and the resume follows the imminent turn
    live. This is the exact production race (19ms window in the capture)."""
    buffer = StreamBuffer()
    for _ in range(3):
        buffer.append("s", b'data: {"turn":1}\n\n')
    buffer.append("s", b"data: [DONE]\n\n")
    buffer.mark_done("s")

    buffer.begin_turn("s")
    assert buffer.has_pending_turn("s")
    assert not buffer.is_done("s")

    frames, last, resync = buffer.replay_since("s", 0)

    assert frames == []
    assert last == 4
    assert resync is True

    # The new turn's first append opens the boundary and clears pending.
    buffer.append("s", b'data: {"turn":2}\n\n')
    assert not buffer.has_pending_turn("s")
    frames, _, _ = buffer.replay_since("s", 0)
    seqs = [int(f.split(b"id: ")[1].split(b"\n")[0]) for f in frames]
    assert seqs == [5]


def test_abort_turn_restores_done_and_disarms() -> None:
    """A turn that fails before its first append must not leave the session
    hanging: pending is disarmed and done restored so a resume returns
    promptly instead of tailing until timeout."""
    buffer = StreamBuffer()
    buffer.append("s", b'data: {"turn":1}\n\n')
    buffer.mark_done("s")

    buffer.begin_turn("s")
    buffer.abort_turn("s")

    assert not buffer.has_pending_turn("s")
    assert buffer.is_done("s")


def test_replay_cursor_inside_latest_turn_is_gapless() -> None:
    buffer = StreamBuffer()
    for _ in range(3):
        buffer.append("s", b'data: {"turn":1}\n\n')
    buffer.mark_done("s")
    for _ in range(4):
        buffer.append("s", b'data: {"turn":2}\n\n')

    frames, _, resync = buffer.replay_since("s", 5)

    seqs = [int(f.split(b"id: ")[1].split(b"\n")[0]) for f in frames]
    assert seqs == [6, 7]
    assert resync is False


def test_replay_cursor_spanning_turns_clamps_to_latest() -> None:
    """Cursor from mid-turn-1 must not drag turn-1's tail into turn-2's resume."""
    buffer = StreamBuffer()
    for _ in range(4):
        buffer.append("s", b'data: {"turn":1}\n\n')
    buffer.mark_done("s")
    for _ in range(2):
        buffer.append("s", b'data: {"turn":2}\n\n')

    frames, _, _ = buffer.replay_since("s", 2)

    seqs = [int(f.split(b"id: ")[1].split(b"\n")[0]) for f in frames]
    assert seqs == [5, 6]


def test_replay_unknown_cursor_returns_only_latest_turn() -> None:
    buffer = StreamBuffer()
    buffer.append("s", b'data: {"turn":1}\n\n')
    buffer.mark_done("s")
    buffer.append("s", b'data: {"turn":2}\n\n')

    frames, _, resync = buffer.replay_since("s", 9999)

    seqs = [int(f.split(b"id: ")[1].split(b"\n")[0]) for f in frames]
    assert seqs == [2]
    assert resync is True


def test_single_turn_resume_unaffected_by_boundary() -> None:
    """Within one turn the boundary must not drop legitimate frames."""
    buffer = StreamBuffer()
    for _ in range(5):
        buffer.append("s", b'data: {"turn":1}\n\n')

    frames, _, resync = buffer.replay_since("s", 1)

    seqs = [int(f.split(b"id: ")[1].split(b"\n")[0]) for f in frames]
    assert seqs == [2, 3, 4, 5]
    assert resync is False


def test_resume_after_completed_turn_returns_single_done(monkeypatch, tmp_path):
    """Route-level repro of the reported capture: two turns buffered, the
    auto-wake resume (cursor 0) must return only the latest turn's frames
    with a single [DONE] -- never the previous turn again."""
    from fastapi.testclient import TestClient

    from nova.server import create_app
    from nova.settings import get_settings

    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "home-twoturns"))
    app = create_app(settings=get_settings())
    buf = app.state.context.stream_buffer
    sid = "sess-twoturns"

    def frame(text):
        return text.encode("utf-8")

    # Turn 1: a full completed turn, exactly like the subagent_status turn
    # in the capture (session/context/start/text/tool/finish/[DONE]).
    for payload in [
        b'data: {"type":"start","messageId":"m1"}\n\n',
        b'data: {"type":"text-delta","id":"t-old","delta":"old answer"}\n\n',
        b'data: {"type":"finish"}\n\n',
        b"data: [DONE]\n\n",
    ]:
        buf.append(sid, payload)
    buf.mark_done(sid)
    # Turn 2: the auto-wake turn.
    for payload in [
        b'data: {"type":"start","messageId":"m2"}\n\n',
        b'data: {"type":"text-delta","id":"t-new","delta":"new answer"}\n\n',
        b'data: {"type":"finish"}\n\n',
        b"data: [DONE]\n\n",
    ]:
        buf.append(sid, payload)

    client = TestClient(app)
    response = client.post(
        "/api/chat/stream",
        json={"message": "", "session_id": sid, "resume_from_seq": 0},
    )

    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "new answer" in body
    assert "old answer" not in body
    assert body.count("[DONE]") == 1
