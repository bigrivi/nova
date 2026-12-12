import { afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";
import type { NovaTask } from "../../api/types.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

// Stub only the list call: the screen polls it, and a render test must not
// reach for a backend that is not there.
let listed: NovaTask[] = [];
const tasksApi = await import("../../api/tasks.ts");
mock.module("../../api/tasks.ts", () => ({
    ...tasksApi,
    listTasks: async () => listed,
}));

const { testRender } = await import("@opentui/react/test-utils");
const { TasksScreen } = await import("./TasksScreen.tsx");
const { useChatStore } = await import("../../stores/chat-store.ts");
const { useScreenStore } = await import("../../stores/screen-store.ts");

function task(task_id: string, status: string): NovaTask {
    return {
        task_id,
        kind: "shell",
        session_id: "s1",
        label: `job ${task_id}`,
        status,
        background: true,
        created_at_ms: 1,
        started_at_ms: 1,
        finished_at_ms: status === "running" ? null : 2,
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
    };
}

async function renderTitle(items: NovaTask[]): Promise<string> {
    listed = items;
    useChatStore.setState({ sessionId: "s1" });
    const setup = await testRender(<TasksScreen />, {
        width: 100,
        height: 24,
    });
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 40));
    }
    const frame = setup.captureCharFrame();
    setup.renderer.destroy();
    const line = frame
        .split("\n")
        .find((row) => row.includes("Background tasks"));
    if (!line) throw new Error("title row not found");
    return line;
}

afterEach(() => {
    useChatStore.setState({ sessionId: null });
    useScreenStore.getState().close();
});

test("the title counts running tasks", async () => {
    const title = await renderTitle([
        task("a", "running"),
        task("b", "running"),
        task("c", "succeeded"),
    ]);
    expect(title).toContain("Background tasks (2 running)");
});

test("the title stays plain when nothing is running", async () => {
    const title = await renderTitle([
        task("a", "queued"),
        task("b", "succeeded"),
    ]);
    expect(title).not.toContain("running)");
});
