/** Session goal: the objective the agent keeps working toward across turns.

    Thin HTTP wrappers over the backend contract plus one `*OpenSession` helper
    in the shape the dispatch table expects: the return value is the line the
    toast shows, and a backend refusal throws so `detail` reaches the toast
    verbatim instead of collapsing into "failed".
*/
import { jsonInit, request } from "../api/client.ts";
import { streamChat } from "../api/nova-api.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";
import { usePermissionStore } from "../stores/permission-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { WORKSPACE_DIR } from "../workspace.ts";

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

/** Create a session for a draft tab the way a first turn does.
 *
 *  A normal turn POSTs to /api/chat/stream with no session id and learns the
 *  new id from the first `data-nova-session` frame; the goal command reuses
 *  that exchange (the objective travels as the opening message) instead of
 *  inventing its own creation endpoint. Throws when the backend refuses or
 *  never names a session, so the caller adopts nothing.
 */
async function createDraftSession(objective: string): Promise<string> {
    const { provider, model, agentKey, reasoningEffort } =
        useChatStore.getState();
    let sessionId: string | null = null;
    await streamChat({
        message: objective,
        workspaceDir: WORKSPACE_DIR,
        provider: provider || undefined,
        model: model || undefined,
        agentKey,
        reasoningEffort: reasoningEffort || undefined,
        permissionMode: usePermissionStore.getState().mode,
        onEvent: (event) => {
            if (sessionId || event.type !== "data-nova-session") return;
            const id = event.data?.sessionId;
            if (typeof id === "string" && id) sessionId = id;
        },
    });
    if (!sessionId) throw new Error("The server did not return a session.");
    return sessionId;
}

/** Run `/goal ...` against the open session; throws when the backend refuses. */
export async function goalOpenSession(rawArgs: string | undefined): Promise<string> {
    const args = (rawArgs ?? "").trim();
    let sessionId: string | null = useChatStore.getState().sessionId;

    if (!sessionId) {
        if (!args) return "No goal yet: set one first with /goal <objective>";
        const lowered = args.toLowerCase();
        if (lowered === "pause")
            return "Nothing to pause: set a goal first with /goal <objective>";
        if (lowered === "resume")
            return "Nothing to resume: set a goal first with /goal <objective>";
        if (lowered === "clear")
            return "Nothing to clear: set a goal first with /goal <objective>";
        // A `set` on a draft tab first creates the session (same exchange as
        // a first turn), then adopts it exactly like the stream's setSessionId
        // effect: chat slice first, tab store second.
        sessionId = await createDraftSession(args);
        const tabId = useTabStore.getState().activeId;
        useChatStore.getState().setSessionId(sessionId, tabId);
        if (tabId) useTabStore.getState().adopt(tabId, sessionId);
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

    const { goal } = await setGoal(sessionId, args);
    useGoalStore.getState().setGoal(sessionId, goal);
    return goal ? formatGoal(goal) : "Goal active";
}
