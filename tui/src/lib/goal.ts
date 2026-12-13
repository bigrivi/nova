/** Session goal: the objective the agent keeps working toward across turns.

    Thin HTTP wrappers over the backend contract plus one `*OpenSession` helper
    in the shape the dispatch table expects: the return value is the line the
    toast shows, and a backend refusal throws so `detail` reaches the toast
    verbatim instead of collapsing into "failed".
*/
import { jsonInit, request } from "../api/client.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";

export type GoalStatus = "active" | "paused" | "complete";

export type Goal = {
    id: string;
    objective: string;
    status: GoalStatus;
    reason: string;
    rounds: number;
    max_rounds: number;
    stalls: number;
    updated_at: number;
};

export type GoalResponse = {
    goal: Goal | null;
};

export type GoalAction = "set" | "pause" | "resume" | "clear";

/** Read the session's goal; null when it has none. */
export async function getGoal(sessionId: string): Promise<GoalResponse> {
    return request<GoalResponse>(
        `/api/sessions/${encodeURIComponent(sessionId)}/goal`,
    );
}

async function postGoalAction(
    sessionId: string,
    action: GoalAction,
    objective: string | null,
    maxRounds: number | null,
): Promise<GoalResponse> {
    return request<GoalResponse>(
        `/api/sessions/${encodeURIComponent(sessionId)}/goal`,
        jsonInit("POST", {
            action,
            objective,
            max_rounds: maxRounds,
        }),
    );
}

/** Set (or replace) the session's goal. */
export async function setGoal(
    sessionId: string,
    objective: string,
    maxRounds?: number | null,
): Promise<GoalResponse> {
    return postGoalAction(sessionId, "set", objective, maxRounds ?? null);
}

/** Pause an active goal; throws the backend's 409 when there is none. */
export async function pauseGoal(sessionId: string): Promise<GoalResponse> {
    return postGoalAction(sessionId, "pause", null, null);
}

/** Resume a paused goal; throws the backend's 409 when there is none. */
export async function resumeGoal(sessionId: string): Promise<GoalResponse> {
    return postGoalAction(sessionId, "resume", null, null);
}

/** Drop the session's goal; throws the backend's 409 when there is none. */
export async function clearGoal(sessionId: string): Promise<GoalResponse> {
    return postGoalAction(sessionId, "clear", null, null);
}

/** One line for the toast: status, round count, and why when the server says. */
export function formatGoal(goal: Goal): string {
    const head = `Goal ${goal.status} · ${goal.rounds}/${goal.max_rounds}`;
    return goal.reason ? `${head} — ${goal.reason}` : head;
}

/** Run `/goal ...` against the open session; throws when the backend refuses. */
export async function goalOpenSession(rawArgs: string | undefined): Promise<string> {
    const { sessionId } = useChatStore.getState();
    if (!sessionId) return "Nothing to do: no open session";

    const args = (rawArgs ?? "").trim();
    if (!args) {
        const { goal } = await getGoal(sessionId);
        useGoalStore.getState().setGoal(sessionId, goal);
        if (!goal) return "Usage: /goal <objective> | pause | resume | clear";
        return formatGoal(goal);
    }

    const verb = args.toLowerCase();
    if (verb === "pause" || verb === "resume" || verb === "clear") {
        const action =
            verb === "pause" ? pauseGoal : verb === "resume" ? resumeGoal : clearGoal;
        const { goal } = await action(sessionId);
        useGoalStore.getState().setGoal(sessionId, goal);
        if (verb === "clear") return "Goal cleared";
        return goal ? formatGoal(goal) : `Goal ${verb === "pause" ? "paused" : "active"}`;
    }

    const { goal } = await setGoal(sessionId, args);
    useGoalStore.getState().setGoal(sessionId, goal);
    return goal ? formatGoal(goal) : "Goal active";
}
