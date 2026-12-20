/** Prompt recall for the composer: what was typed, newest last.
 *
 *  Module-level rather than component state on purpose. Launching the app,
 *  opening a screen, or loading another session remounts the composer, and
 *  losing every prompt with it is the annoyance this exists to remove. The
 *  current workspace's history is persisted under $NOVA_HOME so restarts keep
 *  it; tests that never call hydrate stay memory-only. */
import { resolve } from "node:path";
import { WORKSPACE_DIR } from "../workspace.ts";
import {
    readJsonObject,
    statePath,
    withWorkspaceEntries,
    workspaceEntries,
    writePrivateJson,
} from "./tui-state-file.ts";

const MAX_ENTRIES = 50;

const entries: string[] = [];
let cursor: number | null = null;
let draft = "";
/** Workspace whose history is persisted; null until hydrated or after clear. */
let historyCwd: string | null = null;

export function historyPath(): string {
    return statePath("tui-history.json");
}

function readSavedEntries(cwd: string): string[] {
    const list = workspaceEntries(readJsonObject(historyPath()), resolve(cwd));
    if (!Array.isArray(list)) return [];
    return list
        .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
        .slice(-MAX_ENTRIES);
}

function persistHistory(): void {
    if (!historyCwd) return;
    const payload = readJsonObject(historyPath());
    writePrivateJson(
        historyPath(),
        withWorkspaceEntries(payload, historyCwd, [...entries]),
    );
}

/** Load one workspace's saved prompts and persist future submissions. */
export function hydrateInputHistory(cwd: string = WORKSPACE_DIR): void {
    historyCwd = resolve(cwd);
    entries.length = 0;
    entries.push(...readSavedEntries(cwd));
    resetHistoryCursor();
}

/** Record a submitted prompt. Blank text and repeats of the last entry are dropped. */
export function rememberInput(text: string): void {
    const trimmed = text.trim();
    if (!trimmed) return;
    if (entries.at(-1) !== trimmed) {
        entries.push(trimmed);
        if (entries.length > MAX_ENTRIES) entries.shift();
        persistHistory();
    }
    resetHistoryCursor();
}

/**
 * Step back one prompt.
 *
 * Returns the text to show, or null at the oldest entry (or with no history),
 * which tells the caller to leave the textarea alone.
 */
export function historyUp(current: string): string | null {
    if (entries.length === 0) return null;
    if (cursor === null) {
        draft = current;
        cursor = entries.length - 1;
    } else if (cursor > 0) {
        cursor -= 1;
    } else {
        return null;
    }
    return entries[cursor] ?? null;
}

/** Step forward one prompt, restoring what was being typed past the newest entry. */
export function historyDown(): string | null {
    if (cursor === null) return null;
    cursor += 1;
    if (cursor >= entries.length) {
        cursor = null;
        return draft;
    }
    return entries[cursor] ?? null;
}

/** Forget where the cursor was: the user started typing something new. */
export function resetHistoryCursor(): void {
    cursor = null;
    draft = "";
}

/** True while the composer text came from recall rather than typing. */
export function isNavigatingHistory(): boolean {
    return cursor !== null;
}

/** Drop every entry and stop persisting. Tests only; the app never clears history. */
export function clearInputHistory(): void {
    entries.length = 0;
    historyCwd = null;
    resetHistoryCursor();
}
