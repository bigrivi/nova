import type { ThreadMessageLike } from "@assistant-ui/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { listMessagesPage } from "../lib/nova-api";
import { DRAFT_THREAD_ID } from "../lib/nova-constants";
import type { NovaMessageRecord, NovaThreadSummary } from "../types/nova";
import {
    selectActiveThreadListId,
    selectCurrentMessages,
    selectIsRunning,
    useConversationStore,
    type ConversationState,
} from "./conversation-store";

vi.mock("../lib/nova-api", () => ({
    listMessagesPage: vi.fn(),
}));

const listMessagesPageMock = vi.mocked(listMessagesPage);

function thread(id: string): NovaThreadSummary {
    return {
        id,
        title: id,
        status: "regular",
        workspace_dir: null,
        pinned: false,
        updated_at: 0,
        project_id: null,
        agent_key: "main",
    };
}

function message(text: string): ThreadMessageLike {
    return { role: "user", content: text };
}

beforeEach(() => {
    listMessagesPageMock.mockReset();
    useConversationStore.setState({
        threads: [],
        messagesByThreadId: { [DRAFT_THREAD_ID]: [] },
        historyByThreadId: {},
        currentThreadId: DRAFT_THREAD_ID,
        draftProjectId: null,
        runningByThread: {},
    });
});

describe("conversation-store actions", () => {
    it("starts with an empty draft thread selected", () => {
        const state = useConversationStore.getState();
        expect(state.currentThreadId).toBe(DRAFT_THREAD_ID);
        expect(state.messagesByThreadId).toEqual({ [DRAFT_THREAD_ID]: [] });
        expect(state.threads).toEqual([]);
        expect(state.runningByThread).toEqual({});
    });

    it("setThreads accepts a value and an updater", () => {
        useConversationStore.getState().setThreads([thread("a")]);
        expect(useConversationStore.getState().threads).toEqual([thread("a")]);

        useConversationStore
            .getState()
            .setThreads((previous) => [...previous, thread("b")]);
        expect(
            useConversationStore.getState().threads.map((t) => t.id),
        ).toEqual(["a", "b"]);
    });

    it("setThreadMessages creates a buffer for a new thread", () => {
        useConversationStore.getState().setThreadMessages("t1", [message("hi")]);
        expect(useConversationStore.getState().messagesByThreadId.t1).toEqual([
            message("hi"),
        ]);
    });

    it("setThreadMessages applies a function updater against the current buffer", () => {
        useConversationStore.getState().setThreadMessages("t1", [message("a")]);
        useConversationStore
            .getState()
            .setThreadMessages("t1", (previous) => [
                ...previous,
                message("b"),
            ]);
        expect(
            (useConversationStore.getState().messagesByThreadId.t1 ?? []).map(
                (m) => m.content,
            ),
        ).toEqual(["a", "b"]);
    });

    it("setThreadMessages leaves other threads untouched", () => {
        useConversationStore.getState().setThreadMessages("t1", [message("a")]);
        useConversationStore.getState().setThreadMessages("t2", [message("b")]);
        const { messagesByThreadId } = useConversationStore.getState();
        expect(messagesByThreadId.t1).toEqual([message("a")]);
        expect(messagesByThreadId.t2).toEqual([message("b")]);
        expect(messagesByThreadId[DRAFT_THREAD_ID]).toEqual([]);
    });

    it("setMessagesByThreadId accepts a value and an updater", () => {
        useConversationStore
            .getState()
            .setMessagesByThreadId({ x: [message("a")] });
        expect(useConversationStore.getState().messagesByThreadId).toEqual({
            x: [message("a")],
        });
        useConversationStore
            .getState()
            .setMessagesByThreadId((previous) => ({ ...previous, y: [] }));
        expect(
            Object.keys(useConversationStore.getState().messagesByThreadId),
        ).toEqual(["x", "y"]);
    });

    it("setCurrentThreadId and setDraftProjectId update selection", () => {
        useConversationStore.getState().setCurrentThreadId("t9");
        useConversationStore.getState().setDraftProjectId("p1");
        expect(useConversationStore.getState().currentThreadId).toBe("t9");
        expect(useConversationStore.getState().draftProjectId).toBe("p1");
    });

    it("setRunningByThread accepts a value and an updater", () => {
        useConversationStore.getState().setRunningByThread({ a: true });
        expect(useConversationStore.getState().runningByThread).toEqual({
            a: true,
        });
        useConversationStore
            .getState()
            .setRunningByThread((previous) => ({ ...previous, b: true }));
        expect(useConversationStore.getState().runningByThread).toEqual({
            a: true,
            b: true,
        });
    });

    it("setThreadRunning turns a thread on and removes it when off", () => {
        useConversationStore.getState().setThreadRunning("t1", true);
        expect(useConversationStore.getState().runningByThread).toEqual({
            t1: true,
        });
        useConversationStore.getState().setThreadRunning("t1", false);
        expect(useConversationStore.getState().runningByThread).toEqual({});
    });
});

function record(id: string): NovaMessageRecord {
    return {
        id,
        session_id: "t1",
        role: "user",
        content: `text-${id}`,
        tool_call_id: null,
        tool_calls: [],
        time_created: 1000,
    };
}

function seedLoadedThread() {
    const state = useConversationStore.getState();
    state.setThreadMessages("t1", [
        { id: "m3", role: "user", content: "three" },
    ]);
    state.setThreadHistory("t1", {
        cursor: "m3",
        hasMore: true,
        loading: false,
    });
}

function messageIds(threadId: string): (string | undefined)[] {
    return (useConversationStore.getState().messagesByThreadId[threadId] ?? []).map(
        (m) => m.id,
    );
}

describe("conversation-store history paging", () => {
    it("setThreadHistory merges patches over defaults and clear removes", () => {
        const state = useConversationStore.getState();
        state.setThreadHistory("t1", { cursor: "m3" });
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: "m3",
            hasMore: false,
            loading: false,
        });

        state.setThreadHistory("t1", { hasMore: true });
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: "m3",
            hasMore: true,
            loading: false,
        });

        state.clearThreadHistory("t1");
        expect(useConversationStore.getState().historyByThreadId.t1).toBeUndefined();
    });

    it("loadOlderMessages prepends the older page and updates the cursor", async () => {
        seedLoadedThread();
        listMessagesPageMock.mockResolvedValue({
            items: [record("m1"), record("m2")],
            cursor: { previous: "m1", next: null },
        });

        await expect(
            useConversationStore.getState().loadOlderMessages("t1"),
        ).resolves.toBe(true);

        expect(listMessagesPageMock).toHaveBeenCalledWith("t1", {
            limit: 50,
            before: "m3",
        });
        expect(messageIds("t1")).toEqual(["m1", "m2", "m3"]);
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: "m1",
            hasMore: true,
            loading: false,
        });
    });

    it("loadOlderMessages dedupes overlap and ends paging at a null cursor", async () => {
        seedLoadedThread();
        listMessagesPageMock.mockResolvedValue({
            items: [record("m2"), record("m3")],
            cursor: { previous: null, next: null },
        });

        await expect(
            useConversationStore.getState().loadOlderMessages("t1"),
        ).resolves.toBe(true);

        expect(messageIds("t1")).toEqual(["m2", "m3"]);
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: null,
            hasMore: false,
            loading: false,
        });

        // No more pages: a further call is a no-op without fetching.
        await expect(
            useConversationStore.getState().loadOlderMessages("t1"),
        ).resolves.toBe(false);
        expect(listMessagesPageMock).toHaveBeenCalledTimes(1);
    });

    it("loadOlderMessages guards concurrent calls", async () => {
        seedLoadedThread();
        let resolvePage!: (page: {
            items: NovaMessageRecord[];
            cursor: { previous: string | null; next: null };
        }) => void;
        listMessagesPageMock.mockImplementation(
            () =>
                new Promise((resolve) => {
                    resolvePage = resolve;
                }),
        );

        const first = useConversationStore.getState().loadOlderMessages("t1");
        await expect(
            useConversationStore.getState().loadOlderMessages("t1"),
        ).resolves.toBe(false);
        expect(listMessagesPageMock).toHaveBeenCalledTimes(1);
        expect(useConversationStore.getState().historyByThreadId.t1?.loading).toBe(
            true,
        );

        resolvePage({ items: [record("m1")], cursor: { previous: null, next: null } });
        await expect(first).resolves.toBe(true);
        expect(messageIds("t1")).toEqual(["m1", "m3"]);
        expect(useConversationStore.getState().historyByThreadId.t1?.loading).toBe(
            false,
        );
    });

    it("loadOlderMessages does not fetch without history or hasMore", async () => {
        await expect(
            useConversationStore.getState().loadOlderMessages("missing"),
        ).resolves.toBe(false);

        useConversationStore.getState().setThreadHistory("t1", {
            cursor: "m3",
            hasMore: false,
            loading: false,
        });
        await expect(
            useConversationStore.getState().loadOlderMessages("t1"),
        ).resolves.toBe(false);
        expect(listMessagesPageMock).not.toHaveBeenCalled();
    });

    it("loadOlderMessages ends paging on failure and keeps loaded messages", async () => {
        seedLoadedThread();
        listMessagesPageMock.mockRejectedValue(new Error("400 unknown cursor"));

        await expect(
            useConversationStore.getState().loadOlderMessages("t1"),
        ).resolves.toBe(false);

        expect(messageIds("t1")).toEqual(["m3"]);
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: "m3",
            hasMore: false,
            loading: false,
        });
    });
});

describe("conversation-store selectors", () => {
    const base: ConversationState = useConversationStore.getState();

    it("selectIsRunning reflects the current thread's flag only", () => {
        expect(
            selectIsRunning({
                ...base,
                currentThreadId: "t1",
                runningByThread: { t1: true },
            }),
        ).toBe(true);
        expect(
            selectIsRunning({
                ...base,
                currentThreadId: "t1",
                runningByThread: { t2: true },
            }),
        ).toBe(false);
    });

    it("selectCurrentMessages falls back to an empty list", () => {
        expect(
            selectCurrentMessages({
                ...base,
                currentThreadId: "missing",
                messagesByThreadId: {},
            }),
        ).toEqual([]);
        expect(
            selectCurrentMessages({
                ...base,
                currentThreadId: "t1",
                messagesByThreadId: { t1: [message("hi")] },
            }),
        ).toEqual([message("hi")]);
    });

    it("selectActiveThreadListId is defined only for a listed thread", () => {
        expect(
            selectActiveThreadListId({
                ...base,
                currentThreadId: "t1",
                threads: [thread("t1")],
            }),
        ).toBe("t1");
        expect(
            selectActiveThreadListId({
                ...base,
                currentThreadId: DRAFT_THREAD_ID,
                threads: [thread("t1")],
            }),
        ).toBeUndefined();
    });
});
