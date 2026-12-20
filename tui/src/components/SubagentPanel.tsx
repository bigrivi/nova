/** Subagents panel: the session's child agents, Enter opens one in this tab. */
import { useEffect } from "react";
import { useTheme } from "../context/theme.tsx";
import type { NovaTask } from "../api/types.ts";
import {
    isSubagentActive,
    subagentTarget,
    subagentTitle,
    useSubagentTasks,
} from "../lib/subagents.ts";
import { openSubagentView } from "../lib/subagent-nav.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useSubagentPanelStore } from "../stores/subagent-panel-store.ts";

/** Rows on screen at once; the window follows the selection. */
const MAX_ROWS = 5;

function statusText(task: NovaTask): string {
    switch (task.status) {
        case "running":
            return "Running";
        case "queued":
            return "Queued";
        case "succeeded":
            return "Done";
        case "failed":
            return "Error";
        case "cancelled":
            return "Cancelled";
        default:
            return task.status;
    }
}

export function SubagentPanel() {
    const theme = useTheme();
    const open = useSubagentPanelStore((s) => s.open);
    const selected = useSubagentPanelStore((s) => s.selected);
    const activeOnly = useSubagentPanelStore((s) => s.activeOnly);
    const entries = useSubagentPanelStore((s) => s.entries);
    const sessionId = useChatStore((s) => s.sessionId);
    const tasks = useSubagentTasks(sessionId, open);

    // A new view means a new session list: the open panel follows the view.
    useEffect(() => {
        useSubagentPanelStore.getState().close();
    }, [sessionId]);

    useEffect(() => {
        useSubagentPanelStore.getState().setEntries(
            activeOnly ? tasks.filter(isSubagentActive) : tasks,
        );
    }, [tasks, activeOnly]);

    useEffect(() => {
        if (entries.length === 0) return;
        const clamped = Math.min(selected, entries.length - 1);
        if (clamped !== selected) {
            useSubagentPanelStore.getState().setSelected(clamped);
        }
    }, [entries.length, selected]);

    if (!open || !sessionId) return null;

    const start = Math.max(
        0,
        Math.min(selected - Math.floor(MAX_ROWS / 2), entries.length - MAX_ROWS),
    );
    const rows = entries.slice(start, start + MAX_ROWS);

    return (
        <box
            flexShrink={0}
            flexDirection="column"
            marginBottom={1}
            paddingLeft={2}
            paddingRight={2}
            paddingTop={1}
            paddingBottom={1}
            border={["left"]}
            borderColor={theme.border.base}
            backgroundColor={theme.background.raised}
        >
            <box flexDirection="row" justifyContent="space-between">
                <text fg={theme.text.base} content="Subagents" />
                <text
                    fg={theme.text.muted}
                    content={
                        activeOnly ? "Active only · ctrl+a all" : "All · ctrl+a active"
                    }
                />
            </box>
            {entries.length === 0 ? (
                <text
                    fg={theme.text.muted}
                    content={
                        activeOnly && tasks.length > 0
                            ? "No active subagents"
                            : "No subagents"
                    }
                />
            ) : (
                rows.map((task, rowIndex) => {
                    const index = start + rowIndex;
                    const isCursor = index === selected;
                    const target = subagentTarget(task) || "Subagent";
                    const rowFg = isCursor
                        ? theme.primary.foreground
                        : theme.text.base;
                    // The status keeps its tone off-cursor; on the accent band
                    // everything reads in the paired foreground.
                    const statusFg = isCursor
                        ? theme.primary.foreground
                        : task.status === "running"
                          ? theme.feedback.running
                          : task.status === "failed"
                            ? theme.feedback.error
                            : theme.text.muted;
                    return (
                        <box
                            key={task.task_id}
                            flexDirection="row"
                            paddingX={1}
                            backgroundColor={
                                isCursor ? theme.primary.base : undefined
                            }
                            onMouseMove={() =>
                                useSubagentPanelStore.getState().setSelected(index)
                            }
                            onMouseUp={() => {
                                useSubagentPanelStore
                                    .getState()
                                    .setSelected(index);
                                void openSubagentView(task);
                            }}
                        >
                            <text
                                flexGrow={1}
                                wrapMode="none"
                                truncate
                                fg={rowFg}
                                content={`↳ ${target}: ${subagentTitle(task)}`}
                            />
                            <text fg={statusFg} content={statusText(task)} />
                        </box>
                    );
                })
            )}
            <text
                fg={theme.text.muted}
                content="↑↓ select · enter open · ctrl+a filter · esc close"
            />
        </box>
    );
}
