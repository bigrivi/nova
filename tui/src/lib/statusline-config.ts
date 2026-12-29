/** Status bar configuration stored under `statusline` in $NOVA_HOME/tui.json.
 *
 *  Reading never throws: a missing file, bad JSON, or a malformed section
 *  falls back to the defaults. Writing preserves every other top-level key
 *  (including `plugin`) but refuses to overwrite a file that does not parse.
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

export type StatuslineItemId =
    | "agent"
    | "model"
    | "provider"
    | "reasoning"
    | "mode"
    | "subagents"
    | "goal"
    | "loop"
    | "context"
    | "cwd"
    | "branch"
    | "session"
    | "version"
    | "shortcuts";

/** Every item the status bar knows how to render, in documentation order. */
export const ALL_STATUSLINE_ITEMS: readonly StatuslineItemId[] = [
    "agent",
    "model",
    "provider",
    "reasoning",
    "mode",
    "subagents",
    "goal",
    "loop",
    "context",
    "cwd",
    "branch",
    "session",
    "version",
    "shortcuts",
];

/** The layout shipped until this became configurable; `session` and
 *  `version` are opt-in extras and stay off by default. */
export const DEFAULT_STATUSLINE_ITEMS: readonly StatuslineItemId[] = [
    "agent",
    "model",
    "provider",
    "reasoning",
    "mode",
    "subagents",
    "goal",
    "loop",
    "context",
    "cwd",
    "branch",
    "shortcuts",
];

export type StatuslineConfig = {
    enabled: boolean;
    items: StatuslineItemId[];
};

export type StatuslineConfigOptions = {
    configPath?: string;
    homeDir?: string;
};

const ITEM_SET = new Set<string>(ALL_STATUSLINE_ITEMS);

export function isStatuslineItemId(value: unknown): value is StatuslineItemId {
    return typeof value === "string" && ITEM_SET.has(value);
}

/** Keep only known ids, dropping unknowns and repeats but keeping order. */
export function sanitizeStatuslineItems(raw: unknown): StatuslineItemId[] {
    if (!Array.isArray(raw)) return [];
    const seen = new Set<StatuslineItemId>();
    const out: StatuslineItemId[] = [];
    for (const entry of raw) {
        if (isStatuslineItemId(entry) && !seen.has(entry)) {
            seen.add(entry);
            out.push(entry);
        }
    }
    return out;
}

export function defaultStatuslineConfig(): StatuslineConfig {
    return { enabled: true, items: [...DEFAULT_STATUSLINE_ITEMS] };
}

/** Split configured items into the four status-bar slots, preserving order. */
export function resolveStatuslineLayout(items: readonly StatuslineItemId[]): {
    topLeft: StatuslineItemId[];
    topRight: StatuslineItemId[];
    bottomLeft: StatuslineItemId[];
    bottomRight: StatuslineItemId[];
} {
    const layout: ReturnType<typeof resolveStatuslineLayout> = {
        topLeft: [],
        topRight: [],
        bottomLeft: [],
        bottomRight: [],
    };
    const seen = new Set<StatuslineItemId>();
    for (const item of items) {
        if (seen.has(item) || !isStatuslineItemId(item)) continue;
        seen.add(item);
        if (item === "context") {
            layout.topRight.push(item);
        } else if (item === "cwd" || item === "branch") {
            layout.bottomLeft.push(item);
        } else if (item === "shortcuts") {
            layout.bottomRight.push(item);
        } else {
            layout.topLeft.push(item);
        }
    }
    return layout;
}

function configPathOf(opts: StatuslineConfigOptions = {}): string {
    if (opts.configPath) return opts.configPath;
    const home = opts.homeDir || process.env.NOVA_HOME || join(homedir(), ".nova");
    return join(home, "tui.json");
}

/** Effective config from one parsed `statusline` value. */
function configFromValue(value: unknown): StatuslineConfig {
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
        return defaultStatuslineConfig();
    }
    const section = value as { enabled?: unknown; items?: unknown };
    return {
        enabled: typeof section.enabled === "boolean" ? section.enabled : true,
        // An explicit empty array is a choice (hide everything); an absent
        // or non-array value falls back to the defaults.
        items: Array.isArray(section.items)
            ? sanitizeStatuslineItems(section.items)
            : [...DEFAULT_STATUSLINE_ITEMS],
    };
}

/** Read the configured statusline, or the defaults when nothing usable is
 *  there. Never throws and never writes. */
export function loadStatuslineConfig(
    opts: StatuslineConfigOptions = {},
): StatuslineConfig {
    const path = configPathOf(opts);
    if (!existsSync(path)) return defaultStatuslineConfig();
    try {
        const parsed: unknown = JSON.parse(readFileSync(path, "utf-8"));
        if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
            return defaultStatuslineConfig();
        }
        if (!("statusline" in parsed)) return defaultStatuslineConfig();
        return configFromValue((parsed as { statusline?: unknown }).statusline);
    } catch {
        return defaultStatuslineConfig();
    }
}

/** The existing config object to edit, converting the legacy top-level
 *  plugin array to `{"plugin": [...]}`. Returns an error message when the
 *  file exists but cannot be edited safely. */
function readExistingObject(
    path: string,
): { object: Record<string, unknown> } | { error: string } {
    if (!existsSync(path)) return { object: {} };
    let parsed: unknown;
    try {
        parsed = JSON.parse(readFileSync(path, "utf-8"));
    } catch (error: unknown) {
        const detail = error instanceof Error ? error.message : String(error);
        return {
            error: `${path} is not valid JSON (${detail}); not overwriting it`,
        };
    }
    if (Array.isArray(parsed)) return { object: { plugin: parsed } };
    if (parsed !== null && typeof parsed === "object") {
        return { object: parsed as Record<string, unknown> };
    }
    return { error: `${path} does not contain a JSON object; not overwriting it` };
}

function writeObject(path: string, object: Record<string, unknown>): string | null {
    try {
        mkdirSync(dirname(path), { recursive: true });
        writeFileSync(path, `${JSON.stringify(object, null, 2)}\n`, "utf-8");
        return null;
    } catch (error: unknown) {
        return error instanceof Error ? error.message : String(error);
    }
}

/**
 * Merge a patch into the stored `statusline` section.
 *
 * Returns null on success, or an error message the caller can show. A file
 * that fails to parse is left untouched.
 */
export function writeStatuslineConfig(
    patch: { enabled?: boolean; items?: StatuslineItemId[] },
    opts: StatuslineConfigOptions = {},
): string | null {
    const path = configPathOf(opts);
    const existing = readExistingObject(path);
    if ("error" in existing) return existing.error;
    const current = configFromValue(existing.object.statusline);
    const next: StatuslineConfig = {
        enabled: typeof patch.enabled === "boolean" ? patch.enabled : current.enabled,
        items:
            patch.items === undefined
                ? current.items
                : sanitizeStatuslineItems(patch.items),
    };
    existing.object.statusline = next;
    return writeObject(path, existing.object);
}

/** Shorthand for toggling the whole bar. Returns null or an error message. */
export function setStatuslineEnabled(
    enabled: boolean,
    opts: StatuslineConfigOptions = {},
): string | null {
    return writeStatuslineConfig({ enabled }, opts);
}

/** Remove the `statusline` section so the defaults apply again. */
export function resetStatuslineConfig(
    opts: StatuslineConfigOptions = {},
): string | null {
    const path = configPathOf(opts);
    if (!existsSync(path)) return null;
    const existing = readExistingObject(path);
    if ("error" in existing) return existing.error;
    if (!("statusline" in existing.object)) return null;
    delete existing.object.statusline;
    return writeObject(path, existing.object);
}

/** Text for the optional `session` item: the tab title, or the first eight
 *  characters of the session id for an untitled/draft tab. */
export function sessionStatuslineLabel(
    title: string | null | undefined,
    sessionId: string | null | undefined,
): string {
    const trimmed = title?.trim() ?? "";
    if (trimmed && trimmed !== "New session") return trimmed;
    return sessionId ? sessionId.slice(0, 8) : "";
}

/** Text for the optional `version` item, or "" when no version is known. */
export function versionStatuslineLabel(
    version: string | null | undefined,
): string {
    const trimmed = version?.trim().replace(/^v/, "") ?? "";
    return trimmed ? `v${trimmed}` : "";
}
