/** Background tasks pushed over /api/events (snapshot + task frames).
 *
 *  One store for every consumer: subagent rows in the transcript, the
 *  subagents panel, and the status bar. Replacing from the connect snapshot
 *  keeps the server's truth; ``task`` frames upsert one task at a time.
 */
import { create } from "zustand";
import type { NovaTask } from "../api/types.ts";

type TaskStore = {
    tasksById: Record<string, NovaTask>;
    replaceTasks: (tasks: NovaTask[]) => void;
    upsertTask: (task: NovaTask) => void;
};

export const useTaskStore = create<TaskStore>((set) => ({
    tasksById: {},
    replaceTasks: (tasks) => {
        const tasksById: Record<string, NovaTask> = {};
        for (const task of tasks) {
            tasksById[task.task_id] = task;
        }
        set({ tasksById });
    },
    upsertTask: (task) =>
        set((state) => ({
            tasksById: { ...state.tasksById, [task.task_id]: task },
        })),
}));
