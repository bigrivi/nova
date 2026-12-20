/** Click a queued message → delete it or copy its text. */
import { useRenderer } from "@opentui/react";
import { cancelSteer } from "../../api/session-actions.ts";
import { errorText } from "../../lib/errors.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { SearchableList } from "./SearchableList.tsx";

export function QueuedActionsScreen({ queueId }: { queueId: string }) {
    const renderer = useRenderer();
    const sessionId = useChatStore((state) => state.sessionId);
    const turn = useChatStore((state) =>
        state.queuedRuns.find((item) => item.id === queueId),
    );

    /** Withdraw a delivered-to-nobody steer before dropping its bubble. */
    async function deleteTurn(): Promise<void> {
        if (turn?.steer && turn.steerId && sessionId) {
            try {
                await cancelSteer(sessionId, turn.steerId);
            } catch (err: unknown) {
                // The message may already have reached the step boundary; keep
                // the bubble so the transcript and the queue cannot disagree.
                useToastStore
                    .getState()
                    .show(`Could not cancel steer: ${errorText(err)}`, 4000);
                return;
            }
        }
        useChatStore.getState().removeQueuedTurn(queueId);
        useScreenStore.getState().close();
        useToastStore
            .getState()
            .show(turn?.steer ? "Removed pending steer" : "Removed queued message");
    }

    return (
        <SearchableList
            title={turn?.steer ? "Pending steer" : "Queued message"}
            items={
                turn
                    ? [
                          {
                              label: turn.steer ? "Cancel steer" : "Delete",
                              value: "delete",
                          },
                          { label: "Copy text", value: "copy" },
                      ]
                    : []
            }
            onSelect={async (value) => {
                if (value === "delete") {
                    await deleteTurn();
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
