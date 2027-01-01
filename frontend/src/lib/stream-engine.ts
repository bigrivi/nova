import type { ThreadMessageLike } from "@assistant-ui/react";

import type { ApprovalPending } from "../stores/approval-store";
import type { RetryState } from "../stores/reasoning-store";
import type { NovaStreamEvent } from "../types/nova";
import { DEFAULT_AGENT_KEY, DRAFT_THREAD_ID } from "./nova-constants";
import { createOptimisticSessionTitle } from "./thread-messages";
import { randomId } from "./utils";
import { upsertThread } from "./thread-summary";
import {
    applyStreamEvent,
    describeStreamSideEffects,
    extractApprovalRequest,
    extractSessionId,
    mergeMessagesById,
    throwStreamError,
} from "./thread-stream";

export type StreamFlags = {
    requiresInput: boolean;
    pendingAskUser: { input: unknown } | null;
};

export type StreamHandlerEnv = {
    originThreadId: string;
    prompt: string;
    draftProjectId: string | null;
    agentKey: string | null;
    assistantMessageId: string;
    state: { activeThreadId: string };
    flags: StreamFlags;
};

/**
 * Event types that mutate the visible assistant message. Everything else is a
 * control frame (session handoff, compaction, approval, heartbeat, input gate).
 */
export const STREAM_PATCH_TYPES = new Set([
    "text-start",
    "text-delta",
    "reasoning-start",
    "reasoning-delta",
    "reasoning-end",
    "tool-input-start",
    "tool-input-available",
    "tool-output-available",
    "data-nova-tool-error",
]);

type Ref<T> = { current: T };

type ThreadMessagesUpdater =
    | ThreadMessageLike[]
    | ((messages: ThreadMessageLike[]) => ThreadMessageLike[]);

type MessagesByThreadUpdater = (
    previous: Record<string, ThreadMessageLike[]>,
) => Record<string, ThreadMessageLike[]>;

type ThreadsUpdater = (
    previous: import("../types/nova").NovaThreadSummary[],
) => import("../types/nova").NovaThreadSummary[];

/**
 * External state the stream engine reads and mutates. Injecting these keeps the
 * engine React-free and unit-testable: production wires React refs and setters,
 * tests wire plain objects and spies.
 */
export interface StreamEngineDeps {
    abortControllersRef: Ref<Map<string, AbortController>>;
    seenSequencesRef: Ref<Map<string, Set<number>>>;
    expectOwnActiveRef: Ref<Set<string>>;
    sessionIdRef: Ref<string>;
    currentThreadIdRef: Ref<string>;
    setThreadRunning: (threadId: string, running: boolean) => void;
    setThreadMessages: (
        threadId: string,
        updater: ThreadMessagesUpdater,
    ) => void;
    setMessagesByThreadId: (updater: MessagesByThreadUpdater) => void;
    setCurrentThreadId: (threadId: string) => void;
    setThreads: (updater: ThreadsUpdater) => void;
    runTransition: (fn: () => void) => void;
    reasoning: {
        setCompacting: (compacting: boolean) => void;
        appendCompactionDelta: (delta: string) => void;
        setRetry: (retry: RetryState | null) => void;
    };
    approval: {
        /**
         * `ApprovalPending` rather than a copy of it. This was an inline
         * structural type, so adding `toolName` to the store left this file
         * describing an older shape and every consumer stopped compiling.
         */
        setPendingForSession: (
            sessionId: string,
            pending: ApprovalPending | null,
        ) => void;
        setPending: (pending: ApprovalPending | null) => void;
        clearPendingForSession: (sessionId: string, requestId?: string) => void;
    };
    todo: { setActive: (input: unknown) => void };
    plan: {
        setPlan: (input: unknown) => void;
        updateStep: (stepId: string, status: string, note?: string) => void;
    };
    contextUsage: {
        setForSession: (
            sessionId: string,
            usage: { used: number; limit: number; percent: number },
        ) => void;
    };
    queue: {
        dropSteerByIds: (threadId: string, ids: string[]) => void;
        dropSteerPending: (threadId: string, count: number) => void;
    };
}

function getSeenSequences(
    seenSequencesRef: Ref<Map<string, Set<number>>>,
    threadId: string,
): Set<number> {
    let seen = seenSequencesRef.current.get(threadId);
    if (!seen) {
        seen = new Set<number>();
        seenSequencesRef.current.set(threadId, seen);
    }
    return seen;
}

/**
 * Migrate a draft/optimistic thread onto the real server session id: move the
 * abort controller and seen-sequence set, light the running flag on the new id,
 * merge buffered messages, take over the current view when the user is still on
 * the origin thread, and upsert the thread into the list.
 */
function handleSessionHandoff(
    event: NovaStreamEvent,
    env: StreamHandlerEnv,
    deps: StreamEngineDeps,
): void {
    const sessionId = extractSessionId(event);
    if (!sessionId || sessionId === env.state.activeThreadId) {
        return;
    }
    const previousThreadId = env.state.activeThreadId;
    env.state.activeThreadId = sessionId;

    const controller = deps.abortControllersRef.current.get(previousThreadId);
    if (controller) {
        deps.abortControllersRef.current.delete(previousThreadId);
        deps.abortControllersRef.current.set(sessionId, controller);
    }
    if (deps.expectOwnActiveRef.current.delete(previousThreadId)) {
        deps.expectOwnActiveRef.current.add(sessionId);
    }
    const seen = deps.seenSequencesRef.current.get(previousThreadId);
    if (seen) {
        deps.seenSequencesRef.current.delete(previousThreadId);
        deps.seenSequencesRef.current.set(sessionId, seen);
    }
    deps.setThreadRunning(previousThreadId, false);
    deps.setThreadRunning(sessionId, true);

    const takeOver = deps.sessionIdRef.current === previousThreadId;
    deps.runTransition(() => {
        deps.setMessagesByThreadId((previous) => {
            const sourceMessages = previous[previousThreadId] || [];
            const existing = previous[sessionId] || [];
            const next = {
                ...previous,
                [sessionId]: mergeMessagesById(existing, sourceMessages),
            };
            if (previousThreadId === DRAFT_THREAD_ID) {
                next[DRAFT_THREAD_ID] = [];
            }
            return next;
        });
        if (takeOver) {
            deps.sessionIdRef.current = sessionId;
            deps.setCurrentThreadId(sessionId);
        }
        deps.setThreads((previous) => {
            const withoutDraft =
                previousThreadId === DRAFT_THREAD_ID
                    ? previous.filter((thread) => thread.id !== DRAFT_THREAD_ID)
                    : previous;
            const existing = withoutDraft.find(
                (thread) => thread.id === sessionId,
            );
            return upsertThread(
                withoutDraft,
                existing ?? {
                    id: sessionId,
                    title: createOptimisticSessionTitle(env.prompt),
                    status: "regular",
                    workspace_dir: null,
                    project_id: env.draftProjectId,
                    pinned: false,
                    updated_at: Date.now(),
                    agent_key: env.agentKey ?? DEFAULT_AGENT_KEY,
                },
            );
        });
    });
}

/**
 * Reconcile delivered steers against the local queue bubbles. Mid-turn steer
 * frames carry no usable ids for ordinary user turns (backend quirk), so
 * removal is count/FIFO-based there; wake frames carry the inbox ids.
 */
function dropDeliveredSteers(
    deps: StreamEngineDeps,
    threadId: string,
    data: Record<string, unknown>,
): void {
    const rawIds = Array.isArray(data.ids) ? data.ids : [];
    const ids = rawIds.filter(
        (id): id is string => typeof id === "string" && id.length > 0,
    );
    if (ids.length > 0) {
        deps.queue.dropSteerByIds(threadId, ids);
    } else {
        deps.queue.dropSteerPending(
            threadId,
            typeof data.count === "number" ? data.count : 0,
        );
    }
}

function readCustomField(message: unknown, field: string): string {
    if (!message || typeof message !== "object") return "";
    const custom = (message as { metadata?: { custom?: unknown } }).metadata
        ?.custom;
    if (!custom || typeof custom !== "object") return "";
    const value = (custom as Record<string, unknown>)[field];
    return typeof value === "string" ? value : "";
}

/**
 * Insert the user message the server injected for this turn.
 *
 * A sub-agent completion runs as a headless turn nobody asked for, so the
 * client never created a message for it and the AI SDK protocol has no frame
 * that carries one. Without this the live view is a bare reply with nothing
 * above it, and the chip only appears after a reload, when the message finally
 * arrives from /api/sessions/{id}/messages. Identifying the message by its
 * variant rather than by a content prefix is what keeps the two paths in
 * agreement: a user pasting text that looks like a sub-agent report no longer
 * renders as one.
 *
 * Identity is the backend's assistant message id, which is minted per turn.
 * Keying on the text instead looks equivalent and is not: two sub-agent runs
 * that fail the same way produce byte-identical reports, and the second one
 * would be silently dropped as a duplicate.
 */
function handleInjectedMessage(
    event: NovaStreamEvent,
    env: StreamHandlerEnv,
    deps: StreamEngineDeps,
): void {
    const data = event.data ?? {};
    const variant = typeof data.variant === "string" ? data.variant : "";
    const text = typeof data.text === "string" ? data.text : "";
    // The backend mints this per turn, so it is the only honest identity for
    // "this wake, already inserted". Without it two runs whose reports happen
    // to be identical would collapse into one.
    const wakeFor = typeof data.messageId === "string" ? data.messageId : "";
    if (!variant || !text || !wakeFor) {
        return;
    }
    const threadId = env.state.activeThreadId;
    deps.runTransition(() => {
        deps.setThreadMessages(threadId, (previous) => {
            const present = previous.some(
                (message) => readCustomField(message, "wakeFor") === wakeFor,
            );
            if (present) {
                return previous;
            }
            const injected: ThreadMessageLike = {
                id: randomId(),
                role: "user",
                content: text,
                createdAt: new Date(),
                metadata: { custom: { variant, wakeFor } },
            };
            // Before the assistant message, not appended. resumeThreadStream
            // seeds that message before it reads a single frame, so by the time
            // this frame arrives it is already the last entry and an append
            // would drop the chip below the reply it introduces. Inserting at
            // the assistant's index puts the chip back on top; the fallback
            // only matters if the frame ever arrives without one.
            const assistantAt = previous.findIndex(
                (message) => message.id === env.assistantMessageId,
            );
            const at = assistantAt === -1 ? previous.length : assistantAt;
            return [...previous.slice(0, at), injected, ...previous.slice(at)];
        });
    });
    if (variant === "steer") {
        dropDeliveredSteers(deps, threadId, data);
    }
}

/**
 * The assistant message that owns a tool-call part, if any.
 *
 * A steer split reassigns env.assistantMessageId to a fresh placeholder, so a
 * late tool frame for a pre-steer call would otherwise upsert a duplicate part
 * into the new message. Routing by part ownership keeps it on the call that
 * started it. Text/reasoning frames carry no call id and stay on env.
 */
function findToolCallOwnerId(
    messages: ThreadMessageLike[],
    event: NovaStreamEvent,
): string | null {
    if (!event.type.startsWith("tool-") && event.type !== "data-nova-tool-error") {
        return null;
    }
    const fromData = event.data?.toolCallId;
    const toolCallId =
        event.toolCallId || (typeof fromData === "string" ? fromData : "");
    if (!toolCallId) {
        return null;
    }
    for (const message of messages) {
        if (
            message.role !== "assistant" ||
            typeof message.content === "string" ||
            !message.id
        ) {
            continue;
        }
        const owns = message.content.some(
            (part) =>
                part.type === "tool-call" && part.toolCallId === toolCallId,
        );
        if (owns) {
            return message.id;
        }
    }
    return null;
}

/**
 * Insert user messages the server folded into the running turn mid-flight.
 *
 * The backend persists each model step as its own assistant message with the
 * steer user message between them, so the live view splits the same way: the
 * pre-steer assistant keeps the text streamed so far, the steer messages
 * follow it, and a fresh empty assistant placeholder takes over env so
 * post-steer deltas land after the steer bubble instead of above it.
 * Identity/dedupe mirrors the wake chip: `wakeFor` is the backend message id,
 * so a replayed frame never inserts (or splits) twice.
 */
function handleSteerMessage(
    event: NovaStreamEvent,
    env: StreamHandlerEnv,
    deps: StreamEngineDeps,
): void {
    const data = event.data ?? {};
    type SteerEntry = { id: string; content: string };
    const entries: SteerEntry[] = [];
    const rawMessages = Array.isArray(data.messages) ? data.messages : [];
    for (const raw of rawMessages) {
        if (!raw || typeof raw !== "object") {
            continue;
        }
        const entry = raw as Record<string, unknown>;
        const id = typeof entry.id === "string" ? entry.id : "";
        const displayText =
            typeof entry.display_text === "string" ? entry.display_text : "";
        const content =
            typeof entry.content === "string" ? entry.content : "";
        const text = displayText || content;
        if (!text) {
            continue;
        }
        entries.push({ id, content: text });
    }
    if (entries.length === 0) {
        const text = typeof data.text === "string" ? data.text : "";
        const id = typeof data.messageId === "string" ? data.messageId : "";
        if (text) {
            entries.push({ id, content: text });
        }
    }
    const threadId = env.state.activeThreadId;
    if (entries.length > 0) {
        // Set only when the updater actually splits; zustand runs updaters
        // synchronously, so this is reliable by the time setThreadMessages
        // returns. A fully deduped replay leaves it empty and never re-splits.
        let splitAssistantId = "";
        deps.runTransition(() => {
            deps.setThreadMessages(threadId, (previous) => {
                const seen = new Set(
                    previous
                        .map((message) => readCustomField(message, "wakeFor"))
                        .filter((wakeFor) => wakeFor.length > 0),
                );
                const injected: ThreadMessageLike[] = [];
                for (const entry of entries) {
                    if (entry.id) {
                        if (seen.has(entry.id)) {
                            continue;
                        }
                        seen.add(entry.id);
                    }
                    injected.push({
                        id: entry.id || randomId(),
                        role: "user",
                        content: entry.content,
                        createdAt: new Date(),
                        metadata: {
                            custom: { variant: "steer", wakeFor: entry.id },
                        },
                    });
                }
                if (injected.length === 0) {
                    return previous;
                }
                const assistantAt = env.assistantMessageId
                    ? previous.findIndex(
                          (message) => message.id === env.assistantMessageId,
                      )
                    : -1;
                if (assistantAt === -1) {
                    return [...previous, ...injected];
                }
                splitAssistantId = randomId();
                const placeholder: ThreadMessageLike = {
                    id: splitAssistantId,
                    role: "assistant",
                    content: "",
                    createdAt: new Date(),
                };
                return [
                    ...previous.slice(0, assistantAt + 1),
                    ...injected,
                    placeholder,
                    ...previous.slice(assistantAt + 1),
                ];
            });
        });
        if (splitAssistantId) {
            env.assistantMessageId = splitAssistantId;
        }
    }
    dropDeliveredSteers(deps, threadId, data);
}

/**
 * Control-frame handlers that fully consume an event (no message patch). Adding
 * a new control frame means registering a handler here, not editing a branch
 * chain (open for extension, closed for modification).
 */
const TERMINAL_HANDLERS: Record<
    string,
    (
        event: NovaStreamEvent,
        env: StreamHandlerEnv,
        deps: StreamEngineDeps,
    ) => void
> = {
    "data-nova-wake": handleInjectedMessage,
    "data-nova-steer": handleSteerMessage,
    "data-nova-session": handleSessionHandoff,
    "data-nova-compaction-start": (_event, _env, deps) =>
        deps.reasoning.setCompacting(true),
    "data-nova-compaction-delta": (event, _env, deps) =>
        deps.reasoning.appendCompactionDelta(String(event.data?.delta || "")),
    "data-nova-compaction-end": (_event, _env, deps) =>
        deps.reasoning.setCompacting(false),
    // The provider is waiting to re-send a request and has said why. Rendered
    // as a transient line rather than as part of the answer, because it
    // describes a wait that is happening now.
    "data-nova-retry": (event, _env, deps) => {
        const data = event.data ?? {};
        deps.reasoning.setRetry({
            attempt: Number(data.attempt ?? 0),
            total: Number(data.total ?? 0),
            reason: String(data.reason ?? ""),
        });
    },
    "data-nova-heartbeat": () => {},
    "data-nova-approval-required": (event, env, deps) => {
        const threadId = env.state.activeThreadId;
        const pending = {
            sessionId: threadId,
            ...extractApprovalRequest(event),
        };
        deps.approval.setPendingForSession(threadId, pending);
        if (threadId === deps.currentThreadIdRef.current) {
            deps.approval.setPending(pending);
        }
    },
    // The retraction paired with approval-required: a replayed take-back clears
    // a dialog for an approval that was already answered, so a resume never
    // resurrects a ghost prompt that 404s when acted on.
    "data-nova-approval-resolved": (event, env, deps) => {
        const requestId = event.data?.requestId
            ? String(event.data.requestId)
            : undefined;
        if (requestId) {
            deps.approval.clearPendingForSession(
                env.state.activeThreadId,
                requestId,
            );
        } else {
            deps.approval.clearPendingForSession(env.state.activeThreadId);
        }
    },
    "data-nova-input-required": (_event, env) => {
        env.flags.requiresInput = true;
    },
    "data-nova-context": (event, env, deps) => {
        const data = event.data ?? {};
        const used = Number(data.used ?? 0);
        const limit = Number(data.limit ?? 0);
        const percent = Number(data.percent ?? 0);
        if (
            !Number.isFinite(used) ||
            !Number.isFinite(limit) ||
            !Number.isFinite(percent) ||
            limit <= 0
        ) {
            return;
        }
        deps.contextUsage.setForSession(env.state.activeThreadId, {
            used,
            limit,
            percent,
        });
    },
};

/**
 * Route one stream event: dedupe by sequence, dispatch control frames through
 * the terminal handler table, capture ask-user/todo side effects, then apply
 * message patches. Behaviour matches the original inline handler exactly.
 */
export function handleStreamEvent(
    event: NovaStreamEvent,
    env: StreamHandlerEnv,
    deps: StreamEngineDeps,
): void {
    const threadId = env.state.activeThreadId;
    const sequence = event.sequence;
    if (sequence != null) {
        const seen = getSeenSequences(deps.seenSequencesRef, threadId);
        if (seen.has(sequence)) {
            return;
        }
        seen.add(sequence);
    }

    const terminal = TERMINAL_HANDLERS[event.type];
    if (terminal) {
        terminal(event, env, deps);
        return;
    }

    // Anything that is not a retry frame means the request moved on, so a retry
    // line still on screen is stale. Cleared here rather than on a timer: only
    // the stream knows when the wait ended, and a timer would either cut a long
    // retry short or leave the line up after it had succeeded.
    deps.reasoning.setRetry(null);

    if (event.type === "error") {
        throwStreamError(event);
    }

    if (event.type === "tool-input-available") {
        for (const sideEffect of describeStreamSideEffects(event)) {
            if (sideEffect.kind === "ask-user") {
                env.flags.pendingAskUser = { input: sideEffect.input };
            } else if (sideEffect.kind === "todo-active") {
                deps.todo.setActive(sideEffect.input);
            } else if (sideEffect.kind === "plan-write") {
                deps.plan.setPlan(sideEffect.input);
            } else {
                deps.plan.updateStep(
                    sideEffect.stepId,
                    sideEffect.status,
                    sideEffect.note,
                );
            }
        }
    }

    if (STREAM_PATCH_TYPES.has(event.type)) {
        const target = env.state.activeThreadId;
        const assistantMessageId = env.assistantMessageId;
        deps.setThreadMessages(target, (previous) =>
            applyStreamEvent(previous, event, {
                assistantMessageId:
                    findToolCallOwnerId(previous, event) ?? assistantMessageId,
            }),
        );
    }
}
