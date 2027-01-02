/** Load per-plugin TUI code entrypoints (setup(ctx)) from server contributions.
 *
 *  The backend surfaces an absolute local `entrypoints.tuiPath` inside
 *  `$NOVA_HOME/plugins/<plugin>/...`; this loader re-validates containment
 *  before importing the file in-process, mirroring plugins/loader.ts failure
 *  isolation. The legacy `{ id, tui(api, options) }` module shape is adapted
 *  onto the same ctx primitives. Refresh diffs by plugin + resolved path:
 *  removed/changed plugins are disposed, unchanged ones stay loaded.
 */
import {
    existsSync,
    lstatSync,
    mkdirSync,
    readlinkSync,
    symlinkSync,
    unlinkSync,
} from "node:fs";
import { createRequire } from "node:module";
import { homedir } from "node:os";
import { join, resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";

import {
    createElement as hostCreateElement,
    useEffect as hostUseEffect,
    useState as hostUseState,
} from "react";

import { __setTuiRuntime } from "@nova/tui-sdk";
import type {
    TuiPluginContext,
    TuiSlot,
} from "@nova/tui-sdk";

import { request } from "../api/client.ts";
import { pluginRoute } from "./plugin-data.ts";

import { registerDisposer, registerSlot } from "../plugins/registry.ts";
import { getChatState } from "../stores/chat-store.ts";
import type {
    TuiPanelSlotContext,
    TuiPluginApi,
} from "../plugins/types.ts";
import {
    parsePluginFrame,
    usePluginFrameStore,
    type PluginFrame,
} from "../stores/plugin-frame-store.ts";
import { useToastStore } from "../stores/toast-store.ts";

/** Minimal structural view of a contribution item carrying an entrypoint. */
export type CodeEntrypointItem = {
    plugin: string;
    entrypoints?: { gui?: string; tui?: string; tuiPath?: string };
};

export type LoadCodeEntrypointsOptions = {
    /** Overrides $NOVA_HOME for containment checks (tests). */
    novaHome?: string;
};

export type LoadCodeEntrypointsResult = {
    loaded: string[];
    errors: string[];
};

type LoadedCodePlugin = {
    tuiPath: string;
    disposers: Array<() => void>;
};

const SLOT_KINDS = new Set<string>([
    "sidebar-panel",
    "composer-above",
    "home_logo",
]);

const loadedCodePlugins = new Map<string, LoadedCodePlugin>();

function novaHome(opts?: LoadCodeEntrypointsOptions): string {
    return opts?.novaHome || process.env.NOVA_HOME || join(homedir(), ".nova");
}

function messageOf(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

function disposeDisposers(disposers: Array<() => void>): void {
    for (const dispose of [...disposers].reverse()) {
        try {
            dispose();
        } catch (error: unknown) {
            console.warn(
                `[tui plugin] disposer failed: ${messageOf(error)}`,
            );
        }
    }
    disposers.length = 0;
}

/** Rebuild an applied frame from its store key, or null when malformed. */
function frameFromKey(key: string, data: unknown): PluginFrame | null {
    const parts = key.split("::");
    if (parts.length < 2 || !parts[0] || !parts[1]) return null;
    return parsePluginFrame({
        plugin_id: parts[0],
        kind: parts[1],
        session_id: parts.slice(2).join("::") || null,
        data,
    });
}

function makeCtx(
    pluginId: string,
    disposers: Array<() => void>,
): TuiPluginContext {
    return {
        pluginId,
        getCurrentSessionId: () => getChatState().sessionId,
        options: {},
        slots: {
            register: (slot, render, opts) => {
                const mapped = slot === "side-panel" ? "sidebar-panel" : slot;
                if (!SLOT_KINDS.has(mapped)) {
                    console.error(
                        `[tui plugin] ${pluginId}: unknown slot "${slot}"`,
                    );
                    return { dispose: () => {} };
                }
                if (typeof render !== "function") {
                    throw new TypeError(
                        `slots.register: renderer for "${slot}" is not a function`,
                    );
                }
                let unregister: () => void = () => {};
                const dispose = () => unregister();
                const wrapped = (slotContext: TuiPanelSlotContext) =>
                    render({ ...slotContext, dispose });
                unregister = registerSlot(mapped as never, wrapped as never, {
                    pluginId,
                    id: opts?.id,
                    order: opts?.order,
                });
                disposers.push(unregister);
                return { dispose };
            },
        },
        toast: {
            show: (message) => useToastStore.getState().show(message),
        },
        fetchPluginRoute: async (route, init) => {
            const path = pluginRoute(
                pluginId,
                route,
                getChatState().sessionId,
            );
            try {
                const data = await request<unknown>(path, init);
                return {
                    ok: true,
                    status: 200,
                    json: async () => data,
                    text: async () => JSON.stringify(data),
                };
            } catch (error: unknown) {
                const message = messageOf(error);
                return {
                    ok: false,
                    status: 0,
                    json: async () => {
                        throw new Error(message);
                    },
                    text: async () => message,
                };
            }
        },
        subscribeFrames: (handler) => {
            if (typeof handler !== "function") {
                throw new TypeError("subscribeFrames: handler is not a function");
            }
            const unsubscribe = usePluginFrameStore.subscribe(
                (state, prev) => {
                    for (const key of Object.keys(state.seqByKey)) {
                        if (state.seqByKey[key] === prev.seqByKey[key]) {
                            continue;
                        }
                        const frame = frameFromKey(key, state.dataByKey[key]);
                        if (!frame) continue;
                        try {
                            handler(frame);
                        } catch (error: unknown) {
                            console.error(
                                `[tui plugin] ${pluginId} frame handler failed: ${messageOf(error)}`,
                            );
                        }
                    }
                },
            );
            disposers.push(unsubscribe);
            return { dispose: unsubscribe };
        },
    };
}

/** Legacy `{ id, tui(api, options) }` api built from ctx primitives. */
export function makeLegacyApi(
    ctx: TuiPluginContext,
    track: (dispose: () => void) => void,
): TuiPluginApi {
    return {
        slots: {
            register: ({ slots: registrations }, options) => {
                if (
                    registrations === null ||
                    typeof registrations !== "object"
                ) {
                    throw new TypeError("slots.register: expected an object");
                }
                for (const [name, renderer] of Object.entries(registrations)) {
                    if (typeof renderer !== "function") {
                        throw new TypeError(
                            `slots.register: renderer for "${name}" is not a function`,
                        );
                    }
                    ctx.slots.register(name as TuiSlot, renderer as never, options);
                }
            },
        },
        lifecycle: {
            onDispose: (callback) => {
                let ran = false;
                const once = () => {
                    if (ran) return;
                    ran = true;
                    callback();
                };
                track(once);
                registerDisposer(once);
            },
        },
        ui: {
            toast: (message) => ctx.toast.show(message),
        },
    };
}

type SetupRunner = (ctx: TuiPluginContext) => unknown;

/** Resolve setup (default.setup, then named setup, then legacy default.tui). */
function resolveSetup(
    mod: Record<string, unknown>,
    ctx: TuiPluginContext,
    disposers: Array<() => void>,
): (() => unknown) | undefined {
    const def = mod.default as Record<string, unknown> | undefined;
    if (def !== null && typeof def === "object") {
        if (typeof def.setup === "function") {
            const setup = def.setup as SetupRunner;
            return () => setup.call(def, ctx);
        }
    }
    if (typeof mod.setup === "function") {
        const setup = mod.setup as SetupRunner;
        return () => setup(ctx);
    }
    if (def !== null && typeof def === "object" && typeof def.tui === "function") {
        const tui = def.tui as (api: TuiPluginApi, options?: unknown) => unknown;
        const api = makeLegacyApi(ctx, (dispose) => disposers.push(dispose));
        return () => tui.call(def, api, {});
    }
    return undefined;
}

/**
 * Link the host `@nova/tui-sdk` package into `$NOVA_HOME/node_modules`.
 *
 * Plugin files live under `$NOVA_HOME/plugins/<id>/`, so Bun's walk-up
 * resolution finds the SDK there — the same instance this host loaded,
 * never a plugin-vendored copy. Bun.plugin onResolve does not fire for
 * importers outside the host project root, hence the symlink.
 */
function ensureSdkLink(home: string): void {
    try {
        const entry = createRequire(import.meta.url).resolve("@nova/tui-sdk");
        const packageDir = resolve(entry, "..", "..");
        const scopeDir = join(home, "node_modules", "@nova");
        const linkPath = join(scopeDir, "tui-sdk");
        mkdirSync(scopeDir, { recursive: true });
        if (existsSync(linkPath)) {
            const stat = lstatSync(linkPath);
            if (stat.isSymbolicLink()) {
                const target = resolve(scopeDir, readlinkSync(linkPath));
                if (target === packageDir) return;
                unlinkSync(linkPath);
            } else {
                console.error(
                    `[tui plugin] ${linkPath} exists and is not a symlink; leaving it`,
                );
                return;
            }
        }
        symlinkSync(packageDir, linkPath, "dir");
    } catch (error: unknown) {
        console.error(
            `[tui plugin] failed to link @nova/tui-sdk into ${home}: ${messageOf(error)}`,
        );
    }
}

function installTuiRuntime(home: string): void {
    __setTuiRuntime({
        createElement: hostCreateElement as never,
        useState: hostUseState as never,
        useEffect: hostUseEffect as never,
    });
    ensureSdkLink(home);
}

async function syncCodeEntrypoints(
    items: CodeEntrypointItem[],
    opts: LoadCodeEntrypointsOptions | undefined,
    resetAll: boolean,
): Promise<LoadCodeEntrypointsResult> {
    installTuiRuntime(novaHome(opts));
    const loadedNow: string[] = [];
    const errors: string[] = [];
    const pluginsRoot = resolve(novaHome(opts), "plugins");
    const desired = new Map<string, string>();

    for (const item of items) {
        const pluginId = item?.plugin;
        const rawPath = item?.entrypoints?.tuiPath;
        if (
            typeof pluginId !== "string" ||
            !pluginId ||
            typeof rawPath !== "string" ||
            !rawPath ||
            desired.has(pluginId)
        ) {
            continue;
        }
        const resolved = resolve(rawPath);
        if (resolved !== pluginsRoot && !resolved.startsWith(pluginsRoot + sep)) {
            const problem = `${pluginId}: tuiPath "${resolved}" is outside ${pluginsRoot}`;
            errors.push(problem);
            console.error(`[tui plugin] ${problem}`);
            continue;
        }
        desired.set(pluginId, resolved);
    }

    for (const [pluginId, entry] of [...loadedCodePlugins]) {
        if (
            resetAll ||
            !desired.has(pluginId) ||
            desired.get(pluginId) !== entry.tuiPath
        ) {
            disposeDisposers(entry.disposers);
            loadedCodePlugins.delete(pluginId);
        }
    }

    for (const [pluginId, tuiPath] of desired) {
        if (loadedCodePlugins.has(pluginId)) continue;
        const disposers: Array<() => void> = [];
        try {
            const mod = (await import(
                pathToFileURL(tuiPath).href
            )) as Record<string, unknown>;
            const ctx = makeCtx(pluginId, disposers);
            const setup = resolveSetup(mod, ctx, disposers);
            if (!setup) {
                throw new TypeError(
                    "expected a module with setup(ctx) or legacy default { id, tui(api, options) }",
                );
            }
            const result = await setup();
            if (
                result !== null &&
                typeof result === "object" &&
                typeof (result as { dispose?: unknown }).dispose === "function"
            ) {
                const dispose = (result as { dispose: () => void }).dispose;
                disposers.push(() => dispose.call(result));
            }
            loadedCodePlugins.set(pluginId, { tuiPath, disposers });
            loadedNow.push(pluginId);
        } catch (error: unknown) {
            disposeDisposers(disposers);
            const problem = `${pluginId} (${tuiPath}): ${messageOf(error)}`;
            errors.push(problem);
            console.error(`[tui plugin] ${problem}`);
        }
    }

    return { loaded: loadedNow, errors };
}

// Serialize load/refresh so burst contributions-changed frames cannot
// interleave a dispose with the load that follows it.
let queue: Promise<unknown> = Promise.resolve();

function enqueue(
    task: () => Promise<LoadCodeEntrypointsResult>,
): Promise<LoadCodeEntrypointsResult> {
    const run = queue.then(task, task);
    queue = run.then(
        () => undefined,
        () => undefined,
    );
    return run;
}

/**
 * Load every plugin code entrypoint named by *items* from scratch.
 *
 * Previously loaded code plugins are disposed first. Each plugin is
 * isolated: containment, import, shape, and setup failures are logged,
 * recorded in `errors`, and loading continues with the next plugin.
 */
export function loadCodeEntrypoints(
    items: CodeEntrypointItem[],
    opts?: LoadCodeEntrypointsOptions,
): Promise<LoadCodeEntrypointsResult> {
    return enqueue(() => syncCodeEntrypoints(items, opts, true));
}

/**
 * Diff *items* against the loaded code plugins by plugin + resolved path:
 * removed/changed plugins are disposed, new ones loaded, unchanged kept.
 */
export function refreshCodeEntrypoints(
    items: CodeEntrypointItem[],
    opts?: LoadCodeEntrypointsOptions,
): Promise<LoadCodeEntrypointsResult> {
    return enqueue(() => syncCodeEntrypoints(items, opts, false));
}

/** Dispose every loaded code plugin (host shutdown/tests). */
export function disposeCodeEntrypoints(): void {
    for (const entry of loadedCodePlugins.values()) {
        disposeDisposers(entry.disposers);
    }
    loadedCodePlugins.clear();
}
