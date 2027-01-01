import { AssistantRuntimeProvider } from "@assistant-ui/react";
import { lazy, Suspense, useEffect, useState } from "react";
import { NoticeBanner } from "../components/notice-banner";
import { resolveModelEffort } from "../components/assistant-ui/elements/model-selector";
import { TooltipProvider } from "../components/ui/tooltip";
import { agentDisplayName } from "../lib/agent-display";
import {
    isPaletteShortcut,
    OPEN_COMMAND_PALETTE_EVENT,
} from "../lib/command-palette";
import {
    isEditableElement,
    isNewChatShortcut,
    isSettingsShortcut,
    isShortcutsHelpShortcut,
} from "../lib/shortcuts";
import { cycleThemeMode } from "../lib/theme";
import { useBtwStore } from "../stores/btw-store";
import { useChangesStore } from "../stores/changes-store";
import { useRewindStore } from "../stores/rewind-store";
import { usePrCommentsStore } from "../stores/pr-comments-store";
import { useReasoningEffortStore } from "../stores/reasoning-effort-store";
import { useSettingsStore } from "../stores/settings-store";
import { NovaMainPanel } from "./components/NovaMainPanel";
import { NovaSidebarPanel } from "./components/NovaSidebarPanel";
import { useAgentSelection } from "./hooks/useAgentSelection";
import { useBootstrap } from "./hooks/useBootstrap";
import { useCompletionNotifications } from "./hooks/useCompletionNotifications";
import { useConversations } from "./hooks/useConversations";
import { useModelConfig } from "./hooks/useModelConfig";
import { useNovaRuntime } from "./hooks/useNovaRuntime";
import { useProjects } from "./hooks/useProjects";
import { useStartupStatus } from "./hooks/useStartupStatus";
import { useAgentRouteSync } from "./hooks/useRouteSync";
import { useViewport } from "./hooks/useViewport";

const BtwDialog = lazy(() =>
    import("../components/assistant-ui/btw-dialog").then((module) => ({
        default: module.BtwDialog,
    })),
);
const PrCommentsDialog = lazy(() =>
    import("../components/assistant-ui/pr-comments-dialog").then((module) => ({
        default: module.PrCommentsDialog,
    })),
);
const ChangesDialog = lazy(() =>
    import("../components/assistant-ui/changes-dialog").then((module) => ({
        default: module.ChangesDialog,
    })),
);
const RewindDialog = lazy(() =>
    import("../components/assistant-ui/rewind-dialog").then((module) => ({
        default: module.RewindDialog,
    })),
);
const CommandPalette = lazy(() =>
    import("../components/command-palette").then((module) => ({
        default: module.CommandPalette,
    })),
);
const LoginDialog = lazy(() =>
    import("../components/auth/login-dialog").then((module) => ({
        default: module.LoginDialog,
    })),
);
const ShortcutsHelpDialog = lazy(() =>
    import("../components/assistant-ui/shortcuts-help-dialog").then(
        (module) => ({
            default: module.ShortcutsHelpDialog,
        }),
    ),
);

export function NovaAppShell() {
    useCompletionNotifications();
    const viewport = useViewport();
    const modelConfig = useModelConfig();
    const agentSelection = useAgentSelection();
    // Backend version for the WorkBuddy-style sidebar badge, and the voice state
    // the microphone control follows -- including a take that outlived a reload.
    const { appVersion } = useStartupStatus();
    const btwOpen = useBtwStore(
        (state) => state.sessionId !== null && state.question !== null,
    );
    const prCommentsOpen = usePrCommentsStore(
        (state) => state.sessionId !== null,
    );
    const changesOpen = useChangesStore((state) => state.sessionId !== null);
    const rewindOpen = useRewindStore((state) => state.sessionId !== null);
    const [paletteLoaded, setPaletteLoaded] = useState(false);
    const [shortcutsOpen, setShortcutsOpen] = useState(false);
    const reasoningEffort = useReasoningEffortStore((state) => state.effort);
    const setReasoningEffort = useReasoningEffortStore(
        (state) => state.setEffort,
    );
    // Resolved against the selected model rather than stored pre-filtered, so
    // switching models and back keeps the level picked for the returning model.
    const activeEffort = resolveModelEffort(
        modelConfig.modelOptions,
        modelConfig.selectedModelId ?? undefined,
        reasoningEffort ?? undefined,
    );

    // The agent's defaults, and the record of the conversation on screen. Two
    // writers because a route lives in both, and they differ on purpose -- see
    // the hooks. `beginRestore` is what keeps a restore from echoing back out.
    const { beginRestore } = useAgentRouteSync({
        agentKey: agentSelection.selectedAgentKey,
        selectedModelId: modelConfig.selectedModelId,
        reasoningEffort: activeEffort ?? null,
    });

    const conversations = useConversations({
        models: modelConfig.models,
        selectedModelId: modelConfig.selectedModelId,
        selectedAgentKey: agentSelection.selectedAgentKey,
        syncAgentForThread: agentSelection.syncAgentForThread,
        getReasoningEffort: () => activeEffort ?? null,
        applySessionRoute: (route) => {
            // Reopening a conversation restores what it ran with, which is not
            // the user picking that route now. Without this the restore would
            // travel back through the agent writer and quietly overwrite the
            // default a new conversation starts from.
            beginRestore();
            if (route.model) {
                const match = modelConfig.models.find(
                    (model) => model.model === route.model,
                );
                if (match && match.id !== modelConfig.selectedModelId) {
                    modelConfig.setSelectedModelId(match.id);
                }
            }
            if (route.reasoning_effort !== undefined) {
                setReasoningEffort(route.reasoning_effort);
            }
        },
    });

    const projects = useProjects(conversations.setThreads);

    const bootstrap = useBootstrap({
        setModels: modelConfig.setModels,
        setProviders: modelConfig.setProviders,
        setThreads: conversations.setThreads,
        setProjects: projects.setProjects,
        setSelectedModelId: modelConfig.setSelectedModelId,
        setReasoningEffort,
    });

    const isNewChat = conversations.isDraftThread;
    const activeThread = conversations.threads.find(
        (thread) => thread.id === conversations.currentThreadId,
    );
    const activeWorkspace = isNewChat
        ? (projects.projects.find(
              (project) => project.id === conversations.draftProjectId,
          )?.path ?? null)
        : (activeThread?.workspace_dir ??
          projects.projects.find(
              (project) => project.id === activeThread?.project_id,
          )?.path ??
          null);

    const { runtime, config, handleComposerSubmit } = useNovaRuntime({
        setThreadMessages: conversations.setThreadMessages,
        submitPrompt: conversations.submitPrompt,
        slashWorkspaceDir: activeWorkspace,
        regenerate: conversations.regenerate,
        handleCancel: conversations.handleCancel,
        switchToDraftThread: conversations.switchToDraftThread,
        selectThread: conversations.selectThread,
        handleRenameThread: conversations.handleRenameThread,
        handleDeleteThread: conversations.handleDeleteThread,
    });

    useEffect(() => {
        if (paletteLoaded) return;
        const onKey = (event: globalThis.KeyboardEvent) => {
            if (!isPaletteShortcut(event)) return;
            event.preventDefault();
            event.stopPropagation();
            setPaletteLoaded(true);
        };
        window.addEventListener("keydown", onKey, true);
        return () => window.removeEventListener("keydown", onKey, true);
    }, [paletteLoaded]);

    useEffect(() => {
        const onKey = (event: globalThis.KeyboardEvent) => {
            if (isNewChatShortcut(event)) {
                event.preventDefault();
                conversations.switchToDraftThread();
                viewport.collapseSidebarOnNarrowViewport();
                return;
            }
            if (isSettingsShortcut(event)) {
                event.preventDefault();
                useSettingsStore.getState().requestOpen("general");
                return;
            }
            if (!isShortcutsHelpShortcut(event)) return;
            if (isEditableElement(event.target)) return;
            if (shortcutsOpen) {
                event.preventDefault();
                setShortcutsOpen(false);
                return;
            }
            // Another modal owns the keyboard while it is open.
            if (document.querySelector('[role="dialog"]')) return;
            event.preventDefault();
            setShortcutsOpen(true);
        };
        window.addEventListener("keydown", onKey);
        return () => window.removeEventListener("keydown", onKey);
    }, [conversations, viewport, shortcutsOpen]);

    useEffect(() => {
        agentSelection.reloadAgents(activeWorkspace);
        // reloadAgents is a fresh closure each render; the workspace drives it.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [activeWorkspace]);
    const draftProjectName = isNewChat
        ? (projects.projects.find(
              (project) => project.id === conversations.draftProjectId,
          )?.name ?? null)
        : null;
    const sessionAgentKey = isNewChat
        ? null
        : (activeThread?.agent_key ?? null);
    const sessionProjectName = isNewChat
        ? null
        : (projects.projects.find(
              (project) => project.id === activeThread?.project_id,
          )?.name ?? null);
    const assistantAgentKey = isNewChat
        ? agentSelection.selectedAgentKey
        : sessionAgentKey;
    const assistantName = agentDisplayName(
        agentSelection.agents,
        assistantAgentKey,
    );

    return (
        <AssistantRuntimeProvider runtime={runtime} config={config}>
            <TooltipProvider>
                <div className="flex h-screen overflow-hidden bg-background text-foreground">
                    <NovaSidebarPanel
                        collapsed={viewport.isSidebarCollapsed}
                        projects={projects.projects}
                        agents={agentSelection.agents}
                        workspaceDir={activeWorkspace}
                        models={modelConfig.models}
                        providers={modelConfig.providers}
                        appVersion={appVersion}
                        onCollapse={() => viewport.setIsSidebarCollapsed(true)}
                        onNewThread={() => {
                            conversations.switchToDraftThread();
                            viewport.collapseSidebarOnNarrowViewport();
                        }}
                        onNewThreadInProject={(projectId) => {
                            conversations.handleNewThreadInProject(projectId);
                        }}
                        onCollapseOnNarrowViewport={() =>
                            viewport.collapseSidebarOnNarrowViewport()
                        }
                        onCreateProject={projects.handleCreateProject}
                        onRenameProject={projects.handleRenameProject}
                        onDeleteProject={projects.handleDeleteProject}
                        onSelectThread={(threadId) => {
                            conversations.selectThread(threadId);
                            viewport.collapseSidebarOnNarrowViewport();
                        }}
                        onRenameThread={conversations.handleRenameThread}
                        onPinThread={conversations.handlePinThread}
                        onArchiveThread={conversations.handleArchiveThread}
                        onMoveThread={projects.handleMoveThread}
                        onDeleteThread={conversations.handleDeleteThread}
                        onAgentsChanged={agentSelection.handleAgentsChanged}
                        onModelsUpdated={
                            modelConfig.handleConfigModelsUpdated
                        }
                        onProvidersRefresh={modelConfig.refreshProviders}
                        onConfigStatusChange={modelConfig.handleConfigStatus}
                        onOpenCommandPalette={() => {
                            setPaletteLoaded(true);
                            window.dispatchEvent(
                                new Event(OPEN_COMMAND_PALETTE_EVENT),
                            );
                        }}
                    />

                    <NovaMainPanel
                        sidebarCollapsed={viewport.isSidebarCollapsed}
                        onExpandSidebar={() =>
                            viewport.setIsSidebarCollapsed(false)
                        }
                        composerRef={conversations.composerRef}
                        onComposerSubmit={() => {
                            void handleComposerSubmit();
                        }}
                        onCancel={() => {
                            void conversations.handleCancel();
                        }}
                        models={modelConfig.models}
                        modelOptions={modelConfig.modelOptions}
                        selectedModelId={modelConfig.selectedModelId}
                        onSelectModel={modelConfig.handleModelSelect}
                        reasoningEffort={activeEffort ?? null}
                        onReasoningEffortChange={setReasoningEffort}
                        agents={agentSelection.agents}
                        selectedAgentKey={agentSelection.selectedAgentKey}
                        onSelectAgent={agentSelection.selectAgent}
                        isNewChat={isNewChat}
                        draftProjectName={draftProjectName}
                        onRemoveProject={conversations.clearDraftProject}
                        sessionAgentKey={sessionAgentKey}
                        sessionProjectName={sessionProjectName}
                        assistantName={assistantName}
                        assistantAgentKey={assistantAgentKey}
                        threadTitle={activeThread?.title ?? null}
                        workspaceDir={activeWorkspace}
                    />
                </div>

                <NoticeBanner />

                {btwOpen ? (
                    <Suspense fallback={null}>
                        <BtwDialog />
                    </Suspense>
                ) : null}

                {prCommentsOpen ? (
                    <Suspense fallback={null}>
                        <PrCommentsDialog />
                    </Suspense>
                ) : null}

                {changesOpen ? (
                    <Suspense fallback={null}>
                        <ChangesDialog />
                    </Suspense>
                ) : null}

                {rewindOpen ? (
                    <Suspense fallback={null}>
                        <RewindDialog
                            onRestored={() => {
                                void conversations.reloadThread();
                            }}
                        />
                    </Suspense>
                ) : null}

                {paletteLoaded ? (
                    <Suspense fallback={null}>
                        <CommandPalette
                            initialOpen
                            threads={conversations.threads}
                            projects={projects.projects}
                            onSelectThread={(threadId) => {
                                conversations.selectThread(threadId);
                                viewport.collapseSidebarOnNarrowViewport();
                            }}
                            onNewThread={() => {
                                conversations.switchToDraftThread();
                                viewport.collapseSidebarOnNarrowViewport();
                            }}
                            onOpenSettings={(section) =>
                                useSettingsStore.getState().requestOpen(section)
                            }
                            onToggleTheme={() => cycleThemeMode()}
                            onOpenShortcuts={() => setShortcutsOpen(true)}
                            onFocusComposer={() => {
                                requestAnimationFrame(() =>
                                    conversations.composerRef.current?.focus({
                                        preventScroll: true,
                                    }),
                                );
                            }}
                        />
                    </Suspense>
                ) : null}

                {shortcutsOpen ? (
                    <Suspense fallback={null}>
                        <ShortcutsHelpDialog
                            onOpenChange={setShortcutsOpen}
                        />
                    </Suspense>
                ) : null}

                {bootstrap.authRequired ? (
                    <Suspense fallback={null}>
                        <LoginDialog
                            open
                            onAuthenticated={() => {
                                bootstrap.setAuthRequired(false);
                                bootstrap.reload();
                            }}
                        />
                    </Suspense>
                ) : null}
            </TooltipProvider>
        </AssistantRuntimeProvider>
    );
}
