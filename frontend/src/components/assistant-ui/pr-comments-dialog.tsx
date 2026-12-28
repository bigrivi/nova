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
import { fetchPrComments } from "@/lib/nova-api";
import { usePrCommentsStore } from "@/stores/pr-comments-store";
import type {
    NovaPrComment,
    NovaPrCommentsResult,
} from "@/types/nova";

type PrState =
    | { status: "loading" }
    | { status: "result"; result: NovaPrCommentsResult }
    | { status: "error"; error: string };

function commentHeader(comment: NovaPrComment): string {
    const kind = comment.state
        ? `${comment.kind} ${comment.state}`
        : comment.kind;
    const where = comment.path
        ? `${comment.path}${comment.line != null ? `:${comment.line}` : ""} · `
        : "";
    return `${comment.author} · ${kind} · ${where}${comment.created_at}`;
}

/** Panel for `/pr-comments`; fetched on open and never written to the chat. */
export function PrCommentsDialog() {
    const { t } = useTranslation();
    const sessionId = usePrCommentsStore((state) => state.sessionId);
    const close = usePrCommentsStore((state) => state.close);
    const [result, setResult] = useState<{
        key: string;
        state: Exclude<PrState, { status: "loading" }>;
    } | null>(null);

    const open = sessionId !== null;

    useEffect(() => {
        if (!open) return;
        let cancelled = false;
        fetchPrComments(sessionId)
            .then((next) => {
                if (!cancelled) {
                    setResult({
                        key: sessionId,
                        state: { status: "result", result: next },
                    });
                }
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setResult({
                        key: sessionId,
                        state: {
                            status: "error",
                            error:
                                error instanceof Error
                                    ? error.message
                                    : String(error),
                        },
                    });
                }
            });
        return () => {
            cancelled = true;
        };
    }, [open, sessionId]);

    const state: PrState =
        result !== null && open && result.key === sessionId
            ? result.state
            : { status: "loading" };

    if (!open) return null;

    const title =
        state.status === "result"
            ? `PR #${state.result.number} — ${state.result.title}`
            : t("prComments.title");

    return (
        <Dialog
            open={open}
            onOpenChange={(nextOpen) => {
                if (!nextOpen) close();
            }}
        >
            <DialogContent className="sm:max-w-2xl">
                <DialogHeader>
                    <DialogTitle className="truncate pr-8">
                        {title}
                    </DialogTitle>
                    <DialogDescription className="sr-only">
                        {title}
                    </DialogDescription>
                </DialogHeader>
                {state.status === "result" && (
                    <div className="flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
                        <span>{state.result.state}</span>
                        {state.result.url && (
                            <a
                                href={state.result.url}
                                target="_blank"
                                rel="noreferrer"
                                className="underline"
                            >
                                {state.result.url}
                            </a>
                        )}
                    </div>
                )}
                <div className="max-h-[60vh] space-y-4 overflow-y-auto text-sm leading-6">
                    {state.status === "loading" ? (
                        <span className="text-muted-foreground">
                            {t("prComments.loading")}
                        </span>
                    ) : state.status === "error" ? (
                        <span className="text-danger">{state.error}</span>
                    ) : (
                        <>
                            {state.result.review_comments_error && (
                                <div className="rounded-md bg-muted px-3 py-2 text-muted-foreground">
                                    {t("prComments.reviewUnavailable", {
                                        error: state.result
                                            .review_comments_error,
                                    })}
                                </div>
                            )}
                            {state.result.comments.length === 0 ? (
                                <span className="text-muted-foreground">
                                    {t("prComments.empty")}
                                </span>
                            ) : (
                                state.result.comments.map((comment, index) => (
                                    <div key={index}>
                                        <div className="font-medium">
                                            {commentHeader(comment)}
                                        </div>
                                        <div className="whitespace-pre-wrap">
                                            {comment.body}
                                        </div>
                                    </div>
                                ))
                            )}
                            {state.result.truncated && (
                                <div className="text-muted-foreground">
                                    {t("prComments.truncated")}
                                </div>
                            )}
                        </>
                    )}
                </div>
                <DialogFooter>
                    <DialogClose asChild>
                        <Button variant="outline">{t("common.close")}</Button>
                    </DialogClose>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
