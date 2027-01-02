import { afterEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { SubagentBoard } = await import("./SubagentBoard.tsx");
const { useChatStore } = await import("../stores/chat-store.ts");
const { useTaskStore } = await import("../stores/task-store.ts");
import type { NovaTask } from "../api/types.ts";

function task(overrides: Partial<NovaTask> & { task_id: string }): NovaTask {
    return {
        kind: "subagent",
        session_id: "s1",
        label: "delegate: job",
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

function seed(tasks: NovaTask[]): void {
    useTaskStore.setState({
        tasksById: Object.fromEntries(tasks.map((t) => [t.task_id, t])),
    });
}

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

afterEach(() => {
    useTaskStore.setState({ tasksById: {} });
    useChatStore.setState({ sessionId: null });
});

test("the board shows running and done subagent rows for its session", async () => {
    seed([
        task({
            task_id: "running",
            status: "running",
            metadata: {
                child_session_id: "child-1",
                target: "coder",
                task_title: "Build it",
            },
        }),
        task({
            task_id: "done",
            status: "succeeded",
            created_at_ms: 1,
            metadata: {
                child_session_id: "child-2",
                target: "writer",
                task_title: "Write docs",
            },
        }),
        task({
            task_id: "other-session",
            status: "running",
            session_id: "elsewhere",
            metadata: {
                child_session_id: "child-3",
                target: "ghost",
                task_title: "Not here",
            },
        }),
    ]);

    const setup = await testRender(<SubagentBoard sessionId="s1" />, {
        width: 70,
        height: 10,
    });
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).toContain("coder");
    expect(frame).toContain("Build it");
    expect(frame).toContain("Running");
    expect(frame).toContain("writer");
    expect(frame).toContain("Write docs");
    expect(frame).toContain("Done");
    expect(frame).not.toContain("ghost");
});

test("a lane label without a title shows the target, not the raw lane prefix", async () => {
    seed([
        task({
            task_id: "lane-task",
            label: "lane:explorer",
            metadata: { child_session_id: "child-1", target: "explorer" },
        }),
    ]);

    const setup = await testRender(<SubagentBoard sessionId="s1" />, {
        width: 70,
        height: 10,
    });
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).toContain("explorer");
    expect(frame).not.toContain("lane:");
});

test("timed_out and interrupted rows render Failed, not Running", async () => {
    seed([
        task({
            task_id: "timed-out",
            status: "timed_out",
            metadata: {
                child_session_id: "child-1",
                target: "coder",
                task_title: "Timed out job",
            },
        }),
        task({
            task_id: "interrupted",
            status: "interrupted",
            created_at_ms: 1,
            metadata: {
                child_session_id: "child-2",
                target: "writer",
                task_title: "Interrupted job",
            },
        }),
    ]);

    const setup = await testRender(<SubagentBoard sessionId="s1" />, {
        width: 70,
        height: 10,
    });
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).toContain("Timed out job");
    expect(frame).toContain("Interrupted job");
    expect(frame.match(/Failed/g)).toHaveLength(2);
    expect(frame).not.toContain("Running");
});

test("the board renders nothing when the session has no subagents", async () => {
    seed([]);
    const setup = await testRender(<SubagentBoard sessionId="s1" />, {
        width: 70,
        height: 10,
    });
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).not.toContain("Running");
    expect(frame).not.toContain("Subagent");
});

test("the board renders nothing without a session", async () => {
    seed([
        task({
            task_id: "running",
            metadata: {
                child_session_id: "child-1",
                target: "coder",
                task_title: "Build it",
            },
        }),
    ]);
    useChatStore.setState({ sessionId: null });

    const setup = await testRender(<SubagentBoard sessionId={null} />, {
        width: 70,
        height: 10,
    });
    await settle(setup);

    expect(setup.captureCharFrame()).not.toContain("Build it");
});
