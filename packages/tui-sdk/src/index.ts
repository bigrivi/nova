/**
 * @nova/tui-sdk — types for TUI plugin subpackages.
 *
 * Workspace package shipped inside the Nova repo (same release train as
 * the host). TUI plugin subpackages import these types so slot names and
 * panel contexts stay in lockstep with the host registry
 * (tui/src/plugins). TUI plugins run in-process on the user's machine,
 * so — unlike the GUI — code entrypoints are a Phase 4 opt-in only.
 */

/** Panel slots a TUI plugin may claim (Phase 1 set). */
export const TUI_SIDEBAR_PANEL_SLOT = "sidebar-panel" as const;
export const TUI_COMPOSER_ABOVE_SLOT = "composer-above" as const;

/** Context handed to panel renderers by the host. */
export type TuiPanelSlotContext = {
    sessionId: string | null;
};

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

/**
 * Host-injected React element factory for OpenTUI nodes.
 *
 * The TUI host installs its React `createElement` before loading any code
 * entrypoint. Plugin code imports this SDK bridge instead of `react` so
 * elements are created by the host's single React/OpenTUI instance.
 */
export type TuiCreateElement = (
    type: unknown,
    props?: Record<string, unknown> | null,
    ...children: unknown[]
) => unknown;

type TuiRuntimeBridge = {
    createElement: TuiCreateElement;
    useState: (...args: unknown[]) => unknown;
    useEffect: (...args: unknown[]) => unknown;
};

const TUI_RUNTIME_KEY = "__novaTuiRuntime" as const;

function tuiRuntime(): TuiRuntimeBridge | undefined {
    const host = globalThis as Record<string, unknown>;
    const bridge = host[TUI_RUNTIME_KEY];
    return bridge && typeof bridge === "object"
        ? (bridge as TuiRuntimeBridge)
        : undefined;
}

/** Host entry point: install the real React hooks exactly once. */
export function __setTuiRuntime(runtime: {
    createElement: TuiCreateElement;
    useState: (...args: unknown[]) => unknown;
    useEffect: (...args: unknown[]) => unknown;
}): void {
    const host = globalThis as Record<string, unknown>;
    host[TUI_RUNTIME_KEY] = runtime;
}

/** Create a React/OpenTUI element through the host-installed factory. */
export function createElement(
    type: unknown,
    props?: Record<string, unknown> | null,
    ...children: unknown[]
): unknown {
    const runtime = tuiRuntime();
    if (!runtime) {
        throw new Error(
            "Nova TUI runtime is not installed; plugin code must run through the host loader",
        );
    }
    return runtime.createElement(type, props, ...children);
}

function tuiHooks(): TuiRuntimeBridge {
    const runtime = tuiRuntime();
    if (!runtime) {
        throw new Error(
            "Nova TUI runtime is not installed; plugin code must run through the host loader",
        );
    }
    return runtime;
}

/** Host React `useState`, re-exported so plugins never import `react`. */
export function useState<T>(
    initial: T | (() => T),
): [T, (value: T | ((prev: T) => T)) => void] {
    return tuiHooks().useState(initial) as [
        T,
        (value: T | ((prev: T) => T)) => void,
    ];
}

/** Host React `useEffect`, re-exported so plugins never import `react`. */
export function useEffect(
    effect: () => void | (() => void),
    deps?: readonly unknown[],
): void {
    tuiHooks().useEffect(effect, deps);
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
export const TUI_COMPONENT_CATALOG = ["task-board"] as const;
export type TuiComponentKind = (typeof TUI_COMPONENT_CATALOG)[number];

/** Slots a TUI plugin may claim via code entrypoints. */
export type TuiSlot =
    | "sidebar-panel"
    | "composer-above"
    | "side-panel"
    | "home_logo";

/** Descriptor input mirroring the GUI panel contribution shape. */
export type TuiPanelContribution = {
    id: string;
    slot: TuiSlot;
    order?: number;
    kind: string;
    props?: Record<string, unknown>;
    data?: Record<string, unknown>;
    actions?: Record<string, unknown>;
};

/** Runtime API handed to a TUI plugin `setup(ctx)` entrypoint by the host. */
export type TuiPluginContext = {
    pluginId: string;
    /** Current TUI session id; plugins read it at render/setup time. */
    getCurrentSessionId(): string | null;
    options: Record<string, unknown>;
    slots: {
        register(
            slot: TuiSlot,
            render: (
                ctx: TuiPanelSlotContext & { dispose: () => void },
            ) => unknown,
            opts?: { order?: number; id?: string },
        ): { dispose(): void };
    };
    toast: { show(message: string): void };
    subscribeFrames(handler: (frame: unknown) => void): {
        dispose(): void;
    };
    /**
     * GET a plugin-relative route (session_id appended automatically).
     * Resolves to a minimal Response-shaped shim; `ok` is false on failure.
     */
    fetchPluginRoute(
        route: string,
        init?: RequestInit,
    ): Promise<{
        ok: boolean;
        status: number;
        json(): Promise<unknown>;
        text(): Promise<string>;
    }>;
};

/** Code-entrypoint module shape loaded by the TUI host. */
export type TuiPluginModule = {
    setup?(
        ctx: TuiPluginContext,
    ):
        | void
        | { dispose(): void }
        | Promise<void | { dispose(): void }>;
};

/** Identity helper giving `setup(ctx)` plugins their inferred context type. */
export const defineTuiPlugin = <T extends TuiPluginModule>(m: T): T => m;
