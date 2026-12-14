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
import { useTabStore } from "../stores/tab-store.ts";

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

function sseResponse(frames: unknown[]): Response {
    const body = frames
        .map((frame) => `data: ${JSON.stringify(frame)}\n\n`)
        .join("");
    return new Response(body, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
    });
}

/** Calls that hit the session-creation or goal endpoints. Mounted components
 *  from other test files stay subscribed to the stores and fire their own
 *  session-scoped reads (tasks, checkpoints, context) whenever the session
 *  changes, so assertions must filter to the endpoints under test instead of
 *  counting every fetch. */
function relevantCalls(): Call[] {
    return calls.filter(
        (call) =>
            call.url.endsWith("/api/chat/stream") ||
            (call.url.includes("/api/sessions/") &&
                call.url.endsWith("/goal")),
    );
}

/** POST bodies sent to one endpoint suffix, in order. */
function postedBodies(suffix: string): unknown[] {
    return calls
        .filter(
            (call) =>
                call.url.endsWith(suffix) && call.init?.method === "POST",
        )
        .map((call) => JSON.parse(String(call.init?.body)));
}

/** Let stray subscriber reads triggered by a store write settle while this
 *  file's fetch mock is still installed. */
function flush(): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, 10));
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
    useTabStore.getState().reset();
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useGoalStore.getState().clear();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useTabStore.getState().reset();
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

describe("goalOpenSession on a draft tab", () => {
    function openDraftTab(): string {
        const tab = useTabStore.getState().create();
        useTabStore.getState().select(tab.id);
        return tab.id;
    }

    test("pause explains that a goal comes first and creates nothing", async () => {
        mockFetch(() => jsonResponse({}));

        expect(await goalOpenSession("pause")).toBe(
            "Nothing to pause: set a goal first with /goal <objective>",
        );
        expect(relevantCalls()).toHaveLength(0);
    });

    test("resume explains that a goal comes first and creates nothing", async () => {
        mockFetch(() => jsonResponse({}));

        expect(await goalOpenSession("resume")).toBe(
            "Nothing to resume: set a goal first with /goal <objective>",
        );
        expect(relevantCalls()).toHaveLength(0);
    });

    test("clear explains that a goal comes first and creates nothing", async () => {
        mockFetch(() => jsonResponse({}));

        expect(await goalOpenSession("clear")).toBe(
            "Nothing to clear: set a goal first with /goal <objective>",
        );
        expect(relevantCalls()).toHaveLength(0);
    });

    test("no args asks for an objective and creates nothing", async () => {
        mockFetch(() => jsonResponse({}));

        expect(await goalOpenSession("")).toBe(
            "No goal yet: set one first with /goal <objective>",
        );
        expect(await goalOpenSession(undefined)).toBe(
            "No goal yet: set one first with /goal <objective>",
        );
        expect(relevantCalls()).toHaveLength(0);
    });

    test("an objective creates a session, adopts it, then sets the goal", async () => {
        const goal = goalFixture({ rounds: 0 });
        mockFetch((call) => {
            if (call.url.endsWith("/api/chat/stream")) {
                return sseResponse([
                    {
                        type: "data-nova-session",
                        data: { sessionId: "s-new" },
                    },
                ]);
            }
            if (call.url.endsWith("/api/sessions/s-new/goal")) {
                return jsonResponse({ goal });
            }
            // Stray reads from components other test files left mounted.
            return jsonResponse({});
        });
        const tabId = openDraftTab();

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Goal active · 0/50",
        );

        expect(postedBodies("/api/chat/stream")).toHaveLength(1);
        const creation = postedBodies("/api/chat/stream")[0] as Record<
            string,
            unknown
        >;
        expect(creation["message"]).toBe("Migrate to the new API");
        expect(postedBodies("/api/sessions/s-new/goal")).toEqual([
            {
                action: "set",
                objective: "Migrate to the new API",
                max_rounds: null,
            },
        ]);
        expect(useChatStore.getState().sessionId).toBe("s-new");
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === tabId)
                ?.sessionId,
        ).toBe("s-new");
        expect(useGoalStore.getState().byId["s-new"]).toEqual(goal);
        await flush();
    });

    test("a failed session creation throws without touching goal state", async () => {
        mockFetch((call) => {
            if (call.url.endsWith("/api/chat/stream")) {
                return jsonResponse({ detail: "backend down" }, 500);
            }
            // Stray reads from components other test files left mounted.
            return jsonResponse({});
        });
        const tabId = openDraftTab();

        await expect(goalOpenSession("Migrate to the new API")).rejects.toThrow(
            "backend down",
        );

        expect(
            postedBodies("/api/sessions/s-new/goal"),
        ).toHaveLength(0);
        expect(relevantCalls()).toHaveLength(1);
        expect(useGoalStore.getState().byId).toEqual({});
        expect(useChatStore.getState().sessionId).toBeNull();
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === tabId)
                ?.sessionId,
        ).toBeNull();
        await flush();
    });
});

describe("goalOpenSession with an open session", () => {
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
