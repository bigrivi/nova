# Plugins

Plugins bundle agents, skills, prompt sections, and tools into one installable
package. A plugin is a directory under `$NOVA_HOME/plugins/<name>/` containing
a `plugin.toml` manifest and a `plugin.py` file with a `register(ctx)` function.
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
```

`enabled = false` skips the plugin. A plugin whose `requires_nova` does not
match the running Nova is skipped.

## register(ctx)

`plugin.py` must define `register(ctx)`. The context (`PluginContext`,
`nova/plugins/context.py`) offers four methods:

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
        parents=["main"],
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
  `tools=None | list, identity_md, parents=[])`
- `SkillSpec(name, source_dir=None, skill_md="")`
- `PromptSection(slot="after_identity", markdown, order)`
- `ToolSpec(name, description, func, params_schema=None, read_only=False,`
  `timeout=None, requires_approval=False)`

## Namespaces and visibility

A plugin tool is registered as `plugin__<plugin>__<tool>` -- for example,
`plugin__my_plugin__delegate_lanes`. It never takes the name of a built-in or
MCP tool: a bad declaration is skipped individually, and a tool that throws is
wrapped so the agent gets a `ToolResult` error instead of a crash.

Plugin contributions are visible only to the main agent:

- Agents are seeded through `ConfigService.save_agent` plus `agent_parents`,
  writing `$NOVA_HOME/agents/<key>/IDENTITY.md`. Existing user content is never
  overwritten -- only missing lines are added.
- Prompt sections go into the main agent system prompt under
  `## Orchestration`.
- Plugin tools are main-agent-only; sub-agents cannot see them. See
  [Multi-Agent](advanced/multi-agent.md) for how sub-agents get their tools.

Allowlist recipe: under a `read_only` posture, plugin tools are cut from
`allowed_tools` by default. To let an agent call one, list its full
namespaced name in the agent's `tools`:

```json
{
  "tools": ["plugin__my_plugin__delegate_lanes"]
}
```

## Lifecycle and caching

Seeding results are recorded in a sidecar file,
`$NOVA_HOME/plugins/.seeded/<name>.json`, so uninstall can roll back exactly
what the plugin added.

Caching behavior to know about:

- The cache key (`registry_cache_key`) includes a `plugin_marker` built from
  the mtime of `plugin.toml` and `plugin.py`, so editing either file
  invalidates the registry cache.
- `reload_plugins` clears the registry cache.
- The prompt is frozen per session: after installing or changing a plugin,
  open a new session for it to take effect.

## Security model

Plugins run in-process with no sandbox, no signature check, and no
marketplace. Installing a plugin means trusting its code the way you trust
your own. See [Security Model](advanced/security.md) for the surrounding
guarantees and their limits.

## CLI usage

```bash
nova plugins list                          # show installed plugins
nova plugins install <dir|zip|git-url>     # copy a directory into $NOVA_HOME/plugins/<name>/
nova plugins install <dir|zip|git-url> --force
nova plugins remove <name>                 # roll back seeded content via the sidecar
nova plugins remove <name> --keep-db
nova plugins reload                        # verify plugins load (a running server still needs a restart)
```

`install` copies the given directory into `$NOVA_HOME/plugins/<name>/`.
`remove` rolls back the agent lines and `agents/<key>/` directories the
plugin seeded, unless `--keep-db` is passed. `reload` checks that plugins
load; it does not hot-swap a running server, so restart the server to pick
up changes there.

## Uninstall and the sidecar

The sidecar (`$NOVA_HOME/plugins/.seeded/<name>.json`) is the record of what
`remove` undoes: agent config lines and seeded `agents/<key>/` directories.
Anything the user edited afterwards is theirs -- seeding never overwrites
existing user content, and removal only takes back what the plugin added.

## Limitations (v1)

Deliberately not included in v1:

- No `register_executor`: plugins cannot replace the agent executor.
- Plugins cannot rewrite built-in tools.
- Plugin tools do not enter the Code Mode guest catalog.
- No sandbox, signing, or marketplace.
- Plugin tools are main-agent-only (sub-agents cannot see them).
- Under a `read_only` posture, a plugin tool must be explicitly allowlisted
  by its full `plugin__<plugin>__<tool>` name in the agent's `tools`.
