import type { ThreadMessageLike } from "@assistant-ui/react";
import { startTransition, useCallback, useEffect, useRef } from "react";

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
    renameSession,
    setSessionArchived,
    setSessionPinned,
    type StreamStatus,
} from "../../lib/nova-api";
import { DRAFT_THREAD_ID } from "../../lib/nova-constants";
import { toThreadMessages } from "../../lib/history-messages";
import { toThreadSummary } from "../../lib/thread-summary";
import type { StreamRoute } from "../../lib/stream-controller";
import { useApprovalStore } from "../../stores/approval-store";
import { useAskUserStore } from "../../stores/ask-user-store";
import { useBackgroundTaskStore } from "../../stores/background-task-store";
import { useComposerStore } from "../../stores/composer-store";
import { useContextUsageStore } from "../../stores/context-usage-store";
import {
    HISTORY_PAGE_LIMIT,
    useConversationStore,
} from "../../stores/conversation-store";
import { usePermissionStore } from "../../stores/permission-store";
import { usePlanStore } from "../../stores/plan-store";
import { useQueueStore } from "../../stores/queue-store";
import { useTodoStore } from "../../stores/todo-store";
import { lastTodoWriteArgs } from "../../lib/todo-history";
import type {
    NovaAttachmentData,
    NovaSessionRoute,
    NovaModelRecord,
    NovaThreadSummary,
} from "../../types/nova";
import { useSessionEvents } from "./useSessionEvents";
import { useStreamController } from "./useStreamController";

export interface ConversationDeps {
    models: NovaModelRecord[];
    selectedModelId: string | null;
    selectedAgentKey: string;
    syncAgentForThread: (agentKey: string | null | undefined) => void;
    /** The level that applies right now, already filtered by the model. */
    getReasoningEffort?: () => string | null;
    /** Apply a reopened session's recorded route back onto the composer. */
    applySessionRoute?: (route: NovaSessionRoute) => void;
}

export interface Conversations {
    threads: NovaThreadSummary[];
    setThreads: React.Dispatch<React.SetStateAction<NovaThreadSummary[]>>;
    currentThreadId: string;
    composerRef: React.RefObject<HTMLTextAreaElement | null>;
    submitPrompt: (
        prompt: string,
        attachments?: NovaAttachmentData[],
        titlePrompt?: string,
    ) => Promise<void>;
    regenerate: () => Promise<void>;
    handleCancel: (threadId?: string) => Promise<void>;
    setThreadMessages: (
        threadId: string,
        updater:
            | ThreadMessageLike[]
            | ((messages: ThreadMessageLike[]) => ThreadMessageLike[]),
    ) => void;
    /** Prepend the next older history page; false when nothing was loaded. */
    loadOlderMessages: (threadId: string) => Promise<boolean>;
    /** Reload a session transcript from the server (after a rewind). */
    reloadThread: (threadId?: string) => Promise<void>;
    switchToDraftThread: (projectId?: string | null) => void;
    handleNewThreadInProject: (projectId: string) => void;
    draftProjectId: string | null;
    clearDraftProject: () => void;
    isDraftThread: boolean;
    selectThread: (threadId: string) => void;
    handlePinThread: (threadId: string, pinned: boolean) => Promise<void>;
    handleArchiveThread: (
        threadId: string,
        archived: boolean,
    ) => Promise<void>;
    handleRenameThread: (threadId: string, newTitle: string) => Promise<void>;
    handleDeleteThread: (
        threadId: string,
        nextThreadId?: string | null,
        deleteMemories?: boolean,
    ) => Promise<void>;
}

/** Dependencies for {@link resumeTailIfActive}, injected for pure testing. */
export interface ResumeTailDeps {
    getStreamStatus: (threadId: string) => Promise<StreamStatus>;
    getLastSequence: (threadId: string) => number | null;
    clearLastSequence: (threadId: string) => void;
    resume: (threadId: string, cursor: number | null) => Promise<void>;
    /** When provided, skip the resume while this client already tails. */
    hasLocalStream?: (threadId: string) => boolean;
}

/**
 * Resume the tail of a server-side turn for `threadId`, or clear its cursor
 * when the turn is over. Shared by `loadThread` and the visibility-return
 * recovery so both take the same branch on the same status answer.
 *
 * A fetch failure clears the cursor: history alone is the full story then.
 */
export async function resumeTailIfActive(
    threadId: string,
    deps: ResumeTailDeps,
): Promise<void> {
    if (!threadId || threadId === DRAFT_THREAD_ID) {
        return;
    }
    if (deps.hasLocalStream?.(threadId)) {
        return;
    }
    try {
        const status = await deps.getStreamStatus(threadId);
        if (status.status === "done" || status.status === "idle") {
            deps.clearLastSequence(threadId);
        } else if (
            status.status === "active" ||
            status.status === "detached"
        ) {
            const storedCursor = deps.getLastSequence(threadId);
            if (
                storedCursor !== null &&
                typeof status.last_seq === "number" &&
                status.last_seq < storedCursor
            ) {
                // Stale cursor (server restarted): replaying from it would
                // miss the gap, so drop it and let the next open re-read.
                deps.clearLastSequence(threadId);
            } else {
                void deps.resume(threadId, storedCursor);
            }
        }
    } catch {
        deps.clearLastSequence(threadId);
    }
}

/**
 * Compose the conversation core from its parts: the `conversation-store` owns
 * the thread list, message buffers, and running map; the `stream-controller`
 * owns the streaming lifecycle; `useSessionEvents` owns the SSE subscription.
 * This hook wires them to the live model/agent selection and keeps the
 * thread-list CRUD that coordinates several of those pieces at once.
 */
export function useConversations(deps: ConversationDeps): Conversations {
    const threads = useConversationStore((state) => state.threads);
    const currentThreadId = useConversationStore(
        (state) => state.currentThreadId,
    );
    const draftProjectId = useConversationStore(
        (state) => state.draftProjectId,
    );
    const runningByThread = useConversationStore(
        (state) => state.runningByThread,
    );
    const activeAskUser = useAskUserStore((state) => state.active);
    const pendingApproval = useApprovalStore((state) => state.pending);
    const queuedForCurrent = useQueueStore(
        (state) => state.byThread[currentThreadId],
    );

    const setThreads = useConversationStore((state) => state.setThreads);
    const setMessagesByThreadId = useConversationStore(
        (state) => state.setMessagesByThreadId,
    );
    const setCurrentThreadId = useConversationStore(
        (state) => state.setCurrentThreadId,
    );
    const setDraftProjectId = useConversationStore(
        (state) => state.setDraftProjectId,
    );
    const setThreadMessages = useConversationStore(
        (state) => state.setThreadMessages,
    );
    const setThreadRunning = useConversationStore(
        (state) => state.setThreadRunning,
    );
    const setThreadHistory = useConversationStore(
        (state) => state.setThreadHistory,
    );
    const clearThreadHistory = useConversationStore(
        (state) => state.clearThreadHistory,
    );
    const loadOlderMessages = useConversationStore(
        (state) => state.loadOlderMessages,
    );

    const composerRef = useRef<HTMLTextAreaElement | null>(null);
    const sessionIdRef = useRef(DRAFT_THREAD_ID);
    const currentThreadIdRef = useRef(DRAFT_THREAD_ID);

    // Read the route lazily from the latest deps so a turn resumed off an SSE
    // frame never streams with a model/agent selection captured at mount.
    const depsRef = useRef(deps);
    useEffect(() => {
        depsRef.current = deps;
    });
    const getRoute = useCallback<() => StreamRoute>(() => {
        const current = depsRef.current;
        const selectedModel =
            current.models.find((item) => item.id === current.selectedModelId) ||
            null;
        return {
            provider: selectedModel?.provider || null,
            model: selectedModel?.model || null,
            agentKey: current.selectedAgentKey,
            reasoningEffort: current.getReasoningEffort?.() ?? null,
            permissionMode: usePermissionStore.getState().mode,
        };
    }, []);

    const controller = useStreamController({
        getRoute,
        currentThreadIdRef,
        sessionIdRef,
        composerRef,
    });

    useEffect(() => {
        sessionIdRef.current = currentThreadId;
        currentThreadIdRef.current = currentThreadId;
    }, [currentThreadId]);

    useEffect(() => {
        useApprovalStore.getState().syncPendingToSession(currentThreadId);
        useAskUserStore.getState().syncActiveToSession(currentThreadId);
        // The task panel reads this; tasks themselves arrive over the events
        // stream, so nothing here polls.
        useBackgroundTaskStore
            .getState()
            .setActiveSession(
                currentThreadId === DRAFT_THREAD_ID ? null : currentThreadId,
            );
    }, [currentThreadId]);

    // Fallback queue drain. The stream controller drains one queued item
    // when a turn finishes on the viewed thread; this covers the gap where
    // it could not (turn finished while another thread was viewed, or the
    // item was queued under the draft id before the draft -> real handoff).
    // `env.flags.requiresInput` lives inside the controller, so the
    // ask/approval store checks are the gate here: a turn that ended
    // needing input surfaces an active ask-user (or a pending approval)
    // in these stores before this effect would drain past it.
    useEffect(() => {
        const queueStore = useQueueStore.getState();
        if (currentThreadId !== DRAFT_THREAD_ID) {
            const draftQueue = queueStore.byThread[DRAFT_THREAD_ID];
            if (draftQueue && draftQueue.length > 0) {
                // Move (appending after any real-queue items) and let the
                // re-run triggered by the queue change do the draining.
                let item = queueStore.takeNext(DRAFT_THREAD_ID);
                while (item) {
                    const { id: _droppedId, ...rest } = item;
                    queueStore.enqueue(currentThreadId, rest);
                    item = queueStore.takeNext(DRAFT_THREAD_ID);
                }
                return;
            }
        }
        if (
            runningByThread[currentThreadId] ||
            activeAskUser ||
            pendingApproval
        ) {
            return;
        }
        if (!queuedForCurrent || queuedForCurrent.length === 0) {
            return;
        }
        const next = queueStore.takeNext(currentThreadId);
        if (!next) {
            return;
        }
        // `submit` clears the composer; preserve a draft typed after
        // enqueueing and restore it right after the synchronous clear.
        const draft = useComposerStore.getState().text;
        void controller.submit(next.text, next.attachments, next.titlePrompt);
        if (draft) {
            useComposerStore.getState().setText(draft);
        }
    }, [
        currentThreadId,
        runningByThread,
        queuedForCurrent,
        activeAskUser,
        pendingApproval,
        controller,
    ]);

    useSessionEvents({ controller, currentThreadIdRef });

    // A hidden tab can outlive its chat-stream tail (the fetch dies with the
    // page lifecycle in some browsers). On return, re-run the proven
    // loadThread tail check for the open thread instead of waiting for a
    // manual refresh. Debounced and single-flight so a flapping tab cannot
    // spawn overlapping status fetches.
    useEffect(() => {
        let timer: ReturnType<typeof setTimeout> | null = null;
        let inFlight = false;

        const handleVisibilityChange = () => {
            if (document.visibilityState !== "visible") {
                return;
            }
            if (timer !== null) {
                clearTimeout(timer);
            }
            timer = setTimeout(() => {
                timer = null;
                if (inFlight) {
                    return;
                }
                const threadId =
                    useConversationStore.getState().currentThreadId;
                if (
                    !threadId ||
                    threadId === DRAFT_THREAD_ID ||
                    controller.hasLocalStream(threadId)
                ) {
                    return;
                }
                inFlight = true;
                void resumeTailIfActive(threadId, {
                    getStreamStatus,
                    getLastSequence,
                    clearLastSequence,
                    resume: controller.resume,
                    hasLocalStream: controller.hasLocalStream,
                }).finally(() => {
                    inFlight = false;
                });
            }, 300);
        };

        document.addEventListener("visibilitychange", handleVisibilityChange);
        return () => {
            document.removeEventListener(
                "visibilitychange",
                handleVisibilityChange,
            );
            if (timer !== null) {
                clearTimeout(timer);
            }
        };
    }, [controller]);

    async function loadThread(threadId: string) {
        try {
            const page = await listMessagesPage(threadId, {
                limit: HISTORY_PAGE_LIMIT,
            });
            // The live panel is fed by stream side effects; seed it from the
            // persisted todo_write call so reopening a session still shows it.
            const todoArgs = lastTodoWriteArgs(page.items);
            if (todoArgs != null) {
                useTodoStore.getState().setActive(todoArgs);
            } else {
                useTodoStore.getState().clear();
            }
            const previousCursor = page.cursor?.previous ?? null;
            startTransition(() => {
                setCurrentThreadId(threadId);
                setThreadHistory(threadId, {
                    cursor: previousCursor,
                    hasMore: previousCursor !== null,
                    loading: false,
                });
                setMessagesByThreadId((previous) => ({
                    ...previous,
                    [threadId]: toThreadMessages(page.items),
                }));
            });
            // Context usage is computed on demand; fetch it alongside history
            // so the composer pill shows immediately without waiting for a
            // stream. Failures keep whatever the pill showed before.
            void fetchSessionContext(threadId).then((usage) => {
                if (usage) {
                    useContextUsageStore
                        .getState()
                        .setForSession(threadId, usage);
                }
            });
            // The plan lives on the root session; seed the panel from it so a
            // reopened conversation shows the current steps. Guard against a
            // response landing after the user switched to another thread.
            void getSessionPlan(threadId).then((plan) => {
                if (
                    useConversationStore.getState().currentThreadId !==
                    threadId
                ) {
                    return;
                }
                if (plan.steps.length > 0) {
                    usePlanStore.getState().setPlan(plan);
                } else {
                    usePlanStore.getState().clear();
                }
            });
            await resumeTailIfActive(threadId, {
                getStreamStatus,
                getLastSequence,
                clearLastSequence,
                resume: controller.resume,
            });
        } catch (error) {
            console.error("Failed to load thread:", threadId, error);
        }
    }

    async function reloadThread(threadId?: string) {
        const id = threadId ?? useConversationStore.getState().currentThreadId;
        if (id === DRAFT_THREAD_ID) return;
        await loadThread(id);
    }

    function switchToDraftThread(projectId: string | null = null) {
        useTodoStore.getState().clear();
        usePlanStore.getState().clear();
        startTransition(() => {
            setCurrentThreadId(DRAFT_THREAD_ID);
            setMessagesByThreadId((previous) => ({
                ...previous,
                [DRAFT_THREAD_ID]: previous[DRAFT_THREAD_ID] || [],
            }));
        });
        useComposerStore.getState().clear();
        setDraftProjectId(projectId);
    }

    function handleNewThreadInProject(projectId: string) {
        switchToDraftThread(projectId);
    }

    function selectThread(threadId: string) {
        if (threadId === currentThreadId) {
            return;
        }
        setCurrentThreadId(threadId);
        const thread = useConversationStore
            .getState()
            .threads.find((item) => item.id === threadId);
        deps.syncAgentForThread(thread?.agent_key);
        // Restore the model and level this conversation actually ran with, so
        // reopening it does not silently continue on whatever the agent points
        // at today. A session with no recorded route leaves the selection alone.
        void getSessionRoute(threadId).then((route) => {
            if (route) {
                deps.applySessionRoute?.(route);
            }
        });
        void loadThread(threadId);
    }

    async function handlePinThread(threadId: string, pinned: boolean) {
        if (threadId === DRAFT_THREAD_ID) {
            return;
        }
        try {
            await setSessionPinned(threadId, pinned);
            setThreads((previous) =>
                previous.map((thread) =>
                    thread.id === threadId ? { ...thread, pinned } : thread,
                ),
            );
        } catch (error) {
            console.error("Failed to pin thread:", threadId, error);
        }
    }

    async function handleArchiveThread(threadId: string, archived: boolean) {
        if (threadId === DRAFT_THREAD_ID) {
            return;
        }
        try {
            await setSessionArchived(threadId, archived);
            if (archived) {
                setThreads((previous) =>
                    previous.filter((thread) => thread.id !== threadId),
                );
                if (currentThreadId === threadId) {
                    switchToDraftThread();
                }
            } else {
                const fresh = await listSessions();
                setThreads(fresh.map(toThreadSummary));
            }
        } catch (error) {
            console.error("Failed to archive thread:", threadId, error);
        }
    }

    async function handleRenameThread(threadId: string, newTitle: string) {
        if (threadId === DRAFT_THREAD_ID) {
            return;
        }
        const title = newTitle.trim();
        const thread = threads.find((t) => t.id === threadId);
        if (!title || !thread || title === thread.title) {
            return;
        }
        try {
            await renameSession(threadId, title);
            startTransition(() => {
                setThreads((previous) =>
                    previous.map((thread) =>
                        thread.id === threadId ? { ...thread, title } : thread,
                    ),
                );
            });
        } catch (error) {
            console.error("Failed to rename thread:", threadId, error);
        }
    }

    async function handleDeleteThread(
        threadId: string,
        nextThreadId: string | null = null,
        deleteMemories = false,
    ) {
        if (threadId === DRAFT_THREAD_ID) {
            setThreads((previous) =>
                previous.filter((thread) => thread.id !== DRAFT_THREAD_ID),
            );
            setMessagesByThreadId((previous) => ({
                ...previous,
                [DRAFT_THREAD_ID]: [],
            }));
            clearThreadHistory(threadId);
            useQueueStore.getState().clearThread(threadId);
            return;
        }
        if (runningByThread[threadId]) {
            return;
        }
        try {
            controller.abort(threadId);
            setThreadRunning(threadId, false);
            await deleteSession(threadId, deleteMemories);
            useContextUsageStore.getState().clearSession(threadId);
            useQueueStore.getState().clearThread(threadId);
            startTransition(() => {
                setThreads((previous) =>
                    previous.filter((thread) => thread.id !== threadId),
                );
                setMessagesByThreadId((previous) => {
                    const next = { ...previous };
                    delete next[threadId];
                    return next;
                });
                clearThreadHistory(threadId);
            });
            if (currentThreadId === threadId) {
                if (nextThreadId) {
                    setCurrentThreadId(nextThreadId);
                    const thread = threads.find(
                        (item) => item.id === nextThreadId,
                    );
                    deps.syncAgentForThread(thread?.agent_key);
                    void loadThread(nextThreadId);
                } else {
                    switchToDraftThread();
                }
            }
        } catch (error) {
            console.error("Failed to delete thread:", threadId, error);
        }
    }

    return {
        threads,
        setThreads,
        currentThreadId,
        isDraftThread: currentThreadId === DRAFT_THREAD_ID,
        draftProjectId,
        clearDraftProject: () => setDraftProjectId(null),
        composerRef,
        submitPrompt: controller.submit,
        regenerate: controller.regenerate,
        handleCancel: controller.cancel,
        setThreadMessages,
        loadOlderMessages,
        reloadThread,
        switchToDraftThread,
        handleNewThreadInProject,
        selectThread,
        handlePinThread,
        handleArchiveThread,
        handleRenameThread,
        handleDeleteThread,
    };
}
