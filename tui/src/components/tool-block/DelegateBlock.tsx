/** Delegate tool calls: one live row per dispatched subagent lane. */
import { useTheme } from "../../context/theme.tsx";
import { delegateRows } from "../../lib/delegate.ts";
import { openSubagentView } from "../../lib/subagent-nav.ts";
import type { ToolCallPart } from "../../stores/chat-store.ts";
import { useTaskStore } from "../../stores/task-store.ts";
import { Spinner } from "./Spinner.tsx";

export function DelegateBlock({ part }: { part: ToolCallPart }) {
    const theme = useTheme();
    const tasksById = useTaskStore((state) => state.tasksById);
    const { delegating, rows } = delegateRows(part, tasksById);

    if (delegating) {
        return (
            <box flexDirection="column" marginTop={1}>
                <box flexDirection="row" gap={1}>
                    <box flexShrink={0}>
                        <Spinner />
                    </box>
                    <text fg={theme.text.muted} content="Delegating…" />
                </box>
            </box>
        );
    }

    const errorText =
        part.status === "error"
            ? (part.error?.trim() ?? "") || part.outputText.trim()
            : "";

    return (
        <>
            {rows.map((row, index) => {
                const rowTask = row.task;
                return (
                    <box
                        key={`${row.target}-${index}`}
                        flexDirection="row"
                        gap={1}
                        marginTop={1}
                        onMouseUp={
                            rowTask
                                ? () => void openSubagentView(rowTask)
                                : undefined
                        }
                    >
                        {row.status === "running" ? (
                            <box flexShrink={0}>
                                <Spinner />
                            </box>
                        ) : row.status === "done" ? (
                            <text
                                fg={theme.feedback.success}
                                content="✓"
                                flexShrink={0}
                            />
                        ) : (
                            <text
                                fg={theme.feedback.error}
                                content="✗"
                                flexShrink={0}
                            />
                        )}
                        <text
                            fg={theme.text.base}
                            content={row.label}
                            wrapMode="word"
                            flexShrink={1}
                            minWidth={0}
                        />
                    </box>
                );
            })}
            {errorText ? (
                <box flexDirection="row" marginTop={1}>
                    <text
                        fg={theme.feedback.error}
                        content={errorText}
                        wrapMode="word"
                        flexShrink={1}
                        minWidth={0}
                    />
                </box>
            ) : null}
        </>
    );
}
