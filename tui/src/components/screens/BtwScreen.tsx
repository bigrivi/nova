/** `/btw`: ask about the open conversation; the answer lives only here. */
import { useKeyboard } from "@opentui/react";
import { useEffect, useState } from "react";
import { askBtw } from "../../api/session-actions.ts";
import { useTheme } from "../../context/theme.tsx";
import { truncateEnd } from "../../lib/display-width.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { ScreenLoading } from "./ScreenLoading.tsx";
import { ScreenPanel } from "./ScreenPanel.tsx";
import { ScrollText } from "./ScrollText.tsx";

export function BtwScreen({
    question,
    sessionId,
    ask = askBtw,
}: {
    question: string;
    sessionId?: string | null;
    ask?: (sessionId: string, question: string) => Promise<{ answer: string }>;
}) {
    const theme = useTheme();
    const storeSessionId = useChatStore((state) => state.sessionId);
    const activeSessionId = sessionId !== undefined ? sessionId : storeSessionId;
    const [answer, setAnswer] = useState<string | null>(null);
    const [error, setError] = useState("");

    useEffect(() => {
        if (!activeSessionId) {
            setError("No open session");
            return;
        }
        let cancelled = false;
        void ask(activeSessionId, question)
            .then((result) => {
                if (!cancelled) setAnswer(result.answer);
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(err instanceof Error ? err.message : String(err));
                }
            });
        return () => {
            cancelled = true;
        };
    }, [activeSessionId, question, ask]);

    useKeyboard((key) => {
        if (key.name === "escape" || key.name === "q") {
            useScreenStore.getState().close();
        }
    });

    if (error) {
        return (
            <ScreenPanel width="75%">
                <box flexDirection="column" gap={1}>
                    <text fg={theme.text.base} content={truncateEnd(question, 60)} />
                    <text fg={theme.feedback.error} content={error} />
                    <text fg={theme.text.faint} content="esc back" />
                </box>
            </ScreenPanel>
        );
    }

    if (answer === null) {
        return <ScreenLoading message="Thinking…" />;
    }

    return (
        <ScrollText
            title={truncateEnd(question, 60)}
            lines={answer.split("\n")}
            footer="↑↓ scroll · esc back"
            onClose={() => useScreenStore.getState().close()}
        />
    );
}
