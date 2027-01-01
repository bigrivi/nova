/**
 * Pure matching for the command palette: case-insensitive substring search
 * with a word-start bonus, stable ordering, and a hard display cap.
 */

export interface PaletteItem {
    id: string;
    label: string;
    /** Extra searchable text (e.g. a session's id), not shown. */
    keywords?: string;
    group: "actions" | "sessions";
}

export const PALETTE_LIMIT = 50;

/** Dispatched by the shell (sidebar search button) to open the palette. */
export const OPEN_COMMAND_PALETTE_EVENT = "nova:open-command-palette";

function isWordStart(labelLower: string, queryLower: string): boolean {
    if (labelLower.startsWith(queryLower)) return true;
    return labelLower
        .split(/[^a-z0-9\u4e00-\u9fff]+/)
        .some((word) => word.startsWith(queryLower));
}

/**
 * Filter items by query. An empty query returns everything (up to `limit`)
 * in input order. Otherwise word-start matches rank before plain substring
 * matches, ties keep input order, and the result is truncated to `limit`.
 */
export function filterCommandItems<T extends PaletteItem>(
    items: readonly T[],
    query: string,
    limit: number = PALETTE_LIMIT,
): T[] {
    const q = query.trim().toLowerCase();
    if (!q) return items.slice(0, limit);
    const ranked: Array<{ item: T; rank: number; index: number }> = [];
    items.forEach((item, index) => {
        const label = item.label.toLowerCase();
        const haystack = `${label} ${(item.keywords ?? "").toLowerCase()}`;
        const at = haystack.indexOf(q);
        if (at < 0) return;
        ranked.push({ item, rank: isWordStart(label, q) ? 0 : 1, index });
    });
    ranked.sort((a, b) => a.rank - b.rank || a.index - b.index);
    return ranked.slice(0, limit).map((entry) => entry.item);
}

/**
 * Merge backend full-text session hits into locally filtered results.
 *
 * Backend entries come first among the session rows and win de-duplication
 * by session id (their entry carries the content snippet as meta); local
 * session rows whose session already appears from the backend are dropped,
 * while non-session rows (actions) keep their relative position ahead of
 * the session rows. With no backend hits the local list is returned
 * unchanged (as a copy).
 */
export function mergeSessionSearch<T extends PaletteItem>(
    local: readonly T[],
    backend: readonly T[],
    sessionKeyOf: (entry: T) => string | null,
): T[] {
    if (backend.length === 0) return [...local];
    const backendKeys = new Set(
        backend.map((entry) => sessionKeyOf(entry)).filter((key) => key != null),
    );
    const kept = local.filter((entry) => {
        const key = sessionKeyOf(entry);
        return key == null || !backendKeys.has(key);
    });
    const firstSessionIndex = kept.findIndex(
        (entry) => sessionKeyOf(entry) != null,
    );
    if (firstSessionIndex < 0) return [...kept, ...backend];
    return [
        ...kept.slice(0, firstSessionIndex),
        ...backend,
        ...kept.slice(firstSessionIndex),
    ];
}

/** Whether a keydown is the palette toggle (Cmd/Ctrl+K, no Alt). */
export function isPaletteShortcut(event: {
    key: string;
    metaKey: boolean;
    ctrlKey: boolean;
    altKey?: boolean;
}): boolean {
    return (
        (event.metaKey || event.ctrlKey) &&
        !event.altKey &&
        event.key.toLowerCase() === "k"
    );
}
