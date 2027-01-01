"use client";

import { cn } from "@/lib/utils";
import { readToolErrorMessage } from "@/lib/tool-outcome";
import { errorTextFromResult } from "@/lib/tool-result";
import { readBackgroundTaskReference } from "@/lib/background-task";
import { usePrismLanguage } from "@/lib/prism-languages";
import { useBackgroundTaskStore } from "@/stores/background-task-store";
import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { CheckIcon, CopyIcon } from "lucide-react";
import Prism from "prismjs";
import { memo, useMemo } from "react";
import { useTranslation } from "react-i18next";
import {
    ToolFallbackContent,
    ToolFallbackError,
    ToolFallbackResult,
    ToolFallbackRoot,
    ToolFallbackTrigger,
} from "./tool-fallback";
import { useCopyToClipboard } from "./markdown-text";
import { TooltipIconButton } from "./tooltip-icon-button";

const CodeRunToolImpl: ToolCallMessagePartComponent = (props) => {
    const { argsText, result, status, isError } = props;
    const { t } = useTranslation();
    const { isCopied, copyToClipboard } = useCopyToClipboard();
    let code = "";
    let description = "";
    try {
        const parsed = JSON.parse(argsText || "{}");
        code = parsed.code || "";
        description = parsed.description || "";
    } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
    }

    const { grammar } = usePrismLanguage("python");
    const highlightedHtml = useMemo(() => {
        if (!code || !grammar) return null;
        return Prism.highlight(code, grammar, "python");
    }, [code, grammar]);

    const isCancelled =
        status?.type === "incomplete" && status.reason === "cancelled";
    const errored = isError === true;
    const backgroundTask = readBackgroundTaskReference(argsText, result);
    const trackedTask = useBackgroundTaskStore((state) =>
        backgroundTask?.taskId
            ? state.tasksById[backgroundTask.taskId]
            : undefined,
    );
    const backgroundStatus = trackedTask?.status ?? backgroundTask?.status;

    return (
        <ToolFallbackRoot
            className={cn((isCancelled || errored) && "opacity-80")}
        >
            <ToolFallbackTrigger
                toolName="code_run"
                argsText={argsText}
                status={status}
                isError={isError}
                backgroundTaskLabel={
                    backgroundTask ? t("tools.backgroundTask") : undefined
                }
                backgroundTaskStatus={
                    backgroundStatus
                        ? t(`tasks.status.${backgroundStatus}`)
                        : null
                }
                backgroundState={trackedTask?.status ?? null}
            />
            <ToolFallbackContent>
                <ToolFallbackError
                    status={status}
                    message={
                        errored
                            ? (readToolErrorMessage(props) ??
                              errorTextFromResult(result))
                            : null
                    }
                />
                {code && (
                    <div data-slot="tool-fallback-args" className="w-full min-w-0 max-w-full">
                        {description && (
                            <p className="mb-2 font-sans text-xs font-normal text-muted-foreground break-words">
                                {description}
                            </p>
                        )}
                        <div className="relative">
                        <TooltipIconButton
                            tooltip={t("common.copy")}
                            aria-label={t("common.copy")}
                            onClick={() => {
                                if (code && !isCopied) copyToClipboard(code);
                            }}
                            className="absolute top-2 right-2 z-10 bg-card/80"
                        >
                            {isCopied ? <CheckIcon /> : <CopyIcon />}
                        </TooltipIconButton>
                        <pre className="max-w-full overflow-x-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-card p-3 pr-10 font-mono text-sm leading-relaxed [tab-size:4]">
                            {highlightedHtml ? (
                                <code
                                    className="language-python font-mono! [tab-size:4]! bg-transparent! whitespace-pre-wrap! break-words!"
                                    dangerouslySetInnerHTML={{
                                        __html: highlightedHtml,
                                    }}
                                />
                            ) : (
                                <code>{code}</code>
                            )}
                        </pre>
                        </div>
                    </div>
                )}
                {!isCancelled && !errored && (
                    <ToolFallbackResult result={result} liveTask={trackedTask} />
                )}
            </ToolFallbackContent>
        </ToolFallbackRoot>
    );
};

export const CodeRunTool = memo(CodeRunToolImpl);
