import { afterEach, expect, spyOn, test } from "bun:test";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { createElement } from "react";

import { LaunchScreen } from "../components/screens/LaunchScreen.tsx";
import { AppProvider } from "../context/app.tsx";
import { darkTheme } from "../themes/index.ts";
import {
    disposeTuiPlugins,
    getSlot,
    listPanelSlots,
    registerDisposer,
    registerSlot,
    renderPanelSlots,
    resetTuiHost,
} from "./registry.ts";
import { loadTuiPlugins } from "./loader.ts";

const tempDirs: string[] = [];
const savedNovaHome = process.env.NOVA_HOME;

function makeTempDir(): string {
    const dir = mkdtempSync(join(tmpdir(), "nova-tui-plugin-"));
    tempDirs.push(dir);
    return dir;
}

function writeFile(path: string, content: string): string {
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, content);
    return path;
}

function writeConfig(dir: string, value: unknown): string {
    return writeFile(join(dir, "tui.json"), JSON.stringify(value));
}

function pluginFile(
    dir: string,
    name: string,
    body: string,
): string {
    return writeFile(
        join(dir, name),
        `export default { id: "test.p", tui(api, options) {\n${body}\n} };\n`,
    );
}

afterEach(() => {
    resetTuiHost();
    delete (globalThis as Record<string, unknown>).__tuiPluginOptions;
    if (savedNovaHome === undefined) {
        delete process.env.NOVA_HOME;
    } else {
        process.env.NOVA_HOME = savedNovaHome;
    }
    for (const dir of tempDirs.splice(0)) {
        rmSync(dir, { recursive: true, force: true });
    }
});

test("no tui.json is a silent no-plugin start", async () => {
    const dir = makeTempDir();
    const result = await loadTuiPlugins({
        configPath: join(dir, "tui.json"),
    });
    expect(result).toEqual({ loaded: [], errors: [] });
    expect(getSlot("home_logo")).toBeUndefined();
});

test("default config path follows NOVA_HOME at call time", async () => {
    const dir = makeTempDir();
    process.env.NOVA_HOME = dir;
    const result = await loadTuiPlugins();
    expect(result).toEqual({ loaded: [], errors: [] });
});

test("loads a plugin, registers its slot, and passes options through", async () => {
    const dir = makeTempDir();
    pluginFile(
        dir,
        "good.ts",
        [
            'globalThis.__tuiPluginOptions = options;',
            'api.slots.register({ slots: { home_logo: () => null } });',
        ].join("\n"),
    );
    const configPath = writeConfig(dir, {
        plugin: [["./good.ts", { speed: 3 }]],
    });

    const result = await loadTuiPlugins({ configPath });

    expect(result.errors).toEqual([]);
    expect(result.loaded).toEqual(["test.p"]);
    expect(getSlot("home_logo")).toBeTypeOf("function");
    expect(
        (globalThis as Record<string, unknown>).__tuiPluginOptions,
    ).toEqual({ speed: 3 });
});

test("resolves a relative path against tuiRoot when the config dir misses", async () => {
    const configDir = makeTempDir();
    const tuiRoot = makeTempDir();
    pluginFile(
        tuiRoot,
        "plugins/x/index.ts",
        'api.slots.register({ slots: { home_logo: () => null } });',
    );
    const configPath = writeConfig(configDir, {
        plugin: ["./plugins/x/index.ts"],
    });

    const result = await loadTuiPlugins({ configPath, tuiRoot });

    expect(result.errors).toEqual([]);
    expect(result.loaded).toEqual(["test.p"]);
    expect(getSlot("home_logo")).toBeTypeOf("function");
});

test("a bad path and a throwing plugin do not stop later plugins", async () => {
    const dir = makeTempDir();
    writeFile(
        join(dir, "boom.ts"),
        'export default { id: "test.boom", tui() { throw new Error("kaboom"); } };\n',
    );
    pluginFile(
        dir,
        "good.ts",
        'api.slots.register({ slots: { home_logo: () => null } });',
    );
    const configPath = writeConfig(dir, {
        plugin: ["./missing.ts", "./boom.ts", "./good.ts"],
    });

    const result = await loadTuiPlugins({ configPath });

    expect(result.loaded).toEqual(["test.p"]);
    expect(result.errors).toHaveLength(2);
    expect(result.errors[0]).toContain("missing.ts");
    expect(result.errors[1]).toContain("kaboom");
    expect(getSlot("home_logo")).toBeTypeOf("function");
});

test("an invalid default export is an error, not a loaded plugin", async () => {
    const dir = makeTempDir();
    writeFile(join(dir, "bad.ts"), 'export default { id: "test.bad" };\n');
    const configPath = writeConfig(dir, { plugin: ["./bad.ts"] });

    const result = await loadTuiPlugins({ configPath });

    expect(result.loaded).toEqual([]);
    expect(result.errors).toHaveLength(1);
    expect(result.errors[0]).toContain("bad.ts");
});

test("an illegal config shape is recorded without throwing", async () => {
    const dir = makeTempDir();
    const configPath = writeConfig(dir, { plugin: "nope" });

    const result = await loadTuiPlugins({ configPath });

    expect(result.loaded).toEqual([]);
    expect(result.errors).toHaveLength(1);
});

test("loading tui.json plugin paths logs the contributions deprecation", async () => {
    const dir = makeTempDir();
    pluginFile(
        dir,
        "good.ts",
        'api.slots.register({ slots: { home_logo: () => null } });',
    );
    const configPath = writeConfig(dir, { plugin: ["./good.ts"] });
    const info = spyOn(console, "info").mockImplementation(() => {});
    try {
        const result = await loadTuiPlugins({ configPath });
        expect(result.loaded).toEqual(["test.p"]);
        expect(info).toHaveBeenCalledTimes(1);
        expect(String(info.mock.calls[0]?.[0])).toContain("deprecated");
        expect(String(info.mock.calls[0]?.[0])).toContain(
            "server contributions",
        );
    } finally {
        info.mockRestore();
    }
});

test("no deprecation log when tui.json lists no plugins", async () => {
    const dir = makeTempDir();
    const configPath = writeConfig(dir, {
        statusline: { enabled: false, items: ["model"] },
    });
    const info = spyOn(console, "info").mockImplementation(() => {});
    try {
        const result = await loadTuiPlugins({ configPath });
        expect(result).toEqual({ loaded: [], errors: [] });
        expect(info).not.toHaveBeenCalled();
    } finally {
        info.mockRestore();
    }
});

test("a tui.json with only a statusline key loads no plugins and no errors", async () => {
    const dir = makeTempDir();
    const configPath = writeConfig(dir, {
        statusline: { enabled: false, items: ["model"] },
    });

    const result = await loadTuiPlugins({ configPath });

    expect(result).toEqual({ loaded: [], errors: [] });
    expect(getSlot("home_logo")).toBeUndefined();
});

test("a top-level array config also loads", async () => {
    const dir = makeTempDir();
    pluginFile(
        dir,
        "good.ts",
        'api.slots.register({ slots: { home_logo: () => null } });',
    );
    const configPath = writeConfig(dir, ["./good.ts"]);

    const result = await loadTuiPlugins({ configPath });

    expect(result.loaded).toEqual(["test.p"]);
    expect(result.errors).toEqual([]);
});

test("later registration replaces a slot and stale unregisters are ignored", () => {
    const first = () => null;
    const second = () => null;
    const unregisterFirst = registerSlot("home_logo", first);
    registerSlot("home_logo", second);

    unregisterFirst();
    expect(getSlot("home_logo")).toBe(second);
});

test("disposeTuiPlugins runs onDispose callbacks once", async () => {
    const dir = makeTempDir();
    pluginFile(
        dir,
        "good.ts",
        [
            "api.lifecycle.onDispose(() => {",
            '  globalThis.__tuiPluginOptions = (globalThis.__tuiPluginOptions ?? 0) + 1;',
            "});",
        ].join("\n"),
    );
    (globalThis as Record<string, unknown>).__tuiPluginOptions = 0;
    const configPath = writeConfig(dir, { plugin: ["./good.ts"] });
    await loadTuiPlugins({ configPath });

    disposeTuiPlugins();
    disposeTuiPlugins();

    expect(
        (globalThis as Record<string, unknown>).__tuiPluginOptions,
    ).toBe(1);
});

test("panel slots stack many contributions ordered by (order, plugin id)", () => {
    registerSlot("sidebar-panel", () => null, {
        pluginId: "zeta",
        id: "z",
        order: 0,
    });
    registerSlot("sidebar-panel", () => null, {
        pluginId: "alpha",
        id: "a",
        order: 0,
    });
    registerSlot("composer-above", () => null, {
        pluginId: "beta",
        id: "b-first",
        order: -1,
    });
    registerSlot("sidebar-panel", () => null, {
        pluginId: "beta",
        id: "b",
        order: -1,
    });

    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
        "b",
        "a",
        "z",
    ]);
    // Slots are independent: the composer-above entry stays out of the sidebar.
    expect(listPanelSlots("composer-above").map((e) => e.id)).toEqual([
        "b-first",
    ]);
});

test("a duplicate panel id disables the later registration and logs it", () => {
    const warn = spyOn(console, "warn").mockImplementation(() => {});
    const first = () => null;
    const unregisterFirst = registerSlot("sidebar-panel", first, {
        pluginId: "p.one",
        id: "board",
    });
    const unregisterSecond = registerSlot("sidebar-panel", () => null, {
        pluginId: "p.two",
        id: "board",
    });

    expect(listPanelSlots("sidebar-panel")).toHaveLength(1);
    expect(listPanelSlots("sidebar-panel")[0]?.renderer).toBe(first);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0]?.[0])).toContain("duplicate");
    expect(String(warn.mock.calls[0]?.[0])).toContain("board");
    warn.mockRestore();

    // The disabled registration cannot unregister the winner.
    unregisterSecond();
    expect(listPanelSlots("sidebar-panel")).toHaveLength(1);
    unregisterFirst();
    expect(listPanelSlots("sidebar-panel")).toEqual([]);
});

test("panel unregister removes only its own contribution", () => {
    const unregister = registerSlot("composer-above", () => null, {
        pluginId: "p.one",
        id: "one",
    });
    registerSlot("composer-above", () => null, {
        pluginId: "p.two",
        id: "two",
    });

    unregister();

    expect(listPanelSlots("composer-above").map((e) => e.id)).toEqual(["two"]);
});

test("renderPanelSlots isolates a throwing renderer", () => {
    registerSlot(
        "sidebar-panel",
        () => {
            throw new Error("kaboom");
        },
        { pluginId: "p.bad", id: "bad" },
    );
    registerSlot("sidebar-panel", () => "ok", {
        pluginId: "p.good",
        id: "good",
    });
    const error = spyOn(console, "error").mockImplementation(() => {});

    const nodes = renderPanelSlots("sidebar-panel", {
        theme: darkTheme,
        sessionId: "s1",
    });

    expect(nodes).toHaveLength(1);
    expect(error).toHaveBeenCalledTimes(1);
    error.mockRestore();
});

test("resetTuiHost clears slots and runs disposers", () => {
    let ran = false;
    registerSlot("home_logo", () => null);
    registerDisposer(() => {
        ran = true;
    });

    resetTuiHost();

    expect(ran).toBe(true);
    expect(getSlot("home_logo")).toBeUndefined();
});

test("LaunchScreen renders the registered home_logo slot", async () => {
    const { testRender } = await import("@opentui/react/test-utils");
    registerSlot("home_logo", () =>
        createElement("text", { content: "PULSE" }),
    );

    const setup = await testRender(
        createElement(
            AppProvider,
            null,
            createElement(LaunchScreen),
        ),
        { width: 100, height: 24 },
    );
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 40));
    }

    const frame = setup.captureCharFrame();
    expect(frame).toContain("PULSE");
    expect(frame).not.toContain("█");
    setup.renderer.destroy();
});
