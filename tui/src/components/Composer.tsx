/** Bottom input area: multi-line textarea, submit, completion menus, attachments, drafts. */
import {
    type BoxRenderable,
    type KeyBinding,
    type KeyEvent,
    type TextareaRenderable,
} from "@opentui/core";
import { useRenderer } from "@opentui/react";
import { useEffect, useRef } from "react";
import { parseCommand } from "../commands.ts";
import { useTheme } from "../context/theme.tsx";
import { resetHistoryCursor } from "../lib/input-history.ts";
import { useApprovalStore } from "../stores/approval-store.ts";
import { useAskUserStore } from "../stores/ask-user-store.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useEditStore } from "../stores/edit-store.ts";
import { useScreenStore } from "../stores/screen-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useComposerAttachments } from "./composer/attachments.ts";
import { useComposerDrafts } from "./composer/drafts.ts";
import { handleComposerKeyDown } from "./composer/keys.ts";
import { composeMenuItems, useComposerMenu } from "./composer/menu.ts";
import { submitComposer } from "./composer/submit.ts";
import { useComposerSuggestions } from "./composer/suggestions.ts";
import type { ComposerCommandHandler } from "./composer/types.ts";

export type { ComposerCommandHandler } from "./composer/types.ts";

const COMPOSER_KEY_BINDINGS: KeyBinding[] = [
    { name: "enter", action: "submit" },
    { name: "enter", shift: true, action: "newline" },
];

export function Composer({
    onCommand,
    variant = "bar",
    placeholder = "Message Nova…",
}: {
    onCommand: ComposerCommandHandler;
    /** "bar" sits at the bottom of the transcript; "card" floats on the launch
     *  screen, where `LaunchFrame` owns the border. */
    variant?: "bar" | "card";
    placeholder?: string;
}) {
    const theme = useTheme();
    const renderer = useRenderer();
    const isStreaming = useChatStore((state) => state.isStreaming);
    const askActive = useAskUserStore((state) => state.active) !== null;
    const approvalPending = useApprovalStore((state) => state.pending) !== null;
    const screenCurrent = useScreenStore((state) => state.current) !== null;
    const editingMessageId = useEditStore((state) => state.messageId);
    const editingOriginal = useEditStore((state) => state.originalText);
    // Keep these calls separate: `||` would skip the later store hooks when an
    // earlier modal is open, desyncing React's hook chain.
    const modalOpen = askActive || approvalPending || screenCurrent;
    const activeTabId = useTabStore((state) => state.activeId);
    const textareaRef = useRef<TextareaRenderable>(null);
    const boxRef = useRef<BoxRenderable>(null);
    const navigatingHistory = useRef(false);
    const card = variant === "card";
    // Set after the draft hook exists; attachments notify it after every mutation.
    const saveDraftRef = useRef<() => void>(() => {});

    const attachments = useComposerAttachments({
        textareaRef,
        onChange: () => saveDraftRef.current(),
    });
    const suggestions = useComposerSuggestions({
        textareaRef,
    });
    const drafts = useComposerDrafts({
        textareaRef,
        activeTabId,
        attachmentsRef: attachments.attachmentsRef,
        resetMenus: suggestions.resetMenus,
        refreshSuggestions: suggestions.refreshSuggestions,
        clearAttachments: attachments.clearAttachments,
        insertAttachment: attachments.insertAttachment,
        upgradeImage: attachments.upgradeImage,
    });
    saveDraftRef.current = drafts.saveDraft;

    useEffect(() => {
        if (modalOpen) {
            textareaRef.current?.blur();
        } else {
            textareaRef.current?.focus();
        }
    }, [modalOpen]);

    // An edited question arrives as text, not as a keystroke: the composer
    // holds it until it is sent or abandoned.
    useEffect(() => {
        if (!editingMessageId) return;
        const input = textareaRef.current;
        if (!input) return;
        input.setText(editingOriginal);
        // The cursor goes to the end: the usual edit is a correction at the end
        // of the sentence, and a cursor at the start makes every keystroke a
        // rewrite of the first word.
        input.cursorOffset = editingOriginal.length;
        input.focus();
    }, [editingMessageId, editingOriginal]);

    function clearComposer(): void {
        drafts.clearActiveDraft();
        suggestions.resetMenus();
    }

    async function submitCurrent(): Promise<void> {
        await submitComposer({
            textarea: textareaRef.current,
            editingMessageId,
            isStreaming,
            attachments: attachments.attachments,
            mentions: suggestions.mentions,
            subagents: suggestions.subagents,
            suggestions: suggestions.suggestions,
            selectedIndex: suggestions.selectedIndex,
            acceptMention: suggestions.acceptMention,
            clearComposer,
            clearAttachments: attachments.clearAttachments,
            onCommand,
        });
    }

    const menuItems = composeMenuItems(
        suggestions.mentions,
        suggestions.suggestions,
    );
    useComposerMenu({
        boxRef,
        card,
        menuItems,
        selectedIndex: suggestions.selectedIndex,
        setSelectedIndex: suggestions.setSelectedIndex,
        onPick: (index) => {
            // The mention list and the command list are built from different
            // sources; the same index means a different row in each.
            if (suggestions.mentions.length > 0) {
                const mention = suggestions.mentions[index];
                if (mention) suggestions.acceptMention(mention);
                return;
            }
            const item = menuItems[index];
            if (!item) return;
            const parsed = parseCommand(item.usage);
            if (parsed) {
                clearComposer();
                onCommand(parsed.id, parsed.args, parsed.rawArgs ?? parsed.args);
            }
        },
    });

    function handleKeyDown(event: KeyEvent): void {
        handleComposerKeyDown(event, {
            textarea: textareaRef.current,
            editingMessageId,
            mentions: suggestions.mentions,
            suggestions: suggestions.suggestions,
            selectedIndex: suggestions.selectedIndex,
            setMentions: suggestions.setMentions,
            setSuggestions: suggestions.setSuggestions,
            setSelectedIndex: suggestions.setSelectedIndex,
            acceptMention: suggestions.acceptMention,
            refreshSuggestions: suggestions.refreshSuggestions,
            navigatingHistory,
            renderer,
        });
    }

    return (
        <box
            ref={boxRef}
            flexDirection="column"
            flexShrink={0}
            paddingX={card ? 2 : 1}
            paddingY={card ? 1 : 0}
            marginTop={0}
            marginBottom={0}
            gap={0}
            {...(card
                ? {}
                : {
                      border: ["top", "bottom"] as const,
                      borderStyle: "single" as const,
                      borderColor: theme.text.muted,
                  })}
        >
            {editingMessageId ? (
                <box flexDirection="row" gap={1}>
                    <text
                        fg={theme.feedback.running}
                        content="editing an earlier question · esc to cancel"
                    />
                </box>
            ) : null}
            <box flexDirection="row" flexGrow={1}>
                <text
                    fg={theme.primary.muted}
                    content="> "
                    height={suggestions.textareaHeight}
                />
                <textarea
                    ref={textareaRef}
                    flexGrow={1}
                    focused
                    placeholder={
                        isStreaming
                            ? "Steer the running turn… (enter to send)"
                            : placeholder
                    }
                    placeholderColor={theme.text.faint}
                    textColor={theme.text.base}
                    focusedTextColor={theme.text.base}
                    keyBindings={COMPOSER_KEY_BINDINGS}
                    syntaxStyle={suggestions.mentionStyle ?? undefined}
                    onSubmit={submitCurrent}
                    onContentChange={() => {
                        const value = textareaRef.current?.plainText ?? "";
                        // Our own setText must not be mistaken for new typing,
                        // which would drop the recall position.
                        if (navigatingHistory.current) {
                            navigatingHistory.current = false;
                        } else {
                            resetHistoryCursor();
                        }
                        suggestions.refreshSuggestions(value);
                        attachments.syncAttachments();
                        drafts.saveDraft();
                    }}
                    onPaste={attachments.handlePaste}
                    onKeyDown={handleKeyDown}
                    wrapMode="word"
                    height={suggestions.textareaHeight}
                />
            </box>
        </box>
    );
}
