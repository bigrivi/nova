/** Attachment chips shown as virtual extmarks inside the composer textarea. */
import {
    decodePasteBytes,
    type PasteEvent,
    type TextareaRenderable,
} from "@opentui/core";
import { useRef, useState, type RefObject } from "react";
import {
    displayPath,
    resolvePastedFiles,
    type PastedFile,
} from "../../lib/attachments.ts";
import { truncateMiddle } from "../../lib/display-width.ts";
import { insertionForPaste } from "../../lib/paste-collapse.ts";

/** Width reserved for the file name inside an attachment chip. */
export const CHIP_NAME_WIDTH = 28;

export type AttachmentChip = { extmarkId: number; file: PastedFile };

/** The visible label of one attachment chip. */
export function chipOf(file: PastedFile): string {
    return `▧ ${truncateMiddle(
        file.kind === "image" ? file.name : displayPath(file.path),
        CHIP_NAME_WIDTH,
    )} ×`;
}

/** Typed text without the attachment chip labels. */
export function textWithoutChips(
    value: string,
    attachments: readonly AttachmentChip[],
): string {
    return attachments.reduce(
        (text, item) => text.replace(`${chipOf(item.file)} `, ""),
        value,
    );
}

export function useComposerAttachments({
    textareaRef,
    onChange,
}: {
    textareaRef: RefObject<TextareaRenderable | null>;
    /** Called after attachments change; the draft saver subscribes here. */
    onChange: () => void;
}) {
    const [attachments, setAttachments] = useState<AttachmentChip[]>([]);
    const attachmentsRef = useRef(attachments);
    const attachmentType = useRef<number | null>(null);

    function updateAttachments(updater: (current: AttachmentChip[]) => AttachmentChip[]): void {
        const next = updater(attachmentsRef.current);
        attachmentsRef.current = next;
        setAttachments(next);
    }

    /** Register the chip extmark type once, after the textarea exists. */
    function attachmentTypeId(): number | null {
        const input = textareaRef.current;
        if (!input) return null;
        if (attachmentType.current === null) {
            attachmentType.current = input.extmarks.registerType("attachment");
        }
        return attachmentType.current;
    }

    /** Insert a chip for *file* without putting its path in the prompt. */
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
        updateAttachments((list) => [...list, { extmarkId, file }]);
        onChange();
    }

    /** Drop attachments whose chip is no longer in the textarea. */
    function syncAttachments(): void {
        const input = textareaRef.current;
        const typeId = attachmentType.current;
        if (!input || typeId === null) return;
        const live = new Set(
            input.extmarks.getAllForTypeId(typeId).map((mark) => mark.id),
        );
        const kept = attachmentsRef.current.filter((item) =>
            live.has(item.extmarkId),
        );
        if (kept.length === attachmentsRef.current.length) return;
        updateAttachments(() => kept);
        onChange();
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
        updateAttachments(() => []);
        onChange();
    }

    /** Attach a reloaded image payload to a restored image draft. */
    function upgradeImage(
        path: string,
        image: NonNullable<PastedFile["image"]>,
    ): void {
        let changed = false;
        const next = attachmentsRef.current.map((item) => {
            if (
                item.file.kind === "image" &&
                !item.file.image &&
                item.file.path === path
            ) {
                changed = true;
                return { ...item, file: { ...item.file, image } };
            }
            return item;
        });
        if (!changed) return;
        updateAttachments(() => next);
        onChange();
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
                // Long prose collapses to a [Text#N] token at the cursor;
                // file/image pastes above keep the attachment-chip path.
                input.insertText(insertionForPaste(text, input.plainText));
                return;
            }
            for (const file of files) insertAttachment(file);
        });
    };

    return {
        attachments,
        attachmentsRef,
        insertAttachment,
        syncAttachments,
        clearAttachments,
        handlePaste,
        upgradeImage,
    };
}
