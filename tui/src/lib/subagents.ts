/** Subagent tasks for the panel: live-poll the list, keep subagents only. */
import { useEffect, useState } from "react";
import { listTasks } from "../api/tasks.ts";
import type { NovaTask } from "../api/types.ts";

/** Long enough to catch a status change, short enough to feel live. */
const REFRESH_MS = 2000;

/** A live subagent row: queued or running. */
export function isSubagentActive(task: NovaTask): boolean {
    return task.status === "queued" || task.status === "running";
}

/** Poll the task list while the panel can show it; errors keep the last list. */
export function useSubagentTasks(
    sessionId: string | null,
    enabled: boolean,
): NovaTask[] {
    const [tasks, setTasks] = useState<NovaTask[]>([]);
    useEffect(() => {
        if (!enabled || !sessionId) return;
        let cancelled = false;
        const load = (): void => {
            void listTasks(sessionId)
                .then((items) => {
                    if (cancelled) return;
                    setTasks(
                        items.filter(
                            (task) =>
                                task.kind === "subagent" &&
                                typeof task.metadata.child_session_id ===
                                    "string" &&
                                (
                                    task.metadata
                                        .child_session_id as string
                                ).length > 0,
                        ),
                    );
                })
                .catch(() => {
                    // A failed poll keeps the last list on screen.
                });
        };
        load();
        const timer = setInterval(load, REFRESH_MS);
        return () => {
            cancelled = true;
            clearInterval(timer);
        };
    }, [sessionId, enabled]);
    return tasks;
}

/** The row title: explicit task title, delegate label, agent, or fallback. */
export function subagentTitle(task: NovaTask): string {
    const tagged = task.metadata.task_title;
    if (typeof tagged === "string" && tagged.trim()) return tagged.trim();
    const label = task.label.replace(/^delegate:\s*/i, "").trim();
    if (label) return label;
    return subagentTarget(task) || "Subagent";
}

/** The agent the subagent runs as, or "". */
export function subagentTarget(task: NovaTask): string {
    const target = task.metadata.target;
    return typeof target === "string" ? target : "";
}
