// @vitest-environment jsdom

import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
    clearLastSequence,
    deleteSession,
    fetchSessionContext,
    getLastSequence,
    getSessionPlan,
    getSessionRoute,
    getStreamStatus,
    listMessagesPage,
    listSessions,
    setSessionArchived,
} from "../../lib/nova-api";
import { DRAFT_THREAD_ID } from "../../lib/nova-constants";
import { useConversationStore } from "../../stores/conversation-store";
import type {
    NovaMessageRecord,
    NovaThreadSummary,
} from "../../types/nova";
import {
    resumeTailIfActive,
    useConversations,
    type ConversationDeps,
    type ResumeTailDeps,
} from "./useConversations";

const controller = vi.hoisted(() => ({
    submit: vi.fn(async () => {}),
    regenerate: vi.fn(async () => {}),
    cancel: vi.fn(async () => {}),
    abort: vi.fn(),
    resume: vi.fn(async () => {}),
    hasLocalStream: vi.fn(() => false),
}));

vi.mock("../../lib/nova-api", () => ({
    clearLastSequence: vi.fn(),
    deleteSession: vi.fn(),
    fetchSessionContext: vi.fn(),
    getLastSequence: vi.fn(),
    getSessionPlan: vi.fn(),
    getSessionRoute: vi.fn(),
    getStreamStatus: vi.fn(),
    listMessagesPage: vi.fn(),
    listSessions: vi.fn(),
    renameSession: vi.fn(),
    setSessionArchived: vi.fn(),
    setSessionPinned: vi.fn(),
}));

vi.mock("./useStreamController", () => ({
    useStreamController: () => controller,
}));

vi.mock("./useSessionEvents", () => ({
    useSessionEvents: () => {},
}));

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

function thread(overrides: Partial<NovaThreadSummary> = {}): NovaThreadSummary {
    return {
        id: "t1",
        title: "Thread 1",
        status: "regular",
        workspace_dir: null,
        pinned: false,
        updated_at: 0,
        project_id: null,
        agent_key: "main",
        ...overrides,
    };
}

function makeDeps(): ConversationDeps {
    return {
        models: [],
        selectedModelId: null,
        selectedAgentKey: "main",
        syncAgentForThread: vi.fn(),
    };
}

function messageIds(threadId: string): (string | undefined)[] {
    return (
        useConversationStore.getState().messagesByThreadId[threadId] ?? []
    ).map((m) => m.id);
}

beforeEach(() => {
    cleanup();
    vi.mocked(listMessagesPage).mockReset();
    vi.mocked(deleteSession).mockReset().mockResolvedValue(undefined);
    vi.mocked(fetchSessionContext).mockReset().mockResolvedValue(null);
    vi.mocked(getSessionPlan).mockReset().mockResolvedValue({
        goal: "",
        steps: [],
    });
    vi.mocked(getSessionRoute).mockReset().mockResolvedValue(null);
    vi.mocked(getStreamStatus)
        .mockReset()
        .mockResolvedValue({ status: "done", last_seq: 0 });
    vi.mocked(setSessionArchived).mockReset().mockResolvedValue(undefined);
    vi.mocked(listSessions).mockReset().mockResolvedValue([]);
    vi.mocked(getLastSequence).mockReset().mockReturnValue(null);
    vi.mocked(clearLastSequence).mockClear();
    controller.abort.mockClear();
    controller.resume.mockClear();
    controller.hasLocalStream.mockClear();
    useConversationStore.setState({
        threads: [thread()],
        messagesByThreadId: { [DRAFT_THREAD_ID]: [] },
        historyByThreadId: {},
        currentThreadId: DRAFT_THREAD_ID,
        draftProjectId: null,
        runningByThread: {},
    });
});

afterEach(() => {
    cleanup();
});

describe("useConversations history paging", () => {
    it("selectThread loads the newest page and stores cursor state", async () => {
        vi.mocked(listMessagesPage).mockResolvedValue({
            items: [record("m2"), record("m3")],
            cursor: { previous: "m2", next: null },
        });
        const { result } = renderHook(() => useConversations(makeDeps()));

        act(() => {
            result.current.selectThread("t1");
        });

        await waitFor(() => {
            expect(messageIds("t1")).toEqual(["m2", "m3"]);
        });
        expect(listMessagesPage).toHaveBeenCalledTimes(1);
        expect(listMessagesPage).toHaveBeenCalledWith("t1", { limit: 50 });
        expect(useConversationStore.getState().currentThreadId).toBe("t1");
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: "m2",
            hasMore: true,
            loading: false,
        });
    });

    it("loadOlderMessages prepends the previous page", async () => {
        useConversationStore.setState({
            currentThreadId: "t1",
            messagesByThreadId: {
                t1: [{ id: "m3", role: "user", content: "three" }],
            },
            historyByThreadId: {
                t1: { cursor: "m3", hasMore: true, loading: false },
            },
        });
        vi.mocked(listMessagesPage).mockResolvedValue({
            items: [record("m1"), record("m2")],
            cursor: { previous: null, next: null },
        });
        const { result } = renderHook(() => useConversations(makeDeps()));

        let prepended: boolean | undefined;
        await act(async () => {
            prepended = await result.current.loadOlderMessages("t1");
        });

        expect(prepended).toBe(true);
        expect(listMessagesPage).toHaveBeenCalledWith("t1", {
            limit: 50,
            before: "m3",
        });
        expect(messageIds("t1")).toEqual(["m1", "m2", "m3"]);
        expect(useConversationStore.getState().historyByThreadId.t1).toEqual({
            cursor: null,
            hasMore: false,
            loading: false,
        });
    });

    it("handleDeleteThread clears the thread's messages and history", async () => {
        useConversationStore.setState({
            currentThreadId: "t1",
            messagesByThreadId: {
                t1: [{ id: "m1", role: "user", content: "one" }],
            },
            historyByThreadId: {
                t1: { cursor: "m1", hasMore: true, loading: false },
            },
        });
        const { result } = renderHook(() => useConversations(makeDeps()));

        await act(async () => {
            await result.current.handleDeleteThread("t1");
        });

        expect(deleteSession).toHaveBeenCalledWith("t1", false);
        const state = useConversationStore.getState();
        expect(state.threads.map((t) => t.id)).not.toContain("t1");
        expect(state.messagesByThreadId.t1).toBeUndefined();
        expect(state.historyByThreadId.t1).toBeUndefined();
    });
});

describe("useConversations archive", () => {
    it("handleArchiveThread(true) calls the API and removes the thread", async () => {
        useConversationStore.setState({
            threads: [thread()],
            currentThreadId: "t1",
        });
        const { result } = renderHook(() => useConversations(makeDeps()));

        await act(async () => {
            await result.current.handleArchiveThread("t1", true);
        });

        expect(setSessionArchived).toHaveBeenCalledWith("t1", true);
        const state = useConversationStore.getState();
        expect(state.threads).toEqual([]);
        expect(state.currentThreadId).toBe(DRAFT_THREAD_ID);
    });

    it("handleArchiveThread(true) keeps the list when the API fails", async () => {
        const consoleError = vi
            .spyOn(console, "error")
            .mockImplementation(() => {});
        vi.mocked(setSessionArchived).mockRejectedValueOnce(new Error("nope"));
        const { result } = renderHook(() => useConversations(makeDeps()));

        await act(async () => {
            await result.current.handleArchiveThread("t1", true);
        });

        expect(useConversationStore.getState().threads.map((t) => t.id)).toEqual(
            ["t1"],
        );
        consoleError.mockRestore();
    });

    it("handleArchiveThread(false) reloads the active thread list", async () => {
        vi.mocked(listSessions).mockResolvedValueOnce([
            {
                id: "t2",
                title: "Restored",
                updated_at: 0,
                agent_key: "main",
                workspace_dir: null,
                pinned: false,
                archived: false,
                project_id: null,
            },
        ]);
        const { result } = renderHook(() => useConversations(makeDeps()));

        await act(async () => {
            await result.current.handleArchiveThread("t1", false);
        });

        expect(setSessionArchived).toHaveBeenCalledWith("t1", false);
        expect(listSessions).toHaveBeenCalledWith();
        expect(useConversationStore.getState().threads.map((t) => t.id)).toEqual(
            ["t2"],
        );
    });
});

function resumeDeps(
    overrides: Partial<ResumeTailDeps> = {},
): ResumeTailDeps {
    return {
        getStreamStatus: vi.fn(async () => ({ status: "done", last_seq: 0 })),
        getLastSequence: vi.fn(() => null),
        clearLastSequence: vi.fn(),
        resume: vi.fn(async () => {}),
        ...overrides,
    };
}

describe("resumeTailIfActive", () => {
    it.each(["done", "idle"])("%s clears the cursor without resuming", async (status) => {
        const deps = resumeDeps({
            getStreamStatus: vi.fn(async () => ({ status, last_seq: 9 })),
        });

        await resumeTailIfActive("t1", deps);

        expect(deps.clearLastSequence).toHaveBeenCalledWith("t1");
        expect(deps.resume).not.toHaveBeenCalled();
    });

    it("active resumes with the stored cursor", async () => {
        const deps = resumeDeps({
            getStreamStatus: vi.fn(async () => ({
                status: "active",
                last_seq: 10,
            })),
            getLastSequence: vi.fn(() => 4),
        });

        await resumeTailIfActive("t1", deps);

        expect(deps.resume).toHaveBeenCalledWith("t1", 4);
        expect(deps.clearLastSequence).not.toHaveBeenCalled();
    });

    it("detached with a stale cursor clears instead of resuming", async () => {
        const deps = resumeDeps({
            getStreamStatus: vi.fn(async () => ({
                status: "detached",
                last_seq: 2,
            })),
            getLastSequence: vi.fn(() => 7),
        });

        await resumeTailIfActive("t1", deps);

        expect(deps.clearLastSequence).toHaveBeenCalledWith("t1");
        expect(deps.resume).not.toHaveBeenCalled();
    });

    it("a local stream short-circuits before any status fetch", async () => {
        const deps = resumeDeps({ hasLocalStream: vi.fn(() => true) });

        await resumeTailIfActive("t1", deps);

        expect(deps.getStreamStatus).not.toHaveBeenCalled();
        expect(deps.resume).not.toHaveBeenCalled();
        expect(deps.clearLastSequence).not.toHaveBeenCalled();
    });

    it("no thread (empty or draft) is a no-op", async () => {
        const deps = resumeDeps();

        await resumeTailIfActive("", deps);
        await resumeTailIfActive(DRAFT_THREAD_ID, deps);

        expect(deps.getStreamStatus).not.toHaveBeenCalled();
    });

    it("a failed status fetch clears the cursor", async () => {
        const deps = resumeDeps({
            getStreamStatus: vi.fn(async () => {
                throw new Error("offline");
            }),
        });

        await resumeTailIfActive("t1", deps);

        expect(deps.clearLastSequence).toHaveBeenCalledWith("t1");
        expect(deps.resume).not.toHaveBeenCalled();
    });
});

describe("useConversations visibility recovery", () => {
    it("resuming visibility re-tails the open thread via its stored cursor", async () => {
        useConversationStore.setState({ currentThreadId: "t1" });
        vi.mocked(getStreamStatus).mockResolvedValue({
            status: "active",
            last_seq: 10,
        });
        vi.mocked(getLastSequence).mockReturnValue(5);
        Object.defineProperty(document, "visibilityState", {
            configurable: true,
            get: () => "visible",
        });
        renderHook(() => useConversations(makeDeps()));

        act(() => {
            document.dispatchEvent(new Event("visibilitychange"));
        });

        await waitFor(
            () => {
                expect(controller.resume).toHaveBeenCalledWith("t1", 5);
            },
            { timeout: 3000 },
        );
        expect(getStreamStatus).toHaveBeenCalledWith("t1");
    });
});
