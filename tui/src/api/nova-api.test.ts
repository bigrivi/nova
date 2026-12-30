import { afterEach, describe, expect, test } from "bun:test";
import {
    createAgent,
    deleteAgent,
    getSessionContext,
    interruptChat,
    listAgents,
    listCheckpoints,
    listMessagesPage,
    listModels,
    listProviders,
    listSessions,
    regenerateChat,
    restoreCheckpoint,
    streamChat,
    updateAgent,
} from "./nova-api.ts";

type Call = { url: string; init?: RequestInit };

const originalFetch = globalThis.fetch;
let calls: Call[] = [];

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

function mockFetch(handler: (call: Call) => Response): void {
    globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
        const call = { url: String(input), init };
        calls.push(call);
        return Promise.resolve(handler(call));
    }) as typeof fetch;
}

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
});

describe("nova-api", () => {
    test("listModels unwraps items", async () => {
        mockFetch(() => jsonResponse({ items: [{ id: "m1" }] }));
        expect(await listModels()).toEqual([{ id: "m1" }] as never);
        expect(calls[0]?.url).toEndWith("/api/models");
    });

    test("listProviders unwraps items", async () => {
        mockFetch(() => jsonResponse({ items: [{ key: "p" }] }));
        expect(await listProviders()).toEqual([{ key: "p" }] as never);
    });

    test("listSessions encodes the workspace query", async () => {
        mockFetch(() => jsonResponse({ items: [] }));
        await listSessions({ workspaceDir: "/tmp/a b" });
        expect(calls[0]?.url).toContain(
            "/api/sessions?workspace_dir=%2Ftmp%2Fa%20b",
        );
    });

    test("listAgents unwraps items", async () => {
        mockFetch(() => jsonResponse({ items: [{ key: "main" }] }));
        expect(await listAgents()).toEqual([{ key: "main" }] as never);
        expect(calls[0]?.url).toEndWith("/api/agents");
    });

    test("listAgents encodes the workspace query", async () => {
        mockFetch(() => jsonResponse({ items: [] }));
        await listAgents("/tmp/a b");
        expect(calls[0]?.url).toContain(
            "/api/agents?workspace_dir=%2Ftmp%2Fa%20b",
        );
    });

    test("createAgent posts JSON and returns the record", async () => {
        mockFetch(() => jsonResponse({ key: "plan", name: "Plan" }));
        const created = await createAgent({
            key: "plan",
            name: "Plan",
        } as never);
        expect(created).toEqual({ key: "plan", name: "Plan" } as never);
        expect(calls[0]?.init?.method).toBe("POST");
        expect(calls[0]?.init?.body).toBe(
            JSON.stringify({ key: "plan", name: "Plan" }),
        );
        const headers = calls[0]?.init?.headers as Record<string, string>;
        expect(headers["Content-Type"]).toBe("application/json");
    });

    test("createAgent carries project scope and workspace query", async () => {
        mockFetch(() => jsonResponse({ key: "repo-bot", name: "Repo Bot" }));
        await createAgent(
            { key: "repo-bot", name: "Repo Bot" } as never,
            { scope: "project", workspaceDir: "/repo with space" },
        );
        expect(calls[0]?.url).toContain(
            "/api/agents?scope=project&workspace_dir=%2Frepo%20with%20space",
        );
    });

    test("updateAgent sends PATCH", async () => {
        mockFetch(() => jsonResponse({}));
        await updateAgent("main", { provider: "p", model: "m" });
        expect(calls[0]?.url).toEndWith("/api/agents/main");
        expect(calls[0]?.init?.method).toBe("PATCH");
        expect(calls[0]?.init?.body).toBe(
            JSON.stringify({ provider: "p", model: "m" }),
        );
    });

    test("deleteAgent sends DELETE", async () => {
        mockFetch(() => jsonResponse({}));
        await deleteAgent("plan");
        expect(calls[0]?.url).toEndWith("/api/agents/plan");
        expect(calls[0]?.init?.method).toBe("DELETE");
    });

    test("listCheckpoints unwraps items", async () => {
        mockFetch(() =>
            jsonResponse({ items: [{ checkpoint_id: "m1", files: 2 }] }),
        );

        expect(await listCheckpoints("s1")).toEqual([
            { checkpoint_id: "m1", files: 2 },
        ] as never);
        expect(calls[0]?.url).toEndWith("/api/sessions/s1/checkpoints");
    });

    test("restoreCheckpoint posts to the checkpoint route", async () => {
        mockFetch(() => jsonResponse({ restored: ["a"], dropped_messages: 3 }));

        const report = await restoreCheckpoint("s1", "m1");

        expect(report.dropped_messages).toBe(3);
        expect(calls[0]?.url).toEndWith(
            "/api/sessions/s1/checkpoints/m1/restore",
        );
        expect(calls[0]?.init?.method).toBe("POST");
    });

    test("getSessionContext parses the body", async () => {        mockFetch(() =>
            jsonResponse({ used: 1, limit: 2, percent: 50, message_count: 3 }),
        );
        expect(await getSessionContext("s1")).toEqual({
            used: 1,
            limit: 2,
            percent: 50,
            message_count: 3,
        } as never);
    });

    test("non-2xx raises the backend detail", async () => {
        mockFetch(() => jsonResponse({ detail: "boom" }, 400));
        await expect(listModels()).rejects.toThrow("boom");
    });

    test("non-2xx without JSON falls back to the status", async () => {
        mockFetch(() => new Response("", { status: 500 }));
        await expect(listModels()).rejects.toThrow("Request failed with status 500");
    });

    test("interruptChat returns true when the server confirms", async () => {
        mockFetch(() => jsonResponse({ session_id: "s1", interrupted: true }));
        expect(await interruptChat("s1")).toBe(true);
        expect(calls[0]?.url).toEndWith("/api/chat/interrupt");
        expect(calls[0]?.init?.method).toBe("POST");
    });

    test("interruptChat returns false when nothing was live", async () => {
        mockFetch(() => jsonResponse({ session_id: "s1", interrupted: false }));
        expect(await interruptChat("s1")).toBe(false);
    });

    test("interruptChat returns null on non-2xx", async () => {
        mockFetch(() => new Response("err", { status: 500 }));
        expect(await interruptChat("s1")).toBeNull();
    });

    test("interruptChat returns null on network error", async () => {
        globalThis.fetch = (() =>
            Promise.reject(new Error("down"))) as unknown as typeof fetch;
        expect(await interruptChat("s1")).toBeNull();
    });

    test("interruptChat returns null on non-JSON body", async () => {
        mockFetch(() => new Response("not json", { status: 200 }));
        expect(await interruptChat("s1")).toBeNull();
    });

    test("streamChat emits one event per SSE frame", async () => {
        const frames = [
            `data: ${JSON.stringify({ type: "text-delta", delta: "a" })}\n\n`,
            `data: ${JSON.stringify({ type: "text-delta", delta: "b" })}\n\n`,
            "data: [DONE]\n\n",
        ];
        const stream = new ReadableStream<Uint8Array>({
            start(controller) {
                const encoder = new TextEncoder();
                for (const frame of frames) {
                    controller.enqueue(encoder.encode(frame));
                }
                controller.close();
            },
        });
        mockFetch(() => new Response(stream, { status: 200 }));

        const received: unknown[] = [];
        await streamChat({
            message: "hi",
            agentKey: "plan",
            reasoningEffort: "high",
            permissionMode: "acceptEdits",
            onEvent: (event) => received.push(event),
        });

        expect(received).toEqual([
            { type: "text-delta", delta: "a" },
            { type: "text-delta", delta: "b" },
        ] as never);
        const body = JSON.parse(String(calls[0]?.init?.body)) as Record<
            string,
            unknown
        >;
        expect(body.agent_key).toBe("plan");
        expect(body.reasoning_effort).toBe("high");
        // The mode has to reach the backend per turn: the agent cache is keyed
        // on it, which is what makes Shift+Tab take effect without a restart.
        expect(body.permission_mode).toBe("acceptEdits");
        expect(body.message).toBe("hi");
    });
});

describe("listMessagesPage", () => {
    test("carries the limit and returns the cursor", async () => {
        mockFetch(() =>
            jsonResponse({
                items: [{ id: "m9" }],
                cursor: { previous: "m9", next: null },
            }),
        );
        const page = await listMessagesPage("s1", { limit: 50 });
        expect(calls[0]?.url).toEndWith("/api/sessions/s1/messages?limit=50");
        expect(page.items).toEqual([{ id: "m9" }] as never);
        expect(page.cursor).toEqual({ previous: "m9", next: null });
    });

    test("encodes before as the older-page cursor", async () => {
        mockFetch(() =>
            jsonResponse({
                items: [{ id: "m1" }],
                cursor: { previous: null, next: null },
            }),
        );
        const page = await listMessagesPage("s 1", {
            limit: 50,
            before: "m 9/x",
        });
        expect(calls[0]?.url).toEndWith(
            "/api/sessions/s%201/messages?limit=50&before=m%209%2Fx",
        );
        expect(page.cursor?.previous).toBeNull();
    });

    test("a payload without a cursor reads as no older page", async () => {
        mockFetch(() => jsonResponse({ items: [] }));
        const page = await listMessagesPage("s1", { limit: 50 });
        expect(page).toEqual({ items: [], cursor: null });
    });
});

describe("regenerateChat", () => {
    function sseResponse(frames: unknown[]): Response {
        const body = frames
            .map((frame) => `data: ${JSON.stringify(frame)}\n\n`)
            .join("");
        return new Response(body, {
            status: 200,
            headers: { "Content-Type": "text/event-stream" },
        });
    }

    test("posts to the session's regenerate route", async () => {
        mockFetch(() => sseResponse([{ type: "response.completed" }]));

        const events: unknown[] = [];
        await regenerateChat({
            sessionId: "s1",
            provider: "openai",
            model: "gpt-x",
            reasoningEffort: "high",
            permissionMode: "ask",
            onEvent: (event) => events.push(event),
        });

        expect(calls[0]?.url).toEndWith("/api/sessions/s1/regenerate");
        expect(calls[0]?.init?.method).toBe("POST");
        expect(JSON.parse(String(calls[0]?.init?.body))).toEqual({
            provider: "openai",
            model: "gpt-x",
            reasoning_effort: "high",
            permission_mode: "ask",
        });
        expect(events).toEqual([{ type: "response.completed" }]);
    });

    test("escapes the session id", async () => {
        mockFetch(() => sseResponse([]));

        await regenerateChat({ sessionId: "a b", onEvent: () => {} });

        expect(calls[0]?.url).toEndWith("/api/sessions/a%20b/regenerate");
    });

    test("surfaces the backend's refusal", async () => {
        mockFetch(() =>
            jsonResponse(
                { detail: "This session has no user message to regenerate." },
                400,
            ),
        );

        await expect(
            regenerateChat({ sessionId: "s1", onEvent: () => {} }),
        ).rejects.toThrow("no user message");
    });
});
