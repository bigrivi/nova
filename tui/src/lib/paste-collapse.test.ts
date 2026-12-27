import { spawnSync } from "node:child_process";
import { join } from "node:path";
import { beforeEach, describe, expect, test } from "bun:test";

import {
    PASTE_COLLAPSE_THRESHOLD,
    clearPastes,
    expandPastes,
    insertionForPaste,
    pasteCollapseEnabled,
    registerPaste,
} from "./paste-collapse.ts";

beforeEach(() => {
    clearPastes();
});

describe("registerPaste", () => {
    test("allocates the lowest number absent from the current text", () => {
        expect(registerPaste("alpha", "")).toBe("[Text#1]");
        expect(registerPaste("beta", "[Text#1]")).toBe("[Text#2]");
        expect(registerPaste("gamma", "[Text#2]")).toBe("[Text#1]");
    });

    test("reuses a number once its token leaves the text", () => {
        registerPaste("alpha", "");
        // The user deleted the token: #1 is free again even though the map
        // still holds it, and the new paste replaces it.
        expect(registerPaste("beta", "no tokens here")).toBe("[Text#1]");
        expect(expandPastes("[Text#1]")).toBe("beta");
    });
});

describe("expandPastes", () => {
    test("swaps registered tokens back and leaves unknown ones alone", () => {
        registerPaste("alpha", "");
        registerPaste("beta", "[Text#1]");
        const out = expandPastes("x [Text#1] y [Text#2] z [Text#9]");
        expect(out).toBe("x alpha y beta z [Text#9]");
    });

    test("does not rescan a token literal inside the pasted text", () => {
        registerPaste("inner", "");
        registerPaste("see [Text#1] literally", "[Text#1]");
        expect(expandPastes("[Text#2]")).toBe("see [Text#1] literally");
    });

    test("clearPastes forgets every registration", () => {
        registerPaste("alpha", "");
        clearPastes();
        expect(expandPastes("[Text#1]")).toBe("[Text#1]");
    });
});

describe("insertionForPaste", () => {
    test("exactly at the threshold inserts verbatim, one over collapses", () => {
        const at = "a".repeat(PASTE_COLLAPSE_THRESHOLD);
        expect(insertionForPaste(at, "")).toBe(at);
        const over = "b".repeat(PASTE_COLLAPSE_THRESHOLD + 1);
        const token = insertionForPaste(over, "");
        expect(token).toBe("[Text#1]");
        expect(expandPastes(token)).toBe(over);
    });

    test("short text keeps CRLF normalisation and registers nothing", () => {
        expect(insertionForPaste("a\r\nb", "")).toBe("a\nb");
        expect(expandPastes("[Text#1]")).toBe("[Text#1]");
    });
});

test("NOVA_COLLAPSE_PASTE=0 passes long pastes through verbatim", () => {
    // The flag is read once at module load, so the off-case needs a fresh
    // process with the variable set before the module is imported.
    const script = `
        const m = await import(${JSON.stringify(join(import.meta.dir, "paste-collapse.ts"))});
        const long = "x".repeat(301);
        process.stdout.write([
            String(m.pasteCollapseEnabled()),
            m.insertionForPaste(long, "") === long ? "verbatim" : "collapsed",
        ].join(" "));
    `;
    for (const off of ["0", "false"]) {
        const child = spawnSync("bun", ["-e", script], {
            encoding: "utf8",
            env: { ...process.env, NOVA_COLLAPSE_PASTE: off },
        });
        expect(child.status).toBe(0);
        expect(child.stdout.trim()).toBe("false verbatim");
    }
});

test("collapsing is enabled unless the environment turned it off", () => {
    // Read once at module load; the test process runs without the variable.
    expect(pasteCollapseEnabled()).toBe(
        process.env.NOVA_COLLAPSE_PASTE === undefined ||
            (process.env.NOVA_COLLAPSE_PASTE !== "0" &&
                process.env.NOVA_COLLAPSE_PASTE.toLowerCase() !== "false"),
    );
});
