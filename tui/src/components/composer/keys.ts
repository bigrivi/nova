/** Composer keyboard handling: menus, history, subagent panel, escape. */
import type { KeyEvent, TextareaRenderable } from "@opentui/core";
import type { Dispatch, SetStateAction } from "react";
import type { CommandSpec } from "../../commands.ts";
import {
    historyDown,
    historyUp,
    isNavigatingHistory,
} from "../../lib/input-history.ts";
import { editTextInExternalEditor } from "../../lib/external-editor.ts";
import type { MentionCandidate } from "../../lib/mentions.ts";
import { tryHandleViewEscape } from "../../lib/subagent-nav.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useEditStore } from "../../stores/edit-store.ts";
import { cycleMode } from "../../stores/permission-store.ts";
import { useSidebarStore } from "../../stores/sidebar-store.ts";
import { useSubagentPanelStore } from "../../stores/subagent-panel-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { requestInterrupt } from "../../stream/chat-stream.ts";

export type ComposerKeyDeps = {
    textarea: TextareaRenderable | null;
    editingMessageId: string | null;
    mentions: MentionCandidate[];
    suggestions: CommandSpec[];
    selectedIndex: number;
    setMentions: Dispatch<SetStateAction<MentionCandidate[]>>;
    setSuggestions: Dispatch<SetStateAction<CommandSpec[]>>;
    setSelectedIndex: Dispatch<SetStateAction<number>>;
    acceptMention: (item: MentionCandidate) => boolean;
    refreshSuggestions: (value: string) => void;
    navigatingHistory: { current: boolean };
    /** Renderer suspended while an external editor owns the terminal. */
    renderer?: {
        suspend: () => Promise<void>;
        resume: () => Promise<void>;
    } | null;
    /** Text-in/text-out editor run; injectable for tests. */
    editText?: typeof editTextInExternalEditor;
};

let externalEditorOpen = false;

export function handleComposerKeyDown(
    event: KeyEvent,
    deps: ComposerKeyDeps,
): void {
    const {
        textarea,
        editingMessageId,
        mentions,
        suggestions,
        selectedIndex,
        setMentions,
        setSuggestions,
        setSelectedIndex,
        acceptMention,
        refreshSuggestions,
        navigatingHistory,
        renderer,
        editText = editTextInExternalEditor,
    } = deps;
    // Handled here as well as in App: whichever listener runs first, the
    // textarea must not insert a tab for Shift+Tab.
    if (event.shift && event.name === "tab") {
        cycleMode();
        event.preventDefault();
        return;
    }
    // Ctrl+G edits the draft in $VISUAL/$EDITOR: the renderer suspends so the
    // editor owns the real terminal, then the result replaces the draft.
    if (event.ctrl && event.name === "g" && textarea) {
        event.preventDefault();
        if (externalEditorOpen) return;
        externalEditorOpen = true;
        const original = textarea.plainText ?? "";
        void (async () => {
            try {
                const edited = await editText(original, {
                    suspend: renderer ? () => renderer.suspend() : undefined,
                    resume: renderer ? () => renderer.resume() : undefined,
                });
                if (edited === null) {
                    useToastStore
                        .getState()
                        .show("External editor closed without saving — draft unchanged", 3000);
                } else {
                    textarea.setText(edited);
                    textarea.cursorOffset = edited.length;
                    textarea.focus();
                }
            } catch {
                useToastStore
                    .getState()
                    .show("Could not open external editor — draft unchanged", 3000);
            } finally {
                externalEditorOpen = false;
            }
        })();
        return;
    }
    // Escape abandons an edit: the question keeps the text it had.
    if (event.name === "escape" && editingMessageId) {
        useEditStore.getState().clear();
        textarea?.clear();
        event.preventDefault();
        return;
    }
    // The mention menu and the command menu never share the composer, but
    // they do share the selection index, so whichever is showing wins.
    if (mentions.length > 0) {
        if (event.name === "up") {
            setSelectedIndex((i) => Math.max(0, i - 1));
            event.preventDefault();
            return;
        }
        if (event.name === "down") {
            setSelectedIndex((i) => Math.min(mentions.length - 1, i + 1));
            event.preventDefault();
            return;
        }
        if (event.name === "escape") {
            setMentions([]);
            event.preventDefault();
            return;
        }
        if (event.name === "tab") {
            const item = mentions[selectedIndex] ?? mentions[0];
            if (item) acceptMention(item);
            event.preventDefault();
            return;
        }
    }
    if (suggestions.length > 0) {
        if (event.name === "up") {
            setSelectedIndex((i) => Math.max(0, i - 1));
            event.preventDefault();
            return;
        }
        if (event.name === "down") {
            setSelectedIndex((i) => Math.min(suggestions.length - 1, i + 1));
            event.preventDefault();
            return;
        }
        if (event.name === "escape") {
            setSuggestions([]);
            event.preventDefault();
            return;
        }
        if (event.name === "tab") {
            const item = suggestions[0];
            if (item) {
                textarea?.setText(`${item.usage} `);
                refreshSuggestions(`${item.usage} `);
            }
            event.preventDefault();
            return;
        }
    }
    // The panel owns the arrows while open; with it closed, ↓ on an empty
    // composer opens it instead of recalling history.
    const subagentPanel = useSubagentPanelStore.getState();
    if (subagentPanel.open) {
        if (event.name === "up") {
            subagentPanel.move(-1);
            event.preventDefault();
            return;
        }
        if (event.name === "down") {
            subagentPanel.move(1);
            event.preventDefault();
            return;
        }
        if (event.ctrl && event.name === "a") {
            subagentPanel.toggleFilter();
            event.preventDefault();
            return;
        }
    }
    // Recall from a single-line composer, and keep going while already
    // recalling: a recalled multi-line prompt must not trap the arrows.
    if (!subagentPanel.open && event.name === "down") {
        const draft = textarea?.plainText ?? "";
        if (
            draft.trim() === "" &&
            !editingMessageId &&
            !isNavigatingHistory() &&
            useChatStore.getState().sessionId
        ) {
            subagentPanel.openPanel();
            event.preventDefault();
            return;
        }
    }
    const value = textarea?.plainText ?? "";
    if (textarea && (!value.includes("\n") || isNavigatingHistory())) {
        if (event.name === "up") {
            const previous = historyUp(value);
            if (previous !== null) {
                navigatingHistory.current = true;
                textarea.setText(previous);
                textarea.cursorOffset = previous.length;
                event.preventDefault();
                return;
            }
        }
        if (event.name === "down") {
            const next = historyDown();
            if (next !== null) {
                navigatingHistory.current = true;
                textarea.setText(next);
                textarea.cursorOffset = next.length;
                event.preventDefault();
                return;
            }
        }
    }
    if (event.name === "escape") {
        // The panel and the subagent view stack get first refusal; only a
        // bare chat view interrupts the turn. Both this handler and the
        // global one in App fire for one keypress; the guard in
        // requestInterrupt keeps it to one post.
        if (tryHandleViewEscape()) {
            event.preventDefault();
            return;
        }
        const sidebar = useSidebarStore.getState();
        if (sidebar.open && !sidebar.docked) {
            sidebar.setOpen(false);
            event.preventDefault();
            return;
        }
        void requestInterrupt();
    }
}
