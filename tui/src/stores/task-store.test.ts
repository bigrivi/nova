import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import type { NovaTask } from "../api/types.ts";
import { useTaskStore } from "./task-store.ts";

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
});

afterEach(() => {
    useTaskStore.setState({ tasksById: {} });
});

describe("replaceTasks", () => {
    test("keys tasks by task_id", () => {
        const a = taskFixture({ task_id: "a" });
        const b = taskFixture({ task_id: "b", status: "queued" });
        useTaskStore.getState().replaceTasks([a, b]);
        expect(useTaskStore.getState().tasksById).toEqual({ a, b });
    });

    test("drops old tasks not in the replacement", () => {
        useTaskStore.getState().replaceTasks([taskFixture({ task_id: "old" })]);
        const fresh = taskFixture({ task_id: "fresh" });
        useTaskStore.getState().replaceTasks([fresh]);
        expect(useTaskStore.getState().tasksById).toEqual({ fresh });
    });
});

describe("upsertTask", () => {
    test("adds a new task", () => {
        const a = taskFixture({ task_id: "a" });
        useTaskStore.getState().upsertTask(a);
        expect(useTaskStore.getState().tasksById).toEqual({ a });
    });

    test("updates one task while keeping the others", () => {
        const a = taskFixture({ task_id: "a" });
        const b = taskFixture({ task_id: "b" });
        useTaskStore.getState().replaceTasks([a, b]);
        const updated = taskFixture({ task_id: "a", status: "succeeded" });
        useTaskStore.getState().upsertTask(updated);
        expect(useTaskStore.getState().tasksById).toEqual({ a: updated, b });
    });
});
