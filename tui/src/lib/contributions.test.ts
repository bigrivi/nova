import { afterEach, expect, test } from "bun:test";

import { listPanelSlots, resetTuiHost } from "../plugins/registry.ts";
import {
    parsePluginContributions,
    registerPluginContributions,
} from "./contributions.ts";

afterEach(() => {
    resetTuiHost();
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
