/** Sessions screen: browse/load/delete persisted sessions, forks nested under their origin */
import { useState } from "react";
import { listPendingSessions, listSessions } from "../../api/nova-api.ts";
import { deleteSession } from "../../api/session-actions.ts";
import type {
    NovaPendingSummary,
    NovaSessionSummary,
} from "../../api/types.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { useTabStore } from "../../stores/tab-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { errorText } from "../../lib/errors.ts";
import { openSession } from "../../lib/open-session.ts";
import { closeTab } from "../../lib/tab-actions.ts";
import { WORKSPACE_DIR } from "../../workspace.ts";
import { ScreenLoading } from "./ScreenLoading.tsx";
import { SearchableList } from "./SearchableList.tsx";
import { useListScreen } from "./use-list-screen.ts";

export type SessionPending = "approval" | "question" | null;

export type SessionListEntry = NovaSessionSummary & {
    pending?: SessionPending;
};

export type SessionRow = {
    id: string;
    title: string;
    updatedAt: number;
    /** Date header this row sits under, shared by an origin and its forks. */
    group?: string;
    /** True for a fork, so the label can carry the branch marker. */
    isFork: boolean;
    /** A prompt this session is still waiting on. */
    pending: SessionPending;
};

/** Date header for a row: today reads as such, older days as a date string. */
function dateGroup(updatedAt: number): string {
    const day = new Date(updatedAt);
    if (day.toDateString() === new Date().toDateString()) {
        return "Today";
    }
    return day.toDateString();
}

/**
 * Order sessions for the grouped list: an origin followed by its forks,
 * newest origin first, under a per-day header.
 *
 * The list component only draws a header when the group label *changes*, so
 * the array has to be contiguous per day: a fork carries its origin's date
 * label and stays nested right after it. A fork whose origin is not in the
 * current folder (the list is filtered by workspace) still gets a row under
 * its own date: hiding a conversation is worse than an unlabelled one.
 *
 * Pending approvals or questions no longer sort first — the day order wins,
 * like OpenCode's session list — and stay visible as `!`/`?` row marks.
 */
export function arrangeSessions(sessions: SessionListEntry[]): SessionRow[] {
    const byId = new Map(sessions.map((session) => [session.id, session]));
    const forksByOrigin = new Map<string, SessionListEntry[]>();
    for (const session of sessions) {
        const origin = session.forked_from;
        if (!origin || !byId.has(origin)) continue;
        const existing = forksByOrigin.get(origin) ?? [];
        existing.push(session);
        forksByOrigin.set(origin, existing);
    }

    const groups = sessions
        .filter(
            (session) =>
                !(session.forked_from && byId.has(session.forked_from)),
        )
        .map((origin) => ({
            origin,
            forks: forksByOrigin.get(origin.id) ?? [],
        }));
    // Stable: equal timestamps keep the server's order.
    groups.sort((a, b) => b.origin.updated_at - a.origin.updated_at);

    const rows: SessionRow[] = [];
    for (const { origin, forks } of groups) {
        const group = dateGroup(origin.updated_at);
        rows.push({
            id: origin.id,
            title: origin.title ?? "(untitled)",
            updatedAt: origin.updated_at,
            group,
            isFork: false,
            pending: origin.pending ?? null,
        });
        for (const fork of forks) {
            rows.push({
                id: fork.id,
                title: fork.title ?? "(untitled)",
                updatedAt: fork.updated_at,
                group,
                isFork: true,
                pending: fork.pending ?? null,
            });
        }
    }
    return rows;
}

export function pendingMark(pending: SessionPending): string {
    if (pending === "approval") return "! ";
    if (pending === "question") return "? ";
    return "";
}

export function SessionsScreen() {
    const workspaceDir = WORKSPACE_DIR;
    const currentSessionId = useChatStore((state) => state.sessionId);
    const folder = workspaceDir.split("/").filter(Boolean).at(-1) ?? workspaceDir;
    // Two presses: the first only lights the row red, the second deletes.
    const [confirmId, setConfirmId] = useState<string | null>(null);
    const {
        items: sessions,
        ready,
        error,
        defaultValue,
        removeWhere,
    } = useListScreen(
        async () => {
            const [list, pending] = await Promise.all([
                listSessions({ workspaceDir }),
                listPendingSessions().catch(
                    (): NovaPendingSummary => ({}),
                ),
            ]);
            return list.map((session) => {
                const state = pending[session.id];
                return {
                    ...session,
                    pending: state?.ask
                        ? ("question" as const)
                        : state?.approvals
                          ? ("approval" as const)
                          : null,
                };
            });
        },
        (items) => items.find((s) => s.id === currentSessionId)?.id,
    );

    async function performDelete(id: string): Promise<void> {
        try {
            await deleteSession(id);
        } catch (err) {
            // Keep the confirm lit so a second press retries; moving away
            // clears it via onSelectionChange.
            useToastStore
                .getState()
                .show(`Delete failed: ${errorText(err)}`, 4000);
            return;
        }
        removeWhere((session) => session.id === id);
        for (const tab of useTabStore.getState().tabs) {
            if (
                tab.sessionId === id ||
                tab.viewStack.some((entry) => entry.sessionId === id)
            ) {
                closeTab(tab.id);
            }
        }
        setConfirmId(null);
        useToastStore.getState().show("Session deleted");
    }

    async function handleSelect(value: string): Promise<void> {
        useScreenStore.getState().close();
        const selected = sessions.find((session) => session.id === value);
        const agentKey = selected?.agent_key;
        try {
            await openSession(
                value,
                agentKey,
                undefined,
                selected?.title ?? undefined,
            );
        } catch (err) {
            useChatStore
                .getState()
                .failStream(err instanceof Error ? err.message : String(err));
        }
    }

    if (!ready) {
        return <ScreenLoading message={error || "Loading sessions..."} />;
    }

    return (
        <SearchableList
            title={`Sessions · ${folder}`}
            items={arrangeSessions(sessions).map((row) => ({
                label: `${pendingMark(row.pending)}${row.isFork ? "└ " : ""}${row.title}`,
                value: row.id,
                group: row.group,
            }))}
            onSelect={(value) => void handleSelect(value)}
            onClose={() => useScreenStore.getState().close()}
            defaultValue={defaultValue}
            emptyText={error || "no sessions in this folder yet"}
            confirmValue={confirmId}
            footerHints="ctrl+d delete"
            onSelectionChange={(value) =>
                setConfirmId((prev) =>
                    prev && prev !== value ? null : prev,
                )
            }
            onKeyAction={(key, selectedValue) => {
                if (!key.ctrl || key.name !== "d" || !selectedValue) {
                    return false;
                }
                if (confirmId === selectedValue) {
                    void performDelete(selectedValue);
                } else {
                    setConfirmId(selectedValue);
                }
                return true;
            }}
        />
    );
}
