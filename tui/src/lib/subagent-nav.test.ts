/** In-tab subagent views: push the parent, show the child, climb back out. */
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import type { NovaTask } from "../api/types.ts";
import { useChatStore, sliceForSession } from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useSubagentPanelStore } from "../stores/subagent-panel-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import {
    exitSubagentView,
    openSubagentView,
    resetViewEscapeForTest,
    tryHandleViewEscape,
} from "./subagent-nav.ts";

const originalFetch = globalThis.fetch;

function json(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "content-type": "application/json" },
    });
}

function stubBackend(): void {
    globalThis.fetch = (async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/messages?") || url.endsWith("/messages")) {
            return json({ items: [], cursor: { previous: null, next: null } });
        }
        if (url.includes("/api/agents/")) {
            return json({ key: "coder", name: "Coder" });
        }
        return json({}, 404);
    }) as typeof fetch;
}

function task(overrides: Partial<NovaTask> = {}): NovaTask {
    return {
        task_id: "t1",
        kind: "subagent",
        session_id: "parent",
        label: "delegate: build it",
        status: "running",
        background: true,
        created_at_ms: 0,
        started_at_ms: 0,
        finished_at_ms: null,
        timeout_seconds: null,
        exit_code: null,
        output_bytes: 0,
        output_truncated: false,
        result: "",
        error: null,
        progress: null,
        progress_message: null,
        last_activity_at_ms: null,
        metadata: { child_session_id: "child-1", target: "coder" },
        ...overrides,
    };
}

beforeEach(() => {
    stubBackend();
    useTabStore.getState().reset();
    useChatStore.setState({
        messages: [],
        sessionId: null,
        isStreaming: false,
        provider: "",
        model: "",
        reasoningEffort: "",
        agentKey: "main",
        agentName: "Main",
        byId: {},
    });
    useSubagentPanelStore.setState({
        open: false,
        selected: 0,
        activeOnly: true,
        entries: [],
    });
    useToastStore.setState({ message: null });
    resetViewEscapeForTest();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    useTabStore.getState().reset();
    resetViewEscapeForTest();
});

function parentTab() {
    const tab = useTabStore
        .getState()
        .create({ sessionId: "parent", title: "Parent" });
    useTabStore.getState().select(tab.id);
    return tab;
}

describe("openSubagentView", () => {
    test("pushes the parent and shows the child session", async () => {
        const tab = parentTab();
        useSubagentPanelStore.getState().openPanel();

        await openSubagentView(task());

        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.sessionId).toBe("child-1");
        expect(stored.viewStack).toEqual([
            { sessionId: "parent", agentKey: "main", title: "Parent" },
        ]);
        expect(useSubagentPanelStore.getState().open).toBe(false);
        // The child runs as its own agent after the open.
        expect(sliceForSession("child-1").agentKey).toBe("coder");
        expect(tab.id).toBe(stored.id);
    });

    test("a task without a child session toasts and leaves the tab alone", async () => {
        parentTab();

        await openSubagentView(task({ metadata: {} }));

        expect(useToastStore.getState().message).toContain(
            "Subagent session not ready yet",
        );
        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.sessionId).toBe("parent");
        expect(stored.viewStack).toEqual([]);
    });

    test("opening the session already shown just closes the panel", async () => {
        parentTab();
        useSubagentPanelStore.getState().openPanel();

        await openSubagentView(
            task({ metadata: { child_session_id: "parent" } }),
        );

        expect(useSubagentPanelStore.getState().open).toBe(false);
        expect(useTabStore.getState().tabs[0]!.viewStack).toEqual([]);
    });
});

describe("exitSubagentView", () => {
    test("pops the stack and restores the parent title", async () => {
        const tab = parentTab();
        await openSubagentView(task());
        expect(useTabStore.getState().tabs[0]!.sessionId).toBe("child-1");

        expect(await exitSubagentView(tab.id)).toBe(true);

        const stored = useTabStore.getState().tabs[0]!;
        expect(stored.sessionId).toBe("parent");
        expect(stored.viewStack).toEqual([]);
        expect(stored.title).toBe("Parent");
    });

    test("returning to a parent marked streaming without a local reader reloads its history", async () => {
        const tab = parentTab();
        await openSubagentView(task());

        // The parent slice is frozen mid-turn (a server-only wake): flagged
        // streaming, but no local reader owns it, so the return must reload
        // history instead of trusting the stale snapshot.
        const stale = {
            id: "stale",
            role: "user" as const,
            parts: [{ type: "text" as const, text: "stale snapshot" }],
            status: "done" as const,
        };
        useChatStore.setState((state) => ({
            byId: {
                ...state.byId,
                parent: {
                    ...sliceForSession("parent"),
                    isStreaming: true,
                    messages: [stale],
                },
            },
        }));
        globalThis.fetch = (async (input: RequestInfo | URL) => {
            const url = String(input);
            if (url.includes("/messages?") || url.endsWith("/messages")) {
                return json({
                    items: [
                        { id: "m1", role: "user", content: "fresh parent history" },
                    ],
                    cursor: { previous: null, next: null },
                });
            }
            if (url.includes("/api/agents/")) {
                return json({ key: "main", name: "Main" });
            }
            return json({}, 404);
        }) as typeof fetch;

        expect(await exitSubagentView(tab.id)).toBe(true);

        const state = useChatStore.getState();
        expect(state.sessionId).toBe("parent");
        const texts = state.messages.flatMap((message) =>
            message.parts.flatMap((part) =>
                part.type === "text" ? [part.text] : [],
            ),
        );
        expect(texts).toContain("fresh parent history");
        expect(texts).not.toContain("stale snapshot");
    });

    test("an empty stack exits false and changes nothing", async () => {
        const tab = parentTab();

        expect(await exitSubagentView(tab.id)).toBe(false);
        expect(useTabStore.getState().tabs[0]!.sessionId).toBe("parent");
    });
});

describe("tryHandleViewEscape", () => {
    test("an open panel closes before the stack is touched", () => {
        const tab = parentTab();
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "parent", agentKey: "main", title: "Parent" },
            "child-1",
        );
        useSubagentPanelStore.getState().openPanel();

        expect(tryHandleViewEscape()).toBe(true);
        expect(useSubagentPanelStore.getState().open).toBe(false);
        expect(useTabStore.getState().tabs[0]!.viewStack).toHaveLength(1);
    });

    test("a streaming view is left to the interrupt path", () => {
        const tab = parentTab();
        useTabStore.getState().pushView(
            tab.id,
            { sessionId: "parent", agentKey: "main", title: "Parent" },
            "child-1",
        );
        useChatStore.setState((state) => ({
            byId: {
                ...state.byId,
                "child-1": { ...sliceForSession("child-1"), isStreaming: true },
            },
        }));

        expect(tryHandleViewEscape()).toBe(false);
        expect(useTabStore.getState().tabs[0]!.viewStack).toHaveLength(1);
    });

    test("an idle view pops, and a second press within 500ms is a single pop", async () => {
        parentTab();
        await openSubagentView(task());

        expect(tryHandleViewEscape()).toBe(true);
        // The pop is async; the stack entry is already removed synchronously.
        expect(useTabStore.getState().tabs[0]!.viewStack).toHaveLength(0);
        // Same keypress arriving on the second listener: handled, not doubled.
        expect(tryHandleViewEscape()).toBe(true);
        expect(useTabStore.getState().tabs[0]!.viewStack).toHaveLength(0);
    });

    test("with no panel and no stack there is nothing to handle", () => {
        parentTab();
        resetViewEscapeForTest();
        expect(tryHandleViewEscape()).toBe(false);
    });
});
