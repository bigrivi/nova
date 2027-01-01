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
import { getGitDiff, getGitStatus } from "@/lib/nova-api";
import { useChangesStore } from "@/stores/changes-store";
import type { NovaGitDiff, NovaGitFile, NovaGitStatus } from "@/types/nova";

type StatusState =
    | { status: "loading" }
    | { status: "result"; result: NovaGitStatus }
    | { status: "error"; error: string };

type DiffState =
    | { status: "loading" }
    | { status: "result"; result: NovaGitDiff }
    | { status: "error"; error: string };

type SettledDiff = Exclude<DiffState, { status: "loading" }>;

function errorText(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

/** First tracked change (untracked files never appear in `git diff`). */
function initialSelection(files: NovaGitFile[]): string | null {
    const tracked = files.find((file) => file.status !== "??");
    return (tracked ?? files[0])?.path ?? null;
}

/** Prefix-only line colouring; the backend already truncated the text. */
function diffLineClass(line: string): string {
    if (line.startsWith("@@")) return "text-slate-500 dark:text-slate-400";
    if (line.startsWith("+") && !line.startsWith("+++")) {
        return "text-green-700 dark:text-green-400";
    }
    if (line.startsWith("-") && !line.startsWith("---")) {
        return "text-red-700 dark:text-red-400";
    }
    return "";
}

/** Panel for `/diff`: changed files and their diff, read-only. */
export function ChangesDialog() {
    const { t } = useTranslation();
    const sessionId = useChangesStore((state) => state.sessionId);
    const close = useChangesStore((state) => state.close);
    const [refresh, setRefresh] = useState(0);
    const [selectedPath, setSelectedPath] = useState<string | null>(null);
    const [statusState, setStatusState] = useState<{
        key: string;
        state: Exclude<StatusState, { status: "loading" }>;
    } | null>(null);
    // Per-file cache so switching back is instant; the last settled diff
    // stays on screen (dimmed) while the next file loads instead of blanking.
    const [diffCache, setDiffCache] = useState<Record<string, SettledDiff>>({});
    const [lastDiff, setLastDiff] = useState<{
        key: string;
        state: SettledDiff;
    } | null>(null);

    const open = sessionId !== null;
    const statusKey = open ? `${sessionId}\0${refresh}` : null;

    useEffect(() => {
        if (!open || statusKey === null) return;
        let cancelled = false;
        getGitStatus(sessionId)
            .then((result) => {
                if (cancelled) return;
                setStatusState({
                    key: statusKey,
                    state: { status: "result", result },
                });
                setSelectedPath((current) =>
                    current !== null &&
                    result.files.some((file) => file.path === current)
                        ? current
                        : initialSelection(result.files),
                );
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setStatusState({
                        key: statusKey,
                        state: { status: "error", error: errorText(error) },
                    });
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, statusKey, sessionId]);

    const status: StatusState =
        statusState !== null && statusState.key === statusKey
            ? statusState.state
            : { status: "loading" };

    const filesReady = status.status === "result";
    const diffKey =
        open && filesReady && selectedPath !== null
            ? `${sessionId}\0${refresh}\0${selectedPath}`
            : null;

    useEffect(() => {
        if (!open || diffKey === null || selectedPath === null) return;
        let cancelled = false;
        getGitDiff(sessionId, selectedPath)
            .then((result) => {
                if (cancelled) return;
                const settled: SettledDiff = { status: "result", result };
                setDiffCache((current) => ({ ...current, [diffKey]: settled }));
                setLastDiff({ key: diffKey, state: settled });
            })
            .catch((error: unknown) => {
                if (cancelled) return;
                const settled: SettledDiff = {
                    status: "error",
                    error: errorText(error),
                };
                setDiffCache((current) => ({ ...current, [diffKey]: settled }));
                setLastDiff({ key: diffKey, state: settled });
            });
        return () => {
            cancelled = true;
        };
    }, [open, diffKey, sessionId, selectedPath, filesReady]);

    useEffect(() => {
        if (!open) {
            setDiffCache({});
            setLastDiff(null);
        }
    }, [open]);

    const cachedDiff = diffKey ? diffCache[diffKey] : undefined;
    const staleDiff = cachedDiff === undefined && open;
    const diff: DiffState =
        cachedDiff ?? (staleDiff && lastDiff ? lastDiff.state : undefined) ?? {
            status: "loading",
        };

    if (!open) return null;

    const title = t("changes.title");
    const branch =
        status.status === "result" && status.result.branch
            ? status.result.branch
            : null;

    return (
        <Dialog
            open={open}
            onOpenChange={(nextOpen) => {
                if (!nextOpen) close();
            }}
        >
            <DialogContent className="min-w-0 overflow-hidden sm:max-w-3xl">
                <DialogHeader>
                    <DialogTitle className="pr-8">{title}</DialogTitle>
                    <DialogDescription className="sr-only">
                        {title}
                    </DialogDescription>
                </DialogHeader>
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    {branch && <span className="truncate">{branch}</span>}
                    <Button
                        variant="outline"
                        size="sm"
                        className="ml-auto shrink-0"
                        onClick={() => setRefresh((value) => value + 1)}
                    >
                        {t("changes.refresh")}
                    </Button>
                </div>
                {status.status === "loading" ? (
                    <div className="text-sm text-muted-foreground">
                        {t("changes.loading")}
                    </div>
                ) : status.status === "error" ? (
                    <div className="text-sm text-danger">{status.error}</div>
                ) : status.result.files.length === 0 ? (
                    <div className="text-sm text-muted-foreground">
                        {t("changes.empty")}
                    </div>
                ) : (
                    <div className="flex max-h-[60vh] min-w-0 flex-col gap-4 md:flex-row">
                        <ul className="shrink-0 space-y-1 overflow-y-auto md:w-56">
                            {status.result.files.map((file) => (
                                <li key={file.path}>
                                    <button
                                        type="button"
                                        aria-current={
                                            file.path === selectedPath
                                                ? "true"
                                                : undefined
                                        }
                                        className={`flex w-full items-center gap-2 rounded-md px-2 py-1 text-left text-sm hover:bg-muted ${
                                            file.path === selectedPath
                                                ? "bg-muted font-medium"
                                                : ""
                                        }`}
                                        onClick={() =>
                                            setSelectedPath(file.path)
                                        }
                                    >
                                        <span className="shrink-0 rounded bg-muted px-1 font-mono text-xs">
                                            {file.status}
                                        </span>
                                        <span className="truncate">
                                            {file.path}
                                        </span>
                                        {file.staged && (
                                            <span className="shrink-0 text-xs text-muted-foreground">
                                                {t("changes.staged")}
                                            </span>
                                        )}
                                    </button>
                                </li>
                            ))}
                        </ul>
                        <div className={`min-w-0 flex-1 overflow-auto transition-opacity ${staleDiff && lastDiff ? "opacity-40" : ""}`}>
                            {diff.status === "loading" ? (
                                <span className="text-sm text-muted-foreground">
                                    {t("changes.loading")}
                                </span>
                            ) : diff.status === "error" ? (
                                <span className="text-sm text-danger">
                                    {diff.error}
                                </span>
                            ) : diff.result.diff ? (
                                <>
                                    <pre className="w-max min-w-full font-mono text-xs leading-5">
                                        <code>
                                            {diff.result.diff
                                                .split("\n")
                                                .map((line, index) => (
                                                    <span
                                                        key={index}
                                                        className={`block ${diffLineClass(line)}`}
                                                    >
                                                        {line || " "}
                                                    </span>
                                                ))}
                                        </code>
                                    </pre>
                                    {diff.result.truncated && (
                                        <div className="mt-2 text-sm text-muted-foreground">
                                            {t("changes.truncated")}
                                        </div>
                                    )}
                                </>
                            ) : (
                                <span className="text-sm text-muted-foreground">
                                    {t("changes.noDiff")}
                                </span>
                            )}
                        </div>
                    </div>
                )}
                <DialogFooter>
                    <DialogClose asChild>
                        <Button variant="outline">{t("common.close")}</Button>
                    </DialogClose>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
