import { beforeEach, describe, expect, test } from "bun:test";

import { COMMANDS } from "../commands.ts";
import { dispatchCommand } from "../commands/dispatch.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore, type Screen } from "../stores/screen-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import { btwOpenSession } from "./btw.ts";

beforeEach(() => {
    useScreenStore.setState({ current: null });
    useChatStore.setState({ sessionId: null });
    useToastStore.getState().hide();
});

describe("btwOpenSession", () => {
    test("empty args do not open a screen", () => {
        expect(btwOpenSession("   ", { sessionId: "s1" })).toContain("/btw");
        expect(useScreenStore.getState().current).toBeNull();
    });

    test("without a session it reports instead of opening", () => {
        const notice = btwOpenSession("why?", { sessionId: null });
        expect(notice).toContain("No open session");
        expect(useScreenStore.getState().current).toBeNull();
    });

    test("with a session it opens the btw screen with the question", () => {
        const opened: Screen[] = [];
        const notice = btwOpenSession("  why three?  ", {
            sessionId: "s1",
            openScreen: (screen) => opened.push(screen),
        });
        expect(notice).toBe("");
        expect(opened).toEqual([{ kind: "btw", question: "why three?" }]);
    });
});

describe("btw command", () => {
    test("is in the command table", () => {
        const spec = COMMANDS.find((cmd) => cmd.id === "btw");
        expect(spec?.usage).toBe("/btw <question>");
    });

    test("dispatch opens the screen for the open session", () => {
        useChatStore.setState({ sessionId: "s1" });
        dispatchCommand("btw", "why three?", { onExit: () => {} });
        expect(useScreenStore.getState().current).toEqual({
            kind: "btw",
            question: "why three?",
        });
    });

    test("dispatch toasts usage when no question is given", () => {
        useChatStore.setState({ sessionId: "s1" });
        dispatchCommand("btw", "", { onExit: () => {} });
        expect(useScreenStore.getState().current).toBeNull();
        expect(useToastStore.getState().message).toContain("/btw");
    });
});
