import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import {
    clearInputHistory,
    historyDown,
    historyPath,
    historyUp,
    hydrateInputHistory,
    isNavigatingHistory,
    rememberInput,
    resetHistoryCursor,
} from "./input-history.ts";

const originalHome = process.env.NOVA_HOME;

function tempHome(): string {
    const home = mkdtempSync(join(tmpdir(), "nova-history-"));
    process.env.NOVA_HOME = home;
    return home;
}

afterEach(() => {
    clearInputHistory();
    if (originalHome === undefined) delete process.env.NOVA_HOME;
    else process.env.NOVA_HOME = originalHome;
});

describe("input history", () => {
    beforeEach(() => {
        clearInputHistory();
    });

    test("recalls the previous prompt", () => {
        rememberInput("first");
        rememberInput("second");
        expect(historyUp("")).toBe("second");
        expect(historyUp("second")).toBe("first");
    });

    test("stops at the oldest entry", () => {
        rememberInput("only");
        expect(historyUp("")).toBe("only");
        expect(historyUp("only")).toBeNull();
    });

    test("down restores the draft that was being typed", () => {
        rememberInput("first");
        rememberInput("second");
        expect(historyUp("half-typed")).toBe("second");
        expect(historyDown()).toBe("half-typed");
    });

    test("down without recall is not handled", () => {
        rememberInput("first");
        expect(historyDown()).toBeNull();
    });

    test("typing resets the position", () => {
        rememberInput("first");
        rememberInput("second");
        historyUp("");
        resetHistoryCursor();
        expect(historyUp("new")).toBe("second");
    });

    test("blank and repeated entries are dropped", () => {
        rememberInput("");
        rememberInput("   ");
        rememberInput("same");
        rememberInput("same");
        expect(historyUp("")).toBe("same");
        expect(historyUp("same")).toBeNull();
    });

    test("empty history has nothing to recall", () => {
        expect(historyUp("")).toBeNull();
    });

    test("stays in recall after loading a multi-line prompt", () => {
        rememberInput("line one\nline two");
        expect(historyUp("")).toBe("line one\nline two");
        expect(isNavigatingHistory()).toBe(true);
        resetHistoryCursor();
        expect(isNavigatingHistory()).toBe(false);
    });
});

describe("input history persistence", () => {
    test("reloads submitted prompts for the same workspace after a restart", () => {
        tempHome();
        const cwd = "/workspace/one";
        hydrateInputHistory(cwd);
        rememberInput("first");
        rememberInput("second");

        // Simulate a process restart: memory is gone, disk remains.
        clearInputHistory();
        hydrateInputHistory(cwd);

        expect(historyUp("")).toBe("second");
        expect(historyUp("second")).toBe("first");
    });

    test("keeps workspaces separate", () => {
        tempHome();
        hydrateInputHistory("/workspace/a");
        rememberInput("only in a");
        hydrateInputHistory("/workspace/b");
        rememberInput("only in b");

        clearInputHistory();
        hydrateInputHistory("/workspace/a");
        expect(historyUp("")).toBe("only in a");
        hydrateInputHistory("/workspace/b");
        expect(historyUp("")).toBe("only in b");
    });

    test("sanitizes malformed entries and keeps the newest fifty", () => {
        tempHome();
        const cwd = "/workspace/cap";
        const list = [
            1,
            "",
            "   ",
            ...Array.from({ length: 60 }, (_, index) => `prompt ${index + 1}`),
        ];
        writeFileSync(
            historyPath(),
            JSON.stringify({ version: 1, cwd: { [resolve(cwd)]: list } }),
        );

        hydrateInputHistory(cwd);
        const recalled: string[] = [];
        for (let item = historyUp(""); item !== null; item = historyUp(item)) {
            recalled.push(item);
        }
        expect(recalled).toHaveLength(50);
        expect(recalled[0]).toBe("prompt 60");
        expect(recalled.at(-1)).toBe("prompt 11");
        expect(recalled.some((item) => !item.trim())).toBe(false);
    });

    test("a malformed file starts empty instead of breaking recall", () => {
        tempHome();
        writeFileSync(historyPath(), "{not json");
        hydrateInputHistory("/workspace/bad");
        expect(historyUp("")).toBeNull();
    });
});
