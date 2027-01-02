/**
 * GUI code entrypoints for plugins: load the served JS module, run its
 * `setup(ctx)`, and collect the panels it registers into the same descriptor
 * pipeline the host catalog uses (see plugin-contributions.tsx).
 *
 * Module resolution: `mod.default?.setup ?? mod.setup ?? mod.default` (a
 * function default is used as setup itself). A plugin whose entrypoint URL
 * disappears or changes between contribution refreshes is disposed (setup
 * disposer plus panel registrations) before any replacement loads. Failures
 * are isolated per plugin: one bad entrypoint never blocks the others.
 */
import {
    GUI_RIGHT_PANEL_SLOT,
    __setGuiRuntime,
} from "@nova/gui-sdk";
import type { GuiPluginContext } from "@nova/gui-sdk";
import {
    createElement as hostCreateElement,
    useEffect as hostUseEffect,
    useState as hostUseState,
    type ReactNode,
} from "react";

import { useConversationStore } from "../stores/conversation-store";
import {
    usePluginData,
    usePluginFrameStore,
} from "../stores/plugin-frame-store";
import type {
    NovaPluginContribution,
    NovaPluginContributionAction,
    NovaPluginContributionData,
} from "../types/nova";
import { apiFetch } from "./nova-api";
import { pluginProxyPath } from "./plugin-data";

/** Panel descriptor accepted by `ctx.panels.register` (no plugin/client). */
export type GuiCodePanelInput = {
    id: string;
    slot?: string;
    order?: number;
    kind?: string;
    props?: Record<string, unknown>;
    data?: NovaPluginContributionData | Record<string, unknown>;
    actions?: NovaPluginContributionAction[] | unknown;
    /** Optional renderer factory; absent panels fall back to catalog kinds. */
    render?: (ctx: { sessionId: string | null }) => ReactNode;
};

/** A code-registered panel, in descriptor shape plus its render factory. */
export type RegisteredCodePanel = NovaPluginContribution & {
    render?: (ctx: { sessionId: string | null }) => ReactNode;
    code?: (ctx: { sessionId: string | null }) => ReactNode;
};

export type GuiCodeImporter = (url: string) => Promise<unknown>;

type SetupFn = (
    ctx: GuiPluginContext,
) => void | { dispose(): void } | Promise<void | { dispose(): void }>;

type LoadedEntrypoint = {
    pluginId: string;
    url: string;
    setupDispose?: () => void;
    panels: Map<string, RegisteredCodePanel>;
    panelDisposers: Map<string, () => void>;
    frameUnsubscribes: Array<() => void>;
};

const loaded = new Map<string, LoadedEntrypoint>();
const listeners = new Set<() => void>();
let panelsSnapshot: RegisteredCodePanel[] = [];
// Serialize loads so a refresh arriving mid-load cannot double-run a setup.
let loadQueue: Promise<void> = Promise.resolve();

function isRecord(value: unknown): value is Record<string, unknown> {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function notifyPanelsChanged(): void {
    panelsSnapshot = [...loaded.values()].flatMap((entry) =>
        [...entry.panels.values()],
    );
    for (const listener of listeners) listener();
}

/** Panels registered by plugin code entrypoints, in registration order. */
export function getCodePanels(): RegisteredCodePanel[] {
    return panelsSnapshot;
}

/** Subscribe to code-panel registrations changing; returns an unsubscribe. */
export function subscribeCodePanels(listener: () => void): () => void {
    listeners.add(listener);
    return () => {
        listeners.delete(listener);
    };
}

function normalizeData(
    value: unknown,
): NovaPluginContributionData | undefined {
    if (!isRecord(value) || typeof value.route !== "string" || value.route === "") {
        return undefined;
    }
    return {
        route: value.route,
        ...(typeof value.refresh_on === "string"
            ? { refresh_on: value.refresh_on }
            : {}),
    };
}

function normalizeActions(
    value: unknown,
): NovaPluginContributionAction[] | undefined {
    return Array.isArray(value)
        ? (value as NovaPluginContributionAction[])
        : undefined;
}

function removePanel(entry: LoadedEntrypoint, panelId: string): void {
    if (!entry.panels.delete(panelId)) return;
    entry.panelDisposers.delete(panelId);
    notifyPanelsChanged();
}

function buildContext(
    entry: LoadedEntrypoint,
    options: Record<string, unknown>,
): GuiPluginContext {
    const pluginId = entry.pluginId;
    const ctx: GuiPluginContext = {
        pluginId,
        getCurrentSessionId: () =>
            useConversationStore.getState().currentThreadId || null,
        options,
        panels: {
            register(panel) {
                const noop = { dispose(): void {} };
                if (loaded.get(pluginId) !== entry) {
                    console.warn(
                        `plugin ${pluginId} tried to register a panel after its entrypoint was disposed`,
                    );
                    return noop;
                }
                if (
                    !isRecord(panel) ||
                    typeof panel.id !== "string" ||
                    panel.id === ""
                ) {
                    console.warn(
                        `plugin ${pluginId} registered a panel without an id; ignoring`,
                    );
                    return noop;
                }
                // Host accepts the wider descriptor shape: optional slot/kind
                // and a `render` factory the SDK type does not declare.
                const input = panel as GuiCodePanelInput;
                const renderFn =
                    typeof input.render === "function" ? input.render : undefined;
                const codePanel: RegisteredCodePanel = {
                    plugin: pluginId,
                    id: input.id,
                    client: "both",
                    slot:
                        typeof input.slot === "string" && input.slot !== ""
                            ? input.slot
                            : GUI_RIGHT_PANEL_SLOT,
                    order: typeof input.order === "number" ? input.order : 100,
                    kind:
                        typeof input.kind === "string" && input.kind !== ""
                            ? input.kind
                            : "code",
                    props: isRecord(input.props) ? input.props : undefined,
                    data: normalizeData(input.data),
                    actions: normalizeActions(input.actions),
                    ...(renderFn ? { render: renderFn, code: renderFn } : {}),
                };
                entry.panels.set(input.id, codePanel);
                entry.panelDisposers.set(input.id, () =>
                    removePanel(entry, input.id),
                );
                notifyPanelsChanged();
                return {
                    dispose() {
                        removePanel(entry, input.id);
                    },
                };
            },
        },
        // A hook by design: plugin components call it under rules-of-hooks.
        data: ((pluginIdArg: string, kind: string, sessionId?: string | null) =>
            usePluginData(pluginIdArg, kind, sessionId ?? null)) as GuiPluginContext["data"],
        // No auto session_id: plugin code composes its own query string.
        fetchPluginRoute: (route, init) =>
            apiFetch(pluginProxyPath(pluginId, route), init),
        subscribeFrames: (handler) => {
            const unsubscribe = usePluginFrameStore.subscribe(
                (state, prev) => {
                    for (const key of Object.keys(state.seqByKey)) {
                        if (state.seqByKey[key] === prev.seqByKey[key]) {
                            continue;
                        }
                        const parts = key.split("::");
                        if (parts.length < 2) continue;
                        try {
                            handler({
                                plugin_id: parts[0],
                                kind: parts[1],
                                session_id: parts.slice(2).join("::") || null,
                                data: state.dataByKey[key],
                            });
                        } catch (err) {
                            console.error(
                                `plugin ${pluginId} frame handler failed`,
                                err,
                            );
                        }
                    }
                },
            );
            entry.frameUnsubscribes.push(unsubscribe);
            return { dispose: unsubscribe };
        },
    };
    return ctx;
}

function teardown(entry: LoadedEntrypoint): void {
    for (const unsubscribe of entry.frameUnsubscribes.splice(0)) {
        unsubscribe();
    }
    for (const disposePanel of [...entry.panelDisposers.values()]) {
        disposePanel();
    }
    entry.panelDisposers.clear();
    entry.panels.clear();
    try {
        entry.setupDispose?.();
    } catch (err) {
        console.error(
            `plugin ${entry.pluginId} gui entrypoint dispose failed`,
            err,
        );
    }
}

function disposeEntrypoint(pluginId: string): void {
    const entry = loaded.get(pluginId);
    if (!entry) return;
    loaded.delete(pluginId);
    teardown(entry);
    notifyPanelsChanged();
}

/** Remove one code-registered panel; returns false when it was not present. */
export function disposeCodePanel(pluginId: string, panelId: string): boolean {
    const entry = loaded.get(pluginId);
    if (!entry?.panels.has(panelId)) return false;
    removePanel(entry, panelId);
    return true;
}

/** Dispose every loaded entrypoint (used on host panel unmount). */
export function disposeAllGuiCodeEntrypoints(): void {
    for (const pluginId of [...loaded.keys()]) {
        disposeEntrypoint(pluginId);
    }
}

function resolveSetup(mod: unknown): SetupFn | null {
    if (typeof mod === "function") return mod as SetupFn;
    if (!isRecord(mod)) return null;
    const fallback = mod.default;
    if (isRecord(fallback) && typeof fallback.setup === "function") {
        return fallback.setup as SetupFn;
    }
    if (typeof mod.setup === "function") return mod.setup as SetupFn;
    if (typeof fallback === "function") return fallback as SetupFn;
    return null;
}

const defaultImporter: GuiCodeImporter = (url) =>
    import(/* @vite-ignore */ url);

async function loadEntrypoints(
    items: NovaPluginContribution[],
    importer: GuiCodeImporter,
): Promise<void> {
    __setGuiRuntime({
        createElement: hostCreateElement as never,
        useState: hostUseState as never,
        useEffect: hostUseEffect as never,
    });
    const desired = new Map<
        string,
        { url: string; options: Record<string, unknown> }
    >();
    for (const item of items) {
        const url = item?.entrypoints?.gui;
        if (
            typeof item?.plugin !== "string" ||
            item.plugin === "" ||
            typeof url !== "string" ||
            url === "" ||
            desired.has(item.plugin)
        ) {
            continue;
        }
        desired.set(item.plugin, { url, options: item.options ?? {} });
    }

    for (const [pluginId, entry] of [...loaded]) {
        const want = desired.get(pluginId);
        if (!want || want.url !== entry.url) {
            disposeEntrypoint(pluginId);
        }
    }

    for (const [pluginId, want] of desired) {
        if (loaded.has(pluginId)) continue;
        const entry: LoadedEntrypoint = {
            pluginId,
            url: want.url,
            panels: new Map(),
            panelDisposers: new Map(),
            frameUnsubscribes: [],
        };
        loaded.set(pluginId, entry);

        let mod: unknown;
        try {
            mod = await importer(want.url);
        } catch (err) {
            loaded.delete(pluginId);
            console.error(
                `plugin ${pluginId} gui entrypoint failed to load (${want.url})`,
                err,
            );
            continue;
        }

        const setup = resolveSetup(mod);
        if (!setup) {
            console.warn(
                `plugin ${pluginId} gui entrypoint ${want.url} exports no setup; skipping`,
            );
            continue;
        }

        try {
            const result = await setup(buildContext(entry, want.options));
            if (
                loaded.get(pluginId) === entry &&
                isRecord(result) &&
                typeof result.dispose === "function"
            ) {
                entry.setupDispose = () => {
                    (result as { dispose(): void }).dispose();
                };
            }
        } catch (err) {
            console.error(
                `plugin ${pluginId} gui entrypoint setup failed`,
                err,
            );
            disposeEntrypoint(pluginId);
        }
    }
}

/**
 * Load gui entrypoints for the given contribution items, once per plugin+URL.
 *
 * On each call, entrypoints whose URL disappeared or changed since the last
 * call are disposed first. `importer` is injectable for tests; the default
 * is a plain dynamic import of the served URL.
 */
export function loadGuiCodeEntrypoints(
    items: NovaPluginContribution[],
    importer: GuiCodeImporter = defaultImporter,
): Promise<void> {
    loadQueue = loadQueue.then(() => loadEntrypoints(items, importer));
    return loadQueue;
}
