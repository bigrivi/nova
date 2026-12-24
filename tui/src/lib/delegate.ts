/** Pure helpers for rendering delegate tool calls as subagent rows. */
import type { NovaTask } from "../api/types.ts";
import type { ToolCallPart } from "../stores/chat-store.ts";

export type DelegateKind = "lanes" | "single";

export type DelegateRowStatus = "running" | "done" | "error";

export type DelegateRow = {
    target: string;
    label: string;
    status: DelegateRowStatus;
    task?: NovaTask;
};

const ERROR_TASK_STATUSES = new Set([
    "failed",
    "timed_out",
    "cancelled",
    "interrupted",
]);

/** Which delegate form a tool name is, including plugin-prefixed names. */
export function delegateKind(toolName: string): DelegateKind | null {
    if (toolName === "delegate_lanes" || toolName.endsWith("__delegate_lanes")) {
        return "lanes";
    }
    if (
        toolName === "delegate_to_agent" ||
        toolName.endsWith("__delegate_to_agent")
    ) {
        return "single";
    }
    return null;
}

/** Task ids from a lanes dispatch line: `dispatched <n> lanes: <id>, ...`. */
export function parseDelegateLanes(outputText: string): string[] {
    const match = /dispatched\s+\d+\s+lanes?\s*:\s*([^\n\r]*)/i.exec(
        outputText,
    );
    if (!match) return [];
    return (match[1] ?? "")
        .split(",")
        .map((id) => id.trim())
        .filter((id) => id.length > 0);
}

/** Task ids announced by a delegate tool output (lanes or single). */
export function parseDelegateTaskIds(outputText: string): string[] {
    const lanes = parseDelegateLanes(outputText);
    if (lanes.length > 0) return lanes;
    const match = /\(task\s+([^)\s]+)\)/.exec(outputText);
    return match ? [match[1] ?? ""] : [];
}

function collapse(value: string): string {
    return value.trim().replace(/\s+/g, " ");
}

function stringField(
    record: Record<string, unknown>,
    key: string,
): string {
    const value = record[key];
    return typeof value === "string" ? collapse(value) : "";
}

function truncateTitle(text: string, maxLength = 60): string {
    if (text.length <= maxLength) return text;
    return `${text.slice(0, maxLength - 1)}…`;
}

function taskTitle(task: NovaTask | undefined): string {
    const tagged = task?.metadata.task_title;
    return typeof tagged === "string" ? collapse(tagged) : "";
}

function titlecase(target: string): string {
    if (!target) return "General";
    return target.charAt(0).toUpperCase() + target.slice(1);
}

function formatLabel(
    target: string,
    title: string,
    continuation: boolean,
): string {
    if (continuation) {
        return title ? `Continue subagent — ${title}` : "Continue subagent";
    }
    const base = `${titlecase(target)} Subagent`;
    return title ? `${base} — ${title}` : base;
}

function rowStatus(
    part: ToolCallPart,
    task: NovaTask | undefined,
    hasTaskId: boolean,
): DelegateRowStatus {
    if (task) {
        if (task.status === "succeeded") return "done";
        if (ERROR_TASK_STATUSES.has(task.status)) return "error";
        return "running";
    }
    if (part.status === "error") return "error";
    if (part.status === "done") return hasTaskId ? "running" : "done";
    return "running";
}

function buildRow(
    part: ToolCallPart,
    tasksById: Record<string, NovaTask>,
    target: string,
    description: string,
    taskText: string,
    taskId: string | undefined,
    continuation: boolean,
): DelegateRow {
    const task = taskId ? tasksById[taskId] : undefined;
    const title =
        description || taskTitle(task) || truncateTitle(taskText);
    return {
        target,
        label: formatLabel(target, title, continuation),
        status: rowStatus(part, task, taskId !== undefined),
        ...(task ? { task } : {}),
    };
}

/** Rows (or the streaming placeholder) for one delegate tool call. */
export function delegateRows(
    part: ToolCallPart,
    tasksById: Record<string, NovaTask>,
): { delegating: boolean; rows: DelegateRow[] } {
    const kind = delegateKind(part.toolName);
    if (kind === null) return { delegating: false, rows: [] };

    if (part.args === null) {
        if (part.status === "running") return { delegating: true, rows: [] };
        return {
            delegating: false,
            rows: [
                {
                    target: "",
                    label: "Subagent",
                    status: part.status === "error" ? "error" : "done",
                },
            ],
        };
    }

    if (kind === "lanes") {
        const lanes = Array.isArray(part.args.lanes) ? part.args.lanes : [];
        const ids = parseDelegateLanes(part.outputText);
        const rows: DelegateRow[] = [];
        lanes.forEach((lane: unknown, index: number) => {
            if (typeof lane !== "object" || lane === null || Array.isArray(lane)) {
                return;
            }
            const record = lane as Record<string, unknown>;
            rows.push(
                buildRow(
                    part,
                    tasksById,
                    stringField(record, "target"),
                    stringField(record, "description"),
                    stringField(record, "task"),
                    ids[index],
                    false,
                ),
            );
        });
        return { delegating: false, rows };
    }

    const continuation =
        typeof part.args.session_id === "string" &&
        part.args.session_id.trim().length > 0;
    const ids = parseDelegateTaskIds(part.outputText);
    return {
        delegating: false,
        rows: [
            buildRow(
                part,
                tasksById,
                stringField(part.args, "target"),
                stringField(part.args, "description"),
                stringField(part.args, "task"),
                ids[0],
                continuation,
            ),
        ],
    };
}
