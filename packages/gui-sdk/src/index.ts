/**
 * @nova/gui-sdk — types and hooks for GUI plugin subpackages.
 *
 * Workspace package shipped inside the Nova repo (same release train as
 * the host). Plugin gui subpackages import these types so slot names,
 * descriptor shapes, and the plugin-data store stay in lockstep with the
 * host. Phase 1–3 render descriptors through the host component catalog;
 * importing this SDK does not by itself enable browser code execution
 * (see docs/plugins.md "Plugin system v2").
 */

/** Descriptor served by GET /api/plugins/contributions (wire shape). */
export type PluginContribution = {
    plugin: string;
    id: string;
    client: "both" | "gui" | "tui";
    slot: string;
    order: number;
    kind: string;
    props?: Record<string, unknown>;
};

/** Default plugin panel slot on the right side of the thread view. */
export const GUI_RIGHT_PANEL_SLOT = "gui-right-panel" as const;

/**
 * Host-injected React element factory.
 *
 * The GUI host installs its React `createElement` here before loading any
 * code entrypoint (mirrors OpenCode's host-provided runtime modules: GUI
 * bundles keep the app's framework instance external instead of bundling
 * a copy). Plugin code imports this SDK bridge instead of `react`.
 */
export type GuiCreateElement = (
    type: unknown,
    props?: Record<string, unknown> | null,
    ...children: unknown[]
) => unknown;

type GuiRuntimeBridge = {
    createElement: GuiCreateElement;
    useState: (...args: unknown[]) => unknown;
    useEffect: (...args: unknown[]) => unknown;
};

const GUI_RUNTIME_KEY = "__novaGuiRuntime" as const;

function guiRuntime(): GuiRuntimeBridge | undefined {
    const host = globalThis as Record<string, unknown>;
    const bridge = host[GUI_RUNTIME_KEY];
    return bridge && typeof bridge === "object"
        ? (bridge as GuiRuntimeBridge)
        : undefined;
}

/** Host entry point: install the real React hooks exactly once. */
export function __setGuiRuntime(runtime: {
    createElement: GuiCreateElement;
    useState: (...args: unknown[]) => unknown;
    useEffect: (...args: unknown[]) => unknown;
}): void {
    const host = globalThis as Record<string, unknown>;
    host[GUI_RUNTIME_KEY] = runtime;
}

/** Create a React element through the host-installed factory. */
export function createElement(
    type: unknown,
    props?: Record<string, unknown> | null,
    ...children: unknown[]
): unknown {
    const runtime = guiRuntime();
    if (!runtime) {
        throw new Error(
            "Nova GUI runtime is not installed; plugin code must run through the host loader",
        );
    }
    return runtime.createElement(type, props, ...children);
}

function guiHooks(): GuiRuntimeBridge {
    const runtime = guiRuntime();
    if (!runtime) {
        throw new Error(
            "Nova GUI runtime is not installed; plugin code must run through the host loader",
        );
    }
    return runtime;
}

/** Host React `useState`, re-exported so plugins never import `react`. */
export function useState<T>(
    initial: T | (() => T),
): [T, (value: T | ((prev: T) => T)) => void] {
    return guiHooks().useState(initial) as [
        T,
        (value: T | ((prev: T) => T)) => void,
    ];
}

/** Host React `useEffect`, re-exported so plugins never import `react`. */
export function useEffect(
    effect: () => void | (() => void),
    deps?: readonly unknown[],
): void {
    guiHooks().useEffect(effect, deps);
}

/** React fragment type, for TSX entrypoints transpiled by the host. */
export const Fragment: unique symbol = Symbol.for("react.fragment");

/** Automatic-runtime JSX factory (host `react/jsx-runtime` stand-in). */
export function jsx(
    type: unknown,
    props?: Record<string, unknown> | null,
    key?: unknown,
): unknown {
    const { children, ...rest } = props ?? {};
    return createElement(
        type,
        key === undefined ? rest : { ...rest, key },
        children,
    );
}

/** Automatic-runtime JSX factory for static children (alias of `jsx`). */
export const jsxs = jsx;

/** Closed host component catalog (Phase 1). Unknown kinds are skipped. */
export const GUI_COMPONENT_CATALOG = ["task-board"] as const;
export type GuiComponentKind = (typeof GUI_COMPONENT_CATALOG)[number];

/**
 * Read retained/live plugin frame data for (pluginId, kind).
 *
 * Hosts implement this against their plugin-frame store; subpackages
 * import the type only and receive the hook from the host loader in
 * Phase 4. Kept structural so this package has zero runtime deps.
 */
export type UsePluginData = <T = unknown>(
    pluginId: string,
    kind: string,
    sessionId?: string | null,
) => T | undefined;

/** Panels and screens a GUI plugin may claim via code entrypoints. */
export type GuiSlot =
    | "gui-right-panel"
    | "side-panel"
    | "above-composer"
    | "plugin-screen"
    | "settings-section";

/** Descriptor input accepted by `ctx.panels.register`. */
export type GuiPanelContribution = {
    id: string;
    slot: GuiSlot;
    order?: number;
    kind: string;
    props?: Record<string, unknown>;
    data?: Record<string, unknown>;
    actions?: Record<string, unknown>;
    /** Code panels may render themselves; absent renderers use catalog kinds. */
    render?: (ctx: { sessionId: string | null }) => unknown;
};

/** Runtime API handed to a GUI plugin `setup(ctx)` entrypoint by the host. */
export type GuiPluginContext = {
    pluginId: string;
    /** Current GUI session id; plugins read it at render/setup time. */
    getCurrentSessionId(): string | null;
    options: Record<string, unknown>;
    panels: {
        register(panel: GuiPanelContribution): { dispose(): void };
    };
    data: UsePluginData;
    fetchPluginRoute(
        route: string,
        init?: RequestInit,
    ): Promise<Response>;
    /** Subscribe to retained/live plugin frames (any plugin); refetch on change. */
    subscribeFrames(handler: (frame: unknown) => void): { dispose(): void };
};

/** Code-entrypoint module shape loaded by the GUI host. */
export type GuiPluginModule = {
    setup?(
        ctx: GuiPluginContext,
    ):
        | void
        | { dispose(): void }
        | Promise<void | { dispose(): void }>;
};

/** Identity helper giving `setup(ctx)` plugins their inferred context type. */
export const defineGuiPlugin = <T extends GuiPluginModule>(m: T): T => m;
