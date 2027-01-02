import { describe, expect, it } from "vitest";

import { matchingPlan, parseSessionFrame } from "./session-events";
import type { NovaBackgroundTask, NovaPlan } from "../types/nova";

function task(taskId: string): NovaBackgroundTask {
    return {
        task_id: taskId,
        kind: "shell",
        session_id: "s-1",
        label: "run",
        status: "running",
        background: true,
        created_at_ms: 1,
        started_at_ms: null,
        finished_at_ms: null,
        timeout_seconds: 30,
        exit_code: null,
        output_bytes: 0,
        output_truncated: false,
        result: "",
        error: null,
        progress: null,
        progress_message: null,
        last_activity_at_ms: null,
    };
}

describe("parseSessionFrame", () => {
    it("returns null for malformed JSON", () => {
        expect(parseSessionFrame("not json")).toBeNull();
    });

    it("returns null for non-object JSON bodies", () => {
        expect(parseSessionFrame("123")).toBeNull();
        expect(parseSessionFrame("null")).toBeNull();
        expect(parseSessionFrame('"snapshot"')).toBeNull();
    });

    it("returns null for an unknown frame type", () => {
        expect(parseSessionFrame(JSON.stringify({ type: "nope" }))).toBeNull();
        expect(parseSessionFrame(JSON.stringify({ foo: "bar" }))).toBeNull();
    });

    it("decodes a snapshot frame", () => {
        const frame = parseSessionFrame(
            JSON.stringify({
                type: "snapshot",
                active: ["a", "b"],
                tasks: [task("t-1")],
            }),
        );
        expect(frame).toEqual({
            type: "snapshot",
            active: ["a", "b"],
            tasks: [task("t-1")],
            plugins: [],
        });
    });

    it("defaults snapshot active and tasks to empty arrays when missing", () => {
        expect(parseSessionFrame(JSON.stringify({ type: "snapshot" }))).toEqual({
            type: "snapshot",
            active: [],
            tasks: [],
            plugins: [],
        });
    });

    it("ignores non-array snapshot active/tasks rather than passing them through", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({ type: "snapshot", active: "a", tasks: 3 }),
            ),
        ).toEqual({ type: "snapshot", active: [], tasks: [], plugins: [] });
    });

    it("decodes a state delta frame", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "state",
                    session_id: "s-1",
                    state: "active",
                }),
            ),
        ).toEqual({ type: "state", sessionId: "s-1", state: "active" });
    });

    it("drops a state frame missing session_id or state", () => {
        expect(
            parseSessionFrame(JSON.stringify({ type: "state", state: "active" })),
        ).toBeNull();
        expect(
            parseSessionFrame(
                JSON.stringify({ type: "state", session_id: "s-1" }),
            ),
        ).toBeNull();
    });

    it("decodes a task frame", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({ type: "task", task: task("t-9") }),
            ),
        ).toEqual({ type: "task", task: task("t-9") });
    });

    it("drops a task frame with no task object", () => {
        expect(parseSessionFrame(JSON.stringify({ type: "task" }))).toBeNull();
        expect(
            parseSessionFrame(JSON.stringify({ type: "task", task: "x" })),
        ).toBeNull();
    });

    it("decodes a title frame", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "title",
                    session_id: "s-2",
                    title: "Renamed",
                }),
            ),
        ).toEqual({ type: "title", sessionId: "s-2", title: "Renamed" });
    });

    it("drops a title frame missing session_id or title", () => {
        expect(
            parseSessionFrame(JSON.stringify({ type: "title", title: "x" })),
        ).toBeNull();
        expect(
            parseSessionFrame(
                JSON.stringify({ type: "title", session_id: "s-2" }),
            ),
        ).toBeNull();
    });

    it("decodes a plan frame", () => {
        const plan: NovaPlan = {
            goal: "Ship it",
            steps: [
                { id: "1", content: "Do it", status: "pending" },
            ],
        };
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plan",
                    session_id: "s-1",
                    plan,
                }),
            ),
        ).toEqual({ type: "plan", sessionId: "s-1", plan });
    });

    it("drops a plan frame missing session_id or with a non-object plan", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({ type: "plan", plan: { goal: "", steps: [] } }),
            ),
        ).toBeNull();
        expect(
            parseSessionFrame(
                JSON.stringify({ type: "plan", session_id: "s-1" }),
            ),
        ).toBeNull();
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plan",
                    session_id: "s-1",
                    plan: null,
                }),
            ),
        ).toBeNull();
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plan",
                    session_id: "s-1",
                    plan: [],
                }),
            ),
        ).toBeNull();
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plan",
                    session_id: "s-1",
                    plan: "x",
                }),
            ),
        ).toBeNull();
    });

    it("decodes a plugin frame with session and data passthrough", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plugin",
                    plugin_id: "board",
                    kind: "tasks",
                    session_id: "s-1",
                    data: { rows: [1, 2] },
                }),
            ),
        ).toEqual({
            type: "plugin",
            pluginId: "board",
            kind: "tasks",
            sessionId: "s-1",
            data: { rows: [1, 2] },
        });
    });

    it("normalizes a null or absent plugin session_id and data", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plugin",
                    plugin_id: "board",
                    kind: "tasks",
                    session_id: null,
                    data: null,
                }),
            ),
        ).toEqual({
            type: "plugin",
            pluginId: "board",
            kind: "tasks",
            sessionId: null,
            data: null,
        });
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plugin",
                    plugin_id: "board",
                    kind: "tasks",
                }),
            ),
        ).toEqual({
            type: "plugin",
            pluginId: "board",
            kind: "tasks",
            sessionId: null,
            data: null,
        });
    });

    it("passes scalar plugin data through untouched", () => {
        expect(
            parseSessionFrame(
                JSON.stringify({
                    type: "plugin",
                    plugin_id: "p",
                    kind: "counter",
                    data: 0,
                }),
            ),
        ).toEqual({
            type: "plugin",
            pluginId: "p",
            kind: "counter",
            sessionId: null,
            data: 0,
        });
    });

    it("drops malformed plugin frames", () => {
        const bad = [
            { type: "plugin", kind: "k", data: 1 },
            { type: "plugin", plugin_id: "p", data: 1 },
            { type: "plugin", plugin_id: 3, kind: "k", data: 1 },
            { type: "plugin", plugin_id: "p", kind: null, data: 1 },
            { type: "plugin", plugin_id: "p", kind: "k", session_id: 7 },
            { type: "plugin", plugin_id: "p", kind: "k", session_id: {} },
            { type: "plugin", plugin_id: "p", kind: "k", session_id: [] },
        ];
        for (const entry of bad) {
            expect(parseSessionFrame(JSON.stringify(entry))).toBeNull();
        }
    });

    it("parses and filters snapshot plugins, keeping only well-formed frames", () => {
        const frame = parseSessionFrame(
            JSON.stringify({
                type: "snapshot",
                plugins: [
                    {
                        type: "plugin",
                        plugin_id: "board",
                        kind: "tasks",
                        session_id: "s-1",
                        data: [1],
                    },
                    { plugin_id: "board", kind: "meta", data: "ok" },
                    { type: "plugin", plugin_id: 1, kind: "x", data: null },
                    { type: "task", task: {} },
                    "nope",
                    null,
                ],
            }),
        );
        expect(frame).toEqual({
            type: "snapshot",
            active: [],
            tasks: [],
            plugins: [
                {
                    type: "plugin",
                    pluginId: "board",
                    kind: "tasks",
                    sessionId: "s-1",
                    data: [1],
                },
                {
                    type: "plugin",
                    pluginId: "board",
                    kind: "meta",
                    sessionId: null,
                    data: "ok",
                },
            ],
        });
    });
});

describe("matchingPlan", () => {
    const plan: NovaPlan = { goal: "Ship it", steps: [] };

    it("returns the plan when the frame targets the thread", () => {
        expect(
            matchingPlan(
                { type: "plan", sessionId: "s-1", plan },
                "s-1",
            ),
        ).toEqual(plan);
    });

    it("returns null for a different thread, no thread, or other frames", () => {
        expect(
            matchingPlan(
                { type: "plan", sessionId: "s-1", plan },
                "s-2",
            ),
        ).toBeNull();
        expect(
            matchingPlan(
                { type: "plan", sessionId: "s-1", plan },
                null,
            ),
        ).toBeNull();
        expect(
            matchingPlan(
                { type: "state", sessionId: "s-1", state: "active" },
                "s-1",
            ),
        ).toBeNull();
    });
});
