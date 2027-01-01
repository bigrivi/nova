import type { ThreadMessageLike } from "@assistant-ui/react";
import { describe, expect, it } from "vitest";

import { truncateAfterMessage } from "./edit-user-message";

function userString(id: string, text: string): ThreadMessageLike {
    return { id, role: "user", content: text };
}

function userParts(id: string, content: ThreadMessageLike["content"]): ThreadMessageLike {
    return { id, role: "user", content };
}

function assistant(id: string, text: string): ThreadMessageLike {
    return { id, role: "assistant", content: [{ type: "text", text }] };
}

describe("truncateAfterMessage", () => {
    it("keeps the edited string message and drops everything after it", () => {
        const messages = [
            userString("u1", "first"),
            assistant("a1", "answer"),
            userString("u2", "second"),
            assistant("a2", "answer 2"),
        ];
        expect(truncateAfterMessage(messages, "u1", "first (edited)")).toEqual([
            userString("u1", "first (edited)"),
        ]);
    });

    it("edits a middle message and retains earlier messages untouched", () => {
        const messages = [
            userString("u1", "first"),
            assistant("a1", "answer"),
            userString("u2", "second"),
            assistant("a2", "answer 2"),
        ];
        const next = truncateAfterMessage(messages, "u2", "second (edited)");
        expect(next).toEqual([
            userString("u1", "first"),
            assistant("a1", "answer"),
            userString("u2", "second (edited)"),
        ]);
        expect(next[0]).toBe(messages[0]);
    });

    it("replaces the text part in place and keeps attachment parts", () => {
        const content: ThreadMessageLike["content"] = [
            { type: "image", image: "data:image/png;base64,AA==" },
            { type: "text", text: "describe this" },
        ];
        const messages = [
            userParts("u1", content),
            assistant("a1", "an image"),
        ];
        expect(truncateAfterMessage(messages, "u1", "describe that")).toEqual([
            userParts("u1", [
                { type: "image", image: "data:image/png;base64,AA==" },
                { type: "text", text: "describe that" },
            ]),
        ]);
    });

    it("prepends a text part when part content has none", () => {
        const messages = [
            userParts("u1", [
                { type: "image", image: "data:image/png;base64,AA==" },
            ]),
        ];
        expect(truncateAfterMessage(messages, "u1", "look")).toEqual([
            userParts("u1", [
                { type: "text", text: "look" },
                { type: "image", image: "data:image/png;base64,AA==" },
            ]),
        ]);
    });

    it("returns the same reference when the id is not found", () => {
        const messages = [userString("u1", "first")];
        expect(truncateAfterMessage(messages, "missing", "x")).toBe(messages);
    });
});
