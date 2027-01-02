# @nova/tui-sdk

Types for Nova TUI plugin subpackages: panel slots, the host component
catalog (Phase 1), and — for code-entrypoint (Phase 4) plugins — the
`TuiPluginContext` handed to `setup(ctx)` by the TUI host loader.

```ts
import { defineTuiPlugin } from "@nova/tui-sdk";

export default defineTuiPlugin({
    setup(ctx) {
        return ctx.slots.register("sidebar-panel", () => "hello");
    },
});
```

Trust note: TUI plugins run in-process on the user's machine and are
loaded only under the host trust policy (opt-in). Zero runtime deps.
