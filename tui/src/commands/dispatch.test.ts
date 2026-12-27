import { describe, expect, test } from "bun:test";

import { dispatchCommand } from "./dispatch.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore, type Screen } from "../stores/screen-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useToastStore } from "../stores/toast-store.ts";

function makeCtx() {
    const state = { exited: 0 };
    return { state, ctx: { onExit: () => { state.exited += 1; } } };
}

const SCREEN_COMMANDS: [string, Screen["kind"]][] = [
    ["sessions", "sessions"],
    ["connect", "connect-provider"],
    ["models", "models"],
    ["agents", "agents"],
    ["create-agent", "create-agent"],
    ["delete-agent", "delete-agent"],
    ["themes", "theme"],
    ["permissions", "permissions"],
    ["rewind", "rewind"],
    ["edit", "edit"],
    ["tasks", "tasks"],
    ["diff", "diff"],
    ["review", "review"],
    ["pr-comments", "pr-comments"],
    ["commit", "commit"],
    ["mcp", "mcp"],
    ["memory", "memory"],
];

describe("dispatchCommand", () => {
    test("opens the screen a command asks for", () => {
        useChatStore.setState({ sessionId: "s1" });
        for (const [id, kind] of SCREEN_COMMANDS) {
            dispatchCommand(id, "", { onExit: () => {} });
            expect(useScreenStore.getState().current?.kind).toBe(kind);
        }
        useChatStore.setState({ sessionId: null });
    });

    test("pr-comments without a session toasts instead of opening", () => {
        useChatStore.setState({ sessionId: null });
        useScreenStore.setState({ current: null });
        dispatchCommand("pr-comments", "", { onExit: () => {} });
        expect(useScreenStore.getState().current).toBeNull();
        expect(useToastStore.getState().message).toContain("No open session");
    });

    test("an unknown id reports a toast instead of failing silently", () => {
        useScreenStore.setState({ current: null });
        useToastStore.getState().hide();
        const { state, ctx } = makeCtx();
        dispatchCommand("install-skill", "", ctx);
        expect(useScreenStore.getState().current).toBeNull();
        expect(useToastStore.getState().message).toContain(
            "Unknown command /install-skill",
        );
        expect(state.exited).toBe(0);
    });

    test("resolves command aliases before dispatch", () => {
        const { state, ctx } = makeCtx();
        dispatchCommand("q", "", ctx);
        expect(state.exited).toBe(1);
    });

    test("opens the help screen", () => {
        useScreenStore.setState({ current: null });
        dispatchCommand("help", "", { onExit: () => {} });
        expect(useScreenStore.getState().current?.kind).toBe("help");
    });

    test("exits on quit and exit", () => {
        const { state, ctx } = makeCtx();
        dispatchCommand("quit", "", ctx);
        dispatchCommand("exit", "", ctx);
        expect(state.exited).toBe(2);
    });

    test("warns when there is no closed tab to reopen", () => {
        useTabStore.setState({ closed: [], enabled: true });
        const { ctx } = makeCtx();
        dispatchCommand("reopen", "", ctx);
        expect(useToastStore.getState().message).toContain(
            "No closed tab to reopen",
        );
    });

    test("the tabs command switches the strip on and off", () => {
        useTabStore.setState({ enabled: true });
        const { ctx } = makeCtx();

        dispatchCommand("tabs", "", ctx);
        expect(useTabStore.getState().enabled).toBe(false);

        dispatchCommand("tabs", "on", ctx);
        expect(useTabStore.getState().enabled).toBe(true);

        dispatchCommand("tabs", "off", ctx);
        expect(useTabStore.getState().enabled).toBe(false);
    });

    test("closing and reopening are refused while the strip is hidden", () => {
        useTabStore.setState({ enabled: false, closed: [] });
        const { ctx } = makeCtx();

        dispatchCommand("close", "", ctx);
        dispatchCommand("reopen", "", ctx);
        expect(useToastStore.getState().message).toContain(
            "Session tabs are off",
        );
    });
});
