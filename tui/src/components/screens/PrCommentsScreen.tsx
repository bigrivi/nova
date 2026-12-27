/** `/pr-comments`: review and discussion comments on the branch's PR. Read-only. */
import { useEffect, useState } from "react";
import { fetchPrComments } from "../../api/git.ts";
import type { NovaPrCommentsResult } from "../../api/types.ts";
import {
    formatPrComments,
    formatPrTitle,
} from "../../lib/pr-comments.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { ScreenLoading } from "./ScreenLoading.tsx";
import { ScrollText } from "./ScrollText.tsx";

export function PrCommentsScreen() {
    const sessionId = useChatStore((state) => state.sessionId);
    const [result, setResult] = useState<NovaPrCommentsResult | null>(null);
    const [error, setError] = useState("");

    useEffect(() => {
        if (!sessionId) {
            setError("No open session");
            return;
        }
        let cancelled = false;
        void fetchPrComments(sessionId)
            .then((next) => {
                if (!cancelled) setResult(next);
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(err instanceof Error ? err.message : String(err));
                }
            });
        return () => {
            cancelled = true;
        };
    }, [sessionId]);

    if (result === null) {
        return <ScreenLoading message={error || "Loading PR comments..."} />;
    }

    const subtitle = [
        result.state,
        result.truncated ? "truncated" : "",
        result.review_comments_error
            ? `review comments unavailable: ${result.review_comments_error}`
            : "",
    ]
        .filter(Boolean)
        .join(" · ");

    return (
        <ScrollText
            title={formatPrTitle(result)}
            subtitle={subtitle || undefined}
            lines={formatPrComments(result)}
            footer="↑↓ scroll · esc back"
            onClose={() => useScreenStore.getState().close()}
        />
    );
}
