import { ApprovalDialog } from "@/components/assistant-ui/approval-dialog";
import { AskUserTool } from "@/components/assistant-ui/ask-user-tool";
import { useZoom } from "@/lib/use-zoom";
import { useApprovalStore } from "@/stores/approval-store";
import {
    useAskUserStore,
    type ActiveAskUser,
} from "@/stores/ask-user-store";
import type { ModelOption } from "./elements/model-selector";
import type { NovaAgent, NovaModelRecord } from "@/types/nova";
import { AuiIf, ThreadPrimitive, useAui } from "@assistant-ui/react";
import type { KeyboardEvent, RefObject } from "react";
import { type FC, useCallback, useEffect, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { ComposerContextBar } from "./composer-context-bar";
import { ComposerShell } from "./composer-shell";

import { CompactionBanner } from "./thread-compaction-banner";
import { EmptyState } from "./thread-empty-state";
import { PluginContributionsPanel } from "./plugin-contributions";
import { ThreadHistoryPagination } from "./thread-history-pagination";
import { ThreadMessage } from "./thread-message";
import { ThreadScrollToBottom } from "./thread-scroll-to-bottom";
import { ThreadStickyComposer } from "./thread-sticky-composer";
import type { ThreadComposerContextBarProps } from "./thread-sticky-composer";
import type { ContextUsage } from "../../stores/context-usage-store";

type ThreadProps = {
    composerRef: RefObject<HTMLTextAreaElement | null>;
    composer: {
        isRunning: boolean;
        onSubmit: () => void;
        onCancel: () => void;
        onKeyDown: (event: KeyboardEvent<HTMLTextAreaElement>) => void;
    };
    modelSelection: {
        models: NovaModelRecord[];
        options: ModelOption[];
        selectedModelId: string | null;
        onSelect: (modelId: string) => void;
        effort: string | null;
        onEffortChange: (effort: string) => void;
    };
    agentSelection: {
        agents: NovaAgent[];
        selectedAgentKey: string | null;
        onSelect: (agentKey: string) => void;
    };
    contextBar: ThreadComposerContextBarProps;
    assistantName: string;
    assistantAgentKey: string | null;
    /** Current session's context usage; null hides the composer pill. */
    contextUsage?: ContextUsage | null;
    workspaceDir?: string | null;
};

export const Thread: FC<ThreadProps> = ({
    composerRef,
    composer,
    modelSelection,
    agentSelection,
    contextBar,
    assistantName,
    assistantAgentKey,
    contextUsage = null,
    workspaceDir = null,
}) => {
    const zoomTargetRef = useZoom();
    const activeCall = useAskUserStore((s) => s.active);
    const pendingApproval = useApprovalStore((s) => s.pending);
    const aui = useAui();

    // Window-wide image drop, mirroring the composer paste path. The
    // dragover preventDefault blocks browser navigation on stray drops;
    // while an approval or ask-user owns the footer, files are not added
    // (and the composer may not even be mounted).
    useEffect(() => {
        const onDragOver = (event: DragEvent) => {
            if (event.dataTransfer?.types.includes("Files")) {
                event.preventDefault();
            }
        };
        const onDrop = (event: DragEvent) => {
            const imageFiles = Array.from(event.dataTransfer?.files ?? []).filter(
                (file) => file.type.startsWith("image/"),
            );
            if (imageFiles.length === 0) {
                return;
            }
            event.preventDefault();
            if (pendingApproval || activeCall) {
                return;
            }
            for (const file of imageFiles) {
                aui.composer()?.addAttachment(file);
            }
        };
        window.addEventListener("dragover", onDragOver);
        window.addEventListener("drop", onDrop);
        return () => {
            window.removeEventListener("dragover", onDragOver);
            window.removeEventListener("drop", onDrop);
        };
    }, [aui, activeCall, pendingApproval]);

    // One composer, mounted either centered in the empty state or inside the
    // viewport footer. Only one branch is mounted at a time, so the draft (in
    // the composer store) and the shell-owned textarea ref survive the switch.
    // Memoized so unrelated commits (e.g. a thread-title frame) don't rebuild
    // the composer subtree.
    const composerNode = useMemo(
        () => (
            <ThreadStickyComposer
                composerRef={composerRef}
                composer={composer}
                modelSelection={modelSelection}
                agentSelection={agentSelection}
                contextBar={contextBar}
                contextUsage={contextUsage}
                workspaceDir={workspaceDir}
            />
        ),
        [
            composerRef,
            composer,
            modelSelection,
            agentSelection,
            contextBar,
            contextUsage,
            workspaceDir,
        ],
    );
    const composerNodeWithDisclaimer = useMemo(
        () => (
            <ThreadStickyComposer
                composerRef={composerRef}
                composer={composer}
                modelSelection={modelSelection}
                agentSelection={agentSelection}
                contextBar={contextBar}
                showDisclaimer
                contextUsage={contextUsage}
                workspaceDir={workspaceDir}
            />
        ),
        [
            composerRef,
            composer,
            modelSelection,
            agentSelection,
            contextBar,
            contextUsage,
            workspaceDir,
        ],
    );

    // Stable across commits so ThreadPrimitive.Messages' internal memo (which
    // only holds when children identity is unchanged) isn't defeated.
    const renderMessage = useCallback(
        () => (
            <ThreadMessage
                assistantName={assistantName}
                assistantAgentKey={assistantAgentKey}
            />
        ),
        [assistantName, assistantAgentKey],
    );

    return (
        <ThreadPrimitive.Root
            className="aui-root aui-thread-root @container relative flex h-full min-h-0 flex-1 flex-row overflow-hidden bg-background"
            style={{
                ["--thread-max-width" as string]: "48rem",
                ["--composer-radius" as string]: "20px",
                ["--composer-padding" as string]: "10px",
            }}
        >
            <AuiIf condition={(s) => s.thread.isEmpty}>
                <EmptyState>{composerNode}</EmptyState>
            </AuiIf>

            <AuiIf condition={(s) => !s.thread.isEmpty}>
                <ThreadPrimitive.Viewport
                    autoScroll
                    data-slot="aui_thread-viewport"
                    turnAnchor="bottom"
                    className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto"
                >
                    <ThreadHistoryPagination />
                    {/* shrink-0 keeps min-h-full from collapsing this column to
                        the viewport height, which would make it a too-short
                        sticky containing block for the footer. */}
                    <div className="mx-auto flex min-h-full w-full max-w-(--thread-max-width) shrink-0 flex-col pt-6 px-6 md:px-6 xl:px-9">
                        <div data-slot="aui_message-group" className="mb-5">
                            <div
                                ref={zoomTargetRef}
                                className="flex flex-col gap-y-2 empty:hidden"
                            >
                                <ThreadPrimitive.Messages>
                                    {renderMessage}
                                </ThreadPrimitive.Messages>
                            </div>
                        </div>

                        <CompactionBanner />

                        <ThreadPrimitive.ViewportFooter className="sticky bottom-0 z-20 mt-auto flex w-full flex-col">
                            <ThreadScrollToBottom />

                            {pendingApproval ? (
                                <div className="bg-background pb-3 pt-3">
                                    <div className="max-h-[70vh] overflow-y-auto">
                                        <ApprovalDialog />
                                    </div>
                                </div>
                            ) : activeCall ? (
                                <AskUserFooter
                                    activeCall={activeCall}
                                    contextBar={contextBar}
                                    agentSelection={agentSelection}
                                />
                            ) : (
                                composerNodeWithDisclaimer
                            )}
                        </ThreadPrimitive.ViewportFooter>
                    </div>
                </ThreadPrimitive.Viewport>
            </AuiIf>

            <PluginContributionsPanel />
        </ThreadPrimitive.Root>
    );
};

/**
 * The ask_user footer: the shared composer shell with the context strip on
 * top and the question tool as its card. Extracted so Thread's footer swap
 * stays a flat three-way choice (approval / ask / composer).
 */
function AskUserFooter({
    activeCall,
    contextBar,
    agentSelection,
}: {
    activeCall: ActiveAskUser;
    contextBar: ThreadProps["contextBar"];
    agentSelection: ThreadProps["agentSelection"];
}) {
    const { t } = useTranslation();
    return (
        <div className="pb-2 pt-3">
            <div className="max-h-[70vh] overflow-y-auto">
                <ComposerShell
                    stripLeft={
                        <ComposerContextBar
                            isNewChat={contextBar.isNewChat}
                            agents={agentSelection.agents}
                            selectedAgentKey={
                                agentSelection.selectedAgentKey
                            }
                            onSelectAgent={agentSelection.onSelect}
                            sessionAgentKey={contextBar.sessionAgentKey}
                            draftProjectName={contextBar.draftProjectName}
                            sessionProjectName={contextBar.sessionProjectName}
                            onRemoveProject={contextBar.onRemoveProject}
                        />
                    }
                    stripRight={
                        <span className="text-sm text-muted-foreground">
                            {t("tools.waitingForAnswer")}
                        </span>
                    }
                >
                    <AskUserTool
                        {...(activeCall as React.ComponentProps<
                            typeof AskUserTool
                        >)}
                    />
                </ComposerShell>
            </div>
        </div>
    );
}
