/** Click a queued message → delete it or copy its text. */
import { useRenderer } from "@opentui/react";
import { useChatStore } from "../../stores/chat-store.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { SearchableList } from "./SearchableList.tsx";

export function QueuedActionsScreen({ queueId }: { queueId: string }) {
    const renderer = useRenderer();
    const turn = useChatStore((state) =>
        state.queuedRuns.find((item) => item.id === queueId),
    );

    return (
        <SearchableList
            title="Queued message"
            items={
                turn
                    ? [
                          { label: "Delete", value: "delete" },
                          { label: "Copy text", value: "copy" },
                      ]
                    : []
            }
            onSelect={(value) => {
                if (value === "delete") {
                    useChatStore.getState().removeQueuedTurn(queueId);
                    useScreenStore.getState().close();
                    useToastStore.getState().show("Removed queued message");
                    return;
                }
                if (value === "copy") {
                    if (turn) {
                        renderer.copyToClipboardOSC52(
                            turn.displayText ?? turn.message,
                        );
                    }
                    useScreenStore.getState().close();
                    return;
                }
            }}
            onClose={() => useScreenStore.getState().close()}
            emptyText="no actions"
        />
    );
}
