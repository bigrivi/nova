/** Reasoning part: collapsible header (Thinking…/Thought (Xs)) + content.
 *
 *  Open while the model is still reasoning so the live trace is visible; once
 *  the part completes it folds away, and the header toggles it again. */
import { RGBA } from "@opentui/core";
import { memo } from "react";
import { useTheme } from "../../context/theme.tsx";
import { useExpandStore } from "../../stores/expand-store.ts";
import type { ReasoningPart as ReasoningPartData } from "../../stores/chat-store.ts";

function formatElapsed(ms: number): string {
    if (ms < 1000) return `${ms}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
    const m = Math.floor(ms / 60000);
    const s = Math.floor((ms % 60000) / 1000);
    return `${m}m ${s}s`;
}

export const ReasoningPart = memo(function ReasoningPart({
    part,
    stateKey,
}: {
    part: ReasoningPartData;
    /** Stable per-part key so the open state survives tab switches. */
    stateKey: string;
}) {
    const theme = useTheme();
    // OpenCode renders the expanded "Thought" label as warning at 60% opacity.
    const warning = RGBA.fromHex(theme.feedback.running);
    const thoughtFg = RGBA.fromValues(warning.r, warning.g, warning.b, 0.6);
    const all = useExpandStore((state) => state.all);
    const choice = useExpandStore((state) => state.choices[stateKey]);
    // Live reasoning stays open; a completed one folds unless the user chose
    // otherwise. Ctrl+O expands every detail, reasoning included.
    const open = all ? true : (choice ?? !part.completed);
    const label = part.completed
        ? part.elapsedMs != null
            ? `Thought (${formatElapsed(part.elapsedMs)})`
            : "Thought"
        : "Thinking…";

    function toggle(): void {
        const store = useExpandStore.getState();
        if (store.all) {
            // Closing one block leaves expand-all and collapses just this row.
            store.setAll(false);
            store.setChoice(stateKey, false);
            return;
        }
        store.setChoice(stateKey, !open);
    }

    return (
        <box flexDirection="column" marginTop={1} marginLeft={2}>
            <box flexDirection="row" onMouseUp={toggle}>
                <text fg={thoughtFg}>{`${open ? "▾" : "▸"} ${label}`}</text>
                {open ? null : (
                    <text fg={theme.text.faint} content="  click or ctrl+o to expand" />
                )}
            </box>
            {open ? (
                <box
                    border={["left"]}
                    borderColor={theme.background.raised}
                    paddingLeft={1}
                    marginTop={1}
                >
                    <text fg={theme.text.muted} content={part.text} />
                </box>
            ) : null}
        </box>
    );
});
