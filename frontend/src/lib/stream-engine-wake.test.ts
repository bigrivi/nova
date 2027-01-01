import type { ThreadMessageLike } from "@assistant-ui/react";
import { describe, expect, it, vi } from "vitest";

import type { NovaStreamEvent } from "../types/nova";
import {
    handleStreamEvent,
    type StreamEngineDeps,
    type StreamHandlerEnv,
} from "./stream-engine";

const WAKE_TEXT = "[subagent:coder status=done]\ntask_id — background task id.";

function makeEnv(): StreamHandlerEnv {
    return {
        originThreadId: "t-1",
        prompt: "hello",
        draftProjectId: null,
        agentKey: "main",
        assistantMessageId: "a-1",
        state: { activeThreadId: "t-1" },
        flags: { requiresInput: false, pendingAskUser: null },
    };
}

/** Wire setThreadMessages to a real array so the updater actually runs. */
function makeDepsWithStore(initial: ThreadMessageLike[] = []) {
    let stored = initial;
    const setThreadMessages = vi.fn(
        (
            _threadId: string,
            updater:
                | ThreadMessageLike[]
                | ((messages: ThreadMessageLike[]) => ThreadMessageLike[]),
        ) => {
            stored =
                typeof updater === "function"
                    ? updater(stored)
                    : (updater as ThreadMessageLike[]);
        },
    );
    const deps = {
        abortControllersRef: { current: new Map() },
        seenSequencesRef: { current: new Map() },
        expectOwnActiveRef: { current: new Set<string>() },
        sessionIdRef: { current: "t-1" },
        currentThreadIdRef: { current: "t-1" },
        setThreadRunning: vi.fn(),
        setThreadMessages,
        setMessagesByThreadId: vi.fn(),
        setCurrentThreadId: vi.fn(),
        setThreads: vi.fn(),
        runTransition: (fn: () => void) => fn(),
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
    } satisfies StreamEngineDeps;
    return { deps, read: () => stored };
}

function wakeEvent(
    data: Record<string, unknown> = {},
    messageId = "msg_turn1",
): NovaStreamEvent {
    return {
        type: "data-nova-wake",
        data: { variant: "subagent", text: WAKE_TEXT, messageId, ...data },
    };
}

describe("data-nova-wake", () => {
    it("inserts the injected message with the variant the renderer keys on", () => {
        const { deps, read } = makeDepsWithStore();

        handleStreamEvent(wakeEvent(), makeEnv(), deps);

        expect(read()).toHaveLength(1);
        const [message] = read();
        expect(message.role).toBe("user");
        expect(message.content).toBe(WAKE_TEXT);
        expect(
            (message.metadata as { custom: { variant: string } }).custom
                .variant,
        ).toBe("subagent");
    });

    it("sits above the assistant reply, not below it", () => {
        // resumeThreadStream seeds the assistant message before it reads a
        // single frame, so a plain append drops the chip under the reply.
        const { deps, read } = makeDepsWithStore([
            {
                id: "u-1",
                role: "user",
                content: "delegate this",
                createdAt: new Date(0),
            },
            {
                id: "a-1",
                role: "assistant",
                content: [],
                createdAt: new Date(0),
            },
        ]);

        handleStreamEvent(wakeEvent(), makeEnv(), deps);

        expect(read().map((m) => m.role)).toEqual([
            "user",
            "user",
            "assistant",
        ]);
        expect(read()[1].content).toBe(WAKE_TEXT);
        expect(read()[2].id).toBe("a-1");
    });

    it("appends when the turn has no assistant message yet", () => {
        const { deps, read } = makeDepsWithStore([
            {
                id: "u-1",
                role: "user",
                content: "delegate this",
                createdAt: new Date(0),
            },
        ]);

        handleStreamEvent(wakeEvent(), makeEnv(), deps);

        expect(read().map((m) => m.role)).toEqual(["user", "user"]);
    });

    it("does not add a second chip when a replay redelivers the same frame", () => {
        // A resume from cursor 0 replays the frame; the turn it belongs to is
        // already inserted.
        const { deps, read } = makeDepsWithStore([
            {
                id: "already",
                role: "user",
                content: WAKE_TEXT,
                createdAt: new Date(0),
                metadata: {
                    custom: { variant: "subagent", wakeFor: "msg_turn1" },
                },
            },
        ]);

        handleStreamEvent(wakeEvent(), makeEnv(), deps);

        expect(read()).toHaveLength(1);
    });

    it("renders two identical reports from two separate runs", () => {
        // Two sub-agent runs that fail the same way produce byte-identical
        // text. Keyed on content, the second was silently dropped.
        const { deps, read } = makeDepsWithStore();

        handleStreamEvent(wakeEvent({}, "msg_turn1"), makeEnv(), deps);
        handleStreamEvent(wakeEvent({}, "msg_turn2"), makeEnv(), deps);

        expect(read()).toHaveLength(2);
        expect(read().every((m) => m.content === WAKE_TEXT)).toBe(true);
    });

    it("ignores a frame with no text", () => {
        const { deps, read } = makeDepsWithStore();

        handleStreamEvent(wakeEvent({ text: "" }), makeEnv(), deps);

        expect(read()).toHaveLength(0);
    });

    it("ignores a frame with no variant", () => {
        const { deps, read } = makeDepsWithStore();

        handleStreamEvent(wakeEvent({ variant: undefined }), makeEnv(), deps);

        expect(read()).toHaveLength(0);
    });

    it("ignores a frame with no message id", () => {
        // Half-identified is worse than none: without the per-turn id there is
        // no way to tell a replay from a genuine repeat.
        const { deps, read } = makeDepsWithStore();

        handleStreamEvent(wakeEvent({ messageId: undefined }), makeEnv(), deps);

        expect(read()).toHaveLength(0);
    });

    it("consumes the frame without touching the assistant message", () => {
        const { deps } = makeDepsWithStore();

        handleStreamEvent(wakeEvent(), makeEnv(), deps);

        // setThreadMessages ran once, for the insertion. A patch frame would
        // also route through it, so assert the updater added rather than patched.
        expect(deps.setThreadMessages).toHaveBeenCalledTimes(1);
    });
});

describe("data-nova-steer", () => {
    const initial: ThreadMessageLike[] = [
        {
            id: "u-1",
            role: "user",
            content: "first",
            createdAt: new Date(0),
        },
        {
            id: "a-1",
            role: "assistant",
            content: [],
            createdAt: new Date(0),
        },
    ];

    function steerEvent(data: Record<string, unknown> = {}): NovaStreamEvent {
        return {
            type: "data-nova-steer",
            data: {
                messageId: "m-1",
                messageIds: ["m-1", "m-2"],
                messages: [
                    {
                        id: "m-1",
                        content: "expanded one",
                        display_text: "typed one",
                    },
                    { id: "m-2", content: "expanded two" },
                ],
                count: 2,
                ids: [],
                text: "expanded one expanded two",
                displayText: "typed one",
                ...data,
            },
        };
    }

    it("splits the streaming assistant at the steer and drops pending by count when ids are empty", () => {
        const { deps, read } = makeDepsWithStore(initial);
        const env = makeEnv();

        handleStreamEvent(steerEvent(), env, deps);

        // Pre-steer assistant keeps its place; the steers follow it and a
        // fresh placeholder takes over as the streaming message.
        expect(read().slice(0, 4).map((m) => m.id)).toEqual([
            "u-1",
            "a-1",
            "m-1",
            "m-2",
        ]);
        expect(read()).toHaveLength(5);
        expect(read()[4].id).not.toBe("a-1");
        expect(env.assistantMessageId).toBe(read()[4].id);
        expect(read().map((m) => m.role)).toEqual([
            "user",
            "assistant",
            "user",
            "user",
            "assistant",
        ]);
        expect(read()[4].content).toBe("");
        expect(read()[2].content).toBe("typed one");
        expect(read()[3].content).toBe("expanded two");
        expect(
            (
                read()[2].metadata as {
                    custom: { variant: string; wakeFor: string };
                }
            ).custom,
        ).toEqual({ variant: "steer", wakeFor: "m-1" });
        expect(
            (
                read()[3].metadata as {
                    custom: { variant: string; wakeFor: string };
                }
            ).custom,
        ).toEqual({ variant: "steer", wakeFor: "m-2" });
        expect(deps.queue.dropSteerPending).toHaveBeenCalledWith("t-1", 2);
        expect(deps.queue.dropSteerByIds).not.toHaveBeenCalled();
    });

    it("drops pending steers by id when the frame carries ids", () => {
        const { deps } = makeDepsWithStore(initial);

        handleStreamEvent(
            steerEvent({ ids: ["srv-1", "srv-2"], count: 2 }),
            makeEnv(),
            deps,
        );

        expect(deps.queue.dropSteerByIds).toHaveBeenCalledWith("t-1", [
            "srv-1",
            "srv-2",
        ]);
        expect(deps.queue.dropSteerPending).not.toHaveBeenCalled();
    });

    it("does not insert a steer message twice on replay, and does not split again", () => {
        const { deps, read } = makeDepsWithStore(initial);
        const env = makeEnv();

        handleStreamEvent(steerEvent(), env, deps);
        const placeholderId = env.assistantMessageId;
        handleStreamEvent(steerEvent(), env, deps);

        expect(read()).toHaveLength(5);
        expect(read().slice(0, 4).map((m) => m.id)).toEqual([
            "u-1",
            "a-1",
            "m-1",
            "m-2",
        ]);
        expect(read()[4].id).toBe(placeholderId);
        expect(env.assistantMessageId).toBe(placeholderId);
        // The replay still reconciles the local queue, as the first delivery did.
        expect(deps.queue.dropSteerPending).toHaveBeenCalledWith("t-1", 2);
    });

    it("lands post-steer text deltas in the new assistant, not the pre-steer one", () => {
        const seeded: ThreadMessageLike[] = [
            initial[0]!,
            {
                id: "a-1",
                role: "assistant",
                content: [{ type: "text", text: "pre-steer " }],
                createdAt: new Date(0),
            },
        ];
        const { deps, read } = makeDepsWithStore(seeded);
        const env = makeEnv();

        handleStreamEvent(steerEvent(), env, deps);
        handleStreamEvent(
            { type: "text-delta", delta: "post-steer" },
            env,
            deps,
        );

        expect(read().map((m) => m.role)).toEqual([
            "user",
            "assistant",
            "user",
            "user",
            "assistant",
        ]);
        const textOf = (message: ThreadMessageLike) =>
            typeof message.content === "string"
                ? message.content
                : message.content
                      .filter((part) => part.type === "text")
                      .map((part) => (part.type === "text" ? part.text : ""))
                      .join("");
        expect(textOf(read()[1])).toBe("pre-steer ");
        expect(textOf(read()[4])).toBe("post-steer");
    });

    it("appends without splitting when there is no streaming assistant", () => {
        const { deps, read } = makeDepsWithStore([initial[0]!]);
        const env = makeEnv();
        env.assistantMessageId = "";

        handleStreamEvent(steerEvent(), env, deps);

        expect(read().map((m) => m.id)).toEqual(["u-1", "m-1", "m-2"]);
        expect(env.assistantMessageId).toBe("");
    });

    it("appends without splitting when the streaming assistant is not in the thread", () => {
        const { deps, read } = makeDepsWithStore(initial);
        const env = makeEnv();
        env.assistantMessageId = "ghost";

        handleStreamEvent(steerEvent(), env, deps);

        expect(read().map((m) => m.id)).toEqual(["u-1", "a-1", "m-1", "m-2"]);
        expect(env.assistantMessageId).toBe("ghost");
    });

    it("routes a late tool output for a pre-steer call to the assistant that owns it", () => {
        const seeded: ThreadMessageLike[] = [
            initial[0]!,
            {
                id: "a-1",
                role: "assistant",
                content: [
                    { type: "text", text: "checking" },
                    {
                        type: "tool-call",
                        toolCallId: "call-1",
                        toolName: "read_file",
                        args: { path: "a.ts" },
                        argsText: JSON.stringify({ path: "a.ts" }),
                    },
                ],
                createdAt: new Date(0),
            },
        ];
        const { deps, read } = makeDepsWithStore(seeded);
        const env = makeEnv();

        handleStreamEvent(steerEvent(), env, deps);
        handleStreamEvent(
            {
                type: "tool-output-available",
                toolCallId: "call-1",
                output: { content: "ok" },
            },
            env,
            deps,
        );

        const toolPartOf = (message: ThreadMessageLike) =>
            typeof message.content === "string"
                ? undefined
                : message.content.find(
                      (part) =>
                          part.type === "tool-call" &&
                          part.toolCallId === "call-1",
                  );
        const owned = toolPartOf(read()[1]);
        expect(owned?.type === "tool-call" && owned.result).toEqual({
            content: "ok",
        });
        // No duplicate part was upserted into the post-steer placeholder.
        expect(toolPartOf(read()[4])).toBeUndefined();
        expect(read()[4].content).toBe("");
    });

    it("drops steers on a steer-variant wake frame", () => {
        const { deps } = makeDepsWithStore(initial);

        handleStreamEvent(
            wakeEvent({ variant: "steer", ids: ["srv-9"], count: 1 }),
            makeEnv(),
            deps,
        );

        expect(deps.queue.dropSteerByIds).toHaveBeenCalledWith("t-1", ["srv-9"]);
        expect(deps.queue.dropSteerPending).not.toHaveBeenCalled();
    });

    it("does not touch the local queue for a non-steer wake frame", () => {
        const { deps, read } = makeDepsWithStore(initial);

        handleStreamEvent(
            wakeEvent({ ids: ["srv-9"], count: 1 }),
            makeEnv(),
            deps,
        );

        expect(read()).toHaveLength(3);
        expect(deps.queue.dropSteerByIds).not.toHaveBeenCalled();
        expect(deps.queue.dropSteerPending).not.toHaveBeenCalled();
    });
});
