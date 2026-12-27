import { afterAll, afterEach, beforeEach, expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

// The agent half of the menu comes from `listAgents`, an HTTP call: with a
// live local backend it answers, in CI nothing listens and the catalog stays
// empty, so `@coder` never appears. Answer `/api/agents` here instead of
// mocking the module — `mock.module` is process-wide and would leak this
// stub into nova-api.test.ts, which runs in the same `bun test` process.
const realFetch = globalThis.fetch;
const agentUrls: string[] = [];
globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
        typeof input === "string"
            ? input
            : input instanceof URL
              ? input.href
              : input.url;
    agentUrls.push(url);
    if (url.split("?")[0]?.endsWith("/api/agents")) {
        return new Response(
            JSON.stringify({
                items: [
                    {
                        key: "coder",
                        name: "Coder",
                        description: "implementation specialist",
                        model: "",
                        provider: "",
                        tools: null,
                        workspace_dir: null,
                        mode: "subagent",
                        created_at: 0,
                        updated_at: 0,
                    },
                    {
                        key: "projhelper",
                        name: "Proj Helper",
                        description: "project specialist",
                        model: "",
                        provider: "",
                        tools: null,
                        workspace_dir: null,
                        mode: "subagent",
                        source: "project",
                        editable_fields: [],
                        created_at: 0,
                        updated_at: 0,
                    },
                ],
            }),
            { headers: { "content-type": "application/json" } },
        );
    }
    return realFetch(input, init);
}) as typeof fetch;

afterAll(() => {
    globalThis.fetch = realFetch;
});

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { AppProvider } = await import("../context/app.tsx");
const { ComposerShell } = await import("../test-utils/composer-harness.tsx");
const { useChatStore } = await import("../stores/chat-store.ts");
const { WORKSPACE_DIR } = await import("../workspace.ts");
const { useMenuStore } = await import("../stores/menu-store.ts");

const submitted: { message: string }[] = [];

mock.module("../stream/chat-stream.ts", () => ({
    runChatStream: async (options: { message: string }) => {
        submitted.push(options);
    },
    interruptChat: async () => {},
    editAndResend: async () => {},
}));

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    // The candidate list arrives through an async readdir plus a store write, and
    // the suite runs files back to back — three short passes flaked under load.
    for (let pass = 0; pass < 8; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 40));
    }
}

beforeEach(() => {
    useMenuStore.getState().clear();
});

async function composer() {
    // The composer lives at the bottom of the screen, so the menu has room to
    // open above it — the same geometry the app uses.
    const setup = await testRender(
        <AppProvider>
            <ComposerShell height={24} />
        </AppProvider>,
        { width: 90, height: 24 },
    );
    await settle(setup);
    return setup;
}

async function type(
    setup: { renderer: { stdin: { emit: (event: string, data: Buffer) => void } } },
    text: string,
): Promise<void> {
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from(text));
    });
}

afterEach(() => {
    submitted.length = 0;
    useChatStore.setState({ isStreaming: false, sessionId: null });
});

test("a path query lists the directory before its files", async () => {
    const setup = await composer();

    await type(setup, "@src/l");
    await settle(setup);

    // `src/lib` exists in the TUI package the tests run from, and a query with a
    // slash must not be crowded out by sub-agents.
    const frame = setup.captureCharFrame();
    expect(frame).toContain("@src/lib");
    expect(frame).not.toContain("@coder");
    expect(WORKSPACE_DIR.length).toBeGreaterThan(0);
});

test("a project sub-agent is offered and the catalog is scoped to the workspace", async () => {
    const setup = await composer();

    await type(setup, "@proj");
    await settle(setup);

    expect(setup.captureCharFrame()).toContain("@projhelper");
    expect(
        agentUrls.some((url) =>
            url.includes(
                `/api/agents?workspace_dir=${encodeURIComponent(WORKSPACE_DIR)}`,
            ),
        ),
    ).toBe(true);
});

test("Enter accepts the highlighted path instead of sending a bare @", async () => {
    const setup = await composer();

    await type(setup, "@src/l");
    await settle(setup);
    await type(setup, "\r");
    await settle(setup);

    // The reported bug: with the menu open, Enter sent `@` and the model asked
    // the user what they meant. Enter must complete instead.
    expect(submitted).toHaveLength(0);
    expect(setup.captureCharFrame()).toContain("@src/lib/");
});

test("Tab walks from a directory into a file, then Enter sends the path", async () => {
    const setup = await composer();

    await type(setup, "@src/l");
    await settle(setup);
    await type(setup, "\t");
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("@src/");

    await type(setup, "att");
    await settle(setup);
    await type(setup, "\t");
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("@src/lib/attachments");

    await type(setup, " explain\r");
    await settle(setup);

    expect(submitted.at(-1)?.message).toContain("@src/lib/attachments");
});

test("a menu that no longer matches the token does not rewrite it", async () => {
    const setup = await composer();

    await type(setup, "@");
    await settle(setup);
    await type(setup, "zzz\r");
    await settle(setup);

    // Whatever the stale list held, the sent text is what was typed.
    expect(submitted.at(-1)?.message).toContain("@zzz");
});

test("Enter right after typing past the menu query accepts the agent, never sends the token", async () => {
    const setup = await composer();

    await type(setup, "@c");
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("@coder");

    // No settle between the last keystroke and Enter: the async file listing
    // for `@co` has not landed, so the menu still shows the `@c` highlight.
    await type(setup, "o\r");
    await settle(setup);

    expect(submitted).toHaveLength(0);
    expect(setup.captureCharFrame()).toContain("@coder ");
});

test("one backspace removes a whole accepted mention", async () => {
    const setup = await composer();

    await type(setup, "@src/l");
    await settle(setup);
    await type(setup, "\t");
    await settle(setup);
    await type(setup, "att");
    await settle(setup);
    await type(setup, "\t");
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("@src/lib/attachments");

    // A mention is one reference, not a string of characters.
    await type(setup, "\u007f");
    await settle(setup);

    const frame = setup.captureCharFrame();
    expect(frame).not.toContain("@src/lib/attachments");
    expect(frame).not.toContain("@src/lib/");
});

test("backspace mid-token still edits a half-typed directory", async () => {
    const setup = await composer();

    await type(setup, "@src/l");
    await settle(setup);
    await type(setup, "\t");
    await settle(setup);

    // `@src/lib/` was only a prefix, so ordinary editing must still work.
    await type(setup, "\u007f");
    await settle(setup);

    expect(setup.captureCharFrame()).toContain("@src/lib");
});

test("a menu row accepts on click and moves the selection on hover", async () => {
    const setup = await composer();

    await type(setup, "@src/l");
    await settle(setup);
    expect(useMenuStore.getState().items.length).toBeGreaterThan(0);

    // Hover moves the selection so the keyboard continues from the pointer.
    await act(async () => {
        useMenuStore.getState().hover(0);
    });
    await settle(setup);
    expect(useMenuStore.getState().selectedIndex).toBe(0);

    // A click accepts, exactly like Enter.
    await act(async () => {
        useMenuStore.getState().pick(0);
    });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("@src/lib/");
});
