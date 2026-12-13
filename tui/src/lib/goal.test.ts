import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import {
    clearGoal,
    formatGoal,
    getGoal,
    goalOpenSession,
    pauseGoal,
    resumeGoal,
    setGoal,
    type Goal,
} from "./goal.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";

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
        ...overrides,
    };
}

beforeEach(() => {
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useGoalStore.getState().clear();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useChatStore.getState().reset();
    useGoalStore.getState().clear();
});

describe("goal API", () => {
    test("getGoal reads the session's goal route", async () => {
        const goal = goalFixture();
        mockFetch(() => jsonResponse({ goal }));

        expect(await getGoal("s1")).toEqual({ goal });
        expect(calls[0]?.url).toEndWith("/api/sessions/s1/goal");
        expect(calls[0]?.init?.method ?? "GET").toBe("GET");
    });

    test("setGoal posts the set action with objective and max rounds", async () => {
        const goal = goalFixture();
        mockFetch(() => jsonResponse({ goal }));

        await setGoal("s1", "Ship it", 20);

        expect(calls[0]?.url).toEndWith("/api/sessions/s1/goal");
        expect(calls[0]?.init?.method).toBe("POST");
        expect(JSON.parse(String(calls[0]?.init?.body))).toEqual({
            action: "set",
            objective: "Ship it",
            max_rounds: 20,
        });
    });

    test("pause, resume and clear post their own actions", async () => {
        mockFetch(() => jsonResponse({ goal: goalFixture() }));

        await pauseGoal("s1");
        await resumeGoal("s1");
        await clearGoal("s1");

        const bodies = calls.map((call) =>
            JSON.parse(String(call.init?.body)),
        );
        expect(bodies.map((body) => body.action)).toEqual([
            "pause",
            "resume",
            "clear",
        ]);
    });

    test("a backend refusal passes detail through as the error", async () => {
        mockFetch(() => jsonResponse({ detail: "No active goal to pause" }, 409));

        await expect(pauseGoal("s1")).rejects.toThrow("No active goal to pause");
    });
});

describe("formatGoal", () => {
    test("shows status with rounds and appends the reason when present", () => {
        expect(formatGoal(goalFixture())).toBe("Goal active · 3/50");
        expect(formatGoal(goalFixture({ reason: "waiting on review" }))).toBe(
            "Goal active · 3/50 — waiting on review",
        );
    });
});

describe("goalOpenSession", () => {
    test("no open session means nothing to do", async () => {
        mockFetch(() => jsonResponse({ goal: null }));

        expect(await goalOpenSession("pause")).toBe(
            "Nothing to do: no open session",
        );
        expect(calls).toHaveLength(0);
    });

    test("no args without a goal shows usage", async () => {
        mockFetch(() => jsonResponse({ goal: null }));
        useChatStore.setState({ sessionId: "s1" });

        expect(await goalOpenSession("")).toBe(
            "Usage: /goal <objective> | pause | resume | clear",
        );
    });

    test("no args with a goal shows its status line", async () => {
        const goal = goalFixture({ reason: "halfway there" });
        mockFetch(() => jsonResponse({ goal }));
        useChatStore.setState({ sessionId: "s1" });

        expect(await goalOpenSession(undefined)).toBe(
            "Goal active · 3/50 — halfway there",
        );
        expect(useGoalStore.getState().byId["s1"]).toEqual(goal);
    });

    test("an objective sets the goal and refreshes the badge", async () => {
        const goal = goalFixture({ rounds: 0 });
        mockFetch(() => jsonResponse({ goal }));
        useChatStore.setState({ sessionId: "s1" });

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Goal active · 0/50",
        );
        expect(JSON.parse(String(calls[0]?.init?.body))).toMatchObject({
            action: "set",
            objective: "Migrate to the new API",
        });
        expect(useGoalStore.getState().byId["s1"]).toEqual(goal);
    });

    test("clear reports back and empties the badge", async () => {
        mockFetch(() => jsonResponse({ goal: null }));
        useChatStore.setState({ sessionId: "s1" });
        useGoalStore.getState().setGoal("s1", goalFixture());

        expect(await goalOpenSession("clear")).toBe("Goal cleared");
        expect(useGoalStore.getState().byId["s1"]).toBeNull();
    });

    test("a refusal throws the backend detail for the toast", async () => {
        mockFetch(() => jsonResponse({ detail: "No active goal to pause" }, 409));
        useChatStore.setState({ sessionId: "s1" });

        await expect(goalOpenSession("pause")).rejects.toThrow(
            "No active goal to pause",
        );
    });
});
