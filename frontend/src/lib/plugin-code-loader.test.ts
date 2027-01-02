// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from "vitest";

import type { GuiPluginContext } from "@nova/gui-sdk";

import { apiFetch } from "./nova-api";
import {
    disposeAllGuiCodeEntrypoints,
    getCodePanels,
    loadGuiCodeEntrypoints,
    type GuiCodeImporter,
} from "./plugin-code-loader";
import type { NovaPluginContribution } from "../types/nova";

vi.mock("./nova-api", () => ({
    apiFetch: vi.fn(async () => new Response("{}")),
}));

function contribution(
    plugin: string,
    url: string,
    overrides: Partial<NovaPluginContribution> = {},
): NovaPluginContribution {
    return {
        plugin,
        id: `${plugin}-main`,
        client: "both",
        slot: "gui-right-panel",
        order: 0,
        kind: "code",
        entrypoints: { gui: url },
        ...overrides,
    };
}

function fakeImporter(
    modules: Record<string, unknown>,
): ReturnType<typeof vi.fn<GuiCodeImporter>> {
    return vi.fn<GuiCodeImporter>(async (url: string) => {
        if (!(url in modules)) throw new Error(`no module for ${url}`);
        return modules[url];
    });
}

afterEach(() => {
    disposeAllGuiCodeEntrypoints();
    vi.mocked(apiFetch).mockClear();
    vi.restoreAllMocks();
});

describe("loadGuiCodeEntrypoints", () => {
    it("registers panels through ctx with descriptor defaults, and dispose removes them", async () => {
        let registration: { dispose(): void } | undefined;
        const importer = fakeImporter({
            "/entry-a": {
                default: {
                    setup(ctx: GuiPluginContext) {
                        // `render` is accepted structurally by the host loader.
                        registration = ctx.panels.register({
                            id: "panel-a",
                            kind: "code",
                            render: () => null,
                        } as never);
                    },
                },
            },
        });

        await loadGuiCodeEntrypoints(
            [contribution("plug-a", "/entry-a")],
            importer,
        );

        const panels = getCodePanels();
        expect(panels).toHaveLength(1);
        expect(panels[0]).toMatchObject({
            plugin: "plug-a",
            id: "panel-a",
            client: "both",
            slot: "gui-right-panel",
            order: 100,
            kind: "code",
        });
        expect(typeof panels[0].code).toBe("function");

        registration?.dispose();
        expect(getCodePanels()).toHaveLength(0);
        registration?.dispose();
        expect(getCodePanels()).toHaveLength(0);
    });

    it("keeps explicit slot, order, and kind from the panel descriptor", async () => {
        const importer = fakeImporter({
            "/entry-a": {
                setup(ctx: GuiPluginContext) {
                    ctx.panels.register({
                        id: "panel-a",
                        slot: "side-panel",
                        order: 5,
                        kind: "list",
                    });
                },
            },
        });

        await loadGuiCodeEntrypoints(
            [contribution("plug-a", "/entry-a")],
            importer,
        );

        expect(getCodePanels()[0]).toMatchObject({
            slot: "side-panel",
            order: 5,
            kind: "list",
        });
    });

    it("wires ctx pluginId, options, data hook, and fetchPluginRoute", async () => {
        let captured: GuiPluginContext | undefined;
        const importer = fakeImporter({
            "/entry-a": {
                default: {
                    setup(ctx: GuiPluginContext) {
                        captured = ctx;
                    },
                },
            },
        });

        await loadGuiCodeEntrypoints(
            [contribution("plug-a", "/entry-a", { options: { flag: true } })],
            importer,
        );

        expect(captured?.pluginId).toBe("plug-a");
        expect(captured?.options).toEqual({ flag: true });
        expect(typeof captured?.data).toBe("function");

        await captured?.fetchPluginRoute("items?x=1");
        expect(apiFetch).toHaveBeenCalledWith(
            "/api/plugins/plug-a/items?x=1",
            undefined,
        );

        await captured?.fetchPluginRoute("/items", { method: "POST" });
        expect(apiFetch).toHaveBeenLastCalledWith(
            "/api/plugins/plug-a/items",
            { method: "POST" },
        );
    });

    it("loads once per plugin+url across duplicate items and repeat calls", async () => {
        const setup = vi.fn((ctx: GuiPluginContext) => {
            ctx.panels.register({ id: "panel-a", slot: "gui-right-panel", kind: "code" });
        });
        const importer = fakeImporter({ "/entry-a": { setup } });
        const items = [
            contribution("plug-a", "/entry-a", { id: "one" }),
            contribution("plug-a", "/entry-a", { id: "two" }),
        ];

        await loadGuiCodeEntrypoints(items, importer);
        await loadGuiCodeEntrypoints(items, importer);

        expect(importer).toHaveBeenCalledTimes(1);
        expect(setup).toHaveBeenCalledTimes(1);
        expect(getCodePanels()).toHaveLength(1);
    });

    it("resolves named setup and function-default modules", async () => {
        const importer = fakeImporter({
            "/entry-a": {
                setup(ctx: GuiPluginContext) {
                    ctx.panels.register({ id: "named", slot: "gui-right-panel", kind: "code" });
                },
            },
            "/entry-b": (ctx: GuiPluginContext) => {
                ctx.panels.register({ id: "fn-default", slot: "gui-right-panel", kind: "code" });
            },
        });

        await loadGuiCodeEntrypoints(
            [
                contribution("plug-a", "/entry-a"),
                contribution("plug-b", "/entry-b"),
            ],
            importer,
        );

        expect(getCodePanels().map((panel) => panel.id)).toEqual([
            "named",
            "fn-default",
        ]);
    });

    it("isolates a setup that throws from other plugins", async () => {
        const errorSpy = vi
            .spyOn(console, "error")
            .mockImplementation(() => undefined);
        const importer = fakeImporter({
            "/entry-bad": {
                setup(ctx: GuiPluginContext) {
                    ctx.panels.register({ id: "half", slot: "gui-right-panel", kind: "code" });
                    throw new Error("boom");
                },
            },
            "/entry-good": {
                setup(ctx: GuiPluginContext) {
                    ctx.panels.register({ id: "good", slot: "gui-right-panel", kind: "code" });
                },
            },
        });

        await loadGuiCodeEntrypoints(
            [
                contribution("plug-bad", "/entry-bad"),
                contribution("plug-good", "/entry-good"),
            ],
            importer,
        );

        expect(getCodePanels().map((panel) => panel.id)).toEqual(["good"]);
        expect(errorSpy).toHaveBeenCalledWith(
            expect.stringContaining("plug-bad"),
            expect.any(Error),
        );
    });

    it("warns and skips a module with no setup export", async () => {
        const warnSpy = vi
            .spyOn(console, "warn")
            .mockImplementation(() => undefined);
        const importer = fakeImporter({ "/entry-a": { default: {} } });

        await loadGuiCodeEntrypoints(
            [contribution("plug-a", "/entry-a")],
            importer,
        );

        expect(getCodePanels()).toHaveLength(0);
        expect(warnSpy).toHaveBeenCalledWith(
            expect.stringContaining("plug-a"),
        );
    });

    it("disposes the old entrypoint when its url disappears or changes", async () => {
        const disposeA = vi.fn();
        const disposeB = vi.fn();
        const importer = fakeImporter({
            "/entry-a": {
                setup(ctx: GuiPluginContext) {
                    ctx.panels.register({ id: "panel-a", slot: "gui-right-panel", kind: "code" });
                    return { dispose: disposeA };
                },
            },
            "/entry-b": {
                setup(ctx: GuiPluginContext) {
                    ctx.panels.register({ id: "panel-b", slot: "gui-right-panel", kind: "code" });
                    return { dispose: disposeB };
                },
            },
        });

        await loadGuiCodeEntrypoints(
            [contribution("plug-a", "/entry-a")],
            importer,
        );
        expect(getCodePanels().map((panel) => panel.id)).toEqual(["panel-a"]);

        await loadGuiCodeEntrypoints(
            [contribution("plug-a", "/entry-b")],
            importer,
        );
        expect(disposeA).toHaveBeenCalledTimes(1);
        expect(getCodePanels().map((panel) => panel.id)).toEqual(["panel-b"]);

        await loadGuiCodeEntrypoints([], importer);
        expect(disposeB).toHaveBeenCalledTimes(1);
        expect(getCodePanels()).toHaveLength(0);
    });
});
