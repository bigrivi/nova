"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogClose,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { listCheckpoints, restoreCheckpoint } from "@/lib/nova-api";
import {
    checkpointFileCount,
    checkpointFilePaths,
    checkpointSkippedCount,
} from "@/lib/rewind";
import { useNoticeStore } from "@/stores/notice-store";
import { useRewindStore } from "@/stores/rewind-store";
import type { NovaCheckpoint } from "@/types/nova";

type LoadState =
    | { status: "loading" }
    | { status: "ready"; checkpoint: NovaCheckpoint | null }
    | { status: "error"; error: string };

function errorText(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

function statusOf(error: unknown): number | undefined {
    return (error as { status?: number } | null)?.status;
}

/**
 * Confirm and perform a checkpoint rewind for one user message: restore the
 * files that turn changed and (by default) drop it and everything after it.
 */
export function RewindDialog({
    onRestored,
}: {
    onRestored?: () => void;
} = {}) {
    const { t } = useTranslation();
    const sessionId = useRewindStore((state) => state.sessionId);
    const messageId = useRewindStore((state) => state.messageId);
    const text = useRewindStore((state) => state.text);
    const close = useRewindStore((state) => state.close);
    const [load, setLoad] = useState<LoadState>({ status: "loading" });
    const [force, setForce] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const open = sessionId !== null && messageId !== null;
    const key = open ? `${sessionId}\0${messageId}` : null;

    useEffect(() => {
        if (!open || key === null) return;
        let cancelled = false;
        setLoad({ status: "loading" });
        setForce(false);
        setError(null);
        listCheckpoints(sessionId as string)
            .then((items) => {
                if (cancelled) return;
                // Freshly sent messages still carry a client-side id until the
                // transcript reloads; fall back to the checkpoint's turn label.
                const wanted = text?.trim() ?? "";
                const checkpoint =
                    items.find((item) => item.checkpoint_id === messageId) ??
                    (wanted
                        ? items.find(
                              (item) => item.label.trim() === wanted,
                          )
                        : undefined) ??
                    null;
                setLoad({ status: "ready", checkpoint });
            })
            .catch((caught: unknown) => {
                if (!cancelled) {
                    setLoad({ status: "error", error: errorText(caught) });
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, key, sessionId, messageId, text]);

    if (!open) return null;

    const checkpoint = load.status === "ready" ? load.checkpoint : null;

    const restore = async (keepChat: boolean) => {
        if (!sessionId || !checkpoint || busy) return;
        setBusy(true);
        setError(null);
        try {
            const report = await restoreCheckpoint(
                sessionId,
                checkpoint.checkpoint_id,
                { force, keepChat },
            );
            const skipped = report.skipped.length;
            useNoticeStore
                .getState()
                .show(
                    skipped > 0
                        ? t("rewind.doneSkipped", {
                              restored: report.restored.length,
                              deleted: report.deleted.length,
                              dropped: report.dropped_messages,
                              skipped,
                          })
                        : t("rewind.done", {
                              restored: report.restored.length,
                              deleted: report.deleted.length,
                              dropped: report.dropped_messages,
                          }),
                );
            close();
            onRestored?.();
        } catch (caught) {
            const status = statusOf(caught);
            setError(status === 409 ? t("rewind.busy") : errorText(caught));
        } finally {
            setBusy(false);
        }
    };

    const paths = checkpoint ? checkpointFilePaths(checkpoint) : [];
    const fileCount = checkpoint ? checkpointFileCount(checkpoint) : 0;
    const skippedCount = checkpoint ? checkpointSkippedCount(checkpoint) : 0;

    return (
        <Dialog
            open
            onOpenChange={(nextOpen) => {
                if (!nextOpen) close();
            }}
        >
            <DialogContent className="min-w-0 overflow-hidden sm:max-w-lg">
                <DialogHeader>
                    <DialogTitle>{t("rewind.title")}</DialogTitle>
                    <DialogDescription>
                        {t("rewind.description")}
                    </DialogDescription>
                </DialogHeader>
                {load.status === "loading" ? (
                    <div className="text-sm text-muted-foreground">
                        {t("rewind.loading")}
                    </div>
                ) : load.status === "error" ? (
                    <div className="text-sm text-danger">
                        {load.error || t("rewind.error")}
                    </div>
                ) : checkpoint === null ? (
                    <div className="text-sm text-muted-foreground">
                        {t("rewind.noCheckpoint")}
                    </div>
                ) : (
                    <div className="flex min-w-0 flex-col gap-3">
                        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                            <span className="tabular-nums">
                                {new Date(checkpoint.created_at).toLocaleString()}
                            </span>
                            <span>
                                ·{" "}
                                {t("rewind.filesCount", { count: fileCount })}
                            </span>
                            {skippedCount > 0 ? (
                                <span>
                                    ·{" "}
                                    {t("rewind.skippedCount", {
                                        count: skippedCount,
                                    })}
                                </span>
                            ) : null}
                        </div>
                        {paths.length > 0 ? (
                            <div className="min-w-0">
                                <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                                    {t("rewind.filesLabel")}
                                </div>
                                <ul className="max-h-40 overflow-auto rounded-md border border-border bg-muted/40 p-1.5 font-mono text-xs">
                                    {paths.map((path) => (
                                        <li
                                            key={path}
                                            className="truncate px-1 py-0.5"
                                        >
                                            {path}
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        ) : null}
                        <label className="flex items-start gap-2 text-sm">
                            <input
                                type="checkbox"
                                checked={force}
                                onChange={(event) =>
                                    setForce(event.target.checked)
                                }
                                className="mt-0.5 size-4 shrink-0"
                            />
                            <span>{t("rewind.forceOption")}</span>
                        </label>
                        {error ? (
                            <p
                                role="alert"
                                className="text-xs text-destructive"
                            >
                                {error}
                            </p>
                        ) : null}
                    </div>
                )}
                <DialogFooter>
                    <DialogClose asChild>
                        <Button variant="outline" disabled={busy}>
                            {t("common.cancel")}
                        </Button>
                    </DialogClose>
                    {checkpoint !== null ? (
                        <>
                            <Button
                                variant="outline"
                                disabled={busy}
                                onClick={() => void restore(true)}
                            >
                                {t("rewind.restoreOnly")}
                            </Button>
                            <Button
                                disabled={busy}
                                onClick={() => void restore(false)}
                            >
                                {t("rewind.restoreAndRewind")}
                            </Button>
                        </>
                    ) : null}
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
