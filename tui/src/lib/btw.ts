/** `/btw`: a side question about the open conversation, answered off-history. */
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore, type Screen } from "../stores/screen-store.ts";

export type BtwDeps = {
    sessionId?: string | null;
    openScreen?: (screen: Screen) => void;
};

/**
 * Open the btw screen for *args*, or return the toast line explaining why not.
 * An empty answer means the screen opened.
 */
export function btwOpenSession(
    args: string | undefined,
    deps: BtwDeps = {},
): string {
    const question = (args ?? "").trim();
    if (!question) return "Usage: /btw <question>";
    const sessionId =
        deps.sessionId !== undefined
            ? deps.sessionId
            : useChatStore.getState().sessionId;
    if (!sessionId) return "No open session to ask about";
    const open = deps.openScreen ?? useScreenStore.getState().open;
    open({ kind: "btw", question });
    return "";
}
