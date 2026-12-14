import { describe, expect, test } from "bun:test";
import type { NovaStreamEvent } from "../api/types.ts";
import type { ApprovalPending } from "../stores/approval-store.ts";
import type { RetryState } from "../stores/chat-store.ts";
import {
    applyStreamEvent,
    parseAskQuestions,
    parseContextEvent,
    type StreamAccumulator,
    type StreamEffects,
} from "./apply-event.ts";

function makeEffects(overrides: Partial<StreamEffects> = {}) {
    const calls: string[] = [];
    let sessionId: string | null = "s1";
    let approval: ApprovalPending | null = null;
    let retry: RetryState | null = null;
    const effects: StreamEffects = {
        runId: 7,
        getSessionId: () => sessionId,
        setSessionId: (id) => {
            sessionId = id;
            calls.push(`session:${id}`);
        },
        markOwnActive: (id) => calls.push(`own:${id}`),
        getApproval: () => approval,
        setApproval: (pending) => {
            approval = pending;
            calls.push(pending ? `approval:${pending.requestId}` : "approval:null");
        },
        resolveApproval: (requestId) => {
            if (approval?.requestId === requestId) {
                approval = null;
            }
            calls.push(`resolve:${requestId}`);
        },
        setAskActive: (questions) =>
            calls.push(`ask:${questions?.length ?? "null"}`),
        setCtx: (used, limit, percent) =>
            calls.push(`ctx:${used}/${limit}/${percent}`),
        setTodos: () => calls.push("todos"),
        setPlan: () => calls.push("plan"),
        patchPlanStep: () => calls.push("plan-update"),
        startCompaction: (messages, tokens) =>
            calls.push(`compaction-start:${messages}/${tokens}`),
        endCompaction: () => calls.push("compaction-end"),
        setRetry: (next) => {
            retry = next;
        },
        setPending: (id, pending) => calls.push(`pending:${id}:${pending}`),
        insertWakeMessage: (text, wakeFor, variant) =>
            calls.push(`wake:${text}:${wakeFor}:${variant ?? ""}`),
        startTextPart: (id) => calls.push(`text-start:${id}`),
        appendTextDelta: (id, delta) => calls.push(`text:${id}:${delta}`),
        startReasoningPart: (id) => calls.push(`reasoning-start:${id}`),
        appendReasoningDelta: (id, delta) => calls.push(`reasoning:${id}:${delta}`),
        endReasoningPart: (id, elapsed) => calls.push(`reasoning-end:${id}:${elapsed}`),
        startToolCall: (id, tool) =>
            calls.push(`tool:${id}:${tool.toolName}:${tool.toolCallId}`),
        setToolInput: (id, callId, input) =>
            calls.push(`tool-input:${id}:${callId}:${JSON.stringify(input)}`),
        setToolOutput: (id, callId, output) =>
            calls.push(`tool-output:${id}:${callId}:${JSON.stringify(output)}`),
        setToolStatus: (id, callId, status) =>
            calls.push(`tool-status:${id}:${callId}:${status}`),
        failToolCall: (id, callId, message) =>
            calls.push(`tool-fail:${id}:${callId}:${message}`),
        ...overrides,
    };
    return { effects, calls, getRetry: () => retry };
}

function run(
    event: NovaStreamEvent,
    effects: StreamEffects,
    acc: StreamAccumulator = { askQuestions: null },
) {
    applyStreamEvent(event, "m1", effects, acc);
    return acc;
}

describe("parseAskQuestions", () => {
    test("accepts a questions array", () => {
        const [question] = parseAskQuestions({
            questions: [
                {
                    id: "q1",
                    header: "H",
                    question: "Q?",
                    input_type: "select",
                    options: [{ label: "A" }, { label: "B", value: "b" }],
                    multiple: true,
                },
            ],
        });
        expect(question?.id).toBe("q1");
        expect(question?.inputType).toBe("select");
        expect(question?.options.map((o) => o.label)).toEqual(["A", "B"]);
        expect(question?.multiple).toBe(true);
    });

    test("accepts a single question object", () => {
        const [question] = parseAskQuestions({
            question: { question: "Q?" },
        });
        expect(question?.id).toBe("q0");
        expect(question?.inputType).toBe("text");
    });

    test("rejects non-objects", () => {
        expect(parseAskQuestions(null)).toEqual([]);
        expect(parseAskQuestions("x")).toEqual([]);
    });
});

describe("parseContextEvent", () => {
    test("reads the data envelope", () => {
        expect(
            parseContextEvent({
                type: "data-nova-context",
                data: { used: 10, limit: 100, percent: 10 },
            }),
        ).toEqual({ used: 10, limit: 100, percent: 10 });
    });

    test("derives the percent when absent", () => {
        expect(
            parseContextEvent({
                type: "data-nova-context",
                data: { used: 25, limit: 100 },
            }),
        ).toEqual({ used: 25, limit: 100, percent: 25 });
    });
});

describe("applyStreamEvent", () => {
    test("records a new session and marks it own", () => {
        const { effects, calls } = makeEffects();
        run({ type: "data-nova-session", data: { sessionId: "s2" } }, effects);
        expect(calls).toEqual(["session:s2", "own:s2"]);
    });

    test("does not re-set or re-mark the same session", () => {
        const { effects, calls } = makeEffects();
        run({ type: "data-nova-session", data: { sessionId: "s1" } }, effects);
        // Replaying the session we already tail arms nothing: the token is
        // only for a turn this client starts (see runTurn), and a stale one
        // would swallow the next round's `state: active`.
        expect(calls).toEqual([]);
    });

    test("inserts a wake message", () => {
        const { effects, calls } = makeEffects();
        run(
            {
                type: "data-nova-wake",
                data: { text: "done", messageId: "job1" },
            },
            effects,
        );
        expect(calls).toEqual(["wake:done:job1:"]);
    });

    test("passes the server-set variant to the wake message", () => {
        const { effects, calls } = makeEffects();
        run(
            {
                type: "data-nova-wake",
                data: { text: "done", messageId: "job1", variant: "subagent" },
            },
            effects,
        );
        expect(calls).toEqual(["wake:done:job1:subagent"]);
    });

    test("routes text and reasoning deltas", () => {
        const { effects, calls } = makeEffects();
        run({ type: "text-start" }, effects);
        run({ type: "text-delta", delta: "hi" }, effects);
        run({ type: "reasoning-start" }, effects);
        run({ type: "reasoning-delta", delta: "why" }, effects);
        run({ type: "reasoning-end", elapsedMs: 12 }, effects);
        expect(calls).toEqual([
            "text-start:m1",
            "text:m1:hi",
            "reasoning-start:m1",
            "reasoning:m1:why",
            "reasoning-end:m1:12",
        ]);
    });

    test("tracks tool calls and failures", () => {
        const { effects, calls } = makeEffects();
        run(
            { type: "tool-input-start", toolCallId: "t1", toolName: "read" },
            effects,
        );
        run(
            {
                type: "tool-input-available",
                toolCallId: "t1",
                input: { filePath: "x" },
            },
            effects,
        );
        run(
            { type: "tool-output-available", toolCallId: "t1", output: "ok" },
            effects,
        );
        run(
            {
                type: "data-nova-tool-error",
                data: { toolCallId: "t1", message: "bad" },
            },
            effects,
        );
        expect(calls).toEqual([
            "tool:m1:read:t1",
            'tool-input:m1:t1:{"filePath":"x"}',
            'tool-output:m1:t1:"ok"',
            "tool-fail:m1:t1:bad",
        ]);
    });

    test("accumulates ask_user questions until input-required", () => {
        const { effects, calls } = makeEffects();
        const acc = run(
            {
                type: "tool-input-available",
                toolCallId: "t1",
                toolName: "ask_user",
                input: { questions: [{ question: "Q?" }] },
            },
            effects,
        );
        expect(acc.askQuestions).toHaveLength(1);
        run({ type: "data-nova-input-required" }, effects, acc);
        expect(calls).toEqual([
            'tool-input:m1:t1:{"questions":[{"question":"Q?"}]}',
            "ask:1",
        ]);
    });

    test("reports todo_write to the todo effect", () => {
        const { effects, calls } = makeEffects();
        run(
            {
                type: "tool-input-available",
                toolCallId: "t1",
                toolName: "todo_write",
                input: { todos: [] },
            },
            effects,
        );
        expect(calls).toContain("todos");
    });

    test("routes plan_write and plan_update to the plan effects", () => {
        const { effects, calls } = makeEffects();
        run(
            {
                type: "tool-input-available",
                toolCallId: "t1",
                toolName: "plan_write",
                input: { goal: "g", steps: [] },
            },
            effects,
        );
        run(
            {
                type: "tool-input-available",
                toolCallId: "t2",
                toolName: "plan_update",
                input: { id: "s1", status: "done" },
            },
            effects,
        );
        expect(calls).toContain("plan");
        expect(calls).toContain("plan-update");
    });

    test("builds an approval with defaults", () => {
        const { effects, calls } = makeEffects();
        run(
            {
                type: "data-nova-approval-required",
                data: {
                    requestId: "r1",
                    command: "rm -rf dist",
                    toolCallId: "t1",
                    dangerous: true,
                },
            },
            effects,
        );
        expect(calls).toEqual(["approval:r1", "tool-status:m1:t1:blocked"]);
    });

    test("clears only the matching approval", () => {
        const { effects, calls } = makeEffects();
        run(
            { type: "data-nova-approval-required", data: { requestId: "r1" } },
            effects,
        );
        run(
            { type: "data-nova-approval-resolved", data: { requestId: "r0" } },
            effects,
        );
        run(
            { type: "data-nova-approval-resolved", data: { requestId: "r1" } },
            effects,
        );
        expect(calls).toEqual([
            "approval:r1",
            "resolve:r0",
            "resolve:r1",
        ]);
    });

    test("routes context and compaction events", () => {
        const { effects, calls } = makeEffects();
        run(
            {
                type: "data-nova-context",
                data: { used: 5, limit: 10, percent: 50 },
            },
            effects,
        );
        run(
            {
                type: "data-nova-compaction-start",
                data: { message_count: 2, token_count: 100 },
            },
            effects,
        );
        run({ type: "data-nova-compaction-end" }, effects);
        expect(calls).toEqual([
            "ctx:5/10/50",
            "compaction-start:2/100",
            "compaction-end",
        ]);
    });

    test("throws on an error event", () => {
        const { effects } = makeEffects();
        expect(() =>
            run({ type: "error", errorText: "boom" }, effects),
        ).toThrow("boom");
    });

    test("ignores unknown events", () => {
        const { effects, calls } = makeEffects();
        run({ type: "data-nova-heartbeat" }, effects);
        run({ type: "finish" }, effects);
        expect(calls).toEqual([]);
    });

    test("a non-steer wake frame does not touch the steer queue", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
        });
        run(
            {
                type: "data-nova-wake",
                data: { text: "done", messageId: "job1", variant: "subagent" },
            },
            effects,
        );
        expect(calls).toEqual(["wake:done:job1:subagent"]);
    });

    test("a steer wake frame drops its pending marker with the frame count", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
        });
        run(
            {
                type: "data-nova-wake",
                data: {
                    text: "later",
                    messageId: "m3",
                    variant: "steer",
                    count: 2,
                },
            },
            effects,
        );
        expect(calls).toEqual(["wake:later:m3:steer", "steer-done:2"]);
    });

    test("a steer wake frame without a count drops one marker", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
        });
        run(
            {
                type: "data-nova-wake",
                data: { text: "later", messageId: "m3", variant: "steer" },
            },
            effects,
        );
        expect(calls).toEqual(["wake:later:m3:steer", "steer-done:1"]);
    });

    test("a steer batch inserts every message before dropping markers", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
        });
        run(
            {
                type: "data-nova-steer",
                data: {
                    messages: [
                        { id: "m1", content: "first" },
                        {
                            id: "m2",
                            content: "raw",
                            display_text: "shown",
                        },
                    ],
                    count: 2,
                },
            },
            effects,
        );
        expect(calls).toEqual([
            "wake:first:m1:steer",
            "wake:shown:m2:steer",
            "steer-done:2",
        ]);
    });

    test("a steer frame without messages falls back to text and messageId", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
        });
        run(
            {
                type: "data-nova-steer",
                data: { messageId: "m9", text: "hey" },
            },
            effects,
        );
        expect(calls).toEqual(["wake:hey:m9:steer", "steer-done:1"]);
    });

    test("server ids dequeue the pending bubbles instead of counting", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
            dropSteerByIds: (ids) => calls.push(`steer-drop:${ids.join(",")}`),
        });
        run(
            {
                type: "data-nova-steer",
                data: {
                    messages: [
                        { id: "m1", content: "first" },
                        { id: "m2", content: "second" },
                    ],
                    count: 2,
                    ids: ["inbox-a", "inbox-b"],
                },
            },
            effects,
        );
        expect(calls).toEqual([
            "wake:first:m1:steer",
            "wake:second:m2:steer",
            "steer-drop:inbox-a,inbox-b",
        ]);
    });

    test("a steer wake frame dequeues by its ids", () => {
        const { effects, calls } = makeEffects({
            onSteerDelivered: (count) => calls.push(`steer-done:${count}`),
            dropSteerByIds: (ids) => calls.push(`steer-drop:${ids.join(",")}`),
        });
        run(
            {
                type: "data-nova-wake",
                data: {
                    variant: "steer",
                    text: "go on",
                    messageId: "m1",
                    count: 1,
                    ids: ["inbox-a"],
                },
            },
            effects,
        );
        expect(calls).toEqual(["wake:go on:m1:steer", "steer-drop:inbox-a"]);
    });
});

describe("retry notices", () => {
    test("records the attempt, the wait and the upstream reason", () => {
        const { effects, getRetry } = makeEffects();
        run(
            {
                type: "data-nova-retry",
                data: {
                    attempt: 1,
                    total: 6,
                    wait_seconds: 60,
                    reason: "HTTP 429",
                },
            },
            effects,
        );
        expect(getRetry()).toEqual({
            attempt: 1,
            total: 6,
            waitSeconds: 60,
            reason: "HTTP 429",
        });
    });

    test("a progress frame clears the line", () => {
        const { effects, getRetry } = makeEffects();
        run(
            {
                type: "data-nova-retry",
                data: { attempt: 1, total: 6, wait_seconds: 60, reason: "HTTP 429" },
            },
            effects,
        );
        run({ type: "text-delta", delta: "hi" }, effects);
        expect(getRetry()).toBeNull();
    });

    test("a heartbeat keeps the line up", () => {
        const { effects, getRetry } = makeEffects();
        run(
            {
                type: "data-nova-retry",
                data: { attempt: 2, total: 6, wait_seconds: 120, reason: "" },
            },
            effects,
        );
        run({ type: "data-nova-heartbeat" }, effects);
        expect(getRetry()?.attempt).toBe(2);
    });
});
