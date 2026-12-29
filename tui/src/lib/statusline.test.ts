import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { useStatuslineStore } from "../stores/statusline-store.ts";
import {
    DEFAULT_STATUSLINE_ITEMS,
    defaultStatuslineConfig,
} from "./statusline-config.ts";
import { statuslineOpenSession } from "./statusline.ts";

let dir = "";
let configPath = "";
const savedNovaHome = process.env.NOVA_HOME;

function readConfig(): Record<string, unknown> {
    return JSON.parse(readFileSync(configPath, "utf-8")) as Record<
        string,
        unknown
    >;
}

beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "nova-statusline-cmd-"));
    configPath = join(dir, "tui.json");
    process.env.NOVA_HOME = dir;
    useStatuslineStore.setState({
        ...defaultStatuslineConfig(),
        hydrated: false,
    });
});

afterEach(() => {
    if (savedNovaHome === undefined) {
        delete process.env.NOVA_HOME;
    } else {
        process.env.NOVA_HOME = savedNovaHome;
    }
    useStatuslineStore.setState({
        ...defaultStatuslineConfig(),
        hydrated: false,
    });
    rmSync(dir, { recursive: true, force: true });
});

describe("/statusline command", () => {
    test("list with no config reports the defaults", () => {
        const expected = `Status bar: on · items: ${DEFAULT_STATUSLINE_ITEMS.join(", ")}`;
        expect(statuslineOpenSession("")).toBe(expected);
        expect(statuslineOpenSession("list")).toBe(expected);
        expect(statuslineOpenSession("status")).toBe(expected);
    });

    test("off hides the bar and persists enabled=false", () => {
        expect(statuslineOpenSession("off")).toBe("Status bar hidden");
        expect(readConfig().statusline).toEqual({
            enabled: false,
            items: [...DEFAULT_STATUSLINE_ITEMS],
        });
        expect(useStatuslineStore.getState().enabled).toBe(false);
        expect(statuslineOpenSession("list")).toContain("Status bar: off");
    });

    test("on shows the bar again", () => {
        statuslineOpenSession("off");
        expect(statuslineOpenSession("on")).toBe("Status bar shown");
        expect(
            (readConfig().statusline as { enabled: boolean }).enabled,
        ).toBe(true);
        expect(useStatuslineStore.getState().enabled).toBe(true);
    });

    test("reset drops the statusline section and restores defaults", () => {
        writeFileSync(
            configPath,
            JSON.stringify({
                plugin: ["./p.ts"],
                statusline: { enabled: false, items: ["model"] },
            }),
        );
        expect(statuslineOpenSession("reset")).toBe(
            "Status bar reset to defaults",
        );
        const parsed = readConfig();
        expect("statusline" in parsed).toBe(false);
        expect(parsed.plugin).toEqual(["./p.ts"]);
        expect(useStatuslineStore.getState().enabled).toBe(true);
        expect(useStatuslineStore.getState().items).toEqual([
            ...DEFAULT_STATUSLINE_ITEMS,
        ]);
    });

    test("unknown arguments print the usage line", () => {
        expect(statuslineOpenSession("bogus")).toBe(
            "Usage: /statusline [on|off|reset|list]",
        );
        expect(statuslineOpenSession("on extra")).toBe(
            "Usage: /statusline [on|off|reset|list]",
        );
    });

    test("a bad tui.json is reported and the running config is kept", () => {
        writeFileSync(configPath, "{broken");
        const message = statuslineOpenSession("off");
        expect(message).toContain("Could not update status bar");
        expect(readFileSync(configPath, "utf-8")).toBe("{broken");
        expect(useStatuslineStore.getState().enabled).toBe(true);
    });
});
