/** Session actions that are not a chat turn: compaction, and what it costs.
 *
 *  Separate from `nova-api.ts` because these mutate the session history rather
 *  than the catalog, and the caller has to reload what they changed.
 */
import { jsonInit, request, requestText } from "./client.ts";
import type { NovaAttachmentData } from "./types.ts";

/** Compact the session now. `compacted: false` means there was nothing to do. */
export async function compactSession(
    sessionId: string,
): Promise<{ compacted: boolean }> {
    return request<{ compacted: boolean }>(
        `/api/sessions/${sessionId}/compact`,
        { method: "POST" },
    );
}

/** Rename the session; the title stays as given for this session only. */
export async function renameSession(
    sessionId: string,
    title: string,
): Promise<{ status: "renamed"; session_id: string }> {
    return request<{ status: "renamed"; session_id: string }>(
        `/api/sessions/${sessionId}`,
        jsonInit("PATCH", { title }),
    );
}

/** Delete the session and its history. */
export async function deleteSession(
    sessionId: string,
): Promise<{ status: string; session_id: string }> {
    return request<{ status: string; session_id: string }>(
        `/api/sessions/${sessionId}`,
        { method: "DELETE" },
    );
}

/** Copy the conversation into a new session; returns the copy's id. */
export async function forkSession(
    sessionId: string,
    messageId?: string | null,
): Promise<{ session_id: string; title: string; messages: number }> {
    return request<{ session_id: string; title: string; messages: number }>(
        `/api/sessions/${sessionId}/fork`,
        jsonInit("POST", { message_id: messageId || undefined }),
    );
}

/** The whole visible history as text, plus the download filename the server
 *  offered in Content-Disposition (null when it offered none). */
export async function exportSession(
    sessionId: string,
    format: "md" | "jsonl",
): Promise<{ text: string; filename: string | null }> {
    const { text, contentDisposition } = await requestText(
        `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${format}`,
    );
    const match =
        /filename="([^"]+)"/.exec(contentDisposition ?? "") ??
        /filename=([^;]+)/.exec(contentDisposition ?? "");
    return { text, filename: match?.[1]?.trim().replace(/^"|"$/g, "") || null };
}

/** Ask a side question about a session; the answer never enters its history. */
export async function askBtw(
    sessionId: string,
    question: string,
): Promise<{ answer: string }> {
    return request<{ answer: string }>(
        `/api/sessions/${sessionId}/btw`,
        jsonInit("POST", { question }),
    );
}

/** Deliver a message to the step boundary of a running turn; it renders via
 *  the steer/wake frames instead of the local drain queue. */
export async function steerSession(
    sessionId: string,
    payload: {
        message: string;
        displayText?: string;
        attachments?: NovaAttachmentData[];
    },
): Promise<{ status: string; position: number; item_id: string }> {
    return request<{ status: string; position: number; item_id: string }>(
        `/api/sessions/${sessionId}/steer`,
        jsonInit("POST", {
            message: payload.message,
            display_text: payload.displayText || undefined,
            attachments: payload.attachments || [],
        }),
    );
}

/** Withdraw a steer that has not reached the step boundary yet. Throws when
 *  the server already delivered it. */
export async function cancelSteer(
    sessionId: string,
    itemId: string,
): Promise<void> {
    await request<{ status: string; item_id: string }>(
        `/api/sessions/${sessionId}/steer/${itemId}`,
        { method: "DELETE" },
    );
}
