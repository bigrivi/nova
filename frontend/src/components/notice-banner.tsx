import { useEffect } from "react";

import { useNoticeStore } from "../stores/notice-store";

const NOTICE_TIMEOUT_MS = 6000;

/** Renders the notice store's current line; auto-dismisses after a few seconds. */
export function NoticeBanner() {
    const message = useNoticeStore((state) => state.message);
    const clear = useNoticeStore((state) => state.clear);

    useEffect(() => {
        if (!message) return;
        const timer = window.setTimeout(clear, NOTICE_TIMEOUT_MS);
        return () => window.clearTimeout(timer);
    }, [message, clear]);

    if (!message) return null;
    return (
        <button
            type="button"
            onClick={clear}
            className="fixed bottom-5 left-1/2 z-[90] max-w-[min(90vw,42rem)] -translate-x-1/2 whitespace-pre-line rounded-xl bg-primary px-4 py-2 text-left text-xs text-primary-foreground shadow-md"
        >
            {message}
        </button>
    );
}
