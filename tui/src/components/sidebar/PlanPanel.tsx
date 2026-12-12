/** The agent's plan: the explicit task graph from plan_write/plan_update.
 *
 *  Like TodoPanel, but for the plan tool family: the transcript shows each
 *  call as it happens; this is the one place the whole graph is visible,
 *  with per-step status patched in as updates arrive.
 */
import { useTheme } from "../../context/theme.tsx";
import { useChatStore } from "../../stores/chat-store.ts";
import { usePlan, type PlanStep } from "../../stores/plan-store.ts";
import { PanelHeading } from "./PanelHeading.tsx";

const GLYPH: Record<PlanStep["status"], string> = {
    pending: "[ ]",
    in_progress: "[•]",
    done: "[✓]",
    cancelled: "[-]",
    blocked: "[!]",
};

export function PlanPanel() {
    const theme = useTheme();
    const sessionId = useChatStore((state) => state.sessionId);
    const plan = usePlan(sessionId);

    if (plan.steps.length === 0) return null;

    const done = plan.steps.filter((step) => step.status === "done").length;

    return (
        <box flexDirection="column" flexShrink={0}>
            <PanelHeading
                label="Plan"
                detail={`(${done}/${plan.steps.length})`}
            />
            {plan.goal ? (
                <text fg={theme.text.muted} content={plan.goal} wrapMode="none" />
            ) : null}
            {plan.steps.map((step) => {
                const fg =
                    step.status === "in_progress"
                        ? theme.feedback.running
                        : step.status === "cancelled" ||
                            step.status === "blocked"
                          ? theme.text.faint
                          : theme.text.muted;
                const meta = [
                    step.deps.length > 0
                        ? `deps: ${step.deps.join(", ")}`
                        : null,
                    step.owner ?? null,
                    step.writeScope.length > 0
                        ? step.writeScope.join(", ")
                        : null,
                ].filter((part) => part);
                return (
                    <box key={step.id} flexDirection="column" flexShrink={0}>
                        <box flexDirection="row" gap={1}>
                            <text
                                flexShrink={0}
                                fg={fg}
                                content={GLYPH[step.status]}
                            />
                            <text
                                flexShrink={0}
                                fg={theme.text.faint}
                                content={step.id}
                            />
                            <text
                                fg={fg}
                                content={step.content}
                                wrapMode="none"
                            />
                        </box>
                        {meta.length > 0 ? (
                            <text
                                fg={theme.text.faint}
                                content={meta.join(" · ")}
                                wrapMode="none"
                            />
                        ) : null}
                    </box>
                );
            })}
        </box>
    );
}
