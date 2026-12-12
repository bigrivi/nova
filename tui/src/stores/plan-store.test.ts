import { afterEach, describe, expect, test } from "bun:test";
import {
    parsePlanUpdate,
    parsePlanWrite,
    usePlanStore,
} from "./plan-store.ts";

afterEach(() => {
    usePlanStore.setState({ byId: {} });
});

describe("parsePlanWrite", () => {
    test("keeps ids, deps, scopes and the goal", () => {
        const plan = parsePlanWrite({
            goal: "ship it",
            steps: [
                {
                    id: "s1",
                    content: "first",
                    deps: ["s0"],
                    write_scope: ["nova/"],
                    verify: "bun test",
                },
                { id: "s2", content: "second", status: "in_progress" },
            ],
        });
        expect(plan?.goal).toBe("ship it");
        expect(plan?.steps.map((s) => s.id)).toEqual(["s1", "s2"]);
        expect(plan?.steps[0]?.deps).toEqual(["s0"]);
        expect(plan?.steps[0]?.writeScope).toEqual(["nova/"]);
        expect(plan?.steps[1]?.status).toBe("in_progress");
    });

    test("drops steps without an id or content", () => {
        const plan = parsePlanWrite({
            goal: "",
            steps: [{ id: "", content: "" }, { id: "s1", content: "ok" }],
        });
        expect(plan?.steps.map((s) => s.id)).toEqual(["s1"]);
    });

    test("rejects non-objects and missing steps", () => {
        expect(parsePlanWrite(null)).toBeNull();
        expect(parsePlanWrite({ goal: "g" })).toBeNull();
    });
});

describe("parsePlanUpdate", () => {
    test("accepts an id, status and note", () => {
        expect(
            parsePlanUpdate({ id: "s1", status: "done", note: "ok" }),
        ).toEqual({ id: "s1", status: "done", note: "ok" });
    });

    test("rejects a missing id and defaults the status", () => {
        expect(parsePlanUpdate({ status: "done" })).toBeNull();
        expect(parsePlanUpdate({ id: "s1" })).toEqual({ id: "s1", status: "pending" });
    });
});

describe("patchStep", () => {
    test("updates one step and leaves the rest alone", () => {
        const plan = parsePlanWrite({
            goal: "g",
            steps: [
                { id: "s1", content: "first" },
                { id: "s2", content: "second" },
            ],
        })!;
        usePlanStore.getState().setPlan("sess", plan);
        usePlanStore
            .getState()
            .patchStep("sess", { id: "s1", status: "done", note: "ok" });
        const steps = usePlanStore.getState().byId["sess"]!.steps;
        expect(steps[0]).toMatchObject({
            status: "done",
            note: "ok",
        });
        expect(steps[1]?.status).toBe("pending");
    });

    test("ignores unknown sessions", () => {
        usePlanStore.getState().patchStep("nope", { id: "s1", status: "done" });
        expect(usePlanStore.getState().byId).toEqual({});
    });
});
