"""Plugin v2 phase 3: ctx routes, manager collection, SSE plugin frames, proxy."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio

from nova.app import runtime as runtime_module
from nova.db.config import DatabaseConfig
from nova.db.database import close_db, init_db
from nova.plugins import manager as plugin_manager
from nova.plugins.context import PluginContext
from nova.server.session_event_bus import SessionEventBus
from nova.settings import get_settings

ROUTE_PY = """\
def register(ctx):
    def hello(request):
        return {"hello": "world", "method": request.method}

    def plain():
        return {"plain": True}

    async def ahello(request):
        return {"async": True, "method": request.method}

    def boom(request):
        raise RuntimeError("secret-boom-detail")

    ctx.register_route("GET", "/hello", hello)
    ctx.register_route("POST", "/plain", plain)
    ctx.register_route("GET", "/async", ahello)
    ctx.register_route("GET", "/boom", boom)
"""

PUBLISH_PY = """\
def register(ctx):
    def ping(request):
        ctx.publish_plugin("ping", {"ok": True}, session_id="s1", retained=True)
        return {"done": True}

    ctx.register_route("GET", "/ping", ping)
"""


def _write_plugin(
    home: Path, name: str, *, plugin_py: str = ROUTE_PY, enabled: bool = True
) -> Path:
    target = home / "plugins" / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "plugin.toml").write_text(
        f'name = "{name}"\nversion = "1.0.0"\nenabled = {str(enabled).lower()}\n',
        encoding="utf-8",
    )
    (target / "plugin.py").write_text(plugin_py, encoding="utf-8")
    return target


@pytest_asyncio.fixture(autouse=True)
async def _plugin_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    home = tmp_path / "plugin-home"
    (home / "plugins").mkdir(parents=True, exist_ok=True)
    (home / "config.json").write_text(json.dumps({"providers": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVA_HOME", str(home))
    get_settings.cache_clear()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    await init_db(DatabaseConfig(path=str(tmp_path / "plugin-routes-test.db")))
    yield home
    await close_db()
    plugin_manager.PluginManager._instance = None
    runtime_module._registry_cache.clear()
    runtime_module._last_plugin_marker[0] = ""
    get_settings.cache_clear()


# --- PluginContext.register_route -------------------------------------------


def test_register_route_validates_and_normalizes() -> None:
    ctx = PluginContext()

    def handler() -> dict[str, bool]:
        return {"ok": True}

    spec = ctx.register_route("get", "/hello", handler)
    assert spec.method == "GET"
    assert spec.path == "/hello"
    assert ctx.routes == [spec]

    for method, path, bad_handler in [
        ("FETCH", "/x", handler),
        ("", "/x", handler),
        ("GET", "", handler),
        ("GET", "no-slash", handler),
        ("GET", "/api/x", handler),
        ("GET", "/api", handler),
        ("GET", "https://evil.example/x", handler),
        ("GET", "//evil.example/x", handler),
        ("GET", "/a/../b", handler),
        ("GET", "/a/%2e%2e/b", handler),
        ("GET", "/x", "not-callable"),
    ]:
        with pytest.raises(ValueError):
            ctx.register_route(method, path, bad_handler)  # type: ignore[arg-type]
    assert ctx.routes == [spec]


def test_publish_plugin_noop_without_publisher_and_calls_bound_one() -> None:
    ctx = PluginContext()
    ctx.publish_plugin("k", {"v": 1})  # no publisher bound: must not raise

    seen: list[tuple[str, Any, str | None, bool]] = []
    ctx.plugin_publisher = lambda kind, data, sid, retained: seen.append(
        (kind, data, sid, retained)
    )
    ctx.publish_plugin("k", {"v": 2}, session_id="s1", retained=True)
    assert seen == [("k", {"v": 2}, "s1", True)]


# --- SessionEventBus plugin frames ------------------------------------------


def test_publish_plugin_broadcast_shape_not_retained_by_default() -> None:
    bus = SessionEventBus()
    queue = bus.subscribe()

    bus.publish_plugin("plug", "board", {"n": 1}, session_id="s1")

    assert queue.get_nowait() == {
        "type": "plugin",
        "plugin_id": "plug",
        "kind": "board",
        "session_id": "s1",
        "data": {"n": 1},
    }
    assert bus.plugin_snapshot() == []


def test_publish_plugin_retained_snapshot_returns_copies() -> None:
    bus = SessionEventBus()
    bus.publish_plugin("plug", "board", {"n": 1}, session_id="s1", retained=True)
    bus.publish_plugin("plug", "board", {"n": 2}, session_id="s1", retained=True)
    bus.publish_plugin("other", "board", {"n": 3}, retained=True)

    snapshot = bus.plugin_snapshot()
    assert snapshot == [
        {
            "type": "plugin",
            "plugin_id": "plug",
            "kind": "board",
            "session_id": "s1",
            "data": {"n": 2},
        },
        {
            "type": "plugin",
            "plugin_id": "other",
            "kind": "board",
            "session_id": None,
            "data": {"n": 3},
        },
    ]
    snapshot[0]["kind"] = "mutated"
    assert bus.plugin_snapshot()[0]["kind"] == "board"


def test_retained_plugin_cap_evicts_oldest_kind_lru() -> None:
    bus = SessionEventBus()
    for index in range(32):
        bus.publish_plugin(
            "plug", f"k{index}", {"i": index}, session_id="s1", retained=True
        )
    # Refreshing k0 makes k1 the least recently used.
    bus.publish_plugin("plug", "k0", {"i": 0}, session_id="s1", retained=True)
    bus.publish_plugin("plug", "k32", {"i": 32}, session_id="s1", retained=True)

    kinds = [frame["kind"] for frame in bus.plugin_snapshot()]
    assert len(kinds) == 32
    assert "k1" not in kinds
    assert "k0" in kinds
    assert "k32" in kinds
    # A different (session, plugin) pair has its own cap budget.
    bus.publish_plugin("plug", "k0", {"i": 0}, session_id="s2", retained=True)
    assert len(bus.plugin_snapshot()) == 33


def test_retained_plugin_frames_survive_idle_and_clear_explicitly() -> None:
    bus = SessionEventBus()
    bus.publish("s1", "active")
    bus.publish_plugin("plug", "a", 1, session_id="s1", retained=True)
    bus.publish_plugin("plug", "b", 2, session_id="s2", retained=True)
    bus.publish_plugin("other", "c", 3, session_id="s1", retained=True)
    bus.publish_plugin("plug", "d", 4, retained=True)

    bus.publish("s1", "idle")
    remaining = {
        (f["session_id"], f["plugin_id"], f["kind"]) for f in bus.plugin_snapshot()
    }
    assert remaining == {
        ("s1", "plug", "a"),
        ("s2", "plug", "b"),
        ("s1", "other", "c"),
        (None, "plug", "d"),
    }

    bus.clear_retained(session_id="s1")
    remaining = {
        (f["session_id"], f["plugin_id"], f["kind"]) for f in bus.plugin_snapshot()
    }
    assert remaining == {("s2", "plug", "b"), (None, "plug", "d")}

    bus.clear_plugin_retained("plug")
    assert [(f["session_id"], f["kind"]) for f in bus.plugin_snapshot()] == []


def test_clear_retained_filters_by_session_and_plugin() -> None:
    bus = SessionEventBus()
    bus.publish_plugin("p1", "a", 1, session_id="s1", retained=True)
    bus.publish_plugin("p1", "b", 2, session_id="s2", retained=True)
    bus.publish_plugin("p2", "a", 3, session_id="s1", retained=True)

    bus.clear_retained(session_id="s1")
    assert [(f["plugin_id"], f["session_id"]) for f in bus.plugin_snapshot()] == [
        ("p1", "s2")
    ]
    bus.clear_retained()
    assert bus.plugin_snapshot() == []


@pytest.mark.asyncio
async def test_events_snapshot_includes_retained_plugins() -> None:
    from nova.server.routers import events as events_module

    bus = SessionEventBus()
    bus.publish_plugin("plug", "board", {"n": 1}, session_id="s1", retained=True)
    bus.publish_plugin("plug", "live-only", {"n": 2}, session_id="s1")

    class _Request:
        app = SimpleNamespace(
            state=SimpleNamespace(
                context=SimpleNamespace(
                    uvicorn_server=None,
                    background_task_manager=None,
                )
            )
        )

        async def is_disconnected(self) -> bool:
            return False

    response = await events_module.session_events(
        _Request(),
        bus,  # type: ignore[arg-type]
    )
    iterator = response.body_iterator
    try:
        first = await iterator.__anext__()
    finally:
        await iterator.aclose()

    payload = json.loads(first.removeprefix(b"data: ").strip())
    assert payload["type"] == "snapshot"
    assert payload["plugins"] == [
        {
            "type": "plugin",
            "plugin_id": "plug",
            "kind": "board",
            "session_id": "s1",
            "data": {"n": 1},
        }
    ]


# --- Manager collection ------------------------------------------------------


@pytest.mark.asyncio
async def test_manager_collects_routes_enabled_only(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "routeplug")
    _write_plugin(_plugin_env, "offplug", enabled=False)
    await plugin_manager.ensure_plugins_loaded()

    routes = plugin_manager.get_shared().routes()
    found = {(r["plugin"], r["method"], r["path"]) for r in routes}
    assert found == {
        ("routeplug", "GET", "/hello"),
        ("routeplug", "POST", "/plain"),
        ("routeplug", "GET", "/async"),
        ("routeplug", "GET", "/boom"),
    }
    assert all(callable(r["handler"]) for r in routes)


@pytest.mark.asyncio
async def test_manager_duplicate_route_drops_plugin_routes_only(
    _plugin_env: Path,
) -> None:
    dup_py = """\
def register(ctx):
    ctx.register_route("GET", "/dup", lambda request: {"n": 1})
    ctx.register_route("get", "/dup", lambda request: {"n": 2})
    ctx.register_route("GET", "/other", lambda request: {"n": 3})
"""
    _write_plugin(_plugin_env, "dupplug", plugin_py=dup_py)
    _write_plugin(_plugin_env, "routeplug")
    await plugin_manager.ensure_plugins_loaded()

    manager = plugin_manager.get_shared()
    found = {(r["plugin"], r["method"], r["path"]) for r in manager.routes()}
    assert not any(plugin == "dupplug" for plugin, _, _ in found)
    assert ("routeplug", "GET", "/hello") in found
    # The plugin itself stays loaded; only its routes were dropped.
    assert "dupplug" in manager.status()


# --- Proxy endpoint ----------------------------------------------------------


def _client() -> Any:
    from fastapi.testclient import TestClient

    from nova.server.app import create_app

    return TestClient(create_app(settings=get_settings()))


@pytest.mark.asyncio
async def test_proxy_dispatches_sync_async_and_noarg_handlers(
    _plugin_env: Path,
) -> None:
    _write_plugin(_plugin_env, "routeplug")
    await plugin_manager.ensure_plugins_loaded()
    client = _client()

    response = client.get("/api/plugins/routeplug/hello")
    assert response.status_code == 200
    assert response.json() == {"hello": "world", "method": "GET"}

    response = client.post("/api/plugins/routeplug/plain")
    assert response.status_code == 200
    assert response.json() == {"plain": True}

    response = client.get("/api/plugins/routeplug/async")
    assert response.status_code == 200
    assert response.json() == {"async": True, "method": "GET"}


@pytest.mark.asyncio
async def test_proxy_404s_and_500_hides_handler_error(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "routeplug")
    await plugin_manager.ensure_plugins_loaded()
    client = _client()

    response = client.get("/api/plugins/routeplug/nope")
    assert response.status_code == 404
    assert "detail" in response.json()

    response = client.get("/api/plugins/nosuchplug/hello")
    assert response.status_code == 404

    response = client.post("/api/plugins/routeplug/hello")  # wrong method
    assert response.status_code == 404

    response = client.get("/api/plugins/routeplug/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "plugin handler failed"}
    assert "secret-boom-detail" not in response.text
    assert "Traceback" not in response.text


@pytest.mark.asyncio
async def test_contributions_route_wins_over_proxy(_plugin_env: Path) -> None:
    _write_plugin(_plugin_env, "routeplug")
    # A plugin literally named "contributions" whose "/" route would answer
    # GET /api/plugins/contributions through the proxy if it matched first.
    _write_plugin(
        _plugin_env,
        "contributions",
        plugin_py=(
            "def register(ctx):\n"
            "    ctx.register_route('GET', '/', lambda request: {'from': 'proxy'})\n"
        ),
    )
    await plugin_manager.ensure_plugins_loaded()
    client = _client()

    response = client.get("/api/plugins/contributions")
    assert response.status_code == 200
    assert set(response.json()) == {"items"}


RETAIN_PY = """\
from nova.plugins import AgentSpec, PromptSection, ToolSpec, UiPanelSpec

def _tool(args):
    return "ok"

def register(ctx):
    ctx.register_agent(AgentSpec(
        key="retain-agent", name="Retain", identity_md="# R\\nbody\\n"
    ))
    ctx.register_prompt_section(PromptSection(markdown="retain section", order=5))
    ctx.register_tool(ToolSpec(name="retain_tool", description="t", func=_tool))
    ctx.register_ui_panel(UiPanelSpec(
        panel_id="retain-panel", slot="main", kind="board", props={"x": 1}
    ))
    ctx.register_route("GET", "/hello", lambda request: {"hello": "retained"})
"""

BROKEN_VARIANTS = [
    # module load failure (top-level raise)
    "raise RuntimeError('module boom')\n",
    # missing register
    "VALUE = 1\n",
    # register() raises
    "def register(ctx):\n    raise RuntimeError('register boom')\n",
]


@pytest.mark.asyncio
async def test_reload_failure_retains_previous_registrations(
    _plugin_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NOVA_PLUGIN_MEMORY_AGENTS", raising=False)
    target = _write_plugin(_plugin_env, "retainplug", plugin_py=RETAIN_PY)
    _write_plugin(
        _plugin_env,
        "newbad",
        plugin_py="def register(ctx):\n    raise RuntimeError('new boom')\n",
    )
    await plugin_manager.ensure_plugins_loaded()
    manager = plugin_manager.get_shared()

    def assert_retained() -> None:
        assert "retainplug" in manager.status()
        assert [a["key"] for a in manager.memory_agents()] == ["retain-agent"]
        assert "retain section" in manager.prompt_sections()
        assert [t.name for _, t in manager.plugin_tools()] == ["retain_tool"]
        assert [c["id"] for c in manager.contributions()] == ["retain-panel"]
        assert [
            (r["plugin"], r["path"]) for r in manager.routes()
        ] == [("retainplug", "/hello")]
        assert "retainplug" in manager.get_plugin_marker()
        # A brand-new failing plugin contributes nothing.
        assert "newbad" not in manager.status()
        assert not any(r["plugin"] == "newbad" for r in manager.routes())

    assert_retained()

    for broken in BROKEN_VARIANTS:
        (target / "plugin.py").write_text(broken, encoding="utf-8")
        await plugin_manager.reload_plugins()
        assert_retained()

    # User-disabled plugins drop immediately, retained or not.
    config = _plugin_env / "config.json"
    payload = json.loads(config.read_text(encoding="utf-8"))
    payload["disabled_plugins"] = ["retainplug"]
    config.write_text(json.dumps(payload), encoding="utf-8")
    get_settings.cache_clear()
    await plugin_manager.reload_plugins()
    assert "retainplug" not in manager.status()
    assert manager.memory_agents() == []
    assert manager.routes() == []
    assert manager.contributions() == []
    assert "retainplug" not in manager.get_plugin_marker().split("|")[0]


TYPE_ERROR_PY = """\
CALLS = {"n": 0}

def bad(request):
    CALLS["n"] += 1
    raise TypeError("internal type boom")

def register(ctx):
    ctx.register_route("GET", "/bad-type", bad)
    ctx.register_route(
        "GET", "/calls", lambda request: {"n": CALLS["n"]}
    )
"""


@pytest.mark.asyncio
async def test_proxy_handler_type_error_invoked_exactly_once(
    _plugin_env: Path,
) -> None:
    _write_plugin(_plugin_env, "typeplug", plugin_py=TYPE_ERROR_PY)
    await plugin_manager.ensure_plugins_loaded()
    client = _client()

    response = client.get("/api/plugins/typeplug/bad-type")
    assert response.status_code == 500
    assert response.json() == {"detail": "plugin handler failed"}
    assert "internal type boom" not in response.text

    response = client.get("/api/plugins/typeplug/calls")
    assert response.status_code == 200
    assert response.json() == {"n": 1}


PATHPARAM_PY = """\
def register(ctx):
    def done(request, session_id):
        return {
            "item_id": request.path_params.get("item_id"),
            "session_id": session_id,
            "state_session": getattr(request.state, "plugin_session_id", None),
            "x": request.query_params.get("x"),
        }

    async def done_async(request, session_id):
        return {
            "item_id": request.path_params.get("item_id"),
            "session_id": session_id,
            "body": await request.json(),
        }

    ctx.register_route("POST", "/items/{item_id}/done", done)
    ctx.register_route("POST", "/items/{item_id}/async-done", done_async)
    ctx.register_route(
        "GET", "/hello", lambda request: {"hello": "world"}
    )
"""


@pytest.mark.asyncio
async def test_proxy_path_params_and_session_id_dispatch(
    _plugin_env: Path,
) -> None:
    _write_plugin(_plugin_env, "pathplug", plugin_py=PATHPARAM_PY)
    await plugin_manager.ensure_plugins_loaded()
    client = _client()

    response = client.post("/api/plugins/pathplug/items/abc/done?session_id=s1&x=2")
    assert response.status_code == 200
    assert response.json() == {
        "item_id": "abc",
        "session_id": "s1",
        "state_session": "s1",
        "x": "2",
    }

    response = client.post(
        "/api/plugins/pathplug/items/xyz/async-done?session_id=s9",
        json={"note": "hi"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "item_id": "xyz",
        "session_id": "s9",
        "body": {"note": "hi"},
    }

    # Cross-plugin and escaping paths never reach another plugin's handler.
    assert (
        client.post("/api/plugins/otherplug/items/abc/done?session_id=s1").status_code
        == 404
    )
    assert client.get("/api/plugins/pathplug/%2e%2e/hello").status_code == 404


CONTRIBUTIONS_CHANGED_PY = """\
def register(ctx):
    ctx.register_ui_panel(
        "both", "side-panel", 10, "list", panel_id="p1",
        data={"route": "/items"},
    )
"""

CONTRIBUTIONS_CHANGED_PY_V2 = """\
def register(ctx):
    ctx.register_ui_panel(
        "both", "side-panel", 10, "list", panel_id="p1",
        data={"route": "/items"},
    )
    ctx.register_ui_panel(
        "both", "side-panel", 20, "list", panel_id="p2",
        data={"route": "/things"},
    )
"""


@pytest.mark.asyncio
async def test_contributions_changed_published_on_scan_change(
    _plugin_env: Path,
) -> None:
    from nova.server.service_ref import set_chat_service_provider

    bus = SessionEventBus()
    queue = bus.subscribe()
    set_chat_service_provider(lambda: SimpleNamespace(session_event_bus=bus))
    try:
        target = _write_plugin(
            _plugin_env, "changeplug", plugin_py=CONTRIBUTIONS_CHANGED_PY
        )
        await plugin_manager.ensure_plugins_loaded()

        def drain() -> list[dict[str, Any]]:
            frames: list[dict[str, Any]] = []
            while not queue.empty():
                frames.append(queue.get_nowait())
            return frames

        changed = [f for f in drain() if f.get("kind") == "contributions-changed"]
        assert changed == [
            {
                "type": "plugin",
                "plugin_id": "nova",
                "kind": "contributions-changed",
                "session_id": None,
                "data": {"count": 2},
            }
        ]

        await plugin_manager.reload_plugins()
        assert drain() == []

        (target / "plugin.py").write_text(CONTRIBUTIONS_CHANGED_PY_V2, encoding="utf-8")
        await plugin_manager.reload_plugins()
        changed = [f for f in drain() if f.get("kind") == "contributions-changed"]
        assert changed == [
            {
                "type": "plugin",
                "plugin_id": "nova",
                "kind": "contributions-changed",
                "session_id": None,
                "data": {"count": 4},
            }
        ]
    finally:
        set_chat_service_provider(None)


AC5_PY = """\
from nova.plugins import AgentSpec, UiPanelSpec

def register(ctx):
    ctx.register_agent(AgentSpec(
        key="ac5-agent", name="AC5", identity_md="# AC5\\nbody\\n"
    ))
    ctx.register_ui_panel(UiPanelSpec(
        panel_id="ac5-panel", slot="main", kind="board", props={"x": 1}
    ))
    ctx.register_route("GET", "/hello", lambda request: {"hello": "ac5"})
"""


@pytest.mark.asyncio
async def test_disable_enable_takes_effect_without_restart(
    _plugin_env: Path,
) -> None:
    """AC5: writing disabled_plugins against a running server drops the
    plugin's panels, routes and memory agents on the next request, and
    re-enabling restores them; contributions-changed fires both ways."""
    from nova.agent.catalog import get_agent_definition
    from nova.cli import plugins as plugins_cli
    from nova.server.service_ref import set_chat_service_provider

    bus = SessionEventBus()
    queue = bus.subscribe()
    set_chat_service_provider(lambda: SimpleNamespace(session_event_bus=bus))
    try:
        _write_plugin(_plugin_env, "ac5plug", plugin_py=AC5_PY)
        await plugin_manager.ensure_plugins_loaded()
        client = _client()
        # create_app rebinds the chat-service provider; point it back at
        # the test bus so rescan publishes resolve to it.
        set_chat_service_provider(lambda: SimpleNamespace(session_event_bus=bus))

        def drain_changed() -> list[dict[str, Any]]:
            frames: list[dict[str, Any]] = []
            while not queue.empty():
                frames.append(queue.get_nowait())
            return [f for f in frames if f.get("kind") == "contributions-changed"]

        assert [f["data"] for f in drain_changed()] == [{"count": 1}]
        assert get_agent_definition("ac5-agent") is not None

        response = client.get("/api/plugins/contributions")
        assert [i["id"] for i in response.json()["items"]] == ["ac5-panel"]
        assert client.get("/api/plugins/ac5plug/hello").status_code == 200
        assert drain_changed() == []

        # Disable exactly as the CLI does; no restart, no settings cache
        # clear -- the running server must notice on the next request.
        settings = get_settings()
        assert await plugins_cli.disable_plugin("ac5plug", settings) == 0

        response = client.get("/api/plugins/contributions")
        assert response.status_code == 200
        assert response.json() == {"items": []}
        assert client.get("/api/plugins/ac5plug/hello").status_code == 404
        assert get_agent_definition("ac5-agent") is None
        changed = drain_changed()
        assert len(changed) == 1
        assert changed[0]["data"] == {"count": 0}

        assert await plugins_cli.enable_plugin("ac5plug", settings) == 0

        response = client.get("/api/plugins/contributions")
        assert [i["id"] for i in response.json()["items"]] == ["ac5-panel"]
        assert client.get("/api/plugins/ac5plug/hello").status_code == 200
        assert get_agent_definition("ac5-agent") is not None
        changed = drain_changed()
        assert len(changed) == 1
        assert changed[0]["data"] == {"count": 1}
    finally:
        set_chat_service_provider(None)


@pytest.mark.asyncio
async def test_ctx_publish_plugin_bound_to_bus_at_seed(_plugin_env: Path) -> None:
    from nova.server.service_ref import set_chat_service_provider

    bus = SessionEventBus()
    set_chat_service_provider(lambda: SimpleNamespace(session_event_bus=bus))
    try:
        _write_plugin(_plugin_env, "pubplug", plugin_py=PUBLISH_PY)
        await plugin_manager.ensure_plugins_loaded()
        client = _client()

        response = client.get("/api/plugins/pubplug/ping")
        assert response.status_code == 200
        assert bus.plugin_snapshot() == [
            {
                "type": "plugin",
                "plugin_id": "pubplug",
                "kind": "ping",
                "session_id": "s1",
                "data": {"ok": True},
            }
        ]
    finally:
        set_chat_service_provider(None)
