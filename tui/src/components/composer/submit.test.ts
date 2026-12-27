import { afterEach, beforeEach, expect, mock, test } from "bun:test";
import type { TextareaRenderable } from "@opentui/core";

const sent: { message: string; displayText?: string }[] = [];
const edits: { id: string; text: string }[] = [];
const steerBodies: { message: string; display_text?: string }[] = [];

const realFetch = globalThis.fetch;
beforeEach(() => {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = input instanceof URL ? input.href : String(input);
        if (url.endsWith("/steer")) {
            steerBodies.push(
                init?.body ? JSON.parse(String(init.body)) : { message: "" },
            );
            return new Response(JSON.stringify({ item_id: "steer-1" }), {
                headers: { "content-type": "application/json" },
            });
        }
        return realFetch(input, init);
    }) as typeof fetch;
});

afterEach(() => {
    globalThis.fetch = realFetch;
    sent.length = 0;
    edits.length = 0;
    steerBodies.length = 0;
    clearPastes();
});

// Same process-wide stub pattern as the other composer suites.
mock.module("../../stream/chat-stream.ts", () => ({
    runChatStream: async (options: { message: string; displayText?: string }) => {
        sent.push(options);
    },
    editAndResend: async (id: string, text: string) => {
        edits.push({ id, text });
    },
    requestInterrupt: async () => {},
    abortTabStream: () => {},
    hasTabStream: () => false,
    resumeChatStream: async () => {},
    submitGoalTurn: async () => {},
    enqueueChatStream: () => "",
    submitAskAnswers: async () => {},
    submitAskCancel: async () => {},
    regenerateLastAnswer: async () => {},
    consumeOwnActive: () => false,
    parkTail: () => {},
    formatAskAnswers: () => "",
    setInterruptTransportForTest: () => {},
    resetInterruptGuardForTest: () => {},
    setStreamTransportForTest: () => {},
    interruptChat: async () => {},
}));

const { submitComposer } = await import("./submit.ts");
const { clearPastes, registerPaste } = await import(
    "../../lib/paste-collapse.ts"
);
import type { SubmitComposerOptions } from "./submit.ts";
const { useChatStore } = await import("../../stores/chat-store.ts");
const { useToastStore } = await import("../../stores/toast-store.ts");

function optionsFor(
    value: string,
    overrides: Partial<SubmitComposerOptions> = {},
): SubmitComposerOptions {
    return {
        textarea: { plainText: value } as unknown as TextareaRenderable,
        editingMessageId: null,
        isStreaming: false,
        attachments: [],
        mentions: [],
        subagents: [],
        suggestions: [],
        selectedIndex: 0,
        acceptMention: () => false,
        clearComposer: () => {},
        clearAttachments: () => {},
        onCommand: () => {},
        ...overrides,
    };
}

test("!echo hi runs locally, clears first, then sends the result with the typed line as display", async () => {
    const order: string[] = [];
    await submitComposer(
        optionsFor("!echo hi", {
            clearComposer: () => {
                order.push("clear");
            },
            runLocal: async (command) => {
                order.push(`run:${command}`);
                return { stdout: "hi\n", stderr: "", exitCode: 0, truncated: false };
            },
        }),
    );
    expect(order).toEqual(["clear", "run:echo hi"]);
    expect(sent).toHaveLength(1);
    expect(sent[0]!.message).toContain("Ran shell command `echo hi` (exit 0):\n\nhi");
    expect(sent[0]!.displayText).toBe("!echo hi");
});

test("!= and a bare ! are ordinary messages, not shell commands", async () => {
    let ran = false;
    const runLocal = async () => {
        ran = true;
        return { stdout: "", stderr: "", exitCode: 0, truncated: false as const };
    };
    await submitComposer(optionsFor("!= 3", { runLocal }));
    await submitComposer(optionsFor("!", { runLocal }));
    expect(ran).toBe(false);
    expect(sent.map((item) => item.message)).toEqual(["!= 3", "!"]);
});

test("an edited message starting with ! still resends as an edit", async () => {
    let ran = false;
    await submitComposer(
        optionsFor("!fix the typo", {
            editingMessageId: "msg-1",
            runLocal: async () => {
                ran = true;
                return { stdout: "", stderr: "", exitCode: 0, truncated: false };
            },
        }),
    );
    expect(ran).toBe(false);
    expect(sent).toHaveLength(0);
    expect(edits).toEqual([{ id: "msg-1", text: "!fix the typo" }]);
});

test("a spawn failure toasts and sends nothing", async () => {
    useToastStore.getState().hide();
    await submitComposer(
        optionsFor("!echo hi", {
            runLocal: async () => {
                throw new Error("no shell");
            },
        }),
    );
    expect(sent).toHaveLength(0);
    expect(useToastStore.getState().message).toContain("Shell command failed");
    useToastStore.getState().hide();
});

test("while streaming, !cmd steers through the ordinary send path", async () => {
    useChatStore.setState({ sessionId: "s1" });
    try {
        await submitComposer(
            optionsFor("!echo hi", {
                isStreaming: true,
                runLocal: async () => ({
                    stdout: "hi\n",
                    stderr: "",
                    exitCode: 0,
                    truncated: false,
                }),
            }),
        );
    } finally {
        useChatStore.setState({ sessionId: null });
    }
    expect(sent).toHaveLength(0);
    expect(steerBodies).toHaveLength(1);
    expect(steerBodies[0]!.message).toContain("Ran shell command `echo hi`");
    expect(steerBodies[0]!.display_text).toBe("!echo hi");
});

test("a collapsed paste token expands in the sent message but stays in the display", async () => {
    const pasted = "p".repeat(301);
    const token = registerPaste(pasted, "");
    await submitComposer(optionsFor(`look at this ${token} please`));
    expect(sent).toHaveLength(1);
    expect(sent[0]!.message).toBe(`look at this ${pasted} please`);
    expect(sent[0]!.displayText).toBe(`look at this ${token} please`);
});
