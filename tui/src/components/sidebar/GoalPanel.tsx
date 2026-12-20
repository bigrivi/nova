/** Session goal objective and status for the sidebar. */
import { useTheme } from "../../context/theme.tsx";
import { useChatStore } from "../../stores/chat-store.ts";
import { useGoal } from "../../stores/goal-store.ts";
import { PanelHeading } from "./PanelHeading.tsx";

export function GoalPanel() {
    const theme = useTheme();
    const sessionId = useChatStore((state) => state.sessionId);
    const goal = useGoal(sessionId);
    if (!goal || goal.status === "complete") return null;

    const detail =
        goal.status === "active"
            ? `round ${goal.rounds}/${goal.max_rounds}`
            : goal.status.replace(/_/g, " ");

    return (
        <box flexDirection="column" flexShrink={0}>
            <PanelHeading label="Goal" detail={detail} />
            <text fg={theme.text.muted} content={goal.objective} />
        </box>
    );
}
