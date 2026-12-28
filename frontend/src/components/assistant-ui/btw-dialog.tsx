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
import { askBtw } from "@/lib/nova-api";
import { useBtwStore } from "@/stores/btw-store";

type BtwState =
    | { status: "loading" }
    | { status: "answer"; answer: string }
    | { status: "error"; error: string };

function truncate(text: string, max = 80): string {
    return text.length > max ? `${text.slice(0, max)}...` : text;
}

/** Side-question panel for `/btw`; the answer is fetched on open and never
 * written to the conversation. */
export function BtwDialog() {
    const { t } = useTranslation();
    const sessionId = useBtwStore((state) => state.sessionId);
    const question = useBtwStore((state) => state.question);
    const close = useBtwStore((state) => state.close);
    const [result, setResult] = useState<{
        key: string;
        state: Exclude<BtwState, { status: "loading" }>;
    } | null>(null);

    const open = sessionId !== null && question !== null;
    const requestKey = open ? `${sessionId}\0${question}` : null;

    useEffect(() => {
        if (!open || requestKey === null) return;
        let cancelled = false;
        askBtw(sessionId, question)
            .then((answer) => {
                if (!cancelled) {
                    setResult({
                        key: requestKey,
                        state: { status: "answer", answer },
                    });
                }
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setResult({
                        key: requestKey,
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
    }, [open, requestKey, sessionId, question]);

    const state: BtwState =
        result !== null && result.key === requestKey
            ? result.state
            : { status: "loading" };

    if (!open) return null;

    return (
        <Dialog
            open={open}
            onOpenChange={(nextOpen) => {
                if (!nextOpen) close();
            }}
        >
            <DialogContent className="sm:max-w-lg">
                <DialogHeader>
                    <DialogTitle className="truncate pr-8">
                        {truncate(question)}
                    </DialogTitle>
                    <DialogDescription className="sr-only">
                        {truncate(question)}
                    </DialogDescription>
                </DialogHeader>
                <div className="max-h-[60vh] overflow-y-auto whitespace-pre-wrap text-sm leading-6">
                    {state.status === "loading" ? (
                        <span className="text-muted-foreground">
                            {t("btw.loading")}
                        </span>
                    ) : state.status === "error" ? (
                        <span className="text-danger">{state.error}</span>
                    ) : (
                        state.answer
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
