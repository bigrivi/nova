import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import {
    NEW_TAB_TITLE,
    sessionSequence,
    setSessionSequence,
    useTabStore,
} from "./tab-store.ts";

beforeEach(() => {
    useTabStore.getState().reset();
});

afterEach(() => {
    useTabStore.getState().reset();
});

describe("tab store", () => {
    test("creates a draft with a stable id", () => {
        const tab = useTabStore.getState().create();
        expect(tab.id).toStartWith("tab_");
        expect(tab.sessionId).toBeNull();
        expect(tab.title).toBe(NEW_TAB_TITLE);
        expect(useTabStore.getState().tabs).toEqual([tab]);
    });

    test("adopting a session keeps the tab identity", () => {
        const tab = useTabStore.getState().create();
        useTabStore.getState().adopt(tab.id, "s1");
        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.id).toBe(tab.id);
        expect(stored.sessionId).toBe("s1");
    });

    test("select clears the unread marker", () => {
        const first = useTabStore.getState().create();
        const second = useTabStore.getState().create();
        useTabStore.getState().select(first.id);
        useTabStore.getState().markTurnEnded(second.id, true);
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === second.id)
                ?.unread,
        ).toBe("activity");

        useTabStore.getState().select(second.id);
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === second.id)
                ?.unread,
        ).toBeNull();
    });

    test("a turn ending in the focused active tab is not unread", () => {
        const tab = useTabStore.getState().create();
        useTabStore.getState().select(tab.id);
        useTabStore.getState().markTurnEnded(tab.id, true);
        expect(useTabStore.getState().tabs[0]!.unread).toBeNull();
    });

    test("a blurred active tab keeps the completion unread", () => {
        const tab = useTabStore.getState().create();
        useTabStore.getState().select(tab.id);
        useTabStore.getState().setFocused(false);
        useTabStore.getState().markTurnEnded(tab.id, true);
        expect(useTabStore.getState().tabs[0]!.unread).toBe("activity");

        useTabStore.getState().setFocused(true);
        expect(useTabStore.getState().tabs[0]!.unread).toBeNull();
    });

    test("a failed turn is marked as error", () => {
        const first = useTabStore.getState().create();
        const second = useTabStore.getState().create();
        useTabStore.getState().select(first.id);
        useTabStore.getState().markTurnEnded(second.id, false);
        expect(
            useTabStore.getState().tabs.find((tab) => tab.id === second.id)
                ?.unread,
        ).toBe("error");
    });

    test("attention can be set and cleared", () => {
        const tab = useTabStore.getState().create();
        useTabStore.getState().setAttention(tab.id, "approval");
        expect(useTabStore.getState().tabs[0]!.attention).toBe("approval");
        useTabStore.getState().setAttention(tab.id, null);
        expect(useTabStore.getState().tabs[0]!.attention).toBeNull();
    });

    test("closing selects the right neighbour, then the left", () => {
        const first = useTabStore.getState().create();
        const second = useTabStore.getState().create();
        const third = useTabStore.getState().create();
        useTabStore.getState().select(second.id);

        expect(useTabStore.getState().close(second.id)).toBe(third.id);
        expect(useTabStore.getState().close(third.id)).toBe(first.id);
        expect(useTabStore.getState().close(first.id)).toBeNull();
    });

    test("closing a background tab leaves the active tab alone", () => {
        const first = useTabStore.getState().create();
        const second = useTabStore.getState().create();
        useTabStore.getState().select(first.id);
        expect(useTabStore.getState().close(second.id)).toBe(first.id);
        expect(useTabStore.getState().activeId).toBe(first.id);
    });

    test("reopen restores the tab at its original position", () => {
        const first = useTabStore.getState().create({ title: "first" });
        const middle = useTabStore.getState().create({ title: "middle" });
        useTabStore.getState().create({ title: "last" });
        useTabStore.getState().select(first.id);
        useTabStore.getState().close(middle.id);

        const reopened = useTabStore.getState().reopen();
        expect(reopened?.id).toBe(middle.id);
        expect(useTabStore.getState().tabs.map((tab) => tab.title)).toEqual([
            "first",
            "middle",
            "last",
        ]);
    });

    test("titles update by session id", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        useTabStore.getState().setTitle("s1", "Renamed");
        expect(
            useTabStore.getState().tabs.find((item) => item.id === tab.id)
                ?.title,
        ).toBe("Renamed");
    });

    test("the resume cursor is keyed by session and dies with its close", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        setSessionSequence("s1", 42);
        expect(sessionSequence("s1")).toBe(42);
        // Unrelated tab updates leave the cursor alone.
        useTabStore.getState().select(tab.id);
        expect(sessionSequence("s1")).toBe(42);
        // Closing the tab drops its cursor; later frames do not recreate it.
        useTabStore.getState().close(tab.id);
        expect(sessionSequence("s1")).toBe(0);
        setSessionSequence("s1", 7);
        expect(sessionSequence("s1")).toBe(0);
        // A reset clears the cursors that close left behind.
        useTabStore.getState().create({ sessionId: "s2" });
        setSessionSequence("s2", 9);
        expect(sessionSequence("s2")).toBe(9);
        useTabStore.getState().reset();
        expect(sessionSequence("s2")).toBe(0);
    });

    test("tab mode is on by default and survives a reset", () => {
        expect(useTabStore.getState().enabled).toBe(true);
        useTabStore.getState().setEnabled(false);
        expect(useTabStore.getState().enabled).toBe(false);
        useTabStore.getState().reset();
        expect(useTabStore.getState().enabled).toBe(true);
    });

    test("hydrate fills an empty store and dedupes", () => {
        useTabStore.getState().hydrate([
            { sessionId: "s1", title: "First" },
            { sessionId: "s1", title: "Duplicate" },
            { sessionId: "", title: "Draft" },
        ]);
        expect(useTabStore.getState().tabs.map((tab) => tab.sessionId)).toEqual([
            "s1",
        ]);
        expect(useTabStore.getState().tabs[0]?.title).toBe("First");
        expect(useTabStore.getState().activeId).toBeNull();
    });

    test("hydrate never clobbers an existing tab", () => {
        const existing = useTabStore.getState().create();
        useTabStore.getState().hydrate([{ sessionId: "s1", title: "First" }]);
        expect(useTabStore.getState().tabs.map((tab) => tab.id)).toEqual([
            existing.id,
        ]);
    });

    test("removeTabs drops the ids and clears a removed active tab", () => {
        const first = useTabStore.getState().create();
        const second = useTabStore.getState().create();
        useTabStore.getState().select(first.id);
        useTabStore.getState().removeTabs([first.id]);
        expect(useTabStore.getState().tabs.map((tab) => tab.id)).toEqual([
            second.id,
        ]);
        expect(useTabStore.getState().activeId).toBeNull();
    });

    test("pushView stacks the parent and shows the child session", () => {
        const tab = useTabStore
            .getState()
            .create({ sessionId: "s1", title: "Parent" });
        useTabStore.getState().select(tab.id);
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "s1", agentKey: "main", title: "Parent" },
            "child-1",
        );
        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.sessionId).toBe("child-1");
        expect(stored.title).toBe("Parent");
        expect(stored.viewStack).toEqual([
            { sessionId: "s1", agentKey: "main", title: "Parent" },
        ]);
    });

    test("pushView on a missing tab is a no-op", () => {
        useTabStore.getState().pushView(
            "nope",
            { sessionId: "s1", agentKey: "", title: "Parent" },
            "child-1",
        );
        expect(useTabStore.getState().tabs).toEqual([]);
    });

    test("popView restores the parent and returns the entry", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "s1", agentKey: "main", title: "Parent" },
            "child-1",
        );
        const entry = useTabStore.getState().popView(tab.id);
        expect(entry).toEqual({
            sessionId: "s1",
            agentKey: "main",
            title: "Parent",
        });
        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.sessionId).toBe("s1");
        expect(stored.viewStack).toEqual([]);
    });

    test("popView on an empty stack returns null and keeps the session", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        expect(useTabStore.getState().popView(tab.id)).toBeNull();
        expect(useTabStore.getState().tabs[0]!.sessionId).toBe("s1");
    });

    test("setTitle follows a parent entry buried in the stack", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "s1", agentKey: "main", title: "Parent" },
            "child-1",
        );
        useTabStore.getState().setTitle("s1", "Renamed parent");
        expect(useTabStore.getState().tabs[0]!.viewStack).toEqual([
            { sessionId: "s1", agentKey: "main", title: "Renamed parent" },
        ]);
        // The child view keeps its own title.
        expect(useTabStore.getState().tabs[0]!.title).not.toBe(
            "Renamed parent",
        );
    });

    test("closing drops the resume cursors of the whole stack", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        setSessionSequence("s1", 1);
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "s1", agentKey: "main", title: "Parent" },
            "child-1",
        );
        setSessionSequence("child-1", 2);
        useTabStore.getState().close(tab.id);
        expect(sessionSequence("s1")).toBe(0);
        expect(sessionSequence("child-1")).toBe(0);
    });

    test("removeTabs drops the cursors of the whole stack", () => {
        const tab = useTabStore.getState().create({ sessionId: "s1" });
        setSessionSequence("s1", 1);
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "s1", agentKey: "main", title: "Parent" },
            "child-1",
        );
        setSessionSequence("child-1", 2);
        useTabStore.getState().removeTabs([tab.id]);
        expect(sessionSequence("s1")).toBe(0);
        expect(sessionSequence("child-1")).toBe(0);
    });

    test("hydrate restores a saved stack and skips bad entries", () => {
        useTabStore.getState().hydrate([
            {
                sessionId: "child-1",
                title: "Child",
                viewStack: [
                    { sessionId: "s1", agentKey: "main", title: "Parent" },
                    { sessionId: "", agentKey: "", title: "" },
                    { sessionId: "child-1", agentKey: "", title: "Self" },
                ],
            },
        ]);
        expect(useTabStore.getState().tabs[0]!.viewStack).toEqual([
            { sessionId: "s1", agentKey: "main", title: "Parent" },
        ]);
    });
});
