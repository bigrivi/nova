/** Tool call block: status glyph + verb-tense label, output lines below. */
import { useTerminalDimensions } from "@opentui/react";
import { memo, useCallback, useMemo } from "react";
import { useTheme } from "../context/theme.tsx";
import { delegateKind } from "../lib/delegate.ts";
import type { ToolCallPart as ToolCallPartData } from "../stores/chat-store.ts";
import { useExpandStore, useExpanded } from "../stores/expand-store.ts";
import { DelegateBlock } from "./tool-block/DelegateBlock.tsx";
import { Spinner } from "./tool-block/Spinner.tsx";
import {
    displayWidth,
    errorResult,
    RESULT_LIMITS,
    sanitizeOutput,
    truncateToWidth,
} from "./tool-block/format/text.ts";
import { ResultBlock } from "./tool-block/parts/ResultBlock.tsx";
import { getRenderer } from "./tool-block/registry.ts";
import { createFallbackRenderer } from "./tool-block/renderers/fallback.ts";
import type { ToolStatus } from "./tool-block/types.ts";

const GLYPH: Record<Exclude<ToolStatus, "running">, string> = {
    blocked: "?",
    done: "✓",
    error: "✗",
};

export const ToolBlock = memo(function ToolBlock({
    part,
}: {
    part: ToolCallPartData;
}) {
    if (delegateKind(part.toolName) !== null) {
        return <DelegateBlock part={part} />;
    }
    return <StandardToolBlock part={part} />;
});

function StandardToolBlock({ part }: { part: ToolCallPartData }) {
    const { toolName, status, args, outputText, error } = part;
    const expanded = useExpanded(part.toolCallId);
    const toggle = useExpandStore((state) => state.toggle);
    const dimensions = useTerminalDimensions();

    const renderer = getRenderer(toolName);
    const theme = useTheme();
    const parsedArgs = renderer.parseArgs(args);
    const activeRenderer = parsedArgs === null ? createFallbackRenderer(toolName) : renderer;
    const ctxArgs = parsedArgs ?? args ?? {};

    const GLYPH_COLOR: Record<ToolStatus, string> = {
        running: theme.feedback.running,
        blocked: theme.primary.base,
        done: theme.feedback.success,
        error: theme.feedback.error,
    };

    const ctx = {
        part,
        args: ctxArgs,
        status,
        // Every renderer, including the error path, sees the same cleaned text.
        outputText: sanitizeOutput(outputText),
        error,
        width: 0,
        expanded,
    };

    const title = useMemo(() => {
        if (status === "blocked" && activeRenderer.blockedTitle) {
            return activeRenderer.blockedTitle(ctxArgs);
        }
        // Arguments have not arrived yet: the call is still being composed, so
        // there is no path or line count to show.
        if (status === "running" && args === null && activeRenderer.preparing) {
            return activeRenderer.preparing;
        }
        const verb =
            status === "running"
                ? activeRenderer.verbs.running
                : status === "blocked"
                  ? "Waiting for approval"
                  : status === "error"
                    ? activeRenderer.verbs.error
                    : activeRenderer.verbs.done;
        const meta = activeRenderer.meta?.(ctx);
        const subject = activeRenderer.subject(ctxArgs);
        const base = [verb, subject].filter(Boolean).join(" ");
        return meta ? `${base} · ${meta}` : base;
    }, [status, activeRenderer, ctxArgs, ctx]);

    const displayTitle = useMemo(() => {
        if (expanded) return title;
        const columns = dimensions.width > 0 ? dimensions.width : 80;
        const maxWidth = Math.max(20, columns - 3) * 2;
        if (displayWidth(title) <= maxWidth) return title;
        return truncateToWidth(title, maxWidth);
    }, [title, expanded, dimensions.width]);

    const resultView = useMemo(() => {
        if (status === "error") return errorResult(ctx);
        return activeRenderer.result?.(ctx) ?? { kind: "none" as const };
    }, [status, activeRenderer, ctx]);

    const onToggle = useCallback(
        () => toggle(part.toolCallId),
        [toggle, part.toolCallId],
    );

    const sourceView = useMemo(() => {
        if (activeRenderer.sourceOnExpandOnly && !expanded) {
            return { kind: "none" as const };
        }
        const lines = activeRenderer.source?.(ctxArgs);
        if (!lines || lines.length === 0) return { kind: "none" as const };
        return {
            kind: "lines" as const,
            lines,
            hiddenAt: "bottom" as const,
            limit: RESULT_LIMITS.codePreview,
        };
    }, [activeRenderer, ctxArgs, expanded]);

    const glyph =
        status === "running" ? null : GLYPH[status as Exclude<ToolStatus, "running">];

    return (
        <box flexDirection="column" marginTop={1}>
            <box
                flexDirection="row"
                gap={1}
                onMouseUp={() => toggle(part.toolCallId)}
            >
                {status === "running" ? (
                    <box flexShrink={0} ><Spinner/></box>
                ) : (
                    <text fg={GLYPH_COLOR[status]} content={`${glyph}`} flexShrink={0} />
                )}
                <text
                    fg={theme.text.base}
                    content={displayTitle}
                    flexShrink={1}
                    minWidth={0}
                    wrapMode={expanded ? "word" : "char"}
                />
            </box>
            <ResultBlock
                view={sourceView}
                expanded={expanded}
                tone="base"
                onToggle={onToggle}
            />
            <ResultBlock view={resultView} expanded={expanded} onToggle={onToggle} />
        </box>
    );
}
