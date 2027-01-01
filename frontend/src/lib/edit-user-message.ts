import type { ThreadMessageLike } from "@assistant-ui/react";

/**
 * Truncate a thread right after the edited user message, carrying the new
 * text. Mirrors the server edit, which drops every message after the target;
 * the caller then re-runs the turn on the edited message.
 *
 * Id not found returns the input unchanged (same reference). String content
 * is replaced outright; part content keeps its non-text parts (attachments)
 * and puts the new text in the first text part's place.
 */
export function truncateAfterMessage(
    messages: readonly ThreadMessageLike[],
    messageId: string,
    newText: string,
): ThreadMessageLike[] {
    const index = messages.findIndex((message) => message.id === messageId);
    if (index === -1) {
        return messages as ThreadMessageLike[];
    }
    const target = messages[index];
    let content: ThreadMessageLike["content"];
    if (typeof target.content === "string") {
        content = newText;
    } else {
        const parts = target.content;
        let replaced = false;
        const nextParts: Array<(typeof parts)[number]> = [];
        for (const part of parts) {
            if (part.type === "text") {
                if (!replaced) {
                    nextParts.push({ type: "text", text: newText });
                    replaced = true;
                }
            } else {
                nextParts.push(part);
            }
        }
        if (!replaced && newText) {
            nextParts.unshift({ type: "text", text: newText });
        }
        content = nextParts;
    }
    return [...messages.slice(0, index), { ...target, content }];
}
