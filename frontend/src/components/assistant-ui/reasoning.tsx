"use client";

import {
    MessagePartPrimitive,
    useAuiState,
    type MessagePartStatus,
    type ToolCallMessagePartStatus,
} from "@assistant-ui/react";
import { BrainIcon, ChevronDownIcon, Loader2Icon } from "lucide-react";
import {
    createContext,
    useContext,
    useState,
    type FC,
    type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";

import {
    Collapsible,
    CollapsibleContent,
    CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
    formatLiveElapsed as formatTime,
    useLiveElapsed,
} from "@/lib/live-progress";
import { cn } from "@/lib/utils";
import { useReasoningStore } from "@/stores/reasoning-store";

const InTimelineContext = createContext(false);

export const ReasoningChainGroup = ({
    status,
    toolCount,
    thinkingCount,
    elapsedMs = null,
    activeToolName = null,
    children,
}: {
    status?: MessagePartStatus | ToolCallMessagePartStatus;
    toolCount?: number;
    thinkingCount?: number;
    elapsedMs?: number | null;
    activeToolName?: string | null;
    children: ReactNode;
}) => {
    const { t } = useTranslation();
    const chainActive = status?.type === "running";
    const [userOpen, setUserOpen] = useState<boolean | null>(null);

    const messageRunning = useAuiState(
        (s) => s.message?.status?.type === "running",
    );
    const createdAt = useAuiState((s) => s.message?.createdAt);
    const liveElapsedMs = useLiveElapsed(chainActive, createdAt);

    // Collapse only on message end; chainActive flips false between tools mid-loop and would flicker the group.
    const open = userOpen ?? messageRunning;

    const visibleToolCount = toolCount ?? 0;
    const chainElapsedMs = elapsedMs;

    let headerLabel: string;
    let headerSub: string | null = null;
    if (chainActive) {
        headerLabel = activeToolName
            ? t("reasoning.runningTool", { tool: activeToolName })
            : t("reasoning.thinking");
        headerSub =
            liveElapsedMs != null ? `· ${formatTime(liveElapsedMs)}` : null;
    } else if (chainElapsedMs != null) {
        headerLabel = t("reasoning.workedFor", {
            time: formatTime(chainElapsedMs),
        });
    } else {
        headerLabel = t("reasoning.thoughtNoTime");
    }

    if (!chainActive && (visibleToolCount > 0 || (thinkingCount ?? 0) > 0)) {
        const subs: string[] = [];
        if ((thinkingCount ?? 0) > 0) {
            const thinkingsCount = t("reasoning.thinkingsCount", {
                count: thinkingCount,
            });
            subs.push(
                thinkingsCount === "reasoning.thinkingsCount"
                    ? `· ${thinkingCount} thinking steps`
                    : thinkingsCount,
            );
        }
        if (visibleToolCount > 0) {
            const toolsCount = t("reasoning.toolsCount", {
                count: visibleToolCount,
            });
            subs.push(
                toolsCount === "reasoning.toolsCount"
                    ? `· ${visibleToolCount} tool calls`
                    : toolsCount,
            );
        }
        headerSub = subs.join(" ");
    }

    return (
        <Collapsible
            open={open}
            onOpenChange={setUserOpen}
            className="mb-2 max-w-full overflow-hidden rounded-[10px] border border-border bg-card"
        >
            <CollapsibleTrigger asChild>
                <button
                    type="button"
                    className="flex w-full items-center gap-2 px-[13px] py-[11px] text-left hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/30 focus-visible:ring-inset"
                >
                    <span className="flex items-center gap-2 text-[13px] font-medium text-foreground">
                        <BrainIcon
                            className="size-4 shrink-0 text-brand"
                            aria-hidden="true"
                        />
                        <span className={cn(chainActive && "text-brand")}>
                            {headerLabel}
                        </span>
                        {headerSub ? (
                            <span className="font-normal text-weak">
                                {headerSub}
                            </span>
                        ) : null}
                    </span>
                    <span className="ml-auto flex items-center">
                        <ChevronDownIcon
                            className={cn(
                                "size-4 shrink-0 text-weak transition-transform duration-200 motion-reduce:transition-none",
                                open && "rotate-180",
                            )}
                            aria-hidden="true"
                        />
                    </span>
                </button>
            </CollapsibleTrigger>
            <CollapsibleContent className="overflow-hidden data-[state=closed]:animate-collapsible-up data-[state=open]:animate-collapsible-down motion-reduce:data-[state=closed]:animate-none motion-reduce:data-[state=open]:animate-none">
                <div className="min-w-0 border-t border-border bg-muted/40 px-[14px] pb-4 pt-4">
                    <div className="relative min-w-0 pl-[22px] before:absolute before:bottom-[6px] before:left-[5px] before:top-[6px] before:w-px before:bg-border before:content-['']">
                        <InTimelineContext.Provider value={true}>
                            {children}
                        </InTimelineContext.Provider>
                    </div>
                </div>
            </CollapsibleContent>
        </Collapsible>
    );
};

export const Reasoning: FC<{ elapsedMs?: number | null }> = ({
    elapsedMs = null,
}) => {
    const { t } = useTranslation();
    const inTimeline = useContext(InTimelineContext);
    const [open, setOpen] = useState(true);

    return (
        <div
            className={cn(
                "relative mb-[18px] min-w-0 last:mb-0",
                !inTimeline && "pl-[22px]",
            )}
        >
            <span
                aria-hidden="true"
                className={cn(
                    "absolute top-[6px] size-[9px] rounded-full border-2 border-brand bg-card",
                    inTimeline ? "-left-[22px]" : "left-0",
                )}
            />
            <Collapsible open={open} onOpenChange={setOpen}>
                <CollapsibleTrigger asChild>
                    <button
                        type="button"
                        className="flex w-full items-center gap-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/25 focus-visible:ring-inset"
                    >
                        <span className="text-[12.5px] font-semibold text-brand">
                            {t("reasoning.thinkingTag")}
                        </span>
                        {elapsedMs != null ? (
                            <span className="text-[12px] font-normal text-weak">
                                · {formatTime(elapsedMs)}
                            </span>
                        ) : null}
                        <ChevronDownIcon
                            className={cn(
                                "size-3.5 shrink-0 text-weak transition-transform duration-200 motion-reduce:transition-none",
                                open && "rotate-180",
                            )}
                            aria-hidden="true"
                        />
                    </button>
                </CollapsibleTrigger>
                <CollapsibleContent className="overflow-hidden data-[state=closed]:animate-collapsible-up data-[state=open]:animate-collapsible-down motion-reduce:data-[state=closed]:animate-none motion-reduce:data-[state=open]:animate-none">
                    <div className="min-w-0 break-words pt-1 text-[14px] leading-[1.75] text-weak-strong">
                        <MessagePartPrimitive.Text
                            component="div"
                            className="whitespace-pre-wrap break-words"
                        />
                    </div>
                </CollapsibleContent>
            </Collapsible>
        </div>
    );
};

/**
 * The running-message placeholder: three dots while waiting for the first
 * content, replaced in place by the retry line while the provider is waiting
 * to re-send the request.
 *
 * One slot, not two: retry notices only ever arrive before the first content
 * (once streaming starts a failure goes through on_exception instead), so the
 * indicator is always mounted during a retry. A second banner below the
 * messages would duplicate the dots and add a gap; rendering here keeps the
 * wait where the answer will land. The reason is the upstream's own words --
 * "Endpoint is unavailable" is worth waiting out, "you are out of credit" is
 * not, and the two arrive with the same status code -- so it is rendered
 * rather than summarised.
 */
export const ThinkingIndicator: FC = () => {
    const { t } = useTranslation();
    const retry = useReasoningStore((s) => s.retry);
    const createdAt = useAuiState((s) => s.message?.createdAt);
    const liveElapsedMs = useLiveElapsed(true, createdAt);

    return (
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 py-1 text-sm text-muted-foreground">
            <Loader2Icon
                aria-hidden="true"
                className={cn(
                    "size-3.5 shrink-0 animate-spin motion-reduce:animate-none",
                    retry && "text-[#A5750F]",
                )}
            />
            {retry ? (
                <span className="min-w-0 break-words text-[#A5750F]">
                    {t("reasoning.retryDue")}
                    {" · "}
                    {t("reasoning.retryAttempt", { attempt: retry.attempt })}
                    {retry.reason ? ` · ${retry.reason}` : ""}
                    {liveElapsedMs != null
                        ? ` · ${formatTime(liveElapsedMs)}`
                        : ""}
                </span>
            ) : (
                <>
                    <span className="shrink-0">
                        {t("reasoning.thinking")}
                    </span>
                    {liveElapsedMs != null ? (
                        <span className="shrink-0 tabular-nums">
                            · {formatTime(liveElapsedMs)}
                        </span>
                    ) : null}
                    <span className="shrink-0 text-xs text-weak">
                        · {t("reasoning.escToInterrupt")}
                    </span>
                </>
            )}
        </div>
    );
};
