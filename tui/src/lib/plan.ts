/** Session plan: read the stored root-session plan over HTTP. */

import { request } from "../api/client.ts";
import { parsePlanWrite, type Plan } from "../stores/plan-store.ts";

/** Read the session's plan; null when the response carries no steps. */
export async function getSessionPlan(sessionId: string): Promise<Plan | null> {
    const response = await request<{
        root_session_id?: string;
        goal?: string;
        steps?: unknown;
    }>(`/api/sessions/${encodeURIComponent(sessionId)}/plan`);
    return parsePlanWrite(response);
}
