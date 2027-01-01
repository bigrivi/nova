"use client";

import {
    AlertCircleIcon,
    CheckCircle2Icon,
    ChevronDownIcon,
    CircleIcon,
    ListChecksIcon,
    Loader2Icon,
    XCircleIcon,
} from "lucide-react";
import { memo, useState } from "react";
import { useTranslation } from "react-i18next";

import { cn } from "@/lib/utils";
import { usePlanStore } from "@/stores/plan-store";

type PlanStatus = "pending" | "in_progress" | "done" | "cancelled" | "blocked";

function normalizeStatus(status: string | undefined): PlanStatus {
    if (
        status === "in_progress" ||
        status === "done" ||
        status === "cancelled" ||
        status === "blocked"
    ) {
        return status;
    }
    return "pending";
}

const StatusIcon = ({ status }: { status: PlanStatus }) => {
    switch (status) {
        case "done":
            return (
                <CheckCircle2Icon className="size-4 shrink-0 text-emerald-500" />
            );
        case "in_progress":
            return (
                <Loader2Icon className="size-4 shrink-0 animate-spin text-sky-500" />
            );
        case "cancelled":
            return (
                <XCircleIcon className="size-4 shrink-0 text-muted-foreground/50" />
            );
        case "blocked":
            return (
                <AlertCircleIcon className="size-4 shrink-0 text-amber-500" />
            );
        default:
            return (
                <CircleIcon className="size-4 shrink-0 text-muted-foreground/50" />
            );
    }
};

const PlanProgressPanelImpl = () => {
    const { t } = useTranslation();
    const active = usePlanStore((s) => s.active);
    const [open, setOpen] = useState(() =>
        (active?.steps ?? []).some(
            (step) => normalizeStatus(step.status) === "in_progress",
        ),
    );

    const steps = (active?.steps ?? []).map((step) => ({
        ...step,
        status: normalizeStatus(step.status),
    }));

    const total = steps.length;
    const doneCount = steps.filter((s) => s.status === "done").length;
    const cancelledCount = steps.filter((s) => s.status === "cancelled").length;
    const allSettled = total > 0 && doneCount + cancelledCount === total;

    // A finished plan is done work, not live progress: hide it.
    if (!active || total === 0 || allSettled) return null;

    return (
        <div className="pointer-events-auto mb-2">
            <div className="relative w-full overflow-hidden rounded-lg border border-border bg-card shadow-[0_1px_2px_rgba(20,20,18,0.04),0_8px_20px_rgba(20,20,18,0.05)]">
                <button
                    type="button"
                    onClick={() => setOpen((value) => !value)}
                    className="flex w-full items-center gap-2.5 bg-card px-4 py-2.5 text-sm hover:bg-muted/50"
                >
                    <ListChecksIcon className="size-4 shrink-0 text-muted-foreground/70" />

                    <span className="min-w-0 flex-1 truncate text-start leading-none">
                        {active.goal || t("plan.title")}
                    </span>

                    <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs font-semibold tabular-nums text-muted-foreground">
                        {doneCount}/{total}
                    </span>

                    <ChevronDownIcon
                        className={cn(
                            "size-4 shrink-0 text-muted-foreground transition-transform duration-200",
                            open && "rotate-180",
                        )}
                    />
                </button>

                {open && (
                    <div className="border-t border-t-border px-4 pb-2.5 pt-2">
                        <div className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                            {t("plan.title")}
                        </div>
                        <ul className="mt-1.5 space-y-1.5">
                            {steps.map((step, index) => {
                                const meta = [
                                    step.owner,
                                    step.deps && step.deps.length > 0
                                        ? step.deps.join(", ")
                                        : null,
                                    step.note,
                                ]
                                    .filter(Boolean)
                                    .join(" · ");
                                return (
                                    <li
                                        key={step.id || index}
                                        className="flex items-start gap-2 text-sm"
                                    >
                                        <span className="mt-0.5">
                                            <StatusIcon status={step.status} />
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            <span
                                                className={cn(
                                                    "block break-words",
                                                    step.status ===
                                                        "cancelled" &&
                                                        "text-muted-foreground line-through",
                                                    step.status ===
                                                        "in_progress" &&
                                                        "font-medium",
                                                )}
                                            >
                                                {step.content}
                                            </span>
                                            {meta && (
                                                <span className="block truncate text-xs text-muted-foreground">
                                                    {meta}
                                                </span>
                                            )}
                                        </div>
                                    </li>
                                );
                            })}
                        </ul>
                    </div>
                )}
            </div>
        </div>
    );
};

export const PlanProgressPanel = memo(PlanProgressPanelImpl);
