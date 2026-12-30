import { afterEach, expect, test } from "bun:test";

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { App } = await import("./App.tsx");
const { AppProvider } = await import("../context/app.tsx");
const { useChatStore } = await import("../stores/chat-store.ts");
const { useScreenStore } = await import("../stores/screen-store.ts");
const { useTabStore } = await import("../stores/tab-store.ts");

const LONG = Array.from({ length: 30 }, (_, index) => ({
    id: `m${index}`,
    role: "user" as const,
    status: "done" as const,
    parts: [{ type: "text" as const, text: `message ${index}` }],
}));

afterEach(() => {
    useScreenStore.setState({ current: null });
    useChatStore.setState({
        messages: [],
        sessionId: null,
        isStreaming: false,
        historyCursor: null,
        hasMoreHistory: false,
        loadingOlderHistory: false,
    });
});

async function transcript(width = 70, height = 20) {
    useChatStore.setState({
        messages: LONG,
        sessionId: "s1",
        isStreaming: false,
        provider: "test",
        model: "test",
    });
    const setup = await testRender(
        <AppProvider>
            <App onExit={() => {}} />
        </AppProvider>,
        { width, height },
    );
    await settle(setup);
    return setup;
}

async function settle(setup: { flush: () => Promise<void> }) {
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

test("the hint is hidden while the transcript is at the bottom", async () => {
    const setup = await transcript();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("message 29");
    expect(frame).not.toContain("Jump to latest");
});

test("scrolling up shows a right-aligned jump hint, and clicking it returns", async () => {
    const setup = await transcript();
    await act(async () => {
        await setup.mockMouse.scroll(20, 10, "up");
    });
    await settle(setup);

    const scrolled = setup.captureCharFrame().split("\n");
    const row = scrolled.findIndex((line) => line.includes("Jump to latest"));
    expect(row).toBeGreaterThan(0);
    expect(scrolled[row]!.indexOf("Jump to latest")).toBeGreaterThan(30);

    await act(async () => {
        await setup.mockMouse.click(scrolled[row]!.indexOf("Jump to latest") + 2, row);
    });
    await settle(setup);

    const back = setup.captureCharFrame();
    expect(back).not.toContain("Jump to latest");
    expect(back).toContain("message 29");
});

test("the hint occupies the single row directly above the composer", async () => {
    const setup = await transcript();
    await act(async () => {
        await setup.mockMouse.scroll(20, 10, "up");
    });
    await settle(setup);

    const lines = setup.captureCharFrame().split("\n");
    const hint = lines.findIndex((line) => line.includes("Jump to latest"));
    expect(lines[hint + 1]).toContain("───");
    expect(lines[hint + 2]).toContain("essage Nova");
});

test("streaming never reveals the hint by itself", async () => {
    useChatStore.setState({
        messages: [],
        sessionId: "s1",
        isStreaming: true,
        provider: "test",
        model: "test",
    });
    const setup = await testRender(
        <AppProvider>
            <App onExit={() => {}} />
        </AppProvider>,
        { width: 70, height: 20 },
    );
    await settle(setup);
    const id = useChatStore.getState().startAssistantMessage();
    act(() => useChatStore.getState().startTextPart(id));

    let flashes = 0;
    for (let index = 0; index < 40; index += 1) {
        act(() =>
            useChatStore.getState().appendTextDelta(id, `streamed ${index}\n`),
        );
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 15));
        if (setup.captureCharFrame().includes("Jump to latest")) flashes += 1;
    }
    expect(flashes).toBe(0);
});

test("a wheel opens the hint and further streaming leaves it open", async () => {
    useChatStore.setState({
        messages: [],
        sessionId: "s1",
        isStreaming: true,
        provider: "test",
        model: "test",
    });
    const setup = await testRender(
        <AppProvider>
            <App onExit={() => {}} />
        </AppProvider>,
        { width: 70, height: 20 },
    );
    await settle(setup);
    const id = useChatStore.getState().startAssistantMessage();
    act(() => useChatStore.getState().startTextPart(id));
    for (let index = 0; index < 20; index += 1) {
        act(() => useChatStore.getState().appendTextDelta(id, `streamed ${index}\n`));
    }
    await settle(setup);

    await act(async () => {
        await setup.mockMouse.scroll(20, 10, "up");
    });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Jump to latest");

    act(() => useChatStore.getState().appendTextDelta(id, "more output\n"));
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Jump to latest");
});

function olderRecord(id: string, content: string) {
    return {
        id,
        session_id: "s1",
        role: "user",
        content,
        tool_call_id: null,
        tool_calls: [],
        time_created: 1,
    };
}

test("scrolling to the top loads the older page before the loaded messages", async () => {
    const originalFetch = globalThis.fetch;
    const urls: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = String(input);
        urls.push(url);
        if (url.includes("/messages?") && url.includes("before=m0")) {
            return new Response(
                JSON.stringify({
                    items: [
                        olderRecord("m-2", "older -2"),
                        olderRecord("m-1", "older -1"),
                    ],
                    cursor: { previous: null, next: null },
                }),
                { status: 200, headers: { "content-type": "application/json" } },
            );
        }
        return new Response(JSON.stringify({ detail: "not found" }), {
            status: 404,
            headers: { "content-type": "application/json" },
        });
    }) as typeof fetch;

    try {
        // Store-level select (not tab-actions) so ensureLoaded never
        // overwrites the seeded transcript; activeKey must be s1 for
        // prependHistory to mirror into the top-level slice MessageList reads.
        const tab = useTabStore.getState().create({ sessionId: "s1", title: "Chat" });
        useTabStore.getState().select(tab.id);
        useChatStore.getState().loadHistory("s1", LONG, tab.id, "s1", {
            cursor: "m0",
            hasMore: true,
        });
        const setup = await testRender(
            <AppProvider>
                <App onExit={() => {}} />
            </AppProvider>,
            { width: 70, height: 20 },
        );
        await settle(setup);

        // Each mock wheel only moves ~1 row and the seeded transcript is
        // ~120 rows, so scroll until the older page is actually requested.
        for (
            let index = 0;
            index < 250 && !urls.some((url) => url.includes("before=m0"));
            index += 1
        ) {
            await act(async () => {
                await setup.mockMouse.scroll(20, 10, "up");
            });
            await setup.flush();
        }
        await settle(setup);

        expect(urls.some((url) => url.includes("before=m0"))).toBe(true);
        expect(
            useChatStore.getState().messages.slice(0, 2).map((msg) => msg.id),
        ).toEqual(["m-2", "m-1"]);
        // Correction keeps the pre-scroll position: the older rows sit above
        // the viewport, the previously first message stays in view.
        expect(setup.captureCharFrame()).toContain("message 0");
    } finally {
        globalThis.fetch = originalFetch;
    }
});
