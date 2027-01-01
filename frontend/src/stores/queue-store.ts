import { create } from "zustand";

import { randomId } from "../lib/utils";
import type { NovaAttachmentData } from "../types/nova";

/**
 * One message waiting for the current turn to finish. The prompt and its
 * attachments are snapshotted at enqueue time, so clearing the composer to
 * type the next one never mutates a queued item.
 */
export type QueuedItem = {
    id: string;
    text: string;
    titlePrompt?: string;
    attachments?: NovaAttachmentData[];
    /**
     * True when the server already accepted this message as a steer. Such an
     * item is only a status bubble: the stream frames reconcile it, and the
     * local drain must never send it again.
     */
    steer?: boolean;
    /** Server-minted steer id; the only handle that can cancel the steer. */
    steerId?: string;
};

/**
 * Steer deliveries that arrived before their bubble was enqueued: the POST
 * response (which mints the bubble) can lose the race against the very next
 * step boundary draining the inbox. A delivery leaves credit here, and an
 * enqueue that matches the credit is swallowed instead of drawing a bubble
 * that would never be reconciled.
 */
type SteerCredit = {
    ids: string[];
    count: number;
};

type QueueStore = {
    byThread: Record<string, QueuedItem[]>;
    steerCredits: Record<string, SteerCredit>;
    enqueue: (
        threadId: string,
        item: Omit<QueuedItem, "id">,
    ) => string;
    takeNext: (threadId: string) => QueuedItem | undefined;
    removeItem: (threadId: string, id: string) => void;
    /** Drop steer bubbles whose server id is in `ids` (wake/steer frames). */
    dropSteerByIds: (threadId: string, ids: string[]) => void;
    /** Drop the first `count` steer bubbles in order (mid-turn steer frames
     *  carry no usable ids for ordinary user turns). */
    dropSteerPending: (threadId: string, count: number) => void;
    clearThread: (threadId: string) => void;
    clearAll: () => void;
};

const MAX_CREDITED_IDS = 64;

function withCredit(
    credits: Record<string, SteerCredit>,
    threadId: string,
    patch: SteerCredit,
): Record<string, SteerCredit> {
    const next = { ...credits };
    if (patch.ids.length > 0 || patch.count > 0) {
        next[threadId] = patch;
    } else {
        delete next[threadId];
    }
    return next;
}

function lastCredit(
    credits: Record<string, SteerCredit>,
    threadId: string,
): SteerCredit {
    return credits[threadId] ?? { ids: [], count: 0 };
}

/** Replace one thread's queue, deleting the key when it drains to empty. */
function withQueue(
    byThread: Record<string, QueuedItem[]>,
    threadId: string,
    queue: QueuedItem[],
): Record<string, QueuedItem[]> {
    const next = { ...byThread };
    if (queue.length > 0) {
        next[threadId] = queue;
    } else {
        delete next[threadId];
    }
    return next;
}

/**
 * Per-thread FIFO of messages sent while a turn is streaming. Local only:
 * the stream controller drains one item per finished turn, and the queue
 * survives a cancel (the cancelled turn still ends, then the next item
 * sends). Deleting a thread clears its queue via `clearThread`.
 */
export const useQueueStore = create<QueueStore>()((set, get) => ({
    byThread: {},
    steerCredits: {},
    enqueue: (threadId, item) => {
        const id = randomId();
        if (item.steer) {
            const credits = get().steerCredits;
            const credit = credits[threadId];
            if (credit) {
                const byId =
                    item.steerId !== undefined
                        ? credit.ids.indexOf(item.steerId)
                        : -1;
                if (byId !== -1) {
                    const ids = credit.ids.filter((_, at) => at !== byId);
                    set((state) => ({
                        steerCredits: withCredit(
                            state.steerCredits,
                            threadId,
                            { ids, count: credit.count },
                        ),
                    }));
                    return id;
                }
                if (credit.count > 0) {
                    set((state) => ({
                        steerCredits: withCredit(
                            state.steerCredits,
                            threadId,
                            { ids: credit.ids, count: credit.count - 1 },
                        ),
                    }));
                    return id;
                }
            }
        }
        const queued: QueuedItem = { ...item, id };
        set((state) => ({
            byThread: {
                ...state.byThread,
                [threadId]: [...(state.byThread[threadId] ?? []), queued],
            },
        }));
        return id;
    },
    takeNext: (threadId) => {
        const queue = get().byThread[threadId];
        if (!queue) {
            return undefined;
        }
        // Steer bubbles are already on the server: drain skips them (they
        // stay until a steer/wake frame reconciles them) or the message
        // would be sent twice.
        const at = queue.findIndex((item) => !item.steer);
        if (at === -1) {
            return undefined;
        }
        const taken = queue[at] as QueuedItem;
        set((state) => ({
            byThread: withQueue(state.byThread, threadId, [
                ...queue.slice(0, at),
                ...queue.slice(at + 1),
            ]),
        }));
        return taken;
    },
    dropSteerByIds: (threadId, ids) => {
        if (ids.length === 0) {
            return;
        }
        const doomed = new Set(ids);
        set((state) => {
            // Fall back to a global scan when the addressed thread holds no
            // match (e.g. the bubble was enqueued under the draft id before
            // handoff, while the frame arrives on the real session id).
            const targets = Object.keys(state.byThread).filter(
                (key) =>
                    key === threadId ||
                    (state.byThread[key] ?? []).some(
                        (item) =>
                            item.steerId !== undefined &&
                            doomed.has(item.steerId),
                    ),
            );
            let byThread = state.byThread;
            const matched = new Set<string>();
            for (const key of targets) {
                const queue = byThread[key] ?? [];
                const kept = queue.filter((item) => {
                    if (item.steerId !== undefined && doomed.has(item.steerId)) {
                        matched.add(item.steerId);
                        return false;
                    }
                    return true;
                });
                if (kept.length !== queue.length) {
                    byThread = withQueue(byThread, key, kept);
                }
            }
            // A delivery with no bubble yet leaves credit for its enqueue.
            const unmatched = ids.filter((id) => !matched.has(id));
            let steerCredits = state.steerCredits;
            if (unmatched.length > 0) {
                const credit = lastCredit(state.steerCredits, threadId);
                steerCredits = withCredit(state.steerCredits, threadId, {
                    ids: [...credit.ids, ...unmatched].slice(
                        -MAX_CREDITED_IDS,
                    ),
                    count: credit.count,
                });
            }
            if (
                byThread === state.byThread &&
                steerCredits === state.steerCredits
            ) {
                return state;
            }
            return { byThread, steerCredits };
        });
    },
    dropSteerPending: (threadId, count) => {
        if (count <= 0) {
            return;
        }
        set((state) => {
            const targeted = state.byThread[threadId] ?? [];
            const hasSteer = (queue: QueuedItem[]) =>
                queue.some((item) => item.steer);
            // Same fallback as dropSteerByIds: if the addressed thread has
            // no steer bubbles, apply the count to the first thread that does.
            const key = hasSteer(targeted)
                ? threadId
                : Object.keys(state.byThread).find((candidate) =>
                      hasSteer(state.byThread[candidate] ?? []),
                  );
            let byThread = state.byThread;
            let dropped = 0;
            if (key) {
                const queue = state.byThread[key] ?? [];
                const kept = queue.filter((item) => {
                    if (item.steer && dropped < count) {
                        dropped += 1;
                        return false;
                    }
                    return true;
                });
                if (dropped > 0) {
                    byThread = withQueue(byThread, key, kept);
                }
            }
            // Deliveries without a bubble yet become credit for later enqueues.
            let steerCredits = state.steerCredits;
            const leftover = count - dropped;
            if (leftover > 0) {
                const credit = lastCredit(state.steerCredits, threadId);
                steerCredits = withCredit(state.steerCredits, threadId, {
                    ids: credit.ids,
                    count: credit.count + leftover,
                });
            }
            if (
                byThread === state.byThread &&
                steerCredits === state.steerCredits
            ) {
                return state;
            }
            return { byThread, steerCredits };
        });
    },
    removeItem: (threadId, id) =>
        set((state) => {
            const queue = state.byThread[threadId];
            if (!queue) {
                return state;
            }
            const remaining = queue.filter((item) => item.id !== id);
            const next = { ...state.byThread };
            if (remaining.length > 0) {
                next[threadId] = remaining;
            } else {
                delete next[threadId];
            }
            return { byThread: next };
        }),
    clearThread: (threadId) =>
        set((state) => {
            if (
                !(threadId in state.byThread) &&
                !(threadId in state.steerCredits)
            ) {
                return state;
            }
            const next = { ...state.byThread };
            delete next[threadId];
            const credits = { ...state.steerCredits };
            delete credits[threadId];
            return { byThread: next, steerCredits: credits };
        }),
    clearAll: () => set({ byThread: {}, steerCredits: {} }),
}));
