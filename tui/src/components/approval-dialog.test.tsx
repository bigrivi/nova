import { afterEach, beforeEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { ApprovalDialog } = await import("./ApprovalDialog.tsx");
const { useApprovalStore } = await import("../stores/approval-store.ts");

const PENDING = {
    sessionId: "s1",
    requestId: "r1",
    command: "rm -rf build",
    description: "remove the build dir",
    toolName: "",
    rememberable: false,
    family: "",
    target: "build",
    scriptScoped: false,
    dangerous: false,
    workspace: "",
    runId: 0,
};

const approvals: { url: string; body: unknown }[] = [];
const originalFetch = globalThis.fetch;

beforeEach(() => {
    approvals.length = 0;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.includes("/api/chat/approve")) {
            approvals.push({
                url,
                body: init?.body ? JSON.parse(String(init.body)) : null,
            });
            return new Response(JSON.stringify({ ok: true }), {
                status: 200,
                headers: { "Content-Type": "application/json" },
            });
        }
        return originalFetch(input, init);
    }) as typeof fetch;
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    useApprovalStore.setState({ pending: null, queue: [] });
});

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 3; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

async function press(
    setup: { renderer: { stdin: { emit: (event: string, data: Buffer) => void } } },
    data: string,
): Promise<void> {
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from(data));
    });
}

test("a dangerous approval rejects on Enter by default", async () => {
    const setup = await testRender(
        <ApprovalDialog pending={{ ...PENDING, dangerous: true }} />,
        { width: 90, height: 14 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(frame).toContain("←/→ select");
    expect(frame).toContain("esc reject");

    await press(setup, "\r");
    await settle(setup);
    expect(approvals).toHaveLength(1);
    expect(approvals[0]?.body).toMatchObject({
        request_id: "r1",
        approved: false,
    });
    setup.renderer.destroy();
});

test("a dangerous approval can be moved to Approve and confirmed", async () => {
    const setup = await testRender(
        <ApprovalDialog pending={{ ...PENDING, dangerous: true }} />,
        { width: 90, height: 14 },
    );
    await settle(setup);

    await press(setup, "\x1b[C");
    await settle(setup);
    await press(setup, "\r");
    await settle(setup);
    expect(approvals).toHaveLength(1);
    expect(approvals[0]?.body).toMatchObject({
        request_id: "r1",
        approved: true,
    });
    setup.renderer.destroy();
});

test("a queued approval shows how many more are waiting and what they are", async () => {
    useApprovalStore.getState().setPending({ ...PENDING, requestId: "r1" });
    useApprovalStore.getState().setPending({
        ...PENDING,
        requestId: "r2",
        command: "npm test",
        description: "",
    });
    useApprovalStore.getState().setPending({
        ...PENDING,
        requestId: "r3",
        command: "git status",
        description: "",
    });

    const setup = await testRender(
        <ApprovalDialog pending={{ ...PENDING, requestId: "r1" }} />,
        { width: 90, height: 18 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(frame).toContain("1 of 3 waiting");
    expect(frame).toContain("Waiting behind this");
    expect(frame).toContain("npm test");
    expect(frame).toContain("git status");
    setup.renderer.destroy();
});
