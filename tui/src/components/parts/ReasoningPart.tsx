/** Reasoning part: collapsible header (Thinking…/Thought (Xs)) + content.
 *
 *  Open while the model is still reasoning so the live trace is visible; once
 *  the part completes it folds away, and the header toggles it again. */
import { RGBA } from "@opentui/core";
import { useState } from "react";
import { useTheme } from "../../context/theme.tsx";
import type { ReasoningPart as ReasoningPartData } from "../../stores/chat-store.ts";

function formatElapsed(ms: number): string {
    if (ms < 1000) return `${ms}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
    const m = Math.floor(ms / 60000);
    const s = Math.floor((ms % 60000) / 1000);
    return `${m}m ${s}s`;
}

export function ReasoningPart({ part }: { part: ReasoningPartData }) {
    const theme = useTheme();
    // OpenCode renders the expanded "Thought" label as warning at 60% opacity.
    const warning = RGBA.fromHex(theme.feedback.running);
    const thoughtFg = RGBA.fromValues(warning.r, warning.g, warning.b, 0.6);
    const [override, setOverride] = useState<boolean | null>(null);
    const open = override ?? !part.completed;
    const label = part.completed
        ? part.elapsedMs != null
            ? `Thought (${formatElapsed(part.elapsedMs)})`
            : "Thought"
        : "Thinking…";
    return (
        <box flexDirection="column" marginTop={1} marginLeft={2}>
            <box flexDirection="row" onMouseUp={() => setOverride(!open)}>
                <text fg={thoughtFg}>{`${open ? "▾" : "▸"} ${label}`}</text>
                {open ? null : (
                    <text fg={theme.text.faint} content="  click to expand" />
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
}
