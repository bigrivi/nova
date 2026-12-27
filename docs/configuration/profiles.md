# Orchestration Profiles

One switch for every agent's model tier. `orchestration_profiles` is a top-level
block in `~/.nova/config.json` (see [Settings](settings.md)) that maps each
agent key to a `provider/model` route, so a single `active` name moves the whole
system between tiers — for example a cheap `fast` tier for routine work and a
stronger tier for hard tasks — without editing each agent's definition file.

## Config Shape

```json
"orchestration_profiles": {
  "active": "fast",
  "extends": {"fast": "base"},
  "profiles": {
    "base": {"*": "openai/gpt-4o", "fixer": "openai/gpt-4o"},
    "fast": {"fixer": "anthropic/claude@high"}
  }
}
```

| Key | Meaning |
|-----|---------|
| `active` | Name of the profile currently in effect. |
| `profiles` | Object mapping profile name to an agent-key-to-route map. |
| `extends` | Optional object mapping a profile name to its parent profile name (see below). |

A route value is `"provider/model"`, with an optional `@<effort>` suffix such
as `"anthropic/claude@high"` or `"openai/gpt-4o@low"`. The provider alias and
model name refer to entries under `providers` in the same file; see
[Providers & Models](providers.md) for how those are declared.

## Route Precedence

Resolution lives in `nova/app/runtime.py:resolve_route`. For each agent, the
first source that names a model wins:

1. An explicit request route: a complete `provider`/`model` pair on the
   request that **differs** from the session's pinned pair.
2. The session's pinned model — what the model selector writes.
3. The **active profile** route for that agent key (or the `"*"` wildcard).
4. The agent definition's model (`IDENTITY.md` frontmatter; see `PATCH /api/agents/{key}`).
5. The default provider.

One refinement for the main agent: a request that merely **echoes** the
session's pinned pair — as the TUI does on every turn, re-sending the route
stored in its model selector — is not an explicit choice for this turn, so
the active profile beats the session pin (the order becomes profile >
session pin > definition). The same applies when the request carries no
complete pair at all (either `provider` or `model` empty): the pair does not
count as a route, and the profile beats the session pin. Only a request that
explicitly asks for a *different* route than the one pinned wins over the
profile for that turn. A profile therefore overrides an agent definition's
default model and a session pin it is merely echoing, but never an explicit,
different request route. Sub-agent precedence is unchanged: profile >
definition > the route inherited from the caller.

## Planning/implementation split { #planning-implementation-split }

Route the planning agent to a strong model at high effort and the main agent
to a fast one, from a single profile:

```json
"orchestration_profiles": {
  "active": "base",
  "profiles": {
    "base": {"plan": "prov/strong@high", "main": "prov2/fast"}
  }
}
```

This takes effect on the main agent whenever the session has no explicit,
different route for the turn — including the usual TUI case, where each
chat request re-sends the session's pinned `provider`/`model`. A request
that explicitly names a different route still wins for that turn (see
[Route Precedence](#route-precedence)).

Resume semantics change accordingly: for an agent with a profile entry, a
resumed session now follows the profile instead of the model it was pinned
to when it was first run. Sessions for agents without a profile entry keep
their pinned model as before.

## `@effort` Variant

The `@<effort>` suffix sets the agent's default `reasoning_effort` for routed
requests — `@high` asks for deeper reasoning, `@low` for a cheaper pass. The
same precedence applies: an explicit request value or a session pin wins over
the profile's effort. If the resolved model does not support the requested
effort level, the effort is dropped and the request proceeds without it.

## `extends`

A profile can inherit another profile's routes via the `extends` map:
`{"fast": "base"}` means `fast` starts from `base`'s routes and overrides them
(`{**base, **child}`), so only the differences need to be written. Chains work —
a profile can extend a profile that itself extends another — with the child
always winning over its ancestors.

A cycle (a profile extending itself, directly or through a chain) falls back to
that profile's own routes and logs a warning, rather than recursing.

## Wildcard

The `"*"` key is the fallback inside a profile: when no entry names the agent
key exactly, the `"*"` route is used. An exact entry for the agent key always
wins over `"*"`.

## CLI

```bash
nova profiles list      # show the active profile and each profile's agent->provider/model map
nova profiles use fast  # set orchestration_profiles.active to "fast", keeping all other keys
```

`use` rewrites only the `active` field; every profile definition is left
untouched.

## When It Takes Effect

The route is resolved when a session is built, so switching the active profile
(or editing a profile) applies to **new sessions** — and, for an agent with a
profile entry, to **resumed sessions** too: they follow the profile rather
than the model they were pinned to (see
[Planning/implementation split](#planning-implementation-split)). Agents
without a profile entry keep the model their session started with, the same
freeze that applies to the prompt.

## Not a Provider Preset

The word "preset" in [Providers & Models](providers.md#presets) means something
else: a bundled or catalogue-derived connection template that fills in a
provider's base URL and wire type on the connect form. An orchestration profile
never touches connection details — it only picks which already-configured
`provider/model` each agent talks to.
