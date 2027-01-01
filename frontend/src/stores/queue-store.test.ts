import { beforeEach, describe, expect, it } from "vitest";

import { useQueueStore } from "./queue-store";

beforeEach(() => {
    useQueueStore.getState().clearAll();
});

describe("queue store", () => {
    it("enqueues in FIFO order and returns the item id", () => {
        const store = useQueueStore.getState();
        const firstId = store.enqueue("t1", { text: "one" });
        const secondId = store.enqueue("t1", { text: "two" });

        expect(firstId).toBeTruthy();
        expect(secondId).not.toBe(firstId);
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["one", "two"],
        );
        expect(useQueueStore.getState().byThread.t1?.[0]?.id).toBe(firstId);
    });

    it("takeNext shifts FIFO and returns undefined when empty", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "one" });
        store.enqueue("t1", { text: "two" });

        expect(store.takeNext("t1")?.text).toBe("one");
        expect(store.takeNext("t1")?.text).toBe("two");
        expect(store.takeNext("t1")).toBeUndefined();
        expect(useQueueStore.getState().byThread.t1).toBeUndefined();
        expect(store.takeNext("missing")).toBeUndefined();
    });

    it("removeItem drops only the named item", () => {
        const store = useQueueStore.getState();
        const firstId = store.enqueue("t1", { text: "one" });
        store.enqueue("t1", { text: "two" });

        store.removeItem("t1", firstId);

        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["two"],
        );
        store.removeItem("t1", "nope");
        expect(useQueueStore.getState().byThread.t1).toHaveLength(1);
    });

    it("clearThread clears one thread and leaves others intact", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "one" });
        store.enqueue("t2", { text: "other" });

        store.clearThread("t1");

        expect(useQueueStore.getState().byThread.t1).toBeUndefined();
        expect(useQueueStore.getState().byThread.t2?.map((i) => i.text)).toEqual(
            ["other"],
        );
    });

    it("keeps threads isolated from each other", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "one" });
        store.enqueue("t2", { text: "other" });

        expect(store.takeNext("t1")?.text).toBe("one");

        expect(useQueueStore.getState().byThread.t1).toBeUndefined();
        expect(useQueueStore.getState().byThread.t2?.map((i) => i.text)).toEqual(
            ["other"],
        );
    });

    it("takeNext skips steer bubbles and leaves them queued", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "steered", steer: true, steerId: "srv-1" });
        store.enqueue("t1", { text: "local" });

        expect(store.takeNext("t1")?.text).toBe("local");
        // A queue holding only steer bubbles drains nothing.
        expect(store.takeNext("t1")).toBeUndefined();
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["steered"],
        );
    });

    it("dropSteerByIds removes only matching steer bubbles", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "a", steer: true, steerId: "srv-1" });
        store.enqueue("t1", { text: "plain" });
        store.enqueue("t1", { text: "b", steer: true, steerId: "srv-2" });

        store.dropSteerByIds("t1", ["srv-2", "srv-missing"]);

        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["a", "plain"],
        );
        // A drop addressed to an unknown thread falls back to the thread
        // actually holding the bubble (draft-vs-session key mismatch).
        store.dropSteerByIds("missing", ["srv-1"]);
        store.dropSteerByIds("t1", []);
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["plain"],
        );
    });

    it("dropSteerPending removes the first count steer bubbles in order, keeping locals and later steers", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "plain-1" });
        store.enqueue("t1", { text: "s1", steer: true, steerId: "srv-1" });
        store.enqueue("t1", { text: "plain-2" });
        store.enqueue("t1", { text: "s2", steer: true, steerId: "srv-2" });
        store.enqueue("t1", { text: "s3", steer: true, steerId: "srv-3" });

        store.dropSteerPending("t1", 2);

        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["plain-1", "plain-2", "s3"],
        );
        // Over-dropping just removes what is left; zero is a no-op.
        store.dropSteerPending("t1", 0);
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["plain-1", "plain-2", "s3"],
        );
        store.dropSteerPending("t1", 99);
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["plain-1", "plain-2"],
        );
    });

    it("dropSteer falls back to other threads when the addressed thread has none", () => {
        const store = useQueueStore.getState();
        store.enqueue("draft", { text: "s1", steer: true, steerId: "srv-1" });
        store.enqueue("t1", { text: "plain" });

        store.dropSteerByIds("t1", ["srv-1"]);
        expect(useQueueStore.getState().byThread.draft).toBeUndefined();

        store.enqueue("draft", { text: "s2", steer: true, steerId: "srv-2" });
        store.dropSteerPending("t1", 1);
        expect(useQueueStore.getState().byThread.draft).toBeUndefined();
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["plain"],
        );
    });

    it("swallows a steer bubble whose delivery arrived before it was enqueued", () => {
        const store = useQueueStore.getState();
        // Frame beats the POST response: count-based delivery first.
        store.dropSteerPending("t1", 1);
        store.enqueue("t1", { text: "late", steer: true, steerId: "srv-1" });
        expect(useQueueStore.getState().byThread.t1).toBeUndefined();
        // Credit is spent; the next steer badge renders normally.
        store.enqueue("t1", { text: "next", steer: true, steerId: "srv-2" });
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["next"],
        );

        // Same race along the id path (wake frames carry inbox ids).
        store.dropSteerByIds("t1", ["srv-9"]);
        store.enqueue("t1", { text: "late-id", steer: true, steerId: "srv-9" });
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["next"],
        );
        // Existing steer bubble is dropped by a count delivery, no credit left.
        store.dropSteerPending("t1", 1);
        expect(useQueueStore.getState().byThread.t1).toBeUndefined();
        // Credit only affects steer enqueues, never plain queued messages.
        store.dropSteerPending("t1", 1);
        store.enqueue("t1", { text: "plain" });
        expect(useQueueStore.getState().byThread.t1?.map((i) => i.text)).toEqual(
            ["plain"],
        );
    });

    it("clearAll empties every thread", () => {
        const store = useQueueStore.getState();
        store.enqueue("t1", { text: "one" });
        store.enqueue("t2", { text: "other" });

        store.clearAll();

        expect(useQueueStore.getState().byThread).toEqual({});
    });
});
