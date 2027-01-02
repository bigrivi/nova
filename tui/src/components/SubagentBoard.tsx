/** Subagent status board: one row per subagent task of a session.
 *
 *  Rendered through the plugin panel slots (descriptor kind "task-board")
 *  and directly. Empty for the session it renders nothing, so a board slot
 *  costs no rows when no subagent has run.
 */
import { useTheme } from "../context/theme.tsx";
import type { NovaTask } from "../api/types.ts";
import {
    subagentTarget,
    subagentTitle,
    useSubagentTasks,
} from "../lib/subagents.ts";
import { useChatStore } from "../stores/chat-store.ts";

function statusOf(task: NovaTask): { word: string; color: "running" | "success" | "error" } {
    switch (task.status) {
        case "succeeded":
            return { word: "Done", color: "success" };
        case "failed":
        case "cancelled":
        case "timed_out":
        case "interrupted":
            return { word: "Failed", color: "error" };
        default:
            return { word: "Running", color: "running" };
    }
}

export function SubagentBoard({
    sessionId,
}: {
    /** Session to list subagents for; falls back to the chat store. */
    sessionId?: string | null;
}) {
    const theme = useTheme();
    const activeSessionId = useChatStore((s) => s.sessionId);
    const resolved = sessionId === undefined ? activeSessionId : sessionId;
    const tasks = useSubagentTasks(resolved, resolved !== null);

    if (tasks.length === 0) return null;

    return (
        <box flexDirection="column" flexShrink={0} width="100%">
            {tasks.map((task) => {
                const status = statusOf(task);
                const target = subagentTarget(task) || "Subagent";
                const title = subagentTitle(task);
                const rowText = title === target ? target : `${target}: ${title}`;
                return (
                    <box key={task.task_id} flexDirection="row" gap={1}>
                        <text
                            flexGrow={1}
                            wrapMode="none"
                            truncate
                            fg={theme.text.base}
                            content={rowText}
                        />
                        <text
                            flexShrink={0}
                            fg={theme.feedback[status.color]}
                            content={status.word}
                        />
                    </box>
                );
            })}
        </box>
    );
}
