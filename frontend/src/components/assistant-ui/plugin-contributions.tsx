"use client";

import { GUI_RIGHT_PANEL_SLOT } from "@nova/gui-sdk";
import {
    CheckCircle2Icon,
    Loader2Icon,
    XCircleIcon,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { fetchPluginContributions } from "@/lib/nova-api";
import { useBackgroundTaskStore } from "@/stores/background-task-store";
import { useConversationStore } from "@/stores/conversation-store";
import type {
    NovaBackgroundTask,
    NovaBackgroundTaskStatus,
    NovaPluginContribution,
} from "@/types/nova";

const KNOWN_STATUSES = new Set<string>([
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "timed_out",
    "interrupted",
]);

function stringField(
    record: Record<string, unknown> | undefined,
    key: string,
): string {
    const value = record?.[key];
    return typeof value === "string" ? value.trim() : "";
}

function taskTitle(task: NovaBackgroundTask): string {
    const metadataLabel = stringField(task.metadata, "label");
    const metadataTitle =
        stringField(task.metadata, "task_title") ||
        stringField(task.metadata, "description");
    return (
        metadataLabel ||
        task.label ||
        metadataTitle ||
        stringField(task.metadata, "target") ||
        task.task_id
    );
}

function taskTarget(task: NovaBackgroundTask, title: string): string {
    const target = stringField(task.metadata, "target");
    return target && target !== title ? target : "";
}

function StatusIcon({ status }: { status: NovaBackgroundTaskStatus }) {
    if (status === "queued" || status === "running") {
        return (
            <Loader2Icon
                className="size-4 shrink-0 animate-spin text-sky-500 motion-reduce:animate-none"
                aria-hidden="true"
            />
        );
    }
    if (status === "succeeded") {
        return (
            <CheckCircle2Icon
                className="size-4 shrink-0 text-emerald-500"
                aria-hidden="true"
            />
        );
    }
    return (
        <XCircleIcon
            className="size-4 shrink-0 text-danger"
            aria-hidden="true"
        />
    );
}

function TaskBoard({ tasks }: { tasks: NovaBackgroundTask[] }) {
    const { t } = useTranslation();
    return (
        <section
            data-slot="plugin-task-board"
            className="rounded-lg border border-border bg-card p-3 shadow-[0_1px_2px_rgba(20,20,18,0.04),0_8px_20px_rgba(20,20,18,0.05)]"
        >
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {t("tasks.backgroundTitle")}
            </h3>
            <ul className="mt-2 space-y-2">
                {tasks.map((task) => {
                    const title = taskTitle(task);
                    const target = taskTarget(task, title);
                    const statusLabel = KNOWN_STATUSES.has(task.status)
                        ? t(`tasks.status.${task.status}`)
                        : task.status;
                    return (
                        <li
                            key={task.task_id}
                            data-task-id={task.task_id}
                            className="flex items-start gap-2 text-sm"
                        >
                            <StatusIcon status={task.status} />
                            <span className="min-w-0 flex-1">
                                <span className="block break-words">
                                    {title}
                                </span>
                                {target ? (
                                    <span className="block truncate text-xs text-muted-foreground">
                                        {target}
                                    </span>
                                ) : null}
                            </span>
                            <span
                                data-status={task.status}
                                className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground"
                            >
                                {statusLabel}
                            </span>
                        </li>
                    );
                })}
            </ul>
        </section>
    );
}

/**
 * Host-rendered plugin contributions for the right-hand slot.
 *
 * Closed catalog in Phase 1: only `gui-right-panel` + `task-board`
 * descriptors render, and only for `both`/`gui` clients. Fetches once on
 * mount; renders nothing until a descriptor and matching tasks exist.
 */
export function PluginContributionsPanel() {
    const [descriptors, setDescriptors] = useState<NovaPluginContribution[]>(
        [],
    );
    const currentThreadId = useConversationStore((s) => s.currentThreadId);
    const tasksById = useBackgroundTaskStore((s) => s.tasksById);
    const tasksBySession = useBackgroundTaskStore((s) => s.tasksBySession);

    useEffect(() => {
        let cancelled = false;
        void fetchPluginContributions().then((items) => {
            if (!cancelled) {
                setDescriptors(items);
            }
        });
        return () => {
            cancelled = true;
        };
    }, []);

    const eligible = useMemo(
        () =>
            descriptors
                .filter(
                    (item) =>
                        (item.client === "both" || item.client === "gui") &&
                        item.slot === GUI_RIGHT_PANEL_SLOT &&
                        item.kind === "task-board",
                )
                .sort((a, b) => a.order - b.order),
        [descriptors],
    );

    const tasks = useMemo(() => {
        const byId = new Map<string, NovaBackgroundTask>();
        for (const task of tasksBySession[currentThreadId] ?? []) {
            byId.set(task.task_id, task);
        }
        for (const task of Object.values(tasksById)) {
            byId.set(task.task_id, task);
        }
        return [...byId.values()]
            .filter(
                (task) =>
                    task.kind === "subagent" &&
                    task.session_id === currentThreadId,
            )
            .sort((a, b) => b.created_at_ms - a.created_at_ms);
    }, [currentThreadId, tasksById, tasksBySession]);

    if (eligible.length === 0 || tasks.length === 0) {
        return null;
    }

    return (
        <aside
            data-slot="plugin-contributions"
            className="hidden w-72 shrink-0 flex-col gap-3 overflow-y-auto border-l border-border bg-background p-3 lg:flex"
        >
            {eligible.map((item) => (
                <TaskBoard key={`${item.plugin}/${item.id}`} tasks={tasks} />
            ))}
        </aside>
    );
}
