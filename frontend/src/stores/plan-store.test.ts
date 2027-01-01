import { afterEach, describe, expect, it } from "vitest";

import { usePlanStore } from "./plan-store";

afterEach(() => {
    usePlanStore.getState().clear();
});

describe("usePlanStore", () => {
    it("parses goal and steps defensively with pending default", () => {
        usePlanStore.getState().setPlan({
            goal: "Ship it",
            steps: [
                { id: "a", content: "first", deps: ["x"] },
                "bogus",
                { id: "b", content: "second", status: "done", note: "ok" },
            ],
        });

        const active = usePlanStore.getState().active;
        expect(active?.goal).toBe("Ship it");
        expect(active?.steps).toHaveLength(2);
        expect(active?.steps[0]).toMatchObject({
            id: "a",
            content: "first",
            status: "pending",
            deps: ["x"],
        });
        expect(active?.steps[1]).toMatchObject({
            id: "b",
            status: "done",
            note: "ok",
        });
    });

    it("accepts a JSON string input", () => {
        usePlanStore.getState().setPlan(
            JSON.stringify({
                goal: "g",
                steps: [{ id: "1", content: "c" }],
            }),
        );

        expect(usePlanStore.getState().active?.steps).toHaveLength(1);
    });

    it("updateStep changes only the matching step and keeps note when omitted", () => {
        usePlanStore.getState().setPlan({
            goal: "g",
            steps: [
                { id: "1", content: "one", status: "pending" },
                { id: "2", content: "two", status: "pending", note: "keep" },
            ],
        });

        usePlanStore.getState().updateStep("1", "in_progress");
        usePlanStore.getState().updateStep("2", "done", "finished");

        const steps = usePlanStore.getState().active?.steps ?? [];
        expect(steps[0].status).toBe("in_progress");
        expect(steps[1].status).toBe("done");
        expect(steps[1].note).toBe("finished");
    });

    it("updateStep is a no-op without an active plan", () => {
        usePlanStore.getState().updateStep("1", "done");
        expect(usePlanStore.getState().active).toBeNull();
    });

    it("clear resets the active plan", () => {
        usePlanStore.getState().setPlan({ goal: "g", steps: [] });
        usePlanStore.getState().clear();
        expect(usePlanStore.getState().active).toBeNull();
    });
});
