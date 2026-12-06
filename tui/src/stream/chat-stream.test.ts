import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { useChatStore } from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import {
    enqueueChatStream,
    requestInterrupt,
    resetInterruptGuardForTest,
    runChatStream,
    setInterruptTransportForTest,
    setStreamTransportForTest,
} from "./chat-stream.ts";

let calls = 0;

beforeEach(() => {
    calls = 0;
    resetInterruptGuardForTest();
    setInterruptTransportForTest(null);
    useToastStore.setState({ message: null });
});

afterEach(() => {
    setInterruptTransportForTest(null);
    setStreamTransportForTest(null);
    useChatStore.setState({
        sessionId: null,
        isStreaming: false,
        messages: [],
        queuedRuns: [],
    });
});

function stubInterrupt(outcome: boolean | null): void {
    setInterruptTransportForTest(async () => {
        calls += 1;
        return outcome;
    });
}

function streamingAs(sessionId: string): void {
    useChatStore.setState({ sessionId, isStreaming: true });
}

describe("requestInterrupt", () => {
    test("two immediate calls produce one fetch", async () => {
        streamingAs("s1");
        stubInterrupt(true);
        await Promise.all([requestInterrupt(), requestInterrupt()]);
        expect(calls).toBe(1);
    });

    test("no-op when not streaming", async () => {
        stubInterrupt(true);
        await requestInterrupt();
        expect(calls).toBe(0);
    });

    test("false outcome toasts nothing-to-cancel", async () => {
        streamingAs("s1");
        stubInterrupt(false);
        await requestInterrupt();
        expect(calls).toBe(1);
        expect(useToastStore.getState().message).toContain("already ended");
    });

    test("null outcome toasts unreachable", async () => {
        streamingAs("s1");
        stubInterrupt(null);
        await requestInterrupt();
        expect(useToastStore.getState().message).toContain("Could not reach");
    });

    test("true outcome shows no toast", async () => {
        streamingAs("s1");
        stubInterrupt(true);
        await requestInterrupt();
        expect(useToastStore.getState().message).toBeNull();
    });
});

describe("queued turns", () => {
    function userTexts(): string[] {
        return useChatStore
            .getState()
            .messages.filter((message) => message.role === "user")
            .map((message) => {
                const part = message.parts[0];
                return part?.type === "text" ? part.text : "";
            });
    }

    async function waitFor(
        ready: () => boolean,
        label: string,
    ): Promise<void> {
        const deadline = Date.now() + 5000;
        while (!ready()) {
            if (Date.now() > deadline) throw new Error(`timed out: ${label}`);
            await new Promise((resolve) => setTimeout(resolve, 5));
        }
    }

    test("queued messages send in order after the running turn", async () => {
        const tabs = useTabStore.getState();
        let tabId = tabs.activeId;
        let created = false;
        if (!tabId) {
            const tab = tabs.create();
            useChatStore.getState().activate(tab.id, null);
            tabs.select(tab.id);
            tabId = tab.id;
            created = true;
        }
        useChatStore.setState({
            messages: [],
            sessionId: null,
            isStreaming: false,
            queuedRuns: [],
        });
        try {
            const seen: string[] = [];
            let releaseFirst!: () => void;
            const firstGate = new Promise<void>((resolve) => {
                releaseFirst = resolve;
            });
            setStreamTransportForTest(async (options) => {
                seen.push(options.message);
                if (options.message === "first") {
                    await firstGate;
                }
            });
            void runChatStream({ message: "first" });
            await waitFor(() => seen.length === 1, "first turn started");
            enqueueChatStream({ message: "second" });
            enqueueChatStream({ message: "third" });
            expect(seen).toEqual(["first"]);
            expect(userTexts()).toEqual(["first"]);
            releaseFirst();
            await waitFor(() => seen.length === 3, "queued turns started");
            await waitFor(
                () => !useChatStore.getState().isStreaming,
                "all turns finished",
            );
            expect(seen).toEqual(["first", "second", "third"]);
            expect(userTexts()).toEqual(["first", "second", "third"]);
            expect(useChatStore.getState().queuedRuns).toEqual([]);
        } finally {
            setStreamTransportForTest(null);
            useChatStore.setState({
                messages: [],
                sessionId: null,
                isStreaming: false,
                queuedRuns: [],
            });
            if (created && tabId) useTabStore.getState().removeTabs([tabId]);
        }
    });
});

