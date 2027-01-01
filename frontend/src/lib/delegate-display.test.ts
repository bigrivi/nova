import { describe, expect, it } from "vitest";

import type { NovaBackgroundTask } from "../types/nova";
import { delegateKind, delegateRows } from "./delegate-display";

function task(
    overrides: Partial<NovaBackgroundTask> & { task_id: string },
): NovaBackgroundTask {
    return {
        kind: "subagent",
        session_id: "s1",
        label: "lane",
        status: "running",
        background: true,
        created_at_ms: 0,
        started_at_ms: 0,
        finished_at_ms: null,
        timeout_seconds: 0,
        exit_code: null,
        output_bytes: 0,
        output_truncated: false,
        result: "",
        error: null,
        progress: null,
        progress_message: null,
        last_activity_at_ms: null,
        ...overrides,
    };
}

describe("delegateKind", () => {
    it("recognizes built-in and plugin-prefixed delegate tools", () => {
        expect(delegateKind("delegate_lanes")).toBe("lanes");
        expect(delegateKind("plugin__oh-my-nova-slim__delegate_lanes")).toBe(
            "lanes",
        );
        expect(delegateKind("delegate_to_agent")).toBe("single");
        expect(
            delegateKind("plugin__other__delegate_to_agent"),
        ).toBe("single");
        expect(delegateKind("read")).toBeNull();
    });
});

describe("delegateRows", () => {
    it("shows Delegating before the lanes arguments arrive", () => {
        const view = delegateRows(
            {
                toolName: "plugin__oh-my-nova-slim__delegate_lanes",
                args: {},
                argsText: "",
                status: { type: "running" },
            },
            {},
        );
        expect(view).toEqual({ delegating: true, rows: [] });
    });

    it("maps lanes to live background task statuses", () => {
        const tasksById = {
            t1: task({ task_id: "t1", status: "running" }),
            t2: task({ task_id: "t2", status: "succeeded" }),
            t3: task({ task_id: "t3", status: "failed" }),
        };
        const view = delegateRows(
            {
                toolName: "plugin__oh-my-nova-slim__delegate_lanes",
                args: {
                    lanes: [
                        { target: "explorer", description: "Check docker" },
                        { target: "fixer", description: "Fix tests" },
                        { target: "oracle", description: "Review risk" },
                    ],
                },
                result: "dispatched 3 lanes: t1, t2, t3",
                status: { type: "complete" },
            },
            tasksById,
        );
        expect(view.delegating).toBe(false);
        expect(view.rows.map((row) => row.label)).toEqual([
            "Explorer Subagent — Check docker",
            "Fixer Subagent — Fix tests",
            "Oracle Subagent — Review risk",
        ]);
        expect(view.rows.map((row) => row.status)).toEqual([
            "running",
            "done",
            "error",
        ]);
    });

    it("keeps a completed dispatch spinning until the task record arrives", () => {
        const view = delegateRows(
            {
                toolName: "delegate_lanes",
                args: { lanes: [{ target: "fixer", description: "Do it" }] },
                result: "dispatched 1 lanes: missing-id",
                status: { type: "complete" },
            },
            {},
        );
        expect(view.rows[0]?.status).toBe("running");
    });

    it("parses a single delegate task id and title fallback", () => {
        const view = delegateRows(
            {
                toolName: "delegate_to_agent",
                args: { target: "fixer", task: "A very long task title" },
                result:
                    "Sub-agent 'fixer' started in the background (task t9).",
                status: { type: "complete" },
            },
            { t9: task({ task_id: "t9", status: "succeeded" }) },
        );
        expect(view.rows[0]).toMatchObject({
            label: "Fixer Subagent — A very long task title",
            status: "done",
        });
    });

    it("handles errors without a task record", () => {
        const view = delegateRows(
            {
                toolName: "delegate_to_agent",
                args: { target: "fixer", description: "Bad lane" },
                result: "not allowed",
                status: { type: "complete" },
                isError: true,
            },
            {},
        );
        expect(view.rows[0]?.status).toBe("error");
    });
});
