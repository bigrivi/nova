import type { Dispatch, SetStateAction } from "react";
import { create } from "zustand";

import type { ThreadMessageLike } from "@assistant-ui/react";

import { toThreadMessages } from "../lib/history-messages";
import { listMessagesPage } from "../lib/nova-api";
import { DRAFT_THREAD_ID } from "../lib/nova-constants";
import { nextRunningMap } from "../lib/thread-running";
import type { NovaThreadSummary } from "../types/nova";

/** Messages fetched per history page, newest first page then older pages. */
export const HISTORY_PAGE_LIMIT = 50;

/**
 * Per-thread history paging state. `cursor` is the oldest loaded message id
 * (the `before` for the next older page) — never the stream-resume sequence
 * kept under the `nova:lastSeq:` localStorage key.
 */
export interface ThreadHistoryState {
    cursor: string | null;
    hasMore: boolean;
    loading: boolean;
}

type ThreadMessagesUpdater =
    | ThreadMessageLike[]
    | ((messages: ThreadMessageLike[]) => ThreadMessageLike[]);

/**
 * The core conversation state: the thread list, per-thread message buffers, the
 * current/draft selection, and the per-thread running map fed by the session
 * SSE.
 *
 * This lives in a store rather than a hook's `useState` for the same reason the
 * sidecar stores do: the shell owns the sidebar and the thread viewport, so the
 * most-shared state is also the state most components need, and prop-drilling it
 * from one hook forces a fat interface and wide re-renders. A store lets each
 * view subscribe to just the slice it reads, and lets the stream controller read
 * the latest state via `getState()` instead of a captured React closure.
 */
export interface ConversationState {
    threads: NovaThreadSummary[];
    messagesByThreadId: Record<string, ThreadMessageLike[]>;
    historyByThreadId: Record<string, ThreadHistoryState>;
    currentThreadId: string;
    draftProjectId: string | null;
    runningByThread: Record<string, boolean>;

    setThreads: Dispatch<SetStateAction<NovaThreadSummary[]>>;
    setMessagesByThreadId: Dispatch<
        SetStateAction<Record<string, ThreadMessageLike[]>>
    >;
    setThreadMessages: (
        threadId: string,
        updater: ThreadMessagesUpdater,
    ) => void;
    setThreadHistory: (
        threadId: string,
        patch: Partial<ThreadHistoryState>,
    ) => void;
    clearThreadHistory: (threadId: string) => void;
    /**
     * Fetch and prepend the page before the oldest loaded message.
     * Resolves true only when older messages were actually prepended.
     * A failed fetch (e.g. an unknown cursor) ends paging for the thread
     * and keeps whatever is already loaded.
     */
    loadOlderMessages: (threadId: string) => Promise<boolean>;
    setCurrentThreadId: (threadId: string) => void;
    setDraftProjectId: (projectId: string | null) => void;
    setRunningByThread: Dispatch<
        SetStateAction<Record<string, boolean>>
    >;
    setThreadRunning: (threadId: string, running: boolean) => void;
}

/** Resolve a React-style `SetStateAction` against the previous value. */
function applyAction<T>(action: SetStateAction<T>, previous: T): T {
    return typeof action === "function"
        ? (action as (prev: T) => T)(previous)
        : action;
}

export const useConversationStore = create<ConversationState>((set, get) => ({
    threads: [],
    messagesByThreadId: { [DRAFT_THREAD_ID]: [] },
    historyByThreadId: {},
    currentThreadId: DRAFT_THREAD_ID,
    draftProjectId: null,
    runningByThread: {},

    setThreads: (action) =>
        set((state) => ({ threads: applyAction(action, state.threads) })),
    setMessagesByThreadId: (action) =>
        set((state) => ({
            messagesByThreadId: applyAction(action, state.messagesByThreadId),
        })),
    setThreadMessages: (threadId, updater) =>
        set((state) => {
            const current = state.messagesByThreadId[threadId] || [];
            return {
                messagesByThreadId: {
                    ...state.messagesByThreadId,
                    [threadId]:
                        typeof updater === "function"
                            ? updater(current)
                            : updater,
                },
            };
        }),
    setThreadHistory: (threadId, patch) =>
        set((state) => {
            const existing = state.historyByThreadId[threadId];
            return {
                historyByThreadId: {
                    ...state.historyByThreadId,
                    [threadId]: {
                        // `!== undefined`, not `??`: a null cursor patch
                        // must clear the cursor, not resurrect the old one.
                        cursor:
                            patch.cursor !== undefined
                                ? patch.cursor
                                : (existing?.cursor ?? null),
                        hasMore:
                            patch.hasMore !== undefined
                                ? patch.hasMore
                                : (existing?.hasMore ?? false),
                        loading:
                            patch.loading !== undefined
                                ? patch.loading
                                : (existing?.loading ?? false),
                    },
                },
            };
        }),
    clearThreadHistory: (threadId) =>
        set((state) => {
            if (!(threadId in state.historyByThreadId)) {
                return state;
            }
            const next = { ...state.historyByThreadId };
            delete next[threadId];
            return { historyByThreadId: next };
        }),
    loadOlderMessages: async (threadId) => {
        const history = get().historyByThreadId[threadId];
        if (!history?.hasMore || history.loading || !history.cursor) {
            return false;
        }
        const cursor = history.cursor;
        // Ours until proven stale: entry identity is (threadId, cursor).
        const isOurs = () =>
            get().historyByThreadId[threadId]?.cursor === cursor;
        get().setThreadHistory(threadId, { loading: true });
        try {
            const page = await listMessagesPage(threadId, {
                limit: HISTORY_PAGE_LIMIT,
                before: cursor,
            });
            if (!isOurs()) {
                return false;
            }
            const older = toThreadMessages(page.items);
            let prepended = 0;
            get().setThreadMessages(threadId, (previous) => {
                const seen = new Set(
                    previous
                        .map((message) => message.id)
                        .filter((id) => id != null),
                );
                const fresh = older.filter((message) => {
                    if (message.id == null) {
                        return true;
                    }
                    if (seen.has(message.id)) {
                        return false;
                    }
                    seen.add(message.id);
                    return true;
                });
                prepended = fresh.length;
                return [...fresh, ...previous];
            });
            const previousCursor = page.cursor?.previous ?? null;
            get().setThreadHistory(threadId, {
                cursor: previousCursor,
                hasMore: previousCursor !== null,
                loading: false,
            });
            return prepended > 0;
        } catch {
            // Unknown cursor (400) or a failed fetch ends paging; loaded
            // messages stay. Only patch an entry that is still ours.
            if (isOurs()) {
                get().setThreadHistory(threadId, {
                    hasMore: false,
                    loading: false,
                });
            }
            return false;
        }
    },
    setCurrentThreadId: (threadId) => set({ currentThreadId: threadId }),
    setDraftProjectId: (projectId) => set({ draftProjectId: projectId }),
    setRunningByThread: (action) =>
        set((state) => ({
            runningByThread: applyAction(action, state.runningByThread),
        })),
    setThreadRunning: (threadId, running) =>
        set((state) => ({
            runningByThread: nextRunningMap(
                state.runningByThread,
                threadId,
                running,
            ),
        })),
}));

export const selectIsRunning = (state: ConversationState): boolean =>
    !!state.runningByThread[state.currentThreadId];

export const selectCurrentMessages = (
    state: ConversationState,
): ThreadMessageLike[] => state.messagesByThreadId[state.currentThreadId] || [];

export const selectActiveThreadListId = (
    state: ConversationState,
): string | undefined =>
    state.threads.some((thread) => thread.id === state.currentThreadId)
        ? state.currentThreadId
        : undefined;
