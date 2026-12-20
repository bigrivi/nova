/** Per-tab composer drafts, kept in memory and persisted per workspace.
 *
 *  Switching chat tabs, or having the composer replaced by an approval or a
 *  question and coming back, must not throw away what was typed. Persisted
 *  drafts are keyed by stable session id (or the single startup draft) rather
 *  than the random runtime tab id, so they survive a restart. Image payloads
 *  are not written to disk; the Composer reloads them from their path on
 *  restore. */
import { resolve } from "node:path";
import type { PastedFile } from "./attachments.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { WORKSPACE_DIR } from "../workspace.ts";
import {
    readJsonObject,
    statePath,
    withWorkspaceEntries,
    workspaceEntries,
    writePrivateJson,
} from "./tui-state-file.ts";

export type ComposerDraft = {
    /** Text without attachment chip labels; chips are rebuilt from `files`. */
    text: string;
    files: PastedFile[];
};

type PersistedDraft = {
    text: string;
    files: { path: string; name: string; kind: PastedFile["kind"] }[];
};

const SAVE_DELAY_MS = 250;

const drafts = new Map<string, ComposerDraft>();
const persisted = new Map<string, ComposerDraft>();
let draftsCwd: string | null = null;
let saveTimer: ReturnType<typeof setTimeout> | null = null;

export function draftsPath(): string {
    return statePath("tui-drafts.json");
}

/** Durable identity of a tab's draft: session id when known, else the single draft slot. */
function stableKey(tabId: string): string {
    const tab = useTabStore.getState().tabs.find((item) => item.id === tabId);
    if (!tab) return `tab:${tabId}`;
    return tab.sessionId ? `session:${tab.sessionId}` : "draft";
}

function sanitizeDraft(value: unknown): ComposerDraft | null {
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
        return null;
    }
    const record = value as { text?: unknown; files?: unknown };
    const text = typeof record.text === "string" ? record.text : "";
    const files: PastedFile[] = [];
    if (Array.isArray(record.files)) {
        for (const item of record.files) {
            if (item === null || typeof item !== "object") continue;
            const file = item as {
                path?: unknown;
                name?: unknown;
                kind?: unknown;
            };
            if (typeof file.path !== "string" || !file.path) continue;
            if (file.kind !== "file" && file.kind !== "image") continue;
            const fallback = file.path.split(/[\\/]/).filter(Boolean).pop();
            const name =
                typeof file.name === "string" && file.name.trim()
                    ? file.name
                    : (fallback ?? file.path);
            files.push({ path: file.path, name, kind: file.kind });
        }
    }
    if (!text.trim() && files.length === 0) return null;
    return { text, files };
}

function persistedCopy(draft: ComposerDraft): ComposerDraft {
    // Image data URLs live only in memory; reload them from disk on restore.
    return {
        text: draft.text,
        files: draft.files.map((file) => ({
            path: file.path,
            name: file.name,
            kind: file.kind,
        })),
    };
}

function readWorkspace(cwd: string): Map<string, ComposerDraft> {
    const out = new Map<string, ComposerDraft>();
    const entries = workspaceEntries(readJsonObject(draftsPath()), resolve(cwd));
    if (
        entries === undefined ||
        entries === null ||
        typeof entries !== "object" ||
        Array.isArray(entries)
    ) {
        return out;
    }
    for (const [key, value] of Object.entries(
        entries as Record<string, unknown>,
    )) {
        const draft = sanitizeDraft(value);
        if (draft) out.set(key, draft);
    }
    return out;
}

function persistDrafts(): void {
    if (!draftsCwd) return;
    const payload = readJsonObject(draftsPath());
    const entries: Record<string, PersistedDraft> = {};
    for (const [key, draft] of persisted) {
        entries[key] = {
            text: draft.text,
            files: draft.files.map((file) => ({
                path: file.path,
                name: file.name,
                kind: file.kind,
            })),
        };
    }
    writePrivateJson(
        draftsPath(),
        withWorkspaceEntries(payload, draftsCwd, entries),
    );
}

function scheduleSave(): void {
    if (!draftsCwd) return;
    if (saveTimer !== null) return;
    saveTimer = setTimeout(() => {
        saveTimer = null;
        persistDrafts();
    }, SAVE_DELAY_MS);
    saveTimer.unref?.();
}

/** Load one workspace's drafts; future writes are persisted there. */
export function hydrateComposerDrafts(cwd: string = WORKSPACE_DIR): void {
    draftsCwd = resolve(cwd);
    drafts.clear();
    persisted.clear();
    for (const [key, draft] of readWorkspace(cwd)) {
        persisted.set(key, draft);
    }
}

/** Write any pending draft changes immediately (used on app exit and tests). */
export function flushComposerDrafts(): void {
    if (saveTimer !== null) {
        clearTimeout(saveTimer);
        saveTimer = null;
    }
    persistDrafts();
}

export function readDraft(tabId: string): ComposerDraft | undefined {
    const live = drafts.get(tabId);
    if (live) return live;
    const saved = persisted.get(stableKey(tabId));
    if (!saved) return undefined;
    drafts.set(tabId, saved);
    return saved;
}

export function writeDraft(tabId: string, draft: ComposerDraft): void {
    if (!draft.text.trim() && draft.files.length === 0) {
        drafts.delete(tabId);
        persisted.delete(stableKey(tabId));
        scheduleSave();
        return;
    }
    drafts.set(tabId, { text: draft.text, files: [...draft.files] });
    persisted.set(stableKey(tabId), persistedCopy(draft));
    scheduleSave();
}

export function clearDraft(tabId: string): void {
    drafts.delete(tabId);
    persisted.delete(stableKey(tabId));
    scheduleSave();
}

export function hasDraft(tabId: string): boolean {
    return drafts.has(tabId) || persisted.has(stableKey(tabId));
}

/** Tests only: forget every draft and stop persisting. */
export function clearAllDrafts(): void {
    if (saveTimer !== null) {
        clearTimeout(saveTimer);
        saveTimer = null;
    }
    drafts.clear();
    persisted.clear();
    draftsCwd = null;
}
