import type { NovaBackgroundTask, NovaPlan } from "../types/nova";

/**
 * A decoded frame from the session events SSE stream. The stream multiplexes
 * five frame kinds over one connection: the connect-time `snapshot`, per-session
 * `state` deltas, background `task` updates, `title` renames, and `plan`
 * updates for a root session.
 */
export type SessionFrame =
    | { type: "snapshot"; active: string[]; tasks: NovaBackgroundTask[] }
    | { type: "state"; sessionId: string; state: string }
    | { type: "task"; task: NovaBackgroundTask }
    | { type: "title"; sessionId: string; title: string }
    | { type: "plan"; sessionId: string; plan: NovaPlan };

/**
 * Decode one SSE `data:` payload into a typed frame.
 *
 * Returns `null` for anything that cannot be acted on - malformed JSON, a
 * non-object body, an unknown `type`, or a known type missing its required
 * fields. Callers treat `null` as non-fatal and wait for the next frame to
 * correct state, which matches how the raw stream was handled inline before.
 *
 * @param data The raw `event.data` string from the EventSource message.
 * @returns The decoded frame, or `null` when the frame is not actionable.
 */
export function parseSessionFrame(data: string): SessionFrame | null {
    let payload: unknown;
    try {
        payload = JSON.parse(data);
    } catch {
        return null;
    }
    if (!payload || typeof payload !== "object") {
        return null;
    }
    const frame = payload as Record<string, unknown>;
    switch (frame.type) {
        case "snapshot":
            return {
                type: "snapshot",
                active: Array.isArray(frame.active)
                    ? (frame.active as string[])
                    : [],
                tasks: Array.isArray(frame.tasks)
                    ? (frame.tasks as NovaBackgroundTask[])
                    : [],
            };
        case "state":
            if (
                typeof frame.session_id !== "string" ||
                typeof frame.state !== "string"
            ) {
                return null;
            }
            return {
                type: "state",
                sessionId: frame.session_id,
                state: frame.state,
            };
        case "task":
            if (!frame.task || typeof frame.task !== "object") {
                return null;
            }
            return { type: "task", task: frame.task as NovaBackgroundTask };
        case "title":
            if (
                typeof frame.session_id !== "string" ||
                typeof frame.title !== "string"
            ) {
                return null;
            }
            return {
                type: "title",
                sessionId: frame.session_id,
                title: frame.title,
            };
        case "plan":
            if (
                typeof frame.session_id !== "string" ||
                !frame.plan ||
                typeof frame.plan !== "object" ||
                Array.isArray(frame.plan)
            ) {
                return null;
            }
            return {
                type: "plan",
                sessionId: frame.session_id,
                plan: frame.plan as NovaPlan,
            };
        default:
            return null;
    }
}

/**
 * Return the plan from a `plan` frame when it targets the given thread.
 *
 * @param frame The decoded session frame.
 * @param threadId The current thread id, or `null` when none is selected.
 * @returns The frame's plan, or `null` when the frame is not a plan update
 * for that thread.
 */
export function matchingPlan(
    frame: SessionFrame,
    threadId: string | null,
): NovaPlan | null {
    return frame.type === "plan" && frame.sessionId === threadId
        ? frame.plan
        : null;
}
