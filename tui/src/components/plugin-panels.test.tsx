import { afterEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);
// Plain-text stand-in: keeps assertions on the escaped content the panel
// hands the real renderer, without pulling tree-sitter into the test.
mock.module("./parts/MarkdownPart.tsx", () => ({
    MarkdownPart: ({ text }: { text: string }) => <text content={text} />,
    buildSyntaxStyles: () => ({}),
}));

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { PluginListPanel } = await import("./PluginListPanel.tsx");
const { PluginKeyValuePanel } = await import("./PluginKeyValuePanel.tsx");
const { PluginMarkdownPanel } = await import("./PluginMarkdownPanel.tsx");
const { usePluginFrameStore } = await import("../stores/plugin-frame-store.ts");

const originalFetch = globalThis.fetch;
type Call = { url: string; method: string };
let calls: Call[] = [];

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

function installFetch(
    handler: (call: Call) => Response | Promise<Response>,
): void {
    calls = [];
    globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
        const call: Call = {
            url: String(input),
            method: init?.method ?? "GET",
        };
        calls.push(call);
        return handler(call);
    }) as typeof fetch;
}

async function settle(setup: {
    flush: () => Promise<void>;
}): Promise<void> {
    for (let pass = 0; pass < 5; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

afterEach(() => {
    globalThis.fetch = originalFetch;
    usePluginFrameStore.getState().clear();
});

const data = { route: "/items" };

test("list panel goes loading -> data with session_id on the proxy path", async () => {
    let resolveFetch: ((response: Response) => void) | undefined;
    installFetch(
        () =>
            new Promise<Response>((resolve) => {
                resolveFetch = resolve;
            }),
    );

    const setup = await testRender(
        <PluginListPanel
            plugin="plug"
            title="Items"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Loading");
    expect(calls[0]?.url).toContain("/api/plugins/plug/items?session_id=s1");

    resolveFetch?.(
        jsonResponse({
            items: [
                { id: "42", title: "Alpha", subtitle: "first", status: "open" },
            ],
        }),
    );
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).toContain("Items");
    expect(frame).toContain("Alpha");
    expect(frame).toContain("first");
    expect(frame).toContain("open");
});

test("list panel shows an empty state", async () => {
    installFetch(() => jsonResponse({ items: [] }));
    const setup = await testRender(
        <PluginListPanel
            plugin="plug"
            title="Items"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("No items.");
});

test("list panel shows the error message and a retry hint", async () => {
    installFetch(() => jsonResponse({ detail: "boom" }, 500));
    const setup = await testRender(
        <PluginListPanel
            plugin="plug"
            title="Items"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(frame).toContain("boom");
    expect(frame).toContain("Retry");
});

test("an item action POSTs once with the substituted path, then refetches", async () => {
    installFetch((call) =>
        call.method === "POST"
            ? jsonResponse({})
            : jsonResponse({ items: [{ id: 42, title: "Alpha" }] }),
    );
    const setup = await testRender(
        <PluginListPanel
            plugin="plug"
            title="Items"
            data={data}
            actions={[
                {
                    id: "done",
                    label: "Done",
                    route: "/items/{item_id}/done",
                    method: "POST",
                    scope: "session",
                },
            ]}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);

    const lines = setup.captureCharFrame().split("\n");
    const row = lines.findIndex((line) => line.includes("[Done]"));
    expect(row).toBeGreaterThanOrEqual(0);
    await act(async () => {
        await setup.mockMouse.click(lines[row]!.indexOf("[Done]") + 1, row);
    });
    await settle(setup);

    const posts = calls.filter((call) => call.method === "POST");
    expect(posts).toHaveLength(1);
    expect(posts[0]?.url).toContain(
        "/api/plugins/plug/items/42/done?session_id=s1",
    );
    expect(calls.filter((call) => call.method === "GET")).toHaveLength(2);
});

test("a refresh_on frame for this plugin refetches the data", async () => {
    let gets = 0;
    installFetch(() => {
        gets += 1;
        return jsonResponse({
            items: [
                gets === 1
                    ? { id: "1", title: "Before" }
                    : { id: "2", title: "After" },
            ],
        });
    });
    const setup = await testRender(
        <PluginListPanel
            plugin="plug"
            title="Items"
            data={{ route: "/items", refresh_on: "items-changed" }}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Before");

    await act(async () => {
        usePluginFrameStore.getState().applyPluginFrame({
            type: "plugin",
            pluginId: "plug",
            kind: "items-changed",
            sessionId: "s1",
            data: { n: 1 },
        });
    });
    await settle(setup);

    expect(gets).toBe(2);
    expect(setup.captureCharFrame()).toContain("After");
});

test("the same refresh_on frame applied twice refetches twice", async () => {
    let gets = 0;
    installFetch(() => {
        gets += 1;
        return jsonResponse({ items: [{ id: "1", title: "Item" }] });
    });
    // Unique plugin: earlier panels in this file stay mounted and subscribed.
    const setup = await testRender(
        <PluginListPanel
            plugin="plug-again"
            title="Items"
            data={{ route: "/items", refresh_on: "items-changed" }}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    expect(gets).toBe(1);

    // Reuse one payload object: value comparison alone would miss the second.
    const frame = {
        type: "plugin",
        pluginId: "plug-again",
        kind: "items-changed",
        sessionId: "s1",
        data: { n: 1 },
    } as const;
    for (let i = 0; i < 2; i += 1) {
        await act(async () => {
            usePluginFrameStore.getState().applyPluginFrame(frame);
        });
        await settle(setup);
    }

    expect(gets).toBe(3);
});

test("key-value panel renders entries, and an empty state", async () => {
    installFetch(() =>
        jsonResponse({
            entries: [
                { key: "Mode", value: "auto" },
                { key: "Count", value: 3 },
            ],
        }),
    );
    const setup = await testRender(
        <PluginKeyValuePanel
            plugin="plug"
            title="Info"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Mode");
    expect(frame).toContain("auto");
    expect(frame).toContain("Count");
    expect(frame).toContain("3");

    installFetch(() => jsonResponse({ entries: [] }));
    const empty = await testRender(
        <PluginKeyValuePanel
            plugin="plug"
            title="Info"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(empty);
    expect(empty.captureCharFrame()).toContain("No entries.");
});

test("markdown panel escapes raw HTML angles before rendering", async () => {
    installFetch(() => jsonResponse({ text: "# Hi <b>there</b>" }));
    const setup = await testRender(
        <PluginMarkdownPanel
            plugin="plug"
            title="Notes"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(frame).toContain("&lt;b&gt;there&lt;/b&gt;");
    expect(frame).not.toContain("<b>there</b>");
});

test("markdown panel shows an empty state", async () => {
    installFetch(() => jsonResponse({}));
    const setup = await testRender(
        <PluginMarkdownPanel
            plugin="plug"
            title="Notes"
            data={data}
            sessionId="s1"
        />,
        { width: 70, height: 12 },
    );
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("No content.");
});
