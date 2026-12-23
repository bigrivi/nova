import { beforeEach, describe, expect, it } from "vitest";

import { useApprovalStore, type ApprovalPending } from "./approval-store";

const ghost = (sessionId: string, requestId = "req-1"): ApprovalPending => ({
    sessionId,
    requestId,
    command: "rm -rf /tmp/x",
    description: "delete",
    toolName: "shell",
    rememberable: true,
    family: "rm *",
    scriptScoped: false,
    dangerous: false,
    workspace: "",
    target: "",
});

beforeEach(() => {
    useApprovalStore.setState({ pending: null, pendingBySession: {} });
});

describe("approval pending lifecycle", () => {
    it("surfaces a request for its session", () => {
        const store = useApprovalStore.getState();
        store.setPendingForSession("a", ghost("a"));
        store.setPending(ghost("a"));

        expect(useApprovalStore.getState().pending?.requestId).toBe("req-1");
    });

    it("does not resurrect an answered approval on the single-client return", () => {
        // The reported bug: approve on session A, navigate away, come back, and
        // the dialog reappears (then 404s). Clearing per-session on resolve is
        // what makes syncPendingToSession return nothing on the way back.
        const store = useApprovalStore.getState();
        store.setPendingForSession("a", ghost("a"));
        store.setPending(ghost("a"));

        store.clearPendingForSession("a"); // user answered

        store.syncPendingToSession("b"); // navigate to another thread
        store.syncPendingToSession("a"); // return to A
        expect(useApprovalStore.getState().pending).toBeNull();
    });

    it("queues a second concurrent request behind the visible one and promotes it on answer", () => {
        const store = useApprovalStore.getState();
        store.setPendingForSession("a", ghost("a", "req-1"));
        store.setPending(ghost("a", "req-1"));
        store.setPendingForSession("a", ghost("a", "req-2"));
        store.setPending(ghost("a", "req-2"));

        // The first prompt stays on screen; the second waits in the queue.
        expect(useApprovalStore.getState().pending?.requestId).toBe("req-1");
        expect(useApprovalStore.getState().pendingBySession["a"]).toHaveLength(2);

        store.clearPendingForSession("a", "req-1");

        expect(useApprovalStore.getState().pending?.requestId).toBe("req-2");
        store.clearPendingForSession("a", "req-2");
        expect(useApprovalStore.getState().pending).toBeNull();
    });

    it("keeps other sessions' prompts when one is cleared", () => {
        const store = useApprovalStore.getState();
        store.setPendingForSession("a", ghost("a"));
        store.setPendingForSession("b", ghost("b"));

        store.clearPendingForSession("a");

        store.syncPendingToSession("b");
        expect(useApprovalStore.getState().pending?.sessionId).toBe("b");
        store.syncPendingToSession("a");
        expect(useApprovalStore.getState().pending).toBeNull();
    });
});
