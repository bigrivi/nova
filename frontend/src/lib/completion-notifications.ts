import type { RunningMap } from "./thread-running";

/** Thread ids whose running flag flipped true -> false between two snapshots. */
export function findCompletedThreadIds(
    previous: RunningMap,
    next: RunningMap,
): string[] {
    return Object.keys(previous).filter(
        (threadId) => previous[threadId] && !next[threadId],
    );
}

/**
 * Whether a finished turn should surface outside the page. A user who is
 * looking at a focused page already sees the turn end, so notify only when
 * the page is hidden or unfocused.
 */
export function shouldNotifyCompletion(input: {
    visible: boolean;
    focused: boolean;
}): boolean {
    return !(input.visible && input.focused);
}

export type CompletionNotifyMode = "notification" | "title-flash";

/** Set once the prompt was shown, so dismissing it does not re-ask every message. */
const ASKED_KEY = "nova:notifications-asked";

/**
 * Ask for notification permission from a user gesture (sending a message).
 * Fire-and-forget and fully guarded: no Notification API, an already-decided
 * permission, a dismissed prompt (remembered across sends), or a rejected
 * prompt all leave the title-flash path in charge.
 */
export function requestCompletionNotificationPermission(): void {
    try {
        if (
            "Notification" in window &&
            Notification.permission === "default" &&
            localStorage.getItem(ASKED_KEY) === null
        ) {
            localStorage.setItem(ASKED_KEY, "1");
            void Notification.requestPermission().catch(() => {});
        }
    } catch {
        // Notification unavailable (insecure context, headless): title flash.
    }
}

/** Granted permission shows a real notification; anything else flashes the title. */
export function completionNotifyMode(
    permission: string | null | undefined,
): CompletionNotifyMode {
    return permission === "granted" ? "notification" : "title-flash";
}
