/** Session goal: the objective the agent keeps working toward across turns.

    Thin HTTP wrappers over the backend contract plus one `*OpenSession` helper
    in the shape the dispatch table expects: the return value is the line the
    toast shows, and a backend refusal throws so `detail` reaches the toast
    verbatim instead of collapsing into "failed".
*/
import { jsonInit, request } from "../api/client.ts";
import { isTabStreaming, useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { submitGoalTurn } from "../stream/chat-stream.ts";

export type GoalStatus =
    | "active"
    | "paused"
    | "complete"
    | "blocked"
    | "usage_limited"
    | "budget_limited";

export type Goal = {
    id: string;
    objective: string;
    status: GoalStatus;
    reason: string;
    rounds: number;
    max_rounds: number;
    stalls: number;
    updated_at: number;
    token_budget: number | null;
    tokens_used: number;
    parse_failures: number;
    transport_failures: number;
    waiting_on_pid?: number | null;
    waiting_on_session?: string;
    waiting_until?: number;
    waiting_reason?: string;
    waiting_since?: number;
    blocker_checks?: number;
    next_blocker_check_at?: number;
    contract?: {
        outcome: string;
        verification: string;
        constraints: string;
        boundaries: string;
        stop_when: string;
    };
    gates?: {
        command: string;
        timeout_seconds: number;
        max_retries: number;
        attempts: number;
        last_exit_code: number | null;
        last_output_tail: string;
    }[];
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
    const args = (rawArgs ?? "").trim();
    const sessionId: string | null = useChatStore.getState().sessionId;

    if (!sessionId) {
        if (!args) return "No goal yet: set one first with /goal <objective>";
        const lowered = args.toLowerCase();
        if (lowered === "pause")
            return "Nothing to pause: set a goal first with /goal <objective>";
        if (lowered === "resume")
            return "Nothing to resume: set a goal first with /goal <objective>";
        if (lowered === "clear")
            return "Nothing to clear: set a goal first with /goal <objective>";
        // A `set` is an ordinary turn tagged as a goal; the session id arrives
        // on the first stream frame exactly like a first message does.
        return submitGoal(args);
    }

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

    return submitGoal(args);
}

/** Fire a goal turn without waiting: the toast must show while it streams. */
function submitGoal(objective: string): string {
    const tabId = useTabStore.getState().activeId;
    if (isTabStreaming(tabId)) {
        return "Still working: wait for this turn to finish, then /goal again";
    }
    // runTurn catches its own errors into the stream state, so no toast here.
    void submitGoalTurn(objective);
    return "Goal submitted";
}
