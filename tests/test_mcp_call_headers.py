"""Generic per-call MCP HTTP headers and ``mcp.tool_call`` audit."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import pytest

from nova.audit import AuditEvent, set_audit_sink
from nova.mcp import manager as manager_module
from nova.mcp import transport as transport_module
from nova.mcp.headers import (
    McpHeaderError,
    McpHeaderProvider,
    get_header_provider,
    set_header_provider,
)
from nova.mcp.manager import MCPManager, _build_wrapper, effective_server_configs
from nova.mcp.token_store import TokenRecord, put_token
from nova.mcp.transport import (
    McpError,
    create_transport_async,
    create_transport_for_call,
)


@pytest.fixture(autouse=True)
def _reset_header_and_audit_state():
    set_header_provider(None)
    set_audit_sink(None)
    manager_module._call_clients.clear()
    yield
    set_header_provider(None)
    set_audit_sink(None)
    manager_module._call_clients.clear()


class _ListSink:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def write(self, event: AuditEvent) -> None:
        self.events.append(event)


class _RecordingProvider:
    def __init__(
        self,
        headers: Mapping[str, str] | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.headers = headers
        self.exc = exc
        self.calls: list[tuple[str, Any]] = []

    async def headers_for(
        self, server_name: str, config: Mapping[str, Any]
    ) -> Mapping[str, str] | None:
        self.calls.append((server_name, config))
        if self.exc is not None:
            raise self.exc
        return self.headers


class _FakeTransport:
    def __init__(
        self,
        config: dict,
        server_name: str,
        extra_headers: Mapping[str, str] | None,
    ) -> None:
        self.config = config
        self.server_name = server_name
        self.extra_headers = dict(extra_headers or {})
        self.connected = False
        self.closed = False

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.closed = True


class _FakeClient:
    def __init__(self, name: str, transport: Any) -> None:
        self.name = name
        self.transport = transport
        self.initialized = False
        self.closed = False
        self.calls: list[tuple[str, Any]] = []
        self.error: Exception | None = None
        self.result_text = "base-result"

    async def initialize(self) -> None:
        self.initialized = True

    async def call_tool(self, tool_name: str, arguments: Any = None) -> str:
        self.calls.append((tool_name, arguments))
        if self.error is not None:
            raise self.error
        extra = getattr(self.transport, "extra_headers", None)
        if extra:
            return f"per-call:{sorted(extra.items())}"
        return self.result_text

    async def close(self) -> None:
        self.closed = True


def _install_fakes(monkeypatch: pytest.MonkeyPatch):
    transports: list[_FakeTransport] = []
    clients: list[_FakeClient] = []

    async def fake_create(
        config: dict[str, Any],
        server_name: str,
        extra_headers: Mapping[str, str] | None = None,
    ) -> _FakeTransport:
        transport = _FakeTransport(config, server_name, extra_headers)
        transports.append(transport)
        return transport

    def fake_client(name: str, transport: Any) -> _FakeClient:
        client = _FakeClient(name, transport)
        clients.append(client)
        return client

    monkeypatch.setattr(manager_module, "create_transport_for_call", fake_create)
    monkeypatch.setattr(manager_module, "McpClient", fake_client)
    return transports, clients


def _http_config() -> dict[str, Any]:
    return {"url": "https://example.com/mcp", "headers": {"X-Static": "base"}}


# ── provider registry ───────────────────────────────────────────────────


def test_header_provider_set_get_and_reset() -> None:
    assert get_header_provider() is None
    provider = _RecordingProvider({"X-One": "1"})
    set_header_provider(provider)
    assert get_header_provider() is provider
    assert isinstance(provider, McpHeaderProvider)
    set_header_provider(None)
    assert get_header_provider() is None


# ── create_transport_for_call ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_transport_for_call_merges_case_insensitively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_create(config: dict[str, Any]) -> str:
        captured.append(config)
        return "transport"

    monkeypatch.setattr(transport_module, "_create_transport", fake_create)
    put_token(
        "srv",
        TokenRecord(
            access_token="tok123",
            expires_at=int(time.time() * 1000) + 3_600_000,
            token_type="Bearer",
        ),
    )
    config: dict[str, Any] = {
        "url": "https://example.com/mcp",
        "headers": {"X-Static": "base", "x-custom": "base-custom"},
    }

    result = await create_transport_for_call(
        config, "srv", {"X-Custom": "extra", "X-Extra": "1"}
    )

    assert result == "transport"
    headers = captured[-1]["headers"]
    lowered = {key.lower(): value for key, value in headers.items()}
    assert lowered == {
        "x-static": "base",
        "x-custom": "extra",
        "x-extra": "1",
        "authorization": "Bearer tok123",
    }
    assert len(headers) == 4


@pytest.mark.asyncio
async def test_create_transport_for_call_without_extra_matches_async(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_create(config: dict[str, Any]) -> str:
        captured.append(dict(config))
        return "transport"

    monkeypatch.setattr(transport_module, "_create_transport", fake_create)
    config: dict[str, Any] = {
        "url": "https://example.com/mcp",
        "headers": {"X-Static": "base"},
    }

    await create_transport_for_call(config, "srv")
    await create_transport_for_call(config, "srv", {})
    await create_transport_async(config, "srv")

    assert captured[0] == captured[1] == captured[2]


# ── wrapper behaviour ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_wrapper_uses_and_caches_per_call_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transports, clients = _install_fakes(monkeypatch)
    sink = _ListSink()
    set_audit_sink(sink)
    provider = _RecordingProvider({"Authorization": "Bearer one"})
    set_header_provider(provider)
    base = _FakeClient("srv", object())
    wrapper = _build_wrapper("echo", base, server_name="srv", config=_http_config())

    first = await wrapper(text="topsecret")
    second = await wrapper(text="topsecret")

    assert first.success and second.success
    assert first.content == "per-call:[('Authorization', 'Bearer one')]"
    assert second.content == first.content
    assert base.calls == []
    assert len(clients) == 1
    assert clients[0].initialized
    assert len(transports) == 1
    assert transports[0].extra_headers == {"Authorization": "Bearer one"}

    provider.headers = {"Authorization": "Bearer two"}
    third = await wrapper(text="topsecret")
    assert third.success
    assert len(clients) == 2
    assert clients[1].transport.extra_headers == {"Authorization": "Bearer two"}

    set_header_provider(None)
    fourth = await wrapper(text="topsecret")
    assert fourth.success and fourth.content == "base-result"
    assert len(base.calls) == 1
    assert len(clients) == 2

    assert [event.outcome for event in sink.events] == ["succeeded"] * 4
    for event in sink.events:
        assert event.event == "mcp.tool_call"
        assert event.action == "echo"
        assert event.resource == "srv"
        assert set(event.metadata) == {"duration_ms"}
        assert isinstance(event.metadata["duration_ms"], int)
        assert "topsecret" not in repr(event)


@pytest.mark.asyncio
async def test_wrapper_header_error_is_denied_with_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fakes(monkeypatch)
    sink = _ListSink()
    set_audit_sink(sink)
    set_header_provider(_RecordingProvider(exc=McpHeaderError("no headers today")))
    base = _FakeClient("srv", object())
    wrapper = _build_wrapper("echo", base, server_name="srv", config=_http_config())

    result = await wrapper(text="hi")

    assert not result.success
    assert result.content == "no headers today"
    assert base.calls == []
    assert len(sink.events) == 1
    event = sink.events[0]
    assert event.event == "mcp.tool_call"
    assert event.action == "echo"
    assert event.resource == "srv"
    assert event.outcome == "denied"
    assert set(event.metadata) == {"duration_ms"}


@pytest.mark.asyncio
async def test_wrapper_unexpected_provider_error_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fakes(monkeypatch)
    sink = _ListSink()
    set_audit_sink(sink)
    set_header_provider(_RecordingProvider(exc=RuntimeError("boom")))
    base = _FakeClient("srv", object())
    wrapper = _build_wrapper("echo", base, server_name="srv", config=_http_config())

    result = await wrapper(text="hi")

    assert not result.success
    assert "boom" in result.content
    assert [event.outcome for event in sink.events] == ["failed"]


@pytest.mark.asyncio
async def test_wrapper_mcp_error_is_failed_with_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sink = _ListSink()
    set_audit_sink(sink)
    base = _FakeClient("srv", object())
    base.error = McpError(-32601, "not found")
    wrapper = _build_wrapper("echo", base, server_name="srv", config=_http_config())

    result = await wrapper(text="hi")

    assert not result.success
    assert "not found" in result.content
    assert [event.outcome for event in sink.events] == ["failed"]
    assert sink.events[0].action == "echo"
    assert sink.events[0].resource == "srv"


@pytest.mark.asyncio
async def test_wrapper_never_consults_provider_for_stdio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fakes(monkeypatch)
    provider = _RecordingProvider({"Authorization": "Bearer one"})
    set_header_provider(provider)
    base = _FakeClient("srv", object())
    wrapper = _build_wrapper(
        "echo", base, server_name="srv", config={"command": "srv-bin"}
    )

    result = await wrapper(text="hi")

    assert result.success and result.content == "base-result"
    assert provider.calls == []


@pytest.mark.asyncio
async def test_legacy_two_arg_wrapper_skips_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fakes(monkeypatch)
    provider = _RecordingProvider({"Authorization": "Bearer one"})
    set_header_provider(provider)
    base = _FakeClient("srv", object())
    wrapper = _build_wrapper("echo", base)

    result = await wrapper(text="hi")

    assert result.success and result.content == "base-result"
    assert provider.calls == []


# ── cache lifecycle ───────────────────────────────────────────────────────


async def _populate_cache(monkeypatch: pytest.MonkeyPatch):
    _, clients = _install_fakes(monkeypatch)
    set_header_provider(_RecordingProvider({"Authorization": "Bearer one"}))
    base = _FakeClient("srv", object())
    wrapper = _build_wrapper("echo", base, server_name="srv", config=_http_config())
    result = await wrapper(text="hi")
    assert result.success
    assert len(manager_module._call_clients) == 1
    return clients


@pytest.mark.asyncio
async def test_shutdown_closes_cached_call_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients = await _populate_cache(monkeypatch)

    manager = MCPManager()
    manager._initialized = True
    await manager.shutdown()

    assert clients[0].closed
    assert manager_module._call_clients == {}


@pytest.mark.asyncio
async def test_reload_closes_cached_call_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients = await _populate_cache(monkeypatch)

    manager = MCPManager()
    await manager.reload()

    assert clients[0].closed
    assert manager_module._call_clients == {}


# ── effective configs ─────────────────────────────────────────────────────


def test_effective_server_configs_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = {"srv": {"url": "https://example.com/mcp"}}
    monkeypatch.setattr(manager_module, "_effective_server_configs", lambda: expected)
    assert effective_server_configs() is expected
