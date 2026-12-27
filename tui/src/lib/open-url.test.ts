import { describe, expect, test } from "bun:test";
import { openExternalUrl, openerCommand } from "./open-url.ts";

describe("openerCommand", () => {
    test("picks the platform opener", () => {
        expect(openerCommand("https://x.test/a", "darwin")).toEqual([
            "open",
            "https://x.test/a",
        ]);
        expect(openerCommand("https://x.test/a", "linux")).toEqual([
            "xdg-open",
            "https://x.test/a",
        ]);
        expect(openerCommand("https://x.test/a", "win32")).toEqual([
            "cmd",
            "/c",
            "start",
            "",
            "https://x.test/a",
        ]);
    });

    test("returns null for an unknown platform", () => {
        expect(openerCommand("https://x.test/a", "plan9")).toBeNull();
    });
});

describe("openExternalUrl", () => {
    test("runs the platform command through the injected spawn", () => {
        const seen: string[][] = [];
        const ok = openExternalUrl("https://x.test/a", "darwin", (command) => {
            seen.push(command);
            return true;
        });
        expect(ok).toBe(true);
        expect(seen).toEqual([["open", "https://x.test/a"]]);
    });

    test("returns false when the spawn throws", () => {
        const ok = openExternalUrl("https://x.test/a", "linux", () => {
            throw new Error("missing opener");
        });
        expect(ok).toBe(false);
    });

    test("returns false for an unknown platform without spawning", () => {
        let spawned = false;
        const ok = openExternalUrl("https://x.test/a", "plan9", () => {
            spawned = true;
            return true;
        });
        expect(ok).toBe(false);
        expect(spawned).toBe(false);
    });
});
