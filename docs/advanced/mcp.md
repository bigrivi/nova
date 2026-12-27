# MCP Integration

Nova supports the Model Context Protocol (MCP), allowing it to connect to
external tools and services through MCP servers.

## Configuration

Servers are added in **Settings -> MCP**, where the connection can be tested
before it is saved. The test connects the config as typed, reports what the
server offers, and writes nothing; saving then applies it immediately.

The same servers can be edited by hand in `~/.nova/config.json`:

### Stdio Transport (subprocess)

```json
{
  "mcp_servers": {
    "drawio": {
      "command": "npx",
      "args": ["-y", "drawio-mcp-server"],
      "env": {
        "DRAWIO_WEBAPP_CACHE": "/path/to/cache"
      }
    }
  }
}
```

### HTTP Transport

```json
{
  "mcp_servers": {
    "my-server": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "Authorization": "Bearer token"
      },
      "timeout": 120
    }
  }
}
```

The HTTP transport is one JSON-RPC POST per request with a JSON body in reply.
It is not the SSE or streamable-HTTP transport, and does not negotiate a
session.

### Options

```json
{
  "mcp_prefix_tool_names": true,
  "mcp_non_prefixed_servers": ["my-server"]
}
```

* `mcp_prefix_tool_names` (default `true`) namespaces a server's tools as
  `mcp__<server>__<tool>`. See [Tool names](#tool-names) for what turning it off
  costs. A non-boolean value falls back to the default.
* `mcp_non_prefixed_servers` exempts named servers from the prefix while leaving
  them prefixed by default. A non-array value is ignored.

### Secrets

`env` values and `headers` are never returned by the API -- only the names are.
Re-entering a value replaces it; leaving it blank keeps the stored one; removing
the row deletes it.

A value that is exactly `{env:NAME}` is read from that environment variable when
the server connects; a value that is exactly `{file:path}` is read (UTF-8) from
that file. A relative `file` path resolves under `NOVA_HOME` (where
`config.json` lives); `~` and absolute paths work as well. A missing variable or
file resolves to an empty string. Because only whole values expand, the
`Bearer` prefix belongs inside the variable or file content:

```json
{
  "mcp_servers": {
    "my-server": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "Authorization": "{env:MY_SERVER_TOKEN}"
      }
    },
    "local-agent": {
      "command": "my-agent",
      "env": {
        "API_KEY": "{file:secrets/api_key.txt}"
      }
    }
  }
}
```

```bash
export MY_SERVER_TOKEN="Bearer abc123"
```

## Tool names

A server's tools are registered as `mcp__<server>__<tool>`, never under the bare
name the server chose. A server is free to call a tool `edit`, and that must not
displace Nova's own `edit`. The double underscore makes the server/tool boundary
unambiguous when either part contains underscores, and the `mcp__` prefix is a
shape models recognise as MCP-sourced.

Names are sanitised to `[A-Za-z0-9_-]`, and capped at 64 characters because
providers reject a longer tool name. An overflowing name keeps a readable prefix
plus a 12-character hash of the whole, so two long names sharing a prefix stay
distinct.

Because the name is namespaced, `permissions.json` rules can address one server
without naming its tools:

```json
{
  "deny": ["mcp__github__*"],
  "ask": ["mcp__github__create_pull_request"]
}
```

Withdrawing the prefix keeps the sanitising, the length budget and the collision
handling -- only the namespace is withheld. A server's tool is still never handed
a built-in's name.

## Connection status

The settings list shows a dot per server: green when connected, red when not. A
server that cannot be reached is shown with the reason rather than simply
vanishing, because a server with no tools has no other symptom -- the only thing
the user can report is a tool that used to work and does not.

Reloading after a config change re-tests every server, so starting a server that
was down and touching any MCP setting brings it back.

## Scopes {#scopes}

A server can be declared in three files that share one shape,
`{"mcp_servers": {name: config}}`:

| Scope    | File                                                        | Notes                                   |
|----------|-------------------------------------------------------------|-----------------------------------------|
| `user`   | `mcp_servers` in `~/.nova/config.json` (`$NOVA_HOME`)       | The personal default.                   |
| `project`| `<workspace>/.mcp.json`                                     | Checked into the repository, team-shared. |
| `local`  | `<nova-home>/projects/<slug>/mcp.json`                      | Personal to this machine and workspace; never committed. |

Precedence, lowest first: plugin, `user`, `project`, `local`. A name declared
in a higher layer replaces the whole config below it -- the layers never merge
field by field. The settings list and the TUI `/mcp` screen show each server's
winning `scope`; a `project` server behind an untrusted layer shows as
`(not loaded)`.

The project layer is the one file a cloned repository can plant, so it is gated
twice:

* It only loads when `~/.nova/config.json` carries
  `"mcp_trust_project_servers": true` (default `false`). Untrusted project
  servers are listed but never connect.
* Its `env` and `headers` values -- and an OAuth `client_secret`, when present
  -- must be whole-value `{env:NAME}` or `{file:path}` references. A literal
  value would publish a credential to everyone who clones the repository, so a
  server that breaks the rule is skipped with a warning. Put literal secrets in
  the `local` layer instead.

One malformed layer file never stops Nova starting: it is ignored with a
warning, and the remaining layers still apply.

## OAuth for remote servers {#oauth}

OAuth applies to `http` servers only. Nova discovers the authorization server
from the endpoint's `WWW-Authenticate` challenge (RFC 9728 protected-resource
metadata), falling back to the issuer's RFC 8414 well-known document -- the MCP
spec's OAuth 2.1, not OpenID Connect discovery.

```json
{
  "mcp_servers": {
    "github": {
      "url": "https://mcp.example.com/mcp",
      "oauth": {
        "client_id": "...",
        "client_secret": "{env:GITHUB_MCP_CLIENT_SECRET}",
        "authorization_endpoint": "https://issuer.example/authorize",
        "token_endpoint": "https://issuer.example/token",
        "scopes": ["read", "write"]
      }
    }
  }
}
```

The `oauth` block is a fallback for issuers discovery cannot reach: when
`authorization_endpoint` and `token_endpoint` are set they are used as given,
and `client_id`/`client_secret`/`scopes` override what discovery found.
Secrets follow the same rules as everywhere else -- in the project layer the
`client_secret` must be a whole-value reference.

Starting authorization (the **Connect** button in Settings -> MCP, or `a` on a
server's detail in the TUI `/mcp` screen) calls
`POST /api/config/mcp/auth/start` with `{"name": ...}`; the answer carries an
`authorization_url` and `expires_in` (600 seconds). The client opens that URL
in a browser, the issuer redirects back to
`GET /api/config/mcp/auth/callback?code=...&state=...`, and Nova exchanges the
code, stores the token, and reconnects. The pending attempt lives only in
memory for those ten minutes: a restart loses it, which costs one more click on
Connect, never a token. A stray or replayed redirect cannot mint one -- only
the randomly generated `state` of an attempt this process started is accepted.

Tokens live in `~/.nova/mcp-tokens.json` (`$NOVA_HOME/mcp-tokens.json`, written
`0600`), separate from server config so a rotating refresh token never rewrites
`config.json`. `GET /api/config/mcp/auth/status` reports each configured
server's state -- `none`, `valid`, or `expired` -- with its expiry instant, and
never a token value. **Clear** (`POST /api/config/mcp/auth/clear`) forgets one
server's token and reconnects without it; clearing a server with no token is a
no-op that still answers `state: "none"`.

## How It Works

1. MCP servers are started in parallel, each with a 10-second timeout for its
   handshake
2. Every tool is registered under a namespaced name, so no server can collide
   with a built-in or with another server
3. A toolset is rebuilt for every message, so a change made in the settings takes
   effect on the next message in any session -- a reply already in progress keeps
   the tools it started with
4. A configured `allow`, `ask` or `deny` rule is honoured as written; Nova does
   not synthesise an approval prompt for an MCP tool (see the security model)
5. A server that fails to connect is reported with its reason and does not block
   the others

## Protocol

Nova uses MCP protocol version `2025-03-26`. The following operations are
supported:

- `initialize` -- server handshake
- `list_tools` -- discover tool schemas
- `call_tool` -- invoke a tool with arguments
