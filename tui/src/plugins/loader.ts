/** Load TUI plugins listed in $NOVA_HOME/tui.json, isolating failures per plugin. */
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { useToastStore } from "../stores/toast-store.ts";
import { registerDisposer, registerSlot } from "./registry.ts";
import type { TuiPlugin, TuiPluginApi, TuiSlotMap } from "./types.ts";

export type LoadTuiPluginsOptions = {
    configPath?: string;
    tuiRoot?: string;
};

export type LoadTuiPluginsResult = {
    loaded: string[];
    errors: string[];
};

/** $NOVA_HOME, resolved at call time so tests can redirect it. */
function novaHome(): string {
    return process.env.NOVA_HOME || join(homedir(), ".nova");
}

function messageOf(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

function makeApi(pluginId: string): TuiPluginApi {
    return {
        slots: {
            register: ({ slots: registrations }, options) => {
                if (
                    registrations === null ||
                    typeof registrations !== "object"
                ) {
                    throw new TypeError("slots.register: expected an object");
                }
                for (const [name, renderer] of Object.entries(
                    registrations,
                )) {
                    if (typeof renderer !== "function") {
                        throw new TypeError(
                            `slots.register: renderer for "${name}" is not a function`,
                        );
                    }
                    registerSlot(name as keyof TuiSlotMap, renderer as never, {
                        pluginId,
                        id: options?.id,
                        order: options?.order,
                    });
                }
            },
        },
        lifecycle: {
            onDispose: (callback) => registerDisposer(callback),
        },
        ui: {
            toast: (message) => useToastStore.getState().show(message),
        },
    };
}

/** Plugin entries from parsed config, or a reason it is not usable. */
function entriesOf(parsed: unknown): unknown[] | string {
    if (Array.isArray(parsed)) {
        return parsed;
    }
    if (parsed !== null && typeof parsed === "object") {
        // No `plugin` key: the file only configures other TUI options
        // (e.g. `statusline`), so there is simply nothing to load.
        if (!("plugin" in parsed)) {
            return [];
        }
        const plugin = (parsed as { plugin?: unknown }).plugin;
        if (Array.isArray(plugin)) {
            return plugin;
        }
        return 'expected {"plugin": [...]} or a top-level array';
    }
    return 'expected {"plugin": [...]} or a top-level array';
}

/** Split one config entry into its path and options, if well-formed. */
function parseEntry(entry: unknown): { path: string; options?: unknown } | null {
    if (typeof entry === "string" && entry) {
        return { path: entry };
    }
    if (
        Array.isArray(entry) &&
        typeof entry[0] === "string" &&
        entry[0]
    ) {
        return { path: entry[0], options: entry[1] };
    }
    return null;
}

/**
 * Load every plugin named by the TUI config.

 * A missing config is the normal no-plugin case. Each plugin is isolated:
 * a bad path, import, shape, or `tui()` call is recorded in `errors` and
 * loading continues with the next entry.
 */
export async function loadTuiPlugins(
    opts: LoadTuiPluginsOptions = {},
): Promise<LoadTuiPluginsResult> {
    const configPath = opts.configPath ?? join(novaHome(), "tui.json");
    // In dev the loader runs from tui/src/plugins; in the built bundle it runs
    // from tui/dist; `nova tui` also starts with cwd = the tui package root.
    // Try all of them when no explicit root is given so `./plugins/...` works
    // in every launch mode.
    const tuiRoots = opts.tuiRoot
        ? [opts.tuiRoot]
        : [
              resolve(import.meta.dir, "..", ".."),
              resolve(import.meta.dir, ".."),
              process.cwd(),
          ];
    const loaded: string[] = [];
    const errors: string[] = [];

    if (!existsSync(configPath)) {
        return { loaded, errors };
    }

    let entries: unknown[] | string;
    try {
        entries = entriesOf(JSON.parse(readFileSync(configPath, "utf-8")));
    } catch (error: unknown) {
        return {
            loaded,
            errors: [`${configPath}: ${messageOf(error)}`],
        };
    }
    if (typeof entries === "string") {
        return { loaded, errors: [`${configPath}: ${entries}`] };
    }

    if (entries.length > 0) {
        // Compat fallback: server contributions are the primary discovery
        // source now; the tui.json path list goes away after one version.
        console.info(
            "[tui plugin] tui.json plugin paths are deprecated in favour " +
                "of server contributions; loading them as a compatibility fallback",
        );
    }

    for (const entry of entries) {
        const parsed = parseEntry(entry);
        if (!parsed) {
            const problem = `${configPath}: invalid plugin entry ${JSON.stringify(entry) ?? String(entry)}`;
            errors.push(problem);
            console.error(`[tui plugin] ${problem}`);
            continue;
        }

        let resolved: string | undefined;
        if (isAbsolute(parsed.path)) {
            resolved = parsed.path;
        } else {
            const candidates = [
                resolve(dirname(configPath), parsed.path),
                ...tuiRoots.map((root) => resolve(root, parsed.path)),
            ];
            resolved = candidates.find((candidate) => existsSync(candidate));
        }
        if (!resolved || !existsSync(resolved)) {
            const problem = `${parsed.path}: plugin file not found`;
            errors.push(problem);
            console.error(`[tui plugin] ${problem}`);
            continue;
        }

        try {
            const mod = (await import(pathToFileURL(resolved).href)) as {
                default?: unknown;
            };
            const plugin = mod.default as Partial<TuiPlugin> | undefined;
            if (
                !plugin ||
                typeof plugin.id !== "string" ||
                !plugin.id.trim() ||
                typeof plugin.tui !== "function"
            ) {
                throw new TypeError(
                    "expected a default export { id: string, tui(api, options) }",
                );
            }
            await plugin.tui(makeApi(plugin.id), parsed.options);
            loaded.push(plugin.id);
        } catch (error: unknown) {
            const problem = `${parsed.path} (${resolved}): ${messageOf(error)}`;
            errors.push(problem);
            console.error(`[tui plugin] ${problem}`);
        }
    }

    return { loaded, errors };
}
