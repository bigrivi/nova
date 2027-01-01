import { afterEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { ToolBlock } = await import("../ToolBlock.tsx");
const { useTaskStore } = await import("../../stores/task-store.ts");
import type { NovaTask } from "../../api/types.ts";
import type { ToolCallPart } from "../../stores/chat-store.ts";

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
        metadata: { child_session_id: "child-1" },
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

afterEach(() => {
    useTaskStore.setState({ tasksById: {} });
});

test("streams Delegating… while the plugin tool args arrive", async () => {
    const setup = await testRender(
        <ToolBlock
            part={part({
                toolName: "plugin__oh-my-nova-slim__delegate_lanes",
            })}
        />,
        { width: 80, height: 20 },
    );
    await setup.flush();
    expect(setup.captureCharFrame()).toContain("Delegating…");
});

test("lane rows follow background task status live", async () => {
    useTaskStore.setState({
        tasksById: {
            t1: task({ task_id: "t1", status: "running" }),
            t2: task({ task_id: "t2", status: "succeeded" }),
        },
    });
    const setup = await testRender(
        <ToolBlock
            part={part({
                status: "done",
                args: {
                    lanes: [
                        {
                            target: "explorer",
                            description: "评估docker沙箱档可行性",
                        },
                        { target: "fixer", description: "Fix the flaky test" },
                    ],
                },
                outputText: "dispatched 2 lanes: t1, t2",
            })}
        />,
        { width: 80, height: 20 },
    );
    await setup.flush();
    let frame = setup.captureCharFrame();
    expect(frame).toContain("Explorer Subagent — 评估docker沙箱档可行性");
    expect(frame).toContain("Fixer Subagent — Fix the flaky test");
    expect(frame).toContain("✓");
    expect(frame).not.toContain("Delegating");
    expect(frame).not.toContain("dispatched 2 lanes");

    await act(async () => {
        useTaskStore.setState({
            tasksById: {
                t1: task({ task_id: "t1", status: "succeeded" }),
                t2: task({ task_id: "t2", status: "succeeded" }),
            },
        });
    });
    await setup.flush();
    frame = setup.captureCharFrame();
    const checkmarks = frame.split("✓").length - 1;
    expect(checkmarks).toBe(2);
});

test("a failed child task shows the error glyph", async () => {
    useTaskStore.setState({
        tasksById: { t1: task({ task_id: "t1", status: "failed" }) },
    });
    const setup = await testRender(
        <ToolBlock
            part={part({
                status: "done",
                args: {
                    lanes: [{ target: "fixer", description: "Fix it" }],
                },
                outputText: "dispatched 1 lanes: t1",
            })}
        />,
        { width: 80, height: 20 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Fixer Subagent — Fix it");
    expect(frame).toContain("✗");
});

test("single delegate shows one row and settles to done", async () => {
    useTaskStore.setState({
        tasksById: { t9: task({ task_id: "t9", status: "succeeded" }) },
    });
    const setup = await testRender(
        <ToolBlock
            part={part({
                toolName: "delegate_to_agent",
                status: "done",
                args: { target: "fixer", description: "Add tests" },
                outputText:
                    "Subagent 'fixer' started in the background (task t9).",
            })}
        />,
        { width: 80, height: 20 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Fixer Subagent — Add tests");
    expect(frame).toContain("✓");
});


test("clicking a delegate row opens the subagent session in the tab", async () => {
    const { useTabStore } = await import("../../stores/tab-store.ts");
    const { useChatStore } = await import("../../stores/chat-store.ts");
    const originalFetch = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/messages")) {
            return new Response(
                JSON.stringify({
                    items: [],
                    cursor: { previous: null, next: null },
                }),
                { status: 200, headers: { "content-type": "application/json" } },
            );
        }
        if (url.includes("/api/agents/")) {
            return new Response(
                JSON.stringify({ key: "coder", name: "Coder" }),
                { status: 200, headers: { "content-type": "application/json" } },
            );
        }
        return new Response("{}", { status: 404 });
    }) as typeof fetch;
    try {
        useTabStore.getState().reset();
        useChatStore.setState({
            messages: [],
            sessionId: "parent",
            isStreaming: false,
            provider: "",
            model: "",
            reasoningEffort: "",
            agentKey: "main",
            agentName: "Main",
            byId: {},
        });
        const tab = useTabStore
            .getState()
            .create({ sessionId: "parent", title: "Parent" });
        useTabStore.getState().select(tab.id);
        useTaskStore.setState({
            tasksById: {
                t1: task({
                    task_id: "t1",
                    session_id: "parent",
                    status: "succeeded",
                    metadata: { child_session_id: "child-1", target: "coder" },
                }),
            },
        });
        const setup = await testRender(
            <ToolBlock
                part={part({
                    status: "done",
                    args: { lanes: [{ target: "coder", description: "Build it" }] },
                    outputText: "dispatched 1 lanes: t1",
                })}
            />,
            { width: 80, height: 10 },
        );
        await setup.flush();
        const lines = setup.captureCharFrame().split("\n");
        const row = lines.findIndex((line) =>
            line.includes("Coder Subagent — Build it"),
        );
        expect(row).toBeGreaterThanOrEqual(0);
        const column = lines[row]!.indexOf("Coder Subagent") + 2;
        await act(async () => {
            await setup.mockMouse.click(column, row);
        });
        for (let pass = 0; pass < 5; pass += 1) {
            await setup.flush();
            await new Promise((resolve) => setTimeout(resolve, 20));
        }
        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.sessionId).toBe("child-1");
        expect(stored.viewStack?.[0]?.sessionId).toBe("parent");
    } finally {
        globalThis.fetch = originalFetch;
        useTabStore.getState().reset();
        useChatStore.setState({ sessionId: null, messages: [], byId: {} });
    }
});
