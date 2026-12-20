import { afterEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { QueuedPrompts } = await import("./QueuedPrompts.tsx");
const { useChatStore } = await import("../stores/chat-store.ts");

afterEach(() => {
    useChatStore.setState({ queuedRuns: [] });
});

test("queued turns render with the queued marker and a gap between bubbles", async () => {
    useChatStore.setState({
        queuedRuns: [
            { id: "q1", message: "first queued" },
            {
                id: "q2",
                message: "second queued",
                displayText: "shown second",
                attachments: [{ id: "a1", type: "image", name: "shot.png", content: [] }],
            },
        ],
    });
    const setup = await testRender(<QueuedPrompts />, {
        width: 60,
        height: 30,
    });
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("first queued");
    expect(frame).toContain("shown second");
    expect(frame).not.toContain("second queued");
    expect(frame).toContain("▧ shot.png");
    expect(frame.split("»").length - 1).toBe(2);
    const lines = frame.split("\n");
    const firstRow = lines.findIndex((line) => line.includes("first queued"));
    const secondRow = lines.findIndex((line) => line.includes("shown second"));
    expect(firstRow).toBeGreaterThanOrEqual(0);
    expect(secondRow).toBeGreaterThan(firstRow);
    expect(
        lines.slice(firstRow + 1, secondRow).some((line) => line.trim() === ""),
    ).toBe(true);
});

test("a pending steer is marked differently from a local queued turn", async () => {
    useChatStore.setState({
        queuedRuns: [
            { id: "s1", message: "steer it", steer: true, steerId: "inbox-1" },
            { id: "q1", message: "queued behind" },
        ],
    });
    const setup = await testRender(<QueuedPrompts />, {
        width: 60,
        height: 30,
    });
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("steer pending");
    expect(frame).toContain("↪");
    expect(frame).toContain("queued for next turn");
    expect(frame).toContain("»");
    expect(frame.split("↪").length - 1).toBe(1);
    expect(frame.split("»").length - 1).toBe(1);
});

test("renders nothing when the queue is empty", async () => {
    useChatStore.setState({ queuedRuns: [] });
    const setup = await testRender(<QueuedPrompts />, {
        width: 60,
        height: 30,
    });
    await setup.flush();
    expect(setup.captureCharFrame()).not.toContain("»");
});

test("queued text stays visible under App-like column pressure", async () => {
    useChatStore.setState({
        queuedRuns: [{ id: "q1", message: "hello queued world" }],
    });
    const setup = await testRender(
        <box flexDirection="column" width={60} height={14}>
            <box flexGrow={1} flexShrink={1} minHeight={0}>
                <box flexDirection="column" height={20}>
                    <text content="transcript filler" />
                </box>
            </box>
            <QueuedPrompts />
            <box flexShrink={0} height={3}>
                <text content="composer bar" />
            </box>
        </box>,
        {
            width: 60,
            height: 14,
        },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("hello queued world");
    expect(frame).toContain("»");
});
