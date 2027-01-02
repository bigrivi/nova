import { beforeEach, describe, expect, test } from "bun:test";
import {
    parsePluginFrame,
    pluginFrameKey,
    usePluginFrameStore,
    type PluginFrame,
} from "./plugin-frame-store.ts";

function frame(overrides: Partial<PluginFrame> = {}): PluginFrame {
    return {
        type: "plugin",
        pluginId: "board",
        kind: "tasks",
        sessionId: "s-1",
        data: { rows: [] },
        ...overrides,
    };
}

beforeEach(() => {
    usePluginFrameStore.getState().clear();
});

describe("pluginFrameKey", () => {
    test("keys by plugin, kind, and session, with null session as empty", () => {
        expect(pluginFrameKey("board", "tasks", "s-1")).toBe(
            "board::tasks::s-1",
        );
        expect(pluginFrameKey("board", "tasks", null)).toBe("board::tasks::");
    });
});

describe("applyPluginFrame / replaceRetained", () => {
    test("apply stores under its key and overwrites the same slot", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());
        usePluginFrameStore
            .getState()
            .applyPluginFrame(frame({ data: { rows: [1] } }));

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { rows: [1] },
        });
    });

    test("a null-session slot stays separate from a session slot", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());
        usePluginFrameStore
            .getState()
            .applyPluginFrame(frame({ sessionId: null, data: "global" }));

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { rows: [] },
            "board::tasks::": "global",
        });
    });

    test("replaceRetained drops slots the server evicted", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());
        usePluginFrameStore
            .getState()
            .applyPluginFrame(frame({ kind: "meta", data: "stale" }));

        usePluginFrameStore
            .getState()
            .replaceRetained([frame({ data: { rows: [2] } })]);

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { rows: [2] },
        });
    });
});

describe("parsePluginFrame", () => {
    test("decodes a well-formed frame, normalizing absent session/data", () => {
        expect(
            parsePluginFrame({ plugin_id: "board", kind: "tasks" }),
        ).toEqual({
            type: "plugin",
            pluginId: "board",
            kind: "tasks",
            sessionId: null,
            data: null,
        });
        expect(
            parsePluginFrame({
                type: "plugin",
                plugin_id: "board",
                kind: "tasks",
                session_id: null,
                data: 0,
            }),
        ).toEqual({
            type: "plugin",
            pluginId: "board",
            kind: "tasks",
            sessionId: null,
            data: 0,
        });
    });

    test("rejects malformed frames", () => {
        const bad = [
            null,
            "x",
            [],
            { plugin_id: "p" },
            { kind: "k" },
            { plugin_id: 1, kind: "k" },
            { plugin_id: "p", kind: "k", session_id: 7 },
            { type: "task", plugin_id: "p", kind: "k" },
        ];
        for (const entry of bad) {
            expect(parsePluginFrame(entry)).toBeNull();
        }
    });
});
