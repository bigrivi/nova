/** Persisted session tabs, mirroring opencode: one file, one list per cwd.
 *
 *  Only tabs the user left open are stored; drafts (no session id) are not.
 *  The file is rewritten on every tab-list change, so an exit is always safe.
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { useTabStore, type SessionTab } from "../stores/tab-store.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { clearDraft } from "./composer-drafts.ts";
import { WORKSPACE_DIR } from "../workspace.ts";

type PersistedView = {
    sessionId: string;
    agentKey: string;
    title: string;
};

type PersistedTab = {
    sessionId: string;
    title: string;
    viewStack?: PersistedView[];
};
type CwdEntry = { tabs?: PersistedTab[] };
type TabFile = {
    version?: number;
    /** Whether the tab strip is shown; false is single-view mode. */
    enabled?: boolean;
    cwd?: Record<string, CwdEntry>;
};

/** $NOVA_HOME/tui-tabs.json, resolved at call time so tests can redirect it. */
export function tabsPath(): string {
    return join(
        process.env.NOVA_HOME || join(homedir(), ".nova"),
        "tui-tabs.json",
    );
}

/** Whether tab mode is enabled; a file without the flag means enabled. */
export function loadEnabled(): boolean {
    return readFile().enabled !== false;
}

/** The workspace key used in the file. Absolute, so `nova` from a symlink and
 *  from its target do not become two sets. */
export function tabsCwdKey(): string {
    return resolve(WORKSPACE_DIR);
}

function readFile(): TabFile {
    try {
        const parsed = JSON.parse(readFileSync(tabsPath(), "utf-8")) as unknown;
        if (
            parsed !== null &&
            typeof parsed === "object" &&
            !Array.isArray(parsed)
        ) {
            return parsed as TabFile;
        }
    } catch {
        // Missing or malformed file: start with no tabs.
    }
    return { enabled: true, cwd: {} };
}

function sanitizeStack(value: unknown, current: string): PersistedView[] {
    if (!Array.isArray(value)) return [];
    const out: PersistedView[] = [];
    for (const item of value) {
        if (item === null || typeof item !== "object") continue;
        const record = item as {
            sessionId?: unknown;
            agentKey?: unknown;
            title?: unknown;
        };
        const sessionId =
            typeof record.sessionId === "string"
                ? record.sessionId.trim()
                : "";
        if (!sessionId || sessionId === current) continue;
        if (out.some((entry) => entry.sessionId === sessionId)) continue;
        out.push({
            sessionId,
            agentKey:
                typeof record.agentKey === "string" ? record.agentKey : "",
            title:
                typeof record.title === "string" && record.title.trim()
                    ? record.title.trim()
                    : "Session",
        });
    }
    return out;
}

function sanitize(value: unknown): PersistedTab[] {
    if (!Array.isArray(value)) {
        return [];
    }
    const seen = new Set<string>();
    const tabs: PersistedTab[] = [];
    for (const item of value) {
        if (item === null || typeof item !== "object") {
            continue;
        }
        const record = item as {
            sessionId?: unknown;
            title?: unknown;
            viewStack?: unknown;
        };
        const sessionId =
            typeof record.sessionId === "string"
                ? record.sessionId.trim()
                : "";
        if (!sessionId || seen.has(sessionId)) {
            continue;
        }
        seen.add(sessionId);
        const tab: PersistedTab = {
            sessionId,
            title:
                typeof record.title === "string" && record.title.trim()
                    ? record.title.trim()
                    : "Session",
        };
        const stack = sanitizeStack(record.viewStack, sessionId);
        if (stack.length > 0) tab.viewStack = stack;
        tabs.push(tab);
    }
    return tabs;
}

/** Restored tabs for one workspace, oldest first. */
export function loadTabs(cwd = tabsCwdKey()): PersistedTab[] {
    return sanitize(readFile().cwd?.[resolve(cwd)]?.tabs);
}

/** Replace one workspace's list, preserving every other workspace. */
export function saveTabs(
    cwd: string,
    tabs: readonly SessionTab[],
    enabled: boolean = true,
): void {
    const key = resolve(cwd);
    const persisted = tabs
        .filter((tab) => tab.sessionId !== null)
        .map((tab) => {
            const entry: PersistedTab = {
                sessionId: tab.sessionId!,
                title: tab.title,
            };
            if (tab.viewStack.length > 0) entry.viewStack = tab.viewStack;
            return entry;
        });
    const payload = readFile();
    const cwdMap =
        payload.cwd !== null &&
        typeof payload.cwd === "object" &&
        !Array.isArray(payload.cwd)
            ? payload.cwd
            : {};
    cwdMap[key] = { tabs: sanitize(persisted) };
    // The active session is not stored any more; drop the old field so the
    // file does not keep a value nothing reads.
    for (const entry of Object.values(cwdMap)) {
        delete (entry as Record<string, unknown>).activeSessionId;
    }
    const next: TabFile = { version: 1, ...payload, enabled, cwd: cwdMap };
    try {
        const file = tabsPath();
        mkdirSync(dirname(file), { recursive: true });
        const temporary = `${file}.${process.pid}.tmp`;
        writeFileSync(temporary, JSON.stringify(next));
        renameSync(temporary, file);
    } catch {
        // A failed write must not break the UI.
    }
}

/** Restored session ids, so a later prune only touches startup tabs. */
let restoredSessionIds = new Set<string>();

/** Fill the tab store from disk. Returns how many tabs were restored. */
export function hydrateTabs(cwd = tabsCwdKey()): number {
    useTabStore.getState().setEnabled(loadEnabled());
    const saved = loadTabs(cwd);
    restoredSessionIds = new Set(saved.map((tab) => tab.sessionId));
    useTabStore.getState().hydrate(saved);
    return saved.length;
}

/** Drop restored tabs whose session no longer exists. */
export function pruneRestoredTabs(validSessionIds: Set<string>): void {
    if (restoredSessionIds.size === 0) {
        return;
    }
    const state = useTabStore.getState();
    const dead = state.tabs.filter(
        (tab) =>
            tab.sessionId !== null &&
            restoredSessionIds.has(tab.sessionId) &&
            !validSessionIds.has(tab.sessionId),
    );
    if (dead.length > 0) {
        for (const tab of dead) {
            clearDraft(tab.id);
            useChatStore.getState().remove(tab.id);
        }
        state.removeTabs(dead.map((tab) => tab.id));
    }
    restoredSessionIds.clear();
}

function signature(
    tabs: readonly SessionTab[],
    enabled: boolean,
): string {
    const list = tabs
        .filter((tab) => tab.sessionId !== null)
        .map((tab) => {
            const stack = tab.viewStack
                .map((entry) => `${entry.sessionId}~${entry.agentKey}~${entry.title}`)
                .join(";");
            return `${tab.sessionId}\u0000${tab.title}\u0000${stack}`;
        })
        .join("\u0001");
    return `${list}\u0002${enabled ? "1" : "0"}`;
}

let installed = false;

/** Persist on every change to the saved tab list; returns an uninstall. */
export function installTabPersistence(cwd = tabsCwdKey()): () => void {
    if (installed) {
        return () => {};
    }
    installed = true;
    const key = resolve(cwd);
    let current = signature(
        useTabStore.getState().tabs,
        useTabStore.getState().enabled,
    );
    const unsubscribe = useTabStore.subscribe((state) => {
        const next = signature(state.tabs, state.enabled);
        if (next === current) {
            return;
        }
        current = next;
        saveTabs(key, state.tabs, state.enabled);
    });
    return () => {
        installed = false;
        unsubscribe();
    };
}

/** Test hook: forget module state between suites. */
export function resetTabPersistenceForTest(): void {
    installed = false;
    restoredSessionIds = new Set();
}
