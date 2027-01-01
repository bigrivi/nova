import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import type { ThreadMessageLike } from "@assistant-ui/react";
import {
    AuiConfig,
    CompositeAttachmentAdapter,
    SimpleImageAttachmentAdapter,
    SimpleTextAttachmentAdapter,
    Tools,
    useExternalStoreRuntime,
} from "@assistant-ui/react";

import { toolkit } from "../../components/assistant-ui/toolkit";
import { useComposerStore } from "../../stores/composer-store";
import {
    selectActiveThreadListId,
    selectIsRunning,
    useConversationStore,
} from "../../stores/conversation-store";
import {
    clearGoal,
    compactSession,
    fetchSessionContext,
    fetchSlashCommands,
    getGoal,
    getSessionLoop,
    listMessages,
    pauseGoal,
    resumeGoal,
    setGoal,
    setLoop,
    steerChat,
    updateLoop,
} from "../../lib/nova-api";
import {
    formatGoal,
    formatLoop,
    parseBuiltinSlash,
    parseLoopSetArgs,
    type ParsedBuiltinSlash,
} from "../../lib/builtin-slash";
import { requestCompletionNotificationPermission } from "../../lib/completion-notifications";
import { toThreadMessages } from "../../lib/history-messages";
import { DRAFT_THREAD_ID } from "../../lib/nova-constants";
import { expandSlashPrompt } from "../../lib/slash-command";
import { useBtwStore } from "../../stores/btw-store";
import { usePrCommentsStore } from "../../stores/pr-comments-store";
import { useChangesStore } from "../../stores/changes-store";
import { useContextUsageStore } from "../../stores/context-usage-store";
import { useApprovalStore } from "../../stores/approval-store";
import { useNoticeStore } from "../../stores/notice-store";
import { useQueueStore, type QueuedItem } from "../../stores/queue-store";
import type { NovaAttachmentData } from "../../types/nova";

/** Stable empty buffer so an empty thread never churns the runtime's input. */
const EMPTY_MESSAGES: ThreadMessageLike[] = [];

/**
 * Stable identity converter. The library compares `convertMessage` by reference
 * to decide whether a store update is cheap (same messages + isRunning) or a
 * full re-conversion; a fresh arrow function here would flush that cache on every
 * adapter sync and regenerate the pre-first-token loading placeholder, making a
 * title-frame update flash the loading indicator. Keep this at module scope.
 */
const passthroughMessage = (message: ThreadMessageLike) => message;

const attachmentsAdapter = new CompositeAttachmentAdapter([
    new SimpleImageAttachmentAdapter(),
    new SimpleTextAttachmentAdapter(),
]);

/** Tools are registry-bound (`toolkit` is a module constant), so build once. */
const config = AuiConfig({ tools: Tools({ toolkit }) });

export interface NovaRuntimeDeps {
    setThreadMessages: (
        threadId: string,
        messages: ThreadMessageLike[],
    ) => void;
    submitPrompt: (
        prompt: string,
        attachments?: NovaAttachmentData[],
        titlePrompt?: string,
    ) => Promise<void>;
    /** Active workspace for slash-command expansion on submit. */
    slashWorkspaceDir?: string | null;
    regenerate: () => Promise<void>;
    handleCancel: (threadId?: string) => Promise<void>;
    switchToDraftThread: (projectId?: string | null) => void;
    selectThread: (threadId: string) => void;
    handleRenameThread: (threadId: string, newTitle: string) => Promise<void>;
    handleDeleteThread: (threadId: string) => Promise<void>;
}

/**
 * Assemble the assistant-ui external-store runtime and the tool registry, and
 * own `handleComposerSubmit` which bridges runtime-managed attachments with the
 * conversation's `submitPrompt`.
 */
export function useNovaRuntime(deps: NovaRuntimeDeps) {
    const {
        setThreadMessages,
        submitPrompt,
        regenerate,
        handleCancel: cancelThread,
        switchToDraftThread,
        selectThread,
        handleRenameThread,
        handleDeleteThread,
    } = deps;

    // Conversation state is read straight from the store; only the action
    // callbacks still arrive as deps, so the runtime no longer depends on the
    // shell to thread five state fields through on every render.
    const { t } = useTranslation();
    const currentThreadId = useConversationStore(
        (state) => state.currentThreadId,
    );
    const currentMessages =
        useConversationStore(
            (state) => state.messagesByThreadId[state.currentThreadId],
        ) ?? EMPTY_MESSAGES;
    const isRunning = useConversationStore(selectIsRunning);
    const threads = useConversationStore((state) => state.threads);
    const activeThreadListId = useConversationStore(selectActiveThreadListId);

    const onCancel = useCallback(() => {
        return cancelThread();
    }, [cancelThread]);
    const setMessages = useCallback(
        (messages: readonly ThreadMessageLike[]) => {
            setThreadMessages(currentThreadId, [...messages]);
        },
        [setThreadMessages, currentThreadId],
    );
    const onResumeToolCall = useCallback(
        (options: { payload?: unknown }) => {
            void submitPrompt(String(options.payload ?? ""));
        },
        [submitPrompt],
    );

    const runtime = useExternalStoreRuntime({
        messages: currentMessages,
        isRunning,
        onNew: async () => {},
        onCancel,
        onReload: async () => {
            await regenerate();
        },
        convertMessage: passthroughMessage,
        setMessages,
        onResumeToolCall,
        adapters: {
            attachments: attachmentsAdapter,
            threadList: {
                threadId: activeThreadListId,
                threads,
                archivedThreads: [],
                onSwitchToNewThread: switchToDraftThread,
                onSwitchToThread: selectThread,
                onRename: handleRenameThread,
                onDelete: handleDeleteThread,
            },
        },
    });

    /**
     * Run a built-in slash command (`/goal`, `/loop`, `/compact`, `/context`,
     * `/clear`, `/new`, `/btw`, `/pr-comments`, `/diff`) instead of sending it as a prompt. Reads run even
     * while streaming; writes (goal/loop set and actions, compact) refuse
     * with a notice until the turn ends. `/new` and `/clear` follow the
     * existing primitives' own behaviour. Every failure lands in the notice
     * store with the backend `detail` verbatim; nothing throws to the shell.
     */
    async function handleBuiltinSlash(parsed: ParsedBuiltinSlash) {
        const notice = (message: string) =>
            useNoticeStore.getState().show(message);
        const fail = (error: unknown) =>
            notice(error instanceof Error ? error.message : String(error));
        const state = useConversationStore.getState();
        const sessionId =
            state.currentThreadId === DRAFT_THREAD_ID
                ? null
                : state.currentThreadId;
        const streaming = selectIsRunning(state);
        const lowered = parsed.args.toLowerCase();
        const needSession = () => notice(t("composer.builtinNeedSession"));
        const busyWait = () => notice(t("composer.builtinBusyWait"));
        const clearComposer = () => useComposerStore.getState().clear();

        try {
            switch (parsed.command) {
                case "new": {
                    if (!sessionId) {
                        notice(t("composer.builtinAlreadyNew"));
                        clearComposer();
                        return;
                    }
                    switchToDraftThread();
                    return;
                }
                case "clear": {
                    if (!sessionId) {
                        clearComposer();
                        return;
                    }
                    setThreadMessages(sessionId, []);
                    useContextUsageStore.getState().clearSession(sessionId);
                    clearComposer();
                    notice(t("composer.builtinCleared"));
                    return;
                }
                case "context": {
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    const usage = await fetchSessionContext(sessionId);
                    clearComposer();
                    if (!usage) {
                        notice(t("composer.builtinContextUnavailable"));
                        return;
                    }
                    useContextUsageStore
                        .getState()
                        .setForSession(sessionId, usage);
                    const lines = [
                        `Context ${usage.used}/${usage.limit} (${usage.percent}%)`,
                    ];
                    if (usage.breakdown) {
                        const b = usage.breakdown;
                        lines.push(
                            `messages ${b.messages_tokens} · overhead ${b.prompt_overhead_tokens} · images ${b.image_messages}`,
                        );
                        for (const [role, bucket] of Object.entries(
                            b.by_role,
                        )) {
                            lines.push(`${role}: ${bucket.tokens} (${bucket.count})`);
                        }
                    }
                    notice(lines.join("\n"));
                    return;
                }
                case "compact": {
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    if (streaming) {
                        busyWait();
                        return;
                    }
                    const result = await compactSession(sessionId);
                    clearComposer();
                    if (!result.compacted) {
                        notice(t("composer.builtinNothingToCompact"));
                        return;
                    }
                    const records = await listMessages(sessionId);
                    setThreadMessages(sessionId, toThreadMessages(records));
                    const usage = await fetchSessionContext(sessionId);
                    if (usage) {
                        useContextUsageStore
                            .getState()
                            .setForSession(sessionId, usage);
                    }
                    notice(t("composer.builtinCompacted"));
                    return;
                }
                case "goal": {
                    const verb = lowered;
                    const isRead = verb === "" || verb === "status";
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    if (!isRead && streaming) {
                        busyWait();
                        return;
                    }
                    clearComposer();
                    if (isRead) {
                        const goal = await getGoal(sessionId);
                        notice(
                            goal
                                ? formatGoal(goal)
                                : t("composer.builtinNoGoal"),
                        );
                        return;
                    }
                    if (verb === "pause" || verb === "resume") {
                        const goal =
                            verb === "pause"
                                ? await pauseGoal(sessionId)
                                : await resumeGoal(sessionId);
                        notice(goal ? formatGoal(goal) : `Goal ${verb === "pause" ? "paused" : "active"}`);
                        return;
                    }
                    if (verb === "clear") {
                        await clearGoal(sessionId);
                        notice(t("composer.builtinGoalCleared"));
                        return;
                    }
                    const goal = await setGoal(sessionId, parsed.args);
                    notice(
                        goal
                            ? `${t("composer.builtinGoalSet")} ${formatGoal(goal)}`
                            : t("composer.builtinGoalSet"),
                    );
                    return;
                }
                case "btw": {
                    // A read like goal/loop status: allowed while streaming,
                    // and the answer never joins the conversation.
                    if (!parsed.args) {
                        notice(t("composer.builtinBtwUsage"));
                        clearComposer();
                        return;
                    }
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    clearComposer();
                    useBtwStore.getState().open(sessionId, parsed.args);
                    return;
                }
                case "pr-comments": {
                    // A read like /btw: allowed while streaming, extra args
                    // ignored, and nothing joins the conversation.
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    clearComposer();
                    usePrCommentsStore.getState().open(sessionId);
                    return;
                }
                case "diff": {
                    // A read like /pr-comments: allowed while streaming,
                    // extra args ignored, and nothing joins the conversation.
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    clearComposer();
                    useChangesStore.getState().open(sessionId);
                    return;
                }
                case "loop": {
                    const isRead = lowered === "" || lowered === "status";
                    const isAction =
                        lowered === "pause" ||
                        lowered === "resume" ||
                        lowered === "stop";
                    if (!sessionId) {
                        needSession();
                        clearComposer();
                        return;
                    }
                    if (!isRead && streaming) {
                        busyWait();
                        return;
                    }
                    clearComposer();
                    if (isRead) {
                        const loop = await getSessionLoop(sessionId);
                        notice(
                            loop
                                ? formatLoop(loop)
                                : t("composer.builtinNoLoop"),
                        );
                        return;
                    }
                    if (isAction) {
                        const action = lowered as "pause" | "resume" | "stop";
                        const loop = await updateLoop(sessionId, action);
                        notice(
                            loop
                                ? formatLoop(loop)
                                : action === "stop"
                                  ? t("composer.builtinLoopStopped")
                                  : `Loop ${action === "pause" ? "paused" : "active"}`,
                        );
                        return;
                    }
                    const loop = await setLoop(
                        sessionId,
                        parseLoopSetArgs(parsed.args),
                    );
                    notice(formatLoop(loop));
                    return;
                }
            }
        } catch (error) {
            clearComposer();
            fail(error);
        }
    }

    async function handleComposerSubmit() {
        const rawPrompt = useComposerStore.getState().text.trim();
        if (!rawPrompt) {
            return;
        }
        const builtin = parseBuiltinSlash(rawPrompt);
        if (builtin) {
            await handleBuiltinSlash(builtin);
            return;
        }
        requestCompletionNotificationPermission();
        let prompt = rawPrompt;
        let titlePrompt: string | undefined;
        if (rawPrompt.startsWith("/")) {
            const state = useConversationStore.getState();
            const catalog = await fetchSlashCommands({
                sessionId:
                    state.currentThreadId === DRAFT_THREAD_ID
                        ? null
                        : state.currentThreadId,
                workspaceDir: deps.slashWorkspaceDir ?? null,
            });
            const expanded = expandSlashPrompt(rawPrompt, catalog);
            if (expanded !== rawPrompt) {
                prompt = expanded;
                titlePrompt = rawPrompt;
            }
        }
        const composerState = runtime.thread.composer.getState();
        const pendingAttachments = composerState.attachments;

        let processedAttachments: NovaAttachmentData[] | undefined;
        if (pendingAttachments.length > 0) {
            processedAttachments = [];
            for (const att of pendingAttachments) {
                if (att.status.type === "complete" && att.content) {
                    processedAttachments.push(att as NovaAttachmentData);
                } else if (att.status.type === "requires-action" && att.file) {
                    const result = await attachmentsAdapter.send(
                        att as unknown as Parameters<
                            typeof attachmentsAdapter.send
                        >[0],
                    );
                    processedAttachments.push(result as NovaAttachmentData);
                }
            }
            runtime.thread.composer.clearAttachments();
        }

        if (isRunning) {
            // Prefer a server steer (delivered at the next step boundary);
            // fall back to a local queue item the stream controller drains
            // when the running turn finishes. Either way snapshot the
            // expanded prompt and processed attachments, then clear the
            // composer exactly like a normal send does (attachments were
            // already cleared above). A pending approval owns the turn, so
            // steering is skipped then (and on the draft, which has no
            // server session yet).
            const threadId = useConversationStore.getState().currentThreadId;
            const approvalPending =
                (useApprovalStore.getState().pendingBySession[threadId]
                    ?.length ?? 0) > 0;
            const canSteer = threadId !== DRAFT_THREAD_ID && !approvalPending;
            let steerResult: Awaited<ReturnType<typeof steerChat>> = null;
            if (canSteer) {
                steerResult = await steerChat(threadId, {
                    message: prompt,
                    displayText: titlePrompt,
                    attachments: processedAttachments,
                });
            }
            const queued: Omit<QueuedItem, "id"> = { text: prompt };
            if (processedAttachments) {
                queued.attachments = processedAttachments;
            }
            if (titlePrompt !== undefined) {
                queued.titlePrompt = titlePrompt;
            }
            if (steerResult != null) {
                queued.steer = true;
                queued.steerId = steerResult.item_id;
            } else if (canSteer) {
                useNoticeStore.getState().show(t("composer.steerUnavailable"));
            }
            useQueueStore.getState().enqueue(threadId, queued);
            useComposerStore.getState().clear();
            return;
        }

        await deps.submitPrompt(prompt, processedAttachments, titlePrompt);
    }

    return { runtime, config, handleComposerSubmit };
}
