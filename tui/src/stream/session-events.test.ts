import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";
import type { Goal } from "../lib/goal.ts";
import { handleFrame } from "./session-events.ts";

const originalFetch = globalThis.fetch;
let calls: string[] = [];

function goalFixture(overrides: Partial<Goal> = {}): Goal {
    return {
        id: "g-7f3",
        objective: "Migrate to the new API",
        status: "active",
        reason: "",
        rounds: 3,
        max_rounds: 50,
        stalls: 0,
        updated_at: 1720000000000,
        token_budget: null,
        tokens_used: 0,
        parse_failures: 0,
        transport_failures: 0,
        ...overrides,
    };
}

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

function mockFetch(handler: (url: string) => Response | Promise<Response>): void {
    globalThis.fetch = ((input: RequestInfo | URL) => {
        const url = String(input);
        calls.push(url);
        return Promise.resolve(handler(url));
    }) as typeof fetch;
}

function flush(): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, 10));
}

beforeEach(() => {
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useGoalStore.getState().clear();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useGoalStore.getState().clear();
});

describe("goal frames", () => {
    test("a goal frame stores the goal for its session", () => {
        const goal = goalFixture();
        handleFrame({ type: "goal", session_id: "s1", goal });
        expect(useGoalStore.getState().byId["s1"]).toEqual(goal);
    });

    test("goal null clears the session badge", () => {
        useGoalStore.getState().setGoal("s1", goalFixture());
        handleFrame({ type: "goal", session_id: "s1", goal: null });
        expect(useGoalStore.getState().byId["s1"]).toBeNull();
    });

    test("malformed goal frames are ignored without throwing", () => {
        const bad = [
            {},
            { type: "goal" },
            { type: "goal", session_id: 42, goal: null },
            { type: "goal", session_id: "s1" },
            { type: "goal", session_id: "s1", goal: "active" },
            { type: "goal", session_id: "s1", goal: 7 },
            { type: "goal", session_id: "s1", goal: ["g-1"] },
            { type: "unknown", session_id: "s1", goal: null },
        ];
        for (const frame of bad) {
            expect(() => handleFrame(frame)).not.toThrow();
        }
        expect(useGoalStore.getState().byId).toEqual({});
    });
});

describe("snapshot goal refresh", () => {
    test("a snapshot re-reads the open session's goal once", async () => {
        const goal = goalFixture();
        mockFetch(() => jsonResponse({ goal }));
        useChatStore.setState({ sessionId: "s1" });

        handleFrame({ type: "snapshot", active: [] });
        await flush();

        expect(calls).toHaveLength(1);
        expect(calls[0]).toEndWith("/api/sessions/s1/goal");
        expect(useGoalStore.getState().byId["s1"]).toEqual(goal);
    });

    test("no open session means no fetch", async () => {
        mockFetch(() => jsonResponse({ goal: goalFixture() }));

        handleFrame({ type: "snapshot", active: [] });
        await flush();

        expect(calls).toHaveLength(0);
    });

    test("a failed refresh leaves other frames alone", async () => {
        mockFetch(() => {
            throw new Error("backend down");
        });
        useChatStore.setState({ sessionId: "s1" });

        expect(() => handleFrame({ type: "snapshot", active: [] })).not.toThrow();
        await flush();

        const goal = goalFixture({ rounds: 4 });
        handleFrame({ type: "goal", session_id: "s1", goal });
        expect(useGoalStore.getState().byId["s1"]).toEqual(goal);
    });
});
