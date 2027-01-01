from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from novakit.llm import ToolResult
from novakit.tools.registry import ToolRegistry

from nova.audit import record_audit
from nova.mcp.client import McpClient
from nova.mcp.headers import McpHeaderError, get_header_provider
from nova.mcp.naming import allocate
from nova.mcp.transport import (
    McpError,
    create_transport_async,
    create_transport_for_call,
)
from nova.settings import get_settings

log = logging.getLogger(__name__)


def _effective_server_configs() -> dict[str, dict]:
    """Every layer merged by precedence: plugin < user < project < local.

    Plugin servers stay at the bottom, so ``settings.mcp_servers`` keeps
    winning over them exactly as it did before scopes existed; project and
    local layers stack on top. The project layer only participates when the
    user opted in via ``mcp_trust_project_servers`` -- an untrusted project's
    servers are listed as inactive elsewhere, never connected here.
    """
    from nova.mcp.scopes import (
        load_scope_servers,
        local_mcp_path,
        merge_scoped_servers,
        project_mcp_path,
    )
    from nova.plugins.manager import PluginManager

    settings = get_settings()
    try:
        plugin_servers = PluginManager.get_shared().plugin_mcp_servers()
    except Exception as exc:
        log.warning("plugin MCP servers unavailable: %s", exc)
        plugin_servers = {}
    # getattr rather than attribute access: settings doubles in tests predate
    # the trust flag, and a missing flag must read as "not trusted" (the
    # fail-closed default), never as a crash on the connect path.
    home = getattr(settings, "home", None)
    workspace = getattr(settings, "workspace_dir", None)
    project_servers: dict[str, dict] = {}
    if (
        getattr(settings, "mcp_trust_project_servers", False) is True
        and workspace is not None
    ):
        project_servers = load_scope_servers(
            project_mcp_path(workspace), scope="project"
        )
    local_servers: dict[str, dict] = {}
    if home is not None and workspace is not None:
        local_servers = load_scope_servers(
            local_mcp_path(home, workspace), scope="local"
        )
    merged = merge_scoped_servers(
        dict(settings.mcp_servers),
        project_servers,
        local_servers,
        plugin=plugin_servers or {},
    )
    return {name: config for name, (config, _scope) in merged.items()}


def effective_server_configs() -> dict[str, dict]:
    """Return every effective MCP server config, merged by precedence.

    Delegates to :func:`_effective_server_configs`; callers that only need the
    merged result should use this public name.

    Returns:
        Mapping of server name to its effective config dict.
    """
    return _effective_server_configs()


def effective_mcp_codemode(
    server_config: Mapping[str, Any] | None, code_mode_enabled: bool
) -> bool:
    """Whether one MCP server's tools ride Code Mode instead of direct calls.

    The master switch wins: with Code Mode off everything stays direct, even a
    server that opts in. With it on, a server rides along by default and only
    an explicit ``codemode: false`` stays direct; any other value (missing,
    ``true``, or garbage) follows the default.
    """
    if not code_mode_enabled:
        return False
    if not isinstance(server_config, Mapping):
        return True
    return server_config.get("codemode", True) is not False


def _register_mcp_tool(
    registry: ToolRegistry,
    *,
    name: str,
    description: str,
    func: Callable[..., Awaitable[ToolResult]],
    params_schema: dict,
    codemode: bool,
) -> None:
    """Register one MCP tool, carrying its Code Mode flag.

    A remote call must not hang unbounded: the executor's timeout bounds
    each invocation even if the server never answers.
    """
    registry.register_direct(
        name=name,
        description=description,
        func=func,
        params_schema=params_schema,
        from_mcp=True,
        codemode=codemode,
        timeout=180.0,
    )


_CALL_CLIENT_TTL_SECONDS = 600.0
_CALL_CLIENT_MAX_ENTRIES = 64

_call_clients: dict[str, tuple[McpClient, float]] = {}
_call_client_locks: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}


def _call_client_lock() -> asyncio.Lock:
    """The per-call client cache lock for the running loop."""
    loop = asyncio.get_running_loop()
    lock = _call_client_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _call_client_locks[loop] = lock
    return lock


def _call_client_key(server_name: str, extra_headers: Mapping[str, str]) -> str:
    """Hash cache key for *extra_headers*; raw values never become keys."""
    digest = hashlib.sha256()
    digest.update(server_name.encode())
    for key, value in sorted(extra_headers.items()):
        digest.update(b"\0")
        digest.update(key.encode())
        digest.update(b"\0")
        digest.update(value.encode())
    return digest.hexdigest()


async def _close_client_best_effort(client: McpClient) -> None:
    """Close *client*, logging rather than raising on failure."""
    try:
        await client.close()
    except Exception:
        log.warning(
            "error closing MCP call client '%s'",
            getattr(client, "name", "unknown"),
            exc_info=True,
        )


async def _close_call_clients() -> None:
    """Close and forget every cached per-call client, best-effort."""
    async with _call_client_lock():
        clients = [client for client, _ in _call_clients.values()]
        _call_clients.clear()
    for client in clients:
        await _close_client_best_effort(client)


async def _get_call_client(
    server_name: str, config: dict, extra_headers: Mapping[str, str]
) -> McpClient:
    """Return a live client carrying *extra_headers*, creating it if needed.

    Clients are cached by a hash of the server name and the sorted extra
    headers, reused for up to ``_CALL_CLIENT_TTL_SECONDS``, and bounded to
    ``_CALL_CLIENT_MAX_ENTRIES`` with the oldest evicted (and closed).

    Args:
        server_name: The MCP server to connect to.
        config: That server's config dict.
        extra_headers: Per-call headers identifying the cached client.

    Returns:
        An initialized client whose transport carries the merged headers.

    Raises:
        Exception: Whatever connecting or initializing raised; the transport
            is closed first.
    """
    key = _call_client_key(server_name, extra_headers)
    async with _call_client_lock():
        entry = _call_clients.get(key)
        if entry is not None:
            client, created_at = entry
            if time.monotonic() - created_at <= _CALL_CLIENT_TTL_SECONDS:
                # Reinsert so eviction sees it as most recently used.
                del _call_clients[key]
                _call_clients[key] = entry
                return client
            del _call_clients[key]
            await _close_client_best_effort(client)
        transport = None
        try:
            transport = await create_transport_for_call(
                config, server_name, extra_headers
            )
            await transport.connect()
            client = McpClient(server_name, transport)
            await client.initialize()
        except Exception:
            if transport is not None:
                try:
                    await transport.close()
                except Exception:
                    log.warning(
                        "error closing MCP transport for '%s'",
                        server_name,
                        exc_info=True,
                    )
            raise
        _call_clients[key] = (client, time.monotonic())
        while len(_call_clients) > _CALL_CLIENT_MAX_ENTRIES:
            oldest_key = next(iter(_call_clients))
            if oldest_key == key:
                break
            evicted, _ = _call_clients.pop(oldest_key)
            await _close_client_best_effort(evicted)
        return client


async def init_mcp_servers(
    server_configs: dict[str, dict], registry: ToolRegistry
) -> list[McpClient]:
    clients: list[McpClient] = []
    code_mode_enabled = get_settings().code_mode.enabled
    for server_name, config in server_configs.items():
        try:
            transport = await create_transport_async(config, server_name)
            await transport.connect()
            client = McpClient(server_name, transport)
            await client.initialize()
            tools = await client.list_tools()
            for tool_def in tools:
                name = tool_def.get("name", "unknown")
                desc = tool_def.get("description", "")
                schema = tool_def.get("inputSchema", {})
                tool_func = _build_wrapper(
                    name, client, server_name=server_name, config=config
                )
                if name in registry.tools:
                    log.warning("MCP tool '%s' overrides existing tool", name)
                _register_mcp_tool(
                    registry,
                    name=name,
                    description=desc,
                    func=tool_func,
                    params_schema=schema,
                    codemode=effective_mcp_codemode(config, code_mode_enabled),
                )
            clients.append(client)
            log.info("Registered %d MCP tool(s) from '%s'", len(tools), server_name)
        except Exception:
            log.exception("Failed to connect MCP server '%s'", server_name)
    return clients


def _build_wrapper(
    tool_name: str,
    client: McpClient,
    *,
    server_name: str = "",
    config: Mapping[str, Any] | None = None,
) -> Callable[..., Awaitable[ToolResult]]:
    """Build the tool callable bridging one MCP tool to a ToolResult.

    When *config* is an HTTP (``url``) server config and a header provider
    is installed, each call first asks the provider for extra headers; a
    non-empty result routes the call through a cached per-call client (see
    :func:`_get_call_client`). Every call emits a generic ``mcp.tool_call``
    audit event carrying only the tool, server, outcome and duration.
    """

    async def wrapper(**kwargs: object) -> ToolResult:
        started = time.monotonic()
        raw_name = server_name or getattr(client, "name", "") or ""
        resource = raw_name if isinstance(raw_name, str) else str(raw_name)

        def audit(outcome: str) -> None:
            try:
                record_audit(
                    "mcp.tool_call",
                    action=tool_name,
                    resource=resource,
                    outcome=outcome,
                    metadata={"duration_ms": int((time.monotonic() - started) * 1000)},
                )
            except Exception:
                log.warning("mcp.tool_call audit failed", exc_info=True)

        target_client = client
        if isinstance(config, dict) and "url" in config:
            provider = get_header_provider()
            if provider is not None:
                try:
                    extra = await provider.headers_for(resource, config)
                except McpHeaderError as exc:
                    audit("denied")
                    return ToolResult(success=False, content=str(exc))
                except Exception as exc:
                    log.warning(
                        "MCP header provider failed for '%s': %s",
                        resource,
                        exc,
                        exc_info=True,
                    )
                    audit("failed")
                    return ToolResult(success=False, content=f"MCP error: {exc}")
                if extra:
                    try:
                        target_client = await _get_call_client(resource, config, extra)
                    except Exception as exc:
                        log.warning(
                            "MCP per-call client failed for '%s': %s",
                            resource,
                            exc,
                            exc_info=True,
                        )
                        audit("failed")
                        return ToolResult(success=False, content=f"MCP error: {exc}")
        try:
            result_text = await target_client.call_tool(tool_name, arguments=kwargs)
        except McpError as e:
            audit("failed")
            return ToolResult(success=False, content=str(e))
        except Exception as e:
            audit("failed")
            return ToolResult(success=False, content=f"MCP error: {e}")
        audit("succeeded")
        return ToolResult(success=True, content=result_text)

    wrapper.__qualname__ = f"McpClient.{client.name}.{tool_name}"
    return wrapper


async def shutdown_clients(clients: list[McpClient]) -> None:
    for client in clients:
        try:
            await client.close()
        except Exception:
            name = getattr(client, "name", "unknown")
            log.exception("Error shutting down MCP client '%s'", name)


_PER_SERVER_TIMEOUT = 10


@dataclass
class LoadedTool:
    """One server's tools, as the agent can actually reach them.

    ``advertised`` is what the server listed; ``loaded`` is what Nova will
    register. When the two disagree the connection test and the agent are
    describing different sets, and only one of them is what the user gets.
    """

    server: str
    advertised: int
    loaded: int
    #: ``(server's own name, name the model sees)`` for each loadable tool, in
    #: the order they were allocated. Registration reads this rather than
    #: recomputing either side, so the two cannot drift apart.
    tools: list[tuple[str, str]] = field(default_factory=list)
    #: Tools the server listed that cannot be registered, with the reason.
    skipped: list[dict[str, str]] = field(default_factory=list)
    #: Set when the server could not be connected at all. Then ``advertised`` and
    #: ``loaded`` are both zero because nothing was learned about it, and this is
    #: the only thing worth showing the user.
    error: str = ""

    @property
    def names(self) -> list[str]:
        """The provider-visible names, which is what a user reads."""
        return [registered for _, registered in self.tools]


class MCPManager:
    """Global singleton managing MCP server connections across all agents."""

    _instance: MCPManager | None = None

    def __init__(self, server_configs: dict[str, dict] | None = None) -> None:
        self._mcp_clients: list[McpClient] = []
        self._initialized = False
        self._lock = asyncio.Lock()
        self._plan: dict[str, LoadedTool] = {}
        self._failures: dict[str, str] = {}
        self._configured_server_configs = server_configs

    def _server_configs(self) -> dict[str, dict]:
        """Return explicit session configs or the merged settings configs."""
        if self._configured_server_configs is not None:
            return dict(self._configured_server_configs)
        return _effective_server_configs()

    @classmethod
    def get_shared(cls) -> MCPManager:
        if cls._instance is None:
            cls._instance = MCPManager()
        return cls._instance

    async def ensure_initialized(self) -> None:
        """Connect MCP servers once globally. Idempotent. Parallel with per-server timeout."""
        if self._initialized:
            return
        async with self._lock:
            if self._initialized:
                return
            server_configs = self._server_configs()
            if not server_configs:
                self._initialized = True
                return

            async def _init_one(
                server_name: str,
                config: dict,
            ) -> tuple[McpClient | None, str]:
                """Connect one server, or say why it could not be connected.

                The reason is returned rather than only logged because a server
                that fails to connect is indistinguishable from one that was
                never configured: its tools are simply absent, and the user's
                only symptom is a tool that has stopped working.
                """
                try:
                    transport = await create_transport_async(config, server_name)
                    await asyncio.wait_for(
                        transport.connect(), timeout=_PER_SERVER_TIMEOUT
                    )
                    client = McpClient(server_name, transport)
                    await asyncio.wait_for(
                        client.initialize(), timeout=_PER_SERVER_TIMEOUT
                    )
                    tools = await asyncio.wait_for(
                        client.list_tools(), timeout=_PER_SERVER_TIMEOUT
                    )
                    log.info(
                        "Discovered %d MCP tool(s) from '%s'",
                        len(tools),
                        server_name,
                    )
                    return client, ""
                except TimeoutError:
                    message = f"timed out after {_PER_SERVER_TIMEOUT}s"
                    log.warning("MCP server '%s' %s", server_name, message)
                    return None, message
                except FileNotFoundError:
                    # The raw errno ("No such file or directory") hides which
                    # file, so the command is named instead -- the same wording
                    # the connection test uses, so one failure reads the same
                    # whether it was caught at startup or on demand.
                    command = config.get("command") or "the command"
                    message = f"command not found: {command}"
                    log.warning("MCP server '%s': %s", server_name, message)
                    return None, message
                except ValueError as exc:
                    # create_transport rejects a config with neither a command nor
                    # a URL, which is a mistake in the config, not a network fault.
                    message = str(exc)
                    log.warning("MCP server '%s': %s", server_name, message)
                    return None, message
                except Exception as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    log.exception("Failed to connect MCP server '%s'", server_name)
                    return None, message

            names = list(server_configs)
            results = await asyncio.gather(
                *[_init_one(name, cfg) for name, cfg in server_configs.items()]
            )
            # Paired by position rather than by filtering: a failed server has no
            # client, and dropping it here is what used to make it vanish without
            # a trace.
            self._mcp_clients = [client for client, _ in results if client is not None]
            self._failures = {
                name: reason
                for name, (_, reason) in zip(names, results, strict=True)
                if reason
            }
            self._initialized = True
            # Planned here rather than at registration so the settings page can
            # answer "what will my agent get" before anyone has run an agent. The
            # plan does not depend on the agent: namespacing means no built-in can
            # collide, so what is loadable is knowable the moment the servers are.
            self._plan = self._build_plan()

    def _build_plan(self) -> dict[str, LoadedTool]:
        """Decide each tool's registered name now, per server, and record the outcome.

        Everything the report says is settled here: a server that lists one tool
        twice loses the second copy, and that is a fact about the server that a
        user can act on -- unlike a collision with Nova's own tools, which the
        namespace prevents rather than resolves.
        """
        taken: set[str] = set()
        report: dict[str, LoadedTool] = {}
        # A server that failed to connect gets an entry too. It carries the reason
        # and nothing else, so the settings list can say "this one is broken"
        # instead of leaving the user to wonder why its tools vanished.
        for name, reason in self._failures.items():
            report[name] = LoadedTool(server=name, advertised=0, loaded=0, error=reason)
        settings = get_settings()
        # One server's exemption is applied per server, not globally: the prefix
        # exists to stop a server taking a built-in's name, and a user who turns
        # it off for one well-named server does not mean it for every other.
        unprefixed = (
            set()
            if settings.mcp_prefix_tool_names
            else {client.name for client in self._mcp_clients}
        ) | set(settings.mcp_non_prefixed_servers)
        for client in self._mcp_clients:
            entry = LoadedTool(
                server=client.name, advertised=len(client._tools), loaded=0
            )
            seen: dict[str, dict] = {}
            for tool_def in client._tools:
                raw = str(tool_def.get("name") or "").strip()
                if not raw:
                    entry.skipped.append(
                        {"tool": raw, "reason": "the server listed it with no name"}
                    )
                    continue
                if raw in seen:
                    entry.skipped.append(
                        {
                            "tool": raw,
                            "reason": "the server listed this tool more than once",
                        }
                    )
                    continue
                seen[raw] = tool_def
            allocated = allocate(
                [(client.name, raw) for raw in seen],
                reserved=taken,
                unprefixed=unprefixed,
            )
            for raw in seen:
                name = allocated[(client.name, raw)]
                taken.add(name)
                entry.loaded += 1
                entry.tools.append((raw, name))
            report[client.name] = entry
        return report

    def register_tools(
        self,
        registry: ToolRegistry,
        *,
        skip_servers: frozenset[str] = frozenset(),
    ) -> None:
        """Register this agent's MCP tools into *registry*, namespaced.

        A server's tool is registered as ``mcp__<server>__<tool>``, never under
        the bare name it chose, so it cannot displace a built-in and two servers
        cannot collide. The wrapper still calls the tool by its original name --
        the namespace is for the model's benefit, not the protocol's. Each tool
        carries its server's Code Mode flag, so the guest catalog knows which
        ones ride ``code_mode`` and which stay direct.
        """
        if not self._initialized:
            return
        settings = get_settings()
        code_mode_enabled = settings.code_mode.enabled
        server_configs = self._server_configs()
        for client in self._mcp_clients:
            if client.name in skip_servers:
                continue
            entry = self._plan.get(client.name)
            if entry is None:
                continue
            raw_config = server_configs.get(client.name)
            config: Mapping[str, Any] | None = (
                raw_config if isinstance(raw_config, dict) else None
            )
            codemode = effective_mcp_codemode(config, code_mode_enabled)
            defs = {str(d.get("name") or "").strip(): d for d in client._tools}
            for raw, registry_name in entry.tools:
                _register_mcp_tool(
                    registry,
                    name=registry_name,
                    description=str(defs[raw].get("description") or ""),
                    # The wrapper calls the tool by the name the *server* knows
                    # it as; the namespace only exists for the model.
                    func=_build_wrapper(
                        raw, client, server_name=client.name, config=config
                    ),
                    params_schema=defs[raw].get("inputSchema", {}),
                    codemode=codemode,
                )

    def load_report(self) -> list[LoadedTool]:
        """What each connected server offered against what Nova will load.

        Populated when the servers connect, not when an agent registers them, so
        the settings page can answer the question before anyone has run an agent.
        """
        return [entry for entry in self._plan.values()]

    async def reload(self) -> None:
        """Reconnect from the current settings, replacing whatever was connected.

        Called after the config changes, so a server added in the settings UI is
        reachable without restarting Nova. The old clients are closed rather than
        kept: their subprocesses would leak, and a tool call still in flight when
        this runs fails visibly against the closed transport instead of quietly
        answering from a server the user has since edited.

        Servers are re-read from ``get_settings()``, so the caller must have
        reloaded the config first -- the loader is cached and would otherwise
        hand back the settings this call exists to replace.
        """
        async with self._lock:
            await _close_call_clients()
            await shutdown_clients(self._mcp_clients)
            self._mcp_clients = []
            # Dropped rather than left: it described tools on clients that are
            # about to be replaced.
            self._plan = {}
            # Kept: a server that failed will be tried again, and the failure is
            # recomputed below. Clearing it would briefly claim nothing failed.
            self._initialized = False
        # Reconnected outside the lock, because `ensure_initialized` takes the
        # same one and `asyncio.Lock` is not reentrant -- doing it inside would
        # deadlock on the first reload rather than fail loudly.
        await self.ensure_initialized()

    async def shutdown(self) -> None:
        """Shut down all MCP client connections."""
        await _close_call_clients()
        if not self._initialized:
            return
        await shutdown_clients(self._mcp_clients)
        self._mcp_clients = []
        self._initialized = False
        # The plan described tools on clients that are about to be dropped, so
        # keeping it would describe a past rather than the present.
        self._plan = {}
        self._failures = {}
