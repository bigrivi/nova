/** Rename the open session and update every tab showing it.
 *
 *  Same shape as the other `*OpenSession` helpers: the return value is the
 *  line the toast shows, and a backend refusal throws to the caller.
 */
import { renameSession } from "../api/session-actions.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";

/** Returns the line to show the user; throws when the backend refuses. */
export async function renameOpenSession(title: string): Promise<string> {
    const trimmed = title.trim();
    if (!trimmed) return "Usage: /rename <name>";

    const { sessionId } = useChatStore.getState();
    if (!sessionId) return "Nothing to rename: no open session";

    await renameSession(sessionId, trimmed);
    useTabStore.getState().setTitle(sessionId, trimmed);
    return `Renamed session to “${trimmed}”`;
}
