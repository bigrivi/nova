import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";
import { useLoopStore } from "../stores/loop-store.ts";
import { usePlanStore } from "../stores/plan-store.ts";
import { usePluginFrameStore } from "../stores/plugin-frame-store.ts";
import type { Goal } from "../lib/goal.ts";
import type { Loop } from "../lib/loop.ts";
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

function loopFixture(overrides: Partial<Loop> = {}): Loop {
    return {
        id: "lp-1",
        session_id: "s1",
        prompt: "poll CI",
        mode: "fixed",
        interval_seconds: 300,
        ticks: 3,
        max_ticks: 100,
        times_limit: null,
        until_condition: "",
        until_command: "",
        forever: false,
        status: "active",
        next_run_at: null,
        last_run_at: null,
        last_status: "",
        last_error: "",
        quiet_streak: 0,
        created_at: 1720000000000,
        updated_at: 1720000000000,
        expires_at: null,
        ...overrides,
    };
}

function storedPlan(): Record<string, unknown> {
    return {
        goal: "Ship the feature",
        steps: [
            {
                id: "step-1",
                content: "Design API",
                status: "done",
                deps: [],
                owner: "andy",
                write_scope: ["src/api.ts"],
                verify: "bun test",
                note: "approved",
                updated_at: 1720000000000,
            },
            {
                id: "step-2",
                content: "Wire UI",
                status: "in_progress",
                deps: ["step-1"],
                write_scope: ["src/ui.ts"],
                updated_at: 1720000001000,
            },
        ],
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
    useLoopStore.getState().clear();
    usePlanStore.getState().clear();
    usePluginFrameStore.getState().clear();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useGoalStore.getState().clear();
    useLoopStore.getState().clear();
    usePlanStore.getState().clear();
    usePluginFrameStore.getState().clear();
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
        const loop = loopFixture();
        mockFetch((url) =>
            url.endsWith("/loop")
                ? jsonResponse({ loop })
                : jsonResponse({ goal }),
        );
        useChatStore.setState({ sessionId: "s1" });

        handleFrame({ type: "snapshot", active: [] });
        await flush();

        expect(calls.filter((url) => url.endsWith("/goal"))).toHaveLength(1);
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

describe("loop frames", () => {
    test("a loop frame stores the loop for its session", () => {
        const loop = loopFixture();
        handleFrame({ type: "loop", session_id: "s1", loop });
        expect(useLoopStore.getState().bySession["s1"]).toEqual(loop);
    });

    test("loop null clears the session badge", () => {
        useLoopStore.getState().setLoop("s1", loopFixture());
        handleFrame({ type: "loop", session_id: "s1", loop: null });
        expect(useLoopStore.getState().bySession["s1"]).toBeNull();
    });

    test("malformed loop frames are ignored without throwing", () => {
        const bad = [
            {},
            { type: "loop" },
            { type: "loop", session_id: 42, loop: null },
            { type: "loop", session_id: "s1" },
            { type: "loop", session_id: "s1", loop: "active" },
            { type: "loop", session_id: "s1", loop: 7 },
            { type: "loop", session_id: "s1", loop: ["l-1"] },
        ];
        for (const frame of bad) {
            expect(() => handleFrame(frame)).not.toThrow();
        }
        expect(useLoopStore.getState().bySession).toEqual({});
    });
});

describe("snapshot loop refresh", () => {
    test("a snapshot re-reads the open session's loop", async () => {
        const loop = loopFixture();
        mockFetch((url) =>
            url.endsWith("/loop")
                ? jsonResponse({ loop })
                : jsonResponse({ goal: null }),
        );
        useChatStore.setState({ sessionId: "s1" });

        handleFrame({ type: "snapshot", active: [] });
        await flush();

        expect(calls.filter((url) => url.endsWith("/loop"))).toHaveLength(1);
        expect(useLoopStore.getState().bySession["s1"]).toEqual(loop);
    });

    test("a failed loop refresh keeps the last badge", async () => {
        const loop = loopFixture();
        useLoopStore.getState().setLoop("s1", loop);
        mockFetch((url) => {
            if (url.endsWith("/loop")) throw new Error("backend down");
            return jsonResponse({ goal: null });
        });
        useChatStore.setState({ sessionId: "s1" });

        handleFrame({ type: "snapshot", active: [] });
        await flush();

        expect(useLoopStore.getState().bySession["s1"]).toEqual(loop);
    });
});

describe("plan frames", () => {
    test("a plan frame stores the plan for its session", () => {
        handleFrame({ type: "plan", session_id: "s1", plan: storedPlan() });

        expect(usePlanStore.getState().byId["s1"]).toEqual({
            goal: "Ship the feature",
            steps: [
                {
                    id: "step-1",
                    content: "Design API",
                    status: "done",
                    deps: [],
                    owner: "andy",
                    writeScope: ["src/api.ts"],
                    verify: "bun test",
                    note: "approved",
                },
                {
                    id: "step-2",
                    content: "Wire UI",
                    status: "in_progress",
                    deps: ["step-1"],
                    writeScope: ["src/ui.ts"],
                },
            ],
        });
    });

    test("malformed plan frames are ignored without throwing", () => {
        const bad = [
            { type: "plan", plan: storedPlan() },
            { type: "plan", session_id: "", plan: storedPlan() },
            { type: "plan", session_id: 42, plan: storedPlan() },
            { type: "plan", session_id: "s1" },
            { type: "plan", session_id: "s1", plan: "active" },
            { type: "plan", session_id: "s1", plan: 7 },
            { type: "plan", session_id: "s1", plan: null },
            { type: "plan", session_id: "s1", plan: ["step-1"] },
        ];
        for (const frame of bad) {
            expect(() => handleFrame(frame)).not.toThrow();
        }
        expect(usePlanStore.getState().byId).toEqual({});
    });
});

describe("snapshot plan refresh", () => {
    test("a snapshot re-reads the open session's plan once", async () => {
        const plan = storedPlan();
        mockFetch((url) => {
            if (url.endsWith("/plan")) {
                return jsonResponse({ root_session_id: "s1", ...plan });
            }
            if (url.endsWith("/loop")) {
                return jsonResponse({ loop: loopFixture() });
            }
            return jsonResponse({ goal: goalFixture() });
        });
        useChatStore.setState({ sessionId: "s1" });

        handleFrame({ type: "snapshot", active: [] });
        await flush();

        expect(calls.filter((url) => url.endsWith("/plan"))).toHaveLength(1);
        expect(usePlanStore.getState().byId["s1"]?.goal).toBe(
            "Ship the feature",
        );
        expect(usePlanStore.getState().byId["s1"]?.steps[0]).toEqual({
            id: "step-1",
            content: "Design API",
            status: "done",
            deps: [],
            owner: "andy",
            writeScope: ["src/api.ts"],
            verify: "bun test",
            note: "approved",
        });
    });

    test("a failed plan refresh keeps the last plan", async () => {
        const seeded = {
            goal: "Seed goal",
            steps: [
                {
                    id: "step-1",
                    content: "Seed step",
                    status: "pending" as const,
                    deps: [],
                    writeScope: [],
                },
            ],
        };
        usePlanStore.getState().setPlan("s1", seeded);
        mockFetch((url) => {
            if (url.endsWith("/plan")) throw new Error("backend down");
            if (url.endsWith("/loop")) return jsonResponse({ loop: null });
            return jsonResponse({ goal: null });
        });
        useChatStore.setState({ sessionId: "s1" });

        expect(() =>
            handleFrame({ type: "snapshot", active: [] }),
        ).not.toThrow();
        await flush();

        expect(usePlanStore.getState().byId["s1"]).toEqual(seeded);
    });
});

describe("plugin frames", () => {
    test("a plugin frame stores its data under the plugin/kind/session key", () => {
        handleFrame({
            type: "plugin",
            plugin_id: "board",
            kind: "tasks",
            session_id: "s1",
            data: { rows: [1] },
        });

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s1": { rows: [1] },
        });
    });

    test("an absent session_id keys under the empty slot", () => {
        handleFrame({
            type: "plugin",
            plugin_id: "board",
            kind: "meta",
            data: "global",
        });

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::meta::": "global",
        });
    });

    test("malformed plugin frames are ignored without throwing", () => {
        const bad = [
            { type: "plugin", kind: "k", data: 1 },
            { type: "plugin", plugin_id: "p", data: 1 },
            { type: "plugin", plugin_id: 3, kind: "k", data: 1 },
            { type: "plugin", plugin_id: "p", kind: null, data: 1 },
            { type: "plugin", plugin_id: "p", kind: "k", session_id: 7, data: 1 },
            { type: "plugin", plugin_id: "p", kind: "k", session_id: {}, data: 1 },
        ];
        for (const frame of bad) {
            expect(() => handleFrame(frame)).not.toThrow();
        }
        expect(usePluginFrameStore.getState().dataByKey).toEqual({});
    });

    test("a snapshot replaces retained plugin data, filtering malformed entries", () => {
        usePluginFrameStore.getState().applyPluginFrame({
            type: "plugin",
            pluginId: "board",
            kind: "stale",
            sessionId: null,
            data: "old",
        });

        handleFrame({
            type: "snapshot",
            active: [],
            plugins: [
                {
                    type: "plugin",
                    plugin_id: "board",
                    kind: "tasks",
                    session_id: "s1",
                    data: [1],
                },
                { plugin_id: "board", kind: "meta", data: "ok" },
                { type: "plugin", plugin_id: 1, kind: "x", data: null },
                { type: "task", task: {} },
                "nope",
            ],
        });

        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s1": [1],
            "board::meta::": "ok",
        });
    });

    test("a snapshot without plugins reseeds the plugin store to empty", () => {
        usePluginFrameStore.getState().applyPluginFrame({
            type: "plugin",
            pluginId: "board",
            kind: "tasks",
            sessionId: "s1",
            data: [1],
        });

        handleFrame({ type: "snapshot", active: [] });

        expect(usePluginFrameStore.getState().dataByKey).toEqual({});
    });
});
