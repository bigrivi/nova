# Settings

Runtime paths, environment variables, and the `config.json` shape. All facts below are read directly from `nova/settings/` and `nova/server/app.py`.

## Nova Home and Derived Paths

The home directory defaults to `~/.nova/`. Override it with the `NOVA_HOME` environment variable. Every other path is derived from the home:

| Path | Location | Purpose |
|------|----------|---------|
| Home | `~/.nova/` (or `$NOVA_HOME`) | Root for all Nova state |
| Config | `~/.nova/config.json` | Provider, MCP, and compaction configuration |
| Database | `~/.nova/nova.db` | SQLite database for sessions, messages, and memories |
| Credentials | `~/.nova/credentials.json` | Provider API keys, kept out of `config.json` (mode `0600`) |
| Logs | `~/.nova/logs/nova.log` | File log (see below) |
| Skills | `~/.nova/skills/` | Global skill catalog (`<name>/SKILL.md`) |
| Workspace | `~/.nova/workspace/` | Default workspace when no session or agent workspace is set |
| Agent dir | `~/.nova/agents/<key>/` | Per-agent directory, holds `IDENTITY.md` and friends |
| Tool output | `~/.nova/sessions/<id>/tool-output/` | Full text of trimmed tool results (Layer 1 compaction) |

On startup, `Settings.ensure_directories()` creates `home`, `workspace`, `logs`, `skills`, and the parent of the database if they do not exist. If `~/.nova/config.json` is missing, it is created with a minimal payload:

```json
{
  "providers": {},
  "server": {
    "host": "127.0.0.1",
    "port": 51789,
    "log_level": "INFO"
  }
}
```

Invalid JSON or a non-object top-level value raises a `ValueError` with the config path in the message. Files written by Nova are chmodded to `0600`, since the config holds provider API keys and the LAN auth password.

## Logging

Logging is file-only by default. `nova/logging_setup.py:configure_logging` attaches a `TimedRotatingFileHandler`:

* File: `~/.nova/logs/nova.log` (or `$NOVA_HOME/logs/nova.log`).
* Rotation: daily at midnight (`when="midnight"`, `interval=1`).
* Retention: 30 days (`backupCount=30`), older files are removed.
* Encoding: `utf-8`.
* Format: `%(asctime)s - %(levelname)s - %(name)s - %(message)s`.
* Level: from the `server.log_level` key in `config.json`, default `INFO` (case-insensitive, uppercased before use).

No console handler is added. If you need stdout logs, configure them separately.

## Environment Variables

Only two variables are read from the environment. Everything else lives in `~/.nova/config.json` (see `server` below) and environment overrides are not supported.

| Variable | Default | Where it is read | What it does |
|----------|---------|-------------------|--------------|
| `NOVA_HOME` | `~/.nova` | `nova/settings/settings.py:Settings.load_config` | Overrides the home directory. Also checked by the TUI backend for its log path and for reading the server port. |
| `NOVA_FRONTEND_DIST` | _(empty)_ | `nova/settings/settings.py:Settings.load_config` and `nova/desktop/entry.py` | When set to an existing directory, FastAPI serves it at `GET /` via `app.frontend()` (with an `index.html` fallback for client-side routing). When empty or missing, `GET /` returns the JSON stub. `nova web` builds `frontend/dist` when needed and points this variable at it. |
| `NOVA_OLLAMA_BASE_URL` | `http://localhost:11434` | `nova/settings/storage.py:_resolve_ollama_base_url` | Preferred override for the Ollama base URL. Falls back to `OLLAMA_BASE_URL` if not set. |
| `OLLAMA_BASE_URL` | _(fallback)_ | `nova/settings/storage.py:_resolve_ollama_base_url` | Fallback for Ollama base URL when `NOVA_OLLAMA_BASE_URL` is empty. |
| `NOVA_OPENAI_BASE_URL` | `https://api.openai.com/v1` | `nova/settings/storage.py:_resolve_openai_base_url` | Preferred override for the OpenAI-compatible base URL. |
| `OPENAI_BASE_URL` | _(fallback)_ | `nova/settings/storage.py:_resolve_openai_base_url` | Fallback when `NOVA_OPENAI_BASE_URL` is empty. |
| `NOVA_PROJECT_ROOT` | _(derived)_ | `tui/src/backend.ts` | Where the TUI looks for the repo. If set, it is resolved and used as `cwd` when spawning `python -m nova serve`. If not set, the TUI resolves `../..` from `tui/src/`. `build.py` also sets it when packaging the desktop app. |
| `NOVA_PYTHON` | `python3` | `tui/src/backend.ts:pickPython()` | Python interpreter the TUI spawns. When set, that exact string is used. When not set, the TUI probes `.venv/bin/python3` under the project root, then falls back to `python3` on `PATH`. |
| `NOVA_WORKSPACE_DIR` | launch directory | TUI launcher and `tui/src/stream/chat-stream.ts` | Directory sent as the default `workspace_dir` for TUI chat requests. `nova tui` and `./nova-tui` set it from the directory where they were launched. |

### A subtle point about API keys

`nova/settings/` defines a helper `_resolve_openai_api_key()` that reads `NOVA_OPENAI_API_KEY` and `OPENAI_API_KEY`:

```python
def _resolve_openai_api_key() -> str:
    return (
        os.getenv("NOVA_OPENAI_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()
```

That helper is not wired into provider dispatch. API keys are not taken from the environment at request time. The actual credential path is `providers.<alias>.options.api_key` inside `~/.nova/config.json`, read by `Settings.get_provider_api_key()` and `get_provider_option()`. If you set `NOVA_OPENAI_API_KEY` or `OPENAI_API_KEY` in your shell, it will have no effect on model auth. Put the key in the config file instead, for example:

```json
{
  "providers": {
    "openai": {
      "type": "openai-compatible",
      "options": {
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-..."
      },
      "models": {
        "my-model": { "name": "my-model", "tools": true }
      }
    }
  }
}
```

The same applies to the `NOVA_OLLAMA_BASE_URL` / `NOVA_OPENAI_BASE_URL` helpers. The base URLs that actually reach the provider are the ones in `config.json`. The env-var helpers exist in the codebase but are not called from `Settings.load_config`, so setting them alone does not change provider behaviour. Prefer the config file values.

## Network Exposure and Authentication

The `server` block in `~/.nova/config.json` controls the bind address and LAN auth. It defaults to loopback with no credentials, so nothing is reachable from the network by default. To expose Nova on a LAN, set `host` to `0.0.0.0` together with both `auth_user` and `auth_password`:

```json
{
  "server": {
    "host": "0.0.0.0",
    "port": 51789,
    "auth_user": "alice",
    "auth_password": "s3cret"
  }
}
```

> Startup refuses to listen on any address other than `127.0.0.1`, `localhost` or `::1` unless both credentials are set. The process exits with status 2 and names the missing settings, so a wildcard bind is never silently exposed.

Remote browsing is limited to `server.fs_roots`, a list of directories the file picker may open for remote clients. It defaults to your home directory. Local clients are not limited.

```json
"server": { "fs_roots": ["~/projects", "/srv/shared"] }
```

Auth is active only when both credentials are non-empty. `auth_user` is stripped of surrounding whitespace; `auth_password` is used verbatim, so leading/trailing spaces are significant. If only one of the two is set, `nova/server/auth.py:get_configured_credentials` returns `None`, auth stays disabled, and startup logs a warning. Enforcement lives in `nova/server/auth.py:BasicAuthMiddleware`, registered by `nova/server/app.py:create_app` via `app.add_middleware(BasicAuthMiddleware)`. The middleware reads credentials from the loaded settings on each request. A hand edit of the file needs a restart to take effect (a `/api/config/*` write also reloads settings via `refresh_settings()`). Credentials are never returned by any API.

What requires auth, and what does not:

| Path | Auth required | Reason |
|------|---------------|--------|
| `/api/*` | Yes, for non-loopback clients | Protects sessions, chat, tools, and config |
| Static frontend assets | No | The login dialog must load before the user authenticates |
| `GET /` | No | Same reason as static assets |
| `GET /health` | No | Liveness probe stays public |

Loopback clients are exempt from auth. A request counts as local only when all three hold: the TCP peer is `127.0.0.1`, `::1` or `::ffff:127.0.0.1`; no `Forwarded` or `X-Real-IP` header is present; and the `Host` header names this machine (`127.0.0.1`, `localhost` or `[::1]`, with or without a port). This covers `nova desktop`, the local web UI (`nova web`, `nova serve`), and the TUI (`nova tui`, which talks to a backend on `127.0.0.1`), so local use never prompts for credentials. The desktop window itself always loads over loopback even when the server is bound to a wildcard address, because `0.0.0.0` is not a loadable URL for the embedded view.

Proxy rule: a reverse proxy on the same machine connects over loopback, so the peer address alone proves nothing. The `Host` check is what identifies it. A proxy that forwards the public host name (the usual default) makes its requests remote, so they need credentials. A proxy that rewrites `Host` to a local name and adds no forwarding header is not detected; configure it to pass the public `Host` through, or put it behind credentials. If an `X-Forwarded-For` header is present, every entry must also be loopback. The Vite dev server sets `xfwd: true` in `frontend/vite.config.ts`, so a LAN browser reaching the dev server is still authenticated while `localhost` development stays exempt.

Unauthorized requests get HTTP `401` with body `{"detail": "Authentication required"}`. The middleware deliberately sends no `WWW-Authenticate` header, so browsers do not open their native credential prompt instead of Nova's own dialog.

HTTP Basic transmits base64-encoded credentials, which is not encryption. Treat this as trusted-local-network protection only. Anything beyond that needs TLS, for example a TLS-terminating reverse proxy in front of Nova.

The frontend stores credentials in `localStorage` under the key `nova.auth` and shows the non-dismissible login dialog in `frontend/src/components/auth/login-dialog.tsx` on any `401`. The dialog probes `GET /api/models` to validate credentials before accepting them. Storage is per-origin and survives restarts, so a stored browser keeps its session across tabs and launches until a credential check fails. Because the value is readable by any script on the origin, keep it to trusted devices only. The dialog strings live under the `auth.*` keys in `frontend/src/i18n/en.json` and `frontend/src/i18n/zh-CN.json`.

For LAN development, set `server.host` to `0.0.0.0` in the config file, run the backend, and start the frontend dev server with host enabled:

```bash
nova serve
cd frontend && npm run dev -- --host
```

## Config File Shape

`~/.nova/config.json` is the only file `Settings.load_config` reads. The loader understands twelve top-level keys:

```json
{
  "providers": {},
  "mcp_servers": {},
  "mcp_prefix_tool_names": true,
  "mcp_non_prefixed_servers": [],
  "compaction": {},
  "transcription": {},
  "web_search": {},
  "learning": {},
  "approval_review": {},
  "vision": {"enabled": false},
  "code_mode": {"enabled": false},
  "terminal": {},
  "server": {
    "host": "127.0.0.1",
    "port": 51789,
    "log_level": "INFO"
  }
}
```

* `providers`: object mapping alias to provider config. Missing, `null`, or absent defaults to `{}`. Each entry must be an object with a `type` string. Optional fields: `name` (defaults to the alias), `options` (object, defaults to `{}`), `models` (object, defaults to `{}`). Model values that are not objects are normalized to `{"name": value}`.
* `mcp_servers`: object mapping name to server config. Non-object values are ignored and replaced with `{}`. See `docs/advanced/mcp.md` for the stdio and HTTP shapes. Each server accepts an optional `codemode` boolean (default `true`): with `code_mode.enabled` on, its tools ride Code Mode instead of direct calls; `codemode: false` keeps them direct. With the master switch off, every server stays direct even when opted in.
* `mcp_prefix_tool_names`: whether an MCP tool is exposed as `mcp__<server>__<tool>`. Default `true`; a non-boolean value falls back to the default. See [Tool names](../advanced/mcp.md#tool-names).
* `mcp_non_prefixed_servers`: array of server names exempt from the prefix, while the prefix still applies to the rest. A non-array value is ignored.
* `compaction`: object with tuning keys. See `docs/advanced/compaction.md` for the real keys and defaults.
* `transcription`: object configuring voice-to-text. See [Voice to Text](#voice-to-text) below.
* `approval_review`: object configuring the model second opinion on flagged actions (off by default). See [Tool permissions](../tools/shell.md#model-review).
* `vision`: object configuring the `describe_image` side-call (off by default). See [Vision Side-Call](#vision) below.
* `loops`: object configuring `/loop` (minimum interval, tick and lifetime caps, self-paced bounds). See [Loops](loop.md#configuration).
* `code_mode`: object with `enabled` (default `false`). When `true` and the `nova[codemode]` runtime is installed, the `code_mode` tool is registered; otherwise it stays unregistered. With the switch on, MCP servers follow it by default: their tools enter the Code Mode guest catalog with no explicit permission rule (a deny still excludes them), unless the server sets `codemode: false`.
* `web_search`: object configuring search backends and optional keys. See [Web Tools](../tools/web.md).
* `learning`: object configuring the closed learning loop (off by default except session search). Keys: `enabled`, `nudge_interval_turns` (default 5), `skill_extraction_min_tool_calls` (default 4), `user_model_enabled` (default false), `session_search_enabled` (default true). See [Memory](../memory/index.md).
* `server`: object with `host` (default `127.0.0.1`), `port` (default `51789`, must be 1-65535), `log_level` (default `INFO`), and optional `auth_user` / `auth_password` for LAN auth (see above). A non-object `server` or an invalid port raises `ValueError` at startup. `port` also accepts a numeric string, and `0` is refused: every client asks for this one fixed port, so a backend that cannot bind backs off to the one that holds it. `nova serve --port` overrides it for one run.
* `terminal`: where `shell` commands run. `backend` is `local` (default), `ssh`, or `docker`; the matching `ssh_host` / `ssh_user` / `ssh_port` / `ssh_key` and `docker_image` / `docker_container` / `docker_workdir` fields are only consulted when that backend is selected.
* `gateway`: not read by `Settings.load_config`; the messaging gateway reads it from the same file (`nova/gateway/config.py`), keyed under `platforms`, plus `nova_url` and `allowed_senders`. See [Messaging Gateway](../advanced/messaging-gateway.md).

The loader understands these twelve keys; an unknown key is ignored.

## Voice to Text { #voice-to-text }

The composer's microphone button appears only when `transcription` is configured. Recording happens in the Nova process through the OS audio API (AVAudioRecorder on macOS, winmm on Windows), then the audio is sent to an OpenAI-compatible `/audio/transcriptions` endpoint using the key from this file. The webview cannot capture audio itself, so there is no browser-microphone permission to grant.

```json
{
  "transcription": {
    "provider": "groq",
    "api_key": "gsk-...",
    "base_url": "https://api.groq.com/openai/v1",
    "model": "whisper-large-v3-turbo",
    "language": "zh"
  }
}
```

| Key | Default | Notes |
| --- | --- | --- |
| `api_key` | none | Required. Falls back to the `GROQ_API_KEY` environment variable; the file wins. Without either, voice input stays hidden. |
| `provider` | `groq` | Label only, reported by `GET /api/speech/status`. |
| `base_url` | `https://api.groq.com/openai/v1` | Any OpenAI-compatible base URL works. |
| `model` | `whisper-large-v3-turbo` | Whisper model name. |
| `language` | `zh` | ISO 639-1 code such as `zh` or `en`. |

Takes are capped at 24 MB and a silent take costs no provider call. Recording happens
in the client, so the server exposes no record endpoint: the frontend only calls
`/api/speech/status` and `/api/speech/transcribe`.

### `model` and `model_provider` are not read

Older documentation and examples showed a top-level `model` and `model_provider`:

```json
{
  "model": "my-model",
  "model_provider": "ollama",
  "providers": { ... }
}
```

The current loader does not read either key. They have no effect. If you copied that shape, remove the two top-level fields and configure models inside `providers.<alias>.models` instead. Agent definitions live in Markdown files (`~/.nova/agents/<key>/IDENTITY.md`, or a project's `.nova/agents/`), not in the config file or the database; an agent's model can be updated via `PATCH /api/agents/{key}`, which rewrites the definition's frontmatter.

## Vision Side-Call { #vision }

A main model without vision cannot use `read_image`: the picture reaches it as base64 text it cannot interpret. `describe_image` covers that gap by sending the image to a separately configured vision model and returning its description as plain text. It is opt-in, because every call costs one extra model round-trip; a vision-capable main model should prefer `read_image`.

```json
{
  "vision": {
    "enabled": true,
    "provider": "openai",
    "model": "gpt-4o-mini"
  }
}
```

| Key | Default | Notes |
| --- | --- | --- |
| `enabled` | `false` | Master switch. While off, `describe_image` fails immediately without calling any model and tells the agent how to enable it. |
| `provider` | `""` | Provider alias for the vision model. Empty uses `build_llm`'s default provider selection. |
| `model` | `""` | Vision model id. Empty uses the provider's first configured model. |

The tool takes `file_path` and an optional `question`. Images over 32 MB are refused. When Pillow is available, an image whose longest edge exceeds 1200px is downscaled first (alpha images stay PNG, the rest become JPEG) and the result reports the original and new dimensions; without Pillow the original bytes are sent and the result says so. A model error, timeout (120s), or empty reply comes back as a tool failure carrying the reason, so the session continues instead of losing the turn.

## Workspace Resolution

The agent decides which directory tools like `shell`, `code_run`, `glob`, and `grep` run in. Resolution order:

1. **Per-session workspace**: if the session has a `workspace_dir` set (via `PUT /api/sessions/{session_id}/workspace` or the `workspace_dir` field on `POST /api/chat`), that directory is used. It is expanded, resolved, and created if missing (`nova/agent/core.py:_apply_active_workspace`).

2. **Agent directory**: otherwise, `~/.nova/agents/<agent-key>/` is used. `Settings.get_agent_workspace()` returns this path, and `Agent.__init__` ensures it exists. For the `main` agent that directory doubles as the workspace. For other agents it also scopes their `IDENTITY.md` and related persona files.

3. **Explicit tool argument**: any individual tool call that passes `cwd` or `path` still wins. The resolved workspace is the default, not a sandbox. A tool that is given an absolute path or an explicit `cwd` operates there.

The `~/.nova/workspace/` directory from settings is the fallback initial workspace used when neither a session nor an agent directory applies, but in normal chat flow the agent directory is the one that matters.

## CLI Entry Point

The installed entry point is the `nova` console script (`uv sync` puts it in `.venv/bin`):

```bash
nova serve        # start the FastAPI server
nova desktop      # open the PyWebView desktop shell
nova desktop --dev  # desktop against the Vite dev server
```

The web UI is launched with `nova web`, which builds `frontend/dist` when missing, sets `NOVA_FRONTEND_DIST`, and opens the browser. The TUI is launched with `nova tui`, which runs the OpenTUI client and spawns `python -m nova serve` as a child process. The source checkout also provides `./nova-tui`. The CLI entry point is the `nova` console script, invoked as `nova serve`, `nova web`, `nova tui`, or `nova desktop`.
