/** Per-session loop snapshot for the status bar badge.
 *
 *  Written on session switch (one read, no polling), refreshed after each
 *  `/loop` command, kept live by `loop` frames from /api/events, and
 *  re-read on every events snapshot since loop frames are not replayed.
 */
import { create } from "zustand";
import type { Loop } from "../lib/loop.ts";

export type LoopState = {
    bySession: Record<string, Loop | null>;
    setLoop: (sessionId: string, loop: Loop | null) => void;
    clear: (sessionId?: string) => void;
};

export const useLoopStore = create<LoopState>((set) => ({
    bySession: {},
    setLoop: (sessionId, loop) =>
        set((state) => ({
            bySession: { ...state.bySession, [sessionId]: loop },
        })),
    clear: (sessionId) =>
        set((state) => {
            if (sessionId === undefined) return { bySession: {} };
            if (!(sessionId in state.bySession)) return state;
            const bySession = { ...state.bySession };
            delete bySession[sessionId];
            return { bySession };
        }),
}));

/** One session's loop; null means none or not fetched yet. */
export function useLoop(sessionId: string | null): Loop | null {
    return useLoopStore((state) =>
        sessionId === null ? null : (state.bySession[sessionId] ?? null),
    );
}
