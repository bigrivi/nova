/** Pure helpers for rendering delegate tools as live subagent rows. */
import type { NovaBackgroundTask } from "../types/nova";

export type DelegateKind = "lanes" | "single";
export type DelegateRowStatus = "running" | "done" | "error";

export type DelegateRow = {
    target: string;
    label: string;
    status: DelegateRowStatus;
    task?: NovaBackgroundTask;
};

export type DelegatePartInput = {
    toolName: string;
    args?: unknown;
    argsText?: string;
    result?: unknown;
    status?: { type?: string; reason?: string } | null;
    isError?: boolean;
};

const ERROR_TASK_STATUSES = new Set([
    "failed",
    "timed_out",
    "cancelled",
    "interrupted",
]);

function normalizeArgs(args: unknown, argsText?: string): Record<string, unknown> {
    if (args && typeof args === "object" && !Array.isArray(args)) {
        return args as Record<string, unknown>;
    }
    const text = String(argsText ?? "").trim();
    if (!text) return {};
    try {
        const parsed: unknown = JSON.parse(text);
        return parsed && typeof parsed === "object" && !Array.isArray(parsed)
            ? (parsed as Record<string, unknown>)
            : {};
    } catch {
        return {};
    }
}

function outputText(result: unknown): string {
    if (typeof result === "string") return result;
    if (result && typeof result === "object" && !Array.isArray(result)) {
        const record = result as Record<string, unknown>;
        for (const key of ["content", "result", "output"]) {
            if (typeof record[key] === "string") return record[key] as string;
        }
    }
    return "";
}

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

export function isDelegateToolName(toolName: string): boolean {
    return delegateKind(toolName) !== null;
}

export function parseLaneTaskIds(output: string): string[] {
    const match = /dispatched\s+\d+\s+lanes?\s*:\s*([^\n\r]*)/i.exec(output);
    if (!match) return [];
    return (match[1] ?? "")
        .split(",")
        .map((id) => id.trim())
        .filter((id) => id.length > 0);
}

export function parseSingleTaskId(output: string): string[] {
    const match = /\(task\s+([^)\s]+)\)/.exec(output);
    return match ? [match[1] ?? ""] : [];
}

function collapse(value: string): string {
    return value.trim().replace(/\s+/g, " ");
}

function stringField(record: Record<string, unknown>, key: string): string {
    const value = record[key];
    return typeof value === "string" ? collapse(value) : "";
}

function truncateTitle(text: string, maxLength = 60): string {
    return text.length <= maxLength
        ? text
        : `${text.slice(0, maxLength - 1)}…`;
}

function titlecase(target: string): string {
    if (!target) return "General";
    return target.charAt(0).toUpperCase() + target.slice(1);
}

function formatLabel(target: string, title: string, continuation: boolean): string {
    if (continuation) {
        return title ? `Continue subagent — ${title}` : "Continue subagent";
    }
    const base = `${titlecase(target)} Subagent`;
    return title ? `${base} — ${title}` : base;
}

function rowStatus(
    input: DelegatePartInput,
    task: NovaBackgroundTask | undefined,
    hasTaskId: boolean,
): DelegateRowStatus {
    if (task) {
        if (task.status === "succeeded") return "done";
        if (ERROR_TASK_STATUSES.has(task.status)) return "error";
        return "running";
    }
    const cancelled =
        input.status?.type === "incomplete" && input.status.reason === "cancelled";
    if (input.isError === true || cancelled) return "error";
    if (input.status?.type === "complete") {
        return hasTaskId ? "running" : "done";
    }
    if (input.status?.type === "incomplete") return "error";
    return "running";
}

function buildRow(
    input: DelegatePartInput,
    tasksById: Record<string, NovaBackgroundTask>,
    target: string,
    description: string,
    taskText: string,
    taskId: string | undefined,
    continuation: boolean,
): DelegateRow {
    const task = taskId ? tasksById[taskId] : undefined;
    const title = description || truncateTitle(taskText);
    return {
        target,
        label: formatLabel(target, title, continuation),
        status: rowStatus(input, task, taskId !== undefined),
        ...(task ? { task } : {}),
    };
}

/** Rows (or the streaming placeholder) for one delegate tool call. */
export function delegateRows(
    input: DelegatePartInput,
    tasksById: Record<string, NovaBackgroundTask>,
): { delegating: boolean; rows: DelegateRow[] } {
    const kind = delegateKind(input.toolName);
    if (kind === null) return { delegating: false, rows: [] };
    const args = normalizeArgs(input.args, input.argsText);
    const running = input.status?.type === "running";
    const output = outputText(input.result);

    if (kind === "lanes") {
        const rawLanes = Array.isArray(args.lanes) ? args.lanes : [];
        const ids = parseLaneTaskIds(output);
        const rows: DelegateRow[] = [];
        rawLanes.forEach((lane: unknown, index: number) => {
            if (typeof lane !== "object" || lane === null || Array.isArray(lane)) {
                return;
            }
            const record = lane as Record<string, unknown>;
            rows.push(
                buildRow(
                    input,
                    tasksById,
                    stringField(record, "target"),
                    stringField(record, "description"),
                    stringField(record, "task"),
                    ids[index],
                    false,
                ),
            );
        });
        if (rows.length === 0 && running) {
            return { delegating: true, rows: [] };
        }
        return { delegating: false, rows };
    }

    const target = stringField(args, "target");
    const description = stringField(args, "description");
    const task = stringField(args, "task");
    if (!target && !description && !task && running) {
        return { delegating: true, rows: [] };
    }
    const continuation =
        typeof args.session_id === "string" && args.session_id.trim().length > 0;
    const ids = parseSingleTaskId(output);
    return {
        delegating: false,
        rows: [
            buildRow(
                input,
                tasksById,
                target,
                description,
                task,
                ids[0],
                continuation,
            ),
        ],
    };
}
