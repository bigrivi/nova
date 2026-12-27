import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

// Answer the agents endpoints over fetch (as composer-mention.test.tsx does)
// instead of mock.module-ing nova-api, which would leak stubs process-wide.
const realFetch = globalThis.fetch;
const deleted: string[] = [];
const listUrls: string[] = [];

function agentRecord(key: string, name: string, source: string) {
    return {
        key,
        name,
        description: "",
        model: "m",
        provider: "p",
        tools: null,
        workspace_dir: null,
        mode: "primary",
        kind: "main",
        parents: [],
        source,
        editable_fields: source === "user" ? ["name"] : [],
        created_at: 0,
        updated_at: 0,
    };
}

globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
        typeof input === "string"
            ? input
            : input instanceof URL
              ? input.href
              : input.url;
    const path = url.split("?")[0] ?? url;
    if (path.endsWith("/api/agents")) {
        listUrls.push(url);
        return new Response(
            JSON.stringify({
                items: [
                    agentRecord("proj", "Project Agent", "project"),
                    agentRecord("mine", "My Agent", "user"),
                ],
            }),
            { headers: { "content-type": "application/json" } },
        );
    }
    if (init?.method === "DELETE" && path.includes("/api/agents/")) {
        deleted.push(decodeURIComponent(path.split("/api/agents/")[1] ?? ""));
        return new Response("{}", {
            headers: { "content-type": "application/json" },
        });
    }
    return realFetch(input, init);
}) as typeof fetch;

afterAll(() => {
    globalThis.fetch = realFetch;
});

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { AgentsScreen } = await import("./AgentsScreen.tsx");
const { useChatStore } = await import("../../stores/chat-store.ts");
const { useToastStore } = await import("../../stores/toast-store.ts");
const { WORKSPACE_DIR } = await import("../../workspace.ts");

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 6; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 20));
    }
}

afterEach(() => {
    deleted.length = 0;
    listUrls.length = 0;
    useToastStore.getState().hide();
    useChatStore.setState({ agentKey: "main", agentName: "Main" });
});

async function renderAgents(deletable: boolean) {
    const setup = await testRender(<AgentsScreen deletable={deletable} />, {
        width: 100,
        height: 30,
    });
    await settle(setup);
    return setup;
}

test("delete mode refuses a project agent and marks its source", async () => {
    const setup = await renderAgents(true);

    const frame = setup.captureCharFrame();
    expect(frame).toContain("[project]");
    expect(frame).not.toContain("[user]");
    expect(
        listUrls.some((url) =>
            url.includes(
                `/api/agents?workspace_dir=${encodeURIComponent(WORKSPACE_DIR)}`,
            ),
        ),
    ).toBe(true);

    await act(async () => {
        setup.mockInput.pressEnter();
    });
    await settle(setup);

    expect(deleted).toEqual([]);
    expect(useToastStore.getState().message).toBe(
        "Cannot delete read-only agent",
    );
});

test("delete mode still deletes a user agent", async () => {
    const setup = await renderAgents(true);

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b[B"));
    });
    await settle(setup);
    await act(async () => {
        setup.mockInput.pressEnter();
    });
    await settle(setup);

    expect(deleted).toEqual(["mine"]);
});
