import { beforeEach, describe, expect, test } from "bun:test";
import { useChatStore, type TuiMessage } from "./chat-store.ts";

function messages(): TuiMessage[] {
    return useChatStore.getState().messages;
}

function pageMessage(id: string): TuiMessage {
    return {
        id,
        role: "user",
        status: "done",
        parts: [{ type: "text", text: id }],
    };
}

function assistantId(): string {
    const message = messages().find((item) => item.role === "assistant");
    if (!message) throw new Error("assistant message missing");
    return message.id;
}

beforeEach(() => {
    useChatStore.setState({
        messages: [],
        sessionId: null,
        isStreaming: false,
        provider: "",
        model: "",
        agentKey: "main",
        agentName: "Nova",
        queuedRuns: [],
        historyCursor: null,
        hasMoreHistory: false,
        loadingOlderHistory: false,
    });
});

describe("chat-store messages", () => {
    test("addUserMessage appends a completed user message", () => {
        useChatStore.getState().addUserMessage("hello");
        expect(messages()).toHaveLength(1);
        expect(messages()[0]?.role).toBe("user");
        expect(messages()[0]?.parts).toEqual([{ type: "text", text: "hello" }]);
        expect(messages()[0]?.status).toBe("done");
    });

    test("startAssistantMessage marks the stream and seeds a pending part", () => {
        const id = useChatStore.getState().startAssistantMessage();
        expect(useChatStore.getState().isStreaming).toBe(true);
        expect(messages()[0]?.status).toBe("streaming");
        expect(messages()[0]?.parts).toEqual([{ type: "pending" }]);
        expect(messages()[0]?.id).toBe(id);
    });

    test("completeStream finalises the message and drops pending parts", () => {
        useChatStore.getState().startAssistantMessage();
        useChatStore.getState().completeStream();
        expect(useChatStore.getState().isStreaming).toBe(false);
        expect(messages()[0]?.status).toBe("done");
        expect(messages()[0]?.parts).toEqual([]);
    });

    test("stopStream keeps the partial answer and marks it stopped", () => {
        useChatStore.getState().startAssistantMessage();
        useChatStore.getState().stopStream();
        expect(useChatStore.getState().isStreaming).toBe(false);
        expect(messages()[0]?.status).toBe("done");
        expect(messages()[0]?.stopped).toBe(true);
    });

    test("failStream carries the error", () => {
        useChatStore.getState().startAssistantMessage();
        useChatStore.getState().failStream("nope");
        expect(messages()[0]?.status).toBe("error");
        expect(messages()[0]?.error).toBe("nope");
    });

    test("a finished stream resolves a tool call it never answered", () => {
        // The backend can end a turn right after announcing a call (a refused
        // command used to send no result at all). Nothing arrives later to
        // clear the spinner, and isStreaming is false, so ESC cannot help.
        const id = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startToolCall(id, {
            toolCallId: "t1",
            toolName: "shell",
        });
        useChatStore.getState().completeStream();
        const part = messages()[0]?.parts[0];
        expect(part?.type === "tool-call" && part.status).toBe("error");
        expect(part?.type === "tool-call" && part.error).toBeTruthy();
    });

    test("a failed stream resolves its tool call too", () => {
        const id = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startToolCall(id, {
            toolCallId: "t1",
            toolName: "shell",
        });
        useChatStore.getState().failStream("connection lost");
        const part = messages()[0]?.parts[0];
        expect(part?.type === "tool-call" && part.status).toBe("error");
    });
});

describe("chat-store steer queue", () => {
    test("takeNextQueuedTurn skips steer items and leaves them queued", () => {
        const store = useChatStore.getState();
        store.enqueueQueuedTurn({ message: "steered", steer: true });
        store.enqueueQueuedTurn({ message: "queued" });
        const head = useChatStore.getState().takeNextQueuedTurn();
        expect(head?.message).toBe("queued");
        expect(
            useChatStore.getState().queuedRuns.map((turn) => turn.message),
        ).toEqual(["steered"]);
    });

    test("takeNextQueuedTurn returns undefined when only steer items remain", () => {
        useChatStore.getState().enqueueQueuedTurn({ message: "s", steer: true });
        expect(useChatStore.getState().takeNextQueuedTurn()).toBeUndefined();
        expect(useChatStore.getState().queuedRuns).toHaveLength(1);
    });

    test("dropSteerPending removes only the first N steer items", () => {
        const store = useChatStore.getState();
        store.enqueueQueuedTurn({ message: "s1", steer: true });
        store.enqueueQueuedTurn({ message: "q1" });
        store.enqueueQueuedTurn({ message: "s2", steer: true });
        store.enqueueQueuedTurn({ message: "s3", steer: true });
        useChatStore.getState().dropSteerPending(2);
        expect(
            useChatStore.getState().queuedRuns.map((turn) => turn.message),
        ).toEqual(["q1", "s3"]);
    });

    test("dropSteerPending leaves plain queued turns alone", () => {
        useChatStore.getState().enqueueQueuedTurn({ message: "q" });
        useChatStore.getState().dropSteerPending(1);
        expect(
            useChatStore.getState().queuedRuns.map((turn) => turn.message),
        ).toEqual(["q"]);
    });
});

describe("chat-store text and reasoning", () => {
    test("streaming deltas keep unrelated messages and parts as the same objects", () => {
        useChatStore.getState().addUserMessage("history");
        const first = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startTextPart(first);
        useChatStore.getState().appendTextDelta(first, "done");
        useChatStore.getState().completeStream();

        const second = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startTextPart(second);
        useChatStore.getState().startToolCall(second, {
            toolCallId: "t1",
            toolName: "read",
        });
        useChatStore.getState().startTextPart(second);
        useChatStore.getState().appendTextDelta(second, "a");

        const before = messages();
        const toolPartBefore = before[2]?.parts.find(
            (part) => part.type === "tool-call",
        );
        useChatStore.getState().appendTextDelta(second, "b");
        const after = messages();

        // Memoised message and tool components rely on untouched objects
        // staying identical while another part streams.
        expect(after[0]).toBe(before[0]);
        expect(after[1]).toBe(before[1]);
        expect(after[2]).not.toBe(before[2]);
        expect(
            after[2]?.parts.find((part) => part.type === "tool-call"),
        ).toBe(toolPartBefore);
    });

    test("text deltas append to one part", () => {
        const id = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startTextPart(id);
        useChatStore.getState().appendTextDelta(id, "hel");
        useChatStore.getState().appendTextDelta(id, "lo");
        expect(messages()[0]?.parts).toEqual([
            { type: "text", text: "hello" },
        ]);
    });

    test("reasoning start/append/end", () => {
        const id = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startReasoningPart(id);
        useChatStore.getState().appendReasoningDelta(id, "why");
        useChatStore.getState().endReasoningPart(id, 42);
        expect(messages()[0]?.parts).toEqual([
            {
                type: "reasoning",
                text: "why",
                elapsedMs: 42,
                completed: true,
            },
        ]);
    });
});

describe("chat-store tool calls", () => {
    function startTool(): string {
        const id = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startToolCall(id, {
            toolCallId: "t1",
            toolName: "read",
        });
        return id;
    }

    test("startToolCall drops pending and empty text parts", () => {
        const id = useChatStore.getState().startAssistantMessage();
        useChatStore.getState().startTextPart(id);
        useChatStore.getState().appendTextDelta(id, "  ");
        useChatStore.getState().startToolCall(id, {
            toolCallId: "t1",
            toolName: "read",
        });
        expect(messages()[0]?.parts).toEqual([
            {
                type: "tool-call",
                toolCallId: "t1",
                toolName: "read",
                argsText: "",
                args: null,
                outputText: "",
                status: "running",
            },
        ]);
    });

    test("setToolInput keeps objects and stringifies everything else", () => {
        startTool();
        useChatStore.getState().setToolInput(assistantId(), "t1", {
            filePath: "x",
        });
        const part = messages()[0]?.parts[0];
        expect(part?.type).toBe("tool-call");
        if (part?.type !== "tool-call") return;
        expect(part.args).toEqual({ filePath: "x" });
        expect(part.argsText).toContain('"filePath"');
    });

    test("setToolOutput marks the call done", () => {
        startTool();
        useChatStore.getState().setToolOutput(assistantId(), "t1", "ok");
        const part = messages()[0]?.parts[0];
        expect(part?.type === "tool-call" && part.status).toBe("done");
        expect(part?.type === "tool-call" && part.outputText).toBe("ok");
    });

    test("setToolStatus and failToolCall update the matching call only", () => {
        startTool();
        useChatStore.getState().setToolStatus(assistantId(), "t1", "blocked");
        let part = messages()[0]?.parts[0];
        expect(part?.type === "tool-call" && part.status).toBe("blocked");

        useChatStore.getState().failToolCall(assistantId(), "t1", "bad");
        part = messages()[0]?.parts[0];
        expect(part?.type === "tool-call" && part.status).toBe("error");
        expect(part?.type === "tool-call" && part.error).toBe("bad");
    });
});

describe("chat-store wake messages", () => {
    test("deduplicates by wakeFor", () => {
        useChatStore.getState().insertWakeMessage("done", "job1");
        useChatStore.getState().insertWakeMessage("done", "job1");
        expect(messages()).toHaveLength(1);
    });

    test("stores the server variant on a wake message", () => {
        useChatStore.getState().insertWakeMessage("done", "job1", "subagent");
        expect(messages()[0]?.variant).toBe("subagent");
    });

    test("inserts above a streaming assistant message", () => {
        useChatStore.getState().startAssistantMessage();
        useChatStore.getState().insertWakeMessage("done", "job1");
        expect(messages().map((message) => message.role)).toEqual([
            "user",
            "assistant",
        ]);
    });

    test("a steer splits the streaming assistant at the delivery point", () => {
        const store = useChatStore.getState();
        store.addUserMessage("first");
        const firstId = store.startAssistantMessage();
        store.startTextPart(firstId);
        store.appendTextDelta(firstId, "already streamed");

        const continuationId = store.insertWakeMessage(
            "steered",
            "job1",
            "steer",
        );

        expect(continuationId).toBeDefined();
        expect(continuationId ?? "").not.toBe(firstId);
        const roles = messages().map((message) => message.role);
        expect(roles).toEqual(["user", "assistant", "user", "assistant"]);
        // The finished segment keeps the pre-steer text; the steer message
        // sits between the segments, matching the persisted order.
        const finished = messages()[1]!;
        expect(finished.id).toBe(firstId);
        expect(finished.status).toBe("done");
        expect(messages()[2]?.variant).toBe("steer");
        const continuation = messages()[3]!;
        expect(continuation.id).toBe(continuationId ?? "");
        expect(continuation.status).toBe("streaming");
        // Frames after the split land in the continuation segment.
        store.appendTextDelta(continuationId!, " after");
        const last = messages()[3]!;
        expect(
            last.parts.some(
                (part) => part.type === "text" && part.text.includes("after"),
            ),
        ).toBe(true);
    });
});

describe("chat-store reset", () => {
    test("clears messages and session state", () => {
        useChatStore.getState().addUserMessage("hi");
        useChatStore.getState().setSessionId("s1");
        useChatStore.getState().reset();
        expect(messages()).toEqual([]);
        expect(useChatStore.getState().sessionId).toBeNull();
        expect(useChatStore.getState().isStreaming).toBe(false);
    });
});

describe("chat-store queued runs", () => {
    test("enqueue appends in order and takeNext returns FIFO", () => {
        const store = useChatStore.getState();
        const first = store.enqueueQueuedTurn({ message: "first" });
        const second = store.enqueueQueuedTurn({
            message: "second",
            displayText: "2nd",
        });
        expect(typeof first).toBe("string");
        expect(first).not.toBe(second);
        expect(
            useChatStore.getState().queuedRuns.map((turn) => turn.message),
        ).toEqual(["first", "second"]);
        const head = useChatStore.getState().takeNextQueuedTurn();
        expect(head?.id).toBe(first);
        expect(head?.message).toBe("first");
        const next = useChatStore.getState().takeNextQueuedTurn();
        expect(next?.id).toBe(second);
        expect(next?.displayText).toBe("2nd");
        expect(useChatStore.getState().takeNextQueuedTurn()).toBeUndefined();
        expect(useChatStore.getState().queuedRuns).toEqual([]);
    });

    test("removeQueuedTurn drops only that turn", () => {
        const store = useChatStore.getState();
        const first = store.enqueueQueuedTurn({ message: "a" });
        const second = store.enqueueQueuedTurn({ message: "b" });
        store.removeQueuedTurn(first);
        expect(
            useChatStore.getState().queuedRuns.map((turn) => turn.id),
        ).toEqual([second]);
    });

    test("loadHistory and clearMessages clear the queue", () => {
        useChatStore.getState().enqueueQueuedTurn({ message: "q" });
        useChatStore.getState().loadHistory("s1", []);
        expect(useChatStore.getState().queuedRuns).toEqual([]);
        useChatStore.getState().enqueueQueuedTurn({ message: "q" });
        useChatStore.getState().clearMessages();
        expect(useChatStore.getState().queuedRuns).toEqual([]);
    });
});

describe("chat-store history pagination", () => {
    test("loadHistory seeds cursor/hasMore from the history page", () => {
        useChatStore.getState().loadHistory("s1", [pageMessage("m2")], null, null, {
            cursor: "m2",
            hasMore: true,
        });
        const state = useChatStore.getState();
        expect(state.historyCursor).toBe("m2");
        expect(state.hasMoreHistory).toBe(true);
        expect(state.loadingOlderHistory).toBe(false);
    });

    test("loadHistory without history reads as fully loaded", () => {
        useChatStore.getState().loadHistory("s1", [pageMessage("m2")]);
        const state = useChatStore.getState();
        expect(state.historyCursor).toBeNull();
        expect(state.hasMoreHistory).toBe(false);
    });

    test("prependHistory puts the older page first and updates the cursor", () => {
        useChatStore.getState().loadHistory("s1", [pageMessage("m3")], null, null, {
            cursor: "m3",
            hasMore: true,
        });
        useChatStore.getState().setLoadingOlderHistory(true);
        useChatStore.getState().prependHistory(
            [pageMessage("m1"), pageMessage("m2")],
            { cursor: "m1", hasMore: true },
        );
        const state = useChatStore.getState();
        expect(state.messages.map((msg) => msg.id)).toEqual(["m1", "m2", "m3"]);
        expect(state.historyCursor).toBe("m1");
        expect(state.hasMoreHistory).toBe(true);
        expect(state.loadingOlderHistory).toBe(false);
    });

    test("prependHistory dedupes against loaded ids and within the page", () => {
        useChatStore.getState().loadHistory("s1", [pageMessage("m2")]);
        useChatStore.getState().prependHistory(
            [pageMessage("m1"), pageMessage("m2"), pageMessage("m1")],
            { cursor: null, hasMore: false },
        );
        const state = useChatStore.getState();
        expect(state.messages.map((msg) => msg.id)).toEqual(["m1", "m2"]);
        expect(state.historyCursor).toBeNull();
        expect(state.hasMoreHistory).toBe(false);
    });
});

describe("chat-store steer dequeue by id", () => {
    test("dropSteerByIds removes the delivered steers only", () => {
        const store = useChatStore.getState();
        store.enqueueQueuedTurn({ message: "s1", steer: true, steerId: "a" });
        store.enqueueQueuedTurn({ message: "q1" });
        store.enqueueQueuedTurn({ message: "s2", steer: true, steerId: "b" });
        useChatStore.getState().dropSteerByIds(["b", "missing"]);
        expect(
            useChatStore.getState().queuedRuns.map((turn) => turn.message),
        ).toEqual(["s1", "q1"]);
    });

    test("dropSteerByIds ignores plain queued turns", () => {
        useChatStore.getState().enqueueQueuedTurn({ message: "q", steerId: "a" });
        useChatStore.getState().dropSteerByIds(["a"]);
        expect(useChatStore.getState().queuedRuns).toHaveLength(1);
    });
});
