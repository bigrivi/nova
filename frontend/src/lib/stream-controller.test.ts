import {
    fromThreadMessageLike,
    type ThreadMessageLike,
} from "@assistant-ui/react";
import { getAutoStatus, toMessagePartStatus } from "@assistant-ui/core/internal";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useQueueStore } from "../stores/queue-store";

import { DRAFT_THREAD_ID } from "./nova-constants";
import {
    createStreamController,
    isEmptyAssistantPlaceholder,
    type StreamControllerDeps,
    type StreamRoute,
} from "./stream-controller";

type StreamChatArgs = Parameters<
    StreamControllerDeps["api"]["streamChat"]
>[0];

interface HarnessOptions {
    currentThreadId?: string;
    sessionId?: string;
    draftProjectId?: string | null;
    running?: Record<string, boolean>;
    route?: Partial<StreamRoute>;
}

function makeHarness(options: HarnessOptions = {}) {
    const currentThreadIdRef = {
        current: options.currentThreadId ?? DRAFT_THREAD_ID,
    };
    const sessionIdRef = {
        current: options.sessionId ?? currentThreadIdRef.current,
    };
    const running: Record<string, boolean> = { ...(options.running ?? {}) };
    const messages: Record<string, ThreadMessageLike[]> = {};

    let pending:
        | { args: StreamChatArgs; resolve: () => void; reject: (e: unknown) => void }
        | null = null;

    const streamChat = vi.fn(
        (args: StreamChatArgs) =>
            new Promise<void>((resolve, reject) => {
                pending = { args, resolve, reject };
            }),
    );

    const route: StreamRoute = {
        provider: "openai",
        model: "gpt",
        agentKey: "main",
        reasoningEffort: null,
        permissionMode: "ask",
        ...options.route,
    };

    const setThreadRunning = vi.fn((threadId: string, value: boolean) => {
        running[threadId] = value;
    });
    const setThreadMessages = vi.fn(
        (
            threadId: string,
            updater:
                | ThreadMessageLike[]
                | ((messages: ThreadMessageLike[]) => ThreadMessageLike[]),
        ) => {
            const current = messages[threadId] || [];
            messages[threadId] =
                typeof updater === "function" ? updater(current) : updater;
        },
    );
    const setThreads = vi.fn();
    const setCurrentThreadId = vi.fn((threadId: string) => {
        currentThreadIdRef.current = threadId;
    });

    const api = {
        streamChat,
        getLastSequence: vi.fn(() => null),
        setLastSequence: vi.fn(),
        clearLastSequence: vi.fn(),
        interruptChat: vi.fn(async () => true as boolean | null),
    } as unknown as StreamControllerDeps["api"];

    const askUser = {
        setActiveForSession: vi.fn(),
        setActive: vi.fn(),
        clearActiveForSession: vi.fn(),
    };

    const deps: StreamControllerDeps = {
        currentThreadIdRef,
        sessionIdRef,
        conversation: {
            getCurrentThreadId: () => currentThreadIdRef.current,
            getThreadMessages: (threadId) => messages[threadId] ?? [],
            getDraftProjectId: () => options.draftProjectId ?? null,
            isRunning: (threadId) => !!running[threadId],
            setThreadRunning,
            setThreadMessages,
            setMessagesByThreadId: vi.fn(),
            setCurrentThreadId,
            setThreads,
        },
        getRoute: vi.fn(() => route),
        api,
        runTransition: (fn) => fn(),
        composer: { clear: vi.fn(), focus: vi.fn() },
        todo: { clear: vi.fn(), markOpenCancelled: vi.fn(), setActive: vi.fn() },
        plan: { setPlan: vi.fn(), updateStep: vi.fn() },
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
        contextUsage: { setForSession: vi.fn() },
        askUser,
    };

    const controller = createStreamController(deps);

    return {
        controller,
        deps,
        streamChat,
        setThreadRunning,
        setThreadMessages,
        setThreads,
        askUser,
        messages,
        running,
        currentThreadIdRef,
        emit: (event: Record<string, unknown>) => {
            (pending?.args.onEvent as (e: unknown) => void)?.(event);
        },
        finish: () => pending?.resolve(),
        fail: (error: unknown) => pending?.reject(error),
        lastArgs: () => pending?.args,
    };
}

function textOf(messages: ThreadMessageLike[] | undefined): string {
    return (messages ?? [])
        .flatMap((message) =>
            typeof message.content === "string"
                ? [message.content]
                : message.content.map((part) =>
                      part.type === "text" ? part.text : "",
                  ),
        )
        .join("");
}

describe("stream-controller regenerate", () => {
    const complete = { type: "complete", reason: "stop" } as const;

    it("replaces the last answer and streams the regenerate turn", async () => {
        const h = makeHarness({
            currentThreadId: "s1",
            sessionId: "s1",
            route: { permissionMode: "dontAsk" },
        });
        h.messages.s1 = [
            fromThreadMessageLike(
                { role: "user", content: [{ type: "text", text: "hi" }] },
                "u1",
                complete,
            ),
            fromThreadMessageLike(
                {
                    role: "assistant",
                    content: [{ type: "text", text: "old answer" }],
                },
                "a1",
                complete,
            ),
        ];

        const running = h.controller.regenerate();
        const args = h.lastArgs()!;
        expect(args.regenerate).toBe(true);
        expect(args.sessionId).toBe("s1");
        expect(args.message).toBe("");
        expect(args.permissionMode).toBe("dontAsk");

        const messages = h.messages.s1 ?? [];
        expect(messages.map((message) => message.role)).toEqual([
            "user",
            "assistant",
        ]);
        expect(textOf([messages[1]!])).toBe("");
        expect(h.deps.api.clearLastSequence).toHaveBeenCalledWith("s1");

        h.finish();
        await running;
    });

    it("ignores a draft thread", async () => {
        const h = makeHarness({
            currentThreadId: DRAFT_THREAD_ID,
            sessionId: DRAFT_THREAD_ID,
        });
        await h.controller.regenerate();
        expect(h.streamChat).not.toHaveBeenCalled();
    });

    it("ignores a thread that is already running", async () => {
        const h = makeHarness({
            currentThreadId: "s1",
            sessionId: "s1",
            running: { s1: true },
        });
        await h.controller.regenerate();
        expect(h.streamChat).not.toHaveBeenCalled();
    });
});

describe("stream-controller submit", () => {
    it("ignores an empty prompt", async () => {
        const h = makeHarness();
        await h.controller.submit("");
        expect(h.streamChat).not.toHaveBeenCalled();
    });

    it("ignores a submit while the origin thread is already running", async () => {
        const h = makeHarness({ running: { [DRAFT_THREAD_ID]: true } });
        await h.controller.submit("hi");
        expect(h.streamChat).not.toHaveBeenCalled();
    });

    it("ignores a second submit while a local stream is open", async () => {
        const h = makeHarness();
        void h.controller.submit("first");
        void h.controller.submit("second");
        expect(h.streamChat).toHaveBeenCalledTimes(1);
    });

    it("seeds the draft turn and streams with the resolved route", async () => {
        const h = makeHarness({
            route: {
                provider: "anthropic",
                model: "claude",
                agentKey: "main",
                reasoningEffort: "high",
                permissionMode: "acceptEdits",
            },
        });
        void h.controller.submit("hello");

        expect(h.deps.composer.clear).toHaveBeenCalled();
        expect(h.deps.composer.focus).toHaveBeenCalled();
        expect(h.deps.todo.clear).toHaveBeenCalled();
        expect(h.deps.api.clearLastSequence).toHaveBeenCalledWith(
            DRAFT_THREAD_ID,
        );
        // The draft buffer gets a user message followed by the assistant stub.
        expect(h.messages[DRAFT_THREAD_ID]).toHaveLength(2);
        expect(h.messages[DRAFT_THREAD_ID][0].role).toBe("user");
        expect(h.messages[DRAFT_THREAD_ID][1].role).toBe("assistant");
        // An optimistic thread is listed while the real id is pending.
        expect(h.setThreads).toHaveBeenCalled();
        expect(h.running[DRAFT_THREAD_ID]).toBe(true);

        const args = h.lastArgs();
        expect(args?.message).toBe("hello");
        expect(args?.sessionId).toBeNull();
        expect(args?.provider).toBe("anthropic");
        expect(args?.model).toBe("claude");
        expect(args?.agentKey).toBe("main");
        expect(args?.reasoningEffort).toBe("high");
        expect(args?.permissionMode).toBe("acceptEdits");
        expect(args?.resumeFromSequence).toBeNull();

        h.finish();
    });

    it("submits an existing session without an optimistic placeholder", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        void h.controller.submit("again");
        const args = h.lastArgs();
        expect(args?.sessionId).toBe("s1");
        expect(h.setThreads).not.toHaveBeenCalled();
        h.finish();
    });

    it("clears the running flag and the local stream after the turn settles", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        expect(h.controller.hasLocalStream(DRAFT_THREAD_ID)).toBe(true);
        h.finish();
        await done;
        expect(h.running[DRAFT_THREAD_ID]).toBe(false);
        expect(h.controller.hasLocalStream(DRAFT_THREAD_ID)).toBe(false);
    });

    it("writes a failure notice when the stream throws", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        const seedCalls = h.setThreadMessages.mock.calls.length;
        h.fail(new Error("boom"));
        await done;
        // One more setThreadMessages call than the submit seed: the notice.
        expect(h.setThreadMessages.mock.calls.length).toBeGreaterThan(seedCalls);
        expect(h.running[DRAFT_THREAD_ID]).toBe(false);
    });

    it("does not write a notice when the stream is aborted", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        h.fail(Object.assign(new Error("stop"), { name: "AbortError" }));
        await done;
        expect(h.running[DRAFT_THREAD_ID]).toBe(false);
        expect(textOf(h.messages[DRAFT_THREAD_ID])).not.toContain("[error]");
    });

    it("removes the empty placeholder when the stream is aborted", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        h.fail(Object.assign(new Error("stop"), { name: "AbortError" }));
        await done;
        // Only the user turn remains; no stranded "thinking" placeholder.
        expect(h.messages[DRAFT_THREAD_ID].map((m) => m.role)).toEqual([
            "user",
        ]);
    });

    it("keeps streamed text without a notice when aborted mid-answer", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        h.emit({ type: "text-delta", delta: "partial" });
        h.fail(Object.assign(new Error("stop"), { name: "AbortError" }));
        await done;
        expect(h.messages[DRAFT_THREAD_ID]).toHaveLength(2);
        expect(textOf(h.messages[DRAFT_THREAD_ID])).toBe("hipartial");
    });

    it("writes a failure notice when the stream ends silently with no events", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        // Silent EOF: streamChat resolves without any event or error frame.
        h.finish();
        await done;
        expect(h.messages[DRAFT_THREAD_ID]).toHaveLength(2);
        expect(textOf(h.messages[DRAFT_THREAD_ID])).toContain("[error]");
        expect(textOf(h.messages[DRAFT_THREAD_ID])).toContain(
            "connection was lost",
        );
        expect(h.running[DRAFT_THREAD_ID]).toBe(false);
    });

    it("does not append a notice when text streamed before a silent EOF", async () => {
        const h = makeHarness();
        const done = h.controller.submit("hi");
        h.emit({ type: "text-delta", delta: "answer" });
        h.finish();
        await done;
        expect(textOf(h.messages[DRAFT_THREAD_ID])).toBe("hianswer");
    });
});

describe("isEmptyAssistantPlaceholder", () => {
    const assistant = (content: ThreadMessageLike["content"]) =>
        fromThreadMessageLike({ role: "assistant", content }, "a1", {
            type: "complete",
            reason: "stop",
        });

    it("treats reasoning-only and empty content as empty", () => {
        expect(
            isEmptyAssistantPlaceholder(
                [assistant([{ type: "reasoning", text: "thinking" }])],
                "a1",
            ),
        ).toBe(true);
        expect(isEmptyAssistantPlaceholder([assistant([])], "a1")).toBe(true);
        expect(isEmptyAssistantPlaceholder([assistant("")], "a1")).toBe(true);
    });

    it("treats text and tool-call parts as content", () => {
        expect(
            isEmptyAssistantPlaceholder(
                [assistant([{ type: "text", text: "hi" }])],
                "a1",
            ),
        ).toBe(false);
        expect(
            isEmptyAssistantPlaceholder(
                [
                    assistant([
                        {
                            type: "tool-call",
                            toolCallId: "c1",
                            toolName: "shell",
                            args: {},
                            argsText: "{}",
                        },
                    ]),
                ],
                "a1",
            ),
        ).toBe(false);
    });

    it("returns false when the placeholder is absent", () => {
        expect(isEmptyAssistantPlaceholder([], "missing")).toBe(false);
    });
});

describe("stream-controller own-turn registry", () => {
    it("marks an own turn once and reports it consumed thereafter", async () => {
        const h = makeHarness();
        void h.controller.submit("hi");
        expect(h.controller.consumeOwnActive(DRAFT_THREAD_ID)).toBe(true);
        expect(h.controller.consumeOwnActive(DRAFT_THREAD_ID)).toBe(false);
        h.finish();
    });
});

describe("stream-controller resume", () => {
    it("skips when a local stream is already open on the thread", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        void h.controller.resume("s1", 3);
        expect(h.streamChat).toHaveBeenCalledTimes(1);
        void h.controller.resume("s1", 4);
        expect(h.streamChat).toHaveBeenCalledTimes(1);
        h.finish();
    });

    it("seeds an assistant stub and tails from the given sequence", async () => {
        const h = makeHarness({ currentThreadId: "s2", sessionId: "s2" });
        void h.controller.resume("s2", 7);
        expect(h.messages.s2).toHaveLength(1);
        expect(h.messages.s2[0].role).toBe("assistant");
        const args = h.lastArgs();
        expect(args?.sessionId).toBe("s2");
        expect(args?.resumeFromSequence).toBe(7);
        // A resumed tail keeps the turn's original snapshot, not a new mode.
        expect(args?.permissionMode).toBeNull();
        h.finish();
    });

    it("defaults a null cursor to sequence zero", async () => {
        const h = makeHarness({ currentThreadId: "s3", sessionId: "s3" });
        void h.controller.resume("s3", null);
        expect(h.lastArgs()?.resumeFromSequence).toBe(0);
        h.finish();
    });
});

describe("stream-controller cancel", () => {
    it("aborts, clears ask-user, cancels todos, and interrupts a real session", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        void h.controller.resume("s1", 0);
        expect(h.controller.hasLocalStream("s1")).toBe(true);

        await h.controller.cancel("s1");
        expect(h.askUser.clearActiveForSession).toHaveBeenCalledWith("s1");
        expect(h.askUser.setActive).toHaveBeenCalledWith(null);
        expect(h.deps.todo.markOpenCancelled).toHaveBeenCalled();
        expect(h.deps.api.interruptChat).toHaveBeenCalledWith("s1");
    });

    it("never interrupts the draft thread on the server", async () => {
        const h = makeHarness();
        await h.controller.cancel(DRAFT_THREAD_ID);
        expect(h.deps.api.interruptChat).not.toHaveBeenCalled();
    });

    it("reports a cancel whose interrupt never reached the server", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s1", 0);
        vi.mocked(h.deps.api.interruptChat).mockResolvedValueOnce(null);

        await h.controller.cancel("s1");
        h.fail(Object.assign(new Error("stop"), { name: "AbortError" }));
        await done;

        expect(textOf(h.messages.s1)).toContain("[error]");
    });

    it("stays quiet when the server answered with no live turn", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s1", 0);
        vi.mocked(h.deps.api.interruptChat).mockResolvedValueOnce(false);

        await h.controller.cancel("s1");
        h.fail(Object.assign(new Error("stop"), { name: "AbortError" }));
        await done;

        expect(textOf(h.messages.s1)).not.toContain("[error]");
    });
});

describe("stream-controller settled tool parts", () => {
    it("does not keep a result-less tool call running once the turn settles", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s1", 0);
        h.emit({
            type: "tool-input-available",
            toolCallId: "call-1",
            toolName: "shell",
            input: { command: "ls" },
        });
        h.finish();
        await done;

        // The backend announced the call and the turn ended without a result.
        const stored = h.messages.s1![0]!;
        const parts = typeof stored.content === "string" ? [] : stored.content;
        const part = parts.find((item) => item.type === "tool-call");
        expect(part?.type === "tool-call" && part.result).toBeUndefined();

        // assistant-ui derives a result-less tool part's status from the message
        // status, which is "running" only while the thread itself is running.
        const settled = fromThreadMessageLike(
            stored,
            "m-1",
            getAutoStatus(true, h.running.s1 === true, false, false, undefined),
        );
        const streaming = fromThreadMessageLike(
            stored,
            "m-1",
            getAutoStatus(true, true, false, false, undefined),
        );

        expect(h.running.s1).toBe(false);
        expect(
            toMessagePartStatus(streaming, 0, streaming.content[0]!).type,
        ).toBe("running");
        expect(
            toMessagePartStatus(settled, 0, settled.content[0]!).type,
        ).not.toBe("running");
    });
});

describe("stream-controller ask-user handoff", () => {
    it("surfaces the ask-user call and resumes by submitting the answer", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s1", 0);
        h.emit({ type: "data-nova-input-required" });
        h.emit({
            type: "tool-input-available",
            toolCallId: "call-1",
            toolName: "ask_user",
            input: { q: 1 },
        });
        h.finish();
        await done;

        expect(h.askUser.setActiveForSession).toHaveBeenCalledTimes(1);
        const [sessionId, call] = h.askUser.setActiveForSession.mock.calls[0];
        expect(sessionId).toBe("s1");
        // The resume answer goes back through submit as a fresh turn.
        const streamCalls = h.streamChat.mock.calls.length;
        (call as { resume: (text: unknown) => void }).resume("my answer");
        expect(h.streamChat.mock.calls.length).toBe(streamCalls + 1);
        expect(h.askUser.clearActiveForSession).toHaveBeenCalledWith("s1");
    });
});

describe("stream-controller queued drain", () => {
    beforeEach(() => {
        useQueueStore.getState().clearAll();
    });

    it("submits the next queued message for the current thread on finish", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.submit("first");
        useQueueStore.getState().enqueue("s1", { text: "second" });

        h.finish();
        await done;

        expect(h.streamChat).toHaveBeenCalledTimes(2);
        expect(h.lastArgs()?.message).toBe("second");
        expect(useQueueStore.getState().byThread.s1).toBeUndefined();
        h.finish();
    });

    it("does not drain a queue for a thread that is not current", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s2", 0);
        useQueueStore.getState().enqueue("s2", { text: "later" });

        h.finish();
        await done;

        expect(h.streamChat).toHaveBeenCalledTimes(1);
        expect(useQueueStore.getState().byThread.s2?.[0]?.text).toBe("later");
    });

    it("does not drain past a finish that requires input", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s1", 0);
        h.emit({ type: "data-nova-input-required" });
        h.emit({
            type: "tool-input-available",
            toolCallId: "call-1",
            toolName: "ask_user",
            input: { q: 1 },
        });
        useQueueStore.getState().enqueue("s1", { text: "later" });

        h.finish();
        await done;

        expect(h.streamChat).toHaveBeenCalledTimes(1);
        expect(useQueueStore.getState().byThread.s1?.[0]?.text).toBe("later");
        expect(h.askUser.setActiveForSession).toHaveBeenCalledTimes(1);
    });
});

describe("stream-controller parked tail", () => {
    it("tails a parked session once the draining stream cleans up", async () => {
        const h = makeHarness({ currentThreadId: "s1", sessionId: "s1" });
        const done = h.controller.resume("s1", 0);
        h.controller.parkTail("s1");
        expect(h.streamChat).toHaveBeenCalledTimes(1);
        h.finish();
        await done;
        // Cleanup consumed the parked request and opened a second tail.
        expect(h.streamChat).toHaveBeenCalledTimes(2);
    });
});
