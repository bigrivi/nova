import { afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

// No backend: the catalog comes from the stubbed API, and deleteSession only
// records its calls. mock.module is process-wide; this file renders the
// screen directly, so nothing else here can observe the stubs.
const deleted: string[] = [];

const novaApi = await import("../../api/nova-api.ts");
mock.module("../../api/nova-api.ts", () => ({
    ...novaApi,
    listSessions: async () => [
        {
            id: "s1",
            title: "first",
            updated_at: Date.now(),
            agent_key: "main",
            forked_from: null,
        },
        {
            id: "s2",
            title: "second",
            updated_at: Date.now() - 3 * 86_400_000,
            agent_key: "main",
            forked_from: null,
        },
    ],
    listPendingSessions: async () => ({}),
}));

const sessionActions = await import("../../api/session-actions.ts");
mock.module("../../api/session-actions.ts", () => ({
    ...sessionActions,
    deleteSession: async (sessionId: string) => {
        deleted.push(sessionId);
        return { status: "deleted", session_id: sessionId };
    },
}));

mock.module("../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { SessionsScreen } = await import("./SessionsScreen.tsx");
const { useTabStore } = await import("../../stores/tab-store.ts");

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 40));
    }
}

afterEach(() => {
    deleted.length = 0;
    useTabStore.getState().reset();
});

test("ctrl+d twice deletes the selected session", async () => {
    // A tab viewing the target session must go away with it.
    useTabStore.getState().create({ sessionId: "s1", title: "first" });
    const setup = await testRender(<SessionsScreen />, {
        width: 100,
        height: 30,
    });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("first");
    expect(setup.captureCharFrame()).toContain("second");

    // First press only lights the row red; nothing reaches the API.
    await act(async () => {
        setup.mockInput.pressKey("d", { ctrl: true });
    });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain(
        "Press ctrl+d again to confirm",
    );
    expect(deleted).toEqual([]);

    // Second press deletes: one API call, the row gone, the tab closed.
    await act(async () => {
        setup.mockInput.pressKey("d", { ctrl: true });
    });
    await settle(setup);
    expect(deleted).toEqual(["s1"]);
    const frame = setup.captureCharFrame();
    expect(frame).not.toContain("first");
    expect(frame).toContain("second");
    expect(
        useTabStore
            .getState()
            .tabs.some(
                (tab) =>
                    tab.sessionId === "s1" ||
                    tab.viewStack.some((entry) => entry.sessionId === "s1"),
            ),
    ).toBe(false);
});

test("deleting the last row lands the cursor on the previous one", async () => {
    const setup = await testRender(<SessionsScreen />, {
        width: 100,
        height: 30,
    });
    await settle(setup);

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b[B"));
    });
    await settle(setup);
    await act(async () => {
        setup.mockInput.pressKey("d", { ctrl: true });
    });
    await settle(setup);
    await act(async () => {
        setup.mockInput.pressKey("d", { ctrl: true });
    });
    await settle(setup);

    expect(deleted).toEqual(["s2"]);
    const frame = setup.captureCharFrame();
    expect(frame).not.toContain("second");
    expect(frame).toContain("first");
    // Cursor clamped onto the sole remaining row instead of past the end.
    expect(frame).toContain("1/1");
});
