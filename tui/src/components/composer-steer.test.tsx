import { afterEach, beforeEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { AppProvider } = await import("../context/app.tsx");
const { Composer } = await import("./Composer.tsx");
const { useChatStore } = await import("../stores/chat-store.ts");
const { useToastStore } = await import("../stores/toast-store.ts");

const steered: { url: string; method?: string; body: unknown }[] = [];
const sent: { message: string; displayText?: string }[] = [];
let steerFails = false;

const originalFetch = globalThis.fetch;

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

// No api-module mock here: `mock.module` is process wide, and a stubbed
// session-actions would reach the api tests that run later (see
// bottom-dock.test.tsx). The steer endpoint is stubbed at the fetch level,
// which also pins the wire format the server expects.
mock.module("../stream/chat-stream.ts", () => ({
    runChatStream: async (options: {
        message: string;
        displayText?: string;
    }) => {
        sent.push(options);
    },
    requestInterrupt: async () => {},
    editAndResend: async () => {},
    enqueueChatStream: (options: { message: string }) => {
        throw new Error(
            `must not queue locally in a steer test: ${options.message}`,
        );
    },
}));

async function composer() {
    const setup = await testRender(
        <AppProvider>
            <Composer onCommand={() => {}} />
        </AppProvider>,
        { width: 90, height: 12 },
    );
    await settle(setup);
    return setup;
}

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 3; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

async function waitFor(ready: () => boolean, label: string): Promise<void> {
    const deadline = Date.now() + 5000;
    while (!ready()) {
        if (Date.now() > deadline) throw new Error(`timed out: ${label}`);
        await new Promise((resolve) => setTimeout(resolve, 5));
    }
}

beforeEach(() => {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/sessions/s1/steer")) {
            steered.push({
                url,
                method: init?.method,
                body: init?.body ? JSON.parse(String(init.body)) : null,
            });
            if (steerFails) {
                return jsonResponse({ detail: "Session s1 not found" }, 404);
            }
            return jsonResponse({ status: "steered", position: 1, item_id: "inbox-1" });
        }
        return originalFetch(input, init);
    }) as typeof fetch;
    useChatStore.setState({
        messages: [],
        sessionId: "s1",
        isStreaming: true,
        queuedRuns: [],
    });
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    steered.length = 0;
    sent.length = 0;
    steerFails = false;
    useChatStore.setState({
        messages: [],
        sessionId: null,
        isStreaming: false,
        queuedRuns: [],
    });
});

function steerQueue(): { message: string; steer?: boolean; steerId?: string }[] {
    return (
        useChatStore.getState().byId["s1"]?.queuedRuns ?? []
    ).map((turn) => ({
        message: turn.message,
        steer: turn.steer,
        steerId: turn.steerId,
    }));
}

test("enter while streaming steers instead of queueing locally", async () => {
    const setup = await composer();
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("nudge it"));
    });
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\r"));
    });
    await waitFor(() => steerQueue().length === 1, "steer queued");

    expect(steered).toHaveLength(1);
    expect(steered[0]?.url).toEndWith("/api/sessions/s1/steer");
    expect(steered[0]?.method).toBe("POST");
    expect(steered[0]?.body).toEqual({
        message: "nudge it",
        display_text: "nudge it",
        attachments: [],
    });
    expect(steerQueue()).toEqual([
        { message: "nudge it", steer: true, steerId: "inbox-1" },
    ]);
    expect(sent).toEqual([]);
});

test("a failed steer falls back to a plain queued turn", async () => {
    steerFails = true;
    const setup = await composer();
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("still here"));
    });
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\r"));
    });
    await waitFor(() => steerQueue().length === 1, "fallback queued");

    expect(steered).toHaveLength(1);
    expect(steerQueue()).toEqual([{ message: "still here", steer: undefined }]);
    expect(sent).toEqual([]);
});

test("enter while idle still starts a turn directly", async () => {
    useChatStore.setState({ isStreaming: false });
    const setup = await composer();
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("fresh question"));
    });
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\r"));
    });
    await waitFor(() => sent.length === 1, "turn started");

    expect(sent[0]?.message).toBe("fresh question");
    expect(steered).toEqual([]);
    expect(useChatStore.getState().queuedRuns).toEqual([]);
});

test("a command alias resolves to its canonical id with arguments", async () => {
    const commands: [string, string][] = [];
    const setup = await testRender(
        <AppProvider>
            <Composer
                onCommand={(id, args) => commands.push([id, args])}
            />
        </AppProvider>,
        { width: 90, height: 12 },
    );
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("/ls now"));
    });
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\r"));
    });
    await settle(setup);

    expect(commands).toEqual([["sessions", "now"]]);
    expect(sent).toEqual([]);
    expect(steered).toEqual([]);
});

test("an unknown slash command warns and stays in the composer", async () => {
    useChatStore.setState({ isStreaming: false });
    const commands: [string, string][] = [];
    const setup = await testRender(
        <AppProvider>
            <Composer
                onCommand={(id, args) => commands.push([id, args])}
            />
        </AppProvider>,
        { width: 90, height: 12 },
    );
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("/wat now"));
    });
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\r"));
    });
    await settle(setup);

    expect(commands).toEqual([]);
    expect(sent).toEqual([]);
    expect(useToastStore.getState().message).toContain("Unknown command /wat");
    expect(setup.captureCharFrame()).toContain("/wat now");
});
