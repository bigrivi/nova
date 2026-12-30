import { useEffect, useRef, type FC } from "react";

import { useConversationStore } from "@/stores/conversation-store";

const VIEWPORT_SELECTOR = '[data-slot="aui_thread-viewport"]';
const NEAR_TOP_THRESHOLD_PX = 300;

type ScrollAnchor = {
    threadId: string;
    /** scrollHeight - scrollTop at capture time; preserved across a prepend. */
    distanceFromBottom: number;
    prevCount: number;
};

/**
 * Loads older history pages when the viewport nears the top and keeps the
 * visible messages steady across the prepend: the anchor records the
 * distance from the bottom before the fetch, and the count-change effect
 * restores that exact distance once the older messages have rendered.
 * Renders nothing; reads the current thread from the conversation store.
 */
export const ThreadHistoryPagination: FC = () => {
    const currentThreadId = useConversationStore((s) => s.currentThreadId);
    const loadOlderMessages = useConversationStore(
        (s) => s.loadOlderMessages,
    );
    const messageCount = useConversationStore(
        (s) => s.messagesByThreadId[s.currentThreadId]?.length ?? 0,
    );
    const anchorRef = useRef<ScrollAnchor | null>(null);
    const currentThreadIdRef = useRef(currentThreadId);

    useEffect(() => {
        currentThreadIdRef.current = currentThreadId;
    }, [currentThreadId]);

    useEffect(() => {
        const anchor = anchorRef.current;
        if (!anchor) {
            return;
        }
        if (anchor.threadId !== currentThreadId) {
            anchorRef.current = null;
            return;
        }
        if (messageCount <= anchor.prevCount) {
            return;
        }
        // A streaming append can grow the count mid-fetch; only restore
        // once the fetch has settled (loading cleared in the same commit
        // as the prepend), and keep the anchor until then.
        const history =
            useConversationStore.getState().historyByThreadId[currentThreadId];
        if (history?.loading) {
            return;
        }
        anchorRef.current = null;
        const viewport = document.querySelector<HTMLElement>(VIEWPORT_SELECTOR);
        if (!viewport) {
            return;
        }
        const { distanceFromBottom } = anchor;
        requestAnimationFrame(() => {
            viewport.scrollTop = Math.max(
                0,
                viewport.scrollHeight - distanceFromBottom,
            );
        });
    }, [messageCount, currentThreadId]);

    useEffect(() => {
        const viewport = document.querySelector<HTMLElement>(VIEWPORT_SELECTOR);
        if (!viewport) {
            return;
        }
        const onScroll = () => {
            if (viewport.scrollTop >= NEAR_TOP_THRESHOLD_PX) {
                return;
            }
            const threadId = currentThreadIdRef.current;
            const state = useConversationStore.getState();
            const history = state.historyByThreadId[threadId];
            if (!history?.hasMore || history.loading) {
                return;
            }
            const anchor: ScrollAnchor = {
                threadId,
                distanceFromBottom:
                    viewport.scrollHeight - viewport.scrollTop,
                prevCount: state.messagesByThreadId[threadId]?.length ?? 0,
            };
            anchorRef.current = anchor;
            void loadOlderMessages(threadId).then((prepended) => {
                if (!prepended && anchorRef.current === anchor) {
                    anchorRef.current = null;
                }
            });
        };
        viewport.addEventListener("scroll", onScroll, { passive: true });
        return () => {
            viewport.removeEventListener("scroll", onScroll);
        };
    }, [loadOlderMessages]);

    return null;
};
