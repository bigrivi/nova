# @nova/gui-sdk

Types for Nova GUI plugin subpackages: panel slots, the host component
catalog (Phase 1), and — for code-entrypoint (Phase 4) plugins — the
`GuiPluginContext` handed to `setup(ctx)` by the GUI host loader.

```ts
import { defineGuiPlugin } from "@nova/gui-sdk";

export default defineGuiPlugin({
    setup(ctx) {
        return ctx.panels.register({ id: "board", slot: "gui-right-panel", kind: "task-board" });
    },
});
```

Trust note: importing this package does not enable browser code execution;
the host only loads plugin code under its trust policy (see `docs/plugins.md`).
Zero runtime dependencies.
