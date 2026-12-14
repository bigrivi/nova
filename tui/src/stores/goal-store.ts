/** Per-session goal snapshot for the status bar badge.

    Written on session switch (one read, no polling), refreshed after each
    `/goal` command, and kept live by `goal` frames from /api/events; a fetch
    failure stores null so a stale badge never lingers.
*/
import { create } from "zustand";
import type { Goal } from "../lib/goal.ts";

export type GoalState = {
    byId: Record<string, Goal | null>;
    setGoal: (sessionId: string, goal: Goal | null) => void;
    clear: (sessionId?: string) => void;
};

export const useGoalStore = create<GoalState>((set) => ({
    byId: {},
    setGoal: (sessionId, goal) =>
        set((state) => ({ byId: { ...state.byId, [sessionId]: goal } })),
    clear: (sessionId) =>
        set((state) => {
            if (sessionId === undefined) return { byId: {} };
            if (!(sessionId in state.byId)) return state;
            const byId = { ...state.byId };
            delete byId[sessionId];
            return { byId };
        }),
}));

/** One session's goal; null means none or not fetched yet. */
export function useGoal(sessionId: string | null): Goal | null {
    return useGoalStore((state) =>
        sessionId === null ? null : (state.byId[sessionId] ?? null),
    );
}
