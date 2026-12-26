import { useTerminalDimensions } from "@opentui/react";
import { useTheme } from "../../../context/theme.tsx";
import { plural, RESULT_LIMITS, truncateToWidth } from "../format/text.ts";
import type { ResultView } from "../types.ts";
import { DiffView } from "./DiffView.tsx";

/** How many rows are shown, and how the hint reads, for one view. */
function fold(lines: string[], expanded: boolean, limit: number) {
    const maxVisible = expanded ? RESULT_LIMITS.expandedMax : limit;
    const hidden = Math.max(0, lines.length - maxVisible);
    return {
        hidden,
        hint:
            hidden > 0
                ? `… +${hidden} ${plural(hidden, "line")}`
                : null,
    };
}

export function ResultBlock({
    view,
    expanded,
    tone = "muted",
    onToggle,
}: {
    view: ResultView;
    expanded: boolean;
    /** Source lines are the thing being inspected, so they read brighter. */
    tone?: "muted" | "base";
    /** Toggle this block's fold; without it the hint is plain text. */
    onToggle?: () => void;
}) {
    const theme = useTheme();
    const dimensions = useTerminalDimensions();
    if (view.kind === "none") return null;
    if (view.kind === "diff") {
        return (
            <DiffView
                diff={view.diff}
                synthesized={view.synthesized}
                truncated={view.truncated}
                hiddenLines={view.hiddenLines}
            />
        );
    }

    // Blank output lines would otherwise render as a lone gutter glyph.
    const lines = view.lines.filter((line) => line.trim().length > 0);
    const limit = view.limit ?? RESULT_LIMITS.generic;
    const { hidden, hint } = fold(lines, expanded, limit);
    const visible =
        view.hiddenAt === "top" ? lines.slice(hidden) : lines.slice(0, lines.length - hidden);
    const lineColor = tone === "base" ? theme.text.base : theme.text.muted;
    const columns = dimensions.width > 0 ? dimensions.width : 80;
    const maxLineWidth = Math.max(20, columns - 4);
    // Expanded output is capped too; collapsing would not reveal more, so the
    // label stops offering an expand that cannot help.
    const hintRow = hint ? (
        <box flexDirection="row">
            <text fg={theme.text.muted} content={`  ${hint}  `} />
            {expanded || !onToggle ? null : (
                <box onMouseUp={onToggle}>
                    <text fg={theme.primary.base} content="[expand]" />
                </box>
            )}
        </box>
    ) : null;

    return (
        <box flexDirection="column">
            {view.hiddenAt === "top" ? hintRow : null}
            {visible.map((line, index) => (
                <box key={index} flexDirection="row">
                    <text
                        fg={lineColor}
                        content={index === 0 ? "  └ " : "    "}
                        flexShrink={0}
                    />
                    <text
                        fg={lineColor}
                        content={
                            expanded ? line : truncateToWidth(line, maxLineWidth)
                        }
                        flexGrow={1}
                        minWidth={0}
                        wrapMode="word"
                    />
                </box>
            ))}
            {view.hiddenAt === "bottom" ? hintRow : null}
        </box>
    );
}
