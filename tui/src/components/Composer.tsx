/** Bottom input area: multi-line textarea, Enter to submit, Shift+Enter for newline, slash command suggestions, ESC to interrupt */
import {
    type BoxRenderable,
    decodePasteBytes,
    type KeyBinding,
    type KeyEvent,
    type PasteEvent,
    SyntaxStyle,
    type TextareaRenderable,
} from "@opentui/core";
import { useEffect, useRef, useState } from "react";
import { useRenderer } from "@opentui/react";
import {
    displayPath,
    resolvePastedFiles,
    toNovaAttachment,
    type PastedFile,
} from "../lib/attachments.ts";
import { truncateMiddle } from "../lib/display-width.ts";
import { activeMention, completeMentions } from "../lib/file-completion.ts";
import {
    buildMentionCandidates,
    mentionText,
    selectableSubagents,
    type MentionCandidate,
} from "../lib/mentions.ts";
import { listAgents } from "../api/nova-api.ts";
import type { NovaAgentRecord } from "../api/types.ts";
import {
    historyDown,
    historyUp,
    isNavigatingHistory,
    rememberInput,
    resetHistoryCursor,
} from "../lib/input-history.ts";
import { cycleMode } from "../stores/permission-store.ts";
import { useSubagentPanelStore } from "../stores/subagent-panel-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { clearDraft, readDraft, writeDraft } from "../lib/composer-drafts.ts";
import { openSubagentView, tryHandleViewEscape } from "../lib/subagent-nav.ts";
import {
    matchCommands,
    parseCommand,
    resolveCommandId,
    unknownSlashCommand,
    type CommandSpec,
} from "../commands.ts";
import { useApprovalStore } from "../stores/approval-store.ts";
import { useAskUserStore } from "../stores/ask-user-store.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useEditStore } from "../stores/edit-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import { useScreenStore } from "../stores/screen-store.ts";
import { runChatStream, requestInterrupt, editAndResend } from "../stream/chat-stream.ts";
import { steerSession } from "../api/session-actions.ts";
import { useTheme } from "../context/theme.tsx";
import { WORKSPACE_DIR } from "../workspace.ts";
import { useMenuStore } from "../stores/menu-store.ts";

/** Distinguishes composers, so one instance cannot clear another's menu. */
let composerInstances = 0;
import { MENU_CHROME, MENU_ROWS } from "./MenuOverlay.tsx";

const COMPOSER_KEY_BINDINGS: KeyBinding[] = [
    { name: "enter", action: "submit" },
    { name: "enter", shift: true, action: "newline" },
];

const TEXTAREA_MIN_HEIGHT = 1;
const TEXTAREA_MAX_HEIGHT = 12;

/** Width reserved for the file name inside an attachment chip. */
const CHIP_NAME_WIDTH = 28;

export type ComposerCommandHandler = (id: string, args: string) => void;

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
    const activeAgentKey = useChatStore((state) => state.agentKey);
    const askActive = useAskUserStore((state) => state.active) !== null;
    const approvalPending = useApprovalStore((state) => state.pending) !== null;
    const screenCurrent = useScreenStore((state) => state.current) !== null;
    // The question being replaced, if any. The text lives in the composer
    // until it is sent.
    const editingMessageId = useEditStore((state) => state.messageId);
    const editingOriginal = useEditStore((state) => state.originalText);
    // Keep these calls separate: `||` would skip the later store hooks when an
    // earlier modal is open, desyncing React's hook chain.
    const modalOpen = askActive || approvalPending || screenCurrent;
    const textareaRef = useRef<TextareaRenderable>(null);
    const boxRef = useRef<BoxRenderable>(null);
    const instanceId = useRef(0);
    if (instanceId.current === 0) {
        instanceId.current = ++composerInstances;
    }
    const [suggestions, setSuggestions] = useState<CommandSpec[]>([]);
    const [mentions, setMentions] = useState<MentionCandidate[]>([]);
    // Sub-agents are re-read when the active agent changes: the roster is that
    // agent's children, not the whole catalog.
    const [subagents, setSubagents] = useState<NovaAgentRecord[]>([]);
    // Which `@token` the current candidates belong to. The listing is async, so
    // a stale list must never be applied to a token the user has since edited.
    const [mentionQuery, setMentionQuery] = useState<string | null>(null);
    // The catalog can change while this component stays mounted (a sub-agent was
    // just created), so it is re-read when the menu opens rather than once.
    const mentionMenuOpen = useRef(false);
    const [selectedIndex, setSelectedIndex] = useState(0);
    const [textareaHeight, setTextareaHeight] = useState(TEXTAREA_MIN_HEIGHT);
    // Keyed by the extmark that draws the chip: opentui deletes a virtual
    // extmark as a whole, so the attachment disappears with its label.
    const [attachments, setAttachments] = useState<
        { extmarkId: number; file: PastedFile }[]
    >([]);
    const attachmentType = useRef<number | null>(null);
    const mentionType = useRef<number | null>(null);
    const mentionStyleId = useRef<number | null>(null);
    const [mentionStyle, setMentionStyle] = useState<SyntaxStyle | null>(null);
    const mentionSeq = useRef(0);
    const navigatingHistory = useRef(false);
    const activeTabId = useTabStore((state) => state.activeId);
    const attachmentsRef = useRef(attachments);
    attachmentsRef.current = attachments;
    // Which tab the textarea's text currently belongs to (null = no tab, e.g.
    // unit tests rendering the composer alone, where drafts are disabled).
    const loadedTabRef = useRef<string | null | undefined>(undefined);
    const skipDraftSave = useRef(false);

    // One syntax style for accepted mentions: the textarea needs it at
    // construction, and the id is what an extmark paints with.
    useEffect(() => {
        try {
            const style = SyntaxStyle.create(renderer.nativeScene);
            mentionStyleId.current = style.registerStyle("nova.mention", {
                fg: theme.feedback.running,
            });
            setMentionStyle(style);
        } catch {
            // Without a renderer the style cannot be created; mentions still work.
        }
    }, [theme.feedback.running, renderer]);

    function applyAgentCatalog(agents: NovaAgentRecord[]): void {
        // The active agent decides whose children may be delegated to;
        // hardcoding "main" offered the wrong roster after a switch.
        setSubagents(selectableSubagents(agents, activeAgentKey));
    }

    function loadAgentCatalog(): void {
        void listAgents()
            .then(applyAgentCatalog)
            .catch(() => {
                // An empty catalog only costs the agent suggestions; the file
                // half of the menu still works.
            });
    }

    useEffect(() => {
        let cancelled = false;
        void listAgents()
            .then((agents) => {
                if (!cancelled) applyAgentCatalog(agents);
            })
            .catch(() => {
                // Same trade-off as loadAgentCatalog.
            });
        return () => {
            cancelled = true;
        };
    }, [activeAgentKey]);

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

    const chipOf = (file: PastedFile): string =>
        `▧ ${truncateMiddle(file.kind === "image" ? file.name : displayPath(file.path), CHIP_NAME_WIDTH)} ×`;

    /** Typed text without the attachment chip labels. */
    function textWithoutChips(value: string): string {
        return attachmentsRef.current.reduce(
            (text, item) => text.replace(`${chipOf(item.file)} `, ""),
            value,
        );
    }

    /** Store what is typed under the loaded tab, unless a restore/clear is running. */
    function saveDraft(): void {
        const tabId = loadedTabRef.current;
        if (!tabId || skipDraftSave.current) return;
        const input = textareaRef.current;
        writeDraft(tabId, {
            text: textWithoutChips(input?.plainText ?? ""),
            files: attachmentsRef.current.map((item) => item.file),
        });
    }

    // Each chat tab owns its composer text. Switching tabs, or coming back
    // after an approval/question replaced the composer, restores that tab's
    // draft instead of sharing one input box across every conversation.
    useEffect(() => {
        const previous = loadedTabRef.current;
        if (previous === activeTabId) return;
        const input = textareaRef.current;
        if (!input) {
            loadedTabRef.current = activeTabId;
            return;
        }
        if (previous) {
            skipDraftSave.current = true;
            writeDraft(previous, {
                text: textWithoutChips(input.plainText ?? ""),
                files: attachmentsRef.current.map((item) => item.file),
            });
            skipDraftSave.current = false;
        }
        loadedTabRef.current = activeTabId;
        if (!activeTabId) return;
        const saved = readDraft(activeTabId);
        skipDraftSave.current = true;
        clearAttachments();
        setSuggestions([]);
        setMentions([]);
        setSelectedIndex(0);
        const text = saved?.text ?? "";
        input.setText(text);
        input.cursorOffset = text.length;
        refreshSuggestions(text);
        skipDraftSave.current = false;
        if (saved && saved.files.length > 0) {
            for (const file of saved.files) insertAttachment(file);
        }
    }, [activeTabId]);

    // Attachment chips live in extmarks rather than textarea text, so their
    // removal does not always notify onContentChange; snapshot on the state change.
    useEffect(() => {
        saveDraft();
    }, [attachments]);

    /** Register the chip style once, after the textarea exists. */
    function attachmentTypeId(): number | null {
        const input = textareaRef.current;
        if (!input) return null;
        if (attachmentType.current === null) {
            attachmentType.current = input.extmarks.registerType("attachment");
        }
        return attachmentType.current;
    }

    /** Insert a chip for *image* without putting its path in the prompt. */
    function insertAttachment(file: PastedFile): void {
        const input = textareaRef.current;
        const typeId = attachmentTypeId();
        if (!input || typeId === null) return;
        const label = chipOf(file);
        const start = input.cursorOffset;
        input.insertText(`${label} `);
        const extmarkId = input.extmarks.create({
            start,
            // Cover the trailing space too: one backspace removes the chip
            // instead of nibbling at the separator first.
            end: start + label.length + 1,
            virtual: true,
            typeId,
        });
        setAttachments((list) => [...list, { extmarkId, file }]);
    }

    /** Drop attachments whose chip is no longer in the textarea. */
    function syncAttachments(): void {
        const input = textareaRef.current;
        const typeId = attachmentType.current;
        if (!input || typeId === null) return;
        const live = new Set(
            input.extmarks.getAllForTypeId(typeId).map((mark) => mark.id),
        );
        setAttachments((list) => {
            const kept = list.filter((item) => live.has(item.extmarkId));
            return kept.length === list.length ? list : kept;
        });
    }

    /** Remove every chip (they travel as attachments instead). */
    function clearAttachments(): void {
        const input = textareaRef.current;
        const typeId = attachmentType.current;
        if (input && typeId !== null) {
            for (const mark of input.extmarks.getAllForTypeId(typeId)) {
                input.extmarks.delete(mark.id);
            }
        }
        setAttachments([]);
    }

    const handlePaste = (event: PasteEvent): void => {
        const text = decodePasteBytes(event.bytes);
        if (!text.trim()) return;
        // Read the disk asynchronously, so the default paste has to be cancelled
        // now: after an await it has already inserted the text.
        event.preventDefault();
        void resolvePastedFiles(text).then((files) => {
            const input = textareaRef.current;
            if (!input) return;
            // Not a set of existing paths: insert the text ourselves (prose, a
            // URL, a half-copied list), which is the old paste behaviour.
            if (!files) {
                input.insertText(text.replace(/\r\n?/g, "\n"));
                return;
            }
            for (const file of files) insertAttachment(file);
        });
    };

    function refreshSuggestions(value: string): void {
        if (value.trim().startsWith("/")) {
            const items = matchCommands(value);
            setSuggestions(items);
            setMentions([]);
            setSelectedIndex(0);
        } else {
            setSuggestions([]);
            void refreshMentions(value);
        }
        const ta = textareaRef.current;
        if (ta) {
            const lines = ta.lineCount ?? 1;
            setTextareaHeight((prev) => {
                const next = Math.min(
                    TEXTAREA_MAX_HEIGHT,
                    Math.max(TEXTAREA_MIN_HEIGHT, lines),
                );
                return next === prev ? prev : next;
            });
        }
    }

    /** List `@` candidates for the token at the end of *value*. */
    async function refreshMentions(value: string): Promise<void> {
        const token = activeMention(value);
        if (!token) {
            mentionMenuOpen.current = false;
            setMentions([]);
            setMentionQuery(null);
            return;
        }
        if (!mentionMenuOpen.current) {
            mentionMenuOpen.current = true;
            loadAgentCatalog();
        }
        // The listing is async, so a slower older request must not overwrite the
        // answer for what is now in the composer.
        const seq = ++mentionSeq.current;
        // Agents need no disk read: publish them synchronously so an Enter
        // pressed before the readdir returns cannot see the previous query's
        // menu. Path queries keep the old menu until the listing lands.
        if (!token.query.includes("/")) {
            const sync = buildMentionCandidates(subagents, [], token.query);
            if (sync.length > 0) {
                setMentions(sync);
                setMentionQuery(token.query);
                setSelectedIndex(0);
            }
        }
        const paths = await completeMentions(token.query, WORKSPACE_DIR);
        if (seq !== mentionSeq.current) return;
        setMentions(buildMentionCandidates(subagents, paths, token.query));
        setMentionQuery(token.query);
        setSelectedIndex(0);
    }

    /** Replace the active `@` token with the chosen agent or path.
     *
     *  Returns false when the text no longer matches the menu it came from — the
     *  caller must then fall through instead of swallowing the keypress. */
    function acceptMention(
        item: MentionCandidate,
        expectedQuery: string | null = mentionQuery,
    ): boolean {
        const input = textareaRef.current;
        const value = input?.plainText ?? "";
        const token = activeMention(value);
        if (!input || !token || token.query !== expectedQuery) {
            setMentions([]);
            setMentionQuery(null);
            return false;
        }
        const text = mentionText(item);
        const next = `${value.slice(0, token.start)}${text}${value.slice(token.start + 1 + token.query.length)}`;
        input.setText(next);
        input.cursorOffset = next.length;
        // A directory is a half-typed path — the user keeps appending to it, so
        // only a finished reference becomes one delete-able unit.
        if (item.kind !== "dir") {
            markMention(token.start, text);
        }
        refreshSuggestions(next);
        return true;
    }

    /** Make an accepted mention one unit: coloured, and removed by one backspace.
     *
     *  Virtual, like the attachment chips, is what makes the deletion wrapper
     *  swallow the whole span instead of one character. Styling is best-effort —
     *  a reference that is not yellow is still usable, so a failure here must not
     *  throw away the completion. */
    function markMention(start: number, text: string): void {
        const input = textareaRef.current;
        if (!input) return;
        try {
            if (mentionType.current === null) {
                mentionType.current = input.extmarks.registerType("mention");
            }
            input.extmarks.create({
                start,
                // Includes the trailing space, so deleting the mention does not
                // leave a stray separator behind.
                end: start + text.length,
                virtual: true,
                typeId: mentionType.current,
                styleId: mentionStyleId.current ?? undefined,
            });
        } catch {
            // Styling is a nicety; the text already landed.
        }
    }

    function clearComposer(): void {
        const tabId = loadedTabRef.current;
        skipDraftSave.current = true;
        textareaRef.current?.clear();
        skipDraftSave.current = false;
        if (tabId) clearDraft(tabId);
        setSuggestions([]);
        setMentions([]);
        setTextareaHeight(TEXTAREA_MIN_HEIGHT);
    }

    async function submitCurrent(): Promise<void> {
        const value = textareaRef.current?.plainText ?? "";
        // An open subagent panel owns Enter: it opens the selected child view.
        const panel = useSubagentPanelStore.getState();
        if (panel.open) {
            const task = panel.entries[panel.selected];
            if (task) void openSubagentView(task);
            return;
        }
        // An edited question is sent as an edit, whatever it starts with: the
        // user is replacing a question, not typing a command.
        if (editingMessageId) {
            const text = value.trim();
            if (!text || isStreaming) return;
            clearComposer();
            useEditStore.getState().clear();
            await editAndResend(editingMessageId, text);
            return;
        }
        // Commands first: if input starts with / and is a known command (id or
        // alias), execute it directly without relying on the async suggestions.
        if (value.trim().startsWith("/")) {
            const parsed = parseCommand(value);
            const resolved = parsed ? resolveCommandId(parsed.id) : null;
            if (parsed && resolved) {
                clearComposer();
                onCommand(resolved, parsed.args);
                return;
            }
        }
        // The mention menu owns Enter while it is open. Without this the textarea
        // submits whatever is typed — a bare `@` — and the user gets an answer to
        // a question they were still composing.
        if (mentions.length > 0) {
            const item = mentions[selectedIndex] ?? mentions[0];
            if (item && acceptMention(item)) return;
            // Stale race: the menu still belongs to the previous query. Recompute
            // agents for the token now in the composer; if the highlighted row
            // still prefixes it, swallow Enter instead of sending the raw token.
            const token = activeMention(value);
            if (token && !token.query.includes("/")) {
                const fresh = buildMentionCandidates(subagents, [], token.query);
                const freshItem = fresh[selectedIndex] ?? fresh[0];
                if (freshItem && acceptMention(freshItem, token.query)) return;
            }
            if (
                token &&
                item &&
                item.insert.toLowerCase().startsWith(token.query.toLowerCase())
            )
                return;
        }
        if (suggestions.length > 0) {
            const item = suggestions[selectedIndex];
            if (item) {
                const parsed = parseCommand(item.usage);
                if (parsed) {
                    clearComposer();
                    onCommand(parsed.id, parsed.args);
                }
            }
            return;
        }
        // An unknown `/word` is almost always a mistyped command: keep the text
        // and say so instead of spending a model turn on it. Paths like
        // `/Users/me` contain another slash and still go through as a message.
        const unknown = unknownSlashCommand(value);
        if (unknown) {
            useToastStore
                .getState()
                .show(`Unknown command /${unknown} — nothing sent`, 3000);
            return;
        }
        if (!value.trim()) {
            return;
        }
        const body = attachments
            .reduce((text, item) => text.replace(`${chipOf(item.file)} `, ""), value)
            .trim();
        // Images travel as attachments; files are referenced by path so the
        // agent reads them with its own tools (permissions still apply).
        const images = attachments.flatMap((item) =>
            item.file.kind === "image" && item.file.image
                ? [toNovaAttachment(item.file.image)]
                : [],
        );
        // Both kinds carry their path. A file is read by the agent's tools; an
        // image is usually seen inline, but a model that cannot see pictures (or
        // a gateway that drops them) still gets a path it can open.
        const references = attachments.flatMap((item) =>
            item.file.kind === "file"
                ? [`Attached file: \`${displayPath(item.file.path)}\``]
                : item.file.kind === "image"
                  ? [`Attached image: \`${displayPath(item.file.path)}\``]
                  : [],
        );
        const message = [body, ...references].filter(Boolean).join("\n");
        if (!message) return;
        // Only the typed prompt goes into history; the decorated `message`
        // carries attachment lines the user never wrote.
        if (body) rememberInput(body);
        // A file-only message still needs something to show in the bubble.
        const display =
            body ||
            attachments
                .filter((item) => item.file.kind === "file")
                .map((item) => `▧ ${item.file.name}`)
                .join(" ");
        clearComposer();
        clearAttachments();
        if (isStreaming) {
            const sessionId = useChatStore.getState().sessionId;
            let steered = false;
            let steerId: string | undefined;
            if (sessionId) {
                try {
                    const result = await steerSession(sessionId, {
                        message,
                        displayText: display || undefined,
                        attachments: images,
                    });
                    steered = true;
                    steerId = result.item_id;
                } catch (err) {
                    // Fall back to the local queue so the message is not lost,
                    // but say so: a silent fallback looks exactly like a
                    // working steer that merely delivered late.
                    console.warn("[steer] endpoint failed, queueing locally", err);
                    useToastStore
                        .getState()
                        .show(
                            "Steer unavailable — queued for after this turn",
                            4000,
                        );
                    steered = false;
                }
            }
            useChatStore.getState().enqueueQueuedTurn(
                {
                    message,
                    displayText: display || undefined,
                    attachments: images,
                    steer: steered || undefined,
                    steerId,
                },
                undefined,
                sessionId ?? undefined,
            );
            return;
        }
        await runChatStream({
            message,
            displayText: display || undefined,
            attachments: images,
        });
    }

    function handleKeyDown(event: KeyEvent): void {
        // Handled here as well as in App: whichever listener runs first, the
        // textarea must not insert a tab for Shift+Tab.
        if (event.shift && event.name === "tab") {
            cycleMode();
            event.preventDefault();
            return;
        }
        // Escape abandons an edit: the question keeps the text it had.
        if (event.name === "escape" && editingMessageId) {
            useEditStore.getState().clear();
            textareaRef.current?.clear();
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
                setSelectedIndex((i) =>
                    Math.min(suggestions.length - 1, i + 1),
                );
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
                    textareaRef.current?.setText(`${item.usage} `);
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
            const draft = textareaRef.current?.plainText ?? "";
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
        const input = textareaRef.current;
        const value = input?.plainText ?? "";
        if (
            input &&
            (!value.includes("\n") || isNavigatingHistory())
        ) {
            if (event.name === "up") {
                const previous = historyUp(value);
                if (previous !== null) {
                    navigatingHistory.current = true;
                    input.setText(previous);
                    input.cursorOffset = previous.length;
                    event.preventDefault();
                    return;
                }
            }
            if (event.name === "down") {
                const next = historyDown();
                if (next !== null) {
                    navigatingHistory.current = true;
                    input.setText(next);
                    input.cursorOffset = next.length;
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
            void requestInterrupt();
        }
    }

    const card = variant === "card";
    // One popup serves both menus; the mention list wins because a `@` token and
    // a leading `/` cannot be active in the same composer text.
    const menuItems: CommandSpec[] = mentions.length
        ? mentions.map((item) => ({
              id: item.value,
              label: item.label,
              description: item.hint,
              usage: item.label,
              aliases: [],
          }))
        : suggestions;
    // The root paints the menu (see MenuOverlay); the composer only owns its
    // state. Publishing here keeps one source of truth for which row is
    // selected.
    const menuKey = `${menuItems.length}:${selectedIndex}`;
    // Only the instance that published may clear: with a second composer mounted
    // (tests, or a future split view) an empty one would wipe a live menu.
    const publishedMenu = useRef(false);
    useEffect(() => {
        if (menuItems.length === 0) {
            if (publishedMenu.current) {
                publishedMenu.current = false;
                useMenuStore.getState().clear(instanceId.current);
            }
            return;
        }
        publishedMenu.current = true;
        const rows = Math.min(MENU_ROWS, menuItems.length);
        const box = boxRef.current;
        useMenuStore
            .getState()
            .show(
                menuItems,
                selectedIndex,
                rows + MENU_CHROME,
                {
                    x: box?.x ?? 0,
                    y: box?.y ?? 0,
                    width: box?.width ?? 0,
                    // Flush against the composer's outer top edge. In the card
                    // layout the composer sits one row inside the frame's
                    // border, so the menu has to stop one row higher.
                    edgeY: (box?.y ?? 0) - (card ? 1 : 0),
                },
                instanceId.current,
            );
    }, [menuKey]);

    // The composer moves when the textarea grows and when a turn ends. Poll the
    // measured box while the menu is open, the same way opencode does it (50 ms);
    // a stale anchor leaves the menu floating in the wrong place.
    const menuOpen = menuItems.length > 0;
    useEffect(() => {
        if (!menuOpen) return;
        const update = (): void => {
            const box = boxRef.current;
            if (!box) return;
            useMenuStore
                .getState()
                .setAnchor({
                    x: box.x,
                    y: box.y,
                    width: box.width,
                    edgeY: box.y - (card ? 1 : 0),
                });
        };
        update();
        const timer = setInterval(update, 50);
        return () => clearInterval(timer);
    }, [menuOpen]);

    // A menu that outlives the composer would hang over the next screen.
    useEffect(
        () => () => useMenuStore.getState().clear(instanceId.current),
        [],
    );

    // Pointer handlers for the root-painted menu. Kept in a ref so a click sees
    // the menu that is on screen now, not the one that existed at mount.
    const pickRef = useRef<(index: number) => void>(() => {});
    pickRef.current = (index: number): void => {
        // The mention list and the command list are built from different sources;
        // the same index means a different row in each.
        if (mentions.length > 0) {
            const mention = mentions[index];
            if (mention) acceptMention(mention);
            return;
        }
        const item = menuItems[index];
        if (!item) return;
        const parsed = parseCommand(item.usage);
        if (parsed) {
            clearComposer();
            onCommand(parsed.id, parsed.args);
        }
    };
    useEffect(() => {
        useMenuStore.getState().setHandlers({
            owner: instanceId.current,
            hover: (index) => setSelectedIndex(index),
            pick: (index) => pickRef.current(index),
        });
    }, []);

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
                <text fg={theme.primary.muted} content="> " height={textareaHeight} />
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
                    syntaxStyle={mentionStyle ?? undefined}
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
                        refreshSuggestions(value);
                        syncAttachments();
                        saveDraft();
                    }}
                    onPaste={handlePaste}
                    onKeyDown={handleKeyDown}
                    wrapMode="word"
                    height={textareaHeight}
                />
            </box>
        </box>
    );
}
