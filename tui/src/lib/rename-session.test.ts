import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { useChatStore } from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { renameOpenSession } from "./rename-session.ts";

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

function renameCalls(): Call[] {
    return calls.filter(
        (call) =>
            call.url.endsWith("/api/sessions/s1") &&
            call.init?.method === "PATCH",
    );
}

beforeEach(() => {
    useTabStore.getState().reset();
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useTabStore.getState().reset();
    useChatStore.getState().reset();
});

describe("renameOpenSession", () => {
    test("an empty title shows usage without a request", async () => {
        mockFetch(() =>
            jsonResponse({ status: "renamed", session_id: "s1" }),
        );
        useChatStore.setState({ sessionId: "s1" });

        expect(await renameOpenSession("   ")).toBe("Usage: /rename <name>");
        expect(renameCalls()).toHaveLength(0);
    });

    test("no open session means nothing to rename", async () => {
        mockFetch(() =>
            jsonResponse({ status: "renamed", session_id: "s1" }),
        );

        expect(await renameOpenSession("New name")).toBe(
            "Nothing to rename: no open session",
        );
        expect(renameCalls()).toHaveLength(0);
    });

    test("trims the title and updates every tab on the session", async () => {
        mockFetch(() =>
            jsonResponse({ status: "renamed", session_id: "s1" }),
        );
        useChatStore.setState({ sessionId: "s1" });
        useTabStore.getState().create({ sessionId: "s1", title: "Old" });
        useTabStore.getState().create({ sessionId: "s1", title: "Old" });
        useTabStore.getState().create({ sessionId: "s2", title: "Other" });

        expect(await renameOpenSession("  My session  ")).toBe(
            "Renamed session to “My session”",
        );

        expect(renameCalls()).toHaveLength(1);
        expect(renameCalls()[0]?.url).toEndWith("/api/sessions/s1");
        expect(JSON.parse(String(renameCalls()[0]?.init?.body))).toEqual({
            title: "My session",
        });
        expect(useTabStore.getState().tabs.map((tab) => tab.title))
            .toEqual(["My session", "My session", "Other"]);
    });

    test("a backend refusal throws to the toast", async () => {
        mockFetch(() =>
            jsonResponse({ detail: "Title must be 1..200 characters" }, 400),
        );
        useChatStore.setState({ sessionId: "s1" });

        await expect(renameOpenSession("ok")).rejects.toThrow("1..200");
    });
});
