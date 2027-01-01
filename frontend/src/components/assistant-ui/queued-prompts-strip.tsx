import { X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cancelSteerChat } from "../../lib/nova-api";
import { useConversationStore } from "../../stores/conversation-store";
import { useNoticeStore } from "../../stores/notice-store";
import { useQueueStore, type QueuedItem } from "../../stores/queue-store";

/**
 * Messages sent while a turn is streaming, waiting for the turn to finish.
 * Read-only listing with per-item removal; no edit/retrieve by design.
 */
export function QueuedPromptsStrip() {
    const { t } = useTranslation();
    const currentThreadId = useConversationStore(
        (state) => state.currentThreadId,
    );
    const items = useQueueStore((state) => state.byThread[currentThreadId]);
    const removeItem = useQueueStore((state) => state.removeItem);

    if (!items || items.length === 0) {
        return null;
    }

    const handleRemove = async (item: QueuedItem) => {
        // A steer bubble lives on the server until delivery, so removing it
        // locally first would strand a message the turn still receives.
        // Cancel server-side first; a 404 means already delivered (gone) and
        // also clears the bubble — only other failures keep it.
        if (item.steer && item.steerId) {
            const status = await cancelSteerChat(
                currentThreadId,
                item.steerId,
            );
            const gone = (status >= 200 && status < 300) || status === 404;
            if (!gone) {
                useNoticeStore
                    .getState()
                    .show(t("composer.cancelSteerFailed"));
                return;
            }
        }
        removeItem(currentThreadId, item.id);
    };

    return (
        <div className="pointer-events-auto mb-2">
            <ul className="flex flex-col gap-1.5">
                {items.map((item) => {
                    const attachmentNames = (item.attachments ?? [])
                        .map((attachment) => attachment.name)
                        .filter((name) => name.length > 0)
                        .join(", ");
                    return (
                        <li
                            key={item.id}
                            className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-1.5 text-sm text-muted-foreground shadow-sm"
                        >
                            <span aria-hidden="true" className="shrink-0">
                                {item.steer ? "↪" : "»"}
                            </span>
                            <span className="min-w-0 flex-1 truncate">
                                {item.text}
                            </span>
                            {attachmentNames ? (
                                <span className="shrink-0 truncate text-xs">
                                    {attachmentNames}
                                </span>
                            ) : null}
                            <button
                                type="button"
                                className="shrink-0 rounded p-0.5 hover:bg-muted hover:text-foreground"
                                aria-label={t("composer.removeQueuedMessage")}
                                onClick={() => {
                                    void handleRemove(item);
                                }}
                            >
                                <X className="size-3.5" />
                            </button>
                        </li>
                    );
                })}
            </ul>
        </div>
    );
}
