/** Nova backend HTTP/SSE client (ported from frontend/src/lib/nova-api.ts, without the Vite dependency) */
import {
    buildUrl,
    type JsonResponse,
    jsonInit,
    parseErrorMessage,
    request,
    send,
} from "./client.ts";
import type {
    NovaAgentCreateRequest,
    NovaAgentRecord,
    NovaAttachmentData,
    NovaCheckpoint,
    NovaEditReport,
    NovaMessageRecord,
    NovaModelCreateRequest,
    NovaModelRecord,
    NovaPermissionPolicy,
    NovaProjectRecord,
    NovaProviderCreateRequest,
    NovaProviderPreset,
    NovaProviderRecord,
    NovaRestoreReport,
    NovaSessionRoute,
    NovaSessionSummary,
    NovaStreamEvent,
    NovaPendingPrompts,
    NovaPendingSummary,
} from "./types.ts";

export type StreamChatOptions = {
    message: string;
    /** What the client showed; defaults to `message` on the server. */
    displayText?: string | null;
    sessionId?: string | null;
    workspaceDir?: string | null;
    projectId?: string | null;
    provider?: string | null;
    model?: string | null;
    agentKey?: string | null;
    reasoningEffort?: string | null;
    /** Per-turn override of the permissions mode; unset uses the config file. */
    permissionMode?: string | null;
    /** Extra turn tags the server reads (e.g. `{ goal: true }`). */
    metadata?: Record<string, unknown> | null;
    attachments?: NovaAttachmentData[];
    /** Replay buffered frames after this sequence, then live-tail the turn. */
    resumeFromSequence?: number | null;
    /** Abort the local reader; the server turn keeps running. */
    signal?: AbortSignal;
    /** Sequence carried by each `id:` line, for the next resume cursor. */
    onSequence?: (sequence: number) => void;
    /** Set when the server could not replay from the cursor and sent a full buffer. */
    onResync?: () => void;
    onEvent: (event: NovaStreamEvent) => void;
};

export function sessionEventsUrl(): string {
    return buildUrl("/api/events");
}



export async function listModels(): Promise<NovaModelRecord[]> {
    const payload = await request<JsonResponse<NovaModelRecord>>("/api/models");
    return payload.items;
}

export async function listProviders(): Promise<NovaProviderRecord[]> {
    const payload = await request<JsonResponse<NovaProviderRecord>>(
        "/api/providers",
    );
    return payload.items;
}

/** The mode, rules and saved approvals the backend would judge a call by. */
export async function getPermissions(
    workspace?: string | null,
): Promise<NovaPermissionPolicy> {
    const suffix = workspace
        ? `?workspace=${encodeURIComponent(workspace)}`
        : "";
    return request<NovaPermissionPolicy>(`/api/permissions${suffix}`);
}

/** Turns of this session that changed files, newest first. */
export async function listCheckpoints(
    sessionId: string,
): Promise<NovaCheckpoint[]> {
    const payload = await request<JsonResponse<NovaCheckpoint>>(
        `/api/sessions/${sessionId}/checkpoints`,
    );
    return payload.items;
}

/** Put the files back and drop the turns from *checkpointId* on. */
export async function restoreCheckpoint(
    sessionId: string,
    checkpointId: string,
): Promise<NovaRestoreReport> {
    return request<NovaRestoreReport>(
        `/api/sessions/${sessionId}/checkpoints/${checkpointId}/restore`,
        { method: "POST" },
    );
}

/**
 * Replace a question and answer it again.
 *
 * The server drops the messages after it and puts back the files the agent
 * changed, so the turn that follows answers the new question.
 */
export async function editMessage(
    sessionId: string,
    messageId: string,
    text: string,
    force: boolean = false,
): Promise<NovaEditReport> {
    return request<NovaEditReport>(
        `/api/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/edit`,
        jsonInit("POST", { text, force }),
    );
}

export async function syncProviderModels(): Promise<{
    synced: string[];
    failed: Record<string, string>;
}> {
    return request("/api/providers/sync-models", { method: "POST" });
}

export async function refreshRegistry(): Promise<number> {
    // One call refreshes both derived surfaces: model specs and presets.
    const payload = await request<{ rows: number }>("/api/registry/refresh", {
        method: "POST",
    });
    return payload.rows;
}

export async function listProviderPresets(): Promise<NovaProviderPreset[]> {
    const response = await request<JsonResponse<NovaProviderPreset>>(
        "/api/providers/presets",
    );
    return response.items;
}

export async function deleteProvider(
    key: string,
): Promise<NovaModelRecord[]> {
    const response = await request<JsonResponse<NovaModelRecord>>(
        "/api/config/providers/delete",
        jsonInit("POST", { key }),
    );
    return response.items;
}

export async function updateProvider(
    key: string,
    changes: { name?: string; type?: string; base_url?: string; api_key?: string },
): Promise<NovaModelRecord[]> {
    const response = await request<JsonResponse<NovaModelRecord>>(
        "/api/config/providers/update",
        jsonInit("POST", { key, ...changes }),
    );
    return response.items;
}

export async function createProvider(
    payload: NovaProviderCreateRequest,
): Promise<{ models: NovaModelRecord[]; warning: string | null }> {
    // The provider arrives with every model it advertises, so connecting is the
    // whole action. `warning` means the provider is saved but its catalogue
    // could not be read.
    const response = await request<
        JsonResponse<NovaModelRecord> & { warning?: string | null }
    >("/api/config/providers", jsonInit("POST", payload));
    return { models: response.items, warning: response.warning ?? null };
}

export async function createModel(
    payload: NovaModelCreateRequest,
): Promise<NovaModelRecord[]> {
    const response = await request<JsonResponse<NovaModelRecord>>(
        "/api/config/models",
        jsonInit("POST", payload),
    );
    return response.items;
}

export async function updateAgent(
    key: string,
    data: { model: string; provider: string; reasoning_effort?: string | null },
): Promise<void> {
    await send(
        `/api/agents/${encodeURIComponent(key)}`,
        jsonInit("PATCH", data),
    );
}

export async function getAgent(
    key: string,
): Promise<{ key: string; name: string; model: string; provider: string; provider_name?: string; model_name?: string; reasoning_effort?: string | null } | null> {
    const res = await fetch(buildUrl(`/api/agents/${encodeURIComponent(key)}`));
    if (!res.ok) return null;
    return res.json();
}

export async function listSessions(options?: {
    workspaceDir?: string | null;
}): Promise<NovaSessionSummary[]> {
    const query = options?.workspaceDir
        ? `?workspace_dir=${encodeURIComponent(options.workspaceDir)}`
        : "";
    const payload = await request<JsonResponse<NovaSessionSummary>>(
        `/api/sessions${query}`,
    );
    return payload.items;
}

export async function resolveProject(
    path: string,
    name?: string | null,
): Promise<NovaProjectRecord | null> {
    try {
        const response = await fetch(buildUrl("/api/projects/resolve"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path, name: name ?? null }),
        });
        if (!response.ok) {
            return null;
        }
        return (await response.json()) as NovaProjectRecord;
    } catch {
        return null;
    }
}

/** The route a conversation recorded; null when it has none or is unknown. */
export async function getSessionRoute(
    sessionId: string,
): Promise<NovaSessionRoute | null> {
    try {
        const response = await fetch(
            buildUrl(`/api/sessions/${encodeURIComponent(sessionId)}/route`),
        );
        if (!response.ok) {
            return null;
        }
        return (await response.json()) as NovaSessionRoute;
    } catch {
        return null;
    }
}

export async function listAgents(
    workspaceDir?: string | null,
): Promise<NovaAgentRecord[]> {
    const query = workspaceDir
        ? `?workspace_dir=${encodeURIComponent(workspaceDir)}`
        : "";
    const payload = await request<JsonResponse<NovaAgentRecord>>(
        `/api/agents${query}`,
    );
    return payload.items;
}

export async function createAgent(
    payload: NovaAgentCreateRequest,
    options?: { scope?: "user" | "project"; workspaceDir?: string | null },
): Promise<NovaAgentRecord> {
    const params: string[] = [];
    if (options?.scope) {
        params.push(`scope=${encodeURIComponent(options.scope)}`);
    }
    if (options?.workspaceDir) {
        params.push(`workspace_dir=${encodeURIComponent(options.workspaceDir)}`);
    }
    const query = params.length > 0 ? `?${params.join("&")}` : "";
    return request<NovaAgentRecord>(
        `/api/agents${query}`,
        jsonInit("POST", payload),
    );
}

export async function deleteAgent(key: string): Promise<void> {
    await send(`/api/agents/${encodeURIComponent(key)}`, { method: "DELETE" });
}

/** Result of asking the backend to cancel a turn: true = confirmed,
 * false = answered but nothing was live, null = request itself failed. */
export type InterruptOutcome = boolean | null;

export async function interruptChat(sessionId: string): Promise<InterruptOutcome> {
    try {
        const response = await fetch(buildUrl("/api/chat/interrupt"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ session_id: sessionId }),
        });
        if (!response.ok) {
            return null;
        }
        const payload = (await response.json()) as { interrupted?: unknown };
        return payload.interrupted === true;
    } catch {
        // Never throws: callers report null instead of catching.
        return null;
    }
}

export async function approveCommand(options: {
    sessionId: string;
    requestId: string;
    approved: boolean;
    remember?: boolean;
}): Promise<void> {
    await send(
        "/api/chat/approve" +
            `?session_id=${encodeURIComponent(options.sessionId)}`,
        jsonInit("POST", {
            request_id: options.requestId,
            approved: options.approved,
            remember: options.remember ?? false,
        }),
    );
}

export async function listMessages(
    sessionId: string,
): Promise<NovaMessageRecord[]> {
    const payload = await request<JsonResponse<NovaMessageRecord>>(
        `/api/sessions/${encodeURIComponent(sessionId)}/messages`,
    );
    return payload.items;
}

/** Cursor of a paged message list; `previous` is the oldest loaded message id
 *  to pass as `before` for the next older page, null when none remains. */
export type NovaMessagePageCursor = {
    previous: string | null;
    next: null;
};

export type NovaMessagePage = {
    items: NovaMessageRecord[];
    cursor: NovaMessagePageCursor | null;
};

/** One newest-first window of a session's messages, ascending within the page.
 *  `before` (the oldest loaded message id) walks to the previous page. */
export async function listMessagesPage(
    sessionId: string,
    options?: { limit?: number; before?: string | null },
): Promise<NovaMessagePage> {
    const params: string[] = [];
    if (options?.limit != null) {
        params.push(`limit=${options.limit}`);
    }
    if (options?.before) {
        params.push(`before=${encodeURIComponent(options.before)}`);
    }
    const query = params.length > 0 ? `?${params.join("&")}` : "";
    const payload = await request<
        JsonResponse<NovaMessageRecord> & { cursor?: NovaMessagePageCursor | null }
    >(`/api/sessions/${encodeURIComponent(sessionId)}/messages${query}`);
    return { items: payload.items ?? [], cursor: payload.cursor ?? null };
}

export type NovaContextBreakdown = {
    messages_tokens: number;
    prompt_overhead_tokens: number;
    by_role?: Record<string, { count: number; tokens: number }>;
    image_messages?: number;
};

/** Session context usage; `used`/`limit`/`percent` are against the compaction threshold. Newer fields are optional so older backends degrade gracefully. */
export type NovaSessionContext = {
    used: number;
    limit: number;
    percent: number;
    message_count: number;
    prompt_tokens?: number | null;
    cached_tokens?: number | null;
    hit_rate?: number | null;
    provider?: string | null;
    model?: string | null;
    window_limit?: number | null;
    distance_to_compaction_tokens?: number | null;
    breakdown?: NovaContextBreakdown | null;
};

export async function getSessionContext(
    sessionId: string,
): Promise<NovaSessionContext> {
    return request<NovaSessionContext>(
        `/api/sessions/${encodeURIComponent(sessionId)}/context`,
    );
}

/** Server-side state of a session's current turn, for deciding whether to reattach. */
export type NovaStreamStatus = {
    status: "active" | "detached" | "done" | "idle" | string;
    last_seq: number;
};

export async function getChatStreamStatus(
    sessionId: string,
): Promise<NovaStreamStatus> {
    return request<NovaStreamStatus>(
        `/api/chat/stream/status?session_id=${encodeURIComponent(sessionId)}`,
    );
}

export async function getSessionPending(
    sessionId: string,
): Promise<NovaPendingPrompts> {
    return request<NovaPendingPrompts>(
        `/api/sessions/${encodeURIComponent(sessionId)}/pending`,
    );
}

export async function listPendingSessions(): Promise<NovaPendingSummary> {
    const payload = await request<{ sessions?: NovaPendingSummary }>(
        "/api/pending",
    );
    return payload.sessions ?? {};
}

function emitFrame(
    frame: string,
    onEvent: (event: NovaStreamEvent) => void,
    onSequence?: (sequence: number) => void,
): void {
    let sequence: number | null = null;
    const dataLines: string[] = [];
    for (const line of frame.split("\n")) {
        if (line.startsWith("id:")) {
            const parsed = Number.parseInt(line.slice(3).trim(), 10);
            if (Number.isSafeInteger(parsed) && parsed > 0) {
                sequence = parsed;
            }
            continue;
        }
        if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trimStart());
        }
    }
    if (sequence !== null) {
        onSequence?.(sequence);
    }
    const payload = dataLines.join("\n");
    if (!payload || payload === "[DONE]") {
        return;
    }
    onEvent(JSON.parse(payload) as NovaStreamEvent);
}

export async function streamChat(options: StreamChatOptions): Promise<void> {
    const response = await fetch(buildUrl("/api/chat/stream"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            message: options.message,
            display_text: options.displayText || undefined,
            session_id: options.sessionId || undefined,
            workspace_dir: options.workspaceDir || undefined,
            project_id: options.projectId || undefined,
            provider: options.provider || undefined,
            model: options.model || undefined,
            agent_key: options.agentKey || undefined,
            reasoning_effort: options.reasoningEffort || undefined,
            permission_mode: options.permissionMode || undefined,
            metadata: options.metadata || undefined,
            attachments: options.attachments || [],
            resume_from_seq: options.resumeFromSequence ?? undefined,
        }),
        signal: options.signal,
    });

    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    if (options.onResync && response.headers.get("x-nova-stream-resync") === "true") {
        options.onResync();
    }
    await consumeStream(response, options);
}

/** Read an SSE body and hand every frame to *onEvent*. */
async function consumeStream(
    response: Response,
    options: {
        onEvent: (event: NovaStreamEvent) => void;
        onSequence?: (sequence: number) => void;
    },
): Promise<void> {
    if (!response.body) {
        throw new Error("Stream response did not include a body.");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    for (;;) {
        const { done, value } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });

        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
            const frame = buffer.slice(0, boundary).trim();
            buffer = buffer.slice(boundary + 2);
            if (frame) {
                emitFrame(frame, options.onEvent, options.onSequence);
            }
            boundary = buffer.indexOf("\n\n");
        }

        if (done) {
            const finalFrame = buffer.trim();
            if (finalFrame) {
                emitFrame(finalFrame, options.onEvent, options.onSequence);
            }
            return;
        }
    }
}

export type RegenerateChatOptions = {
    sessionId: string;
    provider?: string | null;
    model?: string | null;
    reasoningEffort?: string | null;
    permissionMode?: string | null;
    signal?: AbortSignal;
    onEvent: (event: NovaStreamEvent) => void;
    onSequence?: (sequence: number) => void;
    onResync?: () => void;
};

/** Re-run the last answer of a session; the same stream shape as a chat turn. */
export async function regenerateChat(
    options: RegenerateChatOptions,
): Promise<void> {
    const response = await fetch(
        buildUrl(
            `/api/sessions/${encodeURIComponent(options.sessionId)}/regenerate`,
        ),
        {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                provider: options.provider || undefined,
                model: options.model || undefined,
                reasoning_effort: options.reasoningEffort || undefined,
                permission_mode: options.permissionMode || undefined,
            }),
            signal: options.signal,
        },
    );

    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    if (options.onResync && response.headers.get("x-nova-stream-resync") === "true") {
        options.onResync();
    }
    await consumeStream(response, options);
}
