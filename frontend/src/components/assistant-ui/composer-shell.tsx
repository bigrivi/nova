import type { ReactNode } from "react";

/**
 * Two-layer composer shell shared by the default composer and the ask_user
 * footer: a slim warm-gray context strip on top, with the caller's white
 * input card inset below it. The strip's left slot is the agent/project
 * context; the right slot swaps between the permission control (default)
 * and the waiting status (ask_user).
 */
export function ComposerShell({
    stripLeft,
    stripRight,
    children,
}: {
    stripLeft: ReactNode;
    stripRight?: ReactNode;
    children: ReactNode;
}) {
    return (
        <div className="pointer-events-auto rounded-[calc(var(--composer-radius)+4px)] border border-border bg-[#ECEBE6] px-1.5 pt-1.5 pb-0 shadow-(--composer-shadow) dark:bg-muted">
            <div className="flex items-center gap-2 pl-2 pr-0.5 pb-1 pt-1.5">
                <div className="flex min-w-0 flex-1 items-center">
                    {stripLeft}
                </div>
                {stripRight ? (
                    <div className="flex shrink-0 items-center">
                        {stripRight}
                    </div>
                ) : null}
            </div>
            {children}
        </div>
    );
}
