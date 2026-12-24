/** Composer submission: commands, edits, mentions, attachments, steer/queue. */
import type { TextareaRenderable } from "@opentui/core";
import { steerSession } from "../../api/session-actions.ts";
import type { NovaAgentRecord } from "../../api/types.ts";
import {
    parseCommand,
    resolveCommandId,
    unknownSlashCommand,
    type CommandSpec,
} from "../../commands.ts";
import { displayPath, toNovaAttachment } from "../../lib/attachments.ts";
import { activeMention } from "../../lib/file-completion.ts";
import { rememberInput } from "../../lib/input-history.ts";
import {
    buildMentionCandidates,
    type MentionCandidate,
} from "../../lib/mentions.ts";
import { openSubagentView } from "../../lib/subagent-nav.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useEditStore } from "../../stores/edit-store.ts";
import { useSubagentPanelStore } from "../../stores/subagent-panel-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { editAndResend, runChatStream } from "../../stream/chat-stream.ts";
import { chipOf, type AttachmentChip } from "./attachments.ts";
import type { ComposerCommandHandler } from "./types.ts";

export type OutgoingMessage = {
    body: string;
    images: ReturnType<typeof toNovaAttachment>[];
    message: string;
    display: string;
};

/** Build the payload the model and the transcript bubble receive from composer text. */
export function buildOutgoingMessage(
    value: string,
    attachments: readonly AttachmentChip[],
): OutgoingMessage {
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
    // A file-only message still needs something to show in the bubble.
    const display =
        body ||
        attachments
            .filter((item) => item.file.kind === "file")
            .map((item) => `▧ ${item.file.name}`)
            .join(" ");
    return { body, images, message, display };
}

export type SubmitComposerOptions = {
    textarea: TextareaRenderable | null;
    editingMessageId: string | null;
    isStreaming: boolean;
    attachments: readonly AttachmentChip[];
    mentions: MentionCandidate[];
    subagents: NovaAgentRecord[];
    suggestions: CommandSpec[];
    selectedIndex: number;
    acceptMention: (
        item: MentionCandidate,
        expectedQuery?: string | null,
    ) => boolean;
    clearComposer: () => void;
    clearAttachments: () => void;
    onCommand: ComposerCommandHandler;
};

export async function submitComposer(
    options: SubmitComposerOptions,
): Promise<void> {
    const {
        textarea,
        editingMessageId,
        isStreaming,
        attachments,
        mentions,
        subagents,
        suggestions,
        selectedIndex,
        acceptMention,
        clearComposer,
        clearAttachments,
        onCommand,
    } = options;
    const value = textarea?.plainText ?? "";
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
            onCommand(resolved, parsed.args, parsed.rawArgs ?? parsed.args);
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
                onCommand(parsed.id, parsed.args, parsed.rawArgs ?? parsed.args);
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
    const { body, images, message, display } = buildOutgoingMessage(
        value,
        attachments,
    );
    if (!message) return;
    // Only the typed prompt goes into history; the decorated `message`
    // carries attachment lines the user never wrote.
    if (body) rememberInput(body);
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
