/** In-memory per-tab composer drafts.
 *
 *  Switching chat tabs, or having the composer replaced by an approval or a
 *  question and coming back, must not throw away what was typed. Drafts live
 *  for the life of the process only; they are intentionally not persisted. */
import type { PastedFile } from "./attachments.ts";

export type ComposerDraft = {
    /** Text without attachment chip labels; chips are rebuilt from `files`. */
    text: string;
    files: PastedFile[];
};

const drafts = new Map<string, ComposerDraft>();

export function readDraft(tabId: string): ComposerDraft | undefined {
    return drafts.get(tabId);
}

export function writeDraft(tabId: string, draft: ComposerDraft): void {
    if (!draft.text.trim() && draft.files.length === 0) {
        drafts.delete(tabId);
        return;
    }
    drafts.set(tabId, { text: draft.text, files: [...draft.files] });
}

export function clearDraft(tabId: string): void {
    drafts.delete(tabId);
}

export function hasDraft(tabId: string): boolean {
    const draft = drafts.get(tabId);
    return (
        draft !== undefined &&
        (draft.text.trim().length > 0 || draft.files.length > 0)
    );
}

/** Tests only: forget every tab's draft. */
export function clearAllDrafts(): void {
    drafts.clear();
}
