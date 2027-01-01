import type { ThreadMessageLike } from "@assistant-ui/react";
import { describe, expect, it, vi } from "vitest";

import type { NovaStreamEvent } from "../types/nova";
import {
    handleStreamEvent,
    STREAM_PATCH_TYPES,
    type StreamEngineDeps,
    type StreamHandlerEnv,
} from "./stream-engine";
import { DRAFT_THREAD_ID } from "./nova-constants";

function makeEnv(overrides: Partial<StreamHandlerEnv> = {}): StreamHandlerEnv {
    return {
        originThreadId: "t-1",
        prompt: "hello",
        draftProjectId: null,
        agentKey: "main",
        assistantMessageId: "a-1",
        state: { activeThreadId: "t-1" },
        flags: { requiresInput: false, pendingAskUser: null },
        ...overrides,
    };
}

function makeDeps(overrides: Partial<StreamEngineDeps> = {}): StreamEngineDeps {
    return {
        abortControllersRef: { current: new Map() },
        seenSequencesRef: { current: new Map() },
        expectOwnActiveRef: { current: new Set<string>() },
        sessionIdRef: { current: "t-1" },
        currentThreadIdRef: { current: "t-1" },
        setThreadRunning: vi.fn(),
        setThreadMessages: vi.fn(),
        setMessagesByThreadId: vi.fn(),
        setCurrentThreadId: vi.fn(),
        setThreads: vi.fn(),
        runTransition: (fn) => fn(),
        reasoning: {
            setCompacting: vi.fn(),
            appendCompactionDelta: vi.fn(),
            setRetry: vi.fn(),
        },
        approval: {
            setPendingForSession: vi.fn(),
            setPending: vi.fn(),
            clearPendingForSession: vi.fn(),
        },
        todo: { setActive: vi.fn() },
        plan: { setPlan: vi.fn(), updateStep: vi.fn() },
        contextUsage: { setForSession: vi.fn() },
        queue: { dropSteerByIds: vi.fn(), dropSteerPending: vi.fn() },
        ...overrides,
    };
}

describe("handleStreamEvent sequence dedup", () => {
    it("skips a replayed sequence for the same thread", () => {
        const deps = makeDeps();
        const env = makeEnv();
        const event: NovaStreamEvent = {
            type: "text-delta",
            delta: "x",
            sequence: 7,
        };
        handleStreamEvent(event, env, deps);
        handleStreamEvent(event, env, deps);
        expect(deps.setThreadMessages).toHaveBeenCalledTimes(1);
        expect(deps.seenSequencesRef.current.get("t-1")?.has(7)).toBe(true);
    });

    it("applies unsequenced events every time", () => {
        const deps = makeDeps();
        const env = makeEnv();
        const event: NovaStreamEvent = { type: "text-delta", delta: "x" };
        handleStreamEvent(event, env, deps);
        handleStreamEvent(event, env, deps);
        expect(deps.setThreadMessages).toHaveBeenCalledTimes(2);
    });
});

describe("handleStreamEvent control frames", () => {
    it("toggles compaction on start and end", () => {
        const deps = makeDeps();
        const env = makeEnv();
        handleStreamEvent({ type: "data-nova-compaction-start" }, env, deps);
        expect(deps.reasoning.setCompacting).toHaveBeenLastCalledWith(true);
        handleStreamEvent({ type: "data-nova-compaction-end" }, env, deps);
        expect(deps.reasoning.setCompacting).toHaveBeenLastCalledWith(false);
    });

    it("shows a retry, then clears it once the stream moves on", () => {
        // The retry line describes a wait that is happening, so it has to be
        // taken down by the stream that put it up. A timer would either cut a
        // long retry short or leave a stale line after it had succeeded.
        const deps = makeDeps();
        const env = makeEnv();

        handleStreamEvent(
            {
                type: "data-nova-retry",
                data: {
                    attempt: 2,
                    total: 6,
                    wait_seconds: 4,
                    reason: "Upstream request failed: Endpoint is unavailable.",
                },
            },
            env,
            deps,
        );
        expect(deps.reasoning.setRetry).toHaveBeenLastCalledWith({
            attempt: 2,
            total: 6,
            reason: "Upstream request failed: Endpoint is unavailable.",
        });

        handleStreamEvent({ type: "text-delta", delta: "hi" }, env, deps);
        expect(deps.reasoning.setRetry).toHaveBeenLastCalledWith(null);
    });

    it("keeps the retry up across a heartbeat", () => {
        // A heartbeat says the connection is alive, not that the request went
        // through, so it must not take the line down.
        const deps = makeDeps();
        const env = makeEnv();
        handleStreamEvent(
            { type: "data-nova-retry", data: { attempt: 1, total: 6 } },
            env,
            deps,
        );
        vi.mocked(deps.reasoning.setRetry).mockClear();

        handleStreamEvent({ type: "data-nova-heartbeat" }, env, deps);

        expect(deps.reasoning.setRetry).not.toHaveBeenCalled();
    });

    it("forwards each summary chunk while compacting", () => {
        const deps = makeDeps();
        const env = makeEnv();
        handleStreamEvent(
            { type: "data-nova-compaction-delta", data: { delta: "Request: " } },
            env,
            deps,
        );
        handleStreamEvent(
            { type: "data-nova-compaction-delta", data: { delta: "fix the bug" } },
            env,
            deps,
        );
        expect(deps.reasoning.appendCompactionDelta).toHaveBeenNthCalledWith(
            1,
            "Request: ",
        );
        expect(deps.reasoning.appendCompactionDelta).toHaveBeenNthCalledWith(
            2,
            "fix the bug",
        );
    });

    it("tolerates a compaction delta without a payload", () => {
        const deps = makeDeps();
        handleStreamEvent({ type: "data-nova-compaction-delta" }, makeEnv(), deps);
        expect(deps.reasoning.appendCompactionDelta).toHaveBeenLastCalledWith("");
    });

    it("ignores heartbeat frames", () => {
        const deps = makeDeps();
        handleStreamEvent({ type: "data-nova-heartbeat" }, makeEnv(), deps);
        expect(deps.setThreadMessages).not.toHaveBeenCalled();
        expect(deps.reasoning.setCompacting).not.toHaveBeenCalled();
    });

    it("sets pending approval only for the current thread", () => {
        const deps = makeDeps({ currentThreadIdRef: { current: "t-1" } });
        const event: NovaStreamEvent = {
            type: "data-nova-approval-required",
            data: { requestId: "r", command: "c", description: "d" },
        };
        handleStreamEvent(event, makeEnv(), deps);
        expect(deps.approval.setPendingForSession).toHaveBeenCalledWith("t-1", {
            sessionId: "t-1",
            requestId: "r",
            command: "c",
            description: "d",
            toolName: "shell",
            rememberable: true,
            family: "",
            scriptScoped: false,
            dangerous: false,
            workspace: "",
            target: "",
        });
        expect(deps.approval.setPending).toHaveBeenCalledTimes(1);
    });

    it("does not surface approval for a background thread", () => {
        const deps = makeDeps({ currentThreadIdRef: { current: "other" } });
        const event: NovaStreamEvent = {
            type: "data-nova-approval-required",
            data: { requestId: "r", command: "c", description: "d" },
        };
        handleStreamEvent(event, makeEnv(), deps);
        expect(deps.approval.setPendingForSession).toHaveBeenCalledTimes(1);
        expect(deps.approval.setPending).not.toHaveBeenCalled();
    });

    it("clears the approval when a resolved frame replays after it", () => {
        // A second client opening the session replays approval-required then
        // approval-resolved; the take-back must clear the ghost prompt.
        const deps = makeDeps({ currentThreadIdRef: { current: "t-1" } });
        const env = makeEnv();
        handleStreamEvent(
            {
                type: "data-nova-approval-required",
                data: { requestId: "r", command: "c", description: "d" },
            },
            env,
            deps,
        );
        handleStreamEvent(
            {
                type: "data-nova-approval-resolved",
                data: { requestId: "r", approved: true },
            },
            env,
            deps,
        );
        expect(deps.approval.clearPendingForSession).toHaveBeenCalledWith(
            "t-1",
            "r",
        );
    });

    it("raises the requiresInput flag", () => {
        const env = makeEnv();
        handleStreamEvent({ type: "data-nova-input-required" }, env, makeDeps());
        expect(env.flags.requiresInput).toBe(true);
    });

    it("records context usage for the active thread", () => {
        const deps = makeDeps();
        const event: NovaStreamEvent = {
            type: "data-nova-context",
            data: { used: 49500, limit: 300000, percent: 16 },
        };
        handleStreamEvent(event, makeEnv(), deps);
        expect(deps.contextUsage.setForSession).toHaveBeenCalledWith("t-1", {
            used: 49500,
            limit: 300000,
            percent: 16,
        });
        expect(deps.setThreadMessages).not.toHaveBeenCalled();
    });

    it("ignores context frames with a useless limit", () => {
        const deps = makeDeps();
        handleStreamEvent(
            {
                type: "data-nova-context",
                data: { used: 10, limit: 0, percent: 0 },
            },
            makeEnv(),
            deps,
        );
        expect(deps.contextUsage.setForSession).not.toHaveBeenCalled();
    });

    it("throws on error events", () => {
        expect(() =>
            handleStreamEvent(
                { type: "error", errorText: "boom" },
                makeEnv(),
                makeDeps(),
            ),
        ).toThrow("boom");
    });
});

describe("handleStreamEvent tool side effects", () => {
    it("captures ask-user input and still patches the message", () => {
        const deps = makeDeps();
        const env = makeEnv();
        handleStreamEvent(
            {
                type: "tool-input-available",
                toolCallId: "call-1",
                toolName: "ask_user",
                input: { q: 1 },
            },
            env,
            deps,
        );
        expect(env.flags.pendingAskUser).toEqual({ input: { q: 1 } });
        expect(deps.todo.setActive).not.toHaveBeenCalled();
        expect(deps.setThreadMessages).toHaveBeenCalledTimes(1);
    });

    it("routes todo_write input to the todo store", () => {
        const deps = makeDeps();
        handleStreamEvent(
            {
                type: "tool-input-available",
                toolCallId: "call-2",
                toolName: "todo_write",
                input: { todos: [] },
            },
            makeEnv(),
            deps,
        );
        expect(deps.todo.setActive).toHaveBeenCalledWith({ todos: [] });
    });

    it("routes plan_write input to the plan store", () => {
        const deps = makeDeps();
        const input = {
            goal: "ship it",
            steps: [{ id: "s1", content: "do it" }],
        };
        handleStreamEvent(
            {
                type: "tool-input-available",
                toolCallId: "call-3",
                toolName: "plan_write",
                input,
            },
            makeEnv(),
            deps,
        );
        expect(deps.plan.setPlan).toHaveBeenCalledWith(input);
    });

    it("routes plan_update input to the plan store", () => {
        const deps = makeDeps();
        handleStreamEvent(
            {
                type: "tool-input-available",
                toolCallId: "call-4",
                toolName: "plan_update",
                input: { step_id: "s1", status: "done", note: "ok" },
            },
            makeEnv(),
            deps,
        );
        expect(deps.plan.updateStep).toHaveBeenCalledWith("s1", "done", "ok");
    });
});

describe("handleStreamEvent patch dispatch", () => {
    it("patches every STREAM_PATCH_TYPES event onto the active thread", () => {
        for (const type of STREAM_PATCH_TYPES) {
            const deps = makeDeps();
            handleStreamEvent(
                { type, toolCallId: "c", data: { toolCallId: "c" } } as NovaStreamEvent,
                makeEnv(),
                deps,
            );
            expect(deps.setThreadMessages).toHaveBeenCalledWith(
                "t-1",
                expect.any(Function),
            );
        }
    });
});

describe("handleStreamEvent session handoff", () => {
    it("migrates controller, sequences, running flags and takes over the view", () => {
        const controller = new AbortController();
        const seen = new Set<number>([1, 2]);
        const deps = makeDeps({
            abortControllersRef: { current: new Map([["t-1", controller]]) },
            seenSequencesRef: { current: new Map([["t-1", seen]]) },
            sessionIdRef: { current: "t-1" },
        });
        const env = makeEnv({ state: { activeThreadId: "t-1" } });

        handleStreamEvent(
            { type: "data-nova-session", data: { sessionId: "real-1" } },
            env,
            deps,
        );

        expect(env.state.activeThreadId).toBe("real-1");
        expect(deps.abortControllersRef.current.get("real-1")).toBe(controller);
        expect(deps.abortControllersRef.current.has("t-1")).toBe(false);
        expect(deps.seenSequencesRef.current.get("real-1")).toBe(seen);
        expect(deps.setThreadRunning).toHaveBeenCalledWith("t-1", false);
        expect(deps.setThreadRunning).toHaveBeenCalledWith("real-1", true);
        expect(deps.setCurrentThreadId).toHaveBeenCalledWith("real-1");
        expect(deps.sessionIdRef.current).toBe("real-1");
        expect(deps.setThreads).toHaveBeenCalledTimes(1);
    });

    it("migrates the own-turn expectation onto the real session id", () => {
        const deps = makeDeps({
            abortControllersRef: {
                current: new Map([[DRAFT_THREAD_ID, new AbortController()]]),
            },
            expectOwnActiveRef: { current: new Set([DRAFT_THREAD_ID]) },
            sessionIdRef: { current: DRAFT_THREAD_ID },
        });
        const env = makeEnv({ state: { activeThreadId: DRAFT_THREAD_ID } });

        handleStreamEvent(
            { type: "data-nova-session", data: { sessionId: "real-1" } },
            env,
            deps,
        );

        expect(deps.expectOwnActiveRef.current.has("real-1")).toBe(true);
        expect(deps.expectOwnActiveRef.current.has(DRAFT_THREAD_ID)).toBe(
            false,
        );
    });

    it("does not take over the view when the user moved to another thread", () => {
        const deps = makeDeps({ sessionIdRef: { current: "other" } });
        const env = makeEnv({ state: { activeThreadId: "t-1" } });
        handleStreamEvent(
            { type: "data-nova-session", data: { sessionId: "real-1" } },
            env,
            deps,
        );
        expect(deps.setCurrentThreadId).not.toHaveBeenCalled();
        expect(deps.sessionIdRef.current).toBe("other");
    });

    it("clears draft messages when handing off from the draft thread", () => {
        const deps = makeDeps({ sessionIdRef: { current: DRAFT_THREAD_ID } });
        let stored: Record<string, ThreadMessageLike[]> = {
            [DRAFT_THREAD_ID]: [
                { id: "u", role: "user", content: "hi", createdAt: new Date(0) },
            ],
        };
        (deps.setMessagesByThreadId as ReturnType<typeof vi.fn>).mockImplementation(
            (updater: (p: Record<string, ThreadMessageLike[]>) => Record<string, ThreadMessageLike[]>) => {
                stored = updater(stored);
            },
        );
        const env = makeEnv({ state: { activeThreadId: DRAFT_THREAD_ID } });

        handleStreamEvent(
            { type: "data-nova-session", data: { sessionId: "real-1" } },
            env,
            deps,
        );

        expect(stored[DRAFT_THREAD_ID]).toEqual([]);
        expect(stored["real-1"]).toHaveLength(1);
    });

    it("drops the optimistic draft entry when handing off from the draft thread", () => {
        const deps = makeDeps({ sessionIdRef: { current: DRAFT_THREAD_ID } });
        let storedThreads = [
            {
                id: DRAFT_THREAD_ID,
                title: "optimistic",
                status: "regular",
                workspace_dir: null,
                project_id: null,
                pinned: false,
                updated_at: 0,
                agent_key: "main",
            },
        ];
        (
            deps.setThreads as ReturnType<typeof vi.fn>
        ).mockImplementation(
            (
                updater: (
                    p: typeof storedThreads,
                ) => typeof storedThreads,
            ) => {
                storedThreads = updater(storedThreads);
            },
        );
        const env = makeEnv({ state: { activeThreadId: DRAFT_THREAD_ID } });

        handleStreamEvent(
            { type: "data-nova-session", data: { sessionId: "real-1" } },
            env,
            deps,
        );

        expect(
            storedThreads.some((t) => t.id === DRAFT_THREAD_ID),
        ).toBe(false);
        expect(storedThreads.some((t) => t.id === "real-1")).toBe(true);
    });

    it("ignores a handoff to the same or empty session id", () => {
        const deps = makeDeps();
        const env = makeEnv({ state: { activeThreadId: "t-1" } });
        handleStreamEvent(
            { type: "data-nova-session", data: { sessionId: "t-1" } },
            env,
            deps,
        );
        handleStreamEvent(
            { type: "data-nova-session", data: {} },
            env,
            deps,
        );
        expect(deps.setThreads).not.toHaveBeenCalled();
        expect(deps.setThreadRunning).not.toHaveBeenCalled();
    });
});
