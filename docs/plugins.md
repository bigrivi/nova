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
`nova/plugins/context.py`) offers five methods:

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
your own. The capability scan used by `install` and `validate` imports
`plugin.py` and calls `register()` in the CLI process before consent is
requested, so `--consent` records review rather than preventing execution.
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
nova plugins validate [name|path]          # check manifest, import, register, specs
nova plugins new <name> [--force]          # scaffold plugin.toml / plugin.py / skills/<name>/SKILL.md / README.md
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
`validate` checks the manifest fields, that `plugin.py`
imports, that `register` is callable, and that agent/tool/hook specs are
legal (or, for a bundle, that it loads), printing PASS/FAIL. `new` generates a minimal plugin scaffold;
`--force` overwrites an existing directory.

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
