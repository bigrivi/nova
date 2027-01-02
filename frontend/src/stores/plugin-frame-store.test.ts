import { beforeEach, describe, expect, it } from "vitest";

import type { PluginFrame } from "../lib/session-events";
import { pluginFrameKey, usePluginFrameStore } from "./plugin-frame-store";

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
    it("keys by plugin, kind, and session, with null session as empty", () => {
        expect(pluginFrameKey("board", "tasks", "s-1")).toBe(
            "board::tasks::s-1",
        );
        expect(pluginFrameKey("board", "tasks", null)).toBe("board::tasks::");
    });
});

describe("applyPluginFrame", () => {
    it("stores data under its key and overwrites the same slot", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());
        usePluginFrameStore
            .getState()
            .applyPluginFrame(frame({ data: { rows: [1] } }));

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { rows: [1] },
        });
    });

    it("keeps a null-session slot separate from a session slot", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());
        usePluginFrameStore
            .getState()
            .applyPluginFrame(frame({ sessionId: null, data: "global" }));

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { rows: [] },
            "board::tasks::": "global",
        });
    });
});

describe("replaceRetained", () => {
    it("replaces the whole map, dropping slots the server evicted", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());
        usePluginFrameStore.getState().applyPluginFrame(
            frame({
                kind: "meta",
                sessionId: null,
                data: "stale",
            }),
        );

        usePluginFrameStore
            .getState()
            .replaceRetained([frame({ data: { rows: [2] } })]);

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { rows: [2] },
        });
    });

    it("resets to empty on an empty retained list (old-server snapshot)", () => {
        usePluginFrameStore.getState().applyPluginFrame(frame());

        usePluginFrameStore.getState().replaceRetained([]);

        expect(usePluginFrameStore.getState().dataByKey).toEqual({});
    });
});
