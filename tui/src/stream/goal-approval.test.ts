/** Goal-round approval tailing: the server emits `state: active` per round and
 *  `data-nova-approval-required` on the turn stream. A tail (resume) must
 *  carry the approval into the dialog, and a round that starts while the
 *  previous tail is still draining must be tailed rather than swallowed by a
 *  stale own-active token. Own turns keep swallowing their start echo. */
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { useApprovalStore } from "../stores/approval-store.ts";
import {
    getChatState,
    sliceForSession,
    useChatStore,
} from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import {
    consumeOwnActive,
    resumeChatStream,
    runChatStream,
    setStreamTransportForTest,
} from "./chat-stream.ts";
import { handleFrame } from "./session-events.ts";

function setupTab(sessionId: string): string {
    const tab = useTabStore.getState().create({ sessionId });
    useChatStore.getState().activate(tab.id, null);
    useTabStore.getState().select(tab.id);
    return tab.id;
}

async function waitFor(ready: () => boolean, label: string): Promise<void> {
    const deadline = Date.now() + 2000;
    while (!ready()) {
        if (Date.now() > deadline) throw new Error(`timed out: ${label}`);
        await new Promise((resolve) => setTimeout(resolve, 5));
    }
}

let originalFetch = globalThis.fetch;

beforeEach(() => {
    useApprovalStore.setState({ pending: null, queue: [] });
    // runTurn fires resolveProject + session-stats fetches on every turn.
    // Answer them from a mock so the test never touches the network: a real
    // refused connection settles on a later macrotask, and the rerun half of
    // refreshSessionStats can then fire inside another file's fetch mock.
    originalFetch = globalThis.fetch;
    globalThis.fetch = (async () =>
        new Response("{}", { status: 500 })) as unknown as typeof fetch;
});

afterEach(() => {
    setStreamTransportForTest(null);
    globalThis.fetch = originalFetch;
    useApprovalStore.setState({ pending: null, queue: [] });
    consumeOwnActive("goal-appr-1");
    consumeOwnActive("goal-appr-2");
    consumeOwnActive("goal-appr-3");
    const ids = useTabStore.getState().tabs.map((tab) => tab.id);
    if (ids.length > 0) {
        useTabStore.getState().removeTabs(ids);
    }
    useChatStore.getState().reset();
    useChatStore.setState({
        sessionId: null,
        isStreaming: false,
        messages: [],
        queuedRuns: [],
    });
});

describe("goal-round approval tailing", () => {
    test("an approval frame on a tailed round lands in the store with its tab badge", async () => {
        setupTab("goal-appr-1");
        let release!: () => void;
        const gate = new Promise<void>((resolve) => {
            release = resolve;
        });
        setStreamTransportForTest(async (options) => {
            options.onEvent({
                type: "data-nova-approval-required",
                data: {
                    sessionId: "goal-appr-1",
                    requestId: "r-goal-1",
                    command: "rm -rf /tmp/x",
                    toolCallId: "t1",
                    dangerous: true,
                },
            });
            // The server holds the stream open while the approval pends, so
            // the turn teardown (which clears its own stale approval) must
            // not run before the assertions below.
            await gate;
        });

        const tailed = resumeChatStream("goal-appr-1");
        await waitFor(
            () =>
                useApprovalStore.getState().pending?.requestId === "r-goal-1",
            "approval stored",
        );

        const pending = useApprovalStore.getState().pending;
        expect(pending?.sessionId).toBe("goal-appr-1");
        expect(pending?.command).toBe("rm -rf /tmp/x");
        // BottomDock renders ApprovalDialog exactly when the pending session
        // is the viewed one, so the dialog can resolve it.
        expect(getChatState().sessionId).toBe("goal-appr-1");
        const tab = useTabStore
            .getState()
            .tabs.find((item) => item.sessionId === "goal-appr-1");
        expect(tab?.attention).toBe("approval");

        release();
        await tailed;
    });

    test("a round starting while the tail drains is tailed, not swallowed", async () => {
        setupTab("goal-appr-2");
        let release!: () => void;
        const gate = new Promise<void>((resolve) => {
            release = resolve;
        });
        const resumes: unknown[] = [];
        setStreamTransportForTest(async (options) => {
            resumes.push(options.resumeFromSequence ?? null);
            if (resumes.length === 1) {
                // A fresh tail replays the buffered session frame for the
                // session it already follows; that replay must not re-arm the
                // own-active token, or the event below is consumed as "ours".
                options.onEvent({
                    type: "data-nova-session",
                    data: { sessionId: "goal-appr-2" },
                });
                await gate;
            }
        });

        const first = resumeChatStream("goal-appr-2");
        await waitFor(
            () => sliceForSession("goal-appr-2").isStreaming,
            "tail streaming",
        );
        // The next goal round goes active while the previous tail drains.
        handleFrame({
            type: "state",
            session_id: "goal-appr-2",
            state: "active",
        });
        release();
        await first;
        // The draining run's cleanup re-tails the parked round.
        await waitFor(() => resumes.length === 2, "parked round retailed");
        // Let the retailed round settle too: its teardown fires fetches that
        // must not leak into the next test file's fetch mock.
        await waitFor(
            () => !sliceForSession("goal-appr-2").isStreaming,
            "retailed round settled",
        );
        expect(consumeOwnActive("goal-appr-2")).toBe(false);
    });

    test("an own turn still swallows its start echo", async () => {
        setupTab("goal-appr-3");
        let starts = 0;
        setStreamTransportForTest(async () => {
            starts += 1;
        });
        const turn = runChatStream({ message: "hi" });
        await waitFor(
            () => sliceForSession("goal-appr-3").isStreaming,
            "own turn streaming",
        );
        handleFrame({
            type: "state",
            session_id: "goal-appr-3",
            state: "active",
        });
        await turn;
        expect(starts).toBe(1);
    });
});
