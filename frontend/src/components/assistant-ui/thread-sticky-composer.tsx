import { ArrowUpIcon, Square } from "lucide-react";
import {
    type ChangeEvent,
    type ClipboardEvent,
    type KeyboardEvent,
    useEffect,
    useLayoutEffect,
    useMemo,
    type RefObject,
    useState,
} from "react";
import { useTranslation } from "react-i18next";

import { useAui } from "@assistant-ui/react";

import { useComposerStore } from "../../stores/composer-store";
import type { ContextUsage } from "../../stores/context-usage-store";
import { useContextRingVisible } from "../../lib/ui-prefs";
import {
    applyMention,
    detectMention,
    filterSubagentsByQuery,
    type Mention,
    selectableSubagents,
} from "../../lib/subagent-mention";
import {
    applySlashCommand,
    detectSlash,
    filterSlashCommands,
    type SlashEntry,
    type SlashMention,
} from "../../lib/slash-command";
import { fetchSlashCommands, listWorkspaceFiles } from "../../lib/nova-api";
import { DRAFT_THREAD_ID } from "../../lib/nova-constants";
import { useConversationStore } from "../../stores/conversation-store";
import type { NovaSlashCommands } from "../../types/nova";
import { ContextRing } from "./context-ring";
import type { NovaAgent, NovaModelRecord } from "../../types/nova";
import type { ModelOption } from "./elements/model-selector";
import { PermissionModeSelector } from "./elements/permission-mode-selector";
import { QueuedPromptsStrip } from "./queued-prompts-strip";
import { Button } from "../ui/button";
import { ComposerAddAttachment, ComposerAttachments } from "./attachment";
import {
    ComposerContextBar,
    type ComposerContextBarProps,
} from "./composer-context-bar";
import { ComposerShell } from "./composer-shell";
import { ModelSelector } from "./model-selector";
import { SlashCommandPicker } from "./slash-command-picker";
import { SubagentMentionPicker } from "./subagent-mention-picker";
import { PlanProgressPanel } from "./plan-progress-panel";
import { TodoProgressPanel } from "./todo-progress-panel";
import { VoiceErrorHint, VoiceInputButton } from "./voice-input-button";

export type ThreadComposerContextBarProps = Omit<
    ComposerContextBarProps,
    "agents" | "selectedAgentKey" | "onSelectAgent"
>;

type ThreadStickyComposerProps = {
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
    showDisclaimer?: boolean;
    /** Current session's context usage; null hides the ring (e.g. drafts). */
    contextUsage?: ContextUsage | null;
    /** Active workspace for slash-command discovery; the session id is read
     *  from the conversation store. */
    workspaceDir?: string | null;
};

export function ThreadStickyComposer({
    composerRef,
    composer,
    modelSelection,
    agentSelection,
    contextBar,
    showDisclaimer = false,
    contextUsage = null,
    workspaceDir = null,
}: ThreadStickyComposerProps) {
    const { t } = useTranslation();
    const aui = useAui();
    const text = useComposerStore((state) => state.text);
    const setText = useComposerStore((state) => state.setText);
    // User-toggled in Settings > General; hides the ring but keeps the data.
    const { visible: ringVisible } = useContextRingVisible();

    const activeMainAgentKey =
        contextBar.sessionAgentKey ?? agentSelection.selectedAgentKey;
    const subagents = useMemo(
        () => selectableSubagents(agentSelection.agents, activeMainAgentKey),
        [agentSelection.agents, activeMainAgentKey],
    );
    const [mention, setMention] = useState<Mention | null>(null);
    const [highlight, setHighlight] = useState(0);
    // Escape closes the picker; keep it closed for this mention until the draft
    // changes, or the next keystroke would reopen it.
    const [mentionDismissed, setMentionDismissed] = useState(false);

    const currentThreadId = useConversationStore(
        (state) => state.currentThreadId,
    );
    const slashSessionId =
        currentThreadId === DRAFT_THREAD_ID ? null : currentThreadId;
    const [slashCatalog, setSlashCatalog] = useState<NovaSlashCommands | null>(
        null,
    );
    const [slash, setSlash] = useState<SlashMention | null>(null);
    const [slashHighlight, setSlashHighlight] = useState(0);
    const [slashDismissed, setSlashDismissed] = useState(false);

    useEffect(() => {
        let cancelled = false;
        void fetchSlashCommands({
            sessionId: slashSessionId,
            workspaceDir,
        }).then((catalog) => {
            if (!cancelled) {
                setSlashCatalog(catalog);
            }
        });
        return () => {
            cancelled = true;
        };
    }, [slashSessionId, workspaceDir]);

    const matches = useMemo(
        () => (mention ? filterSubagentsByQuery(subagents, mention.query) : []),
        [subagents, mention],
    );

    // @file matches for the current mention query, debounced. Keyed by the
    // query they were fetched for, so a stale response never renders under
    // a newer query.
    const [fileState, setFileState] = useState<{
        q: string;
        files: string[];
    } | null>(null);
    const mentionQuery = mention?.query ?? "";
    useEffect(() => {
        if (!mention || !mentionQuery || !workspaceDir) {
            return;
        }
        let cancelled = false;
        const timer = setTimeout(() => {
            void listWorkspaceFiles(workspaceDir, mentionQuery)
                .then((files) => {
                    if (!cancelled) setFileState({ q: mentionQuery, files });
                })
                .catch(() => {
                    if (!cancelled) setFileState({ q: mentionQuery, files: [] });
                });
        }, 250);
        return () => {
            cancelled = true;
            clearTimeout(timer);
        };
    }, [mention, mentionQuery, workspaceDir]);
    const fileMatches =
        mention && fileState && fileState.q === mention.query
            ? fileState.files
            : [];

    type FlatMentionItem =
        | { kind: "agent"; agent: NovaAgent }
        | { kind: "file"; path: string };
    const flatItems: FlatMentionItem[] = [
        ...matches.map((agent): FlatMentionItem => ({ kind: "agent", agent })),
        ...(mentionQuery
            ? fileMatches.map((path): FlatMentionItem => ({ kind: "file", path }))
            : []),
    ];
    const activeIndex = Math.min(
        highlight,
        Math.max(flatItems.length - 1, 0),
    );
    const pickerOpen =
        mention !== null &&
        (subagents.length > 0 || fileMatches.length > 0) &&
        !mentionDismissed &&
        !composer.isRunning;

    const slashMatches = useMemo(
        () =>
            slash && slashCatalog
                ? filterSlashCommands(slashCatalog, slash.query)
                : [],
        [slash, slashCatalog],
    );
    const slashActiveIndex = Math.min(
        slashHighlight,
        Math.max(slashMatches.length - 1, 0),
    );
    const slashPickerOpen =
        slash !== null &&
        slashCatalog !== null &&
        !slashDismissed &&
        !composer.isRunning;

    const insertSlash = (entry: SlashEntry) => {
        if (!slash) {
            return;
        }
        const next = applySlashCommand(text, slash, entry);
        setText(next.text);
        setSlash(null);
        setSlashDismissed(false);
        requestAnimationFrame(() => {
            composerRef.current?.focus();
            composerRef.current?.setSelectionRange(next.caret, next.caret);
        });
    };

    const insertToken = (token: string) => {
        if (!mention) {
            return;
        }
        const next = applyMention(text, mention, token);
        setText(next.text);
        setMention(null);
        setMentionDismissed(false);
        requestAnimationFrame(() => {
            composerRef.current?.focus();
            composerRef.current?.setSelectionRange(next.caret, next.caret);
        });
    };

    const insertMention = (agent: NovaAgent) => insertToken(agent.key);

    const insertFile = (path: string) => insertToken(path);

    const handleChange = (event: ChangeEvent<HTMLTextAreaElement>) => {
        const value = event.target.value;
        setText(value);
        const detectedSlash = detectSlash(value, event.target.selectionStart);
        setSlash(detectedSlash);
        setMention(
            detectedSlash
                ? null
                : detectMention(value, event.target.selectionStart),
        );
        setHighlight(0);
        setSlashHighlight(0);
        setMentionDismissed(false);
        setSlashDismissed(false);
    };

    const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
        if (pickerOpen && flatItems.length > 0) {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                setHighlight((index) => (index + 1) % flatItems.length);
                return;
            }
            if (event.key === "ArrowUp") {
                event.preventDefault();
                setHighlight(
                    (index) => (index - 1 + flatItems.length) % flatItems.length,
                );
                return;
            }
            if (event.key === "Enter" || event.key === "Tab") {
                event.preventDefault();
                const item = flatItems[activeIndex];
                if (item?.kind === "agent") {
                    insertMention(item.agent);
                } else if (item) {
                    insertFile(item.path);
                }
                return;
            }
        }
        if (pickerOpen && event.key === "Escape") {
            event.preventDefault();
            setMentionDismissed(true);
            return;
        }
        if (slashPickerOpen && slashMatches.length > 0) {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                setSlashHighlight((index) => (index + 1) % slashMatches.length);
                return;
            }
            if (event.key === "ArrowUp") {
                event.preventDefault();
                setSlashHighlight(
                    (index) =>
                        (index - 1 + slashMatches.length) % slashMatches.length,
                );
                return;
            }
            if (event.key === "Enter" || event.key === "Tab") {
                event.preventDefault();
                insertSlash(slashMatches[slashActiveIndex]);
                return;
            }
        }
        if (slashPickerOpen && event.key === "Escape") {
            event.preventDefault();
            setSlashDismissed(true);
            return;
        }
        composer.onKeyDown(event);
    };

    // Auto-size reads the draft here, so a keystroke re-renders the composer
    // alone instead of the whole shell.
    useLayoutEffect(() => {
        const textarea = composerRef.current;
        if (!textarea) {
            return;
        }
        textarea.style.height = "0px";
        textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`;
    }, [composerRef, text]);

    const handlePaste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
        const imageFiles = Array.from(event.clipboardData.items)
            .filter(
                (item) =>
                    item.kind === "file" && item.type.startsWith("image/"),
            )
            .map((item) => item.getAsFile())
            .filter((file): file is File => file !== null);

        if (imageFiles.length === 0) {
            return;
        }
        event.preventDefault();
        for (const file of imageFiles) {
            aui.composer()?.addAttachment(file);
        }
    };

    return (
        <div className="pointer-events-none relative overflow-x-clip pb-2 pt-3">
            <div className="pointer-events-none absolute inset-0 z-0 bg-gradient-to-t from-background via-background to-transparent" />
            <div className="relative z-10 w-full">
                <PlanProgressPanel />
                <TodoProgressPanel />
                <QueuedPromptsStrip />
                <ComposerShell
                    stripLeft={
                        <ComposerContextBar
                            isNewChat={contextBar.isNewChat}
                            agents={agentSelection.agents}
                            selectedAgentKey={agentSelection.selectedAgentKey}
                            onSelectAgent={agentSelection.onSelect}
                            sessionAgentKey={contextBar.sessionAgentKey}
                            draftProjectName={contextBar.draftProjectName}
                            sessionProjectName={contextBar.sessionProjectName}
                            onRemoveProject={contextBar.onRemoveProject}
                        />
                    }
                    stripRight={<PermissionModeSelector />}
                >
                <div className="pointer-events-auto relative rounded-[calc(var(--composer-radius)-4px)] border border-brand/20 bg-card p-3 transition-[box-shadow,border-color] focus-within:border-brand">
                    {slashPickerOpen ? (
                        <SlashCommandPicker
                            entries={slashMatches}
                            activeIndex={slashActiveIndex}
                            onActiveIndexChange={setSlashHighlight}
                            onSelect={insertSlash}
                        />
                    ) : pickerOpen ? (
                        <SubagentMentionPicker
                            agents={matches}
                            files={fileMatches}
                            activeIndex={activeIndex}
                            onActiveIndexChange={setHighlight}
                            onSelect={insertMention}
                            onSelectFile={insertFile}
                        />
                    ) : null}
                    <textarea
                        ref={composerRef}
                        value={text}
                        rows={1}
                        placeholder={t("composer.sendMessage")}
                        aria-label={t("composer.messageInput")}
                        className={`max-h-50 w-full resize-none overflow-y-auto bg-transparent px-1 py-1 text-sm leading-6 outline-none ${contextBar.isNewChat ? "min-h-[60px]" : "min-h-[46px]"}`}
                        onChange={handleChange}
                        onKeyDown={handleKeyDown}
                        onBlur={() => {
                            setMention(null);
                            setSlash(null);
                        }}
                        onPaste={handlePaste}
                    />

                    <ComposerAttachments />

                    <div className="mt-3 flex items-center justify-between gap-3">
                        <div className="-ml-1.5 flex min-w-0 items-center gap-2">
                            <ComposerAddAttachment />
                            <VoiceErrorHint />
                        </div>
                        <div className="flex min-w-0 items-center gap-2">
                            {contextUsage && ringVisible ? (
                                <ContextRing usage={contextUsage} />
                            ) : null}
                            <ModelSelector
                                models={modelSelection.models}
                                options={modelSelection.options}
                                selectedModelId={modelSelection.selectedModelId}
                                onSelect={modelSelection.onSelect}
                                effort={modelSelection.effort}
                                onEffortChange={modelSelection.onEffortChange}
                            />
                            <VoiceInputButton composerRef={composerRef} />
                            {composer.isRunning ? (
                                <Button
                                    type="button"
                                    size="icon"
                                    className="rounded-full"
                                    onClick={composer.onCancel}
                                >
                                    <Square className="size-4 fill-current" />
                                </Button>
                            ) : (
                                <Button
                                    type="button"
                                    size="icon"
                                    className="rounded-full transition-colors hover:bg-primary/90 disabled:bg-muted disabled:text-muted-foreground disabled:opacity-100"
                                    disabled={text.trim().length === 0}
                                    onMouseDown={(event) =>
                                        event.preventDefault()
                                    }
                                    onClick={composer.onSubmit}
                                >
                                    <ArrowUpIcon className="size-4" />
                                </Button>
                            )}
                        </div>
                    </div>
                </div>
                </ComposerShell>
                {showDisclaimer ? (
                    <p className="mt-2 text-center text-(--composer-disclaimer-size) leading-normal text-weak-strong">
                        {t("composer.aiDisclaimer")}
                    </p>
                ) : null}
            </div>
        </div>
    );
}
