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
