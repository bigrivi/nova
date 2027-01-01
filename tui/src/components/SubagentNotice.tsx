/** One-line notice for a server-injected sub-agent report.
 *
 * The body is intentionally not rendered: it is the sub-agent's raw output (or
 * provider error) meant for the model's next turn, not for the transcript.
 */
import { memo } from "react";
import { useTheme } from "../context/theme.tsx";
import { truncateEnd } from "../lib/display-width.ts";
import {
    parseSubagentNotice,
    parseSubagentReport,
    resolveReportIdentity,
} from "../lib/subagent.ts";
import type { TuiMessage } from "../stores/chat-store.ts";
import { useTaskStore } from "../stores/task-store.ts";

export const SubagentNotice = memo(function SubagentNotice({
    message,
}: {
    message: TuiMessage;
}) {
    const theme = useTheme();
    const tasksById = useTaskStore((s) => s.tasksById);
    const text =
        message.parts[0]?.type === "text" ? message.parts[0].text : "";
    const notice = parseSubagentNotice(text);
    const report = notice ? null : parseSubagentReport(text);
    const failed = notice?.status === "error";
    const status = notice
        ? failed
            ? "Error"
            : "Finished"
        : report
          ? "Report"
          : "Update";
    const resolved = report
        ? resolveReportIdentity(report, Object.values(tasksById))
        : null;
    const target =
        notice?.target ?? (resolved?.target || report?.reportId || "");
    const title = notice?.task ?? resolved?.title ?? "";

    return (
        <box flexDirection="row" gap={1} paddingX={2} marginTop={1}>
            <text fg={theme.text.muted} content="↩" flexShrink={0} />
            <text fg={theme.text.muted} content="Subagent" flexShrink={0} />
            {target ? (
                <text fg={theme.text.base} content={target} flexShrink={0} />
            ) : null}
            {title ? (
                <text
                    fg={theme.text.muted}
                    content={`— ${truncateEnd(title, 60)}`}
                    flexShrink={1}
                />
            ) : null}
            <text
                fg={
                    report
                        ? theme.text.muted
                        : failed
                          ? theme.feedback.error
                          : theme.feedback.success
                }
                content={status}
                flexShrink={0}
            />
        </box>
    );
});
