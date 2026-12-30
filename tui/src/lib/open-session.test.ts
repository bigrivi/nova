/** Opening a conversation restores its route and agent, and writes nothing. */
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { getSessionRoute } from "../api/nova-api.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { loadOlderMessages, openSession } from "./open-session.ts";

type Call = { url: string; init?: RequestInit };

const originalFetch = globalThis.fetch;
let calls: Call[] = [];

function json(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "content-type": "application/json" },
    });
}

function userRecord(id: string) {
    return {
        id,
        session_id: "s1",
        role: "user",
        content: `text ${id}`,
        tool_call_id: null,
        tool_calls: [],
        time_created: 1,
    };
}

function stubFetch(
    routeStatus: number = 200,
    pageHandler?: (url: string) => unknown,
): void {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, init });
        if (url.includes("/messages?") || url.endsWith("/messages")) {
            const body = pageHandler?.(url);
            if (body instanceof Response) return body;
            return json(
                body ?? { items: [], cursor: { previous: null, next: null } },
            );
        }
        if (url.endsWith("/route")) {
            return routeStatus === 200
                ? json({
                      provider: "recorded-provider",
                      model: "recorded-model",
                      reasoning_effort: "high",
                  })
                : json({ detail: "not found" }, routeStatus);
        }
        if (url.includes("/api/agents/")) {
            return json({
                key: "coder",
                name: "Coder",
                model: "ignored",
                provider: "ignored",
            });
        }
        return json({}, 404);
    }) as typeof fetch;
}

function writesTo(path: string): Call[] {
    return calls.filter(
        (call) =>
            call.url.includes(path) &&
            (call.init?.method === "PATCH" ||
                call.init?.method === "PUT" ||
                call.init?.method === "POST"),
    );
}

beforeEach(() => {
    calls = [];
    useChatStore.setState({
        messages: [],
        sessionId: null,
        isStreaming: false,
        provider: "",
        model: "",
        reasoningEffort: "",
        agentKey: "main",
        agentName: "main",
        historyCursor: null,
        hasMoreHistory: false,
        loadingOlderHistory: false,
    });
});

afterEach(() => {
    globalThis.fetch = originalFetch;
});

describe("openSession", () => {
    test("restores the recorded route and the conversation's agent", async () => {
        stubFetch();

        await openSession("s1", "coder");

        const state = useChatStore.getState();
        expect(state.sessionId).toBe("s1");
        expect(state.agentKey).toBe("coder");
        expect(state.agentName).toBe("Coder");
        expect(state.provider).toBe("recorded-provider");
        expect(state.model).toBe("recorded-model");
        expect(state.reasoningEffort).toBe("high");
    });

    test("writes nothing back to the catalog or the session row", async () => {
        stubFetch();

        await openSession("s1", "coder");

        expect(writesTo("/api/agents")).toEqual([]);
        expect(writesTo("/route")).toEqual([]);
    });

    test("a conversation without a recorded route keeps the current pick", async () => {
        stubFetch(404);
        useChatStore.setState({ provider: "keep", model: "keep-model" });

        await openSession("s1");

        const state = useChatStore.getState();
        expect(state.sessionId).toBe("s1");
        expect(state.provider).toBe("keep");
        expect(state.model).toBe("keep-model");
    });
});

describe("openSession history pagination", () => {
    test("loads the newest page with limit=50 and seeds the cursor", async () => {
        stubFetch(200, () => ({
            items: [userRecord("m2")],
            cursor: { previous: "m2", next: null },
        }));

        await openSession("s1");

        const messageCalls = calls.filter((call) =>
            call.url.includes("/messages"),
        );
        expect(messageCalls).toHaveLength(1);
        expect(messageCalls[0]?.url).toContain("/messages?limit=50");
        expect(messageCalls[0]?.url).not.toContain("before=");
        const state = useChatStore.getState();
        expect(state.messages.map((msg) => msg.id)).toEqual(["m2"]);
        expect(state.historyCursor).toBe("m2");
        expect(state.hasMoreHistory).toBe(true);
    });

    test("loadOlderMessages prepends the page before the cursor", async () => {
        stubFetch(200, (url) =>
            url.includes("before=m2")
                ? {
                      items: [userRecord("m1")],
                      cursor: { previous: null, next: null },
                  }
                : {
                      items: [userRecord("m2")],
                      cursor: { previous: "m2", next: null },
                  },
        );
        await openSession("s1");

        expect(await loadOlderMessages("s1")).toBe(true);

        const state = useChatStore.getState();
        expect(state.messages.map((msg) => msg.id)).toEqual(["m1", "m2"]);
        expect(state.historyCursor).toBeNull();
        expect(state.hasMoreHistory).toBe(false);
        expect(state.loadingOlderHistory).toBe(false);
        const olderCall = calls.find((call) => call.url.includes("before=m2"));
        expect(olderCall?.url).toContain("limit=50");

        // No more pages: a second call must not fetch again.
        const callCount = calls.length;
        expect(await loadOlderMessages("s1")).toBe(false);
        expect(calls).toHaveLength(callCount);
    });

    test("a failed older page keeps loaded messages and marks no-more", async () => {
        stubFetch(200, (url) =>
            url.includes("before=")
                ? json({ detail: "unknown cursor" }, 400)
                : {
                      items: [userRecord("m2")],
                      cursor: { previous: "m2", next: null },
                  },
        );
        await openSession("s1");

        expect(await loadOlderMessages("s1")).toBe(false);

        const state = useChatStore.getState();
        expect(state.messages.map((msg) => msg.id)).toEqual(["m2"]);
        expect(state.hasMoreHistory).toBe(false);
        expect(state.historyCursor).toBeNull();
        expect(state.loadingOlderHistory).toBe(false);
    });
});

describe("getSessionRoute", () => {
    test("returns null when the session has no route", async () => {
        stubFetch(404);
        expect(await getSessionRoute("s1")).toBeNull();
    });

    test("returns the recorded route", async () => {
        stubFetch();
        expect(await getSessionRoute("s1")).toEqual({
            provider: "recorded-provider",
            model: "recorded-model",
            reasoning_effort: "high",
        });
    });
});
