import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import {
    completionNotifyMode,
    findCompletedThreadIds,
    shouldNotifyCompletion,
} from "../../lib/completion-notifications";
import { useConversationStore } from "../../stores/conversation-store";

const FLASH_TITLE = "\u25CF Nova";
const FLASH_INTERVAL_MS = 1000;

/**
 * Surface finished turns outside the page. `runningByThread` is the single
 * convergence point for local streams and remote/headless ends (both clear
 * the thread's running flag), so a true -> false transition there means a
 * turn just ended. Nothing fires while the user watches a focused page; a
 * granted Notification permission shows a real notification, otherwise the
 * tab title flashes until the page is focused again.
 *
 * Tradeoff: clicking a notification focuses the window and sets the current
 * thread id only — it does not run the full selectThread load path, so a
 * thread whose history was never loaded stays empty until reopened.
 */
export function useCompletionNotifications(): void {
    const { t } = useTranslation();
    const tRef = useRef(t);

    // Runs before the subscription effect below (declaration order).
    useEffect(() => {
        tRef.current = t;
    });

    useEffect(() => {
        let flash: { interval: number; originalTitle: string } | null = null;

        const stopFlash = () => {
            if (!flash) return;
            window.clearInterval(flash.interval);
            document.title = flash.originalTitle;
            flash = null;
        };

        const startFlash = () => {
            if (flash) return;
            const originalTitle = document.title;
            let showingFlash = true;
            document.title = FLASH_TITLE;
            const interval = window.setInterval(() => {
                showingFlash = !showingFlash;
                document.title = showingFlash ? FLASH_TITLE : originalTitle;
            }, FLASH_INTERVAL_MS);
            flash = { interval, originalTitle };
        };

        const stopWhenWatched = () => {
            if (document.visibilityState === "visible") {
                stopFlash();
            }
        };
        const stopOnFocus = () => stopFlash();

        document.addEventListener("visibilitychange", stopWhenWatched);
        window.addEventListener("focus", stopOnFocus);

        const unsubscribe = useConversationStore.subscribe((state, prev) => {
            const completed = findCompletedThreadIds(
                prev.runningByThread,
                state.runningByThread,
            );
            for (const threadId of completed) {
                if (
                    !shouldNotifyCompletion({
                        visible: document.visibilityState === "visible",
                        focused: document.hasFocus(),
                    })
                ) {
                    continue;
                }
                const title =
                    state.threads.find((thread) => thread.id === threadId)
                        ?.title || "Nova";
                const permission =
                    "Notification" in window
                        ? Notification.permission
                        : undefined;
                if (completionNotifyMode(permission) === "notification") {
                    try {
                        const notification = new Notification(title, {
                            body: tRef.current("notification.turnDone"),
                        });
                        notification.onclick = () => {
                            window.focus();
                            useConversationStore
                                .getState()
                                .setCurrentThreadId(threadId);
                            notification.close();
                        };
                        continue;
                    } catch {
                        // Construction can throw in odd contexts; fall
                        // through to the title flash below.
                    }
                }
                startFlash();
            }
        });

        return () => {
            unsubscribe();
            document.removeEventListener("visibilitychange", stopWhenWatched);
            window.removeEventListener("focus", stopOnFocus);
            stopFlash();
        };
    }, []);
}
