/** Per-tab composer draft saving and switching. */
import type { TextareaRenderable } from "@opentui/core";
import { useEffect, useRef, type RefObject } from "react";
import {
    clearDraft,
    readDraft,
    writeDraft,
} from "../../lib/composer-drafts.ts";
import {
    readImageAttachment,
    type PastedFile,
} from "../../lib/attachments.ts";
import {
    textWithoutChips,
    type AttachmentChip,
} from "./attachments.ts";

export function useComposerDrafts({
    textareaRef,
    activeTabId,
    attachmentsRef,
    resetMenus,
    refreshSuggestions,
    clearAttachments,
    insertAttachment,
    upgradeImage,
}: {
    textareaRef: RefObject<TextareaRenderable | null>;
    activeTabId: string | null;
    attachmentsRef: { current: AttachmentChip[] };
    resetMenus: () => void;
    refreshSuggestions: (value: string) => void;
    clearAttachments: () => void;
    insertAttachment: (file: PastedFile) => void;
    upgradeImage: (
        path: string,
        image: NonNullable<PastedFile["image"]>,
    ) => void;
}) {
    // Which tab the textarea's text currently belongs to (null = no tab, e.g.
    // unit tests rendering the composer alone, where drafts are disabled).
    const loadedTabRef = useRef<string | null | undefined>(undefined);
    const skipDraftSave = useRef(false);
    const latest = useRef({
        resetMenus,
        refreshSuggestions,
        clearAttachments,
        insertAttachment,
        upgradeImage,
    });
    latest.current = {
        resetMenus,
        refreshSuggestions,
        clearAttachments,
        insertAttachment,
        upgradeImage,
    };

    /** Store what is typed under the loaded tab, unless a restore/clear is running. */
    function saveDraft(): void {
        const tabId = loadedTabRef.current;
        if (!tabId || skipDraftSave.current) return;
        const input = textareaRef.current;
        writeDraft(tabId, {
            text: textWithoutChips(input?.plainText ?? "", attachmentsRef.current),
            files: attachmentsRef.current.map((item) => item.file),
        });
    }

    // Each chat tab owns its composer text. Switching tabs, or coming back
    // after an approval/question replaced the composer, restores that tab's
    // draft instead of sharing one input box across every conversation.
    useEffect(() => {
        let cancelled = false;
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
                text: textWithoutChips(
                    input.plainText ?? "",
                    attachmentsRef.current,
                ),
                files: attachmentsRef.current.map((item) => item.file),
            });
            skipDraftSave.current = false;
        }
        loadedTabRef.current = activeTabId;
        if (!activeTabId) return;
        const saved = readDraft(activeTabId);
        skipDraftSave.current = true;
        latest.current.clearAttachments();
        latest.current.resetMenus();
        const text = saved?.text ?? "";
        input.setText(text);
        input.cursorOffset = text.length;
        latest.current.refreshSuggestions(text);
        skipDraftSave.current = false;
        if (saved && saved.files.length > 0) {
            for (const file of saved.files) {
                latest.current.insertAttachment(file);
                if (file.kind === "image" && !file.image) {
                    const path = file.path;
                    void readImageAttachment(path).then(
                        (image) => {
                            if (
                                image &&
                                !cancelled &&
                                loadedTabRef.current === activeTabId
                            ) {
                                latest.current.upgradeImage(path, image);
                            }
                        },
                        () => {
                            // A moved/deleted image stays a named reference.
                        },
                    );
                }
            }
        }
        return () => {
            cancelled = true;
        };
    }, [activeTabId]);

    /** Clear the textarea without saving a draft, and drop the stored draft. */
    function clearActiveDraft(): void {
        const tabId = loadedTabRef.current;
        skipDraftSave.current = true;
        textareaRef.current?.clear();
        skipDraftSave.current = false;
        if (tabId) clearDraft(tabId);
    }

    return { saveDraft, clearActiveDraft };
}
