/** The queue above the composer: messages waiting behind the running turn. */
import { useTerminalDimensions } from "@opentui/react";
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore } from "../stores/screen-store.ts";
import { UserMessageBubble } from "./UserMessage.tsx";

export function QueuedPrompts() {
    const queuedRuns = useChatStore((state) => state.queuedRuns);
    const dimensions = useTerminalDimensions();
    if (queuedRuns.length === 0) return null;
    return (
        <box
            flexDirection="column"
            flexShrink={0}
            gap={1}
            maxHeight={Math.max(3, Math.floor(dimensions.height * 0.4))}
            overflow="hidden"
        >
            {queuedRuns.map((turn) => (
                <UserMessageBubble
                    key={turn.id}
                    text={turn.displayText ?? turn.message}
                    images={(turn.attachments ?? []).map((a) => a.name)}
                    queued={turn.steer !== true}
                    steering={turn.steer === true}
                    marginTop={0}
                    onActivate={() =>
                        useScreenStore
                            .getState()
                            .open({ kind: "queued-actions", queueId: turn.id })
                    }
                />
            ))}
        </box>
    );
}
