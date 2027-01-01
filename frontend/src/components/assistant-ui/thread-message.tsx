import { UserMessageAttachments } from "@/components/assistant-ui/attachment";
import { CodeRunTool } from "@/components/assistant-ui/code-run-tool";
import { DelegateTool } from "@/components/assistant-ui/delegate-tool";
import { isDelegateToolName } from "@/lib/delegate-display";
import {
    MarkdownBody,
    MarkdownText,
    useCopyToClipboard,
} from "@/components/assistant-ui/markdown-text";
import {
    Reasoning,
    ReasoningChainGroup,
    ThinkingIndicator,
} from "@/components/assistant-ui/reasoning";
import { ToolFallback } from "@/components/assistant-ui/tool-fallback";
import { TooltipIconButton } from "@/components/assistant-ui/tooltip-icon-button";
import { Button } from "@/components/ui/button";
import { ToolGroup } from "@/components/assistant-ui/tool-group";
import {
    buildTimelinePathMap,
    createTimelineGroupBy,
    readPartElapsedMs,
} from "@/lib/timeline-grouping";
import { readBackgroundTaskReference } from "@/lib/background-task";
import { truncateAfterMessage } from "@/lib/edit-user-message";
import { editMessage } from "@/lib/nova-api";
import { DRAFT_THREAD_ID } from "@/lib/nova-constants";
import {
    parseSubagentNotice,
    parseSubagentReport,
    resolveReportIdentity,
    type SubagentNotice,
    type SubagentReport,
} from "@/lib/subagent-notice";
import { readToolOutcome } from "@/lib/tool-outcome";
import { useBackgroundTaskStore } from "@/stores/background-task-store";
import { useConversationStore } from "@/stores/conversation-store";
import { useRewindStore } from "@/stores/rewind-store";
import { useNoticeStore } from "@/stores/notice-store";
import type { NovaBackgroundTaskStatus } from "@/types/nova";
import { MessagePrimitive, useAui, useAuiState } from "@assistant-ui/react";
import {
    CheckIcon,
    ChevronDownIcon,
    CopyIcon,
    FileText,
    PencilIcon,
    RotateCcwIcon,
} from "lucide-react";
import { memo, useMemo, useState, type FC } from "react";
import { useTranslation } from "react-i18next";
import { useShallow } from "zustand/shallow";

import { cn } from "@/lib/utils";

import {
    Collapsible,
    CollapsibleContent,
    CollapsibleTrigger,
} from "@/components/ui/collapsible";

import { AgentAvatar } from "./agent-avatar";
import { AssistantActionBar } from "./thread-assistant-actions";
import { MessageError } from "./thread-message-error";

function groupIndices(part: { type: string }): readonly number[] {
    return "indices" in part
        ? ((part as { indices?: readonly number[] }).indices ?? [])
        : [];
}

const ATTACHMENT_RE =
    /^<attachment name=(.*?)>\n([\s\S]*?)\n<\/attachment>\n\n([\s\S]*)$/;

// The body starts after the header line; blank lines right after it are
// separators, not content.
function subagentBody(text: string): string {
    const firstNewline = text.indexOf("\n");
    if (firstNewline === -1) return "";
    return text.slice(firstNewline + 1).replace(/^\n+/, "");
}

function readMessageVariant(message: unknown): string | null {
    if (!message || typeof message !== "object") return null;
    const custom = (message as { metadata?: { custom?: unknown } }).metadata
        ?.custom;
    if (!custom || typeof custom !== "object") return null;
    const variant = (custom as { variant?: unknown }).variant;
    return typeof variant === "string" ? variant : null;
}

function readUserText(message: unknown): string {
    if (!message || typeof message !== "object") return "";
    if ((message as { role?: unknown }).role !== "user") return "";
    const content = (message as { content?: unknown }).content;
    if (typeof content === "string") return content;
    const parts = (message as { parts?: unknown }).parts;
    if (!Array.isArray(parts)) return "";
    return parts
        .filter(
            (part): part is { type: string; text?: unknown } =>
                !!part &&
                typeof part === "object" &&
                (part as { type?: unknown }).type === "text",
        )
        .map((part) => String(part.text ?? ""))
        .join("\n");
}

const SubagentChip: FC<SubagentNotice & { body: string }> = ({
    target,
    status,
    task,
    body,
}) => {
    const { t } = useTranslation();
    const [open, setOpen] = useState(false);
    const isError = status === "error";
    return (
        <Collapsible
            open={open}
            onOpenChange={setOpen}
            className={cn(
                "max-w-full overflow-hidden rounded-xl border mb-4",
                isError
                    ? "border-rose-200/80 bg-rose-50/40"
                    : "border-border bg-muted/40",
            )}
        >
            <CollapsibleTrigger asChild>
                <button
                    type="button"
                    className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-xs text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30 focus-visible:ring-inset"
                >
                    <span aria-hidden="true">{"\u21A9"}</span>
                    {target ? (
                        <span className="truncate font-medium">
                            {t("thread.subagentFrom", { target })}
                        </span>
                    ) : null}
                    {task ? (
                        <span className="min-w-0 truncate" title={task}>
                            {"— "}
                            {task}
                        </span>
                    ) : null}
                    <span
                        className={cn(
                            "shrink-0 rounded-full px-2 py-0.5 font-medium",
                            isError
                                ? "bg-rose-100 text-rose-800"
                                : "bg-emerald-100 text-emerald-800",
                        )}
                    >
                        {isError
                            ? t("thread.subagentError")
                            : t("thread.subagentDone")}
                    </span>
                    <span className="ml-auto flex shrink-0 items-center gap-1">
                        <span className="hidden sm:inline">
                            {open
                                ? t("thread.subagentHideDetails")
                                : t("thread.subagentShowDetails")}
                        </span>
                        <ChevronDownIcon
                            className={cn(
                                "size-3.5 transition-transform duration-200 motion-reduce:transition-none",
                                open && "rotate-180",
                            )}
                            aria-hidden="true"
                        />
                    </span>
                </button>
            </CollapsibleTrigger>
            {body ? (
                <CollapsibleContent className="overflow-hidden data-[state=closed]:animate-collapsible-up data-[state=open]:animate-collapsible-down motion-reduce:data-[state=closed]:animate-none motion-reduce:data-[state=open]:animate-none">
                    <div className="border-t border-border px-3 py-2.5">
                        {/* A sub-agent answers in markdown, so the details pane
                            parses it. Plain pre-wrapped text rendered its
                            bullets, tables and fences as literal characters. */}
                        <MarkdownBody
                            text={body}
                            className="text-sm leading-relaxed text-foreground"
                        />
                    </div>
                </CollapsibleContent>
            ) : null}
        </Collapsible>
    );
};

const SubagentReportChip: FC<SubagentReport> = ({
    target,
    reportId,
    title,
    body,
}) => {
    const { t } = useTranslation();
    const [open, setOpen] = useState(false);
    const tasksById = useBackgroundTaskStore((state) => state.tasksById);
    const resolved = resolveReportIdentity(
        { target, reportId, title },
        tasksById,
    );
    const identity = resolved.target || reportId;
    return (
        <Collapsible
            open={open}
            onOpenChange={setOpen}
            className="max-w-full overflow-hidden rounded-xl border mb-4 border-border bg-muted/40"
        >
            <CollapsibleTrigger asChild>
                <button
                    type="button"
                    className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-xs text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/30 focus-visible:ring-inset"
                >
                    <span aria-hidden="true">{"\u21A9"}</span>
                    {identity ? (
                        <span className="truncate font-medium">
                            {t("thread.subagentFrom", { target: identity })}
                        </span>
                    ) : null}
                    {resolved.title ? (
                        <span
                            className="min-w-0 truncate"
                            title={resolved.title}
                        >
                            {"— "}
                            {resolved.title}
                        </span>
                    ) : null}
                    <span className="shrink-0 rounded-full bg-sky-100 px-2 py-0.5 font-medium text-sky-800">
                        {t("thread.subagentReport")}
                    </span>
                    <span className="ml-auto flex shrink-0 items-center gap-1">
                        <span className="hidden sm:inline">
                            {open
                                ? t("thread.subagentHideDetails")
                                : t("thread.subagentShowDetails")}
                        </span>
                        <ChevronDownIcon
                            className={cn(
                                "size-3.5 transition-transform duration-200 motion-reduce:transition-none",
                                open && "rotate-180",
                            )}
                            aria-hidden="true"
                        />
                    </span>
                </button>
            </CollapsibleTrigger>
            {body ? (
                <CollapsibleContent className="overflow-hidden data-[state=closed]:animate-collapsible-up data-[state=open]:animate-collapsible-down motion-reduce:data-[state=closed]:animate-none motion-reduce:data-[state=open]:animate-none">
                    <div className="border-t border-border px-3 py-2.5">
                        <MarkdownBody
                            text={body}
                            className="text-sm leading-relaxed text-foreground"
                        />
                    </div>
                </CollapsibleContent>
            ) : null}
        </Collapsible>
    );
};

const AssistantText: FC<{ text: string }> = ({ text }) => {
    const notice = parseSubagentNotice(text);
    if (!notice) {
        return <MarkdownText />;
    }
    return <SubagentChip {...notice} body={subagentBody(text)} />;
};

function parseAttachment(text: string): { name: string; text: string } | null {
    const match = text.match(ATTACHMENT_RE);
    if (!match) return null;
    return { name: match[1], text: match[3] };
}

const UserText: FC<{ text: string }> = ({ text }) => {
    const parsed = parseAttachment(text);
    if (parsed) {
        return (
            <div className="flex flex-col gap-2">
                <div className="flex items-center gap-2 rounded-lg border bg-muted/50 px-3 py-2 text-sm">
                    <FileText className="size-4 shrink-0 text-muted-foreground" />
                    <span className="truncate font-medium text-muted-foreground">
                        {parsed.name}
                    </span>
                </div>
                {parsed.text && (
                    <div className="wrap-break-word whitespace-pre-wrap rounded-2xl border bg-muted px-4 py-2.5 text-foreground">
                        {parsed.text}
                    </div>
                )}
            </div>
        );
    }
    return <>{text}</>;
};

const UserMessage: FC = () => {
    const { t } = useTranslation();
    const aui = useAui();
    const messageId = useAuiState((s) => s.message.id);
    const currentText = useAuiState((s) => readUserText(s.message));
    const isRunning = useAuiState((s) => s.thread.isRunning);
    const currentThreadId = useConversationStore(
        (state) => state.currentThreadId,
    );
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState("");
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    const { isCopied, copyToClipboard } = useCopyToClipboard();

    const canEdit =
        !isRunning && !!messageId && currentThreadId !== DRAFT_THREAD_ID;

    const startEdit = () => {
        // Attachment-wrapped text carries server decoration the edit
        // endpoint re-attaches itself; edit the plain user text.
        setDraft(parseAttachment(currentText)?.text ?? currentText);
        setError(null);
        setEditing(true);
    };

    const cancelEdit = () => {
        setEditing(false);
        setError(null);
    };

    const saveEdit = async () => {
        const text = draft.trim();
        if (!text || saving || !messageId) return;
        const sessionId = useConversationStore.getState().currentThreadId;
        if (sessionId === DRAFT_THREAD_ID) return;
        setSaving(true);
        setError(null);
        try {
            const result = await editMessage(sessionId, messageId, text);
            useConversationStore
                .getState()
                .setThreadMessages(sessionId, (previous) =>
                    truncateAfterMessage(previous, messageId, text),
                );
            setEditing(false);
            if (result.skipped?.length) {
                useNoticeStore
                    .getState()
                    .show(
                        t("composer.editSkippedFiles", {
                            count: result.skipped.length,
                        }),
                    );
            }
            // Same onReload path as the assistant Reload action: after the
            // truncation the last message is this edited user message, so
            // regenerate re-runs the turn on the new text.
            aui.thread().startRun({ parentId: messageId });
        } catch (caught) {
            const message =
                caught instanceof Error ? caught.message : String(caught);
            setError(message);
            useNoticeStore.getState().show(message);
        } finally {
            setSaving(false);
        }
    };

    return (
        <MessagePrimitive.Root
            data-slot="aui_user-message-root"
            className="group fade-in slide-in-from-bottom-1 grid animate-in auto-rows-auto grid-cols-[minmax(72px,1fr)_auto] content-start gap-y-2 duration-150 [&:where(>*)]:col-start-2"
            data-role="user"
        >
            <UserMessageAttachments />

            <div className="aui-user-message-content-wrapper relative col-start-2 min-w-0">
                {editing ? (
                    <div className="flex w-[min(480px,80vw)] flex-col gap-2">
                        <textarea
                            autoFocus
                            value={draft}
                            onChange={(event) => setDraft(event.target.value)}
                            onKeyDown={(event) => {
                                if (event.key === "Escape") {
                                    event.preventDefault();
                                    cancelEdit();
                                } else if (
                                    event.key === "Enter" &&
                                    (event.metaKey || event.ctrlKey)
                                ) {
                                    event.preventDefault();
                                    void saveEdit();
                                }
                            }}
                            rows={Math.min(
                                8,
                                Math.max(2, draft.split("\n").length),
                            )}
                            className="w-full resize-y rounded-2xl border border-user-bubble-border bg-user-bubble px-4 py-2.5 text-sm text-foreground shadow-[0_2px_8px_rgba(20,20,18,0.04)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40"
                        />
                        {error ? (
                            <p
                                role="alert"
                                className="text-xs text-destructive"
                            >
                                {error}
                            </p>
                        ) : null}
                        <div className="flex justify-end gap-2">
                            <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={cancelEdit}
                                disabled={saving}
                            >
                                {t("composer.editCancel")}
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                onClick={() => void saveEdit()}
                                disabled={!draft.trim() || saving}
                            >
                                {t("composer.editSaveAndResend")}
                            </Button>
                        </div>
                    </div>
                ) : (
                    <>
                        <div className="aui-user-message-content wrap-break-word whitespace-pre-wrap rounded-2xl border border-user-bubble-border bg-user-bubble px-4 py-2.5 text-foreground shadow-[0_2px_8px_rgba(20,20,18,0.04)] empty:hidden">
                            <MessagePrimitive.Parts
                                components={{
                                    Text: UserText,
                                }}
                            />
                        </div>
                        {canEdit || currentText.trim() ? (
                            <div className="mt-1 flex justify-end gap-1 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
                                {currentText.trim() ? (
                                    <TooltipIconButton
                                        tooltip={t("common.copy")}
                                        aria-label={t("common.copy")}
                                        onClick={() => {
                                            if (!isCopied)
                                                copyToClipboard(
                                                    parseAttachment(currentText)
                                                        ?.text ?? currentText,
                                                );
                                        }}
                                    >
                                        {isCopied ? (
                                            <CheckIcon />
                                        ) : (
                                            <CopyIcon />
                                        )}
                                    </TooltipIconButton>
                                ) : null}
                                {canEdit ? (
                                    <TooltipIconButton
                                        tooltip={t("composer.rewindToHere")}
                                        aria-label={t("composer.rewindToHere")}
                                        onClick={() => {
                                            useRewindStore
                                                .getState()
                                                .open(
                                                    currentThreadId,
                                                    messageId,
                                                    parseAttachment(
                                                        currentText,
                                                    )?.text ?? currentText,
                                                );
                                        }}
                                    >
                                        <RotateCcwIcon />
                                    </TooltipIconButton>
                                ) : null}
                                {canEdit ? (
                                    <TooltipIconButton
                                        tooltip={t("composer.editMessage")}
                                        aria-label={t("composer.editMessage")}
                                        onClick={startEdit}
                                    >
                                        <PencilIcon />
                                    </TooltipIconButton>
                                ) : null}
                            </div>
                        ) : null}
                    </>
                )}
            </div>
        </MessagePrimitive.Root>
    );
};

const AssistantMessage: FC<{ name: string; agentKey: string | null }> = ({
    name,
    agentKey,
}) => {
    // The avatar decides between the branded bot and a named agent's initial,
    // so this header and the composer chip cannot disagree.
    const parts = useAuiState(useShallow((s) => s.message.parts));
    const toolUIs = useAuiState((s) => s.tools.toolUIs);
    const groupBy = useMemo(
        () => createTimelineGroupBy(buildTimelinePathMap(parts, { toolUIs })),
        [parts, toolUIs],
    );

    const visibleToolIndices = useMemo(() => {
        const indices = new Set<number>();
        parts.forEach((part, index) => {
            if (part.type !== "tool-call") return;
            const name = part.toolName ?? "";
            if (name === "ask_user" || name === "todo_write") return;
            indices.add(index);
        });
        return indices;
    }, [parts]);

    const countVisibleTools = (indices: readonly number[]) =>
        indices.reduce(
            (total, index) =>
                visibleToolIndices.has(index) ? total + 1 : total,
            0,
        );

    const countThinking = (indices: readonly number[]) =>
        indices.reduce(
            (total, index) =>
                parts[index]?.type === "reasoning" ? total + 1 : total,
            0,
        );

    // The in-flight tool names itself in the chain header while the rest of
    // the turn is still waiting; the last running one wins.
    const runningToolName = (indices: readonly number[]): string | null => {
        for (let i = indices.length - 1; i >= 0; i -= 1) {
            const index = indices[i];
            const part = parts[index];
            if (
                part?.type === "tool-call" &&
                part.status?.type === "running" &&
                visibleToolIndices.has(index)
            ) {
                return part.toolName ?? null;
            }
        }
        return null;
    };

    // A detached background task can fail after its tool call already returned
    // a handle, so the card header needs the live task state, not just the
    // part. Subscribed per message by task id: selecting the whole map would
    // re-render every message in the thread on any task update.
    const backgroundTaskIds = useMemo(() => {
        const ids = new Set<string>();
        for (const part of parts) {
            if (part.type !== "tool-call") continue;
            const taskId = readBackgroundTaskReference(
                part.argsText,
                part.result,
            )?.taskId;
            if (taskId) ids.add(taskId);
        }
        return [...ids];
    }, [parts]);

    const backgroundTaskStatuses = useBackgroundTaskStore(
        useShallow((state) =>
            backgroundTaskIds.map(
                (id) => state.tasksById[id]?.status ?? null,
            ),
        ),
    );

    const erroredToolIndices = useMemo(() => {
        const stateByTaskId = new Map<string, NovaBackgroundTaskStatus | null>(
            backgroundTaskIds.map((id, i) => [id, backgroundTaskStatuses[i]]),
        );
        const failed = new Set<number>();
        parts.forEach((part, index) => {
            if (part.type !== "tool-call") return;
            const taskId = readBackgroundTaskReference(
                part.argsText,
                part.result,
            )?.taskId;
            const backgroundState = taskId
                ? (stateByTaskId.get(taskId) ?? null)
                : null;
            if (
                readToolOutcome(part.status, part.isError, backgroundState)
                    .errored
            ) {
                failed.add(index);
            }
        });
        return failed;
    }, [parts, backgroundTaskIds, backgroundTaskStatuses]);

    const countErroredTools = (indices: readonly number[]) =>
        indices.reduce(
            (total, index) => (erroredToolIndices.has(index) ? total + 1 : total),
            0,
        );

    const segmentElapsedMs = (indices: readonly number[]): number | null => {
        let total = 0;
        let hasElapsed = false;
        for (const index of indices) {
            const part = parts[index];
            if (!part || part.type !== "reasoning") continue;
            const value = readPartElapsedMs(part);
            if (value == null) continue;
            total += value;
            hasElapsed = true;
        }
        return hasElapsed ? total : null;
    };

    return (
        <MessagePrimitive.Root
            data-slot="aui_assistant-message-root"
            data-role="assistant"
            className="fade-in slide-in-from-bottom-1 flex animate-in flex-col gap-y-2 duration-150"
        >
            <div className="flex min-w-0 items-center gap-2 leading-none">
                <AgentAvatar agentKey={agentKey ?? ""} name={name} size="lg" />
                <span className="text-[12px] font-medium tracking-[0.01em] text-weak-strong">
                    {name}
                </span>
            </div>

            <div
                data-slot="aui_assistant-message-content"
                className="wrap-break-word min-w-0 text-foreground leading-relaxed flex flex-col gap-2"
            >
                <MessagePrimitive.GroupedParts
                    groupBy={groupBy}
                    indicator="empty"
                >
                    {({ part, children }) => {
                        switch (part.type) {
                            case "group-chainOfThought":
                                return (
                                    <ReasoningChainGroup
                                        status={part.status}
                                        toolCount={countVisibleTools(
                                            groupIndices(part),
                                        )}
                                        thinkingCount={countThinking(
                                            groupIndices(part),
                                        )}
                                        elapsedMs={segmentElapsedMs(
                                            groupIndices(part),
                                        )}
                                        activeToolName={runningToolName(
                                            groupIndices(part),
                                        )}
                                    >
                                        {children}
                                    </ReasoningChainGroup>
                                );
                            case "group-reasoning":
                                return <>{children}</>;
                            case "group-tool":
                                return (
                                    <ToolGroup
                                        variant="timeline"
                                        count={countVisibleTools(
                                            groupIndices(part),
                                        )}
                                        erroredCount={countErroredTools(
                                            groupIndices(part),
                                        )}
                                    >
                                        {children}
                                    </ToolGroup>
                                );
                            case "group-tool-standalone":
                                return (
                                    <ToolGroup
                                        variant="standalone"
                                        count={countVisibleTools(
                                            groupIndices(part),
                                        )}
                                        erroredCount={countErroredTools(
                                            groupIndices(part),
                                        )}
                                    >
                                        {children}
                                    </ToolGroup>
                                );
                            case "group-blank":
                                return null;
                            case "text":
                                return (
                                    <AssistantText
                                        text={
                                            "text" in part
                                                ? String(
                                                      (
                                                          part as {
                                                              text?: unknown;
                                                          }
                                                      ).text ?? "",
                                                  )
                                                : ""
                                        }
                                    />
                                );
                            case "reasoning":
                                return (
                                    <Reasoning
                                        elapsedMs={readPartElapsedMs(part)}
                                    />
                                );
                            case "tool-call": {
                                const { toolUI, ...toolProps } = part;
                                if (part.toolName === "ask_user") return null;
                                if (part.toolName === "code_run")
                                    return <CodeRunTool {...toolProps} />;
                                if (part.toolName === "todo_write") return null;
                                if (isDelegateToolName(part.toolName)) {
                                    return <DelegateTool {...toolProps} />;
                                }
                                return (
                                    toolUI ?? <ToolFallback {...toolProps} />
                                );
                            }
                            case "indicator":
                                return <ThinkingIndicator />;
                            default:
                                return null;
                        }
                    }}
                </MessagePrimitive.GroupedParts>
                <MessageError />
            </div>

            <div
                data-slot="aui_assistant-message-footer"
                className="relative min-h-7 pt-1.5"
            >
                <AssistantActionBar />
            </div>
        </MessagePrimitive.Root>
    );
};

/**
 * Memoised: the message list re-renders on every streamed token, and only the
 * message being written into has new content. Without this, every earlier
 * message in the thread re-renders per token.
 */
export const ThreadMessage = memo(function ThreadMessage({
    assistantName = "Nova",
    assistantAgentKey = null,
}: {
    assistantName?: string;
    assistantAgentKey?: string | null;
}) {
    const role = useAuiState((s) => s.message.role);
    const variant = useAuiState((s) => readMessageVariant(s.message));
    const userText = useAuiState((s) => readUserText(s.message));

    if (role === "user") {
        // The server-set `variant` decides whether a message is a sub-agent
        // notice; parseSubagentNotice only reads back the header the backend
        // wrote into the content. Keeping the two apart stops a user pasting
        // something that looks like a report from rendering as one.
        if (variant === "subagent") {
            const notice = parseSubagentNotice(userText);
            return (
                <div
                    data-role="subagent"
                    className="fade-in slide-in-from-bottom-1 animate-in duration-150"
                >
                    <SubagentChip
                        {...(notice ?? {
                            target: "",
                            status: "done" as const,
                            task: "",
                        })}
                        body={notice ? subagentBody(userText) : userText}
                    />
                </div>
            );
        }
        if (variant === "steer") {
            const report = parseSubagentReport(userText);
            if (report) {
                return (
                    <div
                        data-role="subagent-report"
                        className="fade-in slide-in-from-bottom-1 animate-in duration-150"
                    >
                        <SubagentReportChip {...report} />
                    </div>
                );
            }
        }
        return <UserMessage />;
    }
    return (
        <AssistantMessage name={assistantName} agentKey={assistantAgentKey} />
    );
});
