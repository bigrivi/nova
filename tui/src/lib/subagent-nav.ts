/** Drill into a subagent session in the same tab, and climb back out.
 *
 *  No new tab: the parent view is pushed onto the tab's stack and the tab
 *  shows the child session instead. Escape pops the stack to restore the
 *  parent. While a child view is up the composer is replaced by a breadcrumb,
 *  so the child transcript is read-only from this tab.
 */
import type { NovaTask } from "../api/types.ts";
import { chatSlice, sliceForSession, useChatStore } from "../stores/chat-store.ts";
import { useTabStore, type ViewStackEntry } from "../stores/tab-store.ts";
import { useSubagentPanelStore } from "../stores/subagent-panel-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import { errorText } from "./errors.ts";
import { openSession } from "./open-session.ts";
import { subagentTarget } from "./subagents.ts";

function toast(message: string): void {
    useToastStore.getState().show(message);
}

/** Push the current view and show the task's child session. */
export async function openSubagentView(task: NovaTask): Promise<void> {
    const childId = task.metadata.child_session_id;
    if (typeof childId !== "string" || !childId) {
        toast("Subagent session not ready yet");
        return;
    }
    const target = subagentTarget(task);
    const tabs = useTabStore.getState();
    const tab = tabs.tabs.find((item) => item.id === tabs.activeId) ?? null;
    if (!tab || tab.sessionId === null) {
        toast("Subagent session not ready yet");
        return;
    }
    if (childId === tab.sessionId) {
        useSubagentPanelStore.getState().close();
        return;
    }
    const entry: ViewStackEntry = {
        sessionId: tab.sessionId,
        agentKey: chatSlice(tab.id).agentKey,
        title: tab.title,
    };
    useTabStore.getState().pushView(tab.id, entry, childId);
    useSubagentPanelStore.getState().close();
    try {
        await openSession(childId, target || undefined, tab.id);
    } catch (err: unknown) {
        useTabStore.getState().popView(tab.id);
        toast(`Could not open subagent session: ${errorText(err)}`);
    }
}

/** Pop the view stack and restore the parent session. Null when already root. */
export async function exitSubagentView(tabId?: string): Promise<boolean> {
    const id = tabId ?? useTabStore.getState().activeId ?? undefined;
    if (!id) return false;
    const entry = useTabStore.getState().popView(id);
    if (!entry) return false;
    // Mirror the parent slice immediately: openSession may early-return for a
    // live parent turn, and the child transcript must not linger on screen.
    useChatStore.getState().activate(id, null, entry.sessionId);
    try {
        await openSession(
            entry.sessionId,
            entry.agentKey || undefined,
            id,
            entry.title,
        );
    } catch (err: unknown) {
        toast(`Could not restore parent session: ${errorText(err)}`);
    }
    useTabStore.getState().renameTab(id, entry.title);
    return true;
}

let lastHandledAt = 0;

/** Escape order: panel first, then the view stack when the view is idle. */
export function tryHandleViewEscape(): boolean {
    const now = Date.now();
    if (now - lastHandledAt < 500) return true;
    const panel = useSubagentPanelStore.getState();
    if (panel.open) {
        panel.close();
        lastHandledAt = now;
        return true;
    }
    const tabs = useTabStore.getState();
    const tab = tabs.tabs.find((item) => item.id === tabs.activeId) ?? null;
    if (
        tab &&
        tab.viewStack.length > 0 &&
        tab.sessionId !== null &&
        !sliceForSession(tab.sessionId).isStreaming
    ) {
        lastHandledAt = now;
        void exitSubagentView(tab.id);
        return true;
    }
    return false;
}

/** Test hook: forget the escape dedupe timestamp between suites. */
export function resetViewEscapeForTest(): void {
    lastHandledAt = 0;
}
