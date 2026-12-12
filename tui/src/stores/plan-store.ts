/** Plan state: the latest plan_write payload plus plan_update patches (zustand) */

import { create } from "zustand";

export type PlanStatus =
    | "pending"
    | "in_progress"
    | "done"
    | "cancelled"
    | "blocked";

export type PlanStep = {
    id: string;
    content: string;
    status: PlanStatus;
    deps: string[];
    owner?: string;
    writeScope: string[];
    verify?: string;
    note?: string;
};

export type Plan = {
    goal: string;
    steps: PlanStep[];
};

export type PlanUpdate = {
    id: string;
    status: PlanStatus;
    note?: string;
};

function str(value: unknown): string {
    return typeof value === "string" ? value : "";
}

function strArray(value: unknown): string[] {
    if (!Array.isArray(value)) return [];
    return value.filter((v): v is string => typeof v === "string");
}

function parseStatus(value: unknown): PlanStatus {
    return value === "in_progress" ||
        value === "done" ||
        value === "cancelled" ||
        value === "blocked"
        ? value
        : "pending";
}

/** Parse a plan_write tool input ({goal, steps:[{id, content, deps?, write_scope?, verify?}]}). */
export function parsePlanWrite(input: unknown): Plan | null {
    if (!input || typeof input !== "object") return null;
    const obj = input as Record<string, unknown>;
    const rawSteps = obj.steps;
    if (!Array.isArray(rawSteps)) return null;
    const steps: PlanStep[] = [];
    for (const item of rawSteps) {
        if (!item || typeof item !== "object") continue;
        const entry = item as Record<string, unknown>;
        const id = str(entry.id).trim();
        const content = str(entry.content).trim();
        if (!id || !content) continue;
        const owner = str(entry.owner).trim();
        const verify = str(entry.verify).trim();
        const note = str(entry.note).trim();
        steps.push({
            id,
            content,
            status: parseStatus(entry.status),
            deps: strArray(entry.deps),
            ...(owner ? { owner } : {}),
            writeScope: strArray(entry.write_scope ?? entry.writeScope),
            ...(verify ? { verify } : {}),
            ...(note ? { note } : {}),
        });
    }
    return { goal: str(obj.goal).trim(), steps };
}

/** Parse a plan_update tool input ({id, status, note?}). */
export function parsePlanUpdate(input: unknown): PlanUpdate | null {
    if (!input || typeof input !== "object") return null;
    const entry = input as Record<string, unknown>;
    const id = str(entry.id).trim();
    if (!id) return null;
    const note = str(entry.note).trim();
    return {
        id,
        status: parseStatus(entry.status),
        ...(note ? { note } : {}),
    };
}

type PlanState = {
    byId: Record<string, Plan>;
    setPlan: (sessionId: string, plan: Plan) => void;
    patchStep: (sessionId: string, update: PlanUpdate) => void;
    clear: (sessionId?: string) => void;
};

const NO_PLAN: Plan = { goal: "", steps: [] };

export const usePlanStore = create<PlanState>((set) => ({
    byId: {},
    setPlan: (sessionId, plan) =>
        set((state) => ({ byId: { ...state.byId, [sessionId]: plan } })),
    patchStep: (sessionId, update) =>
        set((state) => {
            const plan = state.byId[sessionId];
            if (!plan) return state;
            return {
                byId: {
                    ...state.byId,
                    [sessionId]: {
                        ...plan,
                        steps: plan.steps.map((step) =>
                            step.id === update.id
                                ? {
                                      ...step,
                                      status: update.status,
                                      ...(update.note !== undefined
                                          ? { note: update.note }
                                          : {}),
                                  }
                                : step,
                        ),
                    },
                },
            };
        }),
    clear: (sessionId) =>
        set((state) => {
            if (sessionId === undefined) {
                return { byId: {} };
            }
            if (!(sessionId in state.byId)) {
                return state;
            }
            const byId = { ...state.byId };
            delete byId[sessionId];
            return { byId };
        }),
}));

/** One session's plan; a tab switch swaps the plan rather than mixing them. */
export function usePlan(sessionId: string | null): Plan {
    return usePlanStore((state) =>
        sessionId === null ? NO_PLAN : (state.byId[sessionId] ?? NO_PLAN),
    );
}
