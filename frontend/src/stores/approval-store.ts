import { create } from "zustand";

export type ApprovalPending = {
    sessionId: string;
    requestId: string;
    command: string;
    description: string;
    /** Which tool is asking. Empty means the shell, for older replays. */
    toolName: string;
    /**
     * False when a reviewer declined this action: the prompt will recur, so the
     * dialog hides "remember" rather than offering a decision that is dropped.
     */
    rememberable: boolean;
    /**
     * What "Approve & Remember" would cover, e.g. `git push *`. Empty when there
     * is nothing to name, which the dialog renders as the tool-wide scope.
     */
    family: string;
    /**
     * Whether remembering would cover this inline script rather than the whole
     * family. Chosen over showing the digest: the hash is not something a user
     * can act on, and the script it stands for is the command on screen.
     */
    scriptScoped: boolean;
    /**
     * True only for a shell approval the built-in danger layer flagged
     * (e.g. rm -rf). Credential-shaped and user-configured asks stay false,
     * and non-shell cards never render red off this flag.
     */
    dangerous: boolean;
    /**
     * The workspace the tool path was judged against. Empty means none is
     * active, which is the case where every path is undecidable and prompts --
     * so the dialog distinguishes it from "inside, nothing to report" instead of
     * showing nothing in both cases.
     */
    workspace: string;
    /**
     * The exact file path the tool is about to touch, so the dialog can name
     * it. Empty when the tool names no path.
     */
    target: string;
};

/**
 * One session can hold several pending approvals at once now that tool
 * calls in a single response execute concurrently: each session keeps a
 * FIFO queue, `pending` is the visible head of the active session's queue,
 * and answering one request promotes the next instead of clearing the
 * session. Without the requestId the clear keeps its old meaning: drop
 * the session's whole queue.
 */
interface ApprovalStore {
    pending: ApprovalPending | null;
    pendingBySession: Record<string, ApprovalPending[]>;
    setPending: (pending: ApprovalPending | null) => void;
    setPendingForSession: (
        sessionId: string,
        pending: ApprovalPending | null,
    ) => void;
    clearPendingForSession: (sessionId: string, requestId?: string) => void;
    syncPendingToSession: (sessionId: string | null) => void;
}

export const useApprovalStore = create<ApprovalStore>((set) => ({
    pending: null,
    pendingBySession: {},
    setPending: (pending) =>
        set((state) => {
            // A second request for the session whose dialog is already up
            // waits in that session's queue; replacing the visible prompt
            // would strand the first request with no way to answer it.
            if (
                pending &&
                state.pending?.sessionId === pending.sessionId &&
                state.pending.requestId !== pending.requestId
            ) {
                return state;
            }
            return { pending };
        }),
    setPendingForSession: (sessionId, pending) =>
        set((state) => {
            const queue = state.pendingBySession[sessionId] ?? [];
            const nextQueue = !pending
                ? []
                : queue.some((item) => item.requestId === pending.requestId)
                  ? queue
                  : [...queue, pending];
            const next = { ...state.pendingBySession };
            if (nextQueue.length > 0) {
                next[sessionId] = nextQueue;
            } else {
                delete next[sessionId];
            }
            return {
                pendingBySession: next,
                pending:
                    state.pending?.sessionId === sessionId
                        ? (nextQueue[0] ?? null)
                        : state.pending,
            };
        }),
    clearPendingForSession: (sessionId, requestId) =>
        set((state) => {
            const queue = state.pendingBySession[sessionId];
            if (!queue) {
                return state;
            }
            const remaining = requestId
                ? queue.filter((item) => item.requestId !== requestId)
                : [];
            const next = { ...state.pendingBySession };
            if (remaining.length > 0) {
                next[sessionId] = remaining;
            } else {
                delete next[sessionId];
            }
            return {
                pendingBySession: next,
                pending:
                    state.pending?.sessionId === sessionId
                        ? (remaining[0] ?? null)
                        : state.pending,
            };
        }),
    syncPendingToSession: (sessionId) =>
        set((state) => ({
            pending:
                sessionId == null
                    ? null
                    : (state.pendingBySession[sessionId]?.[0] ?? null),
        })),
}));
