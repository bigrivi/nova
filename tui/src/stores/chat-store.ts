/** Chat state: messages (parts structure), session, streaming state, per-tab slices.
 *
 *  The top-level fields are always the *active* tab's slice, which keeps every
 *  transcript reader unchanged. `byId` holds the inactive views keyed by
 *  session id (drafts by `draft:<tabId>`), so a background stream keeps
 *  writing while another tab is on screen.
 */
import { create } from "zustand";
import { useTabStore } from "./tab-store.ts";
import type { NovaAttachmentData } from "../api/types.ts";

export type TextPart = {
    type: "text";
    text: string;
    /** Attachment names to show under the bubble; the payload travels separately. */
    images?: string[];
};
export type ReasoningPart = {
    type: "reasoning";
    text: string;
    elapsedMs: number | null;
    completed: boolean;
};
export type ToolCallPart = {
    type: "tool-call";
    toolCallId: string;
    toolName: string;
    argsText: string;
    /** Raw args object, for summary extraction; null for tools without structured args (e.g. ask_user) */
    args: Record<string, unknown> | null;
    outputText: string;
    status: "running" | "blocked" | "done" | "error";
    error?: string;
};
export type PendingPart = { type: "pending" };
export type MessagePart = TextPart | ReasoningPart | ToolCallPart | PendingPart;

export type TuiMessage = {
    id: string;
    role: "user" | "assistant";
    parts: MessagePart[];
    status: "streaming" | "done" | "error";
    error?: string;
    /** The user interrupted this turn; the answer ends where it stopped. */
    stopped?: boolean;
    /** Backend message id of a server-injected wake turn, for replay dedup. */
    wakeFor?: string;
    /** Server-set marker for messages the user did not type (e.g. subagent). */
    variant?: string;
};

/** A transport retry the provider announced: it is still waiting, and this is why. */
export type RetryState = {
    /** 1-based: the attempt that just failed. */
    attempt: number;
    /** The budget that attempt is counted against. */
    total: number;
    /** How long the provider will wait before trying again. */
    waitSeconds: number;
    /** The upstream's own words, already unwrapped from its JSON envelope. */
    reason: string;
};

/** One message waiting behind a running turn; sent in order when it ends. */
export type QueuedTurn = {
    id: string;
    message: string;
    displayText?: string;
    attachments?: NovaAttachmentData[];
    /** Steered into the running turn server-side; the local drain never consumes it. */
    steer?: boolean;
    /** Server-side inbox id, used to cancel the steer before delivery. */
    steerId?: string;
};

/** The transcript state one tab owns. */
export type ChatSlice = {
    messages: TuiMessage[];
    sessionId: string | null;
    isStreaming: boolean;
    provider: string;
    model: string;
    reasoningEffort: string;
    agentKey: string;
    agentName: string;
    retry: RetryState | null;
    queuedRuns: QueuedTurn[];
    /** Oldest loaded message id; pass as `before` for the next older page. */
    historyCursor: string | null;
    hasMoreHistory: boolean;
    loadingOlderHistory: boolean;
};

export type RouteSelection = {
    provider: string;
    model: string;
    reasoningEffort?: string;
};

/** Model selection for this conversation (P3: taken over by the model selection screen) */
export const DEFAULT_PROVIDER = "";
export const DEFAULT_MODEL = "";
export const DEFAULT_AGENT_KEY = "main";

type ChatState = ChatSlice & {
    byId: Record<string, ChatSlice>;

    setSessionId: (sessionId: string, tabId?: string | null) => void;
    setRetry: (
        retry: RetryState | null,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setPending: (
        messageId: string,
        pending: boolean,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    addUserMessage: (
        text: string,
        images?: string[],
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    insertWakeMessage: (
        text: string,
        wakeFor: string,
        variant?: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => string | undefined;
    startAssistantMessage: (
        tabId?: string | null,
        sessionId?: string | null,
    ) => string;
    startTextPart: (
        messageId: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    appendTextDelta: (
        messageId: string,
        delta: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    startReasoningPart: (
        messageId: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    appendReasoningDelta: (
        messageId: string,
        delta: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    endReasoningPart: (
        messageId: string,
        elapsedMs: number | null,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    startToolCall: (
        messageId: string,
        tool: { toolCallId: string; toolName: string },
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setToolInput: (
        messageId: string,
        toolCallId: string,
        input: unknown,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setToolOutput: (
        messageId: string,
        toolCallId: string,
        output: unknown,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setToolStatus: (
        messageId: string,
        toolCallId: string,
        status: ToolCallPart["status"],
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    failToolCall: (
        messageId: string,
        toolCallId: string,
        message: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    completeStream: (
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    stopStream: (tabId?: string | null, sessionId?: string | null) => void;
    failStream: (
        error: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    dropMessage: (
        messageId: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    /** Replace the text of a message in place, for an edited question. */
    replaceMessageText: (
        messageId: string,
        text: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    /** Drop every message after *messageId*, for an edited question. */
    dropMessagesAfter: (
        messageId: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    resetAssistantMessage: (
        messageId: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    loadHistory: (
        sessionId: string,
        messages: TuiMessage[],
        tabId?: string | null,
        forSessionId?: string | null,
        history?: { cursor: string | null; hasMore: boolean },
    ) => void;
    /** Prepend an older page of history, dropping ids already loaded. */
    prependHistory: (
        messages: TuiMessage[],
        history: { cursor: string | null; hasMore: boolean },
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setLoadingOlderHistory: (
        loading: boolean,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setRoute: (
        route: RouteSelection,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    setAgent: (
        agentKey: string,
        agentName: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    clearMessages: (
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    activate: (
        nextId: string | null,
        previousId: string | null,
        sessionId?: string | null,
    ) => void;
    remove: (tabId: string) => void;
    reset: () => void;
    enqueueQueuedTurn: (
        turn: Omit<QueuedTurn, "id">,
        tabId?: string | null,
        sessionId?: string | null,
    ) => string;
    takeNextQueuedTurn: (
        tabId?: string | null,
        sessionId?: string | null,
    ) => QueuedTurn | undefined;
    removeQueuedTurn: (
        id: string,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    dropSteerPending: (
        count: number,
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
    dropSteerByIds: (
        ids: string[],
        tabId?: string | null,
        sessionId?: string | null,
    ) => void;
};

function makeId(): string {
    return `msg_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

function patchMessage(
    messages: TuiMessage[],
    messageId: string,
    patch: (msg: TuiMessage) => TuiMessage,
): TuiMessage[] {
    return messages.map((msg) => (msg.id === messageId ? patch(msg) : msg));
}

function lastPartOfType<T extends MessagePart["type"]>(
    parts: MessagePart[],
    type: T,
): (MessagePart & { type: T }) | null {
    for (let i = parts.length - 1; i >= 0; i--) {
        if (parts[i]?.type === type) {
            return parts[i] as MessagePart & { type: T };
        }
    }
    return null;
}

/** Patch one tool-call part in a message, leaving every other part untouched. */
function patchToolPart(
    messages: TuiMessage[],
    messageId: string,
    toolCallId: string,
    patch: (part: ToolCallPart) => ToolCallPart,
): TuiMessage[] {
    return patchMessage(messages, messageId, (msg) => ({
        ...msg,
        parts: msg.parts.map((part) =>
            part.type === "tool-call" && part.toolCallId === toolCallId
                ? patch(part)
                : part,
        ),
    }));
}

/** Display text for tool output/args (object → recursively unwrap content field; otherwise compact JSON) */
function toDisplayText(value: unknown): string {
    if (value == null) return "";
    if (typeof value === "string") return value;
    if (typeof value === "object") {
        const content = (value as Record<string, unknown>).content;
        if (content !== undefined) {
            return toDisplayText(content);
        }
    }
    try {
        return JSON.stringify(value, null, 2);
    } catch {
        return String(value);
    }
}

/** Extract tool args as a plain object for summary display; return null for non-objects (e.g. arrays/strings) */
function toArgsObject(value: unknown): Record<string, unknown> | null {
    if (value == null || typeof value !== "object" || Array.isArray(value)) {
        return null;
    }
    return value as Record<string, unknown>;
}

/** Text shown for a tool call the stream ended under, so the block stops spinning. */
const UNFINISHED_TOOL_ERROR = "The turn ended before this tool returned.";

/** Resolve parts a finished stream can no longer paint.
 *
 * A tool call is announced by `tool-input-start` and only resolved by
 * `tool-output-available` / `data-nova-tool-error`. Any frame missing between
 * them (a dropped malformed call, a policy refusal sent by an older backend, a
 * connection that died mid-tool) would otherwise leave the spinner running
 * forever, in a turn whose ESC handler is already disabled.
 */
function settleParts(parts: MessagePart[]): MessagePart[] {
    return parts.flatMap((part): MessagePart[] => {
        if (part.type === "pending") return [];
        if (part.type === "tool-call" && part.status === "running") {
            return [{ ...part, status: "error", error: UNFINISHED_TOOL_ERROR }];
        }
        return [part];
    });
}

function topSlice(state: ChatSlice): ChatSlice {
    return {
        messages: state.messages,
        sessionId: state.sessionId,
        isStreaming: state.isStreaming,
        provider: state.provider,
        model: state.model,
        reasoningEffort: state.reasoningEffort,
        agentKey: state.agentKey,
        agentName: state.agentName,
        retry: state.retry,
        queuedRuns: state.queuedRuns,
        historyCursor: state.historyCursor,
        hasMoreHistory: state.hasMoreHistory,
        loadingOlderHistory: state.loadingOlderHistory,
    };
}

function emptySlice(state: ChatSlice): ChatSlice {
    return {
        messages: [],
        sessionId: null,
        isStreaming: false,
        provider: state.provider,
        model: state.model,
        reasoningEffort: state.reasoningEffort,
        agentKey: state.agentKey,
        agentName: state.agentName,
        retry: null,
        queuedRuns: [],
        historyCursor: null,
        hasMoreHistory: false,
        loadingOlderHistory: false,
    };
}

function draftKey(tabId: string): string {
    return `draft:${tabId}`;
}

/** Which byId key the tab currently views: its session, or a draft key. */
function viewedKey(tabId: string | null | undefined): string | null {
    const tabs = useTabStore.getState();
    if (tabId == null) {
        const active = tabs.tabs.find((tab) => tab.id === tabs.activeId);
        if (!active) {
            return null;
        }
        return active.sessionId ?? draftKey(active.id);
    }
    const tab = tabs.tabs.find((item) => item.id === tabId);
    if (!tab) {
        return draftKey(tabId);
    }
    return tab.sessionId ?? draftKey(tab.id);
}

export const useChatStore = create<ChatState>()((set, get) => {
    /** Apply *patch* to one tab's slice, mirroring the active tab to the top level. */
    function writeSlice(
        tabId: string | null | undefined,
        patch: (slice: ChatSlice) => Partial<ChatSlice>,
        sessionId?: string | null,
    ): void {
        if (
            tabId &&
            !useTabStore.getState().tabs.some((tab) => tab.id === tabId)
        ) {
            return;
        }
        set((state) => {
            const activeKey = viewedKey(useTabStore.getState().activeId);
            const sourceKey = sessionId ? sessionId : viewedKey(tabId);
            if (sourceKey == null) {
                return patch(topSlice(state));
            }
            const current =
                state.byId[sourceKey] ??
                (sourceKey === activeKey
                    ? topSlice(state)
                    : {
                          ...emptySlice(state),
                          sessionId: sourceKey.startsWith("draft:")
                              ? null
                              : sourceKey,
                      });
            const next: ChatSlice = { ...current, ...patch(current) };
            const byId = { ...state.byId };
            let finalKey = sourceKey;
            // A draft learns its real session id on the first stream frame.
            if (
                next.sessionId &&
                sourceKey.startsWith("draft:") &&
                next.sessionId !== sourceKey
            ) {
                delete byId[sourceKey];
                finalKey = next.sessionId;
            }
            byId[finalKey] = next;
            // Mirror when the write targeted the active view; the source check
            // keeps a draft adopt on the active tab visible up top.
            if (finalKey === activeKey || sourceKey === activeKey) {
                return { ...next, byId };
            }
            return { byId };
        });
    }

    return {
        messages: [],
        sessionId: null,
        isStreaming: false,
        provider: DEFAULT_PROVIDER,
        model: DEFAULT_MODEL,
        reasoningEffort: "",
        agentKey: DEFAULT_AGENT_KEY,
        agentName: DEFAULT_AGENT_KEY,
        retry: null,
        byId: {},
        queuedRuns: [],
        historyCursor: null,
        hasMoreHistory: false,
        loadingOlderHistory: false,

        setSessionId: (sessionId, tabId) =>
            writeSlice(tabId, () => ({ sessionId })),

        // Returning the same state keeps the clearing call from re-rendering on
        // every heartbeat-sized event.
        setRetry: (retry, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) =>
                    slice.retry === null && retry === null ? {} : { retry },
                sessionId,
            ),

        setPending: (messageId, pending, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(slice.messages, messageId, (msg) => {
                        const hasPending = msg.parts.some(
                            (part) => part.type === "pending",
                        );
                        if (pending && !hasPending) {
                            return {
                                ...msg,
                                parts: [...msg.parts, { type: "pending" }],
                            };
                        }
                        if (!pending && hasPending) {
                            return {
                                ...msg,
                                parts: msg.parts.filter(
                                    (part) => part.type !== "pending",
                                ),
                            };
                        }
                        return msg;
                    }),
                }),
                sessionId,
            ),

        addUserMessage: (text, images, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: [
                        ...slice.messages,
                        {
                            id: makeId(),
                            role: "user",
                            parts: [
                                {
                                    type: "text",
                                    text,
                                    ...(images && images.length > 0
                                        ? { images }
                                        : {}),
                                },
                            ],
                            status: "done",
                        },
                    ],
                }),
                sessionId,
            ),

        insertWakeMessage: (text, wakeFor, variant, tabId, sessionId) => {
            // A steer lands after the work already streamed: split the live
            // assistant message at the boundary so the transcript stays
            // chronological (and matches the reloaded history). Returns the
            // continuation segment's id when a split happened.
            const current = sessionId
                ? get().byId[sessionId]
                : chatSlice(tabId ?? null);
            const last = current?.messages[current.messages.length - 1];
            const split =
                variant === "steer" &&
                last?.role === "assistant" &&
                last.status === "streaming" &&
                last.parts.some((part) => part.type !== "pending")
                    ? last
                    : undefined;
            const continuationId = split ? makeId() : undefined;
            writeSlice(
                tabId,
                (slice) => {
                    if (
                        slice.messages.some((msg) => msg.wakeFor === wakeFor)
                    ) {
                        return {};
                    }
                    const message: TuiMessage = {
                        id: makeId(),
                        role: "user",
                        parts: [{ type: "text", text }],
                        status: "done",
                        wakeFor,
                        ...(variant ? { variant } : {}),
                    };
                    const tail = slice.messages[slice.messages.length - 1];
                    if (
                        split &&
                        continuationId &&
                        tail?.id === split.id &&
                        tail.role === "assistant" &&
                        tail.status === "streaming"
                    ) {
                        const finished: TuiMessage = {
                            ...tail,
                            status: "done",
                            parts: tail.parts.filter(
                                (part) => part.type !== "pending",
                            ),
                        };
                        const continuation: TuiMessage = {
                            id: continuationId,
                            role: "assistant",
                            parts: [{ type: "pending" }],
                            status: "streaming",
                        };
                        return {
                            messages: [
                                ...slice.messages.slice(0, -1),
                                finished,
                                message,
                                continuation,
                            ],
                        };
                    }
                    // The resume stream seeds its assistant placeholder first; insert the
                    // wake message above it so the chip reads before its reply.
                    if (
                        tail?.role === "assistant" &&
                        tail.status === "streaming"
                    ) {
                        return {
                            messages: [
                                ...slice.messages.slice(0, -1),
                                message,
                                tail,
                            ],
                        };
                    }
                    return { messages: [...slice.messages, message] };
                },
                sessionId,
            );
            return continuationId;
        },

        startAssistantMessage: (tabId, sessionId) => {
            const id = makeId();
            writeSlice(
                tabId,
                (slice) => ({
                    isStreaming: true,
                    messages: [
                        ...slice.messages,
                        {
                            id,
                            role: "assistant",
                            parts: [{ type: "pending" }],
                            status: "streaming",
                        },
                    ],
                }),
                sessionId,
            );
            return id;
        },

        startTextPart: (messageId, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => {
                            const filtered = msg.parts.filter(
                                (part) => part.type !== "pending",
                            );
                            const last = filtered[filtered.length - 1];
                            if (last?.type === "text") {
                                return filtered === msg.parts
                                    ? msg
                                    : { ...msg, parts: filtered };
                            }
                            return {
                                ...msg,
                                parts: [...filtered, { type: "text", text: "" }],
                            };
                        },
                    ),
                }),
                sessionId,
            ),

        appendTextDelta: (messageId, delta, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => {
                            const existing = lastPartOfType(msg.parts, "text");
                            if (existing) {
                                return {
                                    ...msg,
                                    parts: msg.parts.map((part) =>
                                        part === existing
                                            ? {
                                                  ...part,
                                                  text: part.text + delta,
                                              }
                                            : part,
                                    ),
                                };
                            }
                            return {
                                ...msg,
                                parts: [
                                    ...msg.parts,
                                    { type: "text", text: delta },
                                ],
                            };
                        },
                    ),
                }),
                sessionId,
            ),

        startReasoningPart: (messageId, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => {
                            const filtered = msg.parts.filter(
                                (part) => part.type !== "pending",
                            );
                            const last = filtered[filtered.length - 1];
                            if (last?.type === "reasoning") {
                                return filtered === msg.parts
                                    ? msg
                                    : { ...msg, parts: filtered };
                            }
                            return {
                                ...msg,
                                parts: [
                                    ...filtered,
                                    {
                                        type: "reasoning",
                                        text: "",
                                        elapsedMs: null,
                                        completed: false,
                                    },
                                ],
                            };
                        },
                    ),
                }),
                sessionId,
            ),

        appendReasoningDelta: (messageId, delta, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => {
                            const reasoning = lastPartOfType(
                                msg.parts,
                                "reasoning",
                            );
                            if (!reasoning) {
                                return {
                                    ...msg,
                                    parts: [
                                        ...msg.parts,
                                        {
                                            type: "reasoning",
                                            text: delta,
                                            elapsedMs: null,
                                            completed: false,
                                        },
                                    ],
                                };
                            }
                            return {
                                ...msg,
                                parts: msg.parts.map((part) =>
                                    part === reasoning
                                        ? { ...part, text: part.text + delta }
                                        : part,
                                ),
                            };
                        },
                    ),
                }),
                sessionId,
            ),

        endReasoningPart: (messageId, elapsedMs, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => {
                            const reasoning = lastPartOfType(
                                msg.parts,
                                "reasoning",
                            );
                            if (!reasoning) {
                                return msg;
                            }
                            return {
                                ...msg,
                                parts: msg.parts.map((part) =>
                                    part === reasoning
                                        ? {
                                              ...part,
                                              completed: true,
                                              elapsedMs,
                                          }
                                        : part,
                                ),
                            };
                        },
                    ),
                }),
                sessionId,
            ),

        startToolCall: (messageId, tool, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => ({
                            ...msg,
                            parts: [
                                ...msg.parts.filter(
                                    (part) =>
                                        part.type !== "pending" &&
                                        (part.type !== "text" ||
                                            part.text.trim() !== ""),
                                ),
                                {
                                    type: "tool-call",
                                    toolCallId: tool.toolCallId,
                                    toolName: tool.toolName,
                                    argsText: "",
                                    args: null,
                                    outputText: "",
                                    status: "running",
                                },
                            ],
                        }),
                    ),
                }),
                sessionId,
            ),

        setToolInput: (messageId, toolCallId, input, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchToolPart(
                        slice.messages,
                        messageId,
                        toolCallId,
                        (part) => ({
                            ...part,
                            argsText: toDisplayText(input),
                            args: toArgsObject(input),
                        }),
                    ),
                }),
                sessionId,
            ),

        setToolOutput: (messageId, toolCallId, output, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchToolPart(
                        slice.messages,
                        messageId,
                        toolCallId,
                        (part) => ({
                            ...part,
                            outputText: toDisplayText(output),
                            status: "done",
                        }),
                    ),
                }),
                sessionId,
            ),

        setToolStatus: (messageId, toolCallId, status, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchToolPart(
                        slice.messages,
                        messageId,
                        toolCallId,
                        (part) => ({ ...part, status }),
                    ),
                }),
                sessionId,
            ),

        failToolCall: (messageId, toolCallId, message, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchToolPart(
                        slice.messages,
                        messageId,
                        toolCallId,
                        (part) => ({
                            ...part,
                            status: "error",
                            error: message,
                        }),
                    ),
                }),
                sessionId,
            ),

        completeStream: (tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    isStreaming: false,
                    retry: null,
                    messages: slice.messages.map((msg) =>
                        msg.status === "streaming"
                            ? {
                                  ...msg,
                                  status: "done",
                                  parts: settleParts(msg.parts),
                              }
                            : msg,
                    ),
                }),
                sessionId,
            ),

        stopStream: (tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    isStreaming: false,
                    retry: null,
                    messages: slice.messages.map((msg) =>
                        msg.status === "streaming"
                            ? {
                                  ...msg,
                                  status: "done",
                                  stopped: true,
                                  parts: settleParts(msg.parts),
                              }
                            : msg,
                    ),
                }),
                sessionId,
            ),

        failStream: (error, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    isStreaming: false,
                    retry: null,
                    messages: slice.messages.map((msg) =>
                        msg.status === "streaming"
                            ? {
                                  ...msg,
                                  status: "error",
                                  error,
                                  parts: settleParts(msg.parts),
                              }
                            : msg,
                    ),
                }),
                sessionId,
            ),

        resetAssistantMessage: (messageId, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => ({
                            ...msg,
                            status: "streaming",
                            error: undefined,
                            // Regenerating a cancelled answer must not inherit its marker.
                            stopped: undefined,
                            parts: [{ type: "pending" }],
                        }),
                    ),
                }),
                sessionId,
            ),

        dropMessage: (messageId, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: slice.messages.filter(
                        (msg) => msg.id !== messageId,
                    ),
                }),
                sessionId,
            ),

        replaceMessageText: (messageId, text, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    messages: patchMessage(
                        slice.messages,
                        messageId,
                        (msg) => ({
                            ...msg,
                            parts: msg.parts.map((part) =>
                                part.type === "text" ? { ...part, text } : part,
                            ),
                        }),
                    ),
                }),
                sessionId,
            ),

        dropMessagesAfter: (messageId, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => {
                    const index = slice.messages.findIndex(
                        (msg) => msg.id === messageId,
                    );
                    if (index < 0) return slice;
                    return {
                        ...slice,
                        messages: slice.messages.slice(0, index + 1),
                    };
                },
                sessionId,
            ),

        loadHistory: (sessionId, messages, tabId, forSessionId, history) =>
            writeSlice(
                tabId,
                () => ({
                    sessionId,
                    messages,
                    isStreaming: false,
                    retry: null,
                    queuedRuns: [],
                    historyCursor: history?.cursor ?? null,
                    hasMoreHistory: history?.hasMore ?? false,
                    loadingOlderHistory: false,
                }),
                forSessionId,
            ),

        prependHistory: (messages, history, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => {
                    const seen = new Set(slice.messages.map((msg) => msg.id));
                    const fresh = messages.filter((msg) => {
                        if (seen.has(msg.id)) return false;
                        seen.add(msg.id);
                        return true;
                    });
                    return {
                        messages: [...fresh, ...slice.messages],
                        historyCursor: history.cursor,
                        hasMoreHistory: history.hasMore,
                        loadingOlderHistory: false,
                    };
                },
                sessionId,
            ),

        setLoadingOlderHistory: (loading, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) =>
                    slice.loadingOlderHistory === loading
                        ? {}
                        : { loadingOlderHistory: loading },
                sessionId,
            ),

        setRoute: (route, tabId, sessionId) =>
            writeSlice(
                tabId,
                () => ({
                    provider: route.provider,
                    model: route.model,
                    ...(route.reasoningEffort === undefined
                        ? {}
                        : { reasoningEffort: route.reasoningEffort }),
                }),
                sessionId,
            ),

        setAgent: (agentKey, agentName, tabId, sessionId) =>
            writeSlice(tabId, () => ({ agentKey, agentName }), sessionId),

        clearMessages: (tabId, sessionId) =>
            writeSlice(
                tabId,
                () => ({
                    messages: [],
                    isStreaming: false,
                    queuedRuns: [],
                    historyCursor: null,
                    hasMoreHistory: false,
                    loadingOlderHistory: false,
                }),
                sessionId,
            ),

        activate: (nextId, _previousId, sessionId = null) =>
            set((state) => {
                const byId = { ...state.byId };
                if (nextId == null) {
                    return { ...emptySlice(state), sessionId, byId };
                }
                const tab = useTabStore
                    .getState()
                    .tabs.find((item) => item.id === nextId);
                // Seed the id a tab already knows: a tab whose history has not
                // arrived yet would otherwise read as the launch screen and
                // unmount the shell's panels for the length of the fetch.
                const seed = tab?.sessionId ?? sessionId ?? null;
                const key = seed ?? draftKey(nextId);
                const stored = byId[key];
                const next = stored ?? { ...emptySlice(state), sessionId: seed };
                return { ...next, byId };
            }),

        remove: (tabId) =>
            set((state) => {
                const referenced = new Set(
                    useTabStore
                        .getState()
                        .tabs.map((tab) => tab.sessionId)
                        .filter((id): id is string => id != null),
                );
                const byId = { ...state.byId };
                delete byId[draftKey(tabId)];
                for (const key of Object.keys(byId)) {
                    if (!key.startsWith("draft:") && !referenced.has(key)) {
                        delete byId[key];
                    }
                }
                return { byId };
            }),

        reset: () => {
            const key = viewedKey(useTabStore.getState().activeId);
            set((state) => {
                const byId = { ...state.byId };
                if (key) delete byId[key];
                return {
                    messages: [],
                    sessionId: null,
                    isStreaming: false,
                    retry: null,
                    queuedRuns: [],
                    historyCursor: null,
                    hasMoreHistory: false,
                    loadingOlderHistory: false,
                    byId,
                };
            });
        },

        enqueueQueuedTurn: (turn, tabId, sessionId) => {
            const id = makeId();
            writeSlice(
                tabId,
                (slice) => ({
                    queuedRuns: [...slice.queuedRuns, { ...turn, id }],
                }),
                sessionId,
            );
            return id;
        },

        takeNextQueuedTurn: (tabId, sessionId) => {
            const runs = sessionId
                ? (get().byId[sessionId]?.queuedRuns ?? [])
                : chatSlice(tabId ?? null).queuedRuns;
            const index = runs.findIndex((turn) => turn.steer !== true);
            if (index < 0) return undefined;
            const head = runs[index];
            writeSlice(
                tabId,
                (slice) => {
                    const at = slice.queuedRuns.findIndex(
                        (turn) => turn.steer !== true,
                    );
                    if (at < 0) return {};
                    return {
                        queuedRuns: [
                            ...slice.queuedRuns.slice(0, at),
                            ...slice.queuedRuns.slice(at + 1),
                        ],
                    };
                },
                sessionId,
            );
            return head;
        },

        removeQueuedTurn: (id, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => ({
                    queuedRuns: slice.queuedRuns.filter(
                        (turn) => turn.id !== id,
                    ),
                }),
                sessionId,
            ),

        dropSteerPending: (count, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => {
                    let remaining = count;
                    const queuedRuns = slice.queuedRuns.filter((turn) => {
                        if (remaining > 0 && turn.steer === true) {
                            remaining -= 1;
                            return false;
                        }
                        return true;
                    });
                    if (remaining === count) return {};
                    return { queuedRuns };
                },
                sessionId,
            ),

        dropSteerByIds: (ids, tabId, sessionId) =>
            writeSlice(
                tabId,
                (slice) => {
                    const dropped = new Set(ids);
                    const queuedRuns = slice.queuedRuns.filter(
                        (turn) => !(turn.steer === true && turn.steerId && dropped.has(turn.steerId)),
                    );
                    if (queuedRuns.length === slice.queuedRuns.length) return {};
                    return { queuedRuns };
                },
                sessionId,
            ),
    };
});

/** Read the latest state for stream logic (avoid closures capturing stale values) */
export const getChatState = () => useChatStore.getState();

/** Snapshot of one tab's transcript; the active tab reads through the top level. */
export function chatSlice(tabId: string | null): ChatSlice {
    const state = useChatStore.getState();
    const active = useTabStore.getState().activeId;
    if (tabId == null || tabId === active) return topSlice(state);
    const key = viewedKey(tabId);
    return (
        state.byId[key!] ?? {
            messages: [],
            sessionId: key!.startsWith("draft:") ? null : key,
            isStreaming: false,
            provider: state.provider,
            model: state.model,
            reasoningEffort: state.reasoningEffort,
            agentKey: state.agentKey,
            agentName: state.agentName,
            retry: null,
            queuedRuns: [],
            historyCursor: null,
            hasMoreHistory: false,
            loadingOlderHistory: false,
        }
    );
}

/** Snapshot of one session's transcript, whether or not a tab shows it. */
export function sliceForSession(sessionId: string): ChatSlice {
    const state = useChatStore.getState();
    return (
        state.byId[sessionId] ?? {
            messages: [],
            sessionId,
            isStreaming: false,
            provider: state.provider,
            model: state.model,
            reasoningEffort: state.reasoningEffort,
            agentKey: state.agentKey,
            agentName: state.agentName,
            retry: null,
            queuedRuns: [],
            historyCursor: null,
            hasMoreHistory: false,
            loadingOlderHistory: false,
        }
    );
}

export function isTabStreaming(tabId: string | null): boolean {
    return chatSlice(tabId).isStreaming;
}

const EMPTY_MESSAGES: TuiMessage[] = [];

/** Reactive view of one tab's transcript, active or not. */
export function useTabMessages(tabId: string): TuiMessage[] {
    const active = useTabStore((state) => state.activeId);
    const sessionId = useTabStore(
        (state) => state.tabs.find((tab) => tab.id === tabId)?.sessionId ?? null,
    );
    return useChatStore((state) =>
        tabId === active
            ? state.messages
            : (state.byId[sessionId ?? draftKey(tabId)]?.messages ??
              EMPTY_MESSAGES),
    );
}

/** Reactive view of one tab's streaming flag, active or not. */
export function useTabStreaming(tabId: string): boolean {
    const active = useTabStore((state) => state.activeId);
    const sessionId = useTabStore(
        (state) => state.tabs.find((tab) => tab.id === tabId)?.sessionId ?? null,
    );
    return useChatStore((state) =>
        tabId === active
            ? state.isStreaming
            : (state.byId[sessionId ?? draftKey(tabId)]?.isStreaming ?? false),
    );
}

/**
 * True while the tab shows the launch screen: nothing has been asked yet.
 *
 * The launch screen is not a mode the app remembers — it is what an empty
 * conversation looks like. A tab that has loaded a session, is answering, or
 * holds a message is not launching, and a tab that has none of those is. One
 * definition, so the shell and anything that asks the same question cannot
 * disagree.
 */
export const selectIsLaunching = (state: ChatState): boolean =>
    state.messages.length === 0 &&
    !state.isStreaming &&
    state.sessionId === null;
