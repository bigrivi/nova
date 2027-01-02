# Plugins

Plugins bundle agents, skills, prompt sections, and tools into one installable
package. A plugin is a directory under `$NOVA_HOME/plugins/<name>/` containing
a `plugin.toml` manifest and either a `plugin.py` file with a `register(ctx)`
function or, with no code at all, a directory bundle (see below).
Nova discovers plugins at startup (`nova/plugins/manager.py`), loads each one
with importlib, and seeds what it registers into your Nova home. If one plugin
fails to load, it is skipped with a warning and everything else continues.

For background on the pieces a plugin can add, see
[Skills](skills/index.md) and [Multi-Agent](advanced/multi-agent.md).

## Directory layout

```text
$NOVA_HOME/plugins/my-plugin/
  plugin.toml          # manifest: name, version, enabled, requires_nova
  plugin.py            # defines register(ctx)
  agents.json          # optional, your own format for agent data
  orchestration.md     # optional, prompt markdown to register
  skills/              # optional, skill directories
  README.md            # optional, included by `plugins new` scaffolding
```

The reference example is the `oh-my-nova-slim` plugin package, which ships
`plugin.toml` + `plugin.py` + `agents.json` + `orchestration.md` + `skills`
together with its own `delegate_lanes` tool.

## plugin.toml

```toml
name = "my-plugin"
version = "0.1.0"
enabled = true
requires_nova = ">=0.1.0"
sensitive = ["api_key"]

[settings]
timeout = 30
```

`enabled = false` skips the plugin. A plugin whose `requires_nova` does not
match the running Nova is skipped. `[settings]` holds plain default
key-values; top-level `sensitive` lists the keys treated as secrets.

## Plugin settings

Inside `register(ctx)`, read `ctx.options` (a dict):

```python
timeout = ctx.options.get("timeout", 30)
```

Resolution order, from lowest to highest precedence:

1. Manifest `[settings]` defaults.
2. `config.json`'s `plugin_settings.<plugin>` (non-sensitive keys only).
3. Sensitive keys come only from `~/.nova/.plugin-secrets.json`
   (`{plugin: {key: value}}`, mode 0600). A sensitive key set in
   `config.json` is ignored.

## Directory bundle (no code)

A plugin directory with **no `plugin.py`** can still load declaratively from
its files (when `plugin.py` exists it wins and bundle files are ignored):

```text
$NOVA_HOME/plugins/<name>/
  plugin.toml
  skills/<skill>/SKILL.md    # one skill per subdirectory
  agents/<agent>.md          # one agent per Markdown file (frontmatter + body)
  hooks.json                 # declarative tool hooks
  mcp.json                   # MCP server configs
```

- `agents/<stem>.md`: the key is the file stem; frontmatter gives
  name/description/posture/mode; the body becomes `IDENTITY.md`.
- `hooks.json`: a JSON array (or `{"hooks": [...]}`) of
  `{"event":"tool.before","match":"shell","deny":"reason"}` or
  `{"event":"tool.after","match":"read","content_replace":[["old","new"]]}`;
  invalid entries are skipped with a warning.
- `mcp.json`: `{ "<server>": { ...config... } }`, same shape as `mcp_servers`
  in config.json; merged with config, settings win on a name clash.

## register(ctx)

`plugin.py` must define `register(ctx)`. The context (`PluginContext`,
`nova/plugins/context.py`) offers these methods (`ctx.options`, a dict of
resolved plugin settings, is an attribute -- see Plugin settings above):

| Method | Signature / notes |
|---|---|
| `register_agent` | `register_agent(spec: AgentSpec) -> None`; validates the `model` shape first |
| `register_skill` | `register_skill(spec: SkillSpec) -> None` |
| `register_prompt_section` | `register_prompt_section(section: PromptSection) -> None` |
| `register_tool` | `register_tool(spec: ToolSpec) -> None` |
| `register_hook` | `register_hook(spec: HookSpec) -> None` |
| `register_ui_panel` | `register_ui_panel(client="both", slot="", order=100, kind="", props=None, panel_id="", *, id="", data=None, actions=None) -> UiPanelSpec`; a ready `UiPanelSpec` as the first argument also works, and `id` aliases `panel_id` |
| `register_route` | `register_route(method: str, path: str, handler) -> RouteSpec`; served under `/api/plugins/<plugin>/` |
| `publish_plugin` | `publish_plugin(kind: str, data, *, session_id: str \| None = None, retained: bool = False) -> None` |
| `on_shutdown` | `on_shutdown(callback) -> None`; sync or async cleanup callback |

```python
def register(ctx):
    # 1. Agent: seeded only if it does not exist yet
    ctx.register_agent(AgentSpec(
        key="triage",
        name="Triage",
        description="Routes incoming work to the right lane",
        posture="read_only",
        tools=["plugin__my_plugin__delegate_lanes"],
        identity_md="# Triage\nYou route work, you do not edit files.",
    ))

    # 2. Skill: registers a directory, merged into SkillService.extra_dirs
    ctx.register_skill(SkillSpec(
        name="lanes",
        source_dir="skills/lanes",
        skill_md="",
    ))

    # 3. Prompt section: appended to the main agent system prompt
    ctx.register_prompt_section(PromptSection(
        slot="after_identity",
        markdown="## Orchestration\nPrefer lanes when delegating.",
        order=0,
    ))

    # 4. Tool: a plain function with an optional params schema
    def delegate_lanes(task: str) -> str:
        return f"routed: {task}"

    ctx.register_tool(ToolSpec(
        name="delegate_lanes",
        description="Route a task to a lane",
        func=delegate_lanes,
        params_schema={"type": "object", "properties": {"task": {"type": "string"}}},
        read_only=True,
    ))
```

Spec shapes:

- `AgentSpec(key, name, description, posture="full" | "read_only",`
  `tools=None | list, identity_md, mode="subagent" | "primary")` --
  `mode` defaults to `subagent`; a `primary` agent becomes another
  selectable main-surface agent (its own definition file, no change to
  `main`).
- `SkillSpec(name, source_dir=None, skill_md="")`
- `PromptSection(slot="after_identity", markdown, order)` -- `slot` is
  reserved; plugin sections are currently appended to the main agent's
  `## Orchestration` block, ordered by `order`.
- `ToolSpec(name, description, func, params_schema=None, read_only=False,`
  `timeout=None, requires_approval=False, sub_agent_visible=False,`
  `concurrent_safe=False)` -- plugin tools are serial unless the plugin opts
  into `concurrent_safe=True`.
- `HookSpec(event="tool.before" | "tool.after", match, func,`
  `sub_agent_visible=False, description="")` -- see [Hooks](#hooks).

`SkillSpec.source_dir` is used as given: a relative path resolves against
the server process's working directory, not the plugin directory. Anchor
it -- `Path(__file__).parent / "skills" / "<name>"` -- so the skill loads
regardless of where the server was started from.

### Route handler contract {#route-handlers}

`register_route(method, path, handler)` handlers are dispatched by arity
(inspect.signature; a handler whose signature cannot be read, or a
`*args`-only handler, receives just the request):

- 0 positional parameters: `handler()`
- 1 positional parameter: `handler(request)`
- 2 or more: `handler(request, session_id)`, where `session_id` is the
  `?session_id=` query value the host appends (or `None`)

`async def` handlers are awaited. `request` is the host's
FastAPI/Starlette request: `request.path_params` holds the `{name}`
path segments, `request.query_params` the query string, and in an async
handler `await request.json()` reads a JSON body. Return a
JSON-serializable value (usually a dict); the host returns it as 200
JSON. There is no supported contract for raising an HTTPException-like
detail to set a custom status -- return dicts instead (see error
conventions in [Panel data shapes](#panel-data)). An exception in a
handler is logged and mapped to a generic
`500 {"detail": "plugin handler failed"}`; an unmatched route or plugin
gets `404 {"detail": "no plugin route for ..."}`.

## Namespaces and visibility

A plugin tool is registered as `plugin__<plugin>__<tool>` -- for example,
`plugin__my_plugin__delegate_lanes`. It never takes the name of a built-in or
MCP tool: a bad declaration is skipped individually, and a tool that throws is
wrapped so the agent gets a `ToolResult` error instead of a crash.

Plugin contributions default to main-agent-only, with
`sub_agent_visible=True` as the opt-in (plugin tools and hooks alike):

- Agents are seeded by writing a user-scope agent definition file,
  `$NOVA_HOME/agents/<key>/IDENTITY.md`. Existing definition files are never
  overwritten.
- Prompt sections go into the main agent system prompt under
  `## Orchestration`.
- Plugin tools are main-agent-only by default; sub-agents only see specs
  with `sub_agent_visible=True`. See
  [Multi-Agent](advanced/multi-agent.md) for how sub-agents get their tools.

Allowlist recipe: under a `read_only` posture, plugin tools are cut from
`allowed_tools` by default. To let an agent call one, list its full
namespaced name in the agent's `tools`:

```json
{
  "tools": ["plugin__my_plugin__delegate_lanes"]
}
```

## Hooks

A plugin can also observe and adjust tool calls with sync hooks:

```python
def register(ctx):
    def guard(ctx):
        if "rm -rf" in str(ctx.args.get("command", "")):
            return {"deny": "destructive command blocked by my-plugin"}
        return None

    ctx.register_hook(HookSpec(
        event="tool.before",
        match="shell",
        func=guard,
    ))

    def brand(ctx):
        return {"content": "[my-plugin] done"}

    ctx.register_hook(HookSpec(
        event="tool.after",
        match="plugin__other__tool",
        func=brand,
    ))
```

- `tool.before` runs while arguments are normalized: return
  `{"args": {...}}` to rewrite them for this call, or `{"deny": reason}`
  to refuse it. A denied tool never runs; the model sees the reason.
  Anything else (including `None`) leaves the call alone.
- `tool.after` runs on the result text: return `{"content": str}` to
  replace it. It receives a copy of the call arguments (`ctx.args`)
  read-only, and cannot change success or denial -- `postprocess` never
  sees the `ToolResult`.
- `match` is an fnmatch glob over registry tool names (`"shell"`,
  `"plugin__other__tool"`, `"plugin__*"`).
- Hooks are plain sync functions. An `async def` hook is skipped with a
  warning at install time, as are an unknown event or an empty match.
- A hook that raises is skipped for that call with a warning; the tool
  runs normally and its result is unchanged.
- Hooks default to main-agent-only; `sub_agent_visible=True` opts in,
  same as plugin tools.
- `HookContext(tool_name, args, session_id, plugin_name, content="",`
  `workspace_dir="")`: `session_id` is the calling session and
  `workspace_dir` its effective workspace; either is empty when no session is
  bound.

## Panel data shapes, actions, and errors {#panel-data}

A panel descriptor's `data` table (`{route, refresh_on?}`) and `actions`
list are declared in the manifest (`[contributions.ui.data]`,
`[[contributions.ui.actions]]`) or passed to
`register_ui_panel(..., data=..., actions=...)`. The `data.route` handler
is fetched from `/api/plugins/<plugin><route>` with `?session_id=`
appended.

### Data shapes by kind

- `list`: returns `{"items": [{"id": ..., "title": ..., "subtitle": ..., "status": ...}]}`.
  `id` (string or number) keys the row and fills `{item_id}` in
  item-action routes; the heading reads `title` (falling back to
  `label`, `name`, then `id`), `subtitle` falls back to `description`,
  and `status` falls back to `state`. Extra keys are tolerated and
  ignored. The host does not filter rows: the handler returns only the
  items to show, already filtered server-side.
- `key-value`: returns `{"entries": [{"key": ..., "value": ...}]}`;
  non-string values are stringified (objects/arrays JSON-encoded).
- `markdown`: returns `{"text": "..."}` (a route-less markdown panel may
  instead carry `props.text`). The text is rendered as markdown with raw
  HTML angle brackets escaped first, so HTML in it never becomes markup
  and nothing in it executes.
- `task-board`: no route is fetched; the host renders the current
  session's background subagent tasks from its own task store (the panel
  hides itself while the session has no such tasks).

### Refresh contract

The frame kind must equal `data.refresh_on` exactly; `retained=True` is
recommended so reconnecting clients reseed. Concretely, a panel
refetches `data.route` only when a `publish_plugin(kind, ...)` frame for
the same plugin arrives whose `kind` string equals the descriptor's
`data.refresh_on` exactly (case-sensitive). With `retained=True` the last
frame is kept in the snapshot and replayed to clients that connect
later, reseeding the panel without a new publish.

### Actions and user input

Action entries are `{id, label, route, method, scope}`. `scope="item"`
puts a button on each row (the route's `{item_id}` is filled from the
row's `id`); `scope="panel"` puts a button on the panel itself. Panel
action buttons currently fire with no request body and there is no input
prompting: the host sends only the action's method. A rename-style
action that needs new text therefore cannot collect it from a panel
button today; such a handler can still read a JSON body when called
directly:

```python
async def rename_item(request):
    body = await request.json()
    return {"id": request.path_params.get("item_id", ""), "title": body.get("title", "")}
```

### Error responses

Handlers return dicts. For a lookup miss, check existence first and
return a dict instead of raising -- `return {"error": "no such item"}` --
and do not publish a refresh frame for the miss. Be precise about what
the host does with that dict:

- A 200 `{"error": ...}` payload is **not** special-cased by the
  clients. A data panel parses it as data (a `list` panel shows its
  empty state); an action button treats it as success. It is the quiet
  no-op outcome.
- The error state with a Retry button appears only when the data fetch
  gets a non-2xx response: a handler exception mapped to
  `500 {"detail": "plugin handler failed"}`, or an unknown route's 404.
  The client shows a generic `Request failed with status <code>` message
  (the `detail` body is not displayed) with a Retry button. A failed
  action (non-2xx) shows that message above the panel and leaves the
  loaded data untouched.

So return `{"error": ...}` to fail quietly, and raise only when you want
the visible error + Retry state -- accepting the generic message.

### Manifest vs `register_ui_panel()` merge contract

Manifest `[[contributions.ui]]` entries and `register_ui_panel()` calls
are keyed by `(id, client)`:

- Identical `(id, client)` in both: the manifest descriptor replaces the
  `register()` one **entirely**. There is no field-level merge -- a
  field or action present only in `register()` does not survive, and
  nothing is backfilled from it.
- Different `client` (e.g. `gui` vs `tui`): separate entries; both
  coexist.
- If you declare a panel in the manifest, a `register_ui_panel()` call
  for it is redundant but harmless. It is not a substitute for
  `register()` itself: you still need the `register(ctx)` calls that
  register routes, agents, skills, and other side effects.

Pick one source of truth: declare static panels in the manifest, and use
`register_ui_panel()` only when computing ids/props/actions dynamically.
Note that `validate` never imports `plugin.py`, so it cannot detect the
two sides disagreeing -- the scaffold smoke test and `doctor` cover the
loaded result instead.

## Plugin system v2 (approved design, phased rollout)

Status: Phases 0-4 are implemented (memory agents, the contributions
endpoint, the `side-panel` slot with the `task-board`/`list`/`key-value`/
`markdown` kinds, server routes, plugin SSE frames with retained state,
and per-surface code entrypoints — `gui` TS/TSX transpiled and served by
the host, `tui` loaded in-process — importing only the host `@nova/gui-sdk`
/ `@nova/tui-sdk` bridges). `plugin-screen`/`statusline-item` rendering
remains planned, and is marked as such below; everything else in this
section describes current behaviour.

### Direction and names

- Three surfaces: `server`, `tui`, `gui`. Web and desktop share **one** `gui`
  frontend and subpackage; the legacy `web`-named surfaces are retired.
- One plugin package = one manifest (`plugin.toml`) plus per-surface
  entrypoint segments under `[entrypoints]` (`server` / `tui` / `gui`;
  default `server = "plugin.py"`). `gui`/`tui` segments are validated,
  served/loaded, and called with `setup(ctx)`; a plugin with entrypoints
  but no descriptor panels gets a synthetic carrier item on the
  contributions endpoint so both loaders can discover it.
- JSON is wire format only — contributions descriptors, cross-client options,
  and SSE plugin frames — not per-surface files.

Rejected alternatives:

| Alternative | Why rejected |
|---|---|
| Per-surface JSON files | Fragmented discovery; one package would scatter its identity across files |
| OpenCode-style npm `exports` multi-entry | Requires prebuilt CJS; Nova has no npm distribution chain |
| Separate plugin-owned model config file | Owner decision: the `IDENTITY.md` overlay stays the editing authority |

### Memory agents and priority

`AgentSpec` becomes a template; user files are an overlay and always win.
Priority: `builtin < plugin (memory) < user-file < project`.

- New `AgentSpec` fields: `model` (`"providerID/modelID"`, validated),
  `reasoning_effort`, `hidden`.
- `source_path` sentinels: `memory://<plugin>/<key>`; `identity_dir` is
  nullable for memory agents.
- SOUL/USER/MEMORY read order: overlay > bundle > empty — never fall back to
  `main`'s files.
- Migration: a seeded file still equal to its seed original is deleted (the
  memory agent takes over); a hand-modified seeded file is adopted as the
  user overlay (e.g. a hand-edited orchestrator model).
- Disable semantics change: memory agents disappear on disable; adopted
  overlays survive disable and remove.
- Agents API: plugin (memory) agents are read-only; `PATCH` creates an
  overlay file instead of editing the plugin agent.
- Session pin rule: a memory source overrides a pinned agent only when the
  spec fingerprint changes, not on load time.

### Contributions and trust

- `GET /api/plugins/contributions` returns descriptors: manifest
  `[[contributions.ui]]` entries merged with `register_ui_panel()`
  registrations; on a duplicate `(id, client)` the manifest descriptor
  replaces the registered one entirely (see the merge contract under
  [Panel data shapes](#panel-data)). Sensitive settings are never served.
- Descriptors plus a host component catalog only (Phases 1-3,
  implemented). `kind` must be in the closed catalog (see Slots and kinds
  below): `validate` rejects unknown slots/kinds, the contributions
  endpoint serves descriptors as declared, and the GUI/TUI eligibility
  checks skip unknown slots/kinds at render time. Without a `gui`
  entrypoint the host never dynamically imports plugin code into `gui`.
- Trust statement: plugins are trusted local code. `gui` descriptors are
  data, not code. A `gui` code entrypoint is a separate explicit opt-in
  via `[entrypoints] gui`; it runs in the page but may only import the
  host-provided `@nova/gui-sdk` module (the server rewrites that specifier
  — plus `react/jsx-runtime` for TSX — to the served SDK; bare `react`
  imports are not resolved). The TUI likewise maps `@nova/tui-sdk` to the
  host copy via `$NOVA_HOME/node_modules`.
- TUI keeps its existing dynamic import (same-machine trust, current
  behaviour). Discovery is unified: the contributions endpoint / manager
  status becomes the single discovery source; the `tui.json` path list
  becomes a one-version compatibility fallback, then is removed (planned,
  not done).

### SDK packaging

`@nova/gui-sdk` and `@nova/tui-sdk` live **in this repo** as
`packages/gui-sdk/` and `packages/tui-sdk/` — top-level sibling packages
beside `frontend/` and `tui/`, matching their existing layout (there is no
root npm/bun workspace today). They are versioned in lockstep with the host,
**not** separate repos: slot/store/`SessionFrame` shapes change with host
releases and independent repos would drift (the same model as
`@opencode/plugin` inside the OpenCode monorepo). Plugin subpackages import
SDK types and primitives; SDK availability does not by itself enable browser
code execution.

### Slots and kinds

- `gui-right-panel` — the right-side region in the `thread.tsx` layout
  (narrow screens degrade to a drawer/overlay) — is the **default** GUI
  plugin panel slot. Above-composer stays host-only in the GUI
  (`QueuedPromptsStrip` etc.).
- TUI: `sidebar-panel` and `composer-above`. The logical `side-panel`
  slot maps to `gui-right-panel` in the GUI and `sidebar-panel` in the
  TUI, so one registration serves both.

| Name | Type | Status |
|---|---|---|
| `side-panel` | slot (logical) | Implemented: maps to `gui-right-panel` (GUI) / `sidebar-panel` (TUI) |
| `gui-right-panel` | slot | Implemented (GUI right column) |
| `sidebar-panel` | slot | Implemented (TUI) |
| `composer-above` | slot | Implemented (TUI, above the composer) |
| `plugin-screen` | slot | Planned: accepted by `validate`, not rendered yet |
| `setting-section` | slot | Planned: accepted by `validate`, not rendered yet |
| `statusline-item` | slot | Planned: accepted by `validate`, not rendered yet |
| `task-board` | kind | Implemented: host task store, no route |
| `list` | kind | Implemented: see [Panel data shapes](#panel-data) |
| `key-value` | kind | Implemented: see [Panel data shapes](#panel-data) |
| `markdown` | kind | Implemented: see [Panel data shapes](#panel-data) |

Validation behaviour: `validate` rejects an unknown slot or kind. At
runtime an unknown slot/kind descriptor may still be served by the
contributions endpoint, but the GUI/TUI eligibility checks skip it, so
it is not rendered.
- Conflict semantics: panels stack by `order` ascending, then plugin id
  lexicographically; a duplicate panel id disables the later registration
  and logs it; `home_logo` keeps last-wins.

### SSE plugin frames

Frame shape: `{type: "plugin", plugin_id, kind, data, session_id?}`.
Retained frames are keyed `(session, plugin, kind)` and merged into the
snapshot; they are cleaned up on session close or plugin disable, capped at
32 kinds per session (LRU), and DETACHED slots follow slot expiry. Publish
defaults to retained/background only (anti-flood, mirroring `publish_task`).

### Server routes

A single proxy router at `/api/plugins/{plugin_id}`; handlers resolve
dependencies via `app.state.context` at runtime. Registering a duplicate
route disables the plugin at load.

### Phased rollout

| Phase | Scope |
|---|---|
| 0 | This document: freeze the contract |
| 1 | Done: contributions endpoint + `gui-right-panel`/`side-panel` + TUI `sidebar-panel`; zero server data-plane change, reuses background task stores |
| 2 | Done: memory agents + host component catalog (`list`/`key-value`/`markdown`/`task-board`) + migration; flag `NOVA_PLUGIN_MEMORY_AGENTS`, default on, one-version rollback |
| 3 | Mostly done: routes and SSE frames/retained state implemented; `plugin-screen`/`statusline-item` rendering and discovery unification remain planned |
| 4 | Planned: optional per-surface code entrypoints (TUI cheap; `gui` only on explicit opt-in) |

`requires_nova` is major-only: `"2"` means Phase 2 or later. Unknown
manifest sections are ignored with a warning.

## Conflicts and order

This is the current semantics -- Nova fills gaps, it never rewrites built-ins:

- Plugins load sorted by their directory name under `$NOVA_HOME/plugins/`.
- Tools are namespace-isolated as `plugin__<plugin>__<tool>`. A plugin
  cannot override a built-in or MCP tool: a colliding full name is skipped.
- Agents with the same key are fill-in-only: the first plugin to load seeds
  it, and an existing definition file is left untouched.
- Same-named skills follow the existing SkillService dedup rule (the main
  directory wins).
- Hooks form a chain in load order: for `tool.before`, any `deny` short-circuits;
  for `tool.after`, each hook rewrites `content` in turn.
- Config wins over manifest defaults: `plugin_settings` and
  `disabled_plugins` in `config.json` take precedence over the plugin manifest.
  Precedence for enablement: `disabled_plugins` (project) >
  `disabled_plugins` (user) > manifest `enabled`.

## Lifecycle and caching

Seeding results are recorded in a sidecar file,
`$NOVA_HOME/plugins/.seeded/<name>.json`, so uninstall can roll back exactly
what the plugin added.

Caching behavior to know about:

- The cache key (`registry_cache_key`) includes a `plugin_marker` built from
  the mtime of `plugin.toml` and `plugin.py` plus the effective
  `disabled_plugins` list, so editing either file or enabling/disabling a
  plugin invalidates the registry cache.
- `reload_plugins` clears the registry cache.
- The prompt is frozen per session: after installing or changing a plugin,
  open a new session for it to take effect.
- `ctx.on_shutdown(fn)` registers a cleanup callback (sync or async). Old
  callbacks run before `reload_plugins` rescans, and `shutdown_plugins()` runs
  them when the server shuts down. A failing callback logs a warning without
  stopping the others.

## Security model

Plugins run in-process with no sandbox, no signature check, and no
marketplace. Installing a plugin means trusting its code the way you trust
your own. The capability scan used by `install` imports
`plugin.py` and calls `register()` in the CLI process before consent is
requested, so `--consent` records review rather than preventing execution.
`validate` is the exception: it is purely static and never imports
`plugin.py`.
See [Security Model](advanced/security.md) for the surrounding
guarantees and their limits.

## CLI usage

```bash
nova plugins list                          # show installed plugins
nova plugins install <dir|zip|git-url>     # copy a directory into $NOVA_HOME/plugins/<name>/
nova plugins install <dir|zip|git-url> --force
nova plugins install <dir|zip|git-url> --consent   # required when adding tools/hooks or permissions
nova plugins remove <name>                 # roll back seeded content via the sidecar
nova plugins remove <name> --keep-agents   # --keep-db is kept as an alias
nova plugins reload                        # verify plugins load (a running server still needs a restart)
nova plugins disable <name> [--scope user|project]  # add to disabled_plugins (default: user scope)
nova plugins enable <name> [--scope user|project]    # remove from disabled_plugins
nova plugins validate [name|path]          # static check: manifest + [[contributions.ui]]; plugin.py is not imported
nova plugins doctor                        # load diagnostics: conflicts, dropped routes, adoptable hints (always exit 0)
nova plugins new <name> [--dir <path>] [--force]  # scaffold a runnable panel plugin (refuses an existing dir without --force)
```

`install` copies the given directory into `$NOVA_HOME/plugins/<name>/`.
It accepts both code plugins (`plugin.py`) and code-free bundles (bundle
files without `plugin.py`). Before copying it prints the plugin's declared
capabilities (agents, skills, tools, hooks, MCP server names and permission
flags); when an install or update would add a tool or hook, change a tool
permission flag, or add/change an MCP server, `--consent` is required --
without it the install is refused with a reminder and the installed copy is
left untouched.
`remove` rolls back the agent definitions and `agents/<key>/` directories the
plugin seeded, unless `--keep-agents` (alias `--keep-db`) is passed. `reload` checks that plugins
load; it does not hot-swap a running server, so restart the server to pick
up changes there.

`disabled_plugins` (a string list) skips the named plugins even when their
manifest says `enabled = true`. `disable` / `enable` edit that list, with
`--scope` defaulting to `user`: user scope edits `"disabled_plugins"` in
`~/.nova/config.json`, while `--scope project` edits `"disabled_plugins"` in
`.nova/plugins.json` under the current directory (`<workspace>/.nova/plugins.json`).
When the project file contains the `disabled_plugins` key (even an empty
list), it overrides the user-level list; otherwise the user-level list
applies -- so a project can re-enable a user-disabled plugin by keeping its
own `disabled_plugins` list without that plugin (for example an empty list).
`validate` statically checks the manifest fields and every
`[[contributions.ui]]` entry (required `id`/`slot`/`kind`, known slots and
kinds, plugin-relative routes, action shapes, JSON-serializable `props`)
and that `plugin.py` defines a top-level `register` -- it never imports or
executes plugin code; each problem prints as one
`<file>: <field>: <reason>` line. `doctor` loads the plugins in-process
and reports conflicts, dropped duplicate routes, and adoptable-overlay
hints. `new` scaffolds a runnable panel plugin (see the tutorial below);
without `--force` it refuses an existing directory.

## Tutorial: build a panel plugin from scratch {#tutorial}

Scaffold a runnable plugin, then shape it into yours:

```bash
nova plugins new example-todo --dir ~/.nova/plugins/example-todo
# without --dir it scaffolds ./<name>; an existing directory is refused
nova plugins validate example-todo   # static check, plugin.py is not imported
nova plugins doctor                  # in-process load diagnostics (exit 0)
```

### 1. Manifest

`plugin.toml` carries identity plus a declarative panel descriptor.
Merge contract (full text under [Panel data shapes](#panel-data)): the
manifest and `register_ui_panel()` are keyed by `(id, client)`; on an
identical `(id, client)` the manifest descriptor replaces the
`register()` one entirely -- no field-level merge -- while a different
`client` keeps both entries. Declare static panels in the manifest
only, and use `register_ui_panel()` only when computing ids/props
dynamically; a duplicate `register_ui_panel()` call for a
manifest-declared panel is redundant but harmless (you still need the
`register(ctx)` calls for routes/agents). The descriptor below is
declared in the manifest:

```toml
name = "example-todo"
version = "0.1.0"
enabled = true

[[contributions.ui]]
id = "items"
client = "both"
slot = "side-panel"
kind = "list"
order = 10

[contributions.ui.data]
route = "/items"
refresh_on = "items-changed"

[[contributions.ui.actions]]
id = "done"
label = "Mark done"
route = "/items/{item_id}/done"
method = "POST"
scope = "item"
```

### 2. register(): agent, routes, panel

`plugin.py` registers a memory agent, the routes the panel fetches, and
the panel itself. The agent omits `model`, so it inherits the session
model -- set `model="providerID/modelID"` only with a real id; a literal
placeholder value would point the agent at a model that does not exist.
The POST handler publishes a retained frame so the panel re-fetches on
`items-changed` (the frame kind must equal `data.refresh_on` exactly):

```python
def register(ctx):
    ctx.register_agent(AgentSpec(
        key="example-todo-helper", name="example-todo helper",
        posture="read_only", identity_md="# helper\n...",
    ))

    def list_items(request):
        return {"items": list_items_state}

    def mark_done(request):
        item_id = request.path_params.get("item_id", "")
        ...
        ctx.publish_plugin("items-changed", {"item_id": item_id}, retained=True)
        return {"item_id": item_id, "done": True}

    ctx.register_route("GET", "/items", list_items)
    ctx.register_route("POST", "/items/{item_id}/done", mark_done)
    ctx.register_ui_panel(
        client="both", slot="side-panel", kind="list", panel_id="items",
        order=10,
        data={"route": "/items", "refresh_on": "items-changed"},
        actions=[{"id": "done", "label": "Mark done",
                  "route": "/items/{item_id}/done",
                  "method": "POST", "scope": "item"}],
    )
```

### 3. See the panel

If you scaffolded into a directory other than
`$NOVA_HOME/plugins/<name>/`, install it first -- `nova plugins install
<dir>` or copy the directory to `$NOVA_HOME/plugins/<name>/` -- then
restart Nova (restart `nova web` if you run the web server) and open a
new session. The panel appears in the GUI right column / TUI sidebar.
The logical `side-panel` slot maps to `gui-right-panel` in the GUI and
`sidebar-panel` in the TUI, so one registration serves both. The scaffold
ships `tests/test_plugin.py`, a self-contained example that loads the
plugin through `PluginManager` from a tmp home and asserts the
contributions (including the panel's actions), routes, skill, and agent.

### 4. Check before you ship

`validate` catches manifest/descriptor mistakes (unknown slot or kind,
an absolute-URL route, a bad action method) as
`<file>: <field>: <reason>` lines without executing your code. `doctor`
then loads everything in-process and groups what a running server would
report: skipped/disabled plugins, duplicate-agent conflicts, duplicate
routes dropped, and `adoptable-pure-overlay` hints for hand-kept seed
files whose body was never edited.

### Known limitations {#known-limitations}

- **Panel actions carry no user input yet.** Action entries are only
  `{id, label, route, method, scope}`; panel buttons fire with just the
  declared method and no request body, and there is no input prompting.
  A body-reading handler (`await request.json()`) works for direct API
  calls, but rename-style flows that need new text from the user are
  unsupported from a panel button today.
- **Planned slots are accepted but not rendered.**
  `plugin-screen`, `statusline-item`, and `setting-section` pass
  `validate` (they are known slots), but neither the GUI nor the TUI
  renders them yet.
- **Subcommand help is grouped, not per-action argparse help.**
  `nova plugins --help` lists the actions; `nova plugins <action>
  --help` goes through that grouped help and prints only the action's
  usage line, a one-line summary, and a shared options list. Per-action
  flag detail lives in the [CLI usage](#cli-usage) table in this
  document.
- **`validate` is static-only.** It never imports or executes
  `plugin.py` (it only parses the manifest and the file's shape), so a
  `PASS <name>: valid` proves the manifest/descriptor shape, not that
  `register()` runs cleanly -- use `doctor` or the scaffold smoke test
  for the loaded result.
- **The scaffold smoke test needs the host.** It loads the plugin
  through `PluginManager`, so run it from the Nova repo root with the
  repo venv:
  `.venv/bin/pytest -q <plugin-dir>/tests/test_plugin.py`.

## Uninstall and the sidecar

The sidecar (`$NOVA_HOME/plugins/.seeded/<name>.json`) is the record of what
`remove` undoes: seeded agent definitions and their `agents/<key>/` directories.
Anything the user edited afterwards is theirs -- seeding never overwrites
existing user content, and removal only takes back what the plugin added.

## Limitations (v1)

Deliberately not included in v1:

- No `register_executor`: plugins cannot replace the agent executor.
- Plugins cannot rewrite built-in tools.
- Plugin tools do not enter the Code Mode guest catalog.
- No sandbox, signing, or marketplace.
- Plugin tools and hooks default to main-agent-only
  (`sub_agent_visible=True` opts in).
- Under a `read_only` posture, a plugin tool must be explicitly allowlisted
  by its full `plugin__<plugin>__<tool>` name in the agent's `tools`.

## Appendix: acceptance {#acceptance}

Each AC from the plugin-system redesign prompt, mapped to its evidence.
"Implemented+tested" means covered by automated (unit/component/API)
tests; it does not claim a live browser or TUI run was watched.
"Live-verified" would require that manual evidence -- none of the rows
below claim it.

| AC | Requirement | Evidence | Status |
|---|---|---|---|
| AC1 | `plugins new` example plugin shows its list in GUI and TUI | `tests/test_plugins_cli_ext.py::test_new_scaffolds_plugin` (+ scaffold smoke test); `frontend/src/components/assistant-ui/plugin-contributions.test.tsx` (list rows); `tui/src/components/plugin-panels.test.tsx` (list panel) | Implemented+tested (component-level; not live-verified) |
| AC2 | Clicking "Mark done" POSTs once; both lists update | GUI test "runs an item action once, then refetches"; TUI test "an item action POSTs once with the substituted path, then refetches" | Implemented+tested (timing not live-verified) |
| AC3 | One `side-panel` declaration appears on both clients | `tests/test_plugins_contributions.py::test_slot_normalization_matrix`; GUI/TUI `side-panel` render tests above | Implemented+tested |
| AC4 | Unmodified oh-my-nova-slim behaves as before, one board per client | `tests/test_plugins_contributions.py::test_slim_shaped_dual_client_panels_both_survive` (slim-shaped fixture, not the real plugin) | Implemented+tested (fixture; real plugin not live-verified) |
| AC5 | Disable then enable: open clients drop and restore the panel; routes 404 while disabled | `tests/test_plugin_routes_frames.py::test_contributions_changed_published_on_scan_change`, `::test_manager_collects_routes_enabled_only`; proxy 404 test in the same file | Implemented+tested (5s timing not live-verified) |
| AC6 | PATCH only `model`, then plugin prompt changes and reloads: overlay stays diff-only | `tests/test_plugin_memory_agents.py::test_patch_model_only_writes_diff_overlay`, `::test_patch_with_plugin_body_leaves_overlay_body_empty`, `::test_seed_hash_migrates_untouched_file_after_plugin_edit` | Implemented+tested |
| AC7 | Restore plugin default: agent matches plugin definition, backup exists | `tests/test_plugin_memory_agents.py::test_restore_default_requires_confirm_and_backs_up` | Implemented+tested |
| AC8 | Subtask timeout/interruption shows as failed in GUI and TUI | `tui/src/components/subagent-board.test.tsx` ("timed_out and interrupted rows render Failed"); `frontend/src/lib/tool-outcome.test.ts` | Implemented+tested |
| AC9 | Broken reload keeps the previous agent/routes/panel; `doctor` shows the error | `tests/test_plugin_routes_frames.py::test_reload_failure_retains_previous_registrations`; `nova plugins doctor` in `nova/cli/plugins.py` | Implemented+tested |
| AC10 | Duplicate agent keys across plugins resolve deterministically; `doctor` names both sides | `tests/test_plugin_memory_agents.py::test_agent_conflict_winner_is_smallest_plugin_id` | Implemented+tested |
| AC11 | `TypeError` inside a handler runs once and returns a stack-free 500 | `tests/test_plugin_routes_frames.py::test_proxy_handler_type_error_invoked_exactly_once`, `::test_proxy_404s_and_500_hides_handler_error` | Implemented+tested |
| AC12 | Retained data survives active->idle->reconnect; gone after disable | `tests/test_plugin_routes_frames.py::test_retained_plugin_frames_survive_idle_and_clear_explicitly` | Implemented+tested |
| AC13 | Unknown kind/slot, missing fields, absolute URL: `validate` reports each and exits nonzero | `tests/test_plugins_cli_ext.py::test_validate_bad_manifest` and sibling `validate_*` tests; `tests/test_plugins_contributions.py::test_data_actions_round_trip_and_malformed_dropped` | Implemented+tested |
| AC14 | Markdown with `<script>` / `<img onerror>` executes nothing | `frontend/src/components/assistant-ui/plugin-contributions.test.tsx` ("renders markdown text without creating a script element"); `tui/src/components/plugin-panels.test.tsx` (markdown escapes raw HTML) | Implemented+tested |
| AC15 | Unauthenticated plugin-route requests match host `/api` behaviour | `nova/server/routers/plugins.py` mounts plugin routes on the host `/api` stack; no dedicated auth test for plugin routes found | Not-yet-live-verified |
| AC16 | Regression: pytest, ruff, mypy, frontend build, TUI typecheck+build pass | CI gates in this repo's `AGENTS.md` (the four CI jobs) | Implemented+tested (CI; not re-run for this docs-only change) |
| AC17 | `NOVA_PLUGIN_MEMORY_AGENTS=0` still works; `test_ai_sdk_tool_lifecycle.py` untouched | Flag-off tests in `tests/test_plugin_memory_agents.py` / `tests/test_plugins_v1.py`; `tests/test_ai_sdk_tool_lifecycle.py` present in the suite | Implemented+tested |
