/** Subagent tasks for the panel: read the pushed task store, keep subagents only. */
import { useMemo } from "react";
import type { NovaTask } from "../api/types.ts";
import { useTaskStore } from "../stores/task-store.ts";

const EMPTY: NovaTask[] = [];

/** A live subagent row: queued or running. */
export function isSubagentActive(task: NovaTask): boolean {
    return task.status === "queued" || task.status === "running";
}

/** The session's subagent tasks from the pushed task store, oldest first. */
export function useSubagentTasks(
    sessionId: string | null,
    enabled: boolean,
): NovaTask[] {
    const tasksById = useTaskStore((s) => s.tasksById);
    return useMemo(() => {
        if (!sessionId || !enabled) return EMPTY;
        return Object.values(tasksById)
            .filter(
                (task) =>
                    task.kind === "subagent" &&
                    task.session_id === sessionId &&
                    typeof task.metadata?.child_session_id === "string" &&
                    (task.metadata.child_session_id as string).length > 0,
            )
            .sort((a, b) => a.created_at_ms - b.created_at_ms);
    }, [enabled, sessionId, tasksById]);
}

/** The row title: task title, description, delegate/lane label, agent, or fallback. */
export function subagentTitle(task: NovaTask): string {
    const tagged = task.metadata.task_title;
    if (typeof tagged === "string" && tagged.trim()) return tagged.trim();
    const description = task.metadata.description;
    if (typeof description === "string" && description.trim()) {
        return description.trim();
    }
    const label = task.label.replace(/^(delegate|lane):\s*/i, "").trim();
    if (label) return label;
    return subagentTarget(task) || "Subagent";
}

/** The agent the subagent runs as, or "". */
export function subagentTarget(task: NovaTask): string {
    const target = task.metadata.target;
    return typeof target === "string" ? target : "";
}
