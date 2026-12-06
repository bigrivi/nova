/** Session tabs: stable tab identity, active selection, unread and attention state.
 *
 *  A tab id never changes, including when a draft tab learns its real session id
 *  from the first `data-nova-session` frame. The session id is just a field, so
 *  tab chrome keys on the tab id; chat slices key on the session id instead.
 */
import { create } from "zustand";

export type TabUnread = "activity" | "error";
export type TabAttention = "approval" | "question";

export type ViewStackEntry = {
    sessionId: string;
    agentKey: string;
    title: string;
};

export type SessionTab = {
    id: string;
    sessionId: string | null;
    title: string;
    /** Set when a turn ends while the tab is not being viewed. */
    unread: TabUnread | null;
    /** Set while the tab waits on the user. */
    attention: TabAttention | null;
    /** Parent views pushed when drilling into a subagent session. */
    viewStack: ViewStackEntry[];
};

/** Resume cursors are written on every frame, so they deliberately live
 *  outside the reactive tab objects: a streaming tab must not re-render the
 *  whole strip hundreds of times per turn. Keys are session ids. */
const sequences = new Map<string, number>();

export function sessionSequence(id: string): number {
    return sequences.get(id) ?? 0;
}

export function setSessionSequence(id: string, sequence: number): void {
    // Frames from a session whose tab closed mid-turn still arrive; do not
    // recreate a cursor for a session the strip no longer has.
    if (
        !id ||
        !useTabStore.getState().tabs.some((tab) => tab.sessionId === id)
    ) {
        return;
    }
    sequences.set(id, sequence);
}

export const NEW_TAB_TITLE = "New session";

const CLOSED_TAB_LIMIT = 25;

type ClosedTab = { tab: SessionTab; index: number };

type TabState = {
    tabs: SessionTab[];
    activeId: string | null;
    closed: ClosedTab[];
    /** Whether the terminal window owns focus; a blurred tab does not count as viewed. */
    focused: boolean;
    /** False means single-session mode: the strip is hidden and switching replaces the view. */
    enabled: boolean;

    create: (options?: {
        sessionId?: string | null;
        title?: string;
    }) => SessionTab;
    select: (id: string) => void;
    close: (id?: string) => string | null;
    reopen: () => SessionTab | null;
    adopt: (id: string, sessionId: string) => void;
    setTitle: (sessionId: string, title: string) => void;
    renameTab: (id: string, title: string) => void;
    hydrate: (tabs: { sessionId: string; title?: string; viewStack?: ViewStackEntry[] }[]) => void;
    removeTabs: (ids: string[]) => void;
    markTurnEnded: (id: string, ok: boolean) => void;
    clearUnread: (id: string) => void;
    setAttention: (id: string, attention: TabAttention | null) => void;
    setFocused: (focused: boolean) => void;
    setEnabled: (enabled: boolean) => void;
    pushView: (id: string, entry: ViewStackEntry, nextSessionId: string) => void;
    popView: (id: string) => ViewStackEntry | null;
    cycle: (offset: 1 | -1) => void;
    reset: () => void;
};

function makeTabId(): string {
    return `tab_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

/** Clean a persisted stack: drop empties/dupes, fill missing fields. */
function sanitizeViewStack(
    stack: ViewStackEntry[] | undefined,
    currentSessionId: string,
): ViewStackEntry[] {
    if (!Array.isArray(stack)) return [];
    const out: ViewStackEntry[] = [];
    for (const item of stack) {
        if (item === null || typeof item !== "object") continue;
        const record = item as Partial<ViewStackEntry>;
        const sessionId =
            typeof record.sessionId === "string"
                ? record.sessionId.trim()
                : "";
        if (!sessionId || sessionId === currentSessionId) continue;
        if (out.some((e) => e.sessionId === sessionId)) continue;
        out.push({
            sessionId,
            agentKey: typeof record.agentKey === "string" ? record.agentKey : "",
            title:
                typeof record.title === "string" && record.title.trim()
                    ? record.title.trim()
                    : "Session",
        });
    }
    return out;
}

export const useTabStore = create<TabState>((set, get) => ({
    tabs: [],
    activeId: null,
    closed: [],
    focused: true,
    enabled: true,

    create: (options = {}) => {
        const tab: SessionTab = {
            id: makeTabId(),
            sessionId: options.sessionId ?? null,
            title: options.title ?? NEW_TAB_TITLE,
            unread: null,
            attention: null,
            viewStack: [],
        };
        set((state) => ({ tabs: [...state.tabs, tab] }));
        return tab;
    },

    select: (id) =>
        set((state) => {
            if (!state.tabs.some((tab) => tab.id === id)) {
                return state;
            }
            return {
                activeId: id,
                tabs: state.tabs.map((tab) =>
                    tab.id === id ? { ...tab, unread: null } : tab,
                ),
            };
        }),

    close: (id) => {
        const state = get();
        const target = id ?? state.activeId;
        if (!target) return null;
        const index = state.tabs.findIndex((tab) => tab.id === target);
        if (index === -1) return null;
        const closedTab = state.tabs[index]!;
        const remaining = state.tabs.filter((tab) => tab.id !== target);
        if (closedTab.sessionId) {
            sequences.delete(closedTab.sessionId);
        }
        for (const entry of closedTab.viewStack) {
            sequences.delete(entry.sessionId);
        }
        const nextId =
            state.activeId === target
                ? (remaining[index]?.id ?? remaining[index - 1]?.id ?? null)
                : state.activeId;
        set({
            tabs: remaining,
            activeId: nextId,
            closed: [
                ...state.closed.filter((entry) => entry.tab.id !== target),
                { tab: closedTab, index },
            ].slice(-CLOSED_TAB_LIMIT),
        });
        return nextId;
    },

    reopen: () => {
        const state = get();
        const entry = state.closed.at(-1);
        if (!entry) return null;
        const tab: SessionTab = { ...entry.tab, unread: null };
        set({
            tabs: [
                ...state.tabs.slice(0, entry.index),
                tab,
                ...state.tabs.slice(entry.index),
            ],
            closed: state.closed.slice(0, -1),
            activeId: tab.id,
        });
        return tab;
    },

    adopt: (id, sessionId) =>
        set((state) => ({
            tabs: state.tabs.map((tab) =>
                tab.id === id ? { ...tab, sessionId } : tab,
            ),
        })),

    setTitle: (sessionId, title) =>
        set((state) => ({
            tabs: state.tabs.map((tab) => {
                const stackHit = tab.viewStack.some(
                    (entry) =>
                        entry.sessionId === sessionId && entry.title !== title,
                );
                if (tab.sessionId === sessionId && tab.title !== title) {
                    return { ...tab, title };
                }
                if (stackHit) {
                    return {
                        ...tab,
                        viewStack: tab.viewStack.map((entry) =>
                            entry.sessionId === sessionId
                                ? { ...entry, title }
                                : entry,
                        ),
                    };
                }
                return tab;
            }),
        })),

    renameTab: (id, title) =>
        set((state) => ({
            tabs: state.tabs.map((tab) =>
                tab.id === id && tab.title !== title ? { ...tab, title } : tab,
            ),
        })),

    hydrate: (restored) =>
        set((state) => {
            // Only fill an empty store: a tab created before the restore landed
            // must not be clobbered.
            if (state.tabs.length > 0) {
                return state;
            }
            const seen = new Set<string>();
            const tabs: SessionTab[] = [];
            for (const entry of restored) {
                const sessionId = entry.sessionId?.trim();
                if (!sessionId || seen.has(sessionId)) {
                    continue;
                }
                seen.add(sessionId);
                tabs.push({
                    id: makeTabId(),
                    sessionId,
                    title: entry.title?.trim() || "Session",
                    unread: null,
                    attention: null,
                    viewStack: sanitizeViewStack(entry.viewStack, sessionId),
                });
            }
            return { tabs, activeId: null };
        }),

    pushView: (id, entry, nextSessionId) =>
        set((state) => ({
            tabs: state.tabs.map((tab) =>
                tab.id === id
                    ? {
                          ...tab,
                          viewStack: [...tab.viewStack, entry],
                          sessionId: nextSessionId,
                      }
                    : tab,
            ),
        })),

    popView: (id) => {
        const tab = get().tabs.find((item) => item.id === id);
        if (!tab || tab.viewStack.length === 0) return null;
        const entry = tab.viewStack[tab.viewStack.length - 1]!;
        set((state) => ({
            tabs: state.tabs.map((item) =>
                item.id === id
                    ? {
                          ...item,
                          viewStack: item.viewStack.slice(0, -1),
                          sessionId: entry.sessionId,
                      }
                    : item,
            ),
        }));
        return entry;
    },

    removeTabs: (ids) =>
        set((state) => {
            const drop = new Set(ids);
            const tabs = state.tabs.filter((tab) => !drop.has(tab.id));
            if (tabs.length === state.tabs.length) {
                return state;
            }
            const droppedSessions = new Set(
                state.tabs
                    .filter((tab) => drop.has(tab.id))
                    .flatMap((tab) => [
                        tab.sessionId,
                        ...tab.viewStack.map((entry) => entry.sessionId),
                    ])
                    .filter((id): id is string => id != null),
            );
            for (const sessionId of droppedSessions) {
                sequences.delete(sessionId);
            }
            return {
                tabs,
                activeId: tabs.some((tab) => tab.id === state.activeId)
                    ? state.activeId
                    : null,
            };
        }),

    markTurnEnded: (id, ok) =>
        set((state) => {
            const tab = state.tabs.find((item) => item.id === id);
            if (!tab) return state;
            if (state.activeId === id && state.focused) return state;
            return {
                tabs: state.tabs.map((item) =>
                    item.id === id
                        ? { ...item, unread: ok ? "activity" : "error" }
                        : item,
                ),
            };
        }),

    clearUnread: (id) =>
        set((state) => ({
            tabs: state.tabs.map((tab) =>
                tab.id === id && tab.unread !== null
                    ? { ...tab, unread: null }
                    : tab,
            ),
        })),

    setAttention: (id, attention) =>
        set((state) => ({
            tabs: state.tabs.map((tab) =>
                tab.id === id && tab.attention !== attention
                    ? { ...tab, attention }
                    : tab,
            ),
        })),

    setFocused: (focused) =>
        set((state) => ({
            focused,
            tabs: focused
                ? state.tabs.map((tab) =>
                      tab.id === state.activeId && tab.unread !== null
                          ? { ...tab, unread: null }
                          : tab,
                  )
                : state.tabs,
        })),

    setEnabled: (enabled) => set({ enabled }),

    cycle: (offset) => {
        const state = get();
        if (state.tabs.length === 0) return;
        const index = state.tabs.findIndex((tab) => tab.id === state.activeId);
        const start = index === -1 ? (offset === 1 ? -1 : 0) : index;
        const next =
            state.tabs[
                (start + offset + state.tabs.length * 2) % state.tabs.length
            ];
        if (next) {
            get().select(next.id);
        }
    },

    reset: () => {
        sequences.clear();
        set({
            tabs: [],
            activeId: null,
            closed: [],
            focused: true,
            enabled: true,
        });
    },
}));

export function activeTab(): SessionTab | null {
    const state = useTabStore.getState();
    return state.tabs.find((tab) => tab.id === state.activeId) ?? null;
}

export function tabForSession(sessionId: string): SessionTab | null {
    return (
        useTabStore
            .getState()
            .tabs.find((tab) => tab.sessionId === sessionId) ?? null
    );
}
