import { afterEach, beforeEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { SubagentPanel } = await import("./SubagentPanel.tsx");
const { useChatStore } = await import("../stores/chat-store.ts");
const { useSubagentPanelStore } = await import(
    "../stores/subagent-panel-store.ts"
);
const { useTabStore } = await import("../stores/tab-store.ts");
import type { NovaTask } from "../api/types.ts";

const originalFetch = globalThis.fetch;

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
        metadata: { child_session_id: "child-1", target: "coder" },
        ...overrides,
    };
}

const TASKS: NovaTask[] = [
    task({ task_id: "running", status: "running" }),
    task({
        task_id: "queued",
        status: "queued",
        label: "delegate: second job",
        metadata: { child_session_id: "child-2", target: "writer" },
    }),
    task({
        task_id: "done",
        status: "succeeded",
        metadata: { child_session_id: "child-3", target: "coder" },
    }),
    task({
        task_id: "no-child",
        status: "running",
        metadata: { target: "coder" },
    }),
    {
        ...task({ task_id: "shell", metadata: {} }),
        kind: "shell",
    },
];

function stubTasks(): void {
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/tasks")) {
            return new Response(JSON.stringify({ items: TASKS }), {
                status: 200,
                headers: { "content-type": "application/json" },
            });
        }
        return new Response(JSON.stringify({}), { status: 404 });
    }) as typeof fetch;
}

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

beforeEach(() => {
    stubTasks();
    const tab = useTabStore.getState().create({ sessionId: "s1" });
    useTabStore.getState().select(tab.id);
    useChatStore.setState({ sessionId: "s1" });
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    useChatStore.setState({ sessionId: null });
    useTabStore.getState().reset();
    useSubagentPanelStore.setState({
        open: false,
        selected: 0,
        activeOnly: true,
        entries: [],
    });
});

test("the panel lists subagent tasks with a child session only", async () => {
    const setup = await testRender(<SubagentPanel />, {
        width: 70,
        height: 20,
    });
    await act(async () => {
        useSubagentPanelStore.getState().openPanel();
    });
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).toContain("Subagents");
    expect(frame).toContain("coder");
    expect(frame).toContain("writer");
    expect(frame).not.toContain("shell");
    // Active-only by default: the finished run stays hidden.
    expect(frame).toContain("Running");
    expect(frame).not.toContain("Done");
});

test("toggling the filter reveals the finished runs", async () => {
    const setup = await testRender(<SubagentPanel />, {
        width: 70,
        height: 20,
    });
    await act(async () => {
        useSubagentPanelStore.getState().openPanel();
    });
    await settle(setup);
    expect(setup.captureCharFrame()).not.toContain("Done");

    await act(async () => {
        useSubagentPanelStore.getState().toggleFilter();
    });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Done");
});

test("the panel reports an empty session honestly", async () => {
    globalThis.fetch = (async (_input: RequestInfo | URL) =>
        new Response(JSON.stringify({ items: [] }), {
            status: 200,
            headers: { "content-type": "application/json" },
        })) as unknown as typeof fetch;
    const setup = await testRender(<SubagentPanel />, {
        width: 70,
        height: 20,
    });
    await act(async () => {
        useSubagentPanelStore.getState().openPanel();
    });
    await settle(setup);

    expect(setup.captureCharFrame()).toContain("No subagents");
});
