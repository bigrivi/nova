/** Message list: ScrollBox virtual scrolling + role routing */
import type { ScrollBoxRenderable } from "@opentui/core";
import { memo, useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { useTheme } from "../context/theme.tsx";
import { loadOlderMessages } from "../lib/open-session.ts";
import { parseSubagentReport } from "../lib/subagent.ts";
import { useChatStore, type TuiMessage } from "../stores/chat-store.ts";
import { AssistantMessage } from "./AssistantMessage.tsx";
import { Banner } from "./Banner.tsx";
import { CompactionBanner } from "./parts/CompactionBanner.tsx";
import { SubagentNotice } from "./SubagentNotice.tsx";
import { UserMessage } from "./UserMessage.tsx";

/** Stable identity: a fresh object each render would re-apply the options. */
const HIDDEN_SCROLLBAR = { visible: false } as const;

/**
 * One row that is both the breathing room above the composer and the way back
 * down. It keeps its own state so a scroll re-renders this row, not the whole
 * transcript.
 */
function JumpToLatest({
    scrollRef,
    wheelRef,
}: {
    scrollRef: RefObject<ScrollBoxRenderable | null>;
    /** Set by the scrollbox's wheel handler; the only thing allowed to reveal
     *  the hint, so auto-follow during streaming never flashes it. */
    wheelRef: RefObject<boolean>;
}) {
    const theme = useTheme();
    const [atBottom, setAtBottom] = useState(true);

    // The scrollbar is the only thing that reports a position change, and the
    // scrollbox replaces its `onChange` option, so listen to the bar's event.
    useEffect(() => {
        const bar = scrollRef.current?.verticalScrollBar;
        if (!bar) return;
        const track = (): void => {
            const box = scrollRef.current;
            if (!box) return;
            const max = Math.max(0, box.scrollHeight - box.viewport.height);
            // Sticky scrolling parks the viewport exactly at max; one row up
            // is already "away", which is why the slack is zero.
            const next = box.scrollTop >= max;
            if (next) {
                wheelRef.current = false;
                setAtBottom(true);
                return;
            }
            // Streaming grows the content and re-sticks the viewport; a frame
            // caught between those two steps reports "not at bottom" without
            // anyone having scrolled, which used to flash the hint. Only a
            // wheel may reveal it.
            if (!wheelRef.current) return;
            wheelRef.current = false;
            setAtBottom(false);
        };
        bar.on("change", track);
        return () => {
            bar.off("change", track);
        };
    }, [scrollRef, wheelRef]);

    const jump = (): void => {
        const box = scrollRef.current;
        if (!box) return;
        wheelRef.current = false;
        box.scrollTop = box.scrollHeight;
        // Re-arm auto-follow for the next streamed message.
        box.stickyScroll = true;
        setAtBottom(true);
    };

    return (
        <box
            height={1}
            flexDirection="row"
            justifyContent="flex-end"
            paddingX={1}
            flexShrink={0}
        >
            {atBottom ? null : (
                <box onMouseUp={jump}>
                    <text fg={theme.text.muted} content="Jump to latest ↓" />
                </box>
            )}
        </box>
    );
}

/**
 * Memoised because it has no props: every modal (model picker, sessions, diff)
 * lives in a sibling of this list, and without this a screen opening re-renders
 * the whole transcript before the modal can paint -- which reads as the modal
 * being slow to load, not the list being slow to redraw.
 */
/** Rows from the top that count as "at the top" for loading an older page. */
const NEAR_TOP_ROWS = 5;

function isSubagentReportMessage(message: TuiMessage): boolean {
    if (message.variant !== "steer") return false;
    const text =
        message.parts[0]?.type === "text" ? message.parts[0].text : "";
    return parseSubagentReport(text) !== null;
}

export const MessageList = memo(function MessageList() {
    const messages = useChatStore((state) => state.messages);
    const sessionId = useChatStore((state) => state.sessionId);
    const hasMoreHistory = useChatStore((state) => state.hasMoreHistory);
    const loadingOlderHistory = useChatStore(
        (state) => state.loadingOlderHistory,
    );
    const theme = useTheme();
    const scrollRef = useRef<ScrollBoxRenderable>(null);
    const wheelRef = useRef(false);

    const loadOlderWithCorrection = useCallback(async (): Promise<void> => {
        const box = scrollRef.current;
        if (!box || !sessionId || !hasMoreHistory || loadingOlderHistory) {
            return;
        }
        const beforeHeight = box.scrollHeight;
        const beforeTop = box.scrollTop;
        const loaded = await loadOlderMessages(sessionId);
        if (!loaded) return;
        // Layout after the prepend is what moves the old rows down; correct
        // in the frame after that layout so scrollHeight reads current.
        box.afterLayout(() => {
            const current = scrollRef.current;
            if (!current) return;
            const delta = current.scrollHeight - beforeHeight;
            if (delta <= 0) return;
            const max = Math.max(0, current.scrollHeight - current.viewport.height);
            current.scrollTop = Math.min(
                max,
                Math.max(0, beforeTop + delta),
            );
        });
    }, [sessionId, hasMoreHistory, loadingOlderHistory]);

    // Same scrollbar-change source as JumpToLatest: the only position signal
    // the scrollbox emits. Near the top, pull the next older page.
    useEffect(() => {
        const bar = scrollRef.current?.verticalScrollBar;
        if (!bar) return;
        const track = (): void => {
            const box = scrollRef.current;
            if (!box || box.scrollTop > NEAR_TOP_ROWS) return;
            void loadOlderWithCorrection();
        };
        bar.on("change", track);
        return () => {
            bar.off("change", track);
        };
    }, [loadOlderWithCorrection]);

    return (
        <box flexGrow={1} flexDirection="column">
            <scrollbox
                ref={scrollRef}
                flexGrow={1}
                scrollY
                stickyScroll
                stickyStart="bottom"
                viewportCulling
                scrollbarOptions={HIDDEN_SCROLLBAR}
                onMouseScroll={() => {
                    wheelRef.current = true;
                }}
            >
                {hasMoreHistory ? (
                    <box
                        paddingX={1}
                        paddingTop={1}
                        onMouseUp={() => void loadOlderWithCorrection()}
                    >
                        <text
                            fg={theme.text.muted}
                            content={
                                loadingOlderHistory
                                    ? "Loading earlier messages…"
                                    : "Load earlier messages ↑"
                            }
                        />
                    </box>
                ) : null}
                <box paddingX={1} paddingTop={1}>
                    <Banner />
                </box>
                {messages.map((msg) =>
                    msg.role === "user" ? (
                        msg.variant === "subagent" ||
                        isSubagentReportMessage(msg) ? (
                            <SubagentNotice key={msg.id} message={msg} />
                        ) : (
                            <UserMessage key={msg.id} message={msg} />
                        )
                    ) : (
                        <AssistantMessage key={msg.id} message={msg} />
                    ),
                )}
                <CompactionBanner />
            </scrollbox>
            <JumpToLatest scrollRef={scrollRef} wheelRef={wheelRef} />
        </box>
    );
});
