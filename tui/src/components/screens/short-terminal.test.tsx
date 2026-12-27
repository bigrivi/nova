import { afterEach, beforeEach, expect, test } from "bun:test";

const { testRender } = await import("@opentui/react/test-utils");
const { App } = await import("../App.tsx");
const { AppProvider } = await import("../../context/app.tsx");
const { resetCatalog } = await import("../../lib/catalog.ts");
const { useChatStore } = await import("../../stores/chat-store.ts");
const { useScreenStore } = await import("../../stores/screen-store.ts");

// The models screen loads over fetch; answer it here (as catalog.test.ts
// does) instead of depending on a real request failing fast enough.
const originalFetch = globalThis.fetch;

beforeEach(() => {
    resetCatalog();
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url =
            typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url;
        if (url.endsWith("/api/models")) {
            return Response.json({
                items: [
                    {
                        id: "m1",
                        provider: "p1",
                        provider_name: "Provider One",
                        model: "beam-free",
                        label: "Beam Free",
                        efforts: [],
                    },
                ],
            });
        }
        if (url.endsWith("/api/providers/sync-models")) {
            return Response.json({ synced: [], failed: {} });
        }
        return Response.json({ items: [], rows: 0 });
    }) as typeof fetch;
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    resetCatalog();
    useScreenStore.setState({ current: null });
    useChatStore.setState({ messages: [], sessionId: null, isStreaming: false });
});

async function dialogAt(width: number, height: number): Promise<string> {
    useChatStore.setState({
        messages: [
            { id: "m1", role: "user", status: "done", parts: [{ type: "text", text: "hi" }] },
        ],
        sessionId: "s1",
    });
    useScreenStore.setState({ current: { kind: "models" } });
    const setup = await testRender(
        <AppProvider>
            <App onExit={() => {}} />
        </AppProvider>,
        { width, height },
    );
    // Wait for the loaded dialog itself — title and footer on screen — rather
    // than guessing how long the load takes; the bounded loop only gives up
    // to the assertions below, which then report the actual frame.
    let frame = setup.captureCharFrame();
    for (let pass = 0; pass < 100; pass += 1) {
        if (frame.includes("Models") && frame.includes("↑↓")) break;
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 10));
        frame = setup.captureCharFrame();
    }
    setup.renderer.destroy();
    return frame;
}

test("a dialog on a short terminal keeps its title and stays off the composer", async () => {
    for (const height of [16, 18, 22]) {
        const frame = await dialogAt(80, height);
        const lines = frame.split("\n");
        // the panel header must survive; it used to be clipped away
        expect({ height, title: lines.some((line) => line.includes("Models")) })
            .toMatchObject({ height });
        expect(frame).toContain("Models");
        // and the footer must stay on screen instead of spilling past it
        const footer = lines.findIndex((line) => line.includes("↑↓"));
        expect({ height, ok: footer >= 0 && footer < lines.length - 1 }).toMatchObject({
            height,
            ok: true,
        });
    }
});
