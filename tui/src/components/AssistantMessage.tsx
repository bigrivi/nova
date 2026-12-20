/** Assistant message card: renders by parts (markdown / reasoning / tool-call) */
import { memo } from "react";
import { useTheme } from "../context/theme.tsx";
import { groupAssistantParts, type AssistantRenderItem } from "../lib/group-parts.ts";
import type { MessagePart, TuiMessage } from "../stores/chat-store.ts";
import {
    useExpandStore,
    useExpanded,
} from "../stores/expand-store.ts";
import { ExploredGroup } from "./ExploredGroup.tsx";
import { MarkdownPart } from "./parts/MarkdownPart.tsx";
import { ReasoningPart } from "./parts/ReasoningPart.tsx";
import { ThinkingSpinner } from "./parts/ThinkingSpinner.tsx";
import { ToolCallPartView } from "./parts/ToolCallPart.tsx";

export const AssistantMessage = memo(function AssistantMessage({
    message,
}: {
    message: TuiMessage;
}) {
    const isStreaming = message.status === "streaming";
    const items = groupAssistantParts(message.id, message.parts);
    const theme = useTheme();

    return (
        <box flexDirection="column" paddingX={2}>
            {items.map((item) =>
                item.kind === "explore" ? (
                    <ExploreRow key={item.key} item={item} />
                ) : (
                    <PartView
                        key={`${message.id}:part:${item.index}`}
                        stateKey={`${message.id}:part:${item.index}`}
                        part={item.part}
                        streaming={isStreaming}
                    />
                ),
            )}
            {message.stopped ? (
                <box marginTop={1}>
                    <text fg={theme.text.muted} content="■ stopped by you" />
                </box>
            ) : null}
            {message.error ? (
                <box marginTop={1}><text fg={theme.feedback.error} content={message.error} /></box>
            ) : null}
        </box>
    );
});

/** Exploration groups keep their expanded state in the shared expand store, so
 *  switching tabs or Ctrl+O does not reset them. */
function ExploreRow({
    item,
}: {
    item: Extract<AssistantRenderItem, { kind: "explore" }>;
}) {
    const expanded = useExpanded(item.key);
    const toggle = useExpandStore((state) => state.toggle);
    return (
        <ExploredGroup
            parts={item.parts}
            expanded={expanded}
            onToggle={() => toggle(item.key)}
        />
    );
}

function PartView({
    part,
    streaming,
    stateKey,
}: {
    part: MessagePart;
    streaming: boolean;
    stateKey: string;
}) {
    const theme = useTheme();
    switch (part.type) {
        case "text":
            if (!part.text.trim()) {
                return null;
            }
            return (
                <box flexDirection="row" marginTop={1}>
                    <text fg={theme.feedback.success} content="●" flexShrink={0} />
                    <box flexGrow={1} paddingX={1} flexShrink={1}>
                        <MarkdownPart text={part.text} streaming={streaming} />
                    </box>
                </box>
            );
        case "reasoning":
            return <ReasoningPart part={part} stateKey={stateKey} />;
        case "tool-call":
            return <ToolCallPartView part={part} />;
        case "pending":
            return <ThinkingSpinner />;
    }
}
