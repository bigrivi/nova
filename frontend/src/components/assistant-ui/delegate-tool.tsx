"use client";

import { delegateRows, type DelegateRow } from "@/lib/delegate-display";
import { errorTextFromResult } from "@/lib/tool-result";
import { readToolErrorMessage } from "@/lib/tool-outcome";
import { cn } from "@/lib/utils";
import { useBackgroundTaskStore } from "@/stores/background-task-store";
import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import {
    CheckCircle2Icon,
    Loader2Icon,
    XCircleIcon,
} from "lucide-react";
import { memo } from "react";
import { useTranslation } from "react-i18next";

function RowStatusIcon({ status }: { status: DelegateRow["status"] }) {
    if (status === "done") {
        return (
            <CheckCircle2Icon
                className="mt-0.5 size-4 shrink-0 text-emerald-500"
                aria-hidden="true"
            />
        );
    }
    if (status === "error") {
        return (
            <XCircleIcon
                className="mt-0.5 size-4 shrink-0 text-danger"
                aria-hidden="true"
            />
        );
    }
    return (
        <Loader2Icon
            className="mt-0.5 size-4 shrink-0 animate-spin text-sky-500 motion-reduce:animate-none"
            aria-hidden="true"
        />
    );
}

const DelegateToolImpl: ToolCallMessagePartComponent = (props) => {
    const { t } = useTranslation();
    const tasksById = useBackgroundTaskStore((state) => state.tasksById);
    const view = delegateRows(
        {
            toolName: props.toolName,
            args: props.args,
            argsText: props.argsText,
            result: props.result,
            status: props.status,
            isError: props.isError,
        },
        tasksById,
    );

    if (view.delegating || view.rows.length === 0) {
        return (
            <div
                data-slot="delegate-tool"
                className="my-1.5 flex items-center gap-2 px-3 text-sm text-muted-foreground"
            >
                <Loader2Icon
                    className="size-4 shrink-0 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                />
                <span>{t("tools.delegating")}</span>
            </div>
        );
    }

    const errored = props.isError === true;
    const errorText = errored
        ? (readToolErrorMessage(props) ?? errorTextFromResult(props.result))
        : null;

    return (
        <div
            data-slot="delegate-tool"
            className={cn(
                "my-1.5 flex flex-col gap-1.5 px-3",
                errored && "opacity-80",
            )}
        >
            {view.rows.map((row, index) => (
                <div
                    key={`${row.target}-${index}`}
                    className="flex items-start gap-2 text-sm text-foreground"
                >
                    <RowStatusIcon status={row.status} />
                    <span
                        className="min-w-0 break-words"
                        title={row.task?.error ?? undefined}
                    >
                        {row.label}
                    </span>
                </div>
            ))}
            {errorText ? (
                <p className="whitespace-pre-wrap break-words text-xs text-danger">
                    {errorText}
                </p>
            ) : null}
        </div>
    );
};

export const DelegateTool = memo(
    DelegateToolImpl,
) as ToolCallMessagePartComponent;
