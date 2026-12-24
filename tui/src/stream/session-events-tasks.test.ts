import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import type { NovaTask } from "../api/types.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useTaskStore } from "../stores/task-store.ts";
import { handleFrame } from "./session-events.ts";

function taskFixture(
    overrides: Partial<NovaTask> & { task_id: string },
): NovaTask {
    return {
        kind: "subagent",
        session_id: "s1",
        label: "delegate: build it",
        status: "running",
        background: true,
        created_at_ms: 0,
        started_at_ms: 0,
        finished_at_ms: null,
        timeout_seconds: null,
        exit_code: null,
        output_bytes: 0,
        output_truncated: false,
        result: "",
        error: null,
        progress: null,
        progress_message: null,
        last_activity_at_ms: null,
        metadata: { child_session_id: "child-1" },
        ...overrides,
    };
}

beforeEach(() => {
    useTaskStore.setState({ tasksById: {} });
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
});

afterEach(() => {
    useTaskStore.setState({ tasksById: {} });
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
});

describe("snapshot task frames", () => {
    test("a snapshot carrying tasks replaces the store", () => {
        useTaskStore.getState().replaceTasks([taskFixture({ task_id: "old" })]);
        const a = taskFixture({ task_id: "a" });
        const b = taskFixture({ task_id: "b", status: "queued" });
        handleFrame({ type: "snapshot", active: [], tasks: [a, b] });
        expect(useTaskStore.getState().tasksById).toEqual({ a, b });
    });

    test("snapshot tasks keeps only objects with a string task_id", () => {
        const a = taskFixture({ task_id: "a" });
        handleFrame({
            type: "snapshot",
            active: [],
            tasks: [a, null, "x", 42, [], {}, { task_id: 42 }],
        });
        expect(useTaskStore.getState().tasksById).toEqual({ a });
    });

    test("a snapshot without a tasks array leaves the store alone", () => {
        const a = taskFixture({ task_id: "a" });
        useTaskStore.getState().replaceTasks([a]);
        handleFrame({ type: "snapshot", active: [] });
        handleFrame({ type: "snapshot", active: [], tasks: "nope" });
        expect(useTaskStore.getState().tasksById).toEqual({ a });
    });
});

describe("task frames", () => {
    test("a task frame upserts one task", () => {
        const a = taskFixture({ task_id: "a" });
        handleFrame({ type: "task", task: a });
        expect(useTaskStore.getState().tasksById).toEqual({ a });

        const updated = taskFixture({ task_id: "a", status: "succeeded" });
        const b = taskFixture({ task_id: "b" });
        handleFrame({ type: "task", task: updated });
        handleFrame({ type: "task", task: b });
        expect(useTaskStore.getState().tasksById).toEqual({ a: updated, b });
    });

    test("malformed task frames are ignored without throwing", () => {
        const bad = [
            { type: "task" },
            { type: "task", task: null },
            { type: "task", task: "x" },
            { type: "task", task: 42 },
            { type: "task", task: [] },
            { type: "task", task: {} },
            { type: "task", task: { task_id: 42 } },
            { type: "task", task: { task_id: null } },
        ];
        for (const frame of bad) {
            expect(() => handleFrame(frame)).not.toThrow();
        }
        expect(useTaskStore.getState().tasksById).toEqual({});
    });
});
