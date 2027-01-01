// @vitest-environment jsdom

import { render } from "@testing-library/react";
import type { ToolCallMessagePartProps } from "@assistant-ui/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useBackgroundTaskStore } from "../../stores/background-task-store";
import type { NovaBackgroundTask } from "../../types/nova";
import { DelegateTool } from "./delegate-tool";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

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

function props(
    overrides: Partial<ToolCallMessagePartProps>,
): ToolCallMessagePartProps {
    return {
        type: "tool-call",
        toolCallId: "call-1",
        toolName: "plugin__oh-my-nova-slim__delegate_lanes",
        args: {},
        argsText: "",
        status: { type: "running" },
        ...overrides,
    } as ToolCallMessagePartProps;
}

afterEach(() => {
    useBackgroundTaskStore.setState({ tasksById: {}, tasksBySession: {} });
});

describe("DelegateTool", () => {
    it("shows Delegating while plugin tool args stream", () => {
        const { container } = render(<DelegateTool {...props({})} />);
        expect(container.textContent).toContain("tools.delegating");
    });

    it("renders live lane rows and updates from the task store", () => {
        useBackgroundTaskStore.setState({
            tasksById: {
                t1: task({ task_id: "t1", status: "running" }),
                t2: task({ task_id: "t2", status: "succeeded" }),
            },
            tasksBySession: {},
        });
        const view = render(
            <DelegateTool
                {...props({
                    args: {
                        lanes: [
                            { target: "explorer", description: "Check docker" },
                            { target: "fixer", description: "Fix tests" },
                        ],
                    },
                    argsText: JSON.stringify({
                        lanes: [
                            { target: "explorer", description: "Check docker" },
                            { target: "fixer", description: "Fix tests" },
                        ],
                    }),
                    result: "dispatched 2 lanes: t1, t2",
                    status: { type: "complete" },
                })}
            />,
        );
        const text = view.container.textContent ?? "";
        expect(text).toContain("Explorer Subagent — Check docker");
        expect(text).toContain("Fixer Subagent — Fix tests");
        expect(view.container.querySelectorAll("svg").length).toBe(2);

        useBackgroundTaskStore.setState({
            tasksById: {
                t1: task({ task_id: "t1", status: "succeeded" }),
                t2: task({ task_id: "t2", status: "failed" }),
            },
            tasksBySession: {},
        });
        view.rerender(
            <DelegateTool
                {...props({
                    args: {
                        lanes: [
                            { target: "explorer", description: "Check docker" },
                            { target: "fixer", description: "Fix tests" },
                        ],
                    },
                    argsText: JSON.stringify({
                        lanes: [
                            { target: "explorer", description: "Check docker" },
                            { target: "fixer", description: "Fix tests" },
                        ],
                    }),
                    result: "dispatched 2 lanes: t1, t2",
                    status: { type: "complete" },
                })}
            />,
        );
        expect(view.container.querySelectorAll("svg").length).toBe(2);
    });

    it("renders the error text for a failed dispatch", () => {
        const { container } = render(
            <DelegateTool
                {...props({
                    toolName: "delegate_lanes",
                    args: { lanes: [{ target: "fixer", description: "Fix" }] },
                    result: "write scope conflict",
                    status: { type: "complete" },
                    isError: true,
                })}
            />,
        );
        expect(container.textContent).toContain("Fixer Subagent — Fix");
        expect(container.textContent).toContain("write scope conflict");
    });
});
