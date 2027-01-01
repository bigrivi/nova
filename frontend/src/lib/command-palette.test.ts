import { describe, expect, it } from "vitest";

import {
    filterCommandItems,
    isPaletteShortcut,
    mergeSessionSearch,
    PALETTE_LIMIT,
    type PaletteItem,
} from "./command-palette";

function item(id: string, label: string): PaletteItem {
    return { id, label, group: "actions" };
}

describe("filterCommandItems", () => {
    it("matches case-insensitive substrings of the label", () => {
        const items = [item("a", "New session"), item("b", "Models")];
        expect(filterCommandItems(items, "SESSION").map((i) => i.id)).toEqual(
            ["a"],
        );
        expect(filterCommandItems(items, "mod").map((i) => i.id)).toEqual([
            "b",
        ]);
    });

    it("matches keywords when the label does not", () => {
        const items = [
            { ...item("a", "Schedules"), keywords: "loops cron" },
            item("b", "Memory"),
        ];
        expect(filterCommandItems(items, "cron").map((i) => i.id)).toEqual([
            "a",
        ]);
    });

    it("ranks word-start matches before plain substrings, stably", () => {
        const items = [
            item("substring", "download pasta"),
            item("wordstart", "pasta recipe"),
            item("also-wordstart", "fresh pasta"),
        ];
        // "download pasta" contains "pasta" only mid-word-boundary? Its word
        // "pasta" is a word start too, so craft the substring case instead:
        const ranked = filterCommandItems(
            [
                item("midword", "compassion"),
                item("wordstart", "pass the salt"),
            ],
            "pass",
        );
        expect(ranked.map((i) => i.id)).toEqual(["wordstart", "midword"]);
        expect(
            filterCommandItems(items, "pasta").map((i) => i.id),
        ).toEqual(["substring", "wordstart", "also-wordstart"]);
    });

    it("returns everything up to the limit for an empty query", () => {
        const items = Array.from({ length: PALETTE_LIMIT + 5 }, (_, i) =>
            item(`i${i}`, `Item ${i}`),
        );
        const result = filterCommandItems(items, "  ");
        expect(result).toHaveLength(PALETTE_LIMIT);
        expect(result[0]!.id).toBe("i0");
        expect(result[result.length - 1]!.id).toBe(
            `i${PALETTE_LIMIT - 1}`,
        );
    });

    it("truncates matches to the limit", () => {
        const items = Array.from({ length: 80 }, (_, i) =>
            item(`i${i}`, `match ${i}`),
        );
        expect(filterCommandItems(items, "match")).toHaveLength(PALETTE_LIMIT);
        expect(filterCommandItems(items, "match", 3)).toHaveLength(3);
    });

    it("returns nothing when nothing matches", () => {
        expect(filterCommandItems([item("a", "Models")], "zzz")).toEqual([]);
    });
});

describe("mergeSessionSearch", () => {
    type Entry = PaletteItem & { meta?: string };
    const keyOf = (entry: Entry): string | null =>
        entry.id.startsWith("session:") ? entry.id.slice("session:".length) : null;
    const local: Entry[] = [
        { id: "new-session", label: "New session", group: "actions" },
        { id: "session:s1", label: "Sales chat", group: "sessions" },
        { id: "session:s2", label: "Csv import", group: "sessions" },
    ];

    it("puts backend hits first among sessions and dedupes by session id", () => {
        const backend: Entry[] = [
            {
                id: "session:s2",
                label: "Csv import",
                group: "sessions",
                meta: "…the csv report…",
            },
            {
                id: "session:s9",
                label: "Old thread",
                group: "sessions",
                meta: "…csv in body…",
            },
        ];
        const merged = mergeSessionSearch(local, backend, keyOf);
        expect(merged.map((e) => e.id)).toEqual([
            "new-session",
            "session:s2",
            "session:s9",
            "session:s1",
        ]);
        // The backend row wins for s2, snippet meta preserved.
        expect(merged[1]).toBe(backend[0]);
        expect(merged[1]!.meta).toBe("…the csv report…");
    });

    it("appends backend hits when no local session row matched", () => {
        const backend: Entry[] = [
            { id: "session:s9", label: "Old", group: "sessions", meta: "hit" },
        ];
        expect(
            mergeSessionSearch([local[0]!], backend, keyOf).map((e) => e.id),
        ).toEqual(["new-session", "session:s9"]);
    });

    it("returns local rows unchanged when backend is empty", () => {
        const merged = mergeSessionSearch(local, [], keyOf);
        expect(merged).toEqual(local);
        expect(merged).not.toBe(local);
    });
});

describe("isPaletteShortcut", () => {
    it("accepts Cmd+K and Ctrl+K", () => {
        expect(
            isPaletteShortcut({ key: "k", metaKey: true, ctrlKey: false }),
        ).toBe(true);
        expect(
            isPaletteShortcut({ key: "K", metaKey: false, ctrlKey: true }),
        ).toBe(true);
    });

    it("rejects plain k, other keys, and Alt-modified presses", () => {
        expect(
            isPaletteShortcut({ key: "k", metaKey: false, ctrlKey: false }),
        ).toBe(false);
        expect(
            isPaletteShortcut({ key: "p", metaKey: true, ctrlKey: false }),
        ).toBe(false);
        expect(
            isPaletteShortcut({
                key: "k",
                metaKey: true,
                ctrlKey: false,
                altKey: true,
            }),
        ).toBe(false);
    });
});
