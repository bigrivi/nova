import { afterEach, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
    DEFAULT_STATUSLINE_ITEMS,
    defaultStatuslineConfig,
    loadStatuslineConfig,
    resetStatuslineConfig,
    resolveStatuslineLayout,
    sanitizeStatuslineItems,
    sessionStatuslineLabel,
    setStatuslineEnabled,
    versionStatuslineLabel,
    writeStatuslineConfig,
} from "./statusline-config.ts";

const tempDirs: string[] = [];

function makeConfigPath(content?: string): string {
    const dir = mkdtempSync(join(tmpdir(), "nova-statusline-"));
    tempDirs.push(dir);
    const path = join(dir, "tui.json");
    if (content !== undefined) writeFileSync(path, content);
    return path;
}

afterEach(() => {
    for (const dir of tempDirs.splice(0)) {
        rmSync(dir, { recursive: true, force: true });
    }
});

describe("loadStatuslineConfig", () => {
    test("missing file yields the defaults", () => {
        const path = makeConfigPath();
        expect(loadStatuslineConfig({ configPath: path })).toEqual(
            defaultStatuslineConfig(),
        );
        expect(DEFAULT_STATUSLINE_ITEMS).toContain("shortcuts");
        expect(DEFAULT_STATUSLINE_ITEMS).not.toContain("session");
        expect(DEFAULT_STATUSLINE_ITEMS).not.toContain("version");
    });

    test("bad JSON yields the defaults without throwing", () => {
        const path = makeConfigPath("{not json");
        expect(loadStatuslineConfig({ configPath: path })).toEqual(
            defaultStatuslineConfig(),
        );
    });

    test("no statusline key yields the defaults", () => {
        const path = makeConfigPath(JSON.stringify({ plugin: [] }));
        expect(loadStatuslineConfig({ configPath: path })).toEqual(
            defaultStatuslineConfig(),
        );
    });

    test("parses a valid section", () => {
        const path = makeConfigPath(
            JSON.stringify({
                statusline: { enabled: false, items: ["model", "cwd"] },
            }),
        );
        expect(loadStatuslineConfig({ configPath: path })).toEqual({
            enabled: false,
            items: ["model", "cwd"],
        });
    });

    test("non-boolean enabled and non-array items fall back independently", () => {
        const path = makeConfigPath(
            JSON.stringify({ statusline: { enabled: "off", items: "model" } }),
        );
        expect(loadStatuslineConfig({ configPath: path })).toEqual(
            defaultStatuslineConfig(),
        );
    });

    test("unknown, duplicate and non-string items are dropped in order", () => {
        const path = makeConfigPath(
            JSON.stringify({
                statusline: {
                    items: ["model", "bogus", "cwd", "model", 42, null, "branch"],
                },
            }),
        );
        expect(loadStatuslineConfig({ configPath: path }).items).toEqual([
            "model",
            "cwd",
            "branch",
        ]);
    });

    test("an explicit empty items array hides everything", () => {
        const path = makeConfigPath(
            JSON.stringify({ statusline: { enabled: true, items: [] } }),
        );
        expect(loadStatuslineConfig({ configPath: path })).toEqual({
            enabled: true,
            items: [],
        });
    });
});

describe("writeStatuslineConfig", () => {
    test("setEnabled preserves plugin and unknown keys", () => {
        const path = makeConfigPath(
            JSON.stringify({ plugin: ["./p.ts"], custom: { a: 1 } }, null, 2),
        );
        expect(setStatuslineEnabled(false, { configPath: path })).toBeNull();
        const parsed = JSON.parse(readFileSync(path, "utf-8")) as Record<
            string,
            unknown
        >;
        expect(parsed.plugin).toEqual(["./p.ts"]);
        expect(parsed.custom).toEqual({ a: 1 });
        expect(parsed.statusline).toEqual({
            enabled: false,
            items: [...DEFAULT_STATUSLINE_ITEMS],
        });
        expect(readFileSync(path, "utf-8").endsWith("\n")).toBe(true);
    });

    test("creates the file when missing", () => {
        const path = makeConfigPath();
        expect(
            writeStatuslineConfig({ items: ["model"] }, { configPath: path }),
        ).toBeNull();
        expect(existsSync(path)).toBe(true);
        expect(loadStatuslineConfig({ configPath: path }).items).toEqual([
            "model",
        ]);
    });

    test("bad JSON is reported and never overwritten", () => {
        const path = makeConfigPath("{broken");
        const error = setStatuslineEnabled(true, { configPath: path });
        expect(error).toContain("not valid JSON");
        expect(readFileSync(path, "utf-8")).toBe("{broken");
    });

    test("reset removes only the statusline key", () => {
        const path = makeConfigPath(
            JSON.stringify({
                plugin: [],
                statusline: { enabled: false, items: ["model"] },
                other: true,
            }),
        );
        expect(resetStatuslineConfig({ configPath: path })).toBeNull();
        const parsed = JSON.parse(readFileSync(path, "utf-8")) as Record<
            string,
            unknown
        >;
        expect("statusline" in parsed).toBe(false);
        expect(parsed.plugin).toEqual([]);
        expect(parsed.other).toBe(true);
        expect(loadStatuslineConfig({ configPath: path })).toEqual(
            defaultStatuslineConfig(),
        );
    });

    test("reset without a file is a no-op success", () => {
        const path = makeConfigPath();
        expect(resetStatuslineConfig({ configPath: path })).toBeNull();
        expect(existsSync(path)).toBe(false);
    });

    test("write failures return a message instead of throwing", () => {
        // configPath is a directory: reading it as a file fails.
        const dir = mkdtempSync(join(tmpdir(), "nova-statusline-"));
        tempDirs.push(dir);
        const error = setStatuslineEnabled(true, { configPath: dir });
        expect(typeof error).toBe("string");
    });
});

describe("resolveStatuslineLayout", () => {
    test("groups items into their slots preserving configured order", () => {
        const layout = resolveStatuslineLayout([
            "cwd",
            "model",
            "shortcuts",
            "context",
            "branch",
            "agent",
            "version",
            "session",
        ]);
        expect(layout).toEqual({
            topLeft: ["model", "agent", "version", "session"],
            topRight: ["context"],
            bottomLeft: ["cwd", "branch"],
            bottomRight: ["shortcuts"],
        });
    });

    test("empty and unknown items produce empty slots", () => {
        expect(resolveStatuslineLayout([])).toEqual({
            topLeft: [],
            topRight: [],
            bottomLeft: [],
            bottomRight: [],
        });
        expect(
            resolveStatuslineLayout(["bogus" as never, "model", "model"]),
        ).toEqual({
            topLeft: ["model"],
            topRight: [],
            bottomLeft: [],
            bottomRight: [],
        });
    });
});

test("sanitizeStatuslineItems drops unknowns and repeats", () => {
    expect(
        sanitizeStatuslineItems(["cwd", "nope", "cwd", 1, "model"]),
    ).toEqual(["cwd", "model"]);
    expect(sanitizeStatuslineItems("model")).toEqual([]);
});

describe("session and version labels", () => {
    test("session prefers the title, then the short session id", () => {
        expect(sessionStatuslineLabel("My chat", "abcdef123456")).toBe("My chat");
        expect(sessionStatuslineLabel("New session", "abcdef123456")).toBe(
            "abcdef12",
        );
        expect(sessionStatuslineLabel("", "abcdef123456")).toBe("abcdef12");
        expect(sessionStatuslineLabel(null, null)).toBe("");
        expect(sessionStatuslineLabel("  ", "")).toBe("");
    });

    test("version gains a v prefix exactly once", () => {
        expect(versionStatuslineLabel("1.2.3")).toBe("v1.2.3");
        expect(versionStatuslineLabel("v1.2.3")).toBe("v1.2.3");
        expect(versionStatuslineLabel("")).toBe("");
        expect(versionStatuslineLabel(undefined)).toBe("");
    });
});
