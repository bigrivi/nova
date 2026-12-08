import { describe, expect, test } from "bun:test";
import {
    arrangeSessions,
    pendingMark,
    type SessionListEntry,
} from "./SessionsScreen.tsx";

function session(
    id: string,
    overrides: Partial<SessionListEntry> = {},
): SessionListEntry {
    return {
        id,
        title: id,
        updated_at: 1_000,
        agent_key: "main",
        forked_from: null,
        ...overrides,
    };
}

/** A timestamp safely on another calendar day than `Date.now()`. */
function daysAgo(days: number): number {
    return Date.now() - days * 86_400_000;
}

describe("arrangeSessions", () => {
    test("same-day origins share one date group, newest first", () => {
        const rows = arrangeSessions([
            session("b", { updated_at: 1_000 }),
            session("a", { updated_at: 2_000 }),
        ]);
        expect(rows.map((row) => row.id)).toEqual(["a", "b"]);
        expect(rows[0]?.group).toBe(new Date(2_000).toDateString());
        expect(rows[1]?.group).toBe(rows[0]?.group);
    });

    test("today's sessions group under Today", () => {
        const rows = arrangeSessions([
            session("now", { updated_at: Date.now() }),
            session("old", { updated_at: daysAgo(3) }),
        ]);
        expect(rows[0]?.group).toBe("Today");
        expect(rows[1]?.group).toBe(
            new Date(daysAgo(3)).toDateString(),
        );
    });

    test("a fork nests under its origin with the origin's date", () => {
        const rows = arrangeSessions([
            session("origin", {
                title: "fix login",
                updated_at: daysAgo(3),
            }),
            session("copy", {
                title: "fix login (fork)",
                forked_from: "origin",
                // A fork edited today still sits under the origin's day, so
                // the date header appears once for the whole nest.
                updated_at: Date.now(),
            }),
        ]);

        expect(rows.map((row) => row.id)).toEqual(["origin", "copy"]);
        expect(rows[1]?.group).toBe(rows[0]?.group);
        expect(rows[0]?.group).toBe(
            new Date(daysAgo(3)).toDateString(),
        );
        expect(rows[1]?.isFork).toBe(true);
    });

    test("does not repeat a fork at the top level", () => {
        const rows = arrangeSessions([
            session("copy", { forked_from: "origin" }),
            session("origin"),
        ]);

        expect(rows.filter((row) => row.id === "copy")).toHaveLength(1);
    });

    test("a fork whose origin is outside this folder keeps its own date", () => {
        const rows = arrangeSessions([session("copy", { forked_from: "elsewhere" })]);

        // Hiding a session because its parent was filtered out would be worse
        // than showing it flat under its own day.
        expect(rows).toHaveLength(1);
        expect(rows[0]?.id).toBe("copy");
        expect(rows[0]?.group).toBe(new Date(1_000).toDateString());
    });

    test("groups several forks under one origin", () => {
        const rows = arrangeSessions([
            session("origin"),
            session("copy-a", { forked_from: "origin" }),
            session("copy-b", { forked_from: "origin" }),
            session("other"),
        ]);

        expect(rows.map((row) => [row.id, row.group ?? null])).toEqual([
            ["origin", new Date(1_000).toDateString()],
            ["copy-a", new Date(1_000).toDateString()],
            ["copy-b", new Date(1_000).toDateString()],
            ["other", new Date(1_000).toDateString()],
        ]);
    });

    test("pending no longer sorts first; newest wins and marks stay", () => {
        // Deliberate: date grouping replaced the pending-first order to align
        // with OpenCode's session list. Pending still shows as `!`/`?` marks.
        const rows = arrangeSessions([
            session("old", { updated_at: 2_000 }),
            session("waiting", { updated_at: 1_000, pending: "approval" }),
            session("question", { updated_at: 500, pending: "question" }),
            session("newest", { updated_at: 3_000 }),
        ]);

        expect(rows.map((row) => row.id)).toEqual([
            "newest",
            "old",
            "waiting",
            "question",
        ]);
        expect(rows[2]?.pending).toBe("approval");
        expect(pendingMark("approval")).toBe("! ");
        expect(pendingMark("question")).toBe("? ");
        expect(pendingMark(null)).toBe("");
    });
});
