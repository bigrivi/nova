import { describe, expect, test } from "bun:test";
import type { NovaTask } from "../api/types.ts";
import type { ToolCallPart } from "../stores/chat-store.ts";
import {
    delegateKind,
    delegateRows,
    parseDelegateLanes,
    parseDelegateTaskIds,
} from "./delegate.ts";

function task(overrides: Partial<NovaTask> & { task_id: string }): NovaTask {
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
        metadata: {},
        ...overrides,
    };
}

function part(overrides: Partial<ToolCallPart>): ToolCallPart {
    return {
        type: "tool-call",
        toolCallId: "call-1",
        toolName: "delegate_lanes",
        argsText: "",
        args: null,
        outputText: "",
        status: "running",
        ...overrides,
    };
}

describe("delegateKind", () => {
    test("names the plain and plugin-prefixed forms", () => {
        expect(delegateKind("delegate_lanes")).toBe("lanes");
        expect(delegateKind("delegate_to_agent")).toBe("single");
        expect(delegateKind("plugin__oh-my-nova-slim__delegate_lanes")).toBe(
            "lanes",
        );
        expect(
            delegateKind("plugin__other__delegate_to_agent"),
        ).toBe("single");
        expect(delegateKind("message_subagent")).toBeNull();
        expect(delegateKind("shell")).toBeNull();
    });
});

describe("delegateRows", () => {
    test("args still streaming shows the delegating placeholder", () => {
        expect(delegateRows(part({}), {})).toEqual({
            delegating: true,
            rows: [],
        });
    });

    test("args null before any output falls back to one row", () => {
        expect(delegateRows(part({ status: "error" }), {})).toEqual({
            delegating: false,
            rows: [{ target: "", label: "Subagent", status: "error" }],
        });
        expect(delegateRows(part({ status: "done" }), {}).rows).toEqual([
            { target: "", label: "Subagent", status: "done" },
        ]);
    });

    test("lanes zip output ids and map task statuses", () => {
        const lanesPart = part({
            status: "done",
            args: {
                lanes: [
                    { target: "explorer", description: "Assess sandbox tiers" },
                    { target: "fixer", description: "Fix the flaky test" },
                    { target: "writer", description: "Draft the notes" },
                    { target: "reviewer", description: "Review the diff" },
                ],
            },
            outputText: "dispatched 4 lanes: t1, t2, t3, t4",
        });
        const tasksById = {
            t1: task({ task_id: "t1", status: "queued" }),
            t2: task({ task_id: "t2", status: "succeeded" }),
            t3: task({ task_id: "t3", status: "failed" }),
            t4: task({ task_id: "t4", status: "cancelled" }),
        };
        const { delegating, rows } = delegateRows(lanesPart, tasksById);
        expect(delegating).toBe(false);
        expect(rows.map((row) => row.label)).toEqual([
            "Explorer Subagent — Assess sandbox tiers",
            "Fixer Subagent — Fix the flaky test",
            "Writer Subagent — Draft the notes",
            "Reviewer Subagent — Review the diff",
        ]);
        expect(rows.map((row) => row.status)).toEqual([
            "running",
            "done",
            "error",
            "error",
        ]);
        expect(rows[0]?.task?.task_id).toBe("t1");
        expect(rows[1]?.task?.task_id).toBe("t2");
    });

    test("a parsed id with no task yet keeps spinning after dispatch", () => {
        const lanesPart = part({
            status: "done",
            args: { lanes: [{ target: "explorer", description: "Look" }] },
            outputText: "dispatched 1 lanes: t9",
        });
        expect(delegateRows(lanesPart, {}).rows[0]?.status).toBe("running");
    });

    test("title falls back to the truncated task text", () => {
        const longTask = `do ${"x".repeat(100)}`;
        const lanesPart = part({
            status: "running",
            args: { lanes: [{ target: "explorer", task: longTask }] },
        });
        const row = delegateRows(lanesPart, {}).rows[0];
        expect(row?.label).toStartWith("Explorer Subagent — do ");
        expect(row?.label.endsWith("…")).toBe(true);
        expect(row?.label.length).toBeLessThanOrEqual(
            "Explorer Subagent — ".length + 60,
        );
    });

    test("task_title metadata is preferred when no description was given", () => {
        const lanesPart = part({
            status: "done",
            args: { lanes: [{ target: "explorer", task: "raw task text" }] },
            outputText: "dispatched 1 lanes: t1",
        });
        const tasksById = {
            t1: task({
                task_id: "t1",
                status: "running",
                metadata: { task_title: "Assess sandbox tiers" },
            }),
        };
        expect(delegateRows(lanesPart, tasksById).rows[0]?.label).toBe(
            "Explorer Subagent — Assess sandbox tiers",
        );
    });

    test("an explicit description beats task_title metadata", () => {
        const lanesPart = part({
            status: "done",
            args: {
                lanes: [
                    { target: "explorer", description: "Chosen title" },
                ],
            },
            outputText: "dispatched 1 lanes: t1",
        });
        const tasksById = {
            t1: task({
                task_id: "t1",
                metadata: { task_title: "Server title" },
            }),
        };
        expect(delegateRows(lanesPart, tasksById).rows[0]?.label).toBe(
            "Explorer Subagent — Chosen title",
        );
    });

    test("plugin-prefixed lanes parse the same way", () => {
        const lanesPart = part({
            toolName: "plugin__oh-my-nova-slim__delegate_lanes",
            status: "done",
            args: { lanes: [{ target: "fixer", description: "Fix it" }] },
            outputText: "dispatched 1 lanes: t1",
        });
        const tasksById = {
            t1: task({ task_id: "t1", status: "timed_out" }),
        };
        const row = delegateRows(lanesPart, tasksById).rows[0];
        expect(row?.label).toBe("Fixer Subagent — Fix it");
        expect(row?.status).toBe("error");
    });

    test("single delegate parses the (task id) output form", () => {
        const single = part({
            toolName: "delegate_to_agent",
            status: "done",
            args: { target: "fixer", description: "Add tests" },
            outputText:
                "Subagent 'fixer' started in the background (task t7). Results will arrive later.",
        });
        const tasksById = {
            t7: task({ task_id: "t7", status: "running" }),
        };
        const row = delegateRows(single, tasksById).rows[0];
        expect(row?.label).toBe("Fixer Subagent — Add tests");
        expect(row?.status).toBe("running");
        expect(row?.task?.task_id).toBe("t7");
    });

    test("continuation rows read as Continue subagent", () => {
        const single = part({
            toolName: "delegate_to_agent",
            status: "done",
            args: {
                target: "fixer",
                description: "Add more tests",
                session_id: "child-1",
            },
            outputText:
                "Subagent 'fixer' started in the background (task t8).",
        });
        expect(delegateRows(single, {}).rows[0]?.label).toBe(
            "Continue subagent — Add more tests",
        );
    });

    test("empty target and title omit the dash", () => {
        const single = part({
            toolName: "delegate_to_agent",
            status: "done",
            args: {},
            outputText: "",
        });
        expect(delegateRows(single, {}).rows[0]?.label).toBe(
            "General Subagent",
        );
    });

    test("malformed args and output are tolerated", () => {
        const lanesPart = part({
            status: "done",
            args: { lanes: "not-an-array" },
            outputText: "garbage output",
        });
        expect(delegateRows(lanesPart, {})).toEqual({
            delegating: false,
            rows: [],
        });

        const mixed = part({
            status: "error",
            args: {
                lanes: [
                    null,
                    42,
                    { target: 7, description: null, task: "  spaced   out  " },
                ],
            },
            outputText: "",
        });
        const rows = delegateRows(mixed, {}).rows;
        expect(rows).toHaveLength(1);
        expect(rows[0]?.label).toBe("General Subagent — spaced out");
        expect(rows[0]?.status).toBe("error");
    });
});

describe("output parsers", () => {
    test("lanes ids split on commas after the colon", () => {
        expect(parseDelegateLanes("dispatched 2 lanes: t1, t2")).toEqual([
            "t1",
            "t2",
        ]);
        expect(parseDelegateLanes("nothing here")).toEqual([]);
    });

    test("single task id comes from the parenthesised form", () => {
        expect(
            parseDelegateTaskIds(
                "Subagent 'fixer' started in the background (task abc).",
            ),
        ).toEqual(["abc"]);
        expect(parseDelegateTaskIds("dispatched 1 lanes: xyz")).toEqual([
            "xyz",
        ]);
    });
});
