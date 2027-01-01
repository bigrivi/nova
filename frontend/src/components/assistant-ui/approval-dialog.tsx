"use client";

import { ShieldAlertIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { approveCommand } from "@/lib/nova-api";
import { useApprovalStore } from "@/stores/approval-store";

/**
 * File tools whose approval is about a directory, keyed by the verb the
 * dialog uses for them. The directory block shows the backend `family` field
 * -- the scope remembering would cover -- not the single target file path.
 * Tools missing here (e.g. web_fetch) keep the legacy tool-call copy below.
 */
const DIR_VERB_KEYS = {
    write: "approval.verbWrite",
    edit: "approval.verbWrite",
    read: "approval.verbRead",
    read_image: "approval.verbRead",
    grep: "approval.verbRead",
    glob: "approval.verbRead",
} as const;

export type ApprovalDirVerbKey =
    (typeof DIR_VERB_KEYS)[keyof typeof DIR_VERB_KEYS];

/** The verb key for a directory approval, or null to keep the legacy copy. */
export function approvalDirVerbKey(
    toolName: string,
): ApprovalDirVerbKey | null {
    const name = toolName.trim().toLowerCase();
    return (DIR_VERB_KEYS as Record<string, ApprovalDirVerbKey>)[name] ?? null;
}

export const ApprovalDialog = () => {
    const pending = useApprovalStore((s) => s.pending);
    const { t } = useTranslation();

    if (!pending) return null;

    // A tool-axis approval is not a shell line. The server sends toolName on both
    // axes, and `{"tools": {"web_fetch": "ask"}}` genuinely reaches this dialog --
    // labelling it "Shell Command" with the tool name in the code block told the
    // user nothing about what they were authorising.
    const isShell = !pending.toolName || pending.toolName === "shell";
    // grep/glob search a directory (their path arg is the directory to search
    // in), so they get a search title by tool name -- the frame carries no
    // "is a directory" field to guess from.
    const toolName = pending.toolName.trim().toLowerCase();
    const isSearch = toolName === "grep" || toolName === "glob";
    const verbKey = isShell ? null : approvalDirVerbKey(pending.toolName);
    // One verb variable feeds both the title and the explainer line, so the
    // two can never disagree about whether this is a read or a write.
    const verb = verbKey ? t(verbKey) : "";
    const isDir = verbKey !== null;

    const title = isShell
        ? t("approval.needShell")
        : isSearch
          ? t("approval.needSearch")
          : !isDir
            ? t("approval.toolTitle", { tool: pending.toolName })
            : pending.family
              ? t("approval.needDirAccess", { verb })
              : t("approval.needFileAccess", { verb });
    const block = isShell
        ? pending.command
        : isDir
          ? pending.family || pending.target
          : null;

    const handleApprove = async (remember: boolean) => {
        await approveCommand({
            sessionId: pending.sessionId,
            requestId: pending.requestId,
            approved: true,
            remember,
        });
        // Clear this request from its session queue too, or
        // syncPendingToSession would restore this same prompt the next
        // time the thread is opened; the next queued prompt takes over.
        useApprovalStore
            .getState()
            .clearPendingForSession(pending.sessionId, pending.requestId);
    };

    const handleReject = async () => {
        await approveCommand({
            sessionId: pending.sessionId,
            requestId: pending.requestId,
            approved: false,
        });
        useApprovalStore
            .getState()
            .clearPendingForSession(pending.sessionId, pending.requestId);
    };

    // Red is "will break things", amber is "take a look": only a shell card
    // the danger layer flagged goes red. Non-shell cards stay amber even if
    // the flag ever arrives on them.
    const isDangerous = isShell && pending.dangerous === true;

    return (
        <div
            data-dangerous={isDangerous ? "true" : undefined}
            className={
                isDangerous
                    ? "rounded-2xl border border-danger/40 bg-danger-soft px-4 py-4 text-sm text-foreground"
                    : "rounded-2xl border border-warning/50 bg-warning-soft px-4 py-4 text-sm text-foreground"
            }
        >
            <div className="flex items-start gap-3">
                <div
                    className={
                        isDangerous
                            ? "mt-0.5 rounded-full bg-danger/10 p-2 text-danger"
                            : "mt-0.5 rounded-full bg-warning/15 p-2 text-warning"
                    }
                >
                    <ShieldAlertIcon className="size-4" />
                </div>
                <div className="min-w-0 flex-1 space-y-3">
                    <div
                        className={
                            isDangerous
                                ? "text-sm font-bold text-danger"
                                : "text-sm font-bold text-warning"
                        }
                    >
                        {title}
                    </div>
                    {/*
                     * The description and the command are the same string for a
                     * tool approval, so rendering both would print the tool's
                     * doc twice.
                     */}
                    {pending.description &&
                        pending.description !== pending.command && (
                            <div className="whitespace-pre-wrap text-sm leading-6">
                                {pending.description}
                            </div>
                        )}
                    {block && (
                        <pre
                            className={
                                isDangerous
                                    ? "overflow-x-auto rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 font-mono text-xs whitespace-pre-wrap break-all text-foreground"
                                    : "overflow-x-auto rounded-xl border border-warning/30 bg-warning/10 px-3 py-2 font-mono text-xs whitespace-pre-wrap break-all text-foreground"
                            }
                        >
                            {block}
                        </pre>
                    )}
                    {(isShell ? pending.rememberable : isDir) && (
                        <div
                            className={
                                isDangerous
                                    ? "text-xs leading-5 text-danger"
                                    : "text-xs leading-5 text-warning"
                            }
                        >
                            {isShell
                                ? t("approval.shellDiff")
                                : t("approval.dirDiff", { verb })}
                        </div>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                        <button
                            type="button"
                            onClick={() => handleApprove(false)}
                            className={
                                isDangerous
                                    ? "rounded-xl bg-danger px-4 py-2 text-sm font-medium text-danger-soft transition-opacity hover:opacity-90"
                                    : "rounded-xl bg-warning px-4 py-2 text-sm font-medium text-warning-soft transition-opacity hover:opacity-90"
                            }
                        >
                            {t("approval.approve")}
                        </button>
                        {pending.rememberable && (
                            <button
                                type="button"
                                onClick={() => handleApprove(true)}
                                className={
                                    isDangerous
                                        ? "rounded-xl border border-danger bg-transparent px-4 py-2 text-sm font-medium text-danger transition-colors hover:bg-danger/10"
                                        : "rounded-xl border border-warning bg-transparent px-4 py-2 text-sm font-medium text-warning transition-colors hover:bg-warning/10"
                                }
                            >
                                {t("approval.remember")}
                            </button>
                        )}
                        <button
                            type="button"
                            onClick={handleReject}
                            className="rounded-xl border border-border bg-card px-4 py-2 text-sm font-medium text-foreground transition-colors hover:bg-muted"
                        >
                            {t("approval.reject")}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    );
};
