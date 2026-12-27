/** `/pr-comments`: open the PR comments screen for the current session. */
import type { NovaPrComment, NovaPrCommentsResult } from "../api/types.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore, type Screen } from "../stores/screen-store.ts";

export type PrCommentsDeps = {
    sessionId?: string | null;
    openScreen?: (screen: Screen) => void;
};

/**
 * Open the pr-comments screen, or return the toast line explaining why not.
 * An empty answer means the screen opened.
 */
export function prCommentsOpenSession(deps: PrCommentsDeps = {}): string {
    const sessionId =
        deps.sessionId !== undefined
            ? deps.sessionId
            : useChatStore.getState().sessionId;
    if (!sessionId) return "No open session";
    const open = deps.openScreen ?? useScreenStore.getState().open;
    open({ kind: "pr-comments" });
    return "";
}

/** Header line for one comment: author, kind/state, location, timestamp. */
export function formatPrCommentHeader(comment: NovaPrComment): string {
    const kind = comment.state
        ? `${comment.kind} ${comment.state}`
        : comment.kind;
    const where = comment.path
        ? `${comment.path}${comment.line != null ? `:${comment.line}` : ""} · `
        : "";
    return `${comment.author} · ${kind} · ${where}${comment.created_at}`;
}

/** Render PR comments as plain lines for the scrollable screen. */
export function formatPrComments(result: NovaPrCommentsResult): string[] {
    if (result.comments.length === 0) return ["(no comments yet)"];
    const lines: string[] = [];
    for (const comment of result.comments) {
        lines.push(formatPrCommentHeader(comment));
        lines.push(...comment.body.split("\n"));
        lines.push("");
    }
    lines.pop();
    return lines;
}

/** `PR #42 — title` heading for the screen. */
export function formatPrTitle(result: NovaPrCommentsResult): string {
    return `PR #${result.number} — ${result.title}`;
}
