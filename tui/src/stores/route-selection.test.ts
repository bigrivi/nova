import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import { useChatStore } from "./chat-store.ts";
import { useTabStore } from "./tab-store.ts";

const EMPTY = {
    messages: [],
    sessionId: null,
    isStreaming: false,
    provider: "",
    model: "",
    reasoningEffort: "",
    agentKey: "main",
    agentName: "Nova",
    queuedRuns: [],
    byId: {},
};

beforeEach(() => {
    useTabStore.getState().reset();
    useChatStore.setState({ ...EMPTY });
});

afterEach(() => {
    useTabStore.getState().reset();
    useChatStore.setState({ ...EMPTY });
});

describe("route selection", () => {
    test("picking a model on an existing session tab survives the next write", () => {
        const tab = useTabStore.getState().create({
            sessionId: "s1",
            title: "Chat",
        });
        useTabStore.getState().select(tab.id);
        useChatStore.getState().activate(tab.id, null, "s1");
        // The session carried an old route (as restored by openSession).
        useChatStore
            .getState()
            .setRoute({ provider: "opencode-go", model: "hungerg-free" }, tab.id, "s1");
        expect(useChatStore.getState().model).toBe("hungerg-free");

        // The picker switches the active tab's route.
        useChatStore.getState().setRoute({
            provider: "oc2api",
            model: "deepseek-v4.1-flash-free",
        });
        expect(useChatStore.getState().model).toBe("deepseek-v4.1-flash-free");

        // Sending writes the slice; it must not bring the old model back.
        useChatStore
            .getState()
            .addUserMessage("hello", undefined, tab.id, "s1");
        expect(useChatStore.getState().provider).toBe("oc2api");
        expect(useChatStore.getState().model).toBe("deepseek-v4.1-flash-free");
    });

    test("a draft keeps the picked route across the first send", () => {
        const tab = useTabStore.getState().create();
        useTabStore.getState().select(tab.id);
        useChatStore.getState().activate(tab.id, null, null);
        useChatStore.getState().setRoute({
            provider: "oc2api",
            model: "deepseek-v4.1-flash-free",
            reasoningEffort: "high",
        });
        useChatStore.getState().addUserMessage("hello", undefined, tab.id, null);
        expect(useChatStore.getState().model).toBe("deepseek-v4.1-flash-free");
        expect(useChatStore.getState().reasoningEffort).toBe("high");
    });

    test("setAgent updates the active tab slice and the top level", () => {
        const tab = useTabStore.getState().create({ sessionId: "s2" });
        useTabStore.getState().select(tab.id);
        useChatStore.getState().activate(tab.id, null, "s2");
        useChatStore.getState().setAgent("coder", "Coder");
        const slice = useChatStore.getState().byId["s2"];
        expect(slice?.agentKey).toBe("coder");
        expect(useChatStore.getState().agentName).toBe("Coder");
    });
});
