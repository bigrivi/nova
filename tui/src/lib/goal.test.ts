import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import {
    clearGoal,
    formatGoal,
    getGoal,
    goalOpenSession,
    pauseGoal,
    resumeGoal,
    type Goal,
} from "./goal.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { setStreamTransportForTest } from "../stream/chat-stream.ts";
import type { StreamChatOptions } from "../api/nova-api.ts";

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

async function waitFor(ready: () => boolean, label: string): Promise<void> {
    const deadline = Date.now() + 2000;
    while (!ready()) {
        if (Date.now() > deadline) throw new Error(`timed out: ${label}`);
        await new Promise((resolve) => setTimeout(resolve, 5));
    }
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
        token_budget: null,
        tokens_used: 0,
        parse_failures: 0,
        transport_failures: 0,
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
    setStreamTransportForTest(null);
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

    test("an objective submits a goal-tagged chat turn", async () => {
        // Stub the transport, not fetch: earlier test files stub the
        // nova-api module process-wide, so a real streamChat may never
        // reach fetch in the full suite. runTurn still needs its ancillary
        // fetches answered (resolveProject, session stats).
        mockFetch(() => jsonResponse({}, 500));
        const turns: StreamChatOptions[] = [];
        setStreamTransportForTest(async (options) => {
            turns.push(options);
            options.onEvent({
                type: "data-nova-session",
                data: { sessionId: "s-new" },
            });
        });
        const tabId = openDraftTab();

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Goal submitted",
        );

        await waitFor(() => turns.length === 1, "goal turn posted");
        expect(turns[0]?.message).toBe("Migrate to the new API");
        expect(turns[0]?.metadata).toEqual({ goal: true });
        // The old set endpoint is never touched.
        expect(postedBodies("/goal")).toHaveLength(0);

        await waitFor(
            () => useChatStore.getState().sessionId === "s-new",
            "goal session adopted",
        );
        // The session arrives on the first stream frame, like a first turn.
        expect(useChatStore.getState().sessionId).toBe("s-new");
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === tabId)
                ?.sessionId,
        ).toBe("s-new");
        await flush();
    });

    test("a failed goal turn lands in the stream state, not as a throw", async () => {
        mockFetch(() => jsonResponse({}, 500));
        const turns: StreamChatOptions[] = [];
        setStreamTransportForTest(async (options) => {
            turns.push(options);
            throw new Error("backend down");
        });
        const tabId = openDraftTab();

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Goal submitted",
        );

        await waitFor(() => turns.length === 1, "goal turn posted");
        await waitFor(
            () => !useChatStore.getState().isStreaming,
            "goal turn settled",
        );
        expect(postedBodies("/goal")).toHaveLength(0);
        expect(useGoalStore.getState().byId).toEqual({});
        expect(useChatStore.getState().sessionId).toBeNull();
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === tabId)
                ?.sessionId,
        ).toBeNull();
        await flush();
    });

    test("a goal while streaming waits instead of starting a second turn", async () => {
        mockFetch(() => jsonResponse({}));
        openDraftTab();
        useChatStore.setState({ isStreaming: true });

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Still working: wait for this turn to finish, then /goal again",
        );
        expect(postedBodies("/api/chat/stream")).toHaveLength(0);
        expect(relevantCalls()).toHaveLength(0);
    });
});

describe("goalOpenSession with an open session", () => {
    function openSessionTab(sessionId: string): string {
        const tab = useTabStore.getState().create({ sessionId });
        useChatStore.getState().activate(tab.id, null);
        useTabStore.getState().select(tab.id);
        return tab.id;
    }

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

    test("an objective submits a goal-tagged turn on the open session", async () => {
        mockFetch(() => jsonResponse({}, 500));
        const turns: StreamChatOptions[] = [];
        setStreamTransportForTest(async (options) => {
            turns.push(options);
        });
        openSessionTab("s1");

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Goal submitted",
        );

        await waitFor(() => turns.length === 1, "goal turn posted");
        expect(turns[0]?.message).toBe("Migrate to the new API");
        expect(turns[0]?.sessionId).toBe("s1");
        expect(turns[0]?.metadata).toEqual({ goal: true });
        expect(postedBodies("/goal")).toHaveLength(0);

        await waitFor(
            () => !useChatStore.getState().isStreaming,
            "goal turn settled",
        );
        await flush();
    });

    test("a goal while streaming waits instead of starting a second turn", async () => {
        mockFetch(() => jsonResponse({}));
        openSessionTab("s1");
        useChatStore.setState({ isStreaming: true });

        expect(await goalOpenSession("Migrate to the new API")).toBe(
            "Still working: wait for this turn to finish, then /goal again",
        );
        expect(postedBodies("/api/chat/stream")).toHaveLength(0);
        expect(postedBodies("/goal")).toHaveLength(0);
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
