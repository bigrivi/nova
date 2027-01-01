import { create } from "zustand";

import type { NovaPlanStep } from "../types/nova";

type PlanState = {
    goal: string;
    steps: NovaPlanStep[];
};

type PlanStore = {
    active: PlanState | null;
    setPlan: (input: unknown) => void;
    updateStep: (stepId: string, status: string, note?: string) => void;
    clear: () => void;
};

function stringList(value: unknown): string[] | undefined {
    if (!Array.isArray(value)) return undefined;
    return value.filter((item): item is string => typeof item === "string");
}

function parseSteps(value: unknown): NovaPlanStep[] {
    if (!Array.isArray(value)) return [];
    const steps: NovaPlanStep[] = [];
    for (const item of value) {
        if (!item || typeof item !== "object") continue;
        const raw = item as Record<string, unknown>;
        const deps = stringList(raw.deps);
        const writeScope = stringList(raw.write_scope);
        steps.push({
            id: typeof raw.id === "string" ? raw.id : "",
            content: typeof raw.content === "string" ? raw.content : "",
            status:
                typeof raw.status === "string" && raw.status
                    ? raw.status
                    : "pending",
            ...(deps ? { deps } : {}),
            ...(typeof raw.owner === "string" ? { owner: raw.owner } : {}),
            ...(writeScope ? { write_scope: writeScope } : {}),
            ...(typeof raw.verify === "string" ? { verify: raw.verify } : {}),
            ...(typeof raw.note === "string" ? { note: raw.note } : {}),
        });
    }
    return steps;
}

function parsePlan(input: unknown): PlanState {
    let raw = input;
    if (typeof raw === "string") {
        try {
            raw = JSON.parse(raw);
        } catch {
            return { goal: "", steps: [] };
        }
    }
    if (!raw || typeof raw !== "object") return { goal: "", steps: [] };
    const record = raw as { goal?: unknown; steps?: unknown };
    return {
        goal: typeof record.goal === "string" ? record.goal : "",
        steps: parseSteps(record.steps),
    };
}

export const usePlanStore = create<PlanStore>((set) => ({
    active: null,
    setPlan: (input) => set({ active: parsePlan(input) }),
    updateStep: (stepId, status, note) =>
        set((state) => {
            if (!state.active) return state;
            return {
                active: {
                    ...state.active,
                    steps: state.active.steps.map((step) =>
                        step.id === stepId
                            ? {
                                  ...step,
                                  status,
                                  ...(note ? { note } : {}),
                              }
                            : step,
                    ),
                },
            };
        }),
    clear: () => set({ active: null }),
}));
