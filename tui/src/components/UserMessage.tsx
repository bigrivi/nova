import { memo, useRef, useState } from "react";
import { useTheme } from "../context/theme.tsx";
import { useScreenStore } from "../stores/screen-store.ts";
import type { TuiMessage } from "../stores/chat-store.ts";
import { mixColor } from "../themes/color.ts";

export function UserMessageBubble({
    text,
    images,
    queued,
    steering,
    marginTop = 1,
    onActivate,
}: {
    text: string;
    images: string[];
    queued?: boolean;
    /** A pending steer into the running turn, not a local next-turn queue. */
    steering?: boolean;
    marginTop?: number;
    onActivate?: () => void;
}) {
    const theme = useTheme();
    const [hovered, setHovered] = useState(false);
    // A click (no drag) opens the message's actions; a drag is a text
    // selection, which already copied itself on mouseup.
    const dragged = useRef(false);
    const pending = queued === true || steering === true;
    const label = steering
        ? "steer pending"
        : queued
          ? "queued for next turn"
          : null;

    return (
        <box
            flexDirection="column"
            flexShrink={0}
            paddingX={2}
            paddingTop={1}
            paddingBottom={1}
            marginTop={marginTop}
            minHeight={3}
            justifyContent="center"
            backgroundColor={
                hovered
                    ? mixColor(theme.background.raised, theme.primary.base, 0.16)
                    : theme.background.raised
            }
            onMouseOver={() => setHovered(true)}
            onMouseOut={() => setHovered(false)}
            onMouseDown={() => {
                dragged.current = false;
            }}
            onMouseMove={() => {
                dragged.current = true;
            }}
            onMouseUp={(event) => {
                if (!onActivate) return;
                if (event.button !== 0) return;
                if (dragged.current) return;
                onActivate();
            }}
        >
            <box flexDirection="row" gap={1}>
                <text
                    fg={pending ? theme.feedback.running : theme.primary.muted}
                    content={steering ? "↪" : queued ? "»" : ">"}
                />
                <box flexGrow={1} flexDirection="column">
                    {label ? (
                        <text fg={theme.text.muted} content={label} />
                    ) : null}
                    <text fg={theme.text.base} content={text} />
                    {images.map((name, index) => (
                        <text
                            key={`${name}:${index}`}
                            fg={theme.primary.muted}
                            content={`▧ ${name}`}
                        />
                    ))}
                </box>
            </box>
        </box>
    );
}

export const UserMessage = memo(function UserMessage({
    message,
}: {
    message: TuiMessage;
}) {
    const part = message.parts[0]?.type === "text" ? message.parts[0] : undefined;
    const text = part?.text ?? "";
    const images = part?.images ?? [];

    return (
        <UserMessageBubble
            text={text}
            images={images}
            onActivate={() =>
                useScreenStore.getState().open({
                    kind: "message-actions",
                    messageId: message.id,
                    text,
                })
            }
        />
    );
});
