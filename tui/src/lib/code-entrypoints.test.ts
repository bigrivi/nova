import { afterEach, expect, spyOn, test } from "bun:test";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import { listPanelSlots, resetTuiHost } from "../plugins/registry.ts";
import { usePluginFrameStore } from "../stores/plugin-frame-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import {
    disposeCodeEntrypoints,
    loadCodeEntrypoints,
    refreshCodeEntrypoints,
    type CodeEntrypointItem,
} from "./code-entrypoints.ts";

const tempDirs: string[] = [];
const savedNovaHome = process.env.NOVA_HOME;

function makeHome(): string {
    const dir = mkdtempSync(join(tmpdir(), "nova-tui-code-entrypoint-"));
    tempDirs.push(dir);
    process.env.NOVA_HOME = dir;
    return dir;
}

function writePlugin(home: string, plugin: string, body: string): string {
    const path = join(home, "plugins", plugin, "index.ts");
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(
        path,
        `export default {\n  setup(ctx) {\n${body}\n  },\n};\n`,
    );
    return path;
}

function item(plugin: string, tuiPath: string): CodeEntrypointItem {
    return { plugin, entrypoints: { tuiPath } };
}

afterEach(() => {
    disposeCodeEntrypoints();
    resetTuiHost();
    usePluginFrameStore.getState().clear();
    useToastStore.getState().hide();
    delete (globalThis as Record<string, unknown>).__codePluginSetups;
    delete (globalThis as Record<string, unknown>).__codePluginFrames;
    if (savedNovaHome === undefined) {
        delete process.env.NOVA_HOME;
    } else {
        process.env.NOVA_HOME = savedNovaHome;
    }
    for (const dir of tempDirs.splice(0)) {
        rmSync(dir, { recursive: true, force: true });
    }
});

test("loads a setup(ctx) entrypoint and lists its sidebar panel", async () => {
    const home = makeHome();
    const path = writePlugin(
        home,
        "p1",
        [
            "globalThis.__codePluginSetups = (globalThis.__codePluginSetups ?? 0) + 1;",
            'ctx.slots.register("side-panel", () => null, { id: "panel" });',
        ].join("\n"),
    );

    const result = await loadCodeEntrypoints([item("p1", path)]);

    expect(result.errors).toEqual([]);
    expect(result.loaded).toEqual(["p1"]);
    expect((globalThis as Record<string, unknown>).__codePluginSetups).toBe(1);
    const panels = listPanelSlots("sidebar-panel");
    expect(panels.map((e) => e.id)).toEqual(["panel"]);
    expect(panels[0]?.pluginId).toBe("p1");
});

test("loads an entrypoint importing the host @nova/tui-sdk", async () => {
    const home = makeHome();
    const path = join(home, "plugins", "sdkplug", "index.ts");
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(
        path,
        [
            'import { createElement, defineTuiPlugin } from "@nova/tui-sdk";',
            "export default defineTuiPlugin({",
            "  setup(ctx) {",
            '    return ctx.slots.register("sidebar-panel", () => createElement("text", null, "hi"), { id: "sdk-panel" });',
            "  },",
            "});",
            "",
        ].join("\n"),
    );

    const result = await loadCodeEntrypoints([item("sdkplug", path)]);

    expect(result.errors).toEqual([]);
    expect(result.loaded).toEqual(["sdkplug"]);
    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
        "sdk-panel",
    ]);
});

test("refresh keeps an unchanged plugin and removes a dropped one", async () => {
    const home = makeHome();
    const path = writePlugin(
        home,
        "p1",
        [
            "globalThis.__codePluginSetups = (globalThis.__codePluginSetups ?? 0) + 1;",
            'ctx.slots.register("sidebar-panel", () => null, { id: "panel" });',
        ].join("\n"),
    );
    await loadCodeEntrypoints([item("p1", path)]);

    const kept = await refreshCodeEntrypoints([item("p1", path)]);
    expect(kept.loaded).toEqual([]);
    expect((globalThis as Record<string, unknown>).__codePluginSetups).toBe(1);
    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual(["panel"]);

    await refreshCodeEntrypoints([]);
    expect(listPanelSlots("sidebar-panel")).toEqual([]);
});

test("refresh reloads a plugin whose tuiPath changed", async () => {
    const home = makeHome();
    const first = writePlugin(
        home,
        "p1",
        'ctx.slots.register("sidebar-panel", () => null, { id: "one" });',
    );
    const secondDir = join(home, "plugins", "p1", "v2");
    mkdirSync(secondDir, { recursive: true });
    const second = join(secondDir, "index.ts");
    writeFileSync(
        second,
        'export default { setup(ctx) { ctx.slots.register("sidebar-panel", () => null, { id: "two" }); } };\n',
    );
    await loadCodeEntrypoints([item("p1", first)]);

    await refreshCodeEntrypoints([item("p1", second)]);

    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual(["two"]);
});

test("loads a legacy { id, tui } module via the adapter", async () => {
    const home = makeHome();
    const dir = join(home, "plugins", "legacy.p");
    mkdirSync(dir, { recursive: true });
    const path = join(dir, "index.ts");
    writeFileSync(
        path,
        [
            "export default {",
            '  id: "legacy.p",',
            "  tui(api) {",
            '    api.slots.register({ slots: { "sidebar-panel": () => null } }, { id: "legacy-panel" });',
            "  },",
            "};",
            "",
        ].join("\n"),
    );

    const result = await loadCodeEntrypoints([item("legacy.p", path)]);

    expect(result.errors).toEqual([]);
    expect(result.loaded).toEqual(["legacy.p"]);
    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
        "legacy-panel",
    ]);
});

test("rejects a tuiPath outside $NOVA_HOME/plugins", async () => {
    const home = makeHome();
    const outside = join(home, "evil.ts");
    writeFileSync(
        outside,
        'export default { setup(ctx) { ctx.slots.register("sidebar-panel", () => null, { id: "evil" }); } };\n',
    );
    const error = spyOn(console, "error").mockImplementation(() => {});
    try {
        const result = await loadCodeEntrypoints([item("evil", outside)]);
        expect(result.loaded).toEqual([]);
        expect(result.errors).toHaveLength(1);
        expect(result.errors[0]).toContain("outside");
        expect(listPanelSlots("sidebar-panel")).toEqual([]);
    } finally {
        error.mockRestore();
    }
});

test("a throwing setup is isolated and its partial registrations are cleaned", async () => {
    const home = makeHome();
    const bad = writePlugin(
        home,
        "bad",
        [
            'ctx.slots.register("sidebar-panel", () => null, { id: "bad-panel" });',
            'throw new Error("kaboom");',
        ].join("\n"),
    );
    const good = writePlugin(
        home,
        "good",
        'ctx.slots.register("sidebar-panel", () => null, { id: "good-panel" });',
    );
    const error = spyOn(console, "error").mockImplementation(() => {});
    try {
        const result = await loadCodeEntrypoints([
            item("bad", bad),
            item("good", good),
        ]);
        expect(result.loaded).toEqual(["good"]);
        expect(result.errors).toHaveLength(1);
        expect(result.errors[0]).toContain("kaboom");
        expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
            "good-panel",
        ]);
    } finally {
        error.mockRestore();
    }
});

test("subscribeFrames delivers parsed frames and toast.show posts a toast", async () => {
    const home = makeHome();
    const path = writePlugin(
        home,
        "p1",
        [
            "globalThis.__codePluginFrames = [];",
            "ctx.subscribeFrames((frame) => globalThis.__codePluginFrames.push(frame));",
            'ctx.toast.show("hello from plugin");',
        ].join("\n"),
    );
    await loadCodeEntrypoints([item("p1", path)]);

    expect(useToastStore.getState().message).toBe("hello from plugin");

    usePluginFrameStore.getState().applyPluginFrame({
        type: "plugin",
        pluginId: "p1",
        kind: "tasks-changed",
        sessionId: "s1",
        data: { n: 1 },
    });
    expect(
        (globalThis as Record<string, unknown>).__codePluginFrames,
    ).toEqual([
        {
            type: "plugin",
            pluginId: "p1",
            kind: "tasks-changed",
            sessionId: "s1",
            data: { n: 1 },
        },
    ]);

    await refreshCodeEntrypoints([]);
    usePluginFrameStore.getState().applyPluginFrame({
        type: "plugin",
        pluginId: "p1",
        kind: "tasks-changed",
        sessionId: "s1",
        data: { n: 2 },
    });
    expect(
        ((globalThis as Record<string, unknown>).__codePluginFrames as unknown[])
            .length,
    ).toBe(1);
});
