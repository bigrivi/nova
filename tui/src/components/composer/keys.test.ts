import { expect, test } from "bun:test";
import type { KeyEvent, TextareaRenderable } from "@opentui/core";
import { handleComposerKeyDown, type ComposerKeyDeps } from "./keys.ts";

function fakeTextarea(initial: string) {
    return {
        plainText: initial,
        focused: false,
        setText(text: string) {
            this.plainText = text;
        },
        focus() {
            this.focused = true;
        },
        cursorOffset: 0,
    };
}

function ctrlG(): KeyEvent {
    return {
        name: "g",
        ctrl: true,
        preventDefault() {},
    } as unknown as KeyEvent;
}

async function settle(): Promise<void> {
    for (let i = 0; i < 5; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 10));
    }
}

test("ctrl+g replaces the draft with the edited text and refocuses", async () => {
    const textarea = fakeTextarea("draft text");
    const order: string[] = [];
    const deps = {
        textarea: textarea as unknown as TextareaRenderable,
        editingMessageId: null,
        mentions: [],
        suggestions: [],
        selectedIndex: 0,
        setMentions: () => {},
        setSuggestions: () => {},
        setSelectedIndex: () => {},
        acceptMention: () => false,
        refreshSuggestions: () => {},
        navigatingHistory: { current: false },
        renderer: {
            suspend: async () => {
                order.push("suspend");
            },
            resume: async () => {
                order.push("resume");
            },
        },
        editText: async (text: string) => {
            order.push(`edit:${text}`);
            return "edited text";
        },
    } satisfies ComposerKeyDeps;
    handleComposerKeyDown(ctrlG(), deps);
    await settle();
    expect(textarea.plainText).toBe("edited text");
    expect(textarea.focused).toBe(true);
    expect(textarea.cursorOffset).toBe("edited text".length);
    expect(order).toEqual(["edit:draft text"]);
});

test("ctrl+g keeps the draft when the editor cancels", async () => {
    const textarea = fakeTextarea("keep me");
    const deps = {
        textarea: textarea as unknown as TextareaRenderable,
        editingMessageId: null,
        mentions: [],
        suggestions: [],
        selectedIndex: 0,
        setMentions: () => {},
        setSuggestions: () => {},
        setSelectedIndex: () => {},
        acceptMention: () => false,
        refreshSuggestions: () => {},
        navigatingHistory: { current: false },
        renderer: null,
        editText: async () => null,
    } satisfies ComposerKeyDeps;
    handleComposerKeyDown(ctrlG(), deps);
    await settle();
    expect(textarea.plainText).toBe("keep me");
});
