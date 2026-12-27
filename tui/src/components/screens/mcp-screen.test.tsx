import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";
import type { NovaMcpAuthStatus, NovaMcpServer } from "../../api/types.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

// Answer the MCP endpoints over fetch (as agents-screen.test.tsx does) instead
// of mock.module-ing the api module, which would leak stubs process-wide.
const realFetch = globalThis.fetch;
let listed: NovaMcpServer[] = [];
let statuses: Record<string, NovaMcpAuthStatus> = {};
const cleared: string[] = [];

globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
        typeof input === "string"
            ? input
            : input instanceof URL
              ? input.href
              : input.url;
    const path = url.split("?")[0] ?? url;
    const json = (body: unknown) =>
        new Response(JSON.stringify(body), {
            headers: { "content-type": "application/json" },
        });
    if (path.endsWith("/api/mcp-servers")) return json({ items: listed });
    if (path.endsWith("/api/config/mcp/auth/status")) {
        return json({ servers: statuses });
    }
    if (path.endsWith("/api/config/mcp/auth/start")) {
        return json({
            authorization_url: "https://issuer.test/authorize?x=1",
            expires_in: 600,
        });
    }
    if (path.endsWith("/api/config/mcp/auth/clear")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
            name?: string;
        };
        cleared.push(body.name ?? "");
        return json({ name: body.name, state: "none", expires_at: null });
    }
    return realFetch(input, init);
}) as typeof fetch;

afterAll(() => {
    globalThis.fetch = realFetch;
});

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { McpScreen } = await import("./McpScreen.tsx");
const { useToastStore } = await import("../../stores/toast-store.ts");

let openerWorks = true;
const opened: string[] = [];
function fakeOpen(url: string): boolean {
    opened.push(url);
    return openerWorks;
}

function server(overrides: Partial<NovaMcpServer> = {}): NovaMcpServer {
    return {
        name: "remote",
        transport: "http",
        command: "",
        args: [],
        url: "https://mcp.example/sse",
        env_keys: [],
        header_keys: [],
        loaded_tools: ["remote__ping"],
        skipped_tools: [],
        error: null,
        ...overrides,
    };
}

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 6; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 20));
    }
}

type Setup = Awaited<ReturnType<typeof testRender>>;

async function openFirst(): Promise<Setup> {
    const setup = await testRender(<McpScreen openUrl={fakeOpen} />, {
        width: 100,
        height: 30,
    });
    await settle(setup);
    await act(async () => {
        setup.mockInput.pressEnter();
    });
    await settle(setup);
    return setup;
}

async function press(setup: Setup, key: string) {
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from(key));
    });
    await settle(setup);
}

afterEach(() => {
    listed = [];
    statuses = {};
    openerWorks = true;
    cleared.length = 0;
    opened.length = 0;
    useToastStore.getState().hide();
});

test("the detail of an http server shows its auth state and a non-user scope", async () => {
    listed = [server({ scope: "project", active: false })];
    statuses = { remote: { state: "valid", expires_at: null } };
    const setup = await openFirst();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("auth: valid");
    expect(frame).toContain("scope: project (not loaded)");
    expect(frame).toContain("a clear auth");
});

test("the detail of a stdio server shows no auth hint", async () => {
    listed = [
        server({
            name: "local",
            transport: "stdio",
            command: "npx",
            args: ["-y", "srv"],
            url: "",
        }),
    ];
    const setup = await openFirst();
    const frame = setup.captureCharFrame();
    expect(frame).not.toContain("auth:");
    expect(frame).toContain("d remove · esc back");
});

test("a starts OAuth and opens the authorization URL", async () => {
    listed = [server()];
    statuses = { remote: { state: "none", expires_at: null } };
    const setup = await openFirst();
    await press(setup, "a");
    expect(opened).toEqual(["https://issuer.test/authorize?x=1"]);
    expect(useToastStore.getState().message).toContain(
        "Complete authorization in the browser",
    );
});

test("a shows the URL in a toast when the browser cannot be opened", async () => {
    listed = [server()];
    openerWorks = false;
    const setup = await openFirst();
    await press(setup, "a");
    expect(useToastStore.getState().message).toContain(
        "https://issuer.test/authorize?x=1",
    );
});

test("a clears an expired token instead of starting OAuth", async () => {
    listed = [server()];
    statuses = { remote: { state: "expired", expires_at: 1 } };
    const setup = await openFirst();
    await press(setup, "a");
    expect(cleared).toEqual(["remote"]);
    expect(opened).toEqual([]);
});
