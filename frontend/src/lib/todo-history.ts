import type { NovaMessageRecord } from "../types/nova";

/**
 * The arguments of the last `todo_write` tool call in a page of history.
 *
 * The live todo panel is fed by stream side effects, so reopening a session
 * from the sidebar had nothing to show; the persisted call is the same payload
 * and can seed the panel. Returns null when the page holds no such call.
 *
 * Args:
 *     records: Message records from the session history (oldest first).
 *
 * Returns:
 *     Parsed call arguments, or null when no `todo_write` call is present.
 */
export function lastTodoWriteArgs(
    records: readonly NovaMessageRecord[],
): unknown | null {
    for (let index = records.length - 1; index >= 0; index -= 1) {
        const calls = records[index]?.tool_calls ?? [];
        for (let callIndex = calls.length - 1; callIndex >= 0; callIndex -= 1) {
            const call = calls[callIndex] as {
                name?: unknown;
                arguments?: unknown;
            };
            if (String(call?.name ?? "") !== "todo_write") {
                continue;
            }
            const raw = call.arguments;
            if (typeof raw === "string") {
                try {
                    return JSON.parse(raw) as unknown;
                } catch {
                    return null;
                }
            }
            return raw ?? null;
        }
    }
    return null;
}
