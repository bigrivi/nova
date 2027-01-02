import { afterEach, expect, test } from "bun:test";

import {
    listPanelSlots,
    registerSlot,
    resetTuiHost,
} from "../plugins/registry.ts";
import { usePluginFrameStore } from "../stores/plugin-frame-store.ts";
import {
    parsePluginContributions,
    refreshPluginContributions,
    registerPluginContributions,
    subscribeToContributionChanges,
} from "./contributions.ts";

afterEach(() => {
    resetTuiHost();
    usePluginFrameStore.getState().clear();
});

const BOARD = {
    plugin: "nova.tasks",
    id: "board",
    client: "tui",
    slot: "sidebar-panel",
    order: 5,
    kind: "task-board",
    props: {},
};

test("parses a tui task-board contribution", () => {
    expect(parsePluginContributions({ items: [BOARD] })).toEqual([
        {
            plugin: "nova.tasks",
            id: "board",
            slot: "sidebar-panel",
            order: 5,
            kind: "task-board",
            props: {},
        },
    ]);
});

test("keeps client both and defaults a missing order to 0", () => {
    const { order: _order, ...rest } = BOARD;
    const parsed = parsePluginContributions({
        items: [{ ...rest, client: "both", slot: "composer-above" }],
    });
    expect(parsed).toHaveLength(1);
    expect(parsed[0]?.order).toBe(0);
    expect(parsed[0]?.slot).toBe("composer-above");
});

test("skips gui, unknown slot, unknown kind, and malformed items silently", () => {
    const parsed = parsePluginContributions({
        items: [
            { ...BOARD, client: "gui" },
            { ...BOARD, slot: "nowhere" },
            { ...BOARD, kind: "mystery" },
            { ...BOARD, plugin: "" },
            { ...BOARD, id: 42 },
            null,
            "nope",
            BOARD,
        ],
    });
    expect(parsed.map((c) => c.id)).toEqual(["board"]);
});

test("non-object payloads parse to nothing", () => {
    expect(parsePluginContributions(null)).toEqual([]);
    expect(parsePluginContributions({})).toEqual([]);
    expect(parsePluginContributions({ items: "nope" })).toEqual([]);
});

const LIST = {
    plugin: "plug",
    id: "items",
    client: "both",
    slot: "side-panel",
    order: 1,
    kind: "list",
    props: { title: "Items" },
    data: { route: "/items", refresh_on: "items-changed" },
    actions: [
        {
            id: "done",
            label: "Done",
            route: "/items/{item_id}/done",
            method: "POST",
            scope: "session",
        },
    ],
};

test("parses generic kinds and maps side-panel to sidebar-panel", () => {
    expect(parsePluginContributions({ items: [LIST] })).toEqual([
        {
            plugin: "plug",
            id: "items",
            slot: "sidebar-panel",
            order: 1,
            kind: "list",
            props: { title: "Items" },
            data: { route: "/items", refresh_on: "items-changed" },
            actions: [
                {
                    id: "done",
                    label: "Done",
                    route: "/items/{item_id}/done",
                    method: "POST",
                    scope: "session",
                },
            ],
        },
    ]);
    for (const kind of ["key-value", "markdown"] as const) {
        const parsed = parsePluginContributions({
            items: [{ ...LIST, kind }],
        });
        expect(parsed[0]?.kind).toBe(kind);
        expect(parsed[0]?.slot).toBe("sidebar-panel");
    }
});

test("parses entrypoints defensively", () => {
    const parsed = parsePluginContributions({
        items: [
            {
                ...BOARD,
                entrypoints: {
                    gui: "/api/plugins/nova.tasks/_entrypoint/gui",
                    tui: "/api/plugins/nova.tasks/_entrypoint/tui",
                    tuiPath: "/home/u/.nova/plugins/nova.tasks/tui.ts",
                    extra: 42,
                },
            },
            { ...BOARD, id: "bad-gui", entrypoints: { gui: 42, tui: "" } },
            { ...BOARD, id: "no-entry", entrypoints: "nope" },
        ],
    });
    expect(parsed).toHaveLength(3);
    expect(parsed[0]?.entrypoints).toEqual({
        gui: "/api/plugins/nova.tasks/_entrypoint/gui",
        tui: "/api/plugins/nova.tasks/_entrypoint/tui",
        tuiPath: "/home/u/.nova/plugins/nova.tasks/tui.ts",
    });
    expect(parsed[1]?.entrypoints).toBeUndefined();
    expect(parsed[2]?.entrypoints).toBeUndefined();
});

test("keeps a code-entrypoint-only item without a descriptor", () => {
    const parsed = parsePluginContributions({
        items: [
            {
                plugin: "codep",
                id: "main",
                client: "tui",
                entrypoints: { tuiPath: "/home/u/.nova/plugins/codep/tui.ts" },
            },
            {
                plugin: "guip",
                id: "main",
                client: "gui",
                entrypoints: { tuiPath: "/home/u/.nova/plugins/guip/tui.ts" },
            },
        ],
    });
    expect(parsed).toHaveLength(1);
    expect(parsed[0]?.plugin).toBe("codep");
    expect(parsed[0]?.slot).toBeUndefined();
    expect(parsed[0]?.kind).toBeUndefined();
    expect(parsed[0]?.entrypoints?.tuiPath).toContain("codep");
    expect(registerPluginContributions(parsed)).toEqual([]);
});

test("drops malformed data and actions without dropping the contribution", () => {
    const parsed = parsePluginContributions({
        items: [
            {
                ...LIST,
                data: { route: 42, refresh_on: 7 },
                actions: [
                    { id: "ok", label: "Ok", route: "/x", method: "POST" },
                    { id: "bad", label: "Bad", route: "/y" },
                    { label: "No id", route: "/z", method: "GET" },
                    "nope",
                ],
            },
            { ...LIST, id: "kv", kind: "key-value", data: "nope", actions: "nope" },
        ],
    });
    expect(parsed).toHaveLength(2);
    expect(parsed[0]?.data).toBeUndefined();
    expect(parsed[0]?.actions).toEqual([
        { id: "ok", label: "Ok", route: "/x", method: "POST" },
    ]);
    expect(parsed[1]?.data).toBeUndefined();
    expect(parsed[1]?.actions).toBeUndefined();
});

test("registering a contribution puts the board in its slot", () => {
    const unregister = registerPluginContributions(
        parsePluginContributions({ items: [BOARD] }),
    );
    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
        "board",
    ]);
    expect(listPanelSlots("sidebar-panel")[0]?.pluginId).toBe("nova.tasks");
    unregister[0]?.();
    expect(listPanelSlots("sidebar-panel")).toEqual([]);
});

test("registering a list contribution puts it in the sidebar slot", () => {
    const unregister = registerPluginContributions(
        parsePluginContributions({ items: [LIST] }),
    );
    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual(["items"]);
    unregister[0]?.();
    expect(listPanelSlots("sidebar-panel")).toEqual([]);
});

test("refresh replaces descriptor panels but keeps code-registered ones", async () => {
    registerSlot("sidebar-panel", () => null, {
        pluginId: "code-plugin",
        id: "code-panel",
    });
    const board = parsePluginContributions({ items: [BOARD] });
    const list = parsePluginContributions({ items: [LIST] });
    expect(
        await refreshPluginContributions(async () => board),
    ).toBe(true);
    expect(
        listPanelSlots("sidebar-panel").map((e) => e.id),
    ).toContain("board");

    expect(await refreshPluginContributions(async () => list)).toBe(true);
    const ids = listPanelSlots("sidebar-panel").map((e) => e.id);
    expect(ids).toContain("items");
    expect(ids).toContain("code-panel");
    expect(ids).not.toContain("board");
});

test("refresh failure keeps the last good descriptor set", async () => {
    const board = parsePluginContributions({ items: [BOARD] });
    expect(
        await refreshPluginContributions(async () => board),
    ).toBe(true);
    const originalError = console.error;
    console.error = () => {};
    try {
        expect(
            await refreshPluginContributions(async () => {
                throw new Error("down");
            }),
        ).toBe(false);
    } finally {
        console.error = originalError;
    }
    expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
        "board",
    ]);
});

test("a contributions-changed frame refreshes registrations for any session", async () => {
    let next = parsePluginContributions({ items: [BOARD] });
    let fetches = 0;
    const fetcher = async () => {
        fetches += 1;
        return next;
    };
    const unsubscribe = subscribeToContributionChanges(fetcher);
    try {
        expect(await refreshPluginContributions(fetcher)).toBe(true);
        expect(listPanelSlots("sidebar-panel").map((e) => e.id)).toEqual([
            "board",
        ]);

        usePluginFrameStore.getState().applyPluginFrame({
            type: "plugin",
            pluginId: "other",
            kind: "contributions-changed",
            sessionId: "s1",
            data: {},
        });
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(fetches).toBe(1);

        next = [];
        usePluginFrameStore.getState().applyPluginFrame({
            type: "plugin",
            pluginId: "nova",
            kind: "contributions-changed",
            sessionId: "other-session",
            data: {},
        });
        await new Promise((resolve) => setTimeout(resolve, 0));
        expect(fetches).toBe(2);
        expect(listPanelSlots("sidebar-panel")).toEqual([]);
    } finally {
        unsubscribe();
    }
});
