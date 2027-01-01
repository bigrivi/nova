import type { ThreadMessageLike } from "@assistant-ui/react";

import type {
    NovaJsonObject,
    NovaJsonValue,
    NovaStreamEvent,
} from "../types/nova";

export type StreamPatchContext = {
    assistantMessageId: string;
};

export type AssistantPart = Exclude<ThreadMessageLike["content"], string>[number];

/** A tool part plus the failure text the server sent with it.
 *
 * The library's part union has nowhere to put a reason and `isError` alone only
 * says "failed", which leaves the user with a red card and no explanation.
 */
export type NovaToolCallPart = Extract<AssistantPart, { type: "tool-call" }> & {
    errorMessage?: string;
};

export type ToolCallPatch = {
    toolCallId: string;
    toolName?: string;
    input?: NovaJsonObject;
    output?: NovaJsonValue;
    isError?: boolean;
};

export function setAssistantText(
    messages: ThreadMessageLike[],
    assistantMessageId: string,
    updater: (text: string) => string,
) {
    return messages.map((message) => {
        if (message.id !== assistantMessageId || message.role !== "assistant") {
            return message;
        }

        const parts =
            typeof message.content === "string"
                ? message.content
                    ? [{ type: "text" as const, text: message.content }]
                    : []
                : [...message.content];
        const textPartIndex = parts.findLastIndex(
            (part) => part.type === "text",
        );
        const currentText =
            textPartIndex >= 0 && parts[textPartIndex]?.type === "text"
                ? parts[textPartIndex].text
                : "";
        const nextText = updater(currentText);

        if (textPartIndex >= 0) {
            parts[textPartIndex] = { type: "text", text: nextText };
        } else if (nextText) {
            parts.push({ type: "text", text: nextText });
        }

        return {
            ...message,
            content: parts,
        };
    });
}

export function setAssistantReasoning(
    messages: ThreadMessageLike[],
    assistantMessageId: string,
    updater: (text: string) => string,
) {
    return messages.map((message) => {
        if (message.id !== assistantMessageId || message.role !== "assistant") {
            return message;
        }

        const parts =
            typeof message.content === "string"
                ? message.content
                    ? [{ type: "text" as const, text: message.content }]
                    : []
                : [...message.content];

        const reasoningIndex = parts.findLastIndex(
            (part) => part.type === "reasoning",
        );
        const currentText =
            reasoningIndex >= 0 && parts[reasoningIndex]?.type === "reasoning"
                ? parts[reasoningIndex].text
                : "";
        const nextText = updater(currentText);

        if (reasoningIndex >= 0) {
            parts[reasoningIndex] = {
                ...parts[reasoningIndex],
                type: "reasoning",
                text: nextText,
            };
        } else if (nextText) {
            parts.push({ type: "reasoning", text: nextText });
        }

        return {
            ...message,
            content: parts,
        };
    });
}

export function setAssistantReasoningElapsed(
    messages: ThreadMessageLike[],
    assistantMessageId: string,
    elapsedMs: number,
) {
    return messages.map((message) => {
        if (message.id !== assistantMessageId || message.role !== "assistant") {
            return message;
        }

        const parts =
            typeof message.content === "string"
                ? message.content
                    ? [{ type: "text" as const, text: message.content }]
                    : []
                : [...message.content];

        const reasoningIndex = parts.findLastIndex(
            (part) => part.type === "reasoning",
        );
        const reasoningPart = parts[reasoningIndex];
        if (!reasoningPart || reasoningPart.type !== "reasoning") {
            return message;
        }

        const nextReasoningPart: AssistantPart & { elapsedMs: number } = {
            ...reasoningPart,
            type: "reasoning",
            text: reasoningPart.text,
            elapsedMs,
        };
        parts[reasoningIndex] = nextReasoningPart;

        return {
            ...message,
            content: parts,
        };
    });
}

export function startAssistantTextPart(
    messages: ThreadMessageLike[],
    assistantMessageId: string,
) {
    return messages.map((msg) => {
        if (msg.id !== assistantMessageId || msg.role !== "assistant")
            return msg;
        const parts =
            typeof msg.content === "string"
                ? msg.content
                    ? [
                          {
                              type: "text" as const,
                              text: msg.content,
                          },
                      ]
                    : []
                : [...msg.content];
        parts.push({ type: "text" as const, text: "" });
        return { ...msg, content: parts };
    });
}

export function startAssistantReasoningPart(
    messages: ThreadMessageLike[],
    assistantMessageId: string,
) {
    return messages.map((msg) => {
        if (msg.id !== assistantMessageId || msg.role !== "assistant")
            return msg;
        const parts =
            typeof msg.content === "string"
                ? msg.content
                    ? [
                          {
                              type: "text" as const,
                              text: msg.content,
                          },
                      ]
                    : []
                : [...msg.content];
        parts.push({
            type: "reasoning" as const,
            text: "",
        });
        return { ...msg, content: parts };
    });
}

// Only args and result are written here, never status: assistant-ui derives a
// result-less tool part's status from the message status, so a call that never
// receives output cannot keep spinning after the turn ends.
export function upsertAssistantToolCall(
    messages: ThreadMessageLike[],
    assistantMessageId: string,
    payload: {
        toolCallId: string;
        toolName?: string;
        input?: NovaJsonObject;
        output?: unknown;
        isError?: boolean;
        errorMessage?: string;
    },
) {
    return messages.map((message) => {
        if (message.id !== assistantMessageId || message.role !== "assistant") {
            return message;
        }

        const parts =
            typeof message.content === "string"
                ? message.content
                    ? [{ type: "text" as const, text: message.content }]
                    : []
                : [...message.content];
        const toolIndex = parts.findIndex(
            (part) =>
                part.type === "tool-call" &&
                part.toolCallId === payload.toolCallId,
        );

        const current: NovaToolCallPart | null =
            toolIndex >= 0 && parts[toolIndex]?.type === "tool-call"
                ? (parts[toolIndex] as NovaToolCallPart)
                : null;

        const nextPart: NovaToolCallPart = {
            type: "tool-call",
            toolCallId: payload.toolCallId,
            toolName: payload.toolName || current?.toolName || "tool",
            args: payload.input ?? current?.args ?? {},
            argsText:
                payload.input !== undefined
                    ? JSON.stringify(payload.input)
                    : (current?.argsText ?? ""),
            ...(payload.output !== undefined
                ? { result: payload.output }
                : current?.result !== undefined
                  ? { result: current.result }
                  : {}),
            ...(payload.isError !== undefined
                ? { isError: payload.isError }
                : current?.isError !== undefined
                  ? { isError: current.isError }
                  : {}),
            ...(payload.errorMessage !== undefined
                ? { errorMessage: payload.errorMessage }
                : payload.output !== undefined
                  ? {}
                  : current?.errorMessage !== undefined
                    ? { errorMessage: current.errorMessage }
                    : {}),
        };

        if (toolIndex >= 0) {
            parts[toolIndex] = nextPart;
        } else {
            parts.push(nextPart);
        }

        return {
            ...message,
            content: parts,
        };
    });
}

export function extractSessionId(event: NovaStreamEvent): string {
    return String(event.data?.sessionId || "");
}

export function extractToolErrorCallId(event: NovaStreamEvent): string {
    return String(event.data?.toolCallId ?? "");
}

export function extractReasoningElapsedMs(
    event: NovaStreamEvent,
): number | null {
    return event.elapsedMs ?? null;
}

export type ApprovalRequest = {
    requestId: string;
    command: string;
    description: string;
    /**
     * Which tool is asking. The server sends this on both axes, and the tool axis
     * is not hypothetical: `{"tools": {"web_fetch": "ask"}}` produces a request
     * whose `command` is a tool, not a shell line. Dropping it here left the
     * dialog labelling every approval "Shell Command".
     */
    toolName: string;
    /**
     * Whether "remember" would actually do anything. A reviewer that declined
     * forces the prompt on every occurrence, so offering to store the decision
     * would be offering a button that does nothing.
     */
    rememberable: boolean;
    /**
     * The command family "Approve & Remember" would cover, e.g. `git push *`.
     * Empty when there is nothing narrower to name, which the dialog renders
     * as the tool-wide scope. Shown so the button is
     * not an approval of unknown width -- the grant is keyed on this and the rule
     * together, and the rule description is wording the user never sees.
     */
    family: string;
    /**
     * Whether the approval would be remembered as "this inline script" rather
     * than "every command in this family". The digest itself never crosses the
     * wire: it is a hash the user cannot act on, and the script it identifies is
     * already on screen in `command` directly above the button.
     */
    scriptScoped: boolean;
    /**
     * True only for a shell approval the built-in danger layer flagged.
     * Absent on frames from a server predating the field, where the dialog
     * keeps the amber card.
     */
    dangerous: boolean;
    /**
     * The workspace the tool path was judged against, so the dialog can name
     * the boundary. Empty when none is active, which the dialog reports rather
     * than leaving blank.
     */
    workspace: string;
    /**
     * The exact file path the tool is about to touch, so the dialog can name
     * it. Empty when the tool names no path (e.g. a URL fetch).
     */
    target: string;
};

export function extractApprovalRequest(event: NovaStreamEvent): ApprovalRequest {
    return {
        requestId: String(event.data?.requestId || ""),
        command: String(event.data?.command || ""),
        description: String(event.data?.description || ""),
        toolName: String(event.data?.toolName || "shell"),
        // Absent on frames from older servers, where remembering still worked.
        rememberable: event.data?.rememberable !== false,
        family: String(event.data?.family || ""),
        // Absent on frames from a server predating the script-scoped key,
        // where remembering still covered the whole family.
        scriptScoped: event.data?.scriptScoped === true,
        // Absent on frames from a server predating the danger field.
        dangerous: event.data?.dangerous === true,
        // Absent on frames from a server predating the workspace field.
        workspace: String(event.data?.workspace || ""),
        // Absent on frames from a server predating the target field.
        target: String(event.data?.target || ""),
    };
}

export function throwStreamError(event: NovaStreamEvent): never {
    // A server-sent error frame is terminal, not a transport hiccup. Mark it
    // non-retryable so the stream retry loop rethrows instead of resuming past
    // the error frame (which would replay only [DONE] and swallow the message).
    const error = new Error(event.errorText || "Unknown error");
    (error as Error & { retryable?: boolean }).retryable = false;
    throw error;
}

/**
 * Build the text a failed turn should leave on screen.
 *
 * Whatever already streamed stays: the user watched it arrive, and a turn that
 * produced half an answer and then failed is more useful as "half an answer,
 * then why it stopped" than as an error message alone. The reason is appended
 * on its own line so it cannot be mistaken for part of the answer.
 */
export function appendFailureNotice(text: string, message: string): string {
    const notice = `[error] ${message}`;
    const kept = text.trimEnd();
    return kept ? `${kept}\n\n${notice}` : notice;
}

/**
 * Append a failure notice to the thread's most recent assistant message.
 *
 * @param messages - Thread messages to update.
 * @param message - Failure reason, rendered inside the `[error] ` callout.
 * @returns The updated messages, unchanged when no assistant message has an id.
 */
export function appendFailureNoticeToLastAssistant(
    messages: ThreadMessageLike[],
    message: string,
) {
    const lastAssistant = messages.findLast(
        (item) => item.role === "assistant" && item.id != null,
    );
    if (!lastAssistant?.id) {
        return messages;
    }
    return setAssistantText(messages, lastAssistant.id, (text) =>
        appendFailureNotice(text, message),
    );
}

export type StreamSideEffect =
    | { kind: "ask-user"; input: unknown }
    | { kind: "todo-active"; input: unknown }
    | { kind: "plan-write"; input: unknown }
    | {
          kind: "plan-update";
          stepId: string;
          status: string;
          note?: string;
      };

export function describeStreamSideEffects(
    event: NovaStreamEvent,
): StreamSideEffect[] {
    if (event.type !== "tool-input-available" || !event.toolCallId) {
        return [];
    }
    const effects: StreamSideEffect[] = [];
    if (event.toolName === "ask_user") {
        effects.push({ kind: "ask-user", input: event.input });
    }
    if (event.toolName === "todo_write") {
        effects.push({ kind: "todo-active", input: event.input });
    }
    if (event.toolName === "plan_write") {
        effects.push({ kind: "plan-write", input: event.input });
    }
    if (event.toolName === "plan_update" && event.input) {
        const input = event.input as {
            step_id?: unknown;
            status?: unknown;
            note?: unknown;
        };
        if (typeof input.step_id === "string" && typeof input.status === "string") {
            effects.push({
                kind: "plan-update",
                stepId: input.step_id,
                status: input.status,
                note: typeof input.note === "string" ? input.note : undefined,
            });
        }
    }
    return effects;
}

export function parseSseFrame(frame: string): {
    sequence: number | null;
    payload: string | null;
} {
    let sequence: number | null = null;
    const dataLines: string[] = [];
    for (const line of frame.split("\n")) {
        if (line.startsWith("id:")) {
            const parsed = Number.parseInt(line.slice(3).trim(), 10);
            if (Number.isSafeInteger(parsed) && parsed > 0) {
                sequence = parsed;
            }
        } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
        }
    }
    const payload = dataLines.join("\n");
    if (!payload || payload === "[DONE]") {
        return { sequence, payload: null };
    }
    return { sequence, payload };
}

export function applyStreamEventOnce(
    messages: ThreadMessageLike[],
    event: NovaStreamEvent,
    context: StreamPatchContext,
    seenSequences: Set<number>,
): { messages: ThreadMessageLike[]; applied: boolean } {
    const sequence = event.sequence;
    if (sequence != null) {
        if (seenSequences.has(sequence)) {
            return { messages, applied: false };
        }
        seenSequences.add(sequence);
    }
    return {
        messages: applyStreamEvent(messages, event, context),
        applied: true,
    };
}

export function mergeMessagesById(
    existing: ThreadMessageLike[],
    incoming: ThreadMessageLike[],
): ThreadMessageLike[] {
    if (incoming.length === 0) {
        return existing;
    }
    const ids = new Set(existing.map((message) => message.id));
    const fresh = incoming.filter((message) => !ids.has(message.id));
    if (fresh.length === 0) {
        return existing;
    }
    return [...existing, ...fresh];
}

export function applyStreamEvent(
    messages: ThreadMessageLike[],
    event: NovaStreamEvent,
    context: StreamPatchContext,
): ThreadMessageLike[] {
    const assistantMessageId = context.assistantMessageId;

    if (event.type === "text-start") {
        return startAssistantTextPart(messages, assistantMessageId);
    }

    if (event.type === "text-delta") {
        return setAssistantText(messages, assistantMessageId, (text) => text + (event.delta || ""));
    }

    if (event.type === "reasoning-start") {
        return startAssistantReasoningPart(messages, assistantMessageId);
    }

    if (event.type === "reasoning-delta") {
        return setAssistantReasoning(
            messages,
            assistantMessageId,
            (text) => text + (event.delta || ""),
        );
    }

    if (event.type === "reasoning-end") {
        const elapsedMs = extractReasoningElapsedMs(event);
        if (elapsedMs == null) {
            return messages;
        }
        return setAssistantReasoningElapsed(
            messages,
            assistantMessageId,
            elapsedMs,
        );
    }

    if (event.type === "tool-input-start") {
        if (!event.toolCallId) {
            return messages;
        }
        return upsertAssistantToolCall(messages, assistantMessageId, {
            toolCallId: event.toolCallId,
            toolName: event.toolName,
        });
    }

    if (event.type === "tool-input-available") {
        if (!event.toolCallId) {
            return messages;
        }
        return upsertAssistantToolCall(messages, assistantMessageId, {
            toolCallId: event.toolCallId,
            toolName: event.toolName,
            input: event.input,
        });
    }

    if (event.type === "tool-output-available") {
        if (!event.toolCallId) {
            return messages;
        }
        return upsertAssistantToolCall(messages, assistantMessageId, {
            toolCallId: event.toolCallId,
            output: event.output,
            // A returned call is no longer a failed one, and its reason is
            // stale. A failed result re-marks both with its own error frame.
            isError: false,
        });
    }

    if (event.type === "data-nova-tool-error") {
        const toolCallId = extractToolErrorCallId(event);
        if (!toolCallId) {
            return messages;
        }
        const reason = event.data?.message;
        const message =
            typeof reason === "string" && reason.trim()
                ? reason.trim()
                : "Tool failed";
        return upsertAssistantToolCall(messages, assistantMessageId, {
            toolCallId,
            isError: true,
            // The server now sends a standard `tool-output-error`/`-denied`
            // frame instead of `tool-output-available`, so this part needs a
            // local result to leave the running state. The reason remains the
            // only part of a refusal a user can act on.
            output: { error: message },
            errorMessage: message,
        });
    }

    if (event.type === "error") {
        throwStreamError(event);
    }

    return messages;
}
